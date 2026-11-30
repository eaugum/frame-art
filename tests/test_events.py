"""AUG-1774: the event log takes any text and any amount without raising, and a damaged events.jsonl never stops the
start: odd text is written as valid UTF-8, damaged lines are skipped, and events and the file have a size limit."""
import asyncio
import json
import os
import shutil
import subprocess
import sys
import time
import unittest
from unittest import mock

from aiohttp.test_utils import TestClient, TestServer

import fake_tv
import fakes
from frameart import api, events, mqtt, redact
from test_smoke import Temp

KEY = {"Authorization": "Bearer " + fakes.FAKE_KEY}
MB = 2 ** 20


def line(i, ascii=False, **more):
    e = {"id": int(time.time() * 1000) - 100000 + i, "at": time.time() - 100, "source": "rotation", "kind": "shown",
         "detail": "showing sample-%d.jpg" % i, "why": ""}
    e.update(more)
    return (json.dumps(e, ensure_ascii=ascii) + "\n").encode()


def cut(raw):
    """raw cut short inside its last "ø" (two bytes in UTF-8), as a write stopped halfway leaves it."""
    return raw[:raw.rindex("ø".encode()) + 1]


def recent(i):
    return b"%d" % (int(time.time() * 1000) - 100000 + i)


# events.jsonl as a crash, a full disk, an older version or a hand edit can leave it; each holds good lines 1 and 2
LAST = line(20, detail="showing sample-2.jpg")  # after the damaged lines' ids
DAMAGED = {
    "cut inside a character": line(1) + cut(line(9, detail="høst ø")) + b"\n" + LAST,
    "cut at the end": line(1) + LAST + cut(line(9, detail="høst ø")),
    "bytes that aren't UTF-8": line(1) + b'{"id": ' + recent(5) + b', "detail": "\xff\xfe\xc3"}\n\xff\xff\n' + LAST,
    "JSON that isn't an object": line(1) + b'[1]\n"s"\nnull\n7\ntrue\n' + LAST,
    "an id that isn't a number": line(1) + b'{"id": "%s"}\n{"id": true}\n{"id": null}\n{"id": [1]}\n{}\n' % recent(3)
    + LAST,
    "nested too deep": line(1) + b"[" * 100000 + b"]" * 100000 + b"\n" + LAST,
    "a lone surrogate escaped": line(1) + line(6, ascii=True, kind="\ud800", detail="\udce9") + LAST,
}


class Log(Temp):
    def setUp(self):
        super().setUp()
        events._last_id = 0  # ids from an earlier test's file (far ahead, or with the clock moved) don't carry over
        self.addCleanup(setattr, events, "_last_id", 0)

    def path(self):
        return os.path.join(self.data, "events.jsonl")

    def restart(self):
        """A new process: only the file is left."""
        events._last_id = 0
        events.setup(self.data)

    def write(self, raw):
        with open(self.path(), "wb") as f:
            f.write(raw)

    def stored(self):
        with open(self.path(), "rb") as f:
            raw = f.read()
        return raw.decode("utf-8")  # strict: the file is valid UTF-8

    def all(self):
        return events.since(0, None, 10 ** 9)[0]


class TextTest(Log):
    def test_lone_surrogates_are_written_as_valid_utf8(self):
        name = os.fsdecode(b"bild-\xe9.jpg")  # a file name that isn't UTF-8, as os.walk gives it
        events.add("rotation", "shown", "showing My pictures: " + name)
        events.add("app", "half \ud83d", "a half emoji \ud83d and \ude00", why="\udc80")
        self.assertNotIn("\\ud", self.stored())
        self.restart()
        got = self.all()
        self.assertEqual(len(got), 2)
        self.assertEqual(got[0]["detail"], "showing My pictures: bild-\ufffd.jpg")
        self.assertEqual(got[1]["detail"], "a half emoji \ufffd and \ufffd")
        json.dumps(got, ensure_ascii=False).encode("utf-8")

    def test_add_never_raises(self):
        for what in (TypeError, ValueError, RuntimeError, MemoryError):
            with self.subTest(what=what.__name__), mock.patch.object(events, "_plain", side_effect=what("x")):
                with self.assertLogs(events.log, "WARNING"):
                    self.assertIsNone(events.add("rotation", "shown", "x"))
        events.add("rotation", "shown", "a time that isn't a number", at=object())
        events.add("rotation", "shown", "a time that isn't a number", at=float("nan"))
        events.add(None, 7, ["not", "text"], why=b"bytes")
        events.setup(self.data)
        self.assertEqual(len(self.all()), 3)


