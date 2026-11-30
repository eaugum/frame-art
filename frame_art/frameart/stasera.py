"""Stasera (stasera.app), for the poster of tonight's show. The add-on is linked once like a TV: a code from
POST /tv/pair/start, approved on the phone, and the token stays in stasera_token.txt next to the TV's token.
"""
import asyncio
import json
import logging
import os
import time
import urllib.error

from . import net

log = logging.getLogger(__name__)

POLL_SECONDS = 3


class Unlinked(Exception):
    """No token, or Stasera no longer takes it (unlinked on the phone)."""


class Stasera:
    def __init__(self, url, data_dir, name="Frame Art"):
        self.base = (url or "").rstrip("/")
        self.token_path = os.path.join(data_dir, "stasera_token.txt")
        try:  # 0.45.0 wrote it readable by all (AUG-1783)
            os.chmod(self.token_path, 0o600)
        except OSError:
            pass  # not linked
        self.name = name
        self.pairing = None  # {code, url, expiresAt} while a code waits for approval
        self._poller = None

    @property
    def on(self):
        return bool(self.base)

    def token(self):
        try:
            with open(self.token_path) as f:
                return f.read().strip() or None
        except OSError:
            return None

    def state(self):
        if not self.on:
            return "off"
        if self.token():
            return "linked"
        return "pairing" if self.pairing else "unlinked"

    def _request(self, method, path, body=None, auth=True):
        headers = {"User-Agent": net.USER_AGENT, "Accept": "application/json"}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        if auth:
            token = self.token()
            if not token:
                raise Unlinked()
            headers["Authorization"] = "Bearer " + token
        try:  # net: the token stays on Stasera's origin, even through a redirect
            status, raw = net.request(self.base + path, data, method, headers, timeout=30, limit=net.JSON_LIMIT)
            return status, net.parse(raw or b"null")
        except urllib.error.HTTPError as e:
            if e.code == 401 and auth:
                log.warning("Stasera no longer takes the token; link again from the add-on's page")
                self.unlink()
                raise Unlinked()
            try:
                return e.code, json.loads(e.read() or b"null")
            except ValueError:
                return e.code, None

    # MARK: - Linking

    async def link(self):
        """A new code; the add-on's page shows it until it's approved on the phone or runs out."""
        try:
            status, j = await asyncio.to_thread(self._request, "POST", "/tv/pair/start",
                                                {"name": self.name, "type": "homeassistant"}, False)
        except Exception as e:  # DNS, no route, TLS
            raise RuntimeError("no answer from %s (%s)" % (self.base, e))
        if status == 429:
            raise RuntimeError("Stasera is busy, try again in a minute")
        if status != 200 or not isinstance(j, dict) or not j.get("secret"):
            raise RuntimeError("%s/tv/pair/start answered %s; stasera_url should be https://www.stasera.app"
                               % (self.base, status))
        url = j.get("url")  # a link on the add-on's page: https or none, never javascript: or data:
        url = url if isinstance(url, str) and url.isprintable() and url.lower().startswith("https://") else None
        code = "".join(c for c in str(j["code"]) if c.isprintable())  # shown and logged: no line breaks
        self.pairing = {"code": code, "url": url, "expiresAt": j["expiresAt"]}
        if self._poller:
            self._poller.cancel()
        self._poller = asyncio.create_task(self._poll(j["secret"], j["expiresAt"]))
        log.info("Stasera: approve code %s at %s", code, url or "Stasera")
        return self.pairing

    async def _poll(self, secret, expires_at):
        try:
            while time.time() * 1000 < expires_at:
                await asyncio.sleep(POLL_SECONDS)
                try:
                    status, j = await asyncio.to_thread(self._request, "POST", "/tv/pair/poll", {"secret": secret},
                                                        False)
                except Exception as e:
                    log.info("Stasera: couldn't ask about the code (%s)", e)
                    continue
                if status == 200 and j and j.get("status") == "approved" and j.get("token"):
                    from .service import _write  # service imports this module
                    _write(self.token_path, j["token"])  # whole or not at all, and only for the add-on (0600)
                    log.info("Stasera: linked")
                    return
                if status == 410:
                    break
            log.info("Stasera: the code ran out")
        finally:
            if self._poller is asyncio.current_task():  # not one that a newer link() or an unlink() replaced
                self.pairing = None
                self._poller = None

    def unlink(self):
        """Forgets the token and any code waiting for approval. Also called from a worker thread (a 401)."""
        poller, self.pairing, self._poller = self._poller, None, None
        if poller:
            try:
                poller.get_loop().call_soon_threadsafe(poller.cancel)
            except RuntimeError:  # the loop is closed
                pass
        try:
            os.remove(self.token_path)
        except OSError:
            pass

    # MARK: - What we watch

    def ask(self, url):
        """An address on Stasera, as the linked add-on. Raises Unlinked."""
        if not self.on or not url.startswith(self.base + "/"):
            raise RuntimeError("not an address on Stasera: %s" % url)
        path = url[len(self.base):]
        status, j = self._request("GET", path)
        if status != 200:
            raise RuntimeError("Stasera answered %s to %s" % (status, path))
        return j

    def image(self, path, size="original"):
        """The address of a picture, from a path in an answer."""
        return "%s/tv/img/%s%s" % (self.base, size, path)

    def titles(self, lists):
        """Titles from Stasera's lists: watching, wantToStart and movies (/tv/home) and recommendations, each
        {kind, titleId, title, year, backdropPath, textlessBackdropPath?, logoPath?, list}. Raises Unlinked."""
        out = []
        home = [l for l in lists if l in ("watching", "wantToStart", "movies")]
        if home:
            status, j = self._request("GET", "/tv/home?parts=" + ",".join(home))
            if status != 200 or not j:
                raise RuntimeError("Stasera answered %s" % status)
            for l in home:
                out += [dict(t, list=l) for t in j.get(l) or []]
        if "recommendations" in lists:
            status, j = self._request("GET", "/tv/recommendations")
            if status != 200 or not j:
                raise RuntimeError("Stasera answered %s" % status)
            out += [dict(t, list="recommendations") for t in j.get("items") or []]
        return out

    def upcoming(self, today, days=1):
        """What's coming from `today` (the TV's date, YYYY-MM-DD) and `days` on: episodes and films, each with its
        date. Raises Unlinked."""
        status, j = self._request("GET", "/tv/upcoming?today=%s&days=%d" % (today, days))
        if status != 200 or not j:
            raise RuntimeError("Stasera answered %s" % status)
        return j.get("items") or []

    # MARK: - Tonight

    def tonight(self):
        """Stasera's "Tonight", first the one to watch: shows with the next episode, and movies. Raises Unlinked."""
        status, j = self._request("GET", "/tv/tonight")
        if status != 200 or not j:
            raise RuntimeError("Stasera answered %s" % status)
        items = j.get("items") or []
        # /tv/home has the backdrop without text and the logo; /tv/tonight doesn't
        extra = {}
        try:
            status, h = self._request("GET", "/tv/home?parts=watching,movies")
            if status == 200 and h:
                for w in (h.get("watching") or []) + (h.get("movies") or []):
                    extra[(w.get("kind"), w.get("titleId"))] = w
        except Unlinked:
            raise
        except Exception as e:
            log.info("Stasera: no logos (%s)", e)
        for it in items:
            w = extra.get((it.get("kind"), it.get("titleId"))) or {}
            for k in ("textlessBackdropPath", "logoPath"):
                if w.get(k) and not it.get(k):
                    it[k] = w[k]
        return items
