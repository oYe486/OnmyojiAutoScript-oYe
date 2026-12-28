"""Exercise scheduler completion and recovery without operating a game device."""
from datetime import datetime, timedelta
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from script import Script, ScriptRuntimeDecision
from module.config.config import Config
from module.config.startup_order import StartupTaskOrder
from module.exception import GameNotRunningError, RequestHumanTakeover
from module.script import ScriptRuntimeController
from tasks.Script.config_optimization import Optimization
from tasks.Restart.config import Restart
from tasks.Restart.login import LoginHandler
from tasks.Restart.server_update import is_server_update_window


class SchedulerBoundary(BaseException):
    """Stop after the scheduler has completed one iteration."""


class RestartCompatibilityTest(unittest.TestCase):
    def make_runner(self, restart=None):
        runner = Script.__new__(Script)
        runner._ocr = Mock()
        runner.config_name = 'restart-regression'
        runner.startup_task_order = StartupTaskOrder()
        runner.state_queue = None
        runner.resource_precache_enable = False
        runner._error_restart_pending = False
        runner._error_restart_count = 0
        runner.failure_record = {}
        config = SimpleNamespace(
            model=SimpleNamespace(restart=restart or Restart(), running_task=''),
            script=SimpleNamespace(
                device=SimpleNamespace(run_background_only=True),
                optimization=Optimization(),
                error=SimpleNamespace(handle_error=False, error_repeated=False)),
            notifier=Mock(), task_call=Mock(), update_scheduler=Mock(), pending_task=[])
        runner.__dict__['config'] = config
        runner.__dict__['device'] = Mock()
        runner.runtime = Mock()
        runner.runtime.prepare_task_execution.return_value = ScriptRuntimeDecision.READY
        runner.get_next_task = Mock(side_effect=['RyouToppa', SchedulerBoundary()])
        return runner, config

    def test_old_config_ignores_unrelated_daily_actions(self):
        restart = Restart.model_validate({
            'task_config': {'task_date': '2026-10-16'},
            'harvest_config': {'enable_mail': False}})
        self.assertEqual(restart.restart_config.error_restart_limit, 3)
        self.assertTrue(restart.restart_config.error_restart)
        self.assertEqual(set(restart.model_dump()), {'restart_config', 'login_character_config'})

    def test_success_resets_failures_and_reaches_next_schedule(self):
        runner, config = self.make_runner()
        runner.failure_record['RyouToppa'] = 2
        runner.run = Mock(return_value=True)
        with patch('script.logger'), patch('script.RuleScatter'), \
                self.assertRaises(SchedulerBoundary):
            runner.loop()
        self.assertEqual(runner.failure_record['RyouToppa'], 0)
        self.assertEqual(config.model.running_task, '')
        self.assertEqual(runner.get_next_task.call_count, 2)
        runner.run.assert_called_once_with('RyouToppa')
        config.notifier.push.assert_not_called()
        runner.device.emulator_stop.assert_not_called()

    def test_failure_is_counted_without_missing_attribute(self):
        runner, config = self.make_runner()
        runner.run = Mock(return_value=False)
        with patch('script.logger'), patch('script.RuleScatter'):
            runner.loop()
        self.assertEqual(runner.failure_record['RyouToppa'], 1)
        config.notifier.push.assert_not_called()

    def make_recovery_runner(self, limit=3):
        runner, _ = self.make_runner()
        config = runner.__dict__['config'] = Config('template')
        config.model.restart.restart_config.error_restart = True
        config.model.restart.restart_config.error_restart_limit = limit
        config.task_call = Mock()
        config.task_delay = Mock()
        config.notifier = Mock()
        runner._emulator_down = False
        runner.activity_guard = Mock()
        runner.activity_guard.checkpoint.return_value = False
        runner.runtime = ScriptRuntimeController(runner)
        runner.runtime.game_startup_pending = False
        runner._delay_tasks_for_server_update = Mock(return_value=False)
        runner.exception_handler = Mock()
        runner.save_error_log = Mock()
        return runner

    def test_explicit_recovery_budget_and_zero_are_respected(self):
        for limit in (0, 2):
            with self.subTest(limit=limit):
                runner = self.make_recovery_runner(limit)
                with patch.object(LoginHandler, '_app_handle_login') as login, \
                        patch.object(LoginHandler, 'harvest') as harvest, \
                        patch.object(LoginHandler, 'courtyard_affairs') as affairs:
                    for _ in range(limit):
                        runner._request_error_restart('RyouToppa')
                        self.assertTrue(runner._error_restart_pending)
                        self.assertTrue(runner.run('Restart'))
                        self.assertFalse(runner._error_restart_pending)
                    with self.assertRaises(SystemExit):
                        runner._request_error_restart('RyouToppa')
                self.assertEqual(runner._error_restart_count, limit)
                self.assertEqual(login.call_count, limit)
                self.assertEqual(runner.device.app_stop.call_count, limit)
                self.assertEqual(runner.device.app_start.call_count, limit)
                harvest.assert_not_called()
                affairs.assert_not_called()
                runner.config.task_call.assert_not_called()
                runner.config.task_delay.assert_not_called()
                runner.config.notifier.push.assert_called_once()

    def test_missing_game_and_queued_exceptions_share_the_same_limit(self):
        runner = self.make_recovery_runner(1)
        runner.device.app_is_running.side_effect = [False, True, False]
        with patch.object(LoginHandler, '_app_handle_login'):
            self.assertEqual(runner.runtime.prepare_task_execution('Pets'), ScriptRuntimeDecision.RESCHEDULE)
            with self.assertRaises(SystemExit):
                runner.runtime.prepare_task_execution('Pets')
        runner.device.app_stop.assert_called_once_with()
        runner.device.app_start.assert_called_once_with()
        self.assertEqual(runner._error_restart_count, 1)

    def test_restart_failure_preserves_new_recovery_request(self):
        runner = self.make_recovery_runner(2)
        runner._request_error_restart('Orochi')
        with patch.object(LoginHandler, '_app_handle_login', side_effect=[GameNotRunningError(), None]):
            runner.run('Restart')
            self.assertTrue(runner._error_restart_pending)
            self.assertTrue(runner.run('Restart'))
        self.assertFalse(runner._error_restart_pending)
        self.assertEqual(runner._error_restart_count, 2)

    def test_maintenance_delays_recovery_without_restart_plan_or_charging_budget(self):
        self.assertFalse(is_server_update_window(datetime(2026, 12, 8, 8)))
        self.assertTrue(is_server_update_window(datetime(2026, 12, 9, 8)))
        runner = self.make_recovery_runner(1)
        runner._request_error_restart('Pets')
        del runner._delay_tasks_for_server_update
        runner.config.update_scheduler = Mock()
        runner.config.pending_task = [SimpleNamespace(command='Pets', next_run=datetime.now())]
        runner.config.waiting_task = []
        target = datetime.now() + timedelta(hours=1)
        with patch('script.is_server_update_window', return_value=True), \
                patch('tasks.Restart.server_update.build_server_update_delay_target', return_value=target):
            self.assertTrue(runner.run('Restart'))
        self.assertFalse(runner._error_restart_pending)
        self.assertEqual(runner._error_restart_count, 0)
        self.assertEqual(runner.runtime.server_update_wait_until, target)
        runner.config.task_delay.assert_called_once_with(task='Pets', server=False, target=target)
        runner.device.app_stop.assert_not_called()
        runner.device.app_start.assert_not_called()

    def test_only_active_recovery_is_shown_in_overview(self):
        config = self.make_recovery_runner().config
        config.model.running_task = 'Restart'
        self.assertEqual(config.get_schedule_data()['running']['name'], 'Restart')
        config.model.running_task = ''
        overview = config.get_schedule_data()
        self.assertNotEqual(overview['running'].get('name'), 'Restart')
        self.assertFalse(any(item['name'] == 'Restart' for item in overview['pending'] + overview['waiting']))

    def test_planned_start_with_error_handling_disabled_never_allows_recovery(self):
        from module.device.app_control import AppControl
        from module.device.device import Device
        with patch.object(AppControl, 'app_start') as launch:
            device = Device.__new__(Device)
            device.config = Config('template')
            device.config.script.error.handle_error = False
            device.stuck_record_clear = Mock()
            device.click_record_clear = Mock()
            device.app_start(planned=True)
            with self.assertRaises(RequestHumanTakeover):
                device.app_start()
            launch.assert_called_once_with()

    def test_disabled_restart_stops_recovery_before_scheduling(self):
        runner, config = self.make_runner(Restart.model_validate({'scheduler': {'enable': False}}))
        with patch('script.logger'), self.assertRaises(SystemExit):
            runner._request_error_restart('RyouToppa')
        config.task_call.assert_not_called()
        self.assertEqual(runner._error_restart_count, 0)
