"""AUG-1775: a picture uploaded to the TV is in state.json at once, whatever fails after (choosing it, Art Mode, the
event log, deleting old ones, an interruption), so a retry after a restart uses it instead of uploading another; the
art channel is closed even when opening it fails or is interrupted; and power is pressed only when the TV has said it
isn't in Art Mode. Against the fake TV, failing at each step."""
import asyncio
import json
import os
import unittest
from unittest import mock

import fake_tv
from frameart import tv as tvmod
from test_smoke import Temp


class Uploads(Temp, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.token = os.path.join(self.data, "token.txt")
        with open(self.token, "w") as f:
            f.write(fake_tv.TOKEN)
        self.tv = fake_tv.FakeTV()
        await self.tv.start()
        self.addAsyncCleanup(self.tv.stop)
        art = tvmod._art  # samsungtvws waits a second after each request, as after a key
        quick = mock.patch.object(tvmod, "_art", lambda **kw: art(**dict(kw, key_press_delay=0)))
        quick.start()
        self.addCleanup(quick.stop)

    def rotation(self, **more):
        return super().rotation(**dict({"morning": False, "tonight": False}, **more))

    def recorded(self):
        """The content ids state.json has, read from the file (what a restart would know)."""
        with open(os.path.join(self.data, "state.json")) as f:
            return {u["content_id"] for u in json.load(f)["uploaded"]}

    def assert_all_recorded(self):
        self.assertEqual(set(self.tv.photos) - self.recorded(), set(), "pictures on the TV that state.json lacks")

    async def assert_closed(self):
        for _ in range(100):
            if not self.tv.connections():
                return
            await asyncio.sleep(0.05)
        self.fail("%d connections to the fake TV still open" % self.tv.connections())

    async def retry(self, uploads):
        """After a restart, with the TV well again: the change goes through without uploading again."""
        self.tv.fail = set()
        self.assertTrue(await self.rotation().change(art_mode=True))
        self.assertEqual(len(self.tv.uploads), uploads, "uploaded again")
        self.assertEqual(self.tv.current, self.tv.uploads[-1]["content_id"])
        self.assert_all_recorded()
        await self.assert_closed()

    async def fails(self, fail, error=Exception):
        self.tv.fail = set(fail)
        with self.assertRaises(error):
            await self.rotation().change(art_mode=True)
        self.assertEqual(len(self.tv.uploads), 1)
        self.assert_all_recorded()
        await self.assert_closed()

    async def test_choosing_it_fails(self):
        await self.fails({"select"})
        await self.retry(1)

    async def test_the_event_log_fails(self):
        real = tvmod.events.add

        def add(source, kind, *a, **kw):
            if kind in ("shown", "ready"):
                raise ValueError("a title the event log can't take")
            return real(source, kind, *a, **kw)

        with mock.patch("frameart.service.events.add", add):
            await self.fails(set(), ValueError)
        await self.retry(1)

    async def test_art_mode_fails_after_the_upload(self):
        self.tv.art_mode = "off"
        await self.fails({"set_artmode"}, RuntimeError)
        self.assertEqual(self.tv.power_keys(), 1)  # the TV said it wasn't in Art Mode
        await self.retry(1)

    async def test_cancelled_right_after_the_upload(self):
        upload = tvmod.TV.upload

        async def cancelled(tv, jpeg, date=None):
            got = await upload(tv, jpeg, date)
            asyncio.current_task().cancel()  # e.g. a timeout, or the add-on stopping
            return got

        with mock.patch.object(tvmod.TV, "upload", cancelled):
            await self.fails(set(), asyncio.CancelledError)
        await self.retry(1)

    async def test_cancelled_while_waiting_for_the_answer_to_the_upload(self):
        self.tv.fail = {"upload_answer"}
        change = asyncio.create_task(self.rotation().change(art_mode=True))
        while not self.tv.uploads:
            await asyncio.sleep(0.05)
        await asyncio.sleep(0.3)
        change.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await change
        self.assertEqual(len(self.tv.uploads), 1)
        self.assert_all_recorded()
        await self.assert_closed()
        await self.retry(1)

    async def test_no_answer_to_the_upload(self):
        async def upload(tv, jpeg, date=None):  # samsungtvws gives None without image_added in time (120 s in tv.py)
            return await tv.art.upload(jpeg, file_type="JPEG", matte="none", portrait_matte="none", date=date,
                                       timeout=0.5)

        self.tv.fail = {"upload_answer"}
        with mock.patch.object(tvmod.TV, "upload", upload):
            self.assertTrue(await self.rotation().change(art_mode=True))
        self.assertEqual(self.tv.current, self.tv.uploads[0]["content_id"])
        self.assertEqual(self.recorded(), set(self.tv.photos))
        await self.assert_closed()

    async def test_upload_refused(self):
        self.tv.fail = {"upload"}
        with self.assertRaises(Exception):
            await self.rotation().change(art_mode=True)
        self.assertEqual(self.tv.photos, [])
        await self.assert_closed()
        await self.retry(1)

    async def test_deleting_old_ones_fails(self):
        rot = self.rotation(keep=1)
        self.assertTrue(await rot.change(art_mode=True))
        self.tv.fail = {"delete"}
        with self.assertLogs("frameart.service", "WARNING"):  # the picture is up; cleaned next time
            self.assertTrue(await self.rotation(keep=1).change(art_mode=True))
        self.assertEqual(len(self.tv.photos), 2)
        self.assert_all_recorded()
        await self.assert_closed()
        self.tv.fail = set()
        self.assertTrue(await self.rotation(keep=1).change(art_mode=True))
        self.assertEqual(self.tv.photos, [self.tv.uploads[-1]["content_id"]])
        self.assertEqual(self.recorded(), set(self.tv.photos))

    async def test_the_same_picture_again_keeps_its_row_when_choosing_it_fails(self):
        rot = self.rotation()
        self.assertTrue(await rot.change(art_mode=True))
        key, label = rot.state["uploaded"][-1]["key"], rot.state.d["showing"]
        with open(rot.showing_path, "rb") as f:
            jpeg = f.read()
        self.tv.fail = {"select"}
        with self.assertRaises(Exception):
            async with rot.lock:
                await rot._put(jpeg, label, key, force=True)
        self.assertEqual([u["key"] for u in rot.state["uploaded"]], [key])
        self.assert_all_recorded()
        self.tv.fail = set()
        async with rot.lock:  # the same add-on, without a restart
            await rot._put(jpeg, label, key, force=True)
        self.assertEqual(len(self.tv.uploads), 1)
        self.assertEqual(self.recorded(), set(self.tv.photos))

    async def test_my_photos_cant_be_listed(self):
        self.tv.fail = {"list"}
        with self.assertLogs("frameart.service", "WARNING"):  # the clean-up waits
            self.assertTrue(await self.rotation().change(art_mode=True))
        self.assertEqual(len(self.tv.uploads), 1)
        self.assert_all_recorded()
        rot = self.rotation()
        key, label = rot.state["uploaded"][-1]["key"], rot.state.d["showing"]
        with open(rot.showing_path, "rb") as f:
            jpeg = f.read()
        with self.assertLogs("frameart.service", "WARNING"):  # the same picture, not found where it is: sent again
            async with rot.lock:
                await rot._put(jpeg, label, key, force=True)
        self.assertEqual(len(self.tv.uploads), 2)
        self.assertEqual(self.tv.current, self.tv.uploads[-1]["content_id"])
        self.assert_all_recorded()

    # MARK: - Someone else's picture, added while ours goes up

    def someone_else_adds_at_send_image(self, then=None):
        real = self.tv._art_request

        async def art_request(ws, req):
            if req["request"] == "send_image" and "MY_F9001" not in self.tv.photos:
                self.tv.photos.append("MY_F9001")  # a phone's, without our image_date
                if then:
                    then()
            await real(ws, req)

        self.tv._art_request = art_request

    async def assert_left_alone(self):
        """Never recorded, chosen or deleted: also not by the retry and the change after it (keep=1)."""
        self.assertNotIn("MY_F9001", self.recorded())
        self.tv.fail = set()
        for _ in range(2):
            self.assertTrue(await self.rotation(keep=1).change(art_mode=True))
        self.assertIn("MY_F9001", self.tv.photos)
        self.assertNotIn("MY_F9001", self.recorded())
        self.assertNotIn("MY_F9001", [s["content_id"] for s in self.tv.selected])

    async def test_someone_elses_picture_while_the_upload_is_refused(self):
        self.tv.fail = {"upload"}
        self.someone_else_adds_at_send_image()
        with self.assertRaises(Exception):
            await self.rotation().change(art_mode=True)
        await self.assert_left_alone()

    async def test_someone_elses_picture_while_cancelled_at_send_image(self):
        change = asyncio.create_task(self.rotation().change(art_mode=True))
        self.someone_else_adds_at_send_image(change.cancel)
        with self.assertRaises(asyncio.CancelledError):
            await change
        await self.assert_left_alone()

    async def test_someone_elses_picture_while_cancelled_waiting_for_the_answer(self):
        self.tv.fail = {"upload_answer"}
        self.someone_else_adds_at_send_image()
        change = asyncio.create_task(self.rotation().change(art_mode=True))
        while not self.tv.uploads:
            await asyncio.sleep(0.05)
        await asyncio.sleep(0.3)
        change.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await change
        self.assertEqual(self.recorded(), {self.tv.uploads[0]["content_id"]})  # ours, by its image_date
        await self.assert_left_alone()

    # MARK: - Opening the art channel

    async def test_opening_interrupted_before_the_tv_says_connect(self):
        self.tv.fail = {"connect"}
        with self.assertRaises(asyncio.TimeoutError):
            await asyncio.wait_for(tvmod.TV("127.0.0.1", self.token).__aenter__(), 1)
        await self.assert_closed()

    async def test_opening_interrupted_while_waiting_for_ready(self):
        self.tv.fail = {"ready"}
        with self.assertRaises(asyncio.TimeoutError):
            await asyncio.wait_for(tvmod.TV("127.0.0.1", self.token).__aenter__(), 1)
        await self.assert_closed()

    async def test_start_listening_fails(self):
        self.tv.fail = {"listen"}
        with self.assertRaises(Exception):
            async with tvmod.TV("127.0.0.1", self.token):
                pass
        await self.assert_closed()
        with self.assertRaises(Exception):
            await self.rotation().change(art_mode=True)
        self.assertEqual(self.tv.uploads, [])
        await self.assert_closed()
        await self.retry(1)

    async def test_remote_channel_interrupted_before_the_tv_says_connect(self):
        self.tv.fail = {"remote_connect"}
        with self.assertRaises(asyncio.TimeoutError):
            await asyncio.wait_for(tvmod.TV("127.0.0.1", self.token).power_off(), 1)
        await self.assert_closed()
        self.assertEqual(self.tv.power_keys(), 0)

    # MARK: - The power key

    async def test_no_power_key_when_art_mode_is_unknown(self):
        # set_artmode took, but the TV's answers about Art Mode come without a value: power would switch it off
        self.tv.art_mode = "off"
        self.tv.fail = {"artmode_unknown"}
        with self.assertRaises(RuntimeError):
            await self.rotation().change(art_mode=True)
        self.assertEqual(self.tv.power_keys(), 0)
        self.assertEqual(self.tv.art_mode, "on")
        self.assert_all_recorded()
        await self.assert_closed()
        await self.retry(1)

    async def test_art_mode_on_without_power_when_set_artmode_takes(self):
        self.tv.art_mode = "off"
        await self.retry(1)
        self.assertEqual(self.tv.power_keys(), 0)
        self.assertEqual(self.tv.art_mode, "on")


if __name__ == "__main__":
    unittest.main()
