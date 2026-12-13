"""The entities Frame Art makes in Home Assistant: the new buttons, the switches that went with the schedule, and what
the buttons call."""
import asyncio
import json
import unittest
from unittest import mock

from frameart import mqtt

REMOVED = ("switch/away_off", "switch/morning", "switch/tonight", "switch/music_home_only")


def topic(kind):
    return "homeassistant/%s/frame_art_%s/config" % tuple(kind.split("/"))


class Entities(unittest.IsolatedAsyncioTestCase):
    def device(self):
        rot = mock.MagicMock()
        rot.categories = ["Nature"]
        rot.on_art = mock.AsyncMock(return_value=True)
        rot.off_from_art = mock.AsyncMock(return_value=True)
        return mqtt.Device(rot, {"host": "x", "port": 1883}), rot

    def test_new_buttons_in_discovery(self):
        topics = {t: c for t, c in self.device()[0].configs()}
        for key, name, icon in (("rotation", "Back to the rotation", "mdi:shuffle-variant"),
                                ("on_art", "TV on in Art Mode", "mdi:television"),
                                ("off_from_art", "TV off from Art Mode", "mdi:television-off")):
            config = topics[topic("button/" + key)]
            self.assertEqual((config["name"], config["icon"]), (name, icon))
            self.assertEqual(config["command_topic"], "frame_art/%s/press" % key)
        for kind in REMOVED:
            self.assertNotIn(topic(kind), topics)

    async def test_removed_entities_cleared(self):
        client = mock.MagicMock()
        client.publish = mock.AsyncMock()
        await self.device()[0].publish_configs(client)
        calls = [(c.args[0], c.args[1], c.kwargs) for c in client.publish.call_args_list]
        for kind in REMOVED:
            self.assertIn((topic(kind), b"", {"retain": True}), calls)
        for t, payload, _ in calls:  # nothing removed is announced again
            if t in [topic(k) for k in REMOVED]:
                self.assertEqual(payload, b"")

    def test_states_leave_out_removed_switches(self):
        device, rot = self.device()
        rot.status.return_value = {
            "settings": {"interval_minutes": 60}, "showing": "", "mode": "shuffle", "wanted": "rotation",
            "source_categories": {}, "changed": 0, "next": None, "category": None,
            "tv": {"power": True, "art_mode": True, "activity": "art"}}
        rot.off_reason.return_value = None
        rot.art_settings.return_value = {}
        keys = device.states()
        for kind in REMOVED:
            self.assertNotIn("frame_art/" + kind.split("/")[1], keys)

    async def press(self, name):
        device, rot = self.device()
        device._command(name + "/press", "PRESS")
        await asyncio.gather(*device.tasks)
        return rot

    async def test_buttons_call(self):
        rot = await self.press("morning_now")
        rot.hold.assert_called_once_with("morning")
        rot.change.assert_not_called()
        rot = await self.press("tonight_now")
        rot.hold.assert_called_once_with("tonight")
        rot.change.assert_not_called()
        rot = await self.press("rotation")
        rot.release.assert_called_once_with("asked to")
        rot = await self.press("on_art")
        rot.on_art.assert_awaited_once_with()
        rot = await self.press("off_from_art")
        rot.off_from_art.assert_awaited_once_with()


if __name__ == "__main__":
    unittest.main()
