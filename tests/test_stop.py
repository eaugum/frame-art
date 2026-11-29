"""AUG-1783: the add-on stops cleanly. SIGTERM (the Supervisor stopping or updating it) and SIGINT end run() as a real
cancellation: nothing is started again, the jobs and the pools are stopped, MQTT says offline, and the process is gone
within STOP_SECONDS even when a thread is busy or the clean-up hangs. next.jpg, before.jpg, the thumbnails and the
Stasera token are written through a temporary file: a write cut short (a full disk, kill -9) leaves the old file or the
new one, never a part, and what it left is removed at the next start."""
import asyncio
import builtins
import contextlib
import errno
import json
import os
import signal
import stat
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

import fake_tv
import fakes
from frameart import mqtt, stasera
from frameart import tv as tvmod
from frameart.service import Rotation
from test_jobs import Client
from test_smoke import Temp

HERE = os.path.dirname(os.path.abspath(__file__))
FRAME_ART = os.path.join(HERE, "..", "frame_art")

# __main__.run() with jobs that say when they're cancelled; mode makes one of them misbehave
RUN = r'''
import asyncio, logging, os, sys, time
sys.path[:0] = [%(frame_art)r, %(tests)r]
import fakes
from frameart import __main__ as entry, events, mqtt, threads
from frameart.service import Rotation

data, mode = %(data)r, %(mode)r
logging.basicConfig(level=logging.INFO, format="%%(levelname)s %%(message)s")
events.setup(data)
rot = Rotation(fakes.options(fakes.pictures(os.path.join(data, "pictures"))), data)


def say(*a):
    print(*a, flush=True)


def job(name):
    async def run(*a):
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            say(name, "cancelled")
            if mode == "blocked loop" and name == "rotation":
                time.sleep(60)  # a blocking call on the event loop
            while mode == "stubborn job" and name == "watch":
                try:
                    await asyncio.sleep(60)
                except asyncio.CancelledError:
                    pass
            raise
    return run


async def rotation():
    if mode == "busy thread":
        threads.FETCHERS.submit(time.sleep, 60)  # a source that takes its time
    say("ready")
    await job("rotation")()

for name in ("watch", "watch_power", "follow", "guard"):
    setattr(rot, name, job(name))
rot.run = rotation
mqtt.serve = lambda rot, cfg: job("mqtt")()
entry.i18n.keep = lambda ha: job("language")()
for pool in (threads.FETCHERS, threads.SCHEDULE):
    pool.shutdown = (lambda shutdown: lambda **kw: (say("pool shut down"), shutdown(**kw)))(pool.shutdown)
entry.STOP_SECONDS = 2
asyncio.run(entry.run(rot, {}, 0))
say("run returned")
'''

# __main__.run() while a change asked for through the API waits for the TV's answer to an upload it stored
API = r'''
import asyncio, logging, os, sys
sys.path[:0] = [%(frame_art)r, %(tests)r]
import fake_tv, fakes
from frameart import __main__ as entry, events, mqtt
from frameart import tv as tvmod
from frameart.service import Rotation

data = %(data)r
logging.basicConfig(level=logging.INFO, format="%%(levelname)s %%(message)s")
events.setup(data)
with open(os.path.join(data, "token.txt"), "w") as f:
    f.write(fake_tv.TOKEN)
art = tvmod._art
tvmod._art = lambda **kw: art(**dict(kw, key_press_delay=0))
rot = Rotation(fakes.options(fakes.pictures(os.path.join(data, "pictures")), morning=False, tonight=False), data)


async def idle(*a):
    await asyncio.Event().wait()


async def rotation():
    tv = fake_tv.FakeTV()
    await tv.start()
    tv.fail = {"upload_answer"}
    asyncio.create_task(rot.change(art_mode=True))  # what the API's /next does, outside the rotation's task
    while not tv.uploads:
        await asyncio.sleep(0.02)
    await asyncio.sleep(0.3)
    print("ready", flush=True)
    await idle()

for name in ("watch", "watch_power", "follow", "guard"):
    setattr(rot, name, idle)
rot.run = rotation
mqtt.serve = lambda rot, cfg: idle()
entry.i18n.keep = lambda ha: idle()
asyncio.run(entry.run(rot, {}, 0))
'''

JOBS = ("rotation", "watch", "watch_power", "follow", "guard", "mqtt", "language")


