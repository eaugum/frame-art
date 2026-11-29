"""AUG-1778: state.json and tv_info.json are saved safely. One save of state.json at a time, each through a temporary file
of its own, from the event loop and the sources' threads at once; a TV tab refresh keeps what was kept while it waited;
`bad` has no duplicates and a limit; a state.json of the wrong shape starts and keeps what's sound."""
import asyncio
import io
import json
import os
import signal
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

from PIL import Image

from frameart import service
from frameart import tv as tvmod
from frameart.service import State
from test_smoke import Temp


class Paused:
    """Stands in for open() in service: the first file written pauses once after `at` characters and starts `other`
    in a thread, waiting up to a second for it to finish (a save that holds a lock makes it wait the whole second)."""

    def __init__(self, other, at):
        self.other, self.at, self.armed = other, at, True
        self.errors, self.done = [], threading.Event()

    def run_other(self):
        try:
            self.other()
        except Exception as e:
            self.errors.append(e)
        finally:
            self.done.set()

    def __call__(self, file, mode="r", *args, **kw):
        f = open(file, mode, *args, **kw)
        if "w" not in mode or not self.armed:
            return f
        self.armed = False
        real_write, written, outer = f.write, [0], self

        def write(s):
            if written[0] is not None and written[0] + len(s) >= outer.at:
                cut = max(0, outer.at - written[0])
                real_write(s[:cut])
                f.flush()
                written[0] = None
                threading.Thread(target=outer.run_other).start()
                outer.done.wait(1)
                return real_write(s[cut:]) + cut
            if written[0] is not None:
                written[0] += len(s)
            return real_write(s)
        f.write = write
        return f


def sample_state():
    return {"uploaded": [{"content_id": "MY_F%04d" % i, "key": "My pictures:sample-1.jpg", "at": i} for i in range(3)],
            "recent": ["My pictures:sample-%d.jpg" % (i % 3 + 1) for i in range(50)],
            "bad": ["My pictures:gone-%d.jpg" % i for i in range(200)],
            "pools": {"My pictures": {"at": 1, "keys": ["k%05d.jpg" % i for i in range(5000)], "wide": True}}}


