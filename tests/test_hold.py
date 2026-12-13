"""The hold: the morning picture, tonight's show or a fixed picture stands until another picture is asked for or Home
Assistant sends it back to the rotation."""
import asyncio
import inspect
import json
import os
import time
import unittest
from unittest import mock

from aiohttp.test_utils import TestClient, TestServer

import fakes
from frameart import __main__ as entry, api, events, service
from frameart.service import Rotation
from test_tv_identity import KEY, Base

OLD_SETTINGS = ("fixed", "morning_time", "morning_days", "away_off", "night_timer_minutes", "music_home_only")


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
        """Nothing in Stasera tonight: nothing happens, the rotation goes on, and one event says so."""
        self.rot.stasera.state = lambda: "linked"
        self.rot.stasera.tonight = lambda: []
        self.rot.state["changed"] = changed = time.time() - 60
        self.rot.hold("tonight")
        held = len(events.since(0)[0])
        self.assertTrue(await self.rot.change(what="tonight"))
        self.assertIsNone(self.rot.holding())
        self.assertEqual(self.rot.wanted(), "rotation")
        self.assertEqual(self.rot.state["changed"], changed)  # the picture on the wall keeps its interval
        self.assertEqual([(e["source"], e["kind"]) for e in events.since(0)[0][held:]], [("tonight", "nothing")])
        self.assertEqual(self.tv.uploads, [])

    async def test_failed_morning_says_when_it_is_tried_again(self):
        self.rot.hold("morning")
        with mock.patch.object(service.made, "morning_picture", side_effect=OSError("no fonts")), \
                self.assertLogs("frameart.service", "WARNING"):
            self.assertFalse(await self.rot.change(what="morning"))
        failed = [e for e in events.since(0)[0] if (e["source"], e["kind"]) == ("morning", "failed")]
        self.assertIn("trying again in %d min" % service.RETRY_MINUTES, failed[-1]["detail"])
        self.assertNotIn("tried", self.rot.state.d)
        self.assertEqual(self.rot.holding()["kind"], "morning")

    async def test_page_and_api_morning_holds_and_is_made_once(self):
        """POST /next?what=morning (the page's Morning picture button) holds it, like Home Assistant's button: the
        timer makes it and puts it up, once."""
        self.tv.art_mode = "off"
        self.rot.state["changed"] = time.time()  # the rotation's picture isn't due
        makes = []
        make = self.rot.make

        def counted(kind):
            makes.append(kind)
            return make(kind)
        self.rot.make = counted
        client = TestClient(TestServer(api.app(self.rot)))
        await client.start_server()
        self.addAsyncCleanup(client.close)
        timer = asyncio.create_task(self.rot.run())
        self.addCleanup(timer.cancel)
        r = await client.post("/next?art_mode=1&what=morning", headers=KEY)
        self.assertEqual(r.status, 200)
        self.assertEqual(self.rot.holding()["kind"], "morning")
        for _ in range(200):
            if (self.rot.holding() or {}).get("shown"):
                break
            await asyncio.sleep(0.05)
        await asyncio.sleep(0.3)  # time for a second one, if one were coming
        self.assertEqual(self.rot.holding()["key"], self.made_today("morning"))
        self.assertIs(self.rot.holding()["shown"], True)
        self.assertEqual(makes, ["morning"])
        self.assertEqual(len(self.tv.uploads), 1)
        self.assertEqual(self.tv.art_mode, "on")

    async def test_never_on_the_fixed_picture_on_the_wall(self):
        """Left out while it's on the wall: the hold ends and the next picture comes, without release()'s reset."""
        key = "My pictures:sample-2.jpg"
        self.rot.pool(self.rot.by_name["My pictures"])
        changed = time.time() - 60
        self.rot.state["recent"], self.rot.state["changed"] = [key], changed
        self.rot.hold("fixed", key, "My pictures: sample-2.jpg")
        self.rot.change = mock.AsyncMock(return_value=True)
        self.rot.release = mock.Mock()
        self.assertTrue(await self.rot.never())
        self.assertIsNone(self.rot.holding())
        self.rot.release.assert_not_called()
        self.rot.change.assert_awaited_once_with(join=True)
        self.assertEqual(self.rot.state["changed"], changed)

    async def test_fix_showing_while_music_plays_fixes_what_was_before(self):
        self.rot.pool(self.rot.by_name["My pictures"])
        await self.rot._put(b"\xff\xd8 picture", "My pictures: sample-2.jpg", "My pictures:sample-2.jpg", force=False)
        await self.rot._put(b"\xff\xd8 cover", "Music: song", "music:abc", force=False)
        self.rot.cfg["music"], self.rot.music, self.rot.music_at = True, {"key": "music:abc"}, time.time()
        self.assertTrue(self.rot.playing())
        self.rot.fix_showing()
        hold = self.rot.holding()
        self.assertEqual((hold["kind"], hold["key"], hold["label"]),
                         ("fixed", "My pictures:sample-2.jpg", "My pictures: sample-2.jpg"))

    async def test_music_over_hold_without_before_makes_it_again(self):
        self.rot.hold("morning")
        await self.put_made()
        await self.rot._put(b"\xff\xd8 cover", "Music: song", "music:abc", force=False)
        os.remove(self.rot.before_path)
        await self.rot._after_music(self.rot.wanted())
        self.assertIsNone(self.rot.holding()["key"])
        self.assertIs(self.rot.holding()["shown"], False)
        self.assertNotIn("before", self.rot.state.d)

    # MARK: - The schedule is gone

    async def test_old_state_and_settings_load(self):
        with open(os.path.join(self.data, "state.json"), "w") as f:
            json.dump({"made": {"morning": "2026-12-12", "on_morning": "2026-12-12"}, "tried": {"tonight": 5.5},
                       "woke": "2026-12-12T07:00:00+01:00", "woke_at": 1765519200.0, "slept": 1765490000}, f)
        week = [{"on": True, "from": "07:00", "until": "10:00"}] * 7
        with open(os.path.join(self.data, "settings.json"), "w") as f:
            json.dump({"fixed": {"key": "My pictures:sample-1.jpg", "until": 1}, "morning_time": "06:30",
                       "morning_days": week, "away_off": False, "night_timer_minutes": 10, "music_home_only": False,
                       "interval_minutes": 30}, f)
        rot = Rotation(fakes.options(self.pictures), self.data)
        self.assertIsNone(rot.holding())
        self.assertEqual(rot.wanted(), "rotation")
        settings = rot.settings()
        self.assertEqual(settings["interval_minutes"], 30)
        for k in OLD_SETTINGS + ("morning", "tonight", "tonight_time", "tonight_days", "morning_tv_on",
                                 "tonight_tv_on", "art_timer_minutes"):
            self.assertNotIn(k, settings)
        for k in ("made", "tried", "woke", "woke_at", "slept"):
            self.assertNotIn(k, rot.state.d)
        self.assertNotIn("schedule", rot.status())
        with self.assertRaises(ValueError):
            rot.set_settings({"away_off": True})

    async def test_no_guard(self):
        self.assertFalse(hasattr(Rotation, "guard"))
        self.assertNotIn("The schedule", inspect.getsource(entry.run))

    async def test_tv_timer_still_turned_off(self):
        self.assertEqual(self.tv.motion_timer, "60")
        self.rot.seen["art_mode"] = True
        with mock.patch.object(service, "POWER_LOOK", 0.05):
            task = asyncio.create_task(self.rot.watch_power())
            self.addCleanup(task.cancel)
            for _ in range(100):
                if self.tv.motion_timer == "off":
                    break
                await asyncio.sleep(0.05)
        self.assertEqual(self.tv.motion_timer, "off")
        self.assertEqual(self.rot.tv_timer, "off")

    async def test_music_ignores_home(self):
        cfg = fakes.options(self.pictures, ha_url=fakes.FAKE_HA, ha_token=fakes.FAKE_TOKEN, music=True)
        cfg.pop("home_entity", None)
        rot = Rotation(cfg, self.data)
        song = {"key": "music:a", "title": "Song", "artist": "Artist", "album": "Album", "cover": "/cover"}
        with mock.patch.object(rot.ha, "state", return_value={"state": "0", "attributes": {}}), \
                mock.patch.object(rot.ha, "playing", return_value=song):
            got = rot._listen()
        self.assertEqual(got, song)
        rot.music, rot.music_at = got, time.time()
        self.assertEqual(rot.wanted(), "music")

    # MARK: - A made picture that's no longer held gives way (_made_over)

    def last(self, key, unseen=None):
        self.rot.state["recent"], self.rot.state["changed"] = [key], time.time() - 18 * 3600
        if unseen:
            self.rot.state["unseen"] = unseen
        self.rot.seen["power"] = False
        self.rot._seen("power", True)

    async def test_made_picture_not_held_changes_now(self):
        self.last("morning:2026-11-23")
        self.assertLess(self.rot.change_at(), time.time())

    async def test_held_made_picture_gets_its_interval(self):
        self.rot.hold("morning", "morning:2026-11-23", "Morning picture")
        self.last("morning:2026-11-23")
        self.assertGreater(self.rot.change_at(), time.time())

    async def test_rotation_picture_gets_its_interval(self):
        self.last("My pictures:sample-1.jpg")
        self.assertGreater(self.rot.change_at(), time.time())

    async def test_unseen_made_picture_stays(self):
        self.rot.state["recent"], self.rot.state["unseen"] = ["morning:2026-11-23"], "morning"
        self.assertFalse(self.rot._made_over())


if __name__ == "__main__":
    unittest.main()
