"""AUG-1776: one odd answer doesn't stop a background job. A job that stops anyway is logged and started again; MQTT
numbers are checked and retained commands ignored; Frame TV's report and the TV's answers are checked for shape, depth
and size before tv_info.json keeps them, and a tv_info.json kept by an older version is read without stopping anything.
"""
import asyncio
import json
import os
import time
import unittest
from unittest import mock

import aiomqtt
from aiohttp.test_utils import TestClient, TestServer

import fake_tv
import fakes
from frameart import __main__ as entry
from frameart import api, events, mqtt, redact, service, threads
from frameart import tv as tvmod
from test_smoke import Temp

KEY = {"Authorization": "Bearer " + fakes.FAKE_KEY}
MAC = "AA:BB:CC:DD:EE:FF"


def nested(n):
    """A report n levels deep (each level an object)."""
    v = "x"
    for _ in range(n - 1):
        v = {"a": v}
    return {"settings": v} if n > 1 else v


class Message:
    def __init__(self, topic, payload, retain=False):
        self.topic, self.payload, self.retain = topic, payload.encode() if isinstance(payload, str) else payload, retain


class Client:
    """aiomqtt.Client for Device.run: the messages, then the broker gone. Publishing encodes text as paho does."""

    def __init__(self, messages):
        self.published, self._messages = [], messages

    def __call__(self, *a, **kw):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def publish(self, topic, payload=None, retain=False):
        self.published.append((topic, payload.encode("utf-8") if isinstance(payload, str) else payload))

    async def subscribe(self, topic):
        pass

    @property
    async def messages(self):
        for m in self._messages:
            yield m
            await asyncio.sleep(0)
        raise aiomqtt.MqttError("the broker went away")


class MqttNumbers(Temp):
    ODD = ("inf", "-inf", "Infinity", "1e999", "nan", "abc", "", " ", "9" * 5000, "1" * 40)

    def test_odd_numbers_are_turned_down(self):
        rot = self.rotation()
        device = mqtt.Device(rot, {})
        asked = []
        device._tv = lambda item, value: asked.append((item, value))
        sent = [("interval_minutes", p) for p in self.ODD + ("-1", "4", "1441")] + \
            [("tv_brightness", p) for p in self.ODD + ("-1", "11")]
        for name, payload in sent:
            with self.subTest(name=name, payload=payload[:20]):
                with self.assertLogs(level="INFO"):
                    device.command("frame_art/%s/set" % name, payload)
                self.assertEqual(events.since(0)[0][-1]["kind"], "failed")
        self.assertEqual(rot.settings()["interval_minutes"], 60)
        self.assertEqual(asked, [])

    def test_good_numbers_go_through(self):
        rot = self.rotation()
        device = mqtt.Device(rot, {})
        asked = []
        device._tv = lambda item, value: asked.append((item, value))
        device.command("frame_art/interval_minutes/set", "90.0")
        self.assertEqual(rot.settings()["interval_minutes"], 90)
        device.command("frame_art/tv_color_temperature/set", "-1")
        device.command("frame_art/tv_motion_sensitivity/set", "3")
        device.command("frame_art/tv_motion_sensitivity/set", "4")
        self.assertEqual(asked, [("color_temperature", "-1"), ("motion_sensitivity", "3")])

    def test_a_full_disk_doesnt_end_the_device(self):
        device = mqtt.Device(self.rotation(), {})
        with mock.patch.object(device.rot, "_keep", side_effect=OSError(28, "No space left on device")):
            device.command("frame_art/paused/set", "ON")
        self.assertEqual(events.since(0)[0][-1]["kind"], "failed")


