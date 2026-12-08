"""AUG-1920: when holding power leaves the TV on, Frame Art tries the other ways in OFF_WAYS at once, and the event log
says which one worked. From Art Mode the first try leaves Art Mode before holding power. Against the fake TV."""
import time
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

    async def test_nobody_home_in_art_mode_leaves_it_first_too(self):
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
        self.assertGreater(rot.off_retry_at, time.time())  # not turned off again while the power look catches up

    async def test_from_art_mode_every_way_then_retry_later(self):
        rot = self.rotation()
        with mock.patch.object(tvmod, "powered_on", lambda host, timeout=10: True):
            self.assertFalse(await rot.turn_off("a test"))
        self.assertEqual(self.tv.power_keys(), 2 * len(service.OFF_WAYS))  # Art Mode off first isn't tried twice
        got = self.tries()
        self.assertEqual(len(got), len(service.OFF_WAYS))
        self.assertFalse(any("Art Mode off first" in g for g in got))
        self.assertTrue(got[-1].startswith("the TV is still on after holding power, tried 3 ways"))
        self.assertGreater(rot.off_retry_at, 0)

    async def test_outside_art_mode_every_way_then_retry_later(self):
        self.tv.art_mode = "off"  # an app plays, nobody home
        rot = self.rotation()
        with mock.patch.object(tvmod, "powered_on", lambda host, timeout=10: True):
            self.assertFalse(await rot.turn_off("a test", anything=True))
        self.assertEqual(self.tv.power_keys(), 2 * (len(service.OFF_WAYS) + 1))
        got = self.tries()
        self.assertIn("Art Mode off first", got[-2])
        self.assertTrue(got[-1].startswith("the TV is still on after holding power, tried 4 ways"))
