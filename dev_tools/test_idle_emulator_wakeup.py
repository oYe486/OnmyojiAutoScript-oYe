"""Cold start and idle shutdown through scheduler dispatch, without device IO."""
import asyncio
import importlib.util
import unittest
from contextlib import ExitStack
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from module.config.config import Config
from module.config.config_model import ConfigModel
from module.config.manual import MANUAL, CooperationStore, ManualStore
from module.config.startup_order import StartupTaskOrder
from module.script import ScriptRuntimeController
from script import Script


class Clock(datetime):
    @classmethod
    def now(cls):
        return cls.current


class Dispatched(BaseException):
    """Stop the real scheduler as soon as the mock business task starts."""


class IdleEmulatorWakeupTest(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        enter = stack.enter_context
        root = Path(enter(TemporaryDirectory()))
        (root / 'config').mkdir()
        enter(patch('module.config.config_model.Path')).cwd.return_value = root
        enter(patch('module.config.config_watcher.filepath_config', return_value=root / 'config/offline.json'))
        self.requests = ManualStore('offline', root / 'manual.sqlite3')
        enter(patch.object(Config, 'manual_store', self.requests))
        enter(patch.object(Config, 'cooperation_store', CooperationStore('offline', root / 'coop.sqlite3')))
        enter(patch.object(Config, 'notifier', Mock()))
        Clock.current = Clock(2026, 12, 1, 12)
        self.due = Clock.current + timedelta(hours=1)
        for module in ('script', 'module.config.config', 'module.script.runtime_controller'):
            enter(patch(module + '.datetime', Clock))
        enter(patch('script.logger'))
        enter(patch('script.RuleScatter'))
        enter(patch('script.Device', side_effect=AssertionError('unexpected device creation')))

        self.model = ConfigModel(config_name='offline')
        for key in ConfigModel.model_fields:
            scheduler = getattr(getattr(self.model, key), 'scheduler', None)
            if scheduler:
                scheduler.enable = False
        self.model.orochi.scheduler.enable = True
        self.model.orochi.scheduler.next_run = self.due
        self.model.script.device.run_background_only = True
        self.model.script.optimization.idle_close_emulator_enable = True
        self.model.restart.restart_config.error_restart = False

        runner = self.runner = Script.__new__(Script)
        runner.config_name = 'offline'
        runner.resource_precache_enable = False
        runner._ocr = Mock()
        runner.state_queue = runner.last_task_runtime_outcome = None
        runner.startup_task_order = StartupTaskOrder()
        runner._error_restart_count = 0
        runner._emulator_down = runner._error_restart_pending = False
        runner.activity_guard = Mock()
        runner.activity_guard.checkpoint.return_value = False
        runner.runtime = ScriptRuntimeController(runner)
        # A prior task has already logged in and returned to the courtyard.
        runner.runtime.game_startup_pending = False
        runner.runtime.idle_main_prepared = True
        runner._delay_tasks_for_server_update = Mock(return_value=False)
        runner.device = self.original = Mock(activity_guard=None)
        self.original.emulator_stop.return_value = True
        self.fresh = Mock(activity_guard=None)
        self.fresh.app_is_running.side_effect = lambda: self.fresh.app_start.called
        self.connect = enter(patch('module.script.runtime_controller.Device', side_effect=self.connect_device))
        # Script.device imports the class lazily on a fresh process.
        enter(patch('module.device.device.Device', self.connect))
        self.probe = enter(patch.object(ScriptRuntimeController, '_build_platform_probe'))
        self.probe.return_value.probe_target_instance_online.return_value = False
        self.login = enter(patch('tasks.Restart.login.LoginHandler')).return_value.app_handle_login
        self.login.side_effect = self.handle_login
        self.load = enter(patch('script.load_module'))
        self.load.return_value.ScriptTask.return_value.run.side_effect = Dispatched
        self.sleep = enter(patch('script.time.sleep', side_effect=self.run_now))
        process = SimpleNamespace(broadcast_state=AsyncMock())
        manager = SimpleNamespace(script_process={'offline': process}, config_cache=Config)
        # Load the API with only our temporary config and no real process manager.
        path = Path(__file__).resolve().parents[1] / 'module/server/script_router.py'
        spec = importlib.util.spec_from_file_location('_idle_wakeup_router', path)
        self.router = importlib.util.module_from_spec(spec)
        with patch.dict('sys.modules', {'module.server.main_manager': SimpleNamespace(mm=manager)}):
            spec.loader.exec_module(self.router)
        self.router.datetime = Clock

    def connect_device(self, config):
        if 'device' in self.runner.__dict__:
            self.original.emulator_stop.assert_called_once_with()
        self.connected_at = Clock.now()
        return self.fresh

    def handle_login(self):
        self.fresh.app_start.assert_called_once_with(planned=True)
        self.logged_in_at = Clock.now()
        self.pending_at_login = self.requests.pending()
        return True

    def run_now(self, seconds):
        self.sleep.assert_called_once()
        self.assertTrue(self.runner.runtime.emulator_down)
        self.assertTrue(asyncio.run(self.router.run_now('offline', 'Orochi')))

    def assert_dispatched(self):
        self.model.save()
        before = self.runner._error_restart_count
        with self.assertRaises(Dispatched):
            self.runner.loop()
        self.connect.assert_called_once()
        self.login.assert_called_once_with()
        self.fresh.app_stop.assert_not_called()
        self.load.assert_called_once()
        self.assertEqual(Path(self.load.call_args.args[1]).parent.name, 'Orochi')
        self.assertEqual(self.runner._error_restart_count, before)
        self.assertFalse(self.runner._error_restart_pending)
        self.assertEqual(self.requests.pending(), {})

    def start_cold(self, shutdown=False):
        del self.runner.device
        self.runner.runtime = ScriptRuntimeController(self.runner)
        self.runner.prepare_main_page = Mock(return_value=True)
        self.model.script.optimization.idle_close_emulator_enable = shutdown

    def test_first_task_waits_until_due_before_connecting_or_showing_window(self):
        self.start_cold()
        self.model.script.device.run_background_only = False
        self.model.script.device.emulator_window_minimize = False

        def advance(deadline):
            Clock.current = deadline
            return True

        self.runner.wait_until = Mock(side_effect=advance)
        with patch('script.IS_WINDOWS', True), \
                patch('module.device.platform2.platform_windows.show_window_by_name') as show:
            show.side_effect = lambda name: setattr(self, 'shown_at', Clock.now())
            self.assert_dispatched()
            show.assert_called_once()
        self.runner.wait_until.assert_called_once_with(self.due)
        self.assertEqual(self.shown_at, self.due)
        self.assertEqual(self.connected_at, self.due)
        self.assertEqual(self.logged_in_at, self.due)
        self.runner.prepare_main_page.assert_not_called()
        self.probe.assert_not_called()

    def test_first_task_rescheduled_into_final_minute_does_not_preheat(self):
        self.start_cold(shutdown=True)
        revised = Clock.now() + timedelta(seconds=45)

        def reschedule(deadline):
            if self.runner.wait_until.call_count == 1:
                self.model.orochi.scheduler.next_run = revised
                self.model.save()
                return False
            Clock.current = deadline
            return True

        self.runner.wait_until = Mock(side_effect=reschedule)
        self.assert_dispatched()
        self.assertEqual([call.args[0] for call in self.runner.wait_until.call_args_list],
                         [self.due, revised])
        self.assertEqual(self.connected_at, revised)
        self.assertEqual(self.logged_in_at, revised)
        self.probe.return_value.emulator_stop.assert_not_called()
        self.runner.prepare_main_page.assert_not_called()

    def test_empty_config_listens_until_a_due_task_is_enabled(self):
        self.start_cold()
        self.model.orochi.scheduler.enable = False

        def enable_task(seconds):
            self.sleep.assert_called_once()
            self.connect.assert_not_called()
            self.model.orochi.scheduler.enable = True
            self.model.orochi.scheduler.next_run = Clock.now()
            self.model.save()

        self.sleep.side_effect = enable_task
        self.assert_dispatched()
        self.sleep.assert_called_once()
        self.runner.prepare_main_page.assert_not_called()

    def test_manual_request_interrupts_first_wait_before_any_device_exists(self):
        self.start_cold()
        self.model.orochi.scheduler.execution_mode = MANUAL

        def request(seconds):
            self.sleep.assert_called_once()
            self.connect.assert_not_called()
            self.assertTrue(asyncio.run(self.router.run_now('offline', 'Orochi')))

        self.sleep.side_effect = request
        self.assert_dispatched()
        self.assertIn('orochi', self.pending_at_login)
        self.runner.prepare_main_page.assert_not_called()

    def test_scheduled_preheat_then_dispatch_with_recovery_disabled(self):
        def advance(deadline):
            Clock.current = deadline
            return True

        self.runner.wait_until = Mock(side_effect=advance)
        self.assert_dispatched()
        self.assertEqual(self.connected_at, self.due - timedelta(minutes=2))
        self.assertEqual(self.logged_in_at, self.connected_at)
        self.assertEqual(Clock.current, self.due)
        self.sleep.assert_not_called()

    def test_run_now_interrupts_offline_wait_and_consumes_only_after_login(self):
        self.model.orochi.scheduler.execution_mode = MANUAL
        self.assert_dispatched()
        self.assertIn('orochi', self.pending_at_login)
        # An unrelated subsequent loss cannot reuse the wake-up allowance.
        self.fresh.app_is_running.side_effect = None
        self.fresh.app_is_running.return_value = False
        with self.assertRaises(SystemExit):
            self.runner.runtime.prepare_task_execution('Orochi')
        self.fresh.app_start.assert_called_once_with(planned=True)

    def test_foreground_restore_still_confirms_login_without_global_error_handling(self):
        self.model.orochi.scheduler.execution_mode = MANUAL
        self.model.script.error.handle_error = False
        self.fresh.app_is_running.side_effect = None
        self.fresh.app_is_running.return_value = True
        self.assert_dispatched()
        self.assertIn('orochi', self.pending_at_login)

    def test_failed_shutdown_does_not_authorize_a_planned_launch(self):
        self.model.save()
        self.original.emulator_stop.return_value = False
        self.original.app_is_running.return_value = False
        self.runner.runtime._close_emulator_if_idle(None)
        self.original.emulator_stop.assert_called_once_with()
        with self.assertRaises(SystemExit):
            self.runner.runtime.prepare_task_execution('Orochi')
        self.connect.assert_not_called()
        self.original.app_start.assert_not_called()
        self.login.assert_not_called()

    def test_run_now_for_scheduled_task_works_even_with_recovery_budget_exhausted(self):
        self.model.restart.restart_config.error_restart = True
        self.runner._error_restart_count = self.model.restart.restart_config.error_restart_limit
        self.assert_dispatched()
        self.sleep.assert_called_once()
        self.assertLess(self.connected_at, self.due - timedelta(minutes=2))
        self.assertEqual(self.pending_at_login, {})

    def test_failed_login_even_with_foreground_app_keeps_manual_request(self):
        self.model.orochi.scheduler.execution_mode = MANUAL
        self.model.save()
        self.login.side_effect = None
        self.login.return_value = False
        with self.assertRaises(SystemExit) as stopped:
            self.runner.loop()
        self.assertEqual(stopped.exception.code, 1)
        self.login.assert_called_once_with()
        self.load.assert_not_called()
        self.assertIn('orochi', self.requests.pending())
        self.assertEqual(self.runner._error_restart_count, 0)
