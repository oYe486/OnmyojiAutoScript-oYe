"""Exercise startup orientation transitions without ADB, RPC or game input."""
from collections import deque
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

from module.base.timer import Timer
from module.device.device import Device
from module.device.method.minitouch import CommandBuilder
from module.exception import GameStuckError, GameTooManyClickError, RequestHumanTakeover


def display_info(orientation):
    return f'DisplayViewport{{valid=true, orientation={orientation}, deviceWidth=720, deviceHeight=1280}}'


class ScreenshotStartupTest(unittest.TestCase):
    def setUp(self):
        self.device = Device.__new__(Device)
        self.device.config = SimpleNamespace(
            config_name='offline', script=SimpleNamespace(
                device=SimpleNamespace(screenshot_method='nemu_ipc'),
                error=SimpleNamespace(save_error=True, screenshot_length=5)))
        self.device._screenshot_interval = Mock()
        self.device.detect_record = set()
        self.device.click_record = deque(maxlen=15)
        self.device.stuck_timer = Timer(60, count=60).start()
        self.device.stuck_timer_long = Timer(300, count=300).start()
        self.device.app_is_running = Mock(return_value=True)
        self.device.handle_night_commission = Mock(return_value=False)
        self.device.adb_shell = Mock(return_value=display_info(0))
        self.device.orientation = 0
        self.portrait = np.full((1280, 720, 3), 60, dtype=np.uint8)
        self.landscape = np.full((720, 1280, 3), 80, dtype=np.uint8)
        self.capture = Mock()
        self.device.screenshot_methods = {'nemu_ipc': self.capture}
        self.client = Mock()
        self.client.register_frame.return_value = {'frame_id': 'valid-frame'}
        self.rpc_patch = patch('module.device.screenshot.get_image_client', return_value=self.client)
        self.rpc_patch.start()
        self.addCleanup(self.rpc_patch.stop)

    def test_portrait_frames_are_not_published_or_returned(self):
        self.capture.side_effect = [self.portrait] * 3 + [self.landscape]
        result = self.device.screenshot()
        self.assertIs(result, self.landscape)
        self.assertEqual(self.capture.call_count, 4)
        self.client.register_frame.assert_called_once_with(self.landscape, 'offline')
        self.assertEqual(len(self.device.screenshot_deque), 1)
        self.assertIs(self.device.screenshot_deque[0]['image'], self.landscape)
        self.assertEqual(self.device._image_batch_cache_frame_id, 'valid-frame')

    def test_valid_size_cache_does_not_accept_later_portrait(self):
        self.capture.side_effect = [self.landscape, self.portrait, self.landscape]
        self.device.screenshot()
        self.device.click_record_add('LOGIN_ENTER_GAME_1')
        self.device.screenshot()
        self.assertEqual(self.capture.call_count, 3)
        self.assertEqual(self.client.register_frame.call_count, 2)
        self.assertEqual(self.device.orientation, 0)
        self.assertEqual(list(self.device.click_record), ['LOGIN_ENTER_GAME_1'])

    def test_relogin_refreshes_cached_minitouch_and_keeps_click_guard(self):
        device = self.device
        device.config.DEVICE_OVER_HTTP = False
        device.config.script.device.control_method = 'minitouch'
        device.max_x, device.max_y = 720, 1280
        device.orientation = 1
        builder = CommandBuilder(device)
        device.minitouch_builder = builder
        sent = []

        def send():
            down = builder.commands[0]
            sent.append((down.x, down.y))
            builder.clear()

        device.minitouch_send = send
        device.adb_shell.side_effect = [display_info(0), display_info(1)]
        # The same device and minitouch connection survive the offline battle.
        self.capture.side_effect = [self.landscape, self.portrait] + [self.landscape] * 10
        device.screenshot()
        device.adb_shell.assert_not_called()
        points = [(634, 618), (635, 616), (626, 619), (636, 616), (630, 614),
                  (650, 621), (632, 612), (651, 622), (648, 613)]
        for x, y in points:
            device.screenshot()
            device.click(x, y, control_name='LOGIN_ENTER_GAME_1')
        device.screenshot()
        with self.assertRaises(GameTooManyClickError):
            device.click(644, 613, control_name='LOGIN_ENTER_GAME_1')
        self.assertEqual(sent, [(720 - y, x) for x, y in points])
        self.assertEqual(device.adb_shell.call_count, 2)

    def test_refresh_precedes_publication_on_each_return_to_landscape(self):
        self.capture.side_effect = [self.portrait, self.landscape, self.landscape,
                                    self.portrait, self.landscape]
        self.device.adb_shell.side_effect = [display_info(n) for n in (0, 1, 0, 3)]
        published = []

        def register(image, config_name):
            published.append(self.device.orientation)
            return {'frame_id': 'valid-frame'}

        self.client.register_frame.side_effect = register
        for _ in range(3):
            self.device.screenshot()
        self.assertEqual(published, [1, 1, 3])
        self.assertEqual(self.device.adb_shell.call_count, 4)

    def test_failed_orientation_refresh_is_retried_before_publishing(self):
        self.capture.side_effect = [self.portrait, self.landscape, self.landscape]
        self.device.adb_shell.side_effect = [display_info(0), RequestHumanTakeover(), display_info(3)]
        with self.assertRaises(RequestHumanTakeover):
            self.device.screenshot()
        self.client.register_frame.assert_not_called()
        self.assertFalse(self.device.screenshot_deque)
        self.device.screenshot()
        self.assertEqual(self.device.orientation, 3)
        self.client.register_frame.assert_called_once_with(self.landscape, 'offline')

    def test_rotated_frame_is_also_the_registered_rpc_frame(self):
        self.device.adb_shell.side_effect = [display_info(1), display_info(3)]
        self.portrait[0, 0] = 120
        self.capture.side_effect = [self.portrait, self.landscape]
        result = self.device.screenshot()
        expected = cv2.rotate(self.portrait, cv2.ROTATE_90_COUNTERCLOCKWISE)
        np.testing.assert_array_equal(result, expected)
        self.assertIs(self.client.register_frame.call_args.args[0], result)
        self.assertEqual(result.shape, (720, 1280, 3))
        self.device.adb_shell.assert_called_once()
        self.device.screenshot()
        self.assertEqual(self.device.orientation, 3)

    def test_permanent_portrait_has_bounded_wait(self):
        self.capture.return_value = self.portrait
        with patch('module.device.screenshot.time.monotonic', side_effect=[100, 101, 131]):
            with self.assertRaisesRegex(GameStuckError, '30 seconds'):
                self.device.screenshot()
        self.assertEqual(self.capture.call_count, 2)
        self.client.register_frame.assert_not_called()
        self.assertIsNone(self.device.image_frame_id)

    def test_watchdog_still_runs_during_orientation_wait(self):
        self.capture.return_value = self.portrait
        self.device.stuck_record_check = Mock(side_effect=[False, GameStuckError('watchdog')])
        with self.assertRaisesRegex(GameStuckError, 'watchdog'):
            self.device.screenshot()
        self.assertEqual(self.device.stuck_record_check.call_count, 2)
        self.client.register_frame.assert_not_called()

    def test_unsupported_resolution_still_requires_configuration_fix(self):
        self.capture.return_value = np.ones((600, 800, 3), dtype=np.uint8)
        with self.assertRaises(RequestHumanTakeover):
            self.device.screenshot()
        self.client.register_frame.assert_not_called()


if __name__ == '__main__':
    unittest.main()