class Stop(Temp):
    def stop(self, mode, *signals, script=RUN):
        """Runs script (RUN), sends signals once it's ready (a tenth of a second apart); its exit code, seconds from
        the first signal to the end, and its output."""
        script = script % {"frame_art": FRAME_ART, "tests": HERE, "data": self.data, "mode": mode}
        p = subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             text=True)
        guard = threading.Timer(30, p.kill)
        guard.start()
        self.addCleanup(guard.cancel)
        out = []
        for line in p.stdout:
            out.append(line)
            if line.strip() == "ready":
                break
        started = time.monotonic()
        for i, sig in enumerate(signals):
            if i:
                time.sleep(0.1)
            p.send_signal(sig)
        out += p.stdout.readlines()
        code = p.wait()
        p.stdout.close()
        return code, time.monotonic() - started, "".join(out)

    def assert_clean(self, code, seconds, out, most=1.5):
        self.assertEqual(code, 0, out)
        self.assertLess(seconds, most, out)
        for name in JOBS:
            self.assertEqual(out.count("%s cancelled" % name), 1, "%s\n%s" % (name, out))
        self.assertEqual(out.count("pool shut down"), 2, out)

    def test_sigterm_ends_run_and_runs_the_clean_up(self):
        code, seconds, out = self.stop("", signal.SIGTERM)
        self.assert_clean(code, seconds, out)
        self.assertIn("SIGTERM: stopping", out)

    def test_sigint_too(self):
        self.assert_clean(*self.stop("", signal.SIGINT))

    def test_signals_again_while_stopping_change_nothing(self):
        code, seconds, out = self.stop("stubborn job", signal.SIGTERM, signal.SIGTERM, signal.SIGINT)
        self.assert_clean(code, seconds, out, most=2.5)  # waits for the stubborn job until a second before the end
        self.assertGreater(seconds, 0.8, out)

    def test_a_busy_thread_doesnt_hold_the_exit(self):
        self.assert_clean(*self.stop("busy thread", signal.SIGTERM))

    def test_an_upload_from_the_api_cut_short_is_still_found_and_recorded(self):
        """The verifier's B: the clean-up used to cancel samsungtvws' own reader too, so the lookup got no answer."""
        code, seconds, out = self.stop("", signal.SIGTERM, script=API)
        self.assertEqual(code, 0, out)
        self.assertLess(seconds, 7, out)
        with open(os.path.join(self.data, "state.json")) as f:
            self.assertEqual([u["content_id"] for u in json.load(f)["uploaded"]], ["MY_F0001"], out)

    def test_a_clean_up_that_hangs_is_ended_at_the_deadline(self):
        code, seconds, out = self.stop("blocked loop", signal.SIGTERM)
        self.assertEqual(code, 1, out)
        self.assertGreater(seconds, 1.8, out)
        self.assertLess(seconds, 3, out)
        self.assertIn("stopping anyway", out)


class Waiting(Client):
    """aiomqtt.Client that's connected until it's cancelled."""

    @property
    async def messages(self):
        await asyncio.Event().wait()
        yield


class MqttOffline(Temp, unittest.IsolatedAsyncioTestCase):
    async def test_offline_when_the_add_on_stops(self):
        """A clean disconnect doesn't send the will, so the device says offline itself."""
        client = Waiting([])
        device = mqtt.Device(self.rotation(), {"host": "127.0.0.1", "port": 1883})
        with mock.patch.object(mqtt.aiomqtt, "Client", client), mock.patch.object(mqtt, "LOOK_SECONDS", 3600):
            task = asyncio.create_task(device.run())
            for _ in range(200):
                if (mqtt.AVAILABILITY, b"online") in client.published:
                    break
                await asyncio.sleep(0.01)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(task, 5)
        self.assertEqual(client.published[-1], (mqtt.AVAILABILITY, b"offline"))


    async def test_offline_when_the_add_on_stops_while_subscribing(self):
        """A stop between connecting and the first message (a slow broker's SUBACK) says offline too."""
        client = Waiting([])
        subscribing = asyncio.Event()

        async def slow_suback(topic):
            subscribing.set()
            await asyncio.Event().wait()
        client.subscribe = slow_suback
        device = mqtt.Device(self.rotation(), {"host": "127.0.0.1", "port": 1883})
        with mock.patch.object(mqtt.aiomqtt, "Client", client), mock.patch.object(mqtt, "LOOK_SECONDS", 3600):
            task = asyncio.create_task(device.run())
            await asyncio.wait_for(subscribing.wait(), 5)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(task, 5)
        self.assertEqual(client.published[-1], (mqtt.AVAILABILITY, b"offline"))


