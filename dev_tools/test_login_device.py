"""Exercise login against real Device watchdog methods, without ADB or input."""
from collections import deque
import ast
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

import numpy as np

from module.base.timer import Timer
from module.device.device import Device
from module.exception import GameStuckError, RequestHumanTakeover
from tasks.GameUi.courtyard import COURTYARD_SKINS
from tasks.Component.Login.service import LoginService
from tasks.Component.SwitchAccount.switch_account import SwitchAccount
from tasks.GameUi.game_ui import GameUi
from tasks.GameUi.page import page_login, page_main
from tasks.Restart.login import LoginHandler
from tasks.Restart.login_assets import LOGIN_SCREEN_TEMPLATES


class LoginDeviceTest(unittest.TestCase):
    def test_login_templates_exist_and_channel_images_decode(self):
        root = Path(__file__).resolve().parents[1]
        tree = ast.parse((root / 'tasks/Restart/login.py').read_text(encoding='utf-8'))
        for node in ast.walk(tree):
            if (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
                    and node.value.id == 'self' and node.attr.startswith(('I_', 'C_', 'O_'))):
                self.assertTrue(hasattr(LoginHandler, node.attr), node.attr)
        from tasks.Restart.login_assets import LoginChannelAssets
        for asset in (LoginChannelAssets.I_QD_READ_AND_AGREED, LoginChannelAssets.I_ACCEPT_AGREEMENT):
            self.assertTrue((root / asset.file).is_file())
            self.assertGreater(asset.image.size, 0)

    def setUp(self):
        self.task = LoginHandler.__new__(LoginHandler)
        self.device = Device.__new__(Device)
        self.task.device = self.device
        self.device.detect_record = set()
        self.device.click_record = deque(maxlen=15)
        self.device.stuck_timer = Timer(60, count=60).start()
        self.device.stuck_timer_long = Timer(300, count=300).start()
        self.original_timers = self.device.stuck_timer, self.device.stuck_timer_long
        self.device.app_is_running = Mock(return_value=True)
        self.task.screenshot = Mock(side_effect=self.device.stuck_record_check)
        self.home = np.zeros((720, 1280, 3), np.uint8)
        marker = COURTYARD_SKINS[0]
        h, w = marker.template.shape[:2]
        self.home[marker.y:marker.y+h, marker.x:marker.x+w] = marker.template
        self.device.image = self.home
        self.task.appear = Mock(return_value=False)

    def assert_restored(self):
        self.assertIs(self.device.stuck_timer, self.original_timers[0])
        self.assertIs(self.device.stuck_timer_long, self.original_timers[1])
        self.assertEqual(self.device.detect_record, set())
        self.assertNotIn('stuck_record_check', self.device.__dict__)

    def test_real_login_loop_reaches_success_with_device_interface(self):
        self.task._app_handle_login()
        self.task.screenshot.assert_called_once_with()
        self.assert_restored()

    def test_scroll_without_a_supported_background_neither_opens_nor_confirms_home(self):
        self.device.image = np.zeros_like(self.home)
        self.task.appear.side_effect = lambda rule, **kw: isinstance(rule, list) and self.task.I_LOGIN_SCROOLL_OPEN in rule
        self.task.appear_then_click = Mock(return_value=False)
        now = 100.

        def screenshot():
            nonlocal now
            now += 1
            self.assertLess(now, 108)

        self.task.screenshot.side_effect = screenshot
        with patch('module.base.timer.time.time', side_effect=lambda: now), \
                self.assertRaisesRegex(GameStuckError, '未识别到已适配的庭院皮肤'):
            self.task._app_handle_login()
        self.assertGreaterEqual(now - 101, 5)
        self.assertNotIn(self.task.I_LOGIN_SCROOLL_CLOSE,
                         [item.args[0] for item in self.task.appear_then_click.call_args_list])
        self.assert_restored()

    def test_loading_can_wait_past_normal_watchdog_but_still_times_out(self):
        def screenshot():
            with patch('module.base.timer.time.time', return_value=1061):
                self.assertFalse(self.device.stuck_record_check())
            with patch('module.base.timer.time.time', return_value=1601):
                self.device.stuck_record_check()

        self.task.screenshot.side_effect = screenshot
        with patch('module.base.timer.time.time', return_value=1000), self.assertRaises(GameStuckError):
            self.task._app_handle_login()
        self.assert_restored()

    def test_channel_login_requires_takeover_without_rescheduling_user_task(self):
        self.task.appear.side_effect = None
        self.task.appear.return_value = True
        self.task.set_next_run = Mock()
        with self.assertRaises(RequestHumanTakeover):
            self.task._app_handle_login()
        self.task.set_next_run.assert_not_called()
        self.assert_restored()

    def test_screenshot_error_restores_watchdog(self):
        self.task.screenshot.side_effect = RuntimeError('capture failed')
        with self.assertRaisesRegex(RuntimeError, 'capture failed'):
            self.task._app_handle_login()
        self.assert_restored()

    def _check_login_transition(self, with_character, login_template=LoginHandler.I_LOGIN_8, route='startup'):
        taps = []
        self.device.click = Mock(side_effect=lambda **kw: taps.append(now))
        self.task.interval_timer = {}
        self.task.appear.side_effect = None
        self.task.appear.return_value = False
        self.task.appear_then_click = Mock(return_value=False)
        self.task.ocr_appear_click = Mock(return_value=True)
        self.task.wait_until_appear = Mock(side_effect=AssertionError('blocking character-page wait'))
        sequence = [(0, 13), (1.99, 13), (2, 14), (3.99, 14), (4, None),
                    (5, 14), (6.99, 14), (7, 14), (7.1, 14)]
        if with_character:
            sequence.append((8, 'character'))
        frames = iter(sequence + [(9, 'courtyard'), (10, 'courtyard')])
        current = None
        now = 0
        image = np.full((720, 1280, 3), 90, dtype=np.uint8)
        icon = login_template.image
        height, width = icon.shape[:2]

        def screenshot():
            nonlocal current, now
            self.device.stuck_record_check()
            now, current = next(frames)
            image.fill(90)
            if isinstance(current, int):
                image[563:563 + height, current:current + width] = icon
            self.device.image = self.home if current == 'courtyard' else image

        def appear(asset, **kwargs):
            if isinstance(asset, list):
                return current == 'courtyard'
            if asset.name in {rule.name for rule in LOGIN_SCREEN_TEMPLATES}:
                return asset.match(image)
            if asset is self.task.I_CHARACTARS:
                return isinstance(current, int)
            if asset is self.task.I_LOGIN_SPECIFIC_SERVE:
                return current == 'character'
            return False

        self.task.screenshot.side_effect = screenshot
        self.task.appear.side_effect = appear
        with patch('tasks.Restart.login.monotonic', side_effect=lambda: now):
            if route == 'navigation':
                ui = GameUi.__new__(GameUi)
                ui.config, ui.device, ui.ui_current = Mock(), self.device, page_login
                ui.run_additional = Mock()
                with patch('tasks.Restart.login.LoginHandler', return_value=self.task):
                    self.assertTrue(ui._execute_path([page_login, page_main], Timer(15).start()))
                self.assertEqual(ui.ui_current, page_main)
            else:
                self.task.app_handle_login()
        self.assertEqual(taps, [7])
        self.device.click.assert_called_once()
        tap = self.device.click.call_args.kwargs
        self.assertEqual(tap['control_name'], self.task.C_LOGIN_ENTER_GAME.name)
        self.assertTrue(558 <= tap['x'] <= 712 and 574 <= tap['y'] <= 623)
        self.assertEqual(self.task.interval_timer[self.task.C_LOGIN_ENTER_GAME.name].limit, 3)
        self.assertEqual(self.task.ocr_appear_click.call_count, int(with_character))
        if with_character:
            self.task.ocr_appear_click.assert_any_call(self.task.O_LOGIN_SPECIFIC_SERVE, interval=0.6)
        self.task.wait_until_appear.assert_not_called()
        self.assert_restored()

    def test_single_character_login_does_not_wait_for_absent_character_page(self):
        self._check_login_transition(with_character=False)

    def test_character_selection_is_still_handled_on_next_frame(self):
        self._check_login_transition(with_character=True)

    def test_compact_login_template_reaches_enter_game(self):
        self._check_login_transition(
            with_character=False, login_template=LoginHandler.I_LOGIN_8_COMPACT)

    def test_navigation_uses_stable_login(self):
        self._check_login_transition(False, route='navigation')

    def test_login_service_uses_stable_login(self):
        task = LoginService.__new__(LoginService)
        task.device, task.appear, task.screenshot = self.device, self.task.appear, self.task.screenshot
        self.task = task
        self._check_login_transition(False)

    def test_switch_account_confirms_account_without_selecting_server(self):
        task = SwitchAccount.__new__(SwitchAccount)
        task.device, task.config = self.device, Mock()
        task.to_account_info = Mock(account='test', character='角色名', svr='旧区服')
        task.to_account_info.is_account_alias.return_value = True
        task.ui_get_current_page = Mock(return_value=page_login)
        task.screenshot = Mock(side_effect=[None, None, None])
        task.click = Mock(side_effect=AssertionError('unexpected login-page click'))
        task.ui_click_until_disappear = Mock()
        task.O_SA_LOGIN_FORM_USER_CENTER_ACCOUNT = Mock()
        task.O_SA_ACCOUNT_ACCOUNT_SELECTED = Mock()
        task.appear = Mock(side_effect=lambda rule, **kw: isinstance(rule, tuple) or (
            task.screenshot.call_count == 2 and rule is task.I_SA_SWITCH_ACCOUNT_BTN))
        with patch('tasks.Component.SwitchAccount.switch_account.LoginService') as service:
            service.return_value.app_handle_login.return_value = True
            self.assertTrue(task.switchAccount())
            service.return_value.set_specific_usr.assert_called_once_with('角色名')
            service.return_value.app_handle_login.assert_called_once_with()
        task.to_account_info.is_account_alias.assert_called_once()
        task.ui_click_until_disappear.assert_called_once_with(
            task.C_SA_LOGIN_FORM_USER_CENTER_CLOSE_BTN, interval=1, stop=task.I_SA_SWITCH_ACCOUNT_BTN)


if __name__ == '__main__':
    unittest.main()