class MqttRun(Temp, unittest.IsolatedAsyncioTestCase):
    async def run_device(self, rot, messages):
        client = Client(messages)
        device = mqtt.Device(rot, {"host": "127.0.0.1", "port": 1883})
        with mock.patch.object(mqtt.aiomqtt, "Client", client), mock.patch.object(mqtt, "LOOK_SECONDS", 3600):
            with self.assertRaises(aiomqtt.MqttError):  # only the broker going away ends it
                await device.run()
        return client

    async def test_retained_commands_are_ignored(self):
        rot = self.rotation()
        offs = []

        async def power_off():
            offs.append(1)
        rot.power_off = power_off
        await self.run_device(rot, [Message("frame_art/tv_power/set", "OFF", retain=True),
                                    Message("frame_art/interval_minutes/set", "inf", retain=True),
                                    Message("frame_art/paused/set", "ON", retain=True),
                                    Message("frame_art/interval_minutes/set", "30")])
        await asyncio.sleep(0)
        self.assertEqual(offs, [])
        self.assertFalse(rot.settings()["paused"])
        self.assertEqual(rot.settings()["interval_minutes"], 30)
        ignored = [e for e in events.since(0)[0] if e["kind"] == "ignored"]
        self.assertEqual(len(ignored), 3)
        self.assertIn("retained", ignored[0]["detail"])

    async def test_one_odd_message_doesnt_end_it(self):
        rot = self.rotation()
        await self.run_device(rot, [Message("frame_art/interval_minutes/set", "inf"),
                                    Message("frame_art/interval_minutes/set", "1e999"),
                                    Message("frame_art/category/set", "c" * 100000),
                                    Message("frame_art/interval_minutes/set", "45")])
        self.assertEqual(rot.settings()["interval_minutes"], 45)

    async def test_a_state_that_cant_be_built_doesnt_end_it(self):
        rot = self.rotation()
        with mock.patch.object(rot, "off_reason", side_effect=AttributeError("'str' object has no attribute 'get'")):
            await self.run_device(rot, [Message("frame_art/paused/set", "ON"),
                                        Message("frame_art/interval_minutes/set", "45")])
        self.assertEqual(rot.settings()["interval_minutes"], 45)

    async def test_a_title_with_half_an_emoji(self):
        """A lone surrogate in a picture's title (AUG-1774's attacker) is sent as U+FFFD."""
        rot = self.rotation()
        rot.state["showing"] = "Commons: Bild \ud83d"
        client = await self.run_device(rot, [Message("frame_art/paused/set", "ON"),
                                             Message("frame_art/interval_minutes/set", "45")])
        showing = [p for t, p in client.published if t == "frame_art/showing"]
        self.assertTrue(showing)
        self.assertEqual(json.loads(showing[-1])["title"], "Bild �")
        self.assertEqual(rot.settings()["interval_minutes"], 45)


class Report(Temp, unittest.IsolatedAsyncioTestCase):
    """POST /tv/report: what Frame TV sends goes in; the rest is turned down with 400, and nothing breaks after."""

    GOOD = {"firmware": "T-KSU2EDEUC-1302.5", "tizen": "6.5", "browser": "Chrome 85", "app_version": "1.2.0",
            "memory_free": 1, "memory_total": 2, "storage_free": 3, "storage_total": 4, "wifi_signal": 0.8,
            "settings": {"db/sp-kpi/power_off_reason": "POWER_KEY", "db/sysman/panel_display_time": 1234,
                         "db/menu/system/eco_solution/energy_saving": 0, "db/menu/system/hdmicec/on_off": 1,
                         "db/screend/settings/frame_backlight_info": [{"lux": 0, "osd_level": 0},
                                                                      {"lux": 7, "osd_level": 2}]}}

    async def asyncSetUp(self):
        self.rot = self.rotation()
        self.client = TestClient(TestServer(api.app(self.rot)))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def post(self, body):
        return await self.client.post("/tv/report", data=body if isinstance(body, str) else json.dumps(body),
                                      headers=dict(KEY, **{"Content-Type": "application/json"}))

    async def test_frame_tvs_report(self):
        r = await self.post(self.GOOD)
        self.assertEqual(r.status, 200)
        self.assertEqual(self.rot.off_reason(), "POWER_KEY")
        r = await self.client.get("/tv/info", headers=KEY)
        self.assertEqual((await r.json())["report"], self.GOOD)

    async def test_odd_reports_are_turned_down(self):
        self.assertEqual((await self.post(self.GOOD)).status, 200)
        for name, body in (("settings text", {"settings": "x"}), ("settings a list", {"settings": [1]}),
                           ("reason a list", {"settings": {"db/sp-kpi/power_off_reason": [1]}}),
                           ("reason an object", {"settings": {"db/sp-kpi/power_off_reason": {"a": 1}}}),
                           ("9 levels", nested(9)), ("500 levels", nested(500)),
                           ("20000 levels", "[" * 20000 + "]" * 20000),
                           ("not a number", '{"wifi_signal": NaN}'), ("infinite", '{"wifi_signal": 1e999}'),
                           ("over 10 kB", {"firmware": "x" * 10001}), ("a list", [1]), ("text", '"x"')):
            with self.subTest(name):
                r = await self.post(body)
                self.assertEqual(r.status, 400)
                self.assertEqual(self.rot.off_reason(), "POWER_KEY")
        self.assertEqual((await self.post(nested(8))).status, 200)
        r = await self.client.get("/tv/info", headers=KEY)
        self.assertEqual(r.status, 200)
        mqtt.Device(self.rot, {}).states()