class Lookup(Temp, unittest.IsolatedAsyncioTestCase):
    """A stop while an upload the TV didn't confirm is looked for in My Photos: the lookup finishes and the picture
    is recorded (the verifier's A)."""

    async def asyncSetUp(self):
        with open(os.path.join(self.data, "token.txt"), "w") as f:
            f.write(fake_tv.TOKEN)
        self.tv = fake_tv.FakeTV()
        await self.tv.start()
        self.addAsyncCleanup(self.tv.stop)
        art = tvmod._art
        quick = mock.patch.object(tvmod, "_art", lambda **kw: art(**dict(kw, key_press_delay=0)))
        quick.start()
        self.addCleanup(quick.stop)

    async def test_stopped_while_looking_for_an_unconfirmed_upload(self):
        async def upload(tv, jpeg, date=None):  # samsungtvws gives None without image_added in time
            return await tv.art.upload(jpeg, file_type="JPEG", matte="none", portrait_matte="none", date=date,
                                       timeout=0.5)
        looking, dated = asyncio.Event(), tvmod.TV.dated

        async def slow_dated(tv, date):
            looking.set()
            await asyncio.sleep(0.5)
            return await dated(tv, date)
        self.tv.fail = {"upload_answer"}
        rot = self.rotation(morning=False, tonight=False)
        with mock.patch.object(tvmod.TV, "upload", upload), mock.patch.object(tvmod.TV, "dated", slow_dated):
            change = asyncio.create_task(rot.change(art_mode=True))
            await asyncio.wait_for(looking.wait(), 10)
            change.cancel()  # the add-on stopping
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(change, 10)
        self.assertEqual(len(self.tv.photos), 1)
        with open(os.path.join(self.data, "state.json")) as f:
            self.assertEqual([u["content_id"] for u in json.load(f)["uploaded"]], self.tv.photos)


