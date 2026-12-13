"""Home Assistant's buttons: the TV on in Art Mode and off from Art Mode, never switching an app to Art Mode; and the
power look going on while a change holds the lock. Against the fake TV."""
import asyncio
import time
from unittest import mock

from aiohttp.test_utils import TestClient, TestServer

from frameart import api, events, service
from frameart import tv as tvmod
from test_tv_identity import KEY, MAC, Base


class Buttons(Base):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.tv.device = {"wifiMac": MAC.upper(), "modelName": "QE55LS03B"}
        self.state(tv={"id": MAC, "model": "QE55LS03B", "at": 1})
        quick = mock.patch.object(service, "OFF_LOOK", 0.01)
        quick.start()
        self.addCleanup(quick.stop)
        self.on = True
        self.rot = self.rotation()

    def kinds(self):
        return [e["kind"] for e in events.since(0)[0]]

    def power(self):
        """powered_on: the flag, which turn_on flips; off once power has been held."""
        return mock.patch.object(tvmod, "powered_on",
                                 lambda host, timeout=10: self.on and self.tv.power_keys() < 2)

    async def test_on_art_from_off(self):
        self.on, self.tv.art_mode = False, "off"

        async def turn_on():
            self.on = True
            return True
        self.rot.turn_on = turn_on
        before = time.time()
        with self.power(), mock.patch.object(tvmod, "launch", return_value=True) as launch:  # no app may start
            self.assertTrue(await self.rot.on_art())
        self.assertEqual(self.tv.art_mode, "on")
        launch.assert_not_called()
        self.assertGreaterEqual(self.rot.woke_at, before)  # run() puts a held picture up now

    async def test_on_art_leaves_an_app_alone(self):
        self.tv.art_mode = "off"
        self.rot.seen["art_mode"] = True  # old: the TV is asked
        self.rot.art_mode = mock.AsyncMock()
        self.rot.turn_on = mock.AsyncMock()
        with self.power():
            self.assertTrue(await self.rot.on_art())
        self.rot.art_mode.assert_not_called()
        self.rot.turn_on.assert_not_called()
        self.assertEqual(self.tv.art_mode, "off")
        self.assertEqual(self.rot.woke_at, 0)
        self.assertIn("on_art_skipped", self.kinds())

    async def test_on_art_in_art_mode_already(self):
        self.rot.art_mode = mock.AsyncMock()
        with self.power():
            self.assertTrue(await self.rot.on_art())
        self.rot.art_mode.assert_not_called()
        self.assertIn("on_art_skipped", self.kinds())

    async def test_on_art_the_tv_doesnt_come_on(self):
        self.on = False
        self.rot.turn_on = mock.AsyncMock(return_value=True)
        with self.power(), mock.patch.object(service.asyncio, "sleep", mock.AsyncMock()):
            self.assertFalse(await self.rot.on_art())
        self.assertEqual(self.rot.woke_at, 0)

    async def test_off_from_art_in_art(self):
        calls = []
        turn_off = self.rot.turn_off

        async def spy(why, anything=False):
            calls.append(anything)
            return await turn_off(why, anything)
        self.rot.turn_off = spy
        with self.power():
            self.assertTrue(await self.rot.off_from_art())
        self.assertEqual(calls, [False])
        self.assertEqual(self.tv.power_keys(), 2)

    async def test_off_from_art_in_app(self):
        self.tv.art_mode = "off"
        self.rot.seen["art_mode"] = True  # old: the TV is asked
        with self.power():
            self.assertFalse(await self.rot.off_from_art())
        self.assertEqual(self.tv.power_keys(), 0)
        self.assertTrue(self.on)
        self.assertIn("off_skipped", self.kinds())

    async def test_off_from_art_leaves_art_mode_meanwhile(self):
        """Art Mode goes off between off_from_art's look and turn_off's own: the event log says why it's left on."""
        with self.power(), mock.patch.object(tvmod.TV, "in_art_mode", side_effect=[True, False]):
            self.assertFalse(await self.rot.off_from_art())
        self.assertEqual(self.tv.power_keys(), 0)
        self.assertEqual([e["detail"] for e in events.since(0)[0] if e["kind"] == "off_skipped"],
                         ["not in Art Mode: left on"])

    async def test_api_routes(self):
        self.rot.on_art = mock.AsyncMock(return_value=True)
        self.rot.off_from_art = mock.AsyncMock(return_value=True)
        self.rot.release = mock.Mock()
        self.rot.wake_up = mock.AsyncMock(return_value=True)
        self.rot.power_off = mock.AsyncMock(return_value=True)
        client = TestClient(TestServer(api.app(self.rot)))
        await client.start_server()
        self.addAsyncCleanup(client.close)
        for method, path in (("/tv/on?art_mode=1", "on_art"), ("/tv/off?from_art=1", "off_from_art"),
                             ("/release", "release"), ("/tv/on", "wake_up"), ("/tv/off", "power_off")):
            r = await client.post(method, headers=KEY)
            self.assertEqual(r.status, 200, method)
            getattr(self.rot, path).assert_called_once_with(*(["asked to"] if path == "release" else []))
        self.rot.on_art.assert_called_once()


class PowerLook(Base):
    async def test_power_look_goes_on_while_a_change_holds_the_lock(self):
        rot = self.rotation()
        rot.seen["art_mode"] = True
        looks = []
        real = tvmod.powered_on

        def look(host, timeout=10):
            looks.append(1)
            return real(host, timeout)
        with mock.patch.object(service, "POWER_LOOK", 0.02), mock.patch.object(tvmod, "powered_on", look):
            async with rot.lock:
                task = asyncio.create_task(rot.watch_power())
                self.addCleanup(task.cancel)
                await asyncio.sleep(0.5)
                self.assertGreater(len(looks), 3)  # looking goes on
                self.assertEqual(self.tv.motion_timer, "60")  # and the timer waits
            for _ in range(100):
                if self.tv.motion_timer == "off":
                    break
                await asyncio.sleep(0.05)
        self.assertEqual(self.tv.motion_timer, "off")  # the next look after the lock is free


class NoAnswer(Buttons):
    """The TV is on, but the art channel doesn't say whether it's in Art Mode."""

    def silent(self):
        return mock.patch.object(tvmod.TV, "in_art_mode", side_effect=OSError("no answer"))

    async def test_on_art_without_an_answer(self):
        self.rot.art_mode = mock.AsyncMock()
        with self.power(), self.silent():
            self.assertFalse(await self.rot.on_art())
        self.rot.art_mode.assert_not_called()
        self.assertEqual(self.rot.woke_at, 0)
        self.assertIn("on_art_skipped", self.kinds())

    async def test_off_from_art_without_an_answer(self):
        with self.power(), self.silent():
            self.assertFalse(await self.rot.off_from_art())
        self.assertEqual(self.tv.power_keys(), 0)
        self.assertIn("off_skipped", self.kinds())
