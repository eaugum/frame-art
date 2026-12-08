"""08.12.2026's log: tonight's show was tried every 5 min for nearly two hours while the TV was off; Frame TV's
screensaver asked for Art Mode while the schedule turned the TV off; and the schedule held power a second time before
the power look had seen the TV go off."""
import asyncio
import time
import unittest
from unittest import mock

from frameart import events, service
from test_smoke import Temp
from test_tv_identity import MAC, Base


class MadeWaitsForTheTV(Temp, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.rot = self.rotation(morning=False, tonight=False)
        self.rot.wanted = lambda: "tonight" if not self.calls else "fixed"
        self.rot.due = lambda: None if self.calls else "tonight"
        self.calls, self.called = [], asyncio.Event()

        async def change(**kw):
            self.calls.append(kw)  # on the wall: not due any more
            self.called.set()
            return True
        self.rot.change = change

    async def start(self):
        task = asyncio.create_task(self.rot.run())
        self.addCleanup(task.cancel)
        await asyncio.sleep(0.05)
        return task

    async def test_not_tried_while_the_tv_is_off(self):
        self.rot.seen["power"] = False
        await self.start()
        self.assertEqual(self.calls, [])
        self.assertIn("waiting", [e["kind"] for e in events.since(0)[0] if e["source"] == "tonight"])

    async def test_goes_up_when_the_tv_wakes_in_standby(self):
        self.rot.seen["power"] = False
        await self.start()
        self.rot._seen("art_mode", False)  # the art channel answers while the TV counts as off
        await asyncio.wait_for(self.called.wait(), 2)

    async def test_goes_up_when_the_tv_comes_on(self):
        self.rot.seen["power"] = False
        await self.start()
        self.rot._seen("power", True)
        await asyncio.wait_for(self.called.wait(), 2)

    async def test_tried_when_its_not_known(self):
        await self.start()
        await asyncio.wait_for(self.called.wait(), 2)


class SaverWhileGoingOff(Base):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.tv.device = {"wifiMac": MAC.upper(), "modelName": "QE55LS03B"}
        self.state(tv={"id": MAC, "model": "QE55LS03B", "at": 1})
        self.tv.art_mode = "off"

    def skipped(self):
        return [e for e in events.since(0)[0] if e["source"] == "saver" and e["kind"] == "skipped"]

    async def test_no_art_mode_while_the_tv_is_turned_off(self):
        rot = self.rotation()
        rot.turning_off_until = time.time() + 40
        self.assertFalse(await rot.start_saver())
        self.assertEqual(self.tv.art_mode, "off")
        self.assertFalse(rot.saver)
        self.assertEqual(len(self.skipped()), 1)

    async def test_no_art_mode_when_the_tv_is_off(self):
        rot = self.rotation()
        rot.seen["power"] = False
        self.assertFalse(await rot.start_saver())
        self.assertEqual(self.tv.art_mode, "off")

    async def test_waiting_for_the_turn_off_then_no_art_mode(self):
        """/saver came while turn_off held the lock: once it gets the lock, the TV is going off."""
        rot = self.rotation()
        async with rot.lock:
            task = asyncio.create_task(rot.start_saver())
            await asyncio.sleep(0.05)
            rot.turning_off_until = time.time() + 40
        self.assertFalse(await task)
        self.assertEqual(self.tv.art_mode, "off")
        self.assertEqual(len(self.skipped()), 1)

    async def test_art_mode_otherwise(self):
        rot = self.rotation()
        with mock.patch.object(rot, "wanted", lambda: "rotation"):
            self.assertTrue(await rot.start_saver())
        self.assertEqual(self.tv.art_mode, "on")
        self.assertEqual(self.skipped(), [])


if __name__ == "__main__":
    unittest.main()