@contextlib.contextmanager
def disk_full():
    """What's written to any file goes half way, then No space left on device (shutil's sendfile too)."""
    real_open, real_sendfile = builtins.open, os.sendfile

    def opened(file, mode="r", *a, **kw):
        f = real_open(file, mode, *a, **kw)
        if set(mode) & set("wax+"):
            real_write = f.write

            def write(data):
                real_write(data[:len(data) // 2])
                f.flush()
                raise OSError(errno.ENOSPC, "No space left on device")
            f.write = write
        return f

    def sendfile(out_fd, in_fd, offset, count):
        real_sendfile(out_fd, in_fd, offset, os.fstat(in_fd).st_size // 2)
        raise OSError(errno.ENOSPC, "No space left on device")
    with mock.patch.object(builtins, "open", opened), mock.patch.object(os, "sendfile", sendfile):
        yield


class Atomic(Temp, unittest.IsolatedAsyncioTestCase):
    OLD = b"old picture " * 5000

    def rotation(self, **more):
        return super().rotation(**dict({"morning": False, "tonight": False}, **more))

    def put(self, path, data):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)

    def read(self, path):
        with open(path, "rb") as f:
            return f.read()

    def temporary(self):
        return [os.path.join(d, n) for d, _, names in os.walk(self.data) for n in names if n.endswith(".tmp")]

    def assert_kept(self, path, old, write):
        """write() cut short by a full disk leaves path as it was, and no temporary file."""
        self.put(path, old)
        with disk_full(), self.assertRaises(OSError):
            write()
        self.assertEqual(self.read(path), old)
        self.assertEqual(self.temporary(), [])

    def test_next_jpg(self):
        rot = self.rotation()
        self.assert_kept(rot.next_path, self.OLD, rot.prepared)
        got = rot.prepared()
        self.assertEqual(self.read(rot.next_path), got[0])

    def test_before_jpg(self):
        rot = self.rotation()
        self.put(rot.showing_path, b"showing " * 5000)
        rot.state["recent"] = ["My pictures:sample-1.jpg"]
        self.assert_kept(rot.before_path, self.OLD, rot._keep_before)
        self.assertNotIn("before", rot.state.d)
        rot._keep_before()
        self.assertEqual(self.read(rot.before_path), b"showing " * 5000)

    def test_a_thumbnail(self):
        rot = self.rotation()
        key = "My pictures:sample-1.jpg"
        self.assert_kept(rot._thumb_path(key), self.OLD, lambda: rot._keep_thumb(key, b"new " * 5000))
        rot._keep_thumb(key, b"new " * 5000)
        self.assertEqual(self.read(rot._thumb_path(key)), b"new " * 5000)

    async def poll(self, st, token):
        async def answered(*a, **kw):
            return 200, {"status": "approved", "token": token}
        with mock.patch.object(stasera, "POLL_SECONDS", 0), \
                mock.patch.object(stasera.asyncio, "to_thread", answered):
            await st._poll("secret", time.time() * 1000 + 60000)

    async def test_the_stasera_token(self):
        st = stasera.Stasera("http://127.0.0.1:9", self.data)
        old = b"OLD-STASERA-TOKEN-" * 1000
        self.put(st.token_path, old)
        os.chmod(st.token_path, 0o600)
        with disk_full(), self.assertRaises(OSError):
            await self.poll(st, "NEW-STASERA-TOKEN-" * 1000)
        self.assertEqual(self.read(st.token_path), old)
        self.assertEqual(self.temporary(), [])
        os.remove(st.token_path)
        await self.poll(st, "FAKE-STASERA-TOKEN")
        self.assertEqual(st.token(), "FAKE-STASERA-TOKEN")
        self.assertEqual(stat.S_IMODE(os.stat(st.token_path).st_mode), 0o600)

    def test_a_token_from_before_is_made_private_at_the_start(self):
        """0.45.0 wrote the Stasera token with the umask's permissions (0644)."""
        path = os.path.join(self.data, "stasera_token.txt")
        self.put(path, b"FAKE-STASERA-TOKEN")
        os.chmod(path, 0o644)
        self.rotation()
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        self.assertEqual(self.read(path), b"FAKE-STASERA-TOKEN")

    def test_what_a_cut_write_left_is_removed_at_the_start(self):
        left = [os.path.join(self.data, n) for n in ("next.jpg.a1b2.tmp", "before.jpg.c3d4.tmp",
                                                     "stasera_token.txt.e5f6.tmp")]
        left.append(os.path.join(self.data, "thumbs", "0123abcd.jpg.g7h8.tmp"))
        for path in left:
            self.put(path, b"part")
        self.put(os.path.join(self.data, "thumbs", "0123abcd.jpg"), b"kept")
        self.rotation()
        self.assertEqual(self.temporary(), [])
        self.assertEqual(os.listdir(os.path.join(self.data, "thumbs")), ["0123abcd.jpg"])


# Writes next.jpg, before.jpg, a thumbnail and the Stasera token through the add-on's own code, over and over
KILLED = r'''
import asyncio, os, sys, time
sys.path[:0] = [%(frame_art)r, %(tests)r]
import fakes
from frameart import events, stasera
from frameart.service import Rotation

data, n = %(data)r, %(n)d
events.setup(data)
rot = Rotation(fakes.options(fakes.pictures(os.path.join(data, "pictures")), morning=False, tonight=False), data)
stasera.POLL_SECONDS = 0


def write(i):
    content = (b"A" if i %% 2 else b"B") * n
    rot.pick = lambda: (content, "label", "My pictures:x.jpg")
    rot.state.d.pop("next", None)
    rot.prepared()
    with open(rot.showing_path + ".t", "wb") as f:
        f.write(content)
    os.replace(rot.showing_path + ".t", rot.showing_path)
    rot.state.d.pop("before", None)
    rot.state["recent"] = ["My pictures:x.jpg"]
    rot._keep_before()
    rot._keep_thumb("My pictures:x.jpg", content)

    async def answered(*a, **kw):
        return 200, {"status": "approved", "token": content.decode()}
    stasera.asyncio.to_thread = answered
    asyncio.run(rot.stasera._poll("secret", time.time() * 1000 + 60000))

write(1)
print("ready", flush=True)
i = 0
while True:
    write(i)
    i += 1
'''


class Killed(Temp):
    def test_killed_while_writing_each_file_is_whole(self):
        n = 1 << 20
        whole = (b"A" * n, b"B" * n)
        script = KILLED % {"frame_art": FRAME_ART, "tests": HERE, "data": self.data, "n": n}
        rot = None
        for i in range(10):
            with self.subTest(round=i):
                p = subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.PIPE)
                self.assertEqual(p.stdout.readline().strip(), b"ready")
                time.sleep(0.05 + i * 0.037)
                p.send_signal(signal.SIGKILL)
                p.wait()
                p.stdout.close()
                rot = Rotation(fakes.options(self.pictures), self.data)  # a new start
                for path in (rot.next_path, rot.before_path, rot._thumb_path("My pictures:x.jpg"),
                             rot.stasera.token_path):
                    with open(path, "rb") as f:
                        got = f.read()
                    self.assertTrue(got in whole, "%s: %d bytes, %d of them A" % (
                        os.path.basename(path), len(got), got.count(b"A")))
                tmp = [n for d, _, names in os.walk(self.data) for n in names if n.endswith(".tmp")]
                self.assertEqual(tmp, [])


if __name__ == "__main__":
    unittest.main()
