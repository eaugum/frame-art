"""AUG-1784: the weather in any unit (A41), a second Stasera link and an unlink while waiting (A35, SA29), and
scripts/remote_probe.py saying "saved" (A43). Against fakes only."""
import asyncio
import datetime
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

import fake_tv
from frameart import stasera, weather
from test_smoke import Temp

NOW = datetime.datetime(2026, 11, 30, 7, 0, tzinfo=datetime.timezone.utc)
PROBE = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, "scripts", "remote_probe.py")


class FakeHA:
    """weather_entity's attributes (the units) and its forecasts, as numbers in those units."""

    def __init__(self, units, convert):
        self.units, self.convert = units, convert

    def state(self, entity):
        return {"attributes": self.units} if entity == "weather.home" else {"attributes": {}}

    def post(self, path, body):
        c = self.convert
        hourly = []
        for h in range(24):
            wet = 5 <= h <= 10  # 1 mm an hour, at -1 °C
            hourly.append({"datetime": "2026-11-30T%02d:00:00+00:00" % h, "condition": "snowy" if wet else "cloudy",
                           "temperature": c("t", -1 if wet else 3), "precipitation": c("p", 1.0 if wet else 0),
                           "wind_speed": c("w", 12.0 if h == 12 else 3.0), "wind_gust_speed": c("w", 18.0),
                           "wind_bearing": 90})
        daily = [{"datetime": "2026-11-30T00:00:00+00:00", "condition": "snowy", "temperature": c("t", 4),
                  "templow": c("t", -2)}]
        return {"service_response": {"weather.home": {"forecast": daily if body["type"] == "daily" else hourly}}}


def metric(kind, v):
    return v


def imperial(kind, v):
    return {"t": lambda: v * 1.8 + 32, "p": lambda: v / 25.4, "w": lambda: v / 0.44704}[kind]()


def knots(kind, v):
    return v / 0.514444 if kind == "w" else v


def mixed(kind, v):  # °F, km/h and mm
    return {"t": lambda: v * 1.8 + 32, "p": lambda: v, "w": lambda: v * 3.6}[kind]()


UNITS = {
    "metric": ({"temperature_unit": "°C", "wind_speed_unit": "m/s", "precipitation_unit": "mm"}, metric),
    "imperial": ({"temperature_unit": "°F", "wind_speed_unit": "mph", "precipitation_unit": "in"}, imperial),
    "knots": ({"temperature_unit": "°C", "wind_speed_unit": "kn", "precipitation_unit": "mm"}, knots),
    "mixed": ({"temperature_unit": "°F", "wind_speed_unit": "km/h", "precipitation_unit": "mm"}, mixed),
}


class WeatherTest(unittest.TestCase):
    def read(self, name):
        units, convert = UNITS[name]
        return weather.from_ha(FakeHA(units, convert), "weather.home", NOW)

    def test_the_same_weather_in_any_unit_gives_the_same_picture_text(self):
        want = self.read("metric")
        self.assertEqual((want["high"], want["low"]), (4, -2))
        self.assertIn("gusts 18 m/s", want["wind"])
        self.assertTrue(want["wet"] and want["slippery"])
        for name in ("imperial", "knots", "mixed"):
            with self.subTest(units=name):
                self.assertEqual(self.read(name), want)

    def test_an_unknown_or_odd_unit_is_taken_as_metric_and_logged_once(self):
        weather._unknown.clear()
        for odd in ("furlongs", ["x"], 5):
            units = {"temperature_unit": "°C", "wind_speed_unit": odd, "precipitation_unit": None}
            with self.subTest(unit=odd):
                self.assertEqual(weather.from_ha(FakeHA(units, metric), "weather.home", NOW)["high"], 4)
        weather._unknown.clear()
        with self.assertLogs("frameart.weather", "WARNING") as logged:
            for _ in range(3):
                weather.from_ha(FakeHA({"wind_speed_unit": "furlongs"}, metric), "weather.home", NOW)
        self.assertEqual(len([r for r in logged.records if "furlongs" in r.getMessage()]), 1)

    def test_no_units_at_all_is_metric_as_before(self):
        self.assertEqual(weather.from_ha(FakeHA({}, metric), "weather.home", NOW), self.read("metric"))


def link_answer(n):
    return {"secret": "FAKE-SECRET-%d" % n, "code": "CODE%d" % n, "url": "https://www.stasera.app/pair?code=%d" % n,
            "expiresAt": time.time() * 1000 + 60000}