class OldTvInfo(Temp, unittest.IsolatedAsyncioTestCase):
    """A tv_info.json kept by 0.45.0 with odd parts: those are left out, the rest is kept, and nothing raises."""

    async def check(self, saved):
        with open(os.path.join(self.data, "tv_info.json"), "w") as f:
            f.write(json.dumps(saved))
        rot = self.rotation()
        self.assertIsNone(rot._mac())
        self.assertIsNone(rot.off_reason())
        self.assertEqual(rot.art_settings(), {})
        mqtt.Device(rot, {}).states()
        client = TestClient(TestServer(api.app(rot)))
        await client.start_server()
        try:
            r = await client.get("/tv/info", headers=KEY)
            self.assertEqual(r.status, 200)
            got = await r.json()
            r = await client.post("/tv/report", json={"firmware": "T-NEW"}, headers=KEY)
            self.assertEqual(r.status, 200)
        finally:
            await client.close()
        return got

    async def test_odd_parts(self):
        for name, saved in (("art a number", {"art": 5}), ("art.settings a number", {"art": {"settings": 5}}),
                            ("an item a list", {"art": {"settings": [{"item": ["x"], "value": 1}]}}),
                            ("my_photos with objects", {"art": {"my_photos": [{}]}}),
                            ("report text", {"report": "x"}), ("report.settings text", {"report": {"settings": "x"}}),
                            ("reason a list", {"report": {"settings": {"db/sp-kpi/power_off_reason": [1]}}}),
                            ("report 700 deep", {"report": nested(700)}), ("device text", {"device": "x"}),
                            ("device.device a list", {"device": {"device": ["a"]}}),
                            ("wifiMac a list", {"device": {"device": {"wifiMac": ["a"]}}}),
                            ("wifiMac not a MAC", {"device": {"device": {"wifiMac": "x" * 100}}}),
                            ("apps with a number name", {"apps": [{"id": "a", "name": 5}]}),
                            ("art_at text", {"art_at": "x", "art": {}}), ("art_at huge", {"art_at": 10 ** 400}),
                            ("a list", [1, 2])):
            with self.subTest(name):
                got = await self.check(saved)
                self.assertNotIn("art_at", got)

    async def test_good_parts_stay(self):
        report = {"firmware": "T-1", "settings": {"db/sp-kpi/power_off_reason": "POWER_KEY"}}
        with open(os.path.join(self.data, "tv_info.json"), "w") as f:
            json.dump({"art": 5, "report": report, "report_at": 1, "device": {"device": {"wifiMac": MAC}}}, f)
        rot = self.rotation()
        self.assertEqual((rot.off_reason(), rot._mac(), rot.art_settings()), ("POWER_KEY", MAC, {}))
        self.assertEqual(rot._tv_info_saved(), {"report": report, "report_at": 1, "device": {"device": {"wifiMac": MAC}}})


