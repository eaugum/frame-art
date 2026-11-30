"""AUG-1780: what Home Assistant, Stasera and the network hand the add-on. Home Assistant's token is checked at the
start and is never in an answer, an event or the log; a cover comes only from Spotify's CDN or Home Assistant's own
picture of a player, and the token never follows a redirect elsewhere; Stasera's pairing link is https or nothing; the
Stasera token is the owner's only (0600) whatever the umask; and 172.30.32.2 skips the key only under the Supervisor."""
import contextlib
import importlib
import io
import logging
import os
import stat
import time
import unittest
from unittest import mock

from aiohttp import web_request
from aiohttp.test_utils import TestClient, TestServer
from PIL import Image

import fakes
from frameart import api, events, music, net, stasera
from frameart import tv as tvmod
from test_net import PUBLIC, Servers, moved
from test_smoke import Temp

KEY = {"Authorization": "Bearer " + fakes.FAKE_KEY}
SECRET = "FAKE-HA-TOKEN-1780"  # in every bad token: it must be nowhere afterwards
PICTURE_TOKEN = "FAKEPICTURETOKEN1780"  # Home Assistant's access token in a picture's address
COVER = "/api/media_player_proxy/media_player.spotify_me?token=%s&cache=abc123" % PICTURE_TOKEN
SPOTIFY = "https://i.scdn.co/image/ab67616d0000b273" + "0123456789abcdef01234567"


def jpeg():
    out = io.BytesIO()
    Image.new("RGB", (64, 64), (200, 30, 30)).save(out, "JPEG")
    return out.getvalue()


class TokenTest(Temp, unittest.IsolatedAsyncioTestCase):
    def test_a_bad_token_turns_home_assistant_off(self):
        for bad in ("", "  ", SECRET + "\r\nX-Injected: 1", SECRET + "\nmore", SECRET + "\x00", SECRET + "\x7f",
                    "FAKE HA TOKEN 1780", "FAKE-HÅ-TOKEN-1780", None, 1780):
            with self.subTest(token=bad):
                with self.assertLogs("frameart.music", "WARNING") as logged:
                    ha = music.HomeAssistant({"ha_url": fakes.FAKE_HA, "ha_token": bad})
                self.assertFalse(ha.ready())
                self.assertNotIn("1780", "\n".join(logged.output))

    def test_a_bad_supervisor_token_too(self):
        os.environ["SUPERVISOR_TOKEN"] = SECRET + "\n0000"
        with self.assertLogs("frameart.music", "WARNING") as logged:
            ha = music.HomeAssistant({})
        self.assertFalse(ha.ready())
        self.assertNotIn(SECRET, "\n".join(logged.output))

    def test_a_good_token(self):
        ha = music.HomeAssistant({"ha_url": fakes.FAKE_HA, "ha_token": fakes.FAKE_TOKEN + "\n"})  # a tool's newline
        self.assertTrue(ha.ready())
        self.assertEqual(ha.token, fakes.FAKE_TOKEN)
        self.assertFalse(music.HomeAssistant({"ha_url": "", "ha_token": ""}).ready())  # no Home Assistant: no word

    def test_home_assistant_off_isnt_asked(self):
        with self.assertLogs("frameart.music", "WARNING"):
            ha = music.HomeAssistant({"ha_url": fakes.FAKE_HA, "ha_token": SECRET + "\n1"})
        fake = fakes.FakeUrlopen({})
        with mock.patch("urllib.request.urlopen", fake), mock.patch.object(net, "request") as request:
            for ask in (lambda: ha.get("/api/states"), lambda: ha.call("light", "turn_on", {}),
                        lambda: ha.template("{{ 1 }}"), lambda: ha.cover(COVER)):
                with self.assertRaises(RuntimeError) as e:
                    ask()
                self.assertIn("Home Assistant isn't available", str(e.exception))
        self.assertEqual(fake.requests, [])
        request.assert_not_called()

    async def test_tv_on_without_home_assistant_says_so(self):
        with self.assertLogs("frameart.music", "WARNING"):
            rot = self.rotation(ha_url=fakes.FAKE_HA, ha_token=SECRET + "\n1")
        rot._mac = mock.Mock(return_value="AA:BB:CC:DD:EE:FF")
        client = TestClient(TestServer(api.app(rot)))
        await client.start_server()
        try:
            with mock.patch.object(tvmod, "powered_on", return_value=False):
                r = await client.post("/tv/on", headers=KEY)
            error = (await r.json())["error"]
        finally:
            await client.close()
        self.assertEqual(r.status, 503)
        self.assertIn("Home Assistant isn't available", error)
        self.assertNotIn("url type", error)
        rot._mac.assert_not_called()

    async def test_the_token_is_never_in_an_answer_an_event_or_the_log(self):
        """SA14: POST /tv/on with a line break in ha_token answered, stored and logged it in a ValueError."""
        for token in (SECRET + "\n", SECRET + "\r\nX-Injected: 1"):
            with self.subTest(token=token), self.assertLogs(level="DEBUG") as logged:
                logging.getLogger(__name__).debug("start")
                rot = self.rotation(ha_url=fakes.FAKE_HA, ha_token=token)  # nothing listens there
                rot._mac = lambda: "AA:BB:CC:DD:EE:FF"
                client = TestClient(TestServer(api.app(rot)))
                await client.start_server()
                try:
                    with mock.patch.object(tvmod, "powered_on", return_value=False):
                        r = await client.post("/tv/on", headers=KEY)
                    answer = await r.text()
                    shown = await (await client.get("/events", headers=KEY)).text()
                finally:
                    await client.close()
            self.assertEqual(r.status, 503)
            with open(os.path.join(self.data, "events.jsonl"), encoding="utf-8") as f:
                stored = f.read()
            for what, text in (("the answer", answer), ("events.jsonl", stored), ("/events", shown),
                               ("the log", "\n".join(logged.output))):
                self.assertNotIn(SECRET, text, what)


