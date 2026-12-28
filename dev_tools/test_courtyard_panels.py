"""只在背景原位放置皮肤模板，实际执行事务和悬赏的入口、回执与限时逻辑。"""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

from module.base.ui_transition import TransitionTimeout
from module.exception import GameStuckError
from tasks.GameUi.courtyard import COURTYARD_SKINS
from tasks.GameUi.page import page_main
from tasks.Restart.login import LoginHandler
from tasks.WantedQuests.script_task import ScriptTask as Wanted


def frame(*markers, rules=()):
    image = np.zeros((720, 1280, 3), np.uint8)
    for marker in markers:
        h, w = marker.template.shape[:2]
        image[marker.y:marker.y+h, marker.x:marker.x+w] = marker.template
    for rule in rules:
        x, y = rule.roi_front[:2]
        h, w = rule.image.shape[:2]
        image[y:y+h, x:x+w] = rule.image
    return image


class CourtyardPanelTest(unittest.TestCase):
    def setUp(self):
        self.now = 100.
        for p in (patch('tasks.base_task_parent.monotonic', side_effect=lambda: self.now),
                  patch('module.base.timer.time', SimpleNamespace(time=lambda: self.now)),
                  patch('tasks.WantedQuests.script_task.sleep')):
            p.start()
            self.addCleanup(p.stop)

    def replay(self, cls, home, after=None):
        task = cls.__new__(cls)
        task.config = SimpleNamespace(idle_store=Mock())
        task.interval_timer = {}
        self.clicks = []

        def capture():
            self.now += .25
            task.device.image = after if self.clicks and after is not None else home
            return task.device.image

        def tap(x, y, control_name):
            self.clicks.append((x, y, control_name, self.now))

        task.device = SimpleNamespace(image=home, click=tap)
        task.screenshot = capture
        # 入口图即使被调用一次也应报错，面板标题及回执仍使用真实模板。
        appear = task.appear

        def checked(target, *args, **kwargs):
            for rule in target if isinstance(target, (list, tuple)) else [target]:
                self.assertFalse(rule.name.startswith(('I_WQ_SEAL', 'I_WQ_DONE', 'I_COURTYARD_AFFAIRS_NOTES')))
            return appear(target, *args, **kwargs)

        task.appear = checked
        return task

    def test_six_backgrounds_open_both_panels_without_icons(self):
        for marker in COURTYARD_SKINS:
            with self.subTest(skin=marker.name):
                self.check_home(marker, frame(marker))

    def check_home(self, marker, home):
        for cls, kind, roi, rules in (
            (LoginHandler, 'AFFAIRS', marker.affairs,
             (LoginHandler.I_COURTYARD_AFFAIRS_PAGE, LoginHandler.I_NO_TASKS_COMPLETE)),
            (Wanted, 'WANTED', marker.wanted, (Wanted.I_WQ_PANEL,)),
        ):
            task = self.replay(cls, home, frame(rules=rules))
            start = self.now
            if cls is LoginHandler:
                self.assertTrue(task.courtyard_affairs())
                task.config.idle_store.update_task_state.assert_called_once()
            else:
                self.assertFalse(task.pre_work())  # 标题稳定且没有追踪和前往按钮
            self.assertEqual(len(self.clicks), 1)
            x, y, name, when = self.clicks[0]
            if cls is LoginHandler:
                self.assertGreaterEqual(when - start, 3)
            else:
                self.assertLess(when - start, 3)
            self.assertEqual(name, f'C_COURTYARD_{kind}_{marker.skin}')
            left, top, w, h = roi
            self.assertTrue(left <= x < left+w and top <= y < top+h)

    def test_old_icons_conflicts_and_popups_do_not_authorize_input(self):
        first, second = COURTYARD_SKINS[:2]
        icons = (Wanted.I_WQ_SEAL, LoginHandler.I_COURTYARD_AFFAIRS_NOTES, Wanted.I_PAGE_MAIN_RELAX)
        for home in (frame(rules=icons), frame(first, second), frame(first, rules=(Wanted.I_UI_REWARD,)),
                     frame(first, rules=(Wanted.I_UI_CONFIRM,)), frame(first, rules=(Wanted.I_BACK_RED,))):
            task = self.replay(LoginHandler, home)
            self.assertFalse(task.courtyard_affairs())
            task.config.idle_store.update_task_state.assert_not_called()
            self.assertFalse(self.clicks)
            task = self.replay(Wanted, home)
            task.ui_goto_page = Mock(return_value=True)  # 即使前一帧已在庭院也须重新确认
            with self.assertRaisesRegex(GameStuckError, '进入悬赏封印超时|悬赏面板标题未确认'):
                task.pre_work()
            self.assertFalse(self.clicks)

    def test_wanted_only_retries_the_original_skin(self):
        first, second = COURTYARD_SKINS[:2]
        for after, count in ((second, 1), (first, 3)):
            task = self.replay(Wanted, frame(first), frame(after))
            with self.assertRaises(TransitionTimeout):
                task.pre_work()
            self.assertEqual(len(self.clicks), count)
            for a, b in zip(self.clicks, self.clicks[1:]):
                self.assertGreaterEqual(b[-1] - a[-1], 2)

    def test_non_supported_background_cannot_open_even_the_bottom_menu(self):
        task = self.replay(Wanted, frame(rules=(Wanted.I_MAIN_GOTO_GUILD, Wanted.I_PAGE_MAIN_RELAX)))
        self.assertFalse(task.ui_page_appear(page_main))