class OrphanTimes(Temp):
    def test_a_part_left_out_takes_its_time_along(self):
        """Verifier's low 2: the TV tab doesn't say "reported at" with no report, and art is asked for again."""
        with open(os.path.join(self.data, "tv_info.json"), "w") as f:
            json.dump({"art": 5, "art_at": 1, "report": "x", "report_at": 2, "volume_at": 3,
                       "device": {"device": {}}, "device_at": 4}, f)
        self.assertEqual(self.rotation()._tv_info_saved(), {"device": {"device": {}}, "device_at": 4})


class TvAnswers(Temp, unittest.IsolatedAsyncioTestCase):
    """Odd answers on the TV's port 8001 aren't kept, and the power look goes on; a slow one has a deadline."""

    ODD = {"text": b'"x"', "a list": b"[1]", "device text": b'{"device": "x"}', "device a list": b'{"device": [1]}',
           "wifiMac a list": b'{"device": {"PowerState": "on", "wifiMac": ["a"]}}',
           "700 deep": b'{"device": {"PowerState": "on"}, "x": ' + b"[" * 700 + b"]" * 700 + b"}",
           "5 MB": b'{"device": {"PowerState": "on"}, "x": "' + b"x" * (5 * 2 ** 20) + b'"}',
           "NaN": b'{"device": {"PowerState": "on"}, "x": NaN}'}

    async def asyncSetUp(self):
        self.tv = fake_tv.FakeTV()
        await self.tv.start()
        self.addAsyncCleanup(self.tv.stop)

    async def test_odd_answers_arent_kept(self):
        for name, body in self.ODD.items():
            with self.subTest(name):
                self.tv.rest_body = body
                rot = self.rotation()
                self.assertIsNone(await rot._learn_mac())
                await rot.tv_info(fresh=True)
                rot = self.rotation()  # after a restart
                self.assertIsNone(rot._mac())
                self.assertNotIn("device", rot._tv_info_saved())
        self.tv.rest_body = json.dumps({"device": {"PowerState": "on", "wifiMac": MAC, "name": "Fake"}}).encode()
        self.assertEqual(await self.rotation()._learn_mac(), MAC)

    async def watch(self, rot):
        """watch_power() for a while; whether it saw the TV on."""
        with mock.patch.object(service, "POWER_LOOK", 0.01):
            task = asyncio.create_task(rot.watch_power())
            for _ in range(300):
                if (rot.seen["power"] is not None and rot._mac()) or task.done():
                    break
                await asyncio.sleep(0.01)
            self.assertFalse(task.done())
            task.cancel()
        return rot.seen["power"]

    async def test_the_power_look_goes_on(self):
        """The TV says it's on, then answers oddly when it's asked for its MAC address, then well again."""
        on = {"device": {"PowerState": "on"}}
        self.tv.rest_body = [json.dumps(on).encode(), b'{"device": "x"}',
                             json.dumps({"device": {"PowerState": "on", "wifiMac": MAC}}).encode()]
        rot = self.rotation()
        self.assertTrue(await self.watch(rot))
        self.assertEqual(rot._mac(), MAC)

    async def test_the_power_look_after_a_restart(self):
        """An odd answer kept by 0.45.0 in tv_info.json."""
        with open(os.path.join(self.data, "tv_info.json"), "w") as f:
            json.dump({"device": {"device": "x"}}, f)
        self.tv.rest_body = json.dumps({"device": {"PowerState": "on", "wifiMac": MAC}}).encode()
        rot = self.rotation()
        self.assertTrue(await self.watch(rot))
        self.assertEqual(rot._mac(), MAC)

    async def test_an_answer_without_a_mac_isnt_asked_for_at_every_look(self):
        """Attacker's L2: a wifiMac that isn't one is asked for again at most every MAC_LOOK, so tv_info.json isn't
        written at every power look."""
        self.tv.rest_body = json.dumps({"device": {"PowerState": "on", "wifiMac": "nope"}}).encode()
        rot = self.rotation()
        writes = []
        real = service._write
        with mock.patch.object(service, "POWER_LOOK", 0.02), \
                mock.patch.object(service, "_write", lambda path, text: writes.append(path) or real(path, text)):
            task = asyncio.create_task(rot.watch_power())
            await asyncio.sleep(1)
            task.cancel()
        self.assertTrue(rot.seen["power"])
        self.assertEqual(len([w for w in writes if w.endswith("tv_info.json")]), 1)

    async def test_a_slow_answer_has_a_deadline(self):
        self.tv.rest_body, self.tv.rest_trickle = json.dumps({"device": {"PowerState": "on"}}).encode(), 0.2
        start = time.monotonic()
        with self.assertRaises(TimeoutError):
            await asyncio.to_thread(tvmod.device, "127.0.0.1", 1)
        self.assertLess(time.monotonic() - start, 3)
        self.assertFalse(await asyncio.to_thread(tvmod.powered_on, "127.0.0.1", 1))