class SavesTest(Temp):
    def setUp(self):
        super().setUp()
        self.path = os.path.join(self.data, "state.json")
        with open(self.path, "w") as f:
            json.dump(sample_state(), f)

    def test_a_save_beside_another_keeps_a_whole_file_and_both_go_through(self):
        state = State(self.path)

        def other():  # a thread leaves a picture out and saves while the first save is half written
            state["bad"].append("My pictures:new.jpg")
            state.save()

        paused = Paused(other, at=2000)  # after "bad", before the pools
        with mock.patch.object(service, "open", paused, create=True):
            state.save()
        self.assertTrue(paused.done.wait(5))
        self.assertEqual(paused.errors, [])
        with open(self.path) as f:
            saved = json.load(f)  # not damaged
        self.assertIn("My pictures:new.jpg", saved["bad"])
        self.assertIn("My pictures:new.jpg", State(self.path)["bad"])
        self.assertEqual(saved["pools"], sample_state()["pools"])
        self.assertEqual([n for n in os.listdir(self.data) if n.startswith("state.json.")], [])

    def test_saves_from_many_threads_while_one_changes_the_state(self):
        state = State(self.path)
        errors, stop = [], threading.Event()

        def change():  # a listing in the background: pools come and go
            i = 0
            while not stop.is_set():
                state["pools"]["Source %d" % (i % 50)] = {"at": i, "keys": ["a", "b"], "wide": True}
                state["pools"].pop("Source %d" % ((i + 25) % 50), None)
                state["bad"].append("x:%d" % i)
                i += 1

        def saves():
            for _ in range(15):
                try:
                    state.save()
                except Exception as e:
                    errors.append(repr(e))
        changer = threading.Thread(target=change)
        changer.start()
        savers = [threading.Thread(target=saves) for _ in range(4)]
        for t in savers:
            t.start()
        for t in savers:
            t.join()
        stop.set()
        changer.join()
        self.assertEqual(errors, [])
        with open(self.path) as f:
            json.load(f)

    def test_a_save_that_fails_before_the_rename_leaves_the_last_one(self):
        state = State(self.path)
        state["changed"] = 1
        state.save()
        state["changed"] = 2
        with mock.patch.object(service.os, "replace", side_effect=OSError("cut short")):
            with self.assertRaises(OSError):
                state.save()
        self.assertEqual(State(self.path)["changed"], 1)
        state.save()
        self.assertEqual(State(self.path)["changed"], 2)
        self.assertEqual([n for n in os.listdir(self.data) if n.startswith("state.json.")], [])

    def test_the_new_file_is_on_the_disk_before_the_rename(self):
        state, order = State(self.path), []
        fsync, replace = os.fsync, os.replace

        def synced(fd):
            order.append(("fsync", os.fstat(fd).st_size))
            fsync(fd)

        def replaced(src, dst):
            order.append(("replace", os.path.basename(dst)))
            replace(src, dst)
        with mock.patch.object(service.os, "fsync", synced), mock.patch.object(service.os, "replace", replaced):
            state.save()
        size = os.path.getsize(self.path)
        self.assertEqual(order, [("fsync", size), ("replace", "state.json")])  # the whole text, then the rename

    def test_killed_while_saving_the_file_is_whole_and_nothing_is_lost(self):
        here = os.path.dirname(os.path.abspath(__file__))
        script = ("import sys; sys.path[:0] = [%r, %r]\n"
                  "from frameart.service import State\n"
                  "s = State(%r)\n"
                  "print('ready', flush=True)\n"
                  "while True:\n"
                  "    s['changed'] += 1\n"
                  "    s.save()\n") % (os.path.join(here, "..", "frame_art"), here, self.path)
        for i in range(10):
            with self.subTest(round=i):
                p = subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.PIPE)
                self.assertEqual(p.stdout.readline().strip(), b"ready")
                time.sleep(0.05 + i * 0.03)
                p.send_signal(signal.SIGKILL)
                p.wait()
                p.stdout.close()
                with open(self.path) as f:
                    saved = json.load(f)
                self.assertEqual(saved["pools"], sample_state()["pools"])
                self.assertEqual(len(saved["uploaded"]), 3)
        State(self.path)  # a new start clears what a save cut short left
        self.assertEqual([n for n in os.listdir(self.data) if n.startswith("state.json.")], [])

    def test_a_state_from_0_45_0_loads_as_it_was(self):
        old = dict(sample_state(), never=["My pictures:gone-1.jpg"], unfit=["My pictures:gone-2.jpg"], changed=17.5,
                   made={"morning": "2026-11-27", "tonight_none": "2026-11-26"}, tried={"tonight": 1764200000.5},
                   history=[{"key": "My pictures:sample-1.jpg", "label": "My pictures: sample-1.jpg", "at": 9}],
                   shown_at={"My pictures:sample-1.jpg": 9}, showing="My pictures: sample-1.jpg",
                   next={"label": "My pictures: sample-2.jpg", "key": "My pictures:sample-2.jpg", "made": False},
                   before={"key": "My pictures:sample-1.jpg", "label": None}, music_shown="music:abc",
                   unseen="morning", woke="2026-11-27T07:00:00+01:00", woke_at=1764223200.1, slept=1764190000)
        with open(self.path, "w") as f:
            json.dump(old, f, indent=1)
        state = State(self.path)
        self.assertEqual(state.d, old)
        state.save()
        with open(self.path) as f:
            self.assertEqual(json.load(f), old)


class BadTest(Temp):
    def test_no_duplicates_from_thumb_choose_or_an_old_file(self):
        folder = os.path.join(self.data, "square")
        os.makedirs(folder)
        Image.new("RGB", (600, 600)).save(os.path.join(folder, "square.jpg"))
        with open(os.path.join(self.data, "state.json"), "w") as f:
            json.dump({"bad": ["Square:a.jpg", "Square:a.jpg", "Square:b.jpg", "Square:a.jpg"],
                       "never": ["Square:a.jpg", "Square:a.jpg"], "unfit": ["Square:b.jpg", "Square:b.jpg"]}, f)
        rot = self.rotation(sources=[{"category": "Square", "name": "Square", "type": "folder", "query": folder}])
        self.assertEqual(rot.state["bad"], ["Square:a.jpg", "Square:b.jpg"])
        self.assertEqual(rot.state["never"], ["Square:a.jpg"])
        self.assertEqual(rot.state["unfit"], ["Square:b.jpg"])
        rot.pool(rot.sources[0])
        for _ in range(5):
            with self.assertRaises(service.sources.Skip):
                rot.thumb("Square:square.jpg")
        with mock.patch.object(service.Rotation, "_put"):
            for _ in range(3):
                with self.assertRaises(ValueError):
                    asyncio.run(rot.choose("Square:square.jpg"))
        self.assertEqual(rot.state["bad"].count("Square:square.jpg"), 1)
        self.assertEqual(rot.state["unfit"].count("Square:square.jpg"), 1)
        got = asyncio.run(rot.gallery("Square"))
        self.assertEqual(got["random"], [])  # still left out

    def test_bad_has_a_limit_the_oldest_unfit_go_first(self):
        rot = self.rotation()
        never = ["My pictures:never-%d.jpg" % i for i in range(5)]
        for k in never:
            rot._leave_out(k, "never")
        n = 10500
        for i in range(n):
            rot._leave_out("My pictures:unfit-%05d.jpg" % i, "unfit")
        bad = rot.state["bad"]
        self.assertLess(len(bad), n)
        self.assertEqual(len(bad), service.BAD_MAX)
        self.assertEqual(len(set(bad)), len(bad))
        self.assertEqual(bad[:5], never)  # the owner's choice stays
        self.assertEqual(bad[-1], "My pictures:unfit-%05d.jpg" % (n - 1))  # the newest stay
        self.assertNotIn("My pictures:unfit-00000.jpg", bad)
        self.assertEqual(rot.state["unfit"], bad[5:])
        self.assertEqual(rot.state["never"], never)
        self.assertTrue(rot.pick())
        rot.state.save()
        again = State(os.path.join(self.data, "state.json"))
        self.assertEqual(again["bad"], bad)

    def test_an_old_file_over_the_limit_is_trimmed_when_read(self):
        bad = ["My pictures:old-%05d.jpg" % i for i in range(12000)]
        with open(os.path.join(self.data, "state.json"), "w") as f:
            json.dump({"bad": bad + bad[:100], "never": bad[:10], "unfit": bad[10:]}, f)
        state = State(os.path.join(self.data, "state.json"))
        self.assertEqual(len(state["bad"]), service.BAD_MAX)
        self.assertEqual(state["bad"][:10], bad[:10])
        self.assertEqual(state["bad"][-1], bad[-1])
        self.assertEqual(state["never"], bad[:10])
        self.assertEqual(state["unfit"], state["bad"][10:])