class CoverTest(Temp, Servers):
    def setUp(self):
        Temp.setUp(self)
        Servers.setUp(self)
        self.elsewhere = self.server(PUBLIC, {"/x.jpg": (200, {}, jpeg()), "/api/states/sensor.x": (
            200, {}, b'{"state": "on"}')})
        self.home = self.server(routes={
            "/api/media_player_proxy/media_player.spotify_me": (200, {}, jpeg()),
            "/api/media_player_proxy/media_player.spotify_moved": moved(self.elsewhere.url + "/x.jpg"),
            "/api/camera_proxy/camera.door": (200, {}, jpeg()),
            "/api/states/sensor.x": moved(self.elsewhere.url + "/api/states/sensor.x")})
        self.ha = music.HomeAssistant({"ha_url": self.home.url, "ha_token": fakes.FAKE_TOKEN})

    def test_home_assistants_picture_of_the_player(self):
        self.assertEqual(self.ha.cover(COVER)[:2], b"\xff\xd8")
        self.assertEqual(self.home.asked, [(COVER, "Bearer " + fakes.FAKE_TOKEN)])

    def test_spotifys_cover_at_2000_px(self):
        with mock.patch.object(net, "get", return_value=b"jpeg") as get:
            self.assertEqual(self.ha.cover(SPOTIFY), b"jpeg")
        get.assert_called_once_with(SPOTIFY.replace(music.BIG[0], music.BIG[1]), timeout=30)
        self.assertEqual(self.home.asked, [])

    def test_a_foreign_cover_is_not_fetched(self):
        for url in ("https://covers.attacker.example/x.jpg", "https://i.scdn.co.attacker.example/image/ab67",
                    "http://i.scdn.co/image/ab67616d0000b273", "file:///etc/hostname", "ftp://127.0.0.1/x.jpg",
                    self.elsewhere.url + "/x.jpg", "/api/camera_proxy/camera.door?token=" + PICTURE_TOKEN,
                    "/api/media_player_proxy/../camera_proxy/camera.door",
                    "/api/media_player_proxy/media_player.spotify_me/../../camera_proxy/camera.door", "", None):
            with self.subTest(url=url), mock.patch.object(net, "get", return_value=jpeg()) as get:
                try:
                    got = self.ha.cover(url)
                except Exception:
                    got = None
                self.assertIsNone(got and "a picture")
                get.assert_not_called()
        self.assertEqual(self.home.asked, [])
        self.assertEqual(self.elsewhere.asked, [])

    def test_a_refused_cover_is_logged_once_without_its_query(self):
        url = "/api/camera_proxy/camera.door?token=" + PICTURE_TOKEN
        with self.assertLogs("frameart.music", "INFO") as logged:
            for _ in range(3):
                with self.assertRaises(Exception):
                    self.ha.cover(url)
        said = "\n".join(logged.output)
        self.assertEqual(said.count("/api/camera_proxy/camera.door"), 1)
        self.assertNotIn(PICTURE_TOKEN, said)

    def test_the_token_doesnt_follow_a_redirect_elsewhere(self):
        for ask in (lambda: self.ha.cover("/api/media_player_proxy/media_player.spotify_moved"),
                    lambda: self.ha.state("sensor.x")):
            try:
                ask()
            except Exception:
                pass  # not followed is fine too; what matters is the token
        self.assertEqual([a for a in self.elsewhere.asked if a[1]], [], "the token went elsewhere")

    def test_a_cover_not_taken_falls_back_to_the_other(self):
        other = "https://image-cdn-ak.spotifycdn.com/image/ab67616d0000b2730123"
        for attributes, want in [({"sp_nowplaying_image_url": other, "entity_picture": COVER}, COVER),
                                 ({"sp_nowplaying_image_url": SPOTIFY, "entity_picture": COVER}, SPOTIFY),
                                 ({"sp_nowplaying_image_url": SPOTIFY, "entity_picture": other}, SPOTIFY),
                                 ({"entity_picture": other}, other), ({}, "")]:
            with self.subTest(**attributes):
                player = {"entity_id": "media_player.spotify_me", "state": "playing",
                          "attributes": dict(attributes, media_content_id="spotify:track:abc")}
                fake = fakes.FakeUrlopen({"/api/states": [player], "/api/states/media_player.spotify_me": player})
                ha = music.HomeAssistant({"ha_url": fakes.FAKE_HA, "ha_token": fakes.FAKE_TOKEN})
                with mock.patch("urllib.request.urlopen", fake):
                    self.assertEqual(ha.playing(now=1000)["cover"], want)

    def test_the_music_picture(self):
        rot = self.rotation(ha_url=self.home.url, ha_token=fakes.FAKE_TOKEN)
        song = {"key": "music:abc", "title": "Song", "artist": "Artist", "album": "Album"}
        rot.music = dict(song, cover=COVER)
        self.assertEqual(rot.make_music()[2], "music:abc")
        rot.music = dict(song, cover="/api/camera_proxy/camera.door")
        self.assertIsNone(rot.make_music() and "a picture")  # no cover: no music picture, as before
        self.assertEqual([a[0] for a in self.home.asked], [COVER])
        with open(os.path.join(self.data, "events.jsonl"), encoding="utf-8") as f:
            self.assertNotIn("camera", f.read())


