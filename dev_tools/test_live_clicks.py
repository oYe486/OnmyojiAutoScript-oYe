import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from module.device import live_clicks as feed


class LiveInputTests(unittest.TestCase):
    def test_region_consumed_once(self):
        point = feed.sampled((502, 201), (500, 190, 34, 22))
        self.assertEqual(feed.take_sample(*point), ((500, 190, 34, 22), None))
        self.assertIsNone(feed.take_sample(*point))
        feed.sampled((10, 12), (1, 1, 20, 30))
        self.assertIsNone(feed.take_sample(11, 12))
        self.assertIsNone(feed.take_sample(10, 12))

    def test_transport_roundtrip_and_wrap(self):
        device = SimpleNamespace(config=SimpleNamespace(config_name="offline"))
        data = bytearray(feed.SIZE * feed.SLOTS)
        with patch.object(feed.os, 'name', 'nt'), patch.object(feed, '_buffer', return_value=data):
            for index in range(feed.SLOTS + 1):
                feed.publish(device, '动作', index, 5, ((0, 1, 65, 12), None))
            self.assertEqual(data[:8], data[feed.SIZE - 8:feed.SIZE])
            info = json.loads(data[8:feed.SIZE - 8].rstrip(bytes(1)))
            self.assertEqual((info['x'], info['y']), (feed.SLOTS, 5))
            self.assertEqual(info['rect'], [0, 1, 65, 12])
            feed.publish(device, 'direct', 150, 285, None)
            info = json.loads(data[feed.SIZE + 8:2 * feed.SIZE - 8].rstrip(bytes(1)))
            self.assertNotIn('rect', info)

    def test_match_separate_from_action_and_not_reused(self):
        device = SimpleNamespace(config=SimpleNamespace(config_name='offline'), image=None)
        data = bytearray(feed.SIZE * feed.SLOTS)
        target = SimpleNamespace(name='trigger', roi_front=(123, 456, 34, 56))
        with patch.object(feed.os, 'name', 'nt'), patch.object(feed, '_buffer', return_value=data):
            feed.recognized(device, target)
            feed.publish(device, target.name, 50, 60, ((45, 55, 12, 15), None))
            event = json.loads(data[8:feed.SIZE - 8].rstrip(bytes(1)))
            self.assertEqual(event['match'], list(target.roi_front))
            self.assertNotEqual(event['match'], event['rect'])
            feed.publish(device, target.name, 50, 60, None)
            self.assertNotIn('match', json.loads(data[feed.SIZE + 8:2 * feed.SIZE - 8].rstrip(bytes(1))))

    def test_unavailable_is_harmless(self):
        device = SimpleNamespace(config=SimpleNamespace(config_name="offline"))
        with patch.object(feed.os, 'name', 'nt'), patch.object(feed, '_buffer', side_effect=OSError):
            feed.publish(device, 'action', 123, 100, None)
