"""AUG-1920: when holding power leaves the TV on, Frame Art tries the other ways in OFF_WAYS at once, and the event log
says which one worked. From Art Mode the first try leaves Art Mode before holding power. A second off command while
one goes on, or just after it turned the TV off, doesn't hold power again. Against the fake TV."""
import asyncio
import math
from unittest import mock

from frameart import events, service
from frameart import tv as tvmod
from test_tv_identity import MAC, Base


class TurnOff(Base):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.tv.device = {"wifiMac": MAC.upper(), "modelName": "QE55LS03B"}
        self.state(tv={"id": MAC, "model": "QE55LS03B", "at": 1})
        quick = mock.patch.object(service, "OFF_LOOK", 0.01)
        quick.start()
        self.addCleanup(quick.stop)

    def on_until(self, holds):
        """powered_on says on until power has been held this many times (press and release each)."""
        return lambda host, timeout=10: self.tv.power_keys() < 2 * holds

    def tries(self):
        return [e["detail"] for e in events.since(0)[0] if e["kind"] in ("turn_off_try", "turn_off_failed")]

    async def test_from_art_mode_it_leaves_art_mode_first(self):
        rot = self.rotation()
        with mock.patch.object(tvmod, "powered_on", self.on_until(1)):
            self.assertTrue(await rot.turn_off("a test"))
        self.assertEqual(self.tv.art_mode, "off")
        self.assertEqual(self.tv.power_keys(), 2)
        self.assertEqual(self.tries(), [])

    async def test_anything_in_art_mode_leaves_it_first_too(self):
        rot = self.rotation()
        with mock.patch.object(tvmod, "powered_on", self.on_until(1)):
            self.assertTrue(await rot.turn_off("a test", anything=True))
        self.assertEqual(self.tv.art_mode, "off")
        self.assertEqual(self.tv.power_keys(), 2)

    async def test_the_event_log_says_which_try_worked(self):
        rot = self.rotation()
        with mock.patch.object(tvmod, "powered_on", self.on_until(3)):
            self.assertTrue(await rot.turn_off("a test", anything=True))
        self.assertEqual(self.tv.power_keys(), 6)
        self.assertEqual(self.tries(), ["the TV is still on after try 2: held 3 s again, on a new connection",
                                        "the TV went off on try 3: held 5 s"])

    async def test_from_art_mode_every_way_then_left_on(self):
        rot = self.rotation()
        with mock.patch.object(tvmod, "powered_on", lambda host, timeout=10: True):
            self.assertFalse(await rot.turn_off("a test"))
        self.assertEqual(self.tv.power_keys(), 2 * len(service.OFF_WAYS))  # Art Mode off first isn't tried twice
        got = self.tries()
        self.assertEqual(len(got), len(service.OFF_WAYS))
        self.assertFalse(any("Art Mode off first" in g for g in got))
        self.assertEqual(got[-1], "the TV is still on after holding power, tried 3 ways; not tried again")

    async def test_outside_art_mode_every_way_then_left_on(self):
        self.tv.art_mode = "off"  # an app plays
        rot = self.rotation()
        with mock.patch.object(tvmod, "powered_on", lambda host, timeout=10: True):
            self.assertFalse(await rot.turn_off("a test", anything=True))
        self.assertEqual(self.tv.power_keys(), 2 * (len(service.OFF_WAYS) + 1))
        got = self.tries()
        self.assertIn("Art Mode off first", got[-2])
        self.assertTrue(got[-1].startswith("the TV is still on after holding power, tried 4 ways"))

    def skipped(self):
        return [e["detail"] for e in events.since(0)[0] if e["kind"] == "off_skipped"]

    async def test_two_off_commands_at_once_hold_power_once(self):
        self.tv.art_mode = "off"  # an app plays: only the power key stands in the way
        rot = self.rotation()
        with mock.patch.object(tvmod, "powered_on", self.on_until(1)):
            got = await asyncio.gather(rot.power_off(), rot.power_off())
        self.assertEqual(got, [True, True])
        self.assertEqual(self.tv.power_keys(), 2)
        self.assertEqual(len(self.skipped()), 1)

    async def test_two_off_from_art_at_once_hold_power_once(self):
        rot = self.rotation()
        with mock.patch.object(tvmod, "powered_on", self.on_until(1)):
            await asyncio.gather(rot.off_from_art(), rot.off_from_art())
        self.assertEqual(self.tv.power_keys(), 2)

    async def test_off_just_after_turning_it_off_is_left_alone(self):
        """The TV still says it's on for a little while as it goes to standby."""
        rot = self.rotation()
        with mock.patch.object(tvmod, "powered_on", self.on_until(1)):
            self.assertTrue(await rot.off_from_art())
        with mock.patch.object(tvmod, "powered_on", lambda host, timeout=10: True):
            self.assertTrue(await rot.power_off())
        self.assertEqual(self.tv.power_keys(), 2)
        self.assertEqual(len(self.skipped()), 1)
        rot.off_until = 0  # once OFF_SETTLE is over, an off command holds power again
        with mock.patch.object(tvmod, "powered_on", self.on_until(2)):
            self.assertTrue(await rot.power_off())
        self.assertEqual(self.tv.power_keys(), 4)

    async def test_off_again_after_a_failed_turn_off(self):
        rot = self.rotation()
        with mock.patch.object(tvmod, "powered_on", lambda host, timeout=10: True):
            self.assertFalse(await rot.turn_off("a test"))
            keys = self.tv.power_keys()
            self.assertFalse(await rot.turn_off("a test", anything=True))
        self.assertGreater(self.tv.power_keys(), keys)  # asked again, it's tried again
        self.assertEqual(self.skipped(), [])

    async def turned_off(self, rot):
        with mock.patch.object(tvmod, "powered_on", self.on_until(1)):
            self.assertTrue(await rot.off_from_art())
        rot._seen("power", False)

    async def test_off_again_once_the_tv_came_back_on(self):
        """Turned on by hand within OFF_SETTLE: the next off isn't refused."""
        rot = self.rotation()
        await self.turned_off(rot)
        rot._seen("power", True)
        with mock.patch.object(tvmod, "powered_on", self.on_until(2)):
            self.assertTrue(await rot.power_off())
        self.assertEqual(self.tv.power_keys(), 4)
        self.assertEqual(self.skipped(), [])

    async def test_off_again_after_turn_on(self):
        rot = self.rotation()
        await self.turned_off(rot)
        rot._wol = mock.AsyncMock(return_value=MAC)
        with mock.patch.object(service, "TV_ON_WAIT", 0):
            self.assertTrue(await rot.turn_on())
        self.assertEqual(rot.off_until, 0)

    async def test_off_again_after_wake_up(self):
        rot = self.rotation()
        await self.turned_off(rot)
        rot._wol = mock.AsyncMock(return_value=MAC)
        rot.cfg["back_app"] = ""
        with mock.patch.object(tvmod, "powered_on", lambda host, timeout=10: True):
            self.assertTrue(await rot.wake_up())
        self.assertEqual(rot.off_until, 0)

    async def test_a_turn_off_that_goes_on_isnt_cleared_by_power_seen_on(self):
        rot = self.rotation()
        rot.off_until = math.inf
        rot._seen("power", False)
        rot._seen("power", True)
        self.assertEqual(rot.off_until, math.inf)