class PairingTest(Temp, unittest.IsolatedAsyncioTestCase):
    async def link(self, url):
        st = stasera.Stasera("https://www.stasera.app", self.data)
        answer = {"secret": "FAKE-SECRET", "code": "ABCD", "url": url, "expiresAt": time.time() * 1000 + 60000}
        with mock.patch.object(st, "_request", return_value=(200, answer)), \
                mock.patch.object(st, "_poll", mock.AsyncMock()):
            return (await st.link())["url"]

    async def test_only_an_https_link(self):
        for url in ("javascript:alert(document.cookie)", " javascript:alert(1)", "JaVaScRiPt:alert(1)",
                    "data:text/html,<script>alert(1)</script>", "http://www.stasera.app/pair?code=ABCD",
                    "//www.stasera.app/pair", "", None, {"href": "https://www.stasera.app"}):
            with self.subTest(url=url):
                self.assertIsNone(await self.link(url))
        for url in ("https://www.stasera.app/pair?code=ABCD", "HTTPS://www.stasera.app/pair"):
            self.assertEqual(await self.link(url), url)

    async def test_control_characters_in_the_pairing(self):
        st = stasera.Stasera("https://www.stasera.app", self.data)
        answer = {"secret": "FAKE-SECRET", "code": "AB\nCD\x1b[2J", "expiresAt": time.time() * 1000 + 60000}
        for url in ("https://www.stasera.app/pair\njavascript:alert(1)", "https://www.stasera.app/\r\nX: 1",
                    "https://www.stasera.app/pair\x00", "https://www.stasera.app/pair\u2028x"):
            with self.subTest(url=url), self.assertLogs("frameart.stasera", "INFO") as logged, \
                    mock.patch.object(st, "_request", return_value=(200, dict(answer, url=url))), \
                    mock.patch.object(st, "_poll", mock.AsyncMock()):
                p = await st.link()
                self.assertIsNone(p["url"])
                self.assertEqual(p["code"], "ABCD[2J")
                for r in logged.records:
                    self.assertTrue(r.getMessage().isprintable(), r.getMessage())

    def test_the_page_links_only_https(self):
        self.assertIn('/^https:\\/\\//i.test(p.url)', api.PAGE)


