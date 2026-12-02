"""AUG-1779: Frame Art doesn't trust whoever answers on the TV's address. Calls to the TV don't follow redirects (A38,
SA32), the picture goes to tv_host whatever address the TV's answer names (SA30), and the TV's id (its wifiMac on port
8001) is remembered the first time, so another device there gets neither the token nor the picture (SA31), until
"This is my TV" (POST /tv/accept) accepts it. Against the fake TV, with something else listening at 127.0.0.2."""
import asyncio
import io
import json
import os
import unittest
from unittest import mock

from aiohttp.test_utils import TestClient, TestServer
from PIL import Image

import fake_tv
import fakes
from frameart import api, net
from frameart import tv as tvmod
from test_smoke import Temp

MAC = "7c:64:56:aa:bb:3e"  # the TV Frame Art knows
OTHER = "02:00:00:00:00:01"  # another device on its address
KEY = {"Authorization": "Bearer " + fakes.FAKE_KEY}
ELSEWHERE = "127.0.0.2"


class Elsewhere:
    """Another host (127.0.0.2): records what reaches it, and answers an HTTP request with {}."""

    async def start(self, port=0):
        self.got = []
        self.server = await asyncio.start_server(self._take, ELSEWHERE, port)
        self.port = self.server.sockets[0].getsockname()[1]
        return self

    async def _take(self, reader, writer):
        data = b""
        try:
            data = await asyncio.wait_for(reader.read(65536), 5)
            if data[:4] in (b"GET ", b"POST", b"HEAD"):
                writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 2\r\n"
                             b"Connection: close\r\n\r\n{}")
                await writer.drain()
            else:
                while True:
                    chunk = await asyncio.wait_for(reader.read(65536), 5)
                    if not chunk:
                        break
                    data += chunk
        except (OSError, asyncio.TimeoutError):
            pass
        finally:
            self.got.append(data)
            writer.close()

    async def stop(self):
        self.server.close()


