"""Follow the music (AUG-1495): what Spotify plays, read from Home Assistant, without a Spotify token of our own.

In the add-on, Home Assistant is the Supervisor's proxy (homeassistant_api: true in config.yaml); outside it, ha_url and
ha_token in the options. The player is the first media_player.spotify* (Spotify or SpotifyPlus) that plays.
"""
import json
import logging
import os
import re
import urllib.request

from . import net

log = logging.getLogger(__name__)

PLAYER = "media_player.spotify"
PLAYERS_SECONDS = 3600  # the list of players is looked up again this often
NOT_KNOWN = ("", "unknown", "unavailable")  # what an entity says when Home Assistant has no answer for it (a restart)
BIG = ("ab67616d0000b273", "ab67616d000082c1")  # Spotify's 640 px cover id, and the same cover at 2000 px
TOKEN = re.compile(r"[!-~]+")  # a line break or a space would go into the request's headers, and their errors
# The covers taken: Spotify's CDN, and Home Assistant's own picture of a player (its entity_picture), with the token
SPOTIFY_COVER = re.compile(r"https://i\.scdn\.co/image/[0-9A-Za-z]+")
HA_COVER = re.compile(r"/api/media_player_proxy/media_player\.[a-z0-9_]+(\?[A-Za-z0-9_.~%=&-]*)?")
OFF = "Home Assistant isn't available (homeassistant_api, or ha_url and ha_token)"


def taken(cover):
    return isinstance(cover, str) and bool(SPOTIFY_COVER.fullmatch(cover) or HA_COVER.fullmatch(cover))


class HomeAssistant:
    def __init__(self, cfg):
        token = os.environ.get("SUPERVISOR_TOKEN")
        if token:
            self.url, name = "http://supervisor/core", "SUPERVISOR_TOKEN"
        else:
            self.url, token, name = (cfg.get("ha_url") or "").rstrip("/"), cfg.get("ha_token"), "ha_token"
        self.token = token.strip() if isinstance(token, str) else ""
        if self.url and not TOKEN.fullmatch(self.token):
            log.warning("%s is empty or has a character a token can't have (a line break, a space): Follow the music "
                        "and the rest from Home Assistant are off", name)
            self.url = self.token = ""
        self.players, self.players_at = [], 0
        self.last_cover = (None, None)  # (url, bytes): the next song on the album needs no download
        self.refused = None  # the last cover not taken, said once

    def ready(self):
        return bool(self.url and self.token)

    def _request(self, path, **kw):
        if not self.ready():
            raise RuntimeError(OFF)
        req = urllib.request.Request(self.url + path, **kw)
        req.add_unredirected_header("Authorization", "Bearer " + self.token)  # not sent on where a redirect points
        return req

    def get(self, path, timeout=10):
        req = self._request(path)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()

    def state(self, entity_id):
        return json.loads(self.get("/api/states/" + entity_id))


    def post(self, path, data):
        req = self._request(path, data=json.dumps(data).encode(), method="POST",
                            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read() or b"null")

    def call(self, domain, service, data):
        return self.post("/api/services/%s/%s" % (domain, service), data)

    def template(self, text):
        """What Home Assistant makes of a template, as text."""
        req = self._request("/api/template", data=json.dumps({"template": text}).encode(), method="POST",
                            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.read().decode()


    def _players(self, now):
        if not self.players or now - self.players_at > PLAYERS_SECONDS:
            states = json.loads(self.get("/api/states", timeout=30))
            self.players = sorted(s["entity_id"] for s in states if s["entity_id"].startswith(PLAYER))
            self.players_at = now
        return self.players

    def home(self, entity):
        """Someone at home, from home_entity: a zone counts the people in it, a person or device_tracker is "home", a
        group, binary_sensor or input_boolean "on" (or "home"). Without an entity, always. None when the entity has no
        state (unknown, unavailable): that isn't "away"."""
        if not entity:
            return True
        state = self.state(entity)["state"]
        if state in NOT_KNOWN:
            return None
        if entity.startswith("zone."):
            return state.isdigit() and int(state) > 0
        return state in ("home", "on")

    def playing(self, now):
        """{key, album, artist, title, cover, entity} for what plays, or None."""
        for entity in self._players(now):
            s = self.state(entity)
            a = s.get("attributes") or {}
            if s.get("state") != "playing" or a.get("media_content_type") not in (None, "music"):
                continue
            covers = [c for c in (a.get("sp_nowplaying_image_url"), a.get("entity_picture")) if c]
            cover = next((c for c in covers if taken(c)), covers[0] if covers else "")  # one we take, if any
            # one picture per song: Spotify's track id, or the title where there's none
            track = a.get("media_content_id") or ""
            key = track.rsplit(":", 1)[-1] if track.startswith("spotify:") else "%s/%s" % (a.get("media_title"),
                                                                                         a.get("media_artist"))
            return {"key": "music:" + key, "album": a.get("media_album_name") or a.get("media_title") or "",
                    "artist": a.get("media_artist") or "", "title": a.get("media_title") or "", "cover": cover,
                    "entity": entity}
        return None

    def cover(self, url):
        """The cover's bytes, as big as Spotify has it; a path from Home Assistant (entity_picture) goes through it."""
        if self.last_cover[0] == url:
            return self.last_cover[1]
        data = self._cover(url)
        self.last_cover = (url, data)
        return data

    def _cover(self, url):
        if HA_COVER.fullmatch(url or ""):  # net: within its limits, and the token isn't sent on to another origin
            if not self.ready():
                raise RuntimeError(OFF)
            return net.request(self.url + url, headers={"Authorization": "Bearer " + self.token}, timeout=30)[1]
        if not SPOTIFY_COVER.fullmatch(url or ""):
            if url != self.refused:  # without the query: Home Assistant's access token can be in it
                log.info("Follow the music: no cover from %.200r, only Spotify's or Home Assistant's own",
                         str(url).split("?")[0])
                self.refused = url
            raise net.Refused("not a cover from Spotify or Home Assistant")
        if url.startswith("https://i.scdn.co/image/" + BIG[0]):
            try:
                return net.get(url.replace(BIG[0], BIG[1]), timeout=30)
            except Exception:
                pass
        return net.get(url, timeout=30)