class DamagedFileTest(Log):
    def test_start_skips_damaged_lines(self):
        for what, raw in DAMAGED.items():
            with self.subTest(what=what):
                self.write(raw)
                events.setup(self.data)  # the start
                got = self.all()
                self.assertIn("showing sample-1.jpg", [e["detail"] for e in got])
                self.assertIn("showing sample-2.jpg", [e["detail"] for e in got])
                if what in ("bytes that aren't UTF-8", "a lone surrogate escaped"):  # kept, with U+FFFD
                    self.assertIn("\ufffd", "".join(e["detail"] for e in got))
                for e in got:
                    self.assertIsInstance(e["id"], int)
                    self.assertEqual(sorted(e), ["at", "detail", "id", "kind", "source", "why"])
                json.dumps(got, ensure_ascii=False).encode("utf-8")
                events.add("rotation", "started", "after a damaged log")
                self.stored()
                events.scrub()  # AUG-1777's cleaning at the API's start reads the same lines

    def test_a_line_cut_by_a_full_disk_doesnt_take_the_next(self):
        real = open

        class Full:
            def __init__(self, path, mode, encoding=None):
                self.f = real(path, "ab")

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                self.f.close()

            def write(self, text):
                raw = text.encode()
                self.f.write(raw[:raw.index("ø".encode()) + 1])  # cut inside the character
                raise OSError(28, "No space left on device")

        events.add("rotation", "shown", "before")
        with mock.patch("builtins.open", Full), self.assertLogs(events.log, "WARNING"):
            events.add("rotation", "shown", "cut: høst")
        events.add("rotation", "shown", "after")
        events.setup(self.data)
        self.assertEqual([e["detail"] for e in self.all()], ["before", "after"])
        self.stored()  # the restart wrote it again, without the cut line

    def test_scrub_with_damaged_lines(self):
        for what, raw in DAMAGED.items():
            with self.subTest(what=what):
                self.write(raw)
                events._recent.clear()
                events.scrub()


class SizeTest(Log):
    def test_a_big_event_is_cut(self):
        e = events.add("x" * MB, "k" * MB, "d" * MB, why="w" * MB)
        self.assertLess(len(json.dumps(e)), 4000)
        self.assertLess(os.path.getsize(self.path()), 4000)
        self.assertTrue(e["detail"].startswith("ddd") and e["detail"].endswith("…"))

    def test_the_file_has_a_limit(self):
        n = 0
        while n * 2000 < 12 * MB:
            events.add("app", "flood", "%d " % n + "x" * 2000)
            n += 1
        self.assertLess(os.path.getsize(self.path()), 5 * MB)
        newest = self.all()[-1]
        self.assertTrue(newest["detail"].startswith("%d " % (n - 1)))
        events.setup(self.data)
        self.assertTrue(self.all()[-1]["detail"].startswith("%d " % (n - 1)))

    def test_a_big_file_from_before(self):
        with open(self.path(), "wb") as f:
            for i in range(200):
                f.write(b"".join(line(i * 1000 + j, detail="%d " % (i * 1000 + j) + "y" * 100) for j in range(1000)))
        self.assertGreater(os.path.getsize(self.path()), 20 * MB)
        started = time.monotonic()
        events.setup(self.data)
        took = time.monotonic() - started
        self.assertLess(os.path.getsize(self.path()), 5 * MB)
        self.assertTrue(self.all()[-1]["detail"].startswith("199999 "))
        self.assertLess(took, 5)