class Jobs(Temp, unittest.IsolatedAsyncioTestCase):
    """__main__.run(): a job that stops is logged and started again; one that returns isn't; stopping stops them."""

    async def asyncSetUp(self):
        for where, name, value in ((entry, "RESTART_FIRST", 0.01), (entry, "RESTART_MAX", 0.05),
                                   (threads, "FETCHERS", mock.Mock()), (threads, "SCHEDULE", mock.Mock())):
            patch = mock.patch.object(where, name, value)  # run() shuts the pools down at the end
            patch.start()
            self.addCleanup(patch.stop)
        self.calls = {}

    def once(self, name, error):
        """A job that raises error the first time, and then runs until it's cancelled."""
        async def job(*a):
            self.calls[name] = self.calls.get(name, 0) + 1
            if self.calls[name] == 1:
                raise error
            await asyncio.Event().wait()
        return job

    async def test_jobs_that_stop_start_again(self):
        rot = mock.Mock()
        for name in ("watch", "watch_power", "follow", "guard"):
            setattr(rot, name, self.once(name, RuntimeError(name)))
        rot.run = self.once("run", asyncio.CancelledError())  # from a library's future, not the add-on stopping
        with mock.patch.object(mqtt, "serve", self.once("mqtt", OverflowError("inf"))), \
                mock.patch.object(entry.i18n, "keep", self.once("language", KeyError("x"))), \
                self.assertLogs("frameart", level="ERROR") as logged:
            task = asyncio.create_task(entry.run(rot, {}, 0))
            for _ in range(300):
                if len(self.calls) == 7 and all(n >= 2 for n in self.calls.values()):
                    break
                await asyncio.sleep(0.01)
        self.assertEqual(self.calls, dict.fromkeys(("mqtt", "watch", "watch_power", "follow", "guard", "language",
                                                    "run"), 2))
        self.assertFalse(task.done())
        restarted = [e for e in events.since(0)[0] if e["kind"] == "restarted"]
        self.assertEqual(len(restarted), 7)
        self.assertEqual(len(logged.records), 7)
        self.assertIn("MQTT stopped (OverflowError: inf)", "\n".join(e["detail"] for e in restarted))
        task.cancel()  # the add-on stopping
        with self.assertRaises(asyncio.CancelledError):
            await asyncio.wait_for(task, 1)

    async def test_the_log_has_where_but_not_the_key(self):
        """An exception's message is masked in the log line, its traceback included, and the frames are there."""
        self.addCleanup(redact.hide, redact._key)
        redact.hide(fakes.FAKE_KEY)
        calls = []

        async def broken():
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("key %s refused" % fakes.FAKE_KEY)
        with self.assertLogs("frameart", level="ERROR") as logged:
            await asyncio.wait_for(entry.keep("x", "rotation", broken), 1)
        text = "\n".join(logged.output)
        self.assertNotIn(fakes.FAKE_KEY, text)
        self.assertIn("Traceback", text)
        self.assertIn('raise RuntimeError("key %s refused" % fakes.FAKE_KEY)', text)

    async def test_an_exception_that_cant_be_told(self):
        """An exception whose str() raises (attacker's L3) is still logged by its name and the job started again."""
        class Mute(Exception):
            def __str__(self):
                raise ValueError("no text")
        calls = []

        async def broken():
            calls.append(1)
            if len(calls) == 1:
                raise Mute()
        with self.assertLogs("frameart", level="ERROR"):
            await asyncio.wait_for(entry.keep("x", "rotation", broken), 1)
        self.assertEqual(len(calls), 2)
        self.assertIn("x stopped (Mute)", events.since(0)[0][-1]["detail"])

    async def test_a_job_that_returns_stays_ended(self):
        calls = []

        async def nothing_to_do():
            calls.append(1)
        await asyncio.wait_for(entry.keep("MQTT", "mqtt", nothing_to_do), 1)
        await asyncio.sleep(0.1)
        self.assertEqual(calls, [1])

    async def test_waits_longer_each_time(self):
        pauses = []
        sleep = asyncio.sleep

        async def nap(seconds):
            pauses.append(seconds)
            await sleep(0)

        async def broken():
            if len(pauses) >= 6:
                return
            raise RuntimeError("x")
        with mock.patch.object(entry, "RESTART_FIRST", 10), mock.patch.object(entry, "RESTART_MAX", 60), \
                mock.patch.object(entry.asyncio, "sleep", nap), self.assertLogs("frameart", level="ERROR"):
            await entry.keep("x", "rotation", broken)
        self.assertEqual(pauses, [10, 20, 40, 60, 60, 60])