class TokenFileTest(Temp, unittest.IsolatedAsyncioTestCase):
    async def poll(self, st):
        async def answered(*a, **kw):
            return 200, {"status": "approved", "token": "FAKE-STASERA-TOKEN"}
        with mock.patch.object(stasera, "POLL_SECONDS", 0), mock.patch.object(stasera.asyncio, "to_thread", answered):
            await st._poll("FAKE-SECRET", time.time() * 1000 + 60000)

    async def test_the_owners_only_whatever_the_umask(self):
        for umask in (0o022, 0o000):
            with self.subTest(umask=oct(umask)):
                st = stasera.Stasera("https://www.stasera.app", self.data)
                st.unlink()
                was = os.umask(umask)
                try:
                    await self.poll(st)
                finally:
                    os.umask(was)
                self.assertEqual(st.token(), "FAKE-STASERA-TOKEN")
                self.assertEqual(stat.S_IMODE(os.stat(st.token_path).st_mode), 0o600)

    def test_an_older_file_is_made_private_at_the_start(self):
        path = os.path.join(self.data, "stasera_token.txt")
        was = os.umask(0)
        try:
            with open(path, "w") as f:
                f.write("FAKE-STASERA-TOKEN")
            os.chmod(path, 0o666)
        finally:
            os.umask(was)
        stasera.Stasera("https://www.stasera.app", self.data)
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)


class IngressTest(Temp, unittest.IsolatedAsyncioTestCase):
    """172.30.32.2 is the Supervisor only under the Supervisor; run on its own, anyone may have that address."""

    async def ask(self, supervisor, from_supervisor=True):
        rot = self.rotation()
        if supervisor:
            os.environ["SUPERVISOR_TOKEN"] = "FAKE-SUPERVISOR-0000"
        was = api.INGRESS
        importlib.reload(api)  # INGRESS is read at the start
        try:
            client = TestClient(TestServer(api.app(rot)))
            await client.start_server()
            peer = mock.patch.object(web_request.BaseRequest, "remote", property(lambda r: "172.30.32.2")) \
                if from_supervisor else contextlib.nullcontext()
            try:
                with peer:
                    return (await client.get("/")).status, (await client.get("/status")).status
            finally:
                await client.close()
        finally:
            os.environ.pop("SUPERVISOR_TOKEN", None)
            importlib.reload(api)
            api.INGRESS = was

    async def test_under_the_supervisor(self):
        self.assertEqual(await self.ask(supervisor=True), (200, 200))

    async def test_on_its_own_the_address_needs_the_key(self):
        self.assertEqual(await self.ask(supervisor=False), (200, 401))

    async def test_another_address_needs_the_key_anyway(self):
        self.assertEqual(await self.ask(supervisor=True, from_supervisor=False), (200, 401))


if __name__ == "__main__":
    unittest.main()
