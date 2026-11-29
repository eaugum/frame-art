"""What happened, when and why (AUG-1520): the add-on's own log of what it did and what it saw the TV do, for the
Debug tab on its page and GET /events.

An event is {id, at, source, kind, detail, why}. id is the time in milliseconds, made unique, so it orders the events and
?since= can ask for those after one. why says what set it off: the caller sets it with because(), and every event
inside, also in the threads and tasks it starts, gets it (a context variable). The last days are kept in
events.jsonl in the data folder, written a line at a time and trimmed once a day and when it's over FILE_MAX; the
newest are in memory too.

What the TV does by itself is told apart from what we made it do (AUG-1523): before a command, expect() says what
should follow ("art_mode_on"), and cause() gives the why of a change that was expected, or None: from outside.
"""
import bisect
import collections
import contextlib
import contextvars
import json
import logging
import math
import os
import re
import threading
import time

from . import redact

log = logging.getLogger(__name__)

KEEP_DAYS = 7
MEMORY = 5000  # the newest events, answered without reading the file
LIMIT = 2000  # at most this many in one answer
EXPECT_SECONDS = 120  # a change this soon after our command is ours
# Characters kept of an event's parts (AUG-1774). Frame TV sends kind up to 40 and detail up to 300; our longest
# details are a picture's key (up to 500) in a sentence and a setting's list of sources
SOURCE_MAX, KIND_MAX, DETAIL_MAX, WHY_MAX = 20, 40, 2000, 200
# Bytes in events.jsonl: over it, the oldest go until it's 3/4 of it. A busy week is 1-2 MB; at most this much is
# parsed, also from an older version's bigger file
FILE_MAX = 4 * 2 ** 20
LINE_MAX = 64 * 2 ** 10  # bytes in a line; a longer one is from before AUG-1774 (an event is at most ~15 kB now)
READ_MAX = 64 * 2 ** 20  # bytes read back from the end at most, to find FILE_MAX of lines past longer ones
AHEAD_MS = 86400000  # an id this far past the line before it and the clock isn't followed by the next ids
FAR = 2 ** 52  # an id from here on is followed only right after one that was; else it's dropped (a hand edit)

_why = contextvars.ContextVar("why", default="")
_lock = threading.Lock()
_recent = collections.deque(maxlen=MEMORY)
_path = None
_last_id = 0
_trimmed = 0
_size = 0  # events.jsonl's bytes, as written
_first = None  # the id of the oldest event in the file; None: there's none
_broken = False  # the last line written may have been cut short (a full disk)
_expected = []  # [until, what, why]
_SURROGATE = re.compile(r"[\ud800-\udfff]")


def setup(data_dir):
    """Reads what's kept from before a restart, and trims it."""
    global _path
    _path = os.path.join(data_dir, "events.jsonl")
    with _lock:
        try:
            _trim()
        except Exception as e:  # only the event log: the add-on starts without what it had
            log.warning("couldn't read the event log (%s: %s)", type(e).__name__, e)


def _plain(v):
    """v as text that UTF-8 can write: a lone surrogate (half an emoji, a file name that isn't UTF-8) becomes U+FFFD."""
    return _SURROGATE.sub("\ufffd", v if isinstance(v, str) else "" if v is None else str(v))


def _clip(v, n):
    s = redact.text(v if isinstance(v, str) else "" if v is None else str(v))  # before the cut: no half key
    return _plain(s if len(s) <= n else s[:n - 1] + "…")


def _when(v, default):
    try:
        return v if v and not isinstance(v, bool) and math.isfinite(v) else default
    except (TypeError, OverflowError):
        return default


def _event(e):
    """A line read back as an event, or None when it isn't one."""
    if not isinstance(e, dict) or type(e.get("id")) is not int or not 0 < e["id"] < 2 ** 53:
        return None
    return {"id": e["id"], "at": _when(e.get("at"), e["id"] / 1000),
            **{k: _plain(e.get(k)) for k in ("source", "kind", "detail", "why")}}


def _read():
    return _load()[0]