class StrayCancel(Temp, unittest.IsolatedAsyncioTestCase):
    async def test_the_rotation_goes_on_after_a_stray_cancel(self):
        """AUG-1775's verifier (N2): samsungtvws' cancelled future raises CancelledError in a change; the rotation
        tries again later, and stops only when it's cancelled itself."""
        rot = self.rotation(morning=False, tonight=False)
        calls, second = [], asyncio.Event()

        async def change(**kw):
            calls.append(1)
            if len(calls) == 1:
                raise asyncio.CancelledError()
            second.set()
            await asyncio.Event().wait()
        rot.change = change
        with mock.patch.object(service, "RETRY_MINUTES", 0.0005):
            task = asyncio.create_task(rot.run())
            await asyncio.wait_for(second.wait(), 5)
            self.assertFalse(task.done())
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(task, 1)
        self.assertIn("not_answering", [e["kind"] for e in events.since(0)[0]])

    def test_stopping(self):
        async def check():
            self.assertFalse(threads.stopping(asyncio.CancelledError()))
            self.assertFalse(threads.stopping(RuntimeError()))
            asyncio.current_task().cancel()
            try:
                await asyncio.sleep(1)
            except asyncio.CancelledError as e:
                return threads.stopping(e)
        self.assertTrue(asyncio.run(check()))


class UploadRetry(Temp, unittest.IsolatedAsyncioTestCase):
    async def test_a_retry_after_a_time_out_waits_for_its_own_answer(self):
        """The TV took the picture but never said so: each try waits its time, none ends at once with
        samsungtvws' cancelled future (AUG-1775's verifier, N2)."""
        token = os.path.join(self.data, "token.txt")
        with open(token, "w") as f:
            f.write(fake_tv.TOKEN)
        tv = fake_tv.FakeTV()
        await tv.start()
        self.addAsyncCleanup(tv.stop)
        tv.fail = {"upload_answer"}
        art, ask = tvmod._art, tvmod.TV._ask
        with mock.patch.object(tvmod, "_art", lambda **kw: art(**dict(kw, key_press_delay=0))), \
                mock.patch.object(tvmod.TV, "_ask", lambda self, call, wait=30, tries=4: ask(self, call, min(wait, 1),
                                                                                             tries)):
            async with tvmod.TV("127.0.0.1", token) as t:
                with self.assertRaises(RuntimeError):
                    await t.upload(b"\xff\xd8" + b"0" * 1000)
        self.assertEqual(len(tv.uploads), 3)


if __name__ == "__main__":
    unittest.main()
