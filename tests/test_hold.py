"""The hold: the morning picture, tonight's show or a fixed picture stands until another picture is asked for or Home
Assistant sends it back to the rotation."""
import asyncio
import time
import unittest
from unittest import mock

from frameart import events
from frameart.service import Rotation
from test_tv_identity import Base


class HoldTest(Base):
    def made_today(self, kind):
        return "%s:%s" % (kind, self.rot.now().date().isoformat())

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.rot = self.rotation()

    async def put_made(self, kind="morning"):
        got = await asyncio.to_thread(self.rot.prepared)
        self.assertEqual(got[2], self.made_today(kind))
        await self.rot._put(*got, force=False, prepared=True)

    async def test_morning_hold_is_wanted(self):
        self.rot.hold("morning")
        self.assertEqual(self.rot.wanted(), "morning")
        self.assertIs(self.rot.holding()["shown"], False)

    async def test_shown_hold_stands(self):
        self.rot.hold("morning")
        await self.put_made()
        self.assertIs(self.rot.holding()["shown"], True)
        self.rot.state["changed"] = 1  # the rotation's time is long past
        self.assertLess(self.rot.change_at(), time.time())
        self.assertEqual(self.rot.wanted(), "morning")
        calls = []

        async def change(**kw):
            calls.append(kw)
            return True
        self.rot.change = change
        task = asyncio.create_task(self.rot.run())
        self.addCleanup(task.cancel)
        await asyncio.sleep(0.2)
        self.assertEqual(calls, [])

    async def test_release_rotates_at_once(self):
        self.rot.hold("morning")
        await self.put_made()
        self.rot.release("test")
        self.assertIsNone(self.rot.holding())
        self.assertEqual(self.rot.wanted(), "rotation")
        self.assertLessEqual(self.rot.change_at(), time.time())
        self.assertTrue(self.rot.wake.is_set())

    async def test_release_unseen_is_not_shown_later(self):
        self.rot.seen["power"] = False
        self.rot.hold("morning")
        got = await asyncio.to_thread(self.rot.prepared)  # made while the TV is off, waiting for it
        self.assertEqual(got[2], self.made_today("morning"))
        self.rot.release("test")
        self.assertEqual(self.rot.wanted(), "rotation")
        got = await asyncio.to_thread(self.rot.prepared)
        self.assertTrue(got[2].startswith("My pictures:"), got[2])

    async def test_release_of_one_put_up_unseen(self):
        """Put up while the TV wasn't in Art Mode, then released: Art Mode coming on later doesn't bring it back."""
        self.tv.art_mode = "off"
        self.rot.hold("morning")
        await self.put_made()
        self.assertIs(self.rot.holding()["shown"], False)
        self.assertEqual(self.rot.state.d.get("unseen"), "morning")
        self.rot.release("test")
        self.assertIsNone(self.rot.state.d.get("unseen"))
        self.assertTrue(self.rot._made_over())

    async def test_art_mode_shows_one_put_up_unseen(self):
        self.tv.art_mode = "off"
        self.rot.hold("morning")
        await self.put_made()
        self.rot.seen.update(power=True, art_mode=False)
        self.rot._seen("art_mode", True)
        self.assertIs(self.rot.holding()["shown"], True)

    async def test_new_hold_replaces_old(self):
        self.rot.hold("tonight")
        self.rot.hold("morning")
        self.assertEqual(self.rot.holding()["kind"], "morning")
        self.assertIs(self.rot.holding()["shown"], False)

    async def test_change_ends_hold(self):
        self.rot._change = mock.AsyncMock(return_value=True)
        self.rot.hold("morning")
        await self.rot.change(what="music")
        self.assertEqual(self.rot.holding()["kind"], "morning")
        await self.rot.change(what="morning")
        self.assertEqual(self.rot.holding()["kind"], "morning")
        await self.rot.change()
        self.assertIsNone(self.rot.holding())
        self.assertEqual(self.rot.wanted(), "rotation")

    async def test_choose_is_a_fixed_hold(self):
        self.rot.pool(self.rot.by_name["My pictures"])
        key = "My pictures:sample-2.jpg"
        with mock.patch.object(self.rot, "_put", mock.AsyncMock()):
            self.assertTrue(await self.rot.choose(key))
        hold = self.rot.holding()
        self.assertEqual(hold["kind"], "fixed")
        self.assertEqual(hold["key"], key)
        self.assertIs(hold["shown"], True)
        self.assertNotIn("until", hold)
        self.assertEqual(self.rot.wanted(), "fixed")
        self.assertEqual(self.rot.status()["mode"], "fixed")
        self.assertEqual(self.rot.status()["hold"], hold)

    async def test_never_releases_a_fixed_hold_on_it(self):
        self.rot.pool(self.rot.by_name["My pictures"])
        self.rot.hold("fixed", "My pictures:sample-2.jpg", "My pictures: sample-2.jpg")
        await self.rot.never("My pictures:sample-2.jpg")
        self.assertIsNone(self.rot.holding())

    async def test_music_over_hold_and_back(self):
        self.rot.hold("morning")
        await self.put_made()
        held = dict(self.rot.holding())
        await self.rot._put(b"\xff\xd8 cover", "Music: song", "music:abc", force=False)
        self.assertEqual(self.rot.state["recent"][-1], "music:abc")
        await self.rot._after_music(self.rot.wanted())
        self.assertEqual(self.rot.state["recent"][-1], self.made_today("morning"))
        self.assertEqual(self.rot.holding(), held)

    async def test_hold_survives_restart(self):
        self.rot.hold("tonight")
        again = Rotation(self.rot.cfg, self.data)
        self.assertEqual(again.holding(), self.rot.holding())

    async def test_nothing_tonight_releases(self):
        self.rot.stasera.state = lambda: "linked"
        self.rot.stasera.tonight = lambda: []
        self.rot.hold("tonight")
        with self.assertLogs("frameart.service", "WARNING"):  # nothing to show
            self.assertFalse(await self.rot.change(what="tonight"))
        self.assertIsNone(self.rot.holding())
        self.assertEqual(self.rot.wanted(), "rotation")
        self.assertIn(("tonight", "nothing"), [(e["source"], e["kind"]) for e in events.since(0)[0]])


if __name__ == "__main__":
    unittest.main()