class UpgradeTest(Log):
    """events.jsonl as 0.45.0 can leave it: an event of any size, and an id far ahead from a hand edit."""

    def test_a_huge_old_event_doesnt_take_the_others(self):
        for where, size in (("newest", 3.5 * MB), ("newest", 10 * MB), ("in the middle", 10 * MB)):
            with self.subTest(where=where, size=size):
                small = [line(i) for i in range(500)]
                huge = line(600, detail="h" * int(size))
                self.write(b"".join(small[:250] + [huge] + small[250:]) if where == "in the middle"
                           else b"".join(small) + huge)
                events.setup(self.data)
                got = [e["detail"] for e in self.all()]
                self.assertEqual(len(got), 500)
                self.assertEqual(got[-1], "showing sample-499.jpg")
                self.assertLess(os.path.getsize(self.path()), 5 * MB)

    def test_an_id_far_ahead_doesnt_hide_later_events(self):
        for ahead in (2 ** 53 - 1, int(time.time() * 1000) + 10 * 365 * 86400000):
            with self.subTest(ahead=ahead):
                self.write(line(1) + line(0, id=ahead, detail="from the future"))
                events.setup(self.data)
                for i in range(3):
                    events.add("rotation", "shown", "new %d" % i)
                self.restart()
                got = [e["detail"] for e in self.all()]
                self.assertEqual(got, ["showing sample-1.jpg", "new 0", "new 1", "new 2"])


