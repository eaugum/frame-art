"""AUG-1893: Frame Art takes the art app's messages only from the TV's own client. Any device on the network can
connect to the art channel, without a token, and broadcast a d2d_service_message; the TV says who sent it in "from"
and lists its own client with isHost: true. The art channel is used without the token, which the TV lists to every
client. Against the fake TV, which does the same."""
import asyncio
import json
import os
import ssl
import tempfile
import unittest

from websockets.asyncio.client import connect

import fake_tv
from frameart import tv as tvmod


async def until(check, seconds=10):
    for _ in range(int(seconds * 20)):
        if check():
            return
        await asyncio.sleep(0.05)
    raise AssertionError("waited %s s" % seconds)


class Sender(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tv = fake_tv.FakeTV()
        await self.tv.start()
        self.dir = tempfile.TemporaryDirectory()
        self.token = os.path.join(self.dir.name, "token.txt")
        with open(self.token, "w") as f:
            f.write(fake_tv.TOKEN)

    async def asyncTearDown(self):
        await self.tv.stop()
        self.dir.cleanup()

    async def stranger(self):
        """Another device on the art channel, without a token."""
        tls = ssl.create_default_context()
        tls.check_hostname, tls.verify_mode = False, ssl.CERT_NONE
        ws = await connect("wss://127.0.0.1:8002/api/v2/channels/com.samsung.art-app?name=c3RyYW5nZXI=", ssl=tls)
        await ws.recv()  # ms.channel.connect
        await ws.recv()  # ms.channel.ready
        return ws

    async def test_watch_hears_the_tv_and_not_another_client(self):
        heard = []

        async def on_event(sub, data):
            heard.append((sub, data.get("status")))

        task = asyncio.create_task(tvmod.watch("127.0.0.1", on_event))
        try:
            await until(lambda: self.tv.connections() == 1 and any(
                c.get("request") == "get_artmode_status" for c in self.tv.commands))
            other = await self.stranger()
            with self.assertLogs("frameart.tv", "WARNING") as logs:
                for status in ("off", "off"):  # logged once
                    await other.send(json.dumps({"method": "ms.channel.emit", "params": {
                        "event": "d2d_service_message", "to": "broadcast",
                        "data": json.dumps({"event": "art_mode_changed", "status": status})}}))
                await asyncio.sleep(0.3)
                await self.tv.say("art_mode_changed", status="on")
                await until(lambda: ("art_mode_changed", "on") in heard)
            self.assertNotIn(("art_mode_changed", "off"), heard)
            self.assertEqual(len([m for m in logs.output if "another client than the TV" in m]), 1)
            self.assertEqual(self.tv.tokens[0], None, "the watcher sent the token on the art channel")
            await other.close()
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def test_requests_still_get_the_tvs_answers(self):
        async with tvmod.TV("127.0.0.1", self.token) as real:
            self.assertTrue(await real.in_art_mode())
        self.assertEqual(self.tv.tokens, [None], "the token went to the art channel, where the TV lists it")


class Hosts(unittest.TestCase):
    """The TV's own client, as the channel's events name it."""

    def art(self):
        art = tvmod._Art(host="127.0.0.1", port=8002, token="x", name="test")
        art._websocket_event("ms.channel.connect", {"data": {"id": "me", "clients": [
            {"id": "tv", "isHost": True}, {"id": "phone", "isHost": False}]}})
        return art

    def says(self, art, sender):
        return art.from_tv("d2d_service_message", {"event": "d2d_service_message", "data": "{}", "from": sender})

    def test_only_the_host(self):
        art = self.art()
        self.assertTrue(self.says(art, "tv"))
        with self.assertLogs("frameart.tv", "WARNING"):
            self.assertFalse(self.says(art, "phone"))
            self.assertFalse(self.says(art, None))
            self.assertFalse(self.says(art, ["tv"]))
        self.assertTrue(art.from_tv("ms.channel.clientConnect", {"data": {"id": "x"}}))

    def test_the_art_app_coming_back(self):
        art = self.art()
        art._websocket_event("ms.channel.clientDisconnect", {"data": {"id": "tv", "isHost": True}})
        with self.assertLogs("frameart.tv", "WARNING"):
            self.assertFalse(self.says(art, "tv"))
        art._websocket_event("ms.channel.clientConnect", {"data": {"id": "tv2", "isHost": True}})
        self.assertTrue(self.says(art, "tv2"))
        art._websocket_event("ms.channel.clientConnect", {"data": {"id": "laptop", "isHost": False}})
        with self.assertLogs("frameart.tv", "WARNING"):
            self.assertFalse(self.says(art, "laptop"))


if __name__ == "__main__":
    unittest.main()
