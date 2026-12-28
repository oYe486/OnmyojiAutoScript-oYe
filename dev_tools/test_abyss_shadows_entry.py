"""狭间暗域入口的离线截图序列回归。"""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from module.exception import GameStuckError
from tasks.AbyssShadows.script_task import ScriptTask


class AbyssShadowsEntryTest(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.frame_number = 0
        self.task = object.__new__(ScriptTask)
        self.task.device = SimpleNamespace(click=Mock())
        self.task.ui_goto_page = Mock(return_value=True)
        self.task.ui_page_appear = Mock(return_value=False)
        self.task.swipe = Mock(return_value=True)
        clock = patch.multiple('tasks.AbyssShadows.script_task', monotonic=lambda: self.now,
                               sleep=self.advance, ABYSS_ENTRY_TIMEOUT=3)
        clock.start()
        self.addCleanup(clock.stop)

    def advance(self, seconds):
        self.now += seconds

    def frame(self, *, shrine=True, position=None, arrived=False, background=0):
        frame = np.full((720, 1280, 3), background, dtype=np.uint8)
        rules = []
        if shrine:
            rules.append((self.task.I_SHRINE_SCHEDULE, (79, 119)))
        if position is not None:
            rules.append((self.task.I_ABYSS_SHADOWS, position))
        if arrived:
            rules.append((self.task.I_ABYSS_SHADOWS_SURE, (95, 19)))
        for rule, (x, y) in rules:
            height, width = rule.image.shape[:2]
            frame[y:y + height, x:x + width] = rule.image
        return frame

    def replay(self, *frames):
        def screenshot():
            frame = frames[min(self.frame_number, len(frames) - 1)]
            self.frame_number += 1
            self.task.device.image = frame.copy()
            return self.task.device.image

        self.task.screenshot = Mock(side_effect=screenshot)

    def test_scroll_and_moving_title_then_click_latest_stable_position(self):
        self.replay(
            self.frame(background=0),
            self.frame(background=20),
            self.frame(background=20),
            self.frame(position=(713, 380)),
            self.frame(position=(713, 481)),
            self.frame(position=(714, 483)),
            self.frame(position=(714, 483)),
            self.frame(shrine=False, arrived=True),
        )

        def swipe(*args, **kwargs):
            self.assertEqual(self.frame_number, 3)
            return True

        def click(x, y, *, control_name):
            self.assertEqual(self.frame_number, 6)
            self.assertAlmostEqual(self.now, 6 * 0.35)
            self.assertTrue(714 <= x < 819 and 483 <= y < 511)
            self.assertEqual(control_name, 'I_ABYSS_SHADOWS')

        self.task.swipe.side_effect = swipe
        self.task.device.click.side_effect = click
        self.assertTrue(self.task.goto_abyss_shadows())
        self.task.swipe.assert_called_once_with(self.task.S_TO_ABBSY_SHADOWS, interval=3)
        self.task.device.click.assert_called_once()

    def test_missing_shrine_confirmation_breaks_position_stability(self):
        self.replay(
            self.frame(position=(713, 481)),
            self.frame(shrine=False, position=(713, 481)),
            self.frame(position=(713, 481)),
            self.frame(position=(713, 481)),
            self.frame(shrine=False, arrived=True),
        )
        click_frames = []
        self.task.device.click.side_effect = lambda *args, **kwargs: click_frames.append(self.frame_number)
        self.assertTrue(self.task.goto_abyss_shadows())
        self.assertEqual(click_frames, [4])
        self.task.swipe.assert_not_called()

    def test_unconfirmed_arrival_times_out_without_retrying_entry(self):
        self.replay(self.frame(position=(713, 481)))
        with self.assertRaisesRegex(GameStuckError, '未确认主界面'):
            self.task.goto_abyss_shadows()
        self.task.device.click.assert_called_once()
        self.task.swipe.assert_not_called()

    def test_unconfirmed_guild_page_stops_before_interaction(self):
        self.task.ui_goto_page.return_value = False
        self.task.screenshot = Mock()
        with self.assertRaisesRegex(GameStuckError, '未确认阴阳寮页面'):
            self.task.goto_abyss_shadows()
        self.task.screenshot.assert_not_called()
        self.task.device.click.assert_not_called()
        self.task.swipe.assert_not_called()
