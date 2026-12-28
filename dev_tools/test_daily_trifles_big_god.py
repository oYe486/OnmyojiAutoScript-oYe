"""Offline checks for the Big God step in the daily rewards task."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch, sentinel

from module.exception import BigGodSignInError, GameStuckError, RequestHumanTakeover, TaskEnd
from tasks.DailyTrifles import script_task
from tasks.DailyTrifles.config import DailyTrifles


class DailyTriflesBigGodTest(unittest.TestCase):
    def setUp(self):
        daily = DailyTrifles()
        self.options = daily.trifles_config
        self.options.enable_backup_log = False
        self.options.enable_courtyard_affairs = False
        self.options.shikigami_massed = False
        self.options.copper_box = False
        self.options.lottery_box = False

        self.task = script_task.ScriptTask.__new__(script_task.ScriptTask)
        self.task.config = SimpleNamespace(daily_trifles=daily)
        self.task.device = sentinel.shared_device
        self.task.push_notify = Mock()
        self.task.set_next_run = Mock()

        device = patch('module.device.device.Device.__init__',
                       side_effect=AssertionError('日常奖励必须复用现有设备'))
        device.start()
        self.addCleanup(device.stop)
        app = patch.object(script_task, 'BigGodApp', autospec=True)
        self.app = app.start()
        self.addCleanup(app.stop)
        self.sign_in = self.app.return_value.sign_in
        welfare = patch.object(script_task, 'BigGodWelfare', autospec=True)
        self.welfare = welfare.start()
        self.addCleanup(welfare.stop)
        logger = patch.object(script_task, 'logger')
        self.logger = logger.start()
        self.addCleanup(logger.stop)

    def assert_daily_completed(self):
        with self.assertRaises(TaskEnd):
            self.task.run()
        self.task.set_next_run.assert_called_once_with(
            'DailyTrifles', success=True, finish=False)

    def test_disabled_by_default_skips_app(self):
        self.assertFalse(self.options.big_god_sign_in)
        self.assert_daily_completed()
        self.app.assert_not_called()
        self.welfare.assert_not_called()
        self.task.push_notify.assert_not_called()

    def test_enabled_signs_in_once_with_shared_device(self):
        self.options.big_god_sign_in = True
        order = []
        self.sign_in.side_effect = lambda: order.append('app')
        self.welfare.return_value.run.side_effect = lambda: order.append('game')
        self.task.set_next_run.side_effect = lambda *args, **kwargs: order.append('done')
        self.assert_daily_completed()
        self.app.assert_called_once_with(sentinel.shared_device)
        self.sign_in.assert_called_once_with()
        self.welfare.assert_called_once_with(self.task)
        self.assertEqual(order, ['app', 'game', 'done'])
        self.task.push_notify.assert_not_called()

    def test_app_error_notifies_and_keeps_daily_schedule(self):
        self.options.big_god_sign_in = True
        self.sign_in.side_effect = BigGodSignInError('未确认签到结果')
        self.assert_daily_completed()
        self.sign_in.assert_called_once_with()
        self.logger.error.assert_called_once_with('大神签到失败: 未确认签到结果')
        self.task.push_notify.assert_called_once_with(content='大神签到失败: 未确认签到结果')
        self.welfare.assert_not_called()

    def test_takeover_propagates_without_scheduling_success(self):
        self.options.big_god_sign_in = True
        self.sign_in.side_effect = RequestHumanTakeover('无法恢复游戏')
        with self.assertRaisesRegex(RequestHumanTakeover, '无法恢复游戏'):
            self.task.run()
        self.welfare.assert_not_called()
        self.task.set_next_run.assert_not_called()

    def test_game_failure_is_not_scheduled_as_success(self):
        self.options.big_god_sign_in = True
        self.welfare.return_value.run.side_effect = GameStuckError('未返回庭院')
        with self.assertRaisesRegex(GameStuckError, '未返回庭院'):
            self.task.run()
        self.task.set_next_run.assert_not_called()


if __name__ == '__main__':
    unittest.main()