class ClockTest(Log):
    """The clock is never a reason to drop an event from the file: it can be behind at a start (a Pi without a clock
    battery) or be put back while running (AUG-1774)."""

    def test_a_clock_behind_keeps_every_event(self):
        real = time.time()
        for behind in (2 * 86400, 30 * 86400, real - 946684800):  # 2 days, 30 days, 2000-01-01
            with self.subTest(behind=behind):
                self.write(b"".join(line(i) for i in range(5)))
                with mock.patch.object(events, "time", mock.Mock(time=lambda: real - behind)):
                    self.restart()  # a start before the clock is set
                    events.add("rotation", "shown", "with the clock behind")
                    events._size = events.FILE_MAX + 1  # the next one trims by size
                    events.add("rotation", "shown", "the one that trims")
                    self.assertEqual(len(self.all()), 7)
                self.restart()  # with the right time
                got = [e["detail"] for e in self.all()]
                self.assertEqual(got, ["showing sample-%d.jpg" % i for i in range(5)] +
                                 ["with the clock behind", "the one that trims"])

    def test_a_clock_ahead_keeps_every_event(self):
        real = time.time()
        self.write(b"".join(line(i) for i in range(5)))
        with mock.patch.object(events, "time", mock.Mock(time=lambda: real + 30 * 86400)):
            self.restart()  # a start with the clock 30 days ahead
            self.restart()
            events._trimmed = 0  # and the daily trim
            events.add("rotation", "shown", "with the clock ahead")
        self.assertEqual([e["detail"] for e in self.all()],
                         ["showing sample-%d.jpg" % i for i in range(5)] + ["with the clock ahead"])
        with open(self.path(), encoding="utf-8") as f:
            self.assertEqual(len(f.readlines()), 6)

    def test_old_or_repeated_ids_dont_push_out_real_events(self):
        real = [line(i * 10, detail="real %d" % i) for i in range(100)]
        newest = json.loads(real[-1])["id"]
        for what, extra in (("100 lines from 1970", [line(0, id=1000 + i) for i in range(100)]),
                            ("the newest id again", [line(0, id=newest, detail="the same id")])):
            with self.subTest(what=what):
                self.write(b"".join(real + extra))
                events.setup(self.data)
                self.assertEqual([e["detail"] for e in self.all()], ["real %d" % i for i in range(100)])

    def test_ids_near_2_52_dont_hide_new_events(self):
        for what, extra in (("a pair just under", [line(0, id=2 ** 52 - 2), line(0, id=2 ** 52 - 1)]),
                            ("a block over", [line(0, id=2 ** 52 + 10 * i) for i in range(1000)])):
            with self.subTest(what=what):
                self.write(line(1) + b"".join(extra))
                self.restart()
                for run in range(3):
                    for i in range(3):
                        events.add("rotation", "shown", "new %d.%d" % (run, i))
                    self.restart()
                new = [e["detail"] for e in self.all() if e["detail"].startswith("new ")]
                self.assertEqual(new, ["new %d.%d" % (r, i) for r in range(3) for i in range(3)])

    def test_a_clock_ahead_then_corrected_keeps_every_event(self):
        real = time.time()
        self.write(b"".join(line(i) for i in range(5)))
        with mock.patch.object(events, "time", mock.Mock(time=lambda: real + 9 * 86400)):
            self.restart()  # 9 days ahead
            events.add("rotation", "shown", "ahead 1")
            events.add("rotation", "shown", "ahead 2")
        self.restart()  # the clock is right again
        self.assertEqual([e["detail"] for e in self.all()],
                         ["showing sample-%d.jpg" % i for i in range(5)] + ["ahead 1", "ahead 2"])

    def test_lines_far_ahead_dont_age_out_real_events(self):
        real = [line(i * 10, detail="real %d" % i) for i in range(100)]
        far = int(time.time() * 1000) + 365 * 86400000
        for what, raw in (("one first", line(0, id=far) + b"".join(real)),
                          ("two in a row", b"".join(real) + line(0, id=far) + line(0, id=far + 1))):
            with self.subTest(what=what):
                self.write(raw)
                self.restart()
                self.assertEqual([e["detail"] for e in self.all() if e["detail"].startswith("real")],
                                 ["real %d" % i for i in range(100)])

    def test_a_real_break_still_ages_out(self):
        self.write(b"".join(line(i, id=int((time.time() - 8 * 86400) * 1000) + i) for i in range(5)))
        self.restart()  # after 8 days off
        events.add("rotation", "started", "back")
        events._trimmed = 0  # the daily trim
        events.add("rotation", "shown", "a day later")
        self.assertEqual([e["detail"] for e in self.all()], ["back", "a day later"])

    def test_one_low_id_doesnt_take_the_others(self):
        self.write(b"".join(line(i) for i in range(5)) + line(0, id=5) + line(9))
        events.setup(self.data)
        self.assertEqual([e["detail"] for e in self.all()],
                         ["showing sample-%d.jpg" % i for i in range(5)] + ["showing sample-9.jpg"])


class ReadTest(Log):
    """Reading back costs the same whatever the file's size (AUG-1774)."""

    def test_only_the_end_of_a_big_file_is_read(self):
        with open(self.path(), "wb") as f:
            f.write(b"".join(line(i, detail="%d" % i) for i in range(400000)))
        self.assertGreater(os.path.getsize(self.path()), 40 * MB)
        read = [0]
        real = open

        class Counted:
            def __init__(self, *args, **kw):
                self.f = real(*args, **kw)

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                self.f.close()

            def __getattr__(self, name):
                return getattr(self.f, name)

            def read(self, *args):
                got = self.f.read(*args)
                read[0] += len(got)
                return got

            def readline(self, *args):
                got = self.f.readline(*args)
                read[0] += len(got)
                return got

            def __iter__(self):
                for got in self.f:
                    read[0] += len(got)
                    yield got

        with mock.patch.object(events, "open", Counted, create=True):
            events.setup(self.data)
        self.assertLess(read[0], 6 * MB)
        self.assertEqual(self.all()[-1]["detail"], "399999")

    def test_a_link_to_dev_zero(self):
        os.remove(self.path())
        os.symlink("/dev/zero", self.path())
        code = "from frameart import events; events.setup(%r); print(len(events.since(0)[0]))" % self.data
        got = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
        self.assertEqual(got.stdout.strip(), "0", got.stderr[-500:])