class WrongShapeTest(Temp, unittest.IsolatedAsyncioTestCase):
    def write(self, raw):
        with open(os.path.join(self.data, "state.json"), "w") as f:
            f.write(raw if isinstance(raw, str) else json.dumps(raw))

    async def starts(self):
        rot = self.rotation()
        rot.status()
        rot.wanted()
        rot.due()
        rot.prepared()
        await rot.gallery("My pictures")
        self.assertTrue(rot.pick())
        rot.state.save()
        return rot

    async def test_wrong_types_start(self):
        for raw in ([], 5, "x", None, {"history": 5}, {"history": [3, {"nokey": 1}, {"key": 1, "label": "x"}]},
                    {"uploaded": {"a": 1}, "recent": "abc", "bad": 7, "never": None, "unfit": {"x": 1}},
                    {"changed": "now", "made": [], "tried": [], "shown_at": [1]},
                    {"next": "x", "before": [], "woke_at": "x", "slept": [], "unseen": 5},
                    {"next": {"key": 5}, "before": {"label": "x"}, "tried": {"morning": "x"},
                     "shown_at": {"My pictures:sample-1.jpg": "x"}}):
            with self.subTest(raw=raw):
                self.write(raw)
                await self.starts()

    async def test_the_sound_fields_are_kept(self):
        good = {"uploaded": [{"content_id": "MY_F0001", "key": "My pictures:sample-1.jpg", "at": 1}],
                "recent": ["My pictures:sample-1.jpg"], "never": ["My pictures:sample-3.jpg"],
                "history": [{"key": "My pictures:sample-1.jpg", "label": "My pictures: sample-1.jpg", "at": 5}],
                "shown_at": {"My pictures:sample-1.jpg": 5}, "tried": {"tonight": 12.5},
                "showing": "My pictures: sample-1.jpg", "woke": "2026-11-27T07:00:00+01:00"}
        raw = {"uploaded": good["uploaded"] + ["junk", {"key": 5}], "recent": good["recent"] + [7, None],
               "bad": ["My pictures:sample-3.jpg", 1], "never": good["never"] + [{}], "unfit": "abc",
               "history": good["history"] + [{"nokey": 1}, 3, {"key": "x", "label": 2, "at": 1}],
               "shown_at": dict(good["shown_at"], **{"My pictures:sample-2.jpg": "yesterday"}),
               "changed": "now", "made": [], "tried": dict(good["tried"], morning="x"),
               "next": "x", "before": 3, "woke_at": "x", "slept": [],
               "showing": good["showing"], "woke": good["woke"]}
        self.write(raw)
        rot = self.rotation()
        for k, v in good.items():
            self.assertEqual(rot.state[k], v, k)
        self.assertEqual(rot.state["bad"], ["My pictures:sample-3.jpg"])
        self.assertEqual((rot.state["unfit"], rot.state["changed"], rot.state["made"]), ([], 0, {}))
        for k in ("next", "before", "woke_at", "slept"):
            self.assertNotIn(k, rot.state.d)
        await self.starts()

    async def test_never_and_unfit_stay_left_out_when_bad_is_damaged(self):
        never, unfit = "My pictures:sample-3.jpg", "My pictures:sample-2.jpg"
        for bad in (7, "x", None, {"a": 1}):
            with self.subTest(bad=bad):
                self.write({"bad": bad, "never": [never], "unfit": [unfit]})
                rot = self.rotation()
                self.assertEqual(rot.state["bad"], [never, unfit])
                rot.pool(rot.sources[0])  # listed, so the gallery has the pictures to offer
                got = await rot.gallery("My pictures")
                self.assertEqual([g["key"] for g in got["random"]], ["My pictures:sample-1.jpg"])
                for _ in range(10):
                    self.assertEqual(rot.pick()[2], "My pictures:sample-1.jpg")

    async def test_bad_keeps_its_order_and_gets_what_never_and_unfit_add(self):
        self.write({"bad": ["My pictures:b.jpg", "My pictures:n.jpg"], "never": ["My pictures:n.jpg", "My pictures:m.jpg"],
                    "unfit": ["My pictures:u.jpg", "My pictures:b.jpg"]})
        rot = self.rotation()
        self.assertEqual(rot.state["bad"], ["My pictures:b.jpg", "My pictures:n.jpg", "My pictures:m.jpg",
                                            "My pictures:u.jpg"])

    async def test_a_tv_info_of_the_wrong_shape(self):
        with open(os.path.join(self.data, "tv_info.json"), "w") as f:
            json.dump([], f)
        rot = self.rotation()
        self.assertIsNone(rot._mac())
        self.assertIsNone(rot.off_reason())
        self.assertEqual(rot.art_settings(), {})
        rot.tv_report({"firmware": "T-1"})
        with open(os.path.join(self.data, "tv_info.json")) as f:
            self.assertEqual(json.load(f)["report"], {"firmware": "T-1"})