class Base(Temp, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.token = os.path.join(self.data, "token.txt")
        with open(self.token, "w") as f:
            f.write(fake_tv.TOKEN)
        self.tv = fake_tv.FakeTV()
        await self.tv.start()
        self.addAsyncCleanup(self.tv.stop)
        self.elsewhere = await Elsewhere().start()
        self.addAsyncCleanup(self.elsewhere.stop)
        art = tvmod._art  # samsungtvws waits a second after each request, as after a key
        quick = mock.patch.object(tvmod, "_art", lambda **kw: art(**dict(kw, key_press_delay=0)))
        quick.start()
        self.addCleanup(quick.stop)

    def rotation(self, **more):
        return super().rotation(**dict({"morning": False, "tonight": False}, **more))

    def state(self, **fields):
        """state.json as 0.46.0 left it (one picture up), with fields."""
        with open(os.path.join(self.data, "state.json"), "w") as f:
            json.dump(dict({"uploaded": [{"content_id": "MY_F0042", "key": "My pictures:sample-1.jpg", "at": 1}],
                            "recent": ["My pictures:sample-1.jpg"], "changed": 1, "showing": "My pictures: one"},
                           **fields), f)

    def saved(self):
        with open(os.path.join(self.data, "state.json")) as f:
            return json.load(f)


class Redirects(Base):
    async def test_rest_on_port_8001_doesnt_follow_a_redirect(self):
        """Not even to a public address (127.0.0.2 counts as one here), which net.request would follow."""
        self.tv.redirect = {8001: "http://%s:%d/api/v2/" % (ELSEWHERE, self.elsewhere.port)}
        internal = net.internal
        with mock.patch.object(net, "internal", lambda ip: ip != ELSEWHERE and internal(ip)):
            with self.assertRaises(Exception):
                await asyncio.to_thread(tvmod.device, "127.0.0.1", 3)
            self.assertFalse(await asyncio.to_thread(tvmod.powered_on, "127.0.0.1", 3))
        self.assertEqual(self.elsewhere.got, [], "a request to the TV went on to another host")

    async def test_connecting_doesnt_follow_a_redirect_on_port_8002(self):
        """samsungtvws asked port 8002 for the model with requests, which follows redirects anywhere."""
        self.tv.redirect = {8002: "http://%s:%d/api/v2/" % (ELSEWHERE, self.elsewhere.port)}
        async with tvmod.TV("127.0.0.1", self.token) as tv:
            self.assertTrue(await tv.in_art_mode())
        self.assertEqual(self.elsewhere.got, [], "connecting to the TV sent a request to another host")


class Upload(Base):
    async def test_the_picture_goes_to_tv_host(self):
        """The TV's answer to send_image names 127.0.0.2; the picture goes to 127.0.0.1 all the same, on its port."""
        jpeg = io.BytesIO()
        Image.new("RGB", (64, 36), (10, 20, 30)).save(jpeg, "JPEG")
        self.tv.upload_ip = ELSEWHERE
        other = await Elsewhere().start(self.tv.upload_port)
        self.addAsyncCleanup(other.stop)
        with self.assertLogs("frameart.tv", "INFO") as logged:
            async with tvmod.TV("127.0.0.1", self.token) as tv:
                try:  # where it went wrong, the TV never says it got the picture
                    await asyncio.wait_for(tv.upload(jpeg.getvalue()), 5)
                except Exception:
                    pass
        await asyncio.sleep(0.2)
        self.assertIn("the TV named 127.0.0.2 for the upload; it goes to 127.0.0.1", "\n".join(logged.output))
        self.assertEqual([len(b) for b in other.got], [], "the picture went to the address in the TV's answer")
        self.assertEqual(len(self.tv.uploads), 1)


class Identity(Base):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.tv.device = {"wifiMac": MAC.upper(), "modelName": "QE55LS03B"}

    def other_device(self):
        self.tv.device = {"wifiMac": OTHER, "modelName": "Not a TV"}

    async def test_first_time_from_0_46_0_data_remembers_the_tv(self):
        self.state()
        self.assertTrue(await self.rotation().change(art_mode=True))
        self.assertEqual(self.tv.tokens, [None])  # the art channel, without the token (AUG-1893)
        known = self.saved().get("tv") or {}
        self.assertEqual((known.get("id"), known.get("model")), (MAC, "QE55LS03B"))
        self.assertEqual(self.saved()["recent"][0], "My pictures:sample-1.jpg")  # the rest is kept

    async def test_the_known_tv_works_as_before(self):
        """Change picture (upload, show), Art Mode on, off from Art Mode, and watching: as before."""
        self.state(tv={"id": MAC, "model": "QE55LS03B", "at": 1})
        rot = self.rotation()
        self.assertTrue(await rot.change(art_mode=True))
        self.assertEqual((len(self.tv.uploads), self.tv.current), (1, "MY_F0001"))
        self.tv.art_mode = "off"
        self.assertTrue(await rot.art_mode())
        self.assertEqual(self.tv.art_mode, "on")
        with mock.patch.object(tvmod, "powered_on", lambda host, timeout=10: False):
            self.assertTrue(await rot.turn_off("a test"))
        self.assertEqual(self.tv.power_keys(), 2)  # held: press and release
        watching = asyncio.create_task(rot.watch())
        await asyncio.sleep(2)
        watching.cancel()
        self.assertIn(self.tv.connections(), (0, 1))
        self.assertEqual(set(self.tv.tokens), {None, fake_tv.TOKEN})  # the token only for keys (AUG-1893)
        self.assertGreaterEqual(len(self.tv.tokens), 5)  # change, Art Mode, off (art and remote), watch
        self.assertIsNone(rot.status().get("other_tv"))

    async def test_another_device_gets_no_token_and_no_picture(self):
        self.state(tv={"id": MAC, "model": "QE55LS03B", "at": 1})
        self.other_device()
        rot = self.rotation()
        with self.assertLogs("frameart.service", "WARNING") as logged:
            with self.assertRaises(Exception):
                await rot.change(art_mode=True)
            with self.assertRaises(Exception):
                await rot.art_mode()
            with self.assertRaises(Exception):
                await rot.turn_off("a test", anything=True)
            info = await rot.tv_info(fresh=True)
            watching = asyncio.create_task(rot.watch())
            await asyncio.sleep(2)
            watching.cancel()
        self.assertEqual(len([x for x in logged.output if "another device answers" in x]), 1, "said more than once")
        self.assertEqual(self.tv.tokens, [], "the other device got the TV's token")
        self.assertEqual(self.tv.uploads, [], "the other device got the picture")
        self.assertEqual(self.tv.power_keys(), 0)
        self.assertNotIn("art", info)
        self.assertEqual(self.saved()["tv"]["id"], MAC, "the known TV was replaced without asking")
        other = rot.status()["other_tv"]
        self.assertEqual((other["id"], other["model"]), (OTHER, "Not a TV"))
        self.assertEqual(rot.status()["known_tv"]["id"], MAC)
        self.assertEqual(info["other_tv"]["id"], OTHER)

    def kept_mac(self):
        with open(os.path.join(self.data, "tv_info.json")) as f:
            return ((json.load(f).get("device") or {}).get("device") or {}).get("wifiMac")

    async def test_another_device_doesnt_replace_the_tvs_kept_answer(self):
        """The TV tab and the MAC look keep the known TV's port-8001 answer while another device answers there, so
        Wake-on-LAN wakes the TV; after "This is my TV" the next read keeps the new one's."""
        self.state(tv={"id": MAC, "model": "QE55LS03B", "at": 1})
        rot = self.rotation()
        await rot.tv_info(fresh=True)
        self.assertEqual((self.kept_mac(), rot._mac()), (MAC.upper(), MAC.upper()))
        tokens = list(self.tv.tokens)
        self.other_device()
        with self.assertRaises(Exception), self.assertLogs("frameart.service", "WARNING"):
            await rot.change(art_mode=True)
        info = await rot.tv_info(fresh=True)
        self.assertEqual(info["other_tv"]["id"], OTHER)  # the tab still warns
        self.assertNotEqual(info["device"]["device"].get("modelName"), "Not a TV")
        self.assertEqual(await rot._learn_mac(), MAC.upper())
        self.assertEqual(self.kept_mac(), MAC.upper(), "tv_info.json has the other device's answer")
        self.assertEqual(self.rotation()._mac(), MAC.upper())  # after a restart too
        self.assertEqual(self.tv.tokens, tokens, "the other device got the TV's token")
        self.assertTrue(await rot.accept_tv(OTHER))
        await rot.tv_info(fresh=True)
        self.assertEqual((self.kept_mac(), rot._mac()), (OTHER, OTHER))

    async def test_the_mac_look_doesnt_learn_another_devices_mac(self):
        self.state(tv={"id": MAC, "model": "QE55LS03B", "at": 1})
        self.other_device()
        rot = self.rotation()
        self.assertIsNone(await rot._learn_mac())
        self.assertFalse(os.path.exists(os.path.join(self.data, "tv_info.json")) and self.kept_mac())

    async def test_this_is_my_tv(self):
        """Only with the key (or through ingress), and only the device the page showed (its id): then it's the TV, and
        it works again."""
        self.state(tv={"id": MAC, "model": "QE55LS03B", "at": 1})
        self.other_device()
        rot = self.rotation()
        with self.assertRaises(Exception), self.assertLogs("frameart.service", "WARNING"):
            await rot.change(art_mode=True)
        server = TestServer(api.app(rot))
        await server.start_server(access_log=None)
        client = TestClient(server)
        await client.start_server()
        self.addAsyncCleanup(client.close)
        r = await client.post("/tv/accept", params={"id": OTHER})
        self.assertEqual(r.status, 401)
        r = await client.post("/tv/accept", headers=KEY)  # which device? Not whatever answers by then
        self.assertEqual(r.status, 400)
        r = await client.post("/tv/accept", params={"id": "02:00:00:00:00:99"}, headers=KEY)  # another one by now
        self.assertEqual(r.status, 409)
        self.assertIn("nothing accepted", (await r.json())["error"])
        self.assertEqual(self.saved()["tv"]["id"], MAC)
        self.assertEqual(self.tv.tokens, [])
        r = await client.post("/tv/accept", params={"id": OTHER.upper()}, headers=KEY)
        self.assertEqual(r.status, 200, await r.text())
        got = await r.json()
        self.assertTrue(got["ok"])
        self.assertIsNone(got["other_tv"])
        self.assertEqual((got["known_tv"]["id"], self.saved()["tv"]["id"]), (OTHER, OTHER))
        self.assertEqual(self.tv.tokens, [])
        self.assertTrue(await rot.change(art_mode=True))
        self.assertEqual(self.tv.tokens, [None])
        with open(os.path.join(self.data, "events.jsonl")) as f:
            log = f.read()
        accepted = [json.loads(line) for line in log.splitlines() if '"known_tv"' in line]
        self.assertIn(OTHER, accepted[-1]["detail"])
        self.assertIn("/tv/accept", accepted[-1]["why"])
        self.assertNotIn(fake_tv.TOKEN, log)

    async def test_another_device_gone_quiet_is_no_longer_said(self):
        """S1: after another device answered, port 8001 without a MAC address, or not answering: "doesn't answer"."""
        self.state(tv={"id": MAC, "model": "QE55LS03B", "at": 1})
        rot = self.rotation()
        for quiet in ({"wifiMac": None}, OSError("no answer")):
            self.other_device()
            with self.assertRaises(Exception), self.assertLogs("frameart.service", "WARNING"):
                await rot.change(art_mode=True)
            self.assertEqual(rot.status()["other_tv"]["id"], OTHER)
            if isinstance(quiet, dict):
                self.tv.device = quiet
                with self.assertRaises(Exception):
                    await rot.change(art_mode=True)
            else:
                with mock.patch.object(tvmod, "device", side_effect=quiet), self.assertRaises(Exception):
                    await rot.change(art_mode=True)
            self.assertIsNone(rot.status()["other_tv"])
            self.assertIsNone((await rot.tv_info())["other_tv"])
        self.assertEqual(self.tv.tokens, [])

    async def test_the_rotation_says_another_device_once(self):
        """L1: the timer, failing every 5 minutes, doesn't add "Art Mode not answering" for another device."""
        self.state(tv={"id": MAC, "model": "QE55LS03B", "at": 1})
        self.other_device()
        rot = self.rotation()
        asked = mock.Mock(wraps=tvmod.identity)
        with mock.patch("frameart.service.RETRY_MINUTES", 0.02), mock.patch.object(tvmod, "identity", asked), \
                self.assertLogs("frameart.service", "WARNING"):
            timer = asyncio.create_task(rot.run())
            await asyncio.sleep(4)  # retries 1.2 s apart
            timer.cancel()
        self.assertGreaterEqual(asked.call_count, 3, "the timer didn't try again")
        with open(os.path.join(self.data, "events.jsonl")) as f:
            kinds = [json.loads(line)["kind"] for line in f]
        self.assertEqual(kinds.count("other_device"), 1)
        self.assertNotIn("not_answering", kinds)
        self.assertEqual(self.tv.tokens, [])

    async def test_control_characters_in_the_model_stay_out_of_the_log(self):
        """L3: a model name with a newline or an escape doesn't make lines of its own in the log or the events."""
        self.state(tv={"id": MAC, "model": "QE55LS03B", "at": 1})
        self.tv.device = {"wifiMac": OTHER, "modelName": "Fake\nWARNING forged line\x1b[31m\x00"}
        rot = self.rotation()
        with self.assertRaises(Exception), self.assertLogs("frameart.service", "WARNING") as logged:
            await rot.change(art_mode=True)
        self.assertEqual(rot.status()["other_tv"]["model"], "FakeWARNING forged line[31m")
        with open(os.path.join(self.data, "events.jsonl")) as f:
            text = [json.loads(line)["detail"] for line in f if '"other_device"' in line]
        for line in text + logged.output:
            self.assertNotRegex(line, "[\x00-\x1f\x7f-\x9f]")

    async def test_no_id_while_one_is_known_sends_no_token(self):
        """Port 8001 without a MAC address, a redirect there, or no answer: the TV isn't known to be there."""
        self.state(tv={"id": MAC, "model": "QE55LS03B", "at": 1})
        rot = self.rotation()
        self.tv.device = {"wifiMac": None}
        with self.assertRaises(Exception):
            await rot.change(art_mode=True)
        self.tv.device, self.tv.redirect = {"wifiMac": MAC}, {8001: "http://127.0.0.1:8002/api/v2/"}
        with self.assertRaises(Exception):
            await rot.change(art_mode=True)
        self.tv.redirect = {}
        with mock.patch.object(tvmod, "device", side_effect=OSError("no answer")):
            with self.assertRaises(Exception):
                await rot.change(art_mode=True)
        self.assertEqual(self.tv.tokens, [])
        self.assertIsNone(rot.status()["other_tv"])  # not "another device": the TV doesn't answer
        self.assertTrue(await rot.change(art_mode=True))  # answering again, it goes on
        self.assertEqual(self.tv.tokens, [None])  # the art channel, without the token (AUG-1893)

    async def test_a_damaged_known_tv_is_trusted_again(self):
        self.state(tv={"id": ["not", "an", "id"]})
        rot = self.rotation()
        self.assertTrue(await rot.change(art_mode=True))
        self.assertEqual(self.saved()["tv"]["id"], MAC)

    async def test_pairing_remembers_the_tv_too(self):
        os.remove(self.token)
        self.state()
        self.assertTrue(await self.rotation().change(art_mode=True))
        self.assertEqual(self.saved()["tv"]["id"], MAC)


if __name__ == "__main__":
    unittest.main()