def _load():
    """The events in the file's last FILE_MAX bytes of lines, oldest first, and the id the next ones follow. A line
    that isn't one (cut short by a restart or a full disk, with bytes that aren't UTF-8, from a hand edit) or is over
    LINE_MAX is skipped, and so is an id seen before, one older than KEEP_DAYS before the newest (or the clock, when
    it's earlier), and one out of order with the rest of the file (AUG-1774). A clock behind never drops an event."""
    got, seen = [], set()
    for line in _lines():
        if line.lstrip()[:1] != b"{" or b'"id"' not in line:  # not an event: no need to parse it
            continue
        try:
            e = _event(json.loads(line.decode("utf-8", "replace")))
        except (ValueError, RecursionError):
            continue
        if e and e["id"] not in seen:  # the first line with an id is the one written then
            seen.add(e["id"])
            got.append(e)
    newest, far = _newest(got)
    # from the newest, or the clock when that's earlier: a clock ahead or an id far ahead doesn't age the rest out
    cutoff = min(newest, time.time() * 1000) - KEEP_DAYS * 86400000
    got = [e for i, e in enumerate(got) if e["id"] >= cutoff and i not in far]
    return (got if all(a["id"] < b["id"] for a, b in zip(got, got[1:])) else _in_order(got)), newest


def _in_order(got):
    """The longest run of got with rising ids: what's out of order (a hand edit) goes, not what it hides."""
    ids, at, before = [], [], [None] * len(got)
    for i, e in enumerate(got):
        k = bisect.bisect_left(ids, e["id"])
        ids[k:k + 1], at[k:k + 1] = [e["id"]], [i]
        before[i] = at[k - 1] if k else None
    i, run = at[-1] if at else None, []
    while i is not None:
        run.append(got[i])
        i = before[i]
    return run[::-1]


def _lines():
    """The file's last lines, oldest first: FILE_MAX bytes of them, without those over LINE_MAX. Read backwards from
    the end, at most READ_MAX bytes, so the time doesn't grow with the file."""
    lines, size = [], 0  # newest first
    if not _path:
        return lines
    try:
        with open(_path, "rb") as f:
            end = pos = f.seek(0, os.SEEK_END)
            carry = b""  # the start of a line, read so far; None: it's over LINE_MAX
            while pos > 0 and size < FILE_MAX and end - pos < READ_MAX:
                step = min(LINE_MAX * 16, pos)
                pos -= step
                f.seek(pos)
                pieces = f.read(step).split(b"\n")
                tail = None if carry is None else pieces[-1] + carry
                if tail is not None and len(tail) > LINE_MAX:
                    tail = None
                if len(pieces) == 1:
                    carry = tail
                    continue
                for line in [tail] + pieces[-2:0:-1]:
                    if line is not None and len(line) <= LINE_MAX:
                        lines.append(line)
                        size += len(line) + 1
                carry = pieces[0] if len(pieces[0]) <= LINE_MAX else None
            if pos == 0 and carry:
                lines.append(carry)  # the file's first line
    except OSError:
        pass
    kept, size = [], 0
    for line in lines:
        size += len(line) + 1
        if size > FILE_MAX:
            break
        if line:
            kept.append(line)
    return kept[::-1]


def _line(e):
    return json.dumps(e, ensure_ascii=False) + "\n"


def _trim():
    """Drops what's older than KEEP_DAYS, and the oldest past 3/4 of FILE_MAX, from the file, and fills the memory
    from what's left. Under _lock."""
    global _last_id, _trimmed, _first
    _trimmed = time.time()
    got, newest = _load()
    kept, size = [], 0
    for e in reversed(got):
        size += len(_line(e).encode())
        if size > FILE_MAX * 3 // 4:
            break
        kept.append(e)
    kept.reverse()
    _recent.clear()
    _recent.extend(kept)
    _last_id = max(_last_id, newest)
    _first = min(e["id"] for e in kept) if kept else None
    if _path:
        _write([_line(e) for e in kept], "trim")


def _newest(got):
    """The id the next ones follow, and KEEP_DAYS counts back from: the file's newest, not the clock's (it can be
    behind or ahead). An id that jumps more than AHEAD_MS past the line before it and the clock isn't followed (a
    hand edit): later events come after it and put it out of order at the next start. From FAR on an id is followed
    only right after one that was, so our own ids go on past it; the others there are given back to be dropped."""
    newest, before, followed, far = 0, None, False, set()
    ahead = time.time() * 1000 + AHEAD_MS
    for i, e in enumerate(got):
        n = e["id"]
        if n < FAR:
            followed = before is None or n <= max(before + AHEAD_MS, ahead)
        else:
            followed = followed and n <= before + AHEAD_MS
            if not followed:
                far.add(i)
        if followed:
            newest = max(newest, n)
        before = n
    return newest, far