class TrimTest(Log):
    def test_the_event_that_trims_is_kept(self):
        before = events.add("rotation", "shown", "before")
        events._trimmed = time.time() - 2 * 86400  # a day has passed
        e = events.add("rotation", "shown", "the one that trims")
        self.assertIn(e["id"], [x["id"] for x in events.since(before["id"])[0]])
        self.assertIn(e["id"], [x["id"] for x in self.all()])


class ApiTest(Temp, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.rot = self.rotation()
        self.rot._put = mock.AsyncMock()
        self.client = TestClient(TestServer(api.app(self.rot)))
        await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()

    async def get(self, path):
        r = await self.client.get(path, headers=KEY)
        self.assertEqual(r.status, 200)
        return json.loads(await r.text())

    async def test_export_and_events_with_damaged_lines(self):
        for what, raw in DAMAGED.items():
            with self.subTest(what=what):
                with open(os.path.join(self.data, "events.jsonl"), "wb") as f:
                    f.write(raw)
                events.setup(self.data)
                for got in ((await self.get("/events?since=0"))["events"], await self.get("/events/export")):
                    self.assertIn("showing sample-2.jpg", [e["detail"] for e in got])

    async def test_the_event_that_trims_is_in_get_events(self):
        before = events.add("rotation", "shown", "before")
        events._trimmed = time.time() - 2 * 86400
        r = await self.client.post("/event", json={"events": [{"kind": "hidden", "detail": "trims", "n": "t-1"}]},
                                   headers=KEY)
        self.assertEqual(r.status, 200)
        got = (await self.get("/events?since=%d" % before["id"]))["events"]
        self.assertEqual([e["detail"] for e in got], ["trims"])

    async def test_n(self):
        """n is Frame TV's own id (a text), to take an event sent again once. An n that isn't a short text is taken
        without that, and isn't kept."""
        sent = [{"kind": "a", "n": [1, 2]}, {"kind": "b", "n": {"x": 1}}, {"kind": "c", "n": "x" * 10000},
                {"kind": "d", "n": "tv-1"}, {"kind": "d", "n": "tv-1"}, {"kind": "e", "n": 17}, {"kind": "e", "n": 17},
                {"kind": "f", "n": True}, {"kind": "g"}, {"kind": "g"}]
        for _ in range(2):
            r = await self.client.post("/event", json={"events": sent}, headers=KEY)
            self.assertEqual(r.status, 200)
        kinds = [e["kind"] for e in events.since(0)[0] if e["source"] == "app"]
        self.assertEqual(sorted(kinds), sorted("aabbccdeeeeffgggg"))

    async def test_a_key_across_the_cut(self):
        """kind and detail are cut after the key is masked: no part of it reaches the file (AUG-1774)."""
        k = fakes.FAKE_KEY
        sent = [{"kind": "k" * 30 + k, "detail": "d" * 290 + k}, {"kind": "x", "detail": "d" * 1995 + k}]
        r = await self.client.post("/event", json={"events": sent}, headers=KEY)
        self.assertEqual(r.status, 200)
        with open(os.path.join(self.data, "events.jsonl"), encoding="utf-8") as f:
            stored = f.read()
        export = await (await self.client.get("/events/export", headers=KEY)).text()
        for where, text in (("events.jsonl", stored), ("/events/export", export)):
            with self.subTest(where=where):
                assert_no_part(self, k, text)

    async def test_what_frame_tv_sends(self):
        sent = [{"at": int(time.time() * 1000) - 600000, "kind": "k" * 40, "detail": "ø" * 300, "n": "%d-%d" % (i, i)}
                for i in range(100)]
        r = await self.client.post("/event", json={"events": sent}, headers=KEY)
        self.assertEqual(r.status, 200)
        got = [e for e in events.since(0)[0] if e["source"] == "app"]
        self.assertEqual(len(got), 100)
        self.assertEqual(got[0]["detail"], "ø" * 300)
        self.assertEqual(got[0]["kind"], "k" * 40)

    async def test_settings_with_a_big_value(self):
        r = await self.client.post("/settings", json={"categories_off": ["c" * 500000]}, headers=KEY)
        self.assertEqual(r.status, 200)
        self.assertLess(os.path.getsize(os.path.join(self.data, "events.jsonl")), 10000)


class MqttTest(Temp):
    def test_payload_is_cut_before_it_is_logged(self):
        device = mqtt.Device(self.rotation(), {})
        big = "p" * MB
        for topic in ("frame_art/category/set", "frame_art/interval_minutes/set", "frame_art/" + "n" * 10000 + "/set"):
            with self.subTest(topic=topic[:40]):
                with self.assertLogs(level="INFO") as logged:
                    device.command(topic, big)
                for record in logged.records:
                    self.assertLess(len(record.getMessage()), 1000)
        for e in events.since(0)[0]:
            self.assertLess(len(e["detail"]) + len(e["kind"]) + len(e["why"]), 1000)
        self.assertLess(os.path.getsize(os.path.join(self.data, "events.jsonl")), 10000)


class MqttKeyTest(Temp):
    KEY = "FAKE-MQTT-KEY-000000000000000000"  # 32 characters, as api_key makes them

    def test_a_key_across_the_cut(self):
        """The topic, payload and error are masked before they're cut: no part of the key is left (AUG-1774)."""
        self.addCleanup(redact.hide, redact._key)
        redact.hide(self.KEY)
        device = mqtt.Device(self.rotation(), {})
        with self.assertLogs(level="INFO") as logged:
            device.command("frame_art/category/set", "y" * 68 + self.KEY + "z")
            device.command("frame_art/interval_minutes/set", "y" * 68 + self.KEY + "z")
            device.command("frame_art/" + "t" * 70 + self.KEY + "/set", "x")
        for where, text in (("the log", "\n".join(r.getMessage() for r in logged.records)),
                            ("the events", json.dumps(events.since(0)[0], ensure_ascii=False))):
            with self.subTest(where=where):
                assert_no_part(self, self.KEY, text)


def assert_no_part(test, key, text):
    """Not even 8 characters of the key in a row."""
    for i in range(len(key) - 7):
        test.assertNotIn(key[i:i + 8], text, "part of the key: %s" % key[i:i + 8])


class UploadTest(Temp, unittest.IsolatedAsyncioTestCase):
    """A picture whose file name isn't UTF-8 goes up once and is remembered: the event log after the upload doesn't
    stop the change halfway (AUG-1774)."""

    def rotation(self, **more):  # no morning picture or tonight: a change takes one from the rotation at any hour
        return super().rotation(**dict({"morning": False, "tonight": False}, **more))

    async def test_file_name_that_isnt_utf8(self):
        with open(os.path.join(self.data, "token.txt"), "w") as f:
            f.write(fake_tv.TOKEN)
        folder = os.fsencode(self.pictures)
        shutil.copyfile(os.path.join(folder, b"sample-1.jpg"), os.path.join(folder, b"bild-\xe9.jpg"))
        for name in os.listdir(self.pictures):
            if name.startswith("sample-"):
                os.remove(os.path.join(self.pictures, name))
        tv = fake_tv.FakeTV()
        await tv.start()
        try:
            rot = self.rotation()
            self.assertTrue(await rot.change(art_mode=True))
        finally:
            await tv.stop()
        self.assertEqual(len(tv.uploads), 1)
        self.assertEqual([u["key"] for u in rot.state["uploaded"]], ["My pictures:" + os.fsdecode(b"bild-\xe9.jpg")])
        self.assertIn("bild-\ufffd.jpg", [e["detail"] for e in events.since(0)[0] if e["kind"] == "shown"][-1])
        with open(os.path.join(self.data, "events.jsonl"), "rb") as f:
            f.read().decode("utf-8")


if __name__ == "__main__":
    unittest.main()