class LinkTest(Temp, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        self.st = stasera.Stasera("https://www.stasera.app", self.data)
        self.polled = []  # the secrets asked about
        self.n = 0

        def request(method, path, body=None, auth=True):
            if path == "/tv/pair/start":
                self.n += 1
                return 200, link_answer(self.n)
            self.polled.append(body["secret"])
            return 200, {"status": "waiting"}
        p = mock.patch.object(self.st, "_request", request)
        p.start()
        self.addCleanup(p.stop)
        q = mock.patch.object(stasera, "POLL_SECONDS", 0.01)
        q.start()
        self.addCleanup(q.stop)

    async def test_a_second_link_keeps_its_own_code_and_poller(self):
        await self.st.link()
        first = self.st._poller
        await self.st.link()
        second = self.st._poller
        await asyncio.sleep(0.1)
        self.assertEqual(self.st.pairing["code"], "CODE2")
        self.assertIs(self.st._poller, second)
        self.assertTrue(first.cancelled() and not second.done())
        self.assertEqual(self.st.state(), "pairing")
        self.polled.clear()
        await asyncio.sleep(0.1)
        self.assertEqual(set(self.polled), {"FAKE-SECRET-2"})
        self.st.unlink()

    async def test_unlink_during_the_wait_stops_it(self):
        await self.st.link()
        poller = self.st._poller
        await asyncio.sleep(0.05)
        self.st.unlink()
        await asyncio.sleep(0.05)
        self.assertTrue(poller.cancelled())
        self.assertIsNone(self.st.pairing)
        self.assertEqual(self.st.state(), "unlinked")
        self.polled.clear()
        await asyncio.sleep(0.1)
        self.assertEqual(self.polled, [])

    async def test_unlink_from_a_worker_thread(self):
        await self.st.link()
        poller = self.st._poller
        await asyncio.to_thread(self.st.unlink)  # as a 401 in _request does
        await asyncio.sleep(0.05)
        self.assertTrue(poller.cancelled())
        self.assertIsNone(self.st.pairing)

    def test_unlink_without_a_loop_or_a_pairing(self):
        self.st.unlink()
        self.assertIsNone(self.st.pairing)

    async def test_a_code_that_runs_out_clears_itself(self):
        with mock.patch.object(self.st, "_request", lambda *a, **k: (200, {"status": "waiting"})):
            self.st.pairing = {"code": "X"}
            self.st._poller = asyncio.current_task()
            await self.st._poll("S", time.time() * 1000 + 30)
        self.assertIsNone(self.st.pairing)


@unittest.skipUnless(os.path.exists(PROBE), "scripts/ isn't here: an exported copy packs only frame_art and tests")
class ProbeTest(unittest.IsolatedAsyncioTestCase):
    async def probe(self, token, old=None):
        tv = fake_tv.FakeTV()
        await tv.start()
        try:
            with tempfile.TemporaryDirectory() as cwd, mock.patch.object(fake_tv, "TOKEN", token):
                if old:
                    with open(os.path.join(cwd, "token.txt"), "w") as f:
                        f.write(old)
                p = await asyncio.create_subprocess_exec(sys.executable, PROBE, "127.0.0.1", cwd=cwd,
                                                         stdout=asyncio.subprocess.PIPE)
                out, _ = await asyncio.wait_for(p.communicate(), 60)
                with open(os.path.join(cwd, "token.txt")) if os.path.exists(os.path.join(cwd, "token.txt")) else \
                        open(os.devnull) as f:
                    saved = f.read()
        finally:
            await tv.stop()
        return out.decode().strip(), saved

    async def test_it_says_saved_when_the_tv_gave_a_token(self):
        out, saved = await self.probe(fake_tv.TOKEN)
        self.assertEqual(saved, fake_tv.TOKEN)
        self.assertEqual(out, "remote OK, token: saved")

    async def test_a_new_token_replaces_an_older_one(self):
        out, saved = await self.probe(fake_tv.TOKEN, old="FAKE-OLD-TOKEN")
        self.assertEqual((out, saved), ("remote OK, token: saved", fake_tv.TOKEN))

    async def test_an_older_token_is_not_this_runs(self):
        out, saved = await self.probe(None, old="FAKE-OLD-TOKEN")
        self.assertEqual(out, "remote OK, token: none (an older token.txt was already there)")
        self.assertEqual(saved, "FAKE-OLD-TOKEN")

    async def test_it_says_none_when_the_tv_gave_none(self):
        out, saved = await self.probe(None)
        self.assertEqual(saved, "")
        self.assertEqual(out, "remote OK, token: none")


if __name__ == "__main__":
    unittest.main()