class TvInfoTest(Temp, unittest.IsolatedAsyncioTestCase):
    def slow_device(self):
        asked, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def device(host, timeout=10):
            asked.set()
            release.wait(10)
            return {"device": {"PowerState": "off", "wifiMac": "AA:BB:CC:DD:EE:FF", "name": "The Frame"}}
        return device, asked, release

    async def test_a_refresh_keeps_a_report_and_settings_kept_while_it_waited(self):
        rot = self.rotation()
        rot.tv_report({"firmware": "old"})
        device, asked, release = self.slow_device()
        settings = [{"item": "brightness", "value": "7"}]
        with mock.patch.object(tvmod, "device", device):
            refresh = asyncio.create_task(rot.tv_info(fresh=True))
            await asyncio.to_thread(asked.wait, 10)
            rot.tv_report({"firmware": "T-NEW"})  # Frame TV's report, while the TV is asked
            rot._keep_art_settings(settings)  # brightness set from the TV tab
            release.set()
            got = await refresh
        with open(os.path.join(self.data, "tv_info.json")) as f:
            saved = json.load(f)
        for name, d in (("saved", saved), ("answer", got), ("memory", rot._tv_info)):
            with self.subTest(name):
                self.assertEqual(d["report"], {"firmware": "T-NEW"})
                self.assertEqual(d["art"]["settings"], settings)
                self.assertEqual(d["device"]["device"]["wifiMac"], "AA:BB:CC:DD:EE:FF")
        self.assertEqual(rot.art_settings(), {"brightness": "7"})

    async def test_learning_the_mac_keeps_a_report_kept_while_it_waited(self):
        rot = self.rotation()
        device, asked, release = self.slow_device()
        with mock.patch.object(tvmod, "device", device):
            learn = asyncio.create_task(rot._learn_mac())
            await asyncio.to_thread(asked.wait, 10)
            rot.tv_report({"firmware": "T-NEW"})
            release.set()
            self.assertEqual(await learn, "AA:BB:CC:DD:EE:FF")
        with open(os.path.join(self.data, "tv_info.json")) as f:
            self.assertEqual(json.load(f)["report"], {"firmware": "T-NEW"})


class WatchPowerTest(Temp, unittest.IsolatedAsyncioTestCase):
    async def test_an_error_doesnt_end_the_watching(self):
        rot = self.rotation()
        looks = []

        def seen(name, on):
            looks.append(on)
            if len(looks) == 1:
                raise FileNotFoundError("state.json.tmp")  # what an overlapping save raised before
        with mock.patch.object(service, "POWER_LOOK", 0.01), \
                mock.patch.object(tvmod, "powered_on", lambda host, timeout=10: False), \
                mock.patch.object(rot, "_seen", seen), mock.patch.object(service.log, "warning"):
            task = asyncio.create_task(rot.watch_power())
            for _ in range(300):
                if len(looks) >= 3 or task.done():
                    break
                await asyncio.sleep(0.01)
            self.assertFalse(task.done())
            task.cancel()
        self.assertGreaterEqual(len(looks), 3)


if __name__ == "__main__":
    unittest.main()