def _write(lines, what):
    global _size
    _size = sum(len(text.encode()) for text in lines)  # also when it fails: not tried again at every event
    try:
        tmp = _path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.writelines(lines)
        os.replace(tmp, _path)
    except OSError as e:
        log.warning("couldn't %s the event log (%s)", what, e)


def _clean(e):
    return dict(e, **{k: redact.text(e[k]) for k in ("kind", "detail", "why") if isinstance(e.get(k), str)})


def scrub():
    """The kept events through redact.text, once the key is known (AUG-1777): a key that went into them before is
    gone. The file is written only when something changed."""
    with _lock:
        recent = [_clean(e) for e in _recent]
        _recent.clear()
        _recent.extend(recent)
        if not _path:
            return
        kept = list(_read())
        clean = [_clean(e) for e in kept]
        if clean != kept:
            _write([_line(e) for e in clean], "clean")


def add(source, kind, detail="", why=None, at=None):
    """One event. source: tv, rotation, morning, tonight, music, saver, mqtt, api or app; kind a short word for what
    happened; detail what, in words; why defaults to what because() said. at: when it happened, when that was earlier
    than now (Frame TV's queued events); the id is still now, so ?since= sees it. Each part is cut to its limit. Never
    raises: an event that can't be kept is a warning in the log (AUG-1774)."""
    try:
        return _add(source, kind, detail, why, at)
    except Exception as err:
        log.warning("couldn't add an event (%s)", type(err).__name__)
        return None


def _add(source, kind, detail, why, at):
    global _last_id, _size, _first, _broken
    now = time.time()
    why = _why.get() if why is None else why
    parts = {"source": _clip(source, SOURCE_MAX), "kind": _clip(kind, KIND_MAX), "detail": _clip(detail, DETAIL_MAX),
             "why": _clip(why, WHY_MAX)}
    with _lock:
        if _path and (now - _trimmed > 86400 or _size > FILE_MAX):
            _trim()  # before this event is in the memory, which the trim fills again from the file
        _last_id = max(int(now * 1000), _last_id + 1)
        e = {"id": _last_id, "at": _when(at, _last_id / 1000), **parts}
        _recent.append(e)
        if not _path:
            return e
        text = _line(e)
        try:
            with open(_path, "a", encoding="utf-8") as f:
                f.write("\n" + text if _broken else text)  # not onto a line cut short
            _broken = False
            _size += len(text.encode())
            if _first is None:
                _first = e["id"]
        except OSError as err:
            _broken = True
            log.warning("couldn't write the event log (%s)", err)
    return e


@contextlib.contextmanager
def because(why):
    """Events inside are because of this ("the add-on's page: next", "Morgenbildet at 07:00")."""
    token = _why.set(why)
    try:
        yield
    finally:
        _why.reset(token)


def why():
    return _why.get()


def expect(what, seconds=EXPECT_SECONDS):
    """We're about to make the TV do `what` (power_on, art_mode_on, art_mode_off), because of why()."""
    now = time.time()
    with _lock:
        _expected[:] = [x for x in _expected if x[0] > now] + [[now + seconds, what, _why.get() or "Frame Art"]]


def cause(what):
    """The why of the command that should have done `what` (used up), or None: it came from outside."""
    now = time.time()
    with _lock:
        for x in _expected:
            if x[1] == what and x[0] > now:
                _expected.remove(x)
                return x[2]
    return None


def since(after=0, until=None, limit=LIMIT):
    """The events with an id after `after` (and before `until`), oldest first; the newest `limit` of them, and whether
    there were more. From the memory when it has them all, else from the file, read outside the lock."""
    got = None
    with _lock:
        if _recent and (after >= _recent[0]["id"] - 1 or _first is None or _first >= _recent[0]["id"]):
            got = [e for e in _recent if e["id"] > after]
    if got is None:
        got = [e for e in _read() if e["id"] > after]
    if until:
        got = [e for e in got if e["id"] < until]
    return got[-limit:], len(got) > limit
