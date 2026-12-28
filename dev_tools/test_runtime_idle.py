"""Idle shutdown and courtyard navigation, without operating a device."""
from datetime import datetime, timedelta
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from module.config.config import Config, SchedulerPoll
from module.config.manual import MANUAL
from module.script import ScriptRuntimeController, ScriptRuntimeDecision
from script import Script


class RuntimeIdleTest(unittest.TestCase):
    def setUp(self):
        self.runner = Script.__new__(Script)
        self.runner.__dict__['config'] = Config('template')
        self.runner.config.manual_store = Mock()
        self.runner.config.cooperation_store = Mock()
        self.runner.config.manual_store.pending.return_value = {}
        self.runner.config.cooperation_store.pending.return_value = {}
        self.runner.__dict__['device'] = Mock(activity_guard=None)
        self.runner.__dict__['activity_guard'] = Mock()
        self.runner.activity_guard.checkpoint.return_value = False
        self.runner._emulator_down = False
        self.runner._error_restart_pending = False
        self.runner.state_queue = None
        self.runner.last_task_runtime_outcome = None
        self.runner.wait_until = Mock(return_value=True)
        self.runner.prepare_main_page = Mock(return_value=True)
        self.runner.run = Mock(return_value=True)
        self.runtime = ScriptRuntimeController(self.runner)
        self.runner.runtime = self.runtime
        self.until = datetime.now() + timedelta(minutes=10)

    def wait(self, shutdown=False):
        self.runner.config.script.optimization.idle_close_emulator_enable = shutdown
        return self.runtime.handle_wait_during_idle(self.until)

    def test_idle_wait_returns_to_courtyard_before_waiting(self):
        events = []
        self.runner.prepare_main_page.side_effect = lambda: events.append('courtyard') or True
        self.runner.wait_until.side_effect = lambda future: events.append('wait') or True
        self.assertEqual(self.wait(), ScriptRuntimeDecision.READY)
        self.assertEqual(events, ['courtyard', 'wait'])
        self.runner.device.app_is_running.assert_called_once_with()
        self.runner.run.assert_not_called()
        self.runner.device.release_during_wait.assert_called_once_with()
        self.runner.wait_until.assert_called_once_with(self.until)

    def test_repeated_interrupted_waits_do_not_repeat_navigation_or_page_checks(self):
        self.runner.wait_until.return_value = False
        for _ in range(3):
            self.assertEqual(self.wait(), ScriptRuntimeDecision.RESCHEDULE)
            self.until += timedelta(minutes=1)
        self.runner.prepare_main_page.assert_called_once_with()
        self.runner.device.app_is_running.assert_called_once_with()
        self.runner.device.screenshot.assert_not_called()
        self.assertTrue(self.runtime.idle_main_prepared)

    def test_scheduler_returns_once_while_idle_and_leaves_task_page_detection_to_task(self):
        waiting = SimpleNamespace(command='Orochi', next_run=self.until)
        due = SimpleNamespace(command='Pets', next_run=datetime.now() - timedelta(seconds=1))
        config = self.runner.config
        with patch.object(config, 'reload'), \
                patch.object(config, 'get_next', side_effect=[waiting, due]):
            self.assertEqual(self.runner.get_next_task(), 'Pets')
        self.runner.prepare_main_page.assert_called_once_with()
        self.assertEqual(self.runtime.prepare_task_execution('Pets'), ScriptRuntimeDecision.READY)
        self.runner.prepare_main_page.assert_called_once_with()
        self.assertFalse(self.runtime.idle_main_prepared)
        # Consecutive due tasks keep their own scene navigation.
        self.assertEqual(self.runtime.prepare_task_execution('Orochi'), ScriptRuntimeDecision.READY)
        self.runner.prepare_main_page.assert_called_once_with()

    def test_short_close_emulator_wait_returns_to_courtyard_only_once(self):
        self.assertEqual(self.wait(shutdown=True), ScriptRuntimeDecision.READY)
        self.assertEqual(self.wait(shutdown=True), ScriptRuntimeDecision.READY)
        self.runner.device.emulator_stop.assert_not_called()
        self.runner.prepare_main_page.assert_called_once_with()
        self.assertEqual(self.runtime.prepare_task_execution('Pets'), ScriptRuntimeDecision.READY)
        self.runner.prepare_main_page.assert_called_once_with()

    def test_emulator_preheat_returns_to_courtyard_once_then_waits(self):
        self.runner._emulator_down = True
        current = datetime.now()

        def advance(future):
            nonlocal current
            current = future
            return True

        self.runner.wait_until.side_effect = advance
        with patch('module.script.runtime_controller.datetime') as clock, \
                patch('module.script.runtime_controller.Device', return_value=self.runner.device) as connect:
            clock.now.side_effect = lambda: current
            self.assertEqual(self.wait(shutdown=True), ScriptRuntimeDecision.READY)
        self.assertEqual(self.runner.wait_until.call_args_list[-1].args, (self.until,))
        self.assertEqual(self.runner.wait_until.call_count, 2)
        connect.assert_called_once_with(self.runner.config)
        self.runner.prepare_main_page.assert_called_once_with()
        self.runner.run.assert_not_called()
        self.assertEqual(self.wait(shutdown=True), ScriptRuntimeDecision.READY)
        self.assertEqual(self.runtime.prepare_task_execution('Pets'), ScriptRuntimeDecision.READY)
        self.runner.prepare_main_page.assert_called_once_with()

    def test_idle_initial_game_launch_reschedules_before_single_navigation(self):
        self.runner.device.app_is_running.side_effect = [False, True, True]
        self.assertEqual(self.wait(), ScriptRuntimeDecision.RESCHEDULE)
        self.runner.run.assert_called_once_with('GameStartup')
        self.runner.prepare_main_page.assert_not_called()
        self.assertFalse(self.runtime.idle_main_prepared)
        self.assertEqual(self.wait(), ScriptRuntimeDecision.READY)
        self.assertEqual(self.wait(), ScriptRuntimeDecision.READY)
        self.runner.prepare_main_page.assert_called_once_with()

    def test_config_replacement_does_not_repeat_idle_navigation(self):
        self.wait()
        self.runner.__dict__['config'] = Config('template')
        self.assertEqual(self.wait(), ScriptRuntimeDecision.READY)
        self.assertEqual(self.runtime.prepare_task_execution('Pets'), ScriptRuntimeDecision.READY)
        self.runner.prepare_main_page.assert_called_once_with()

    def test_failed_idle_navigation_can_retry_without_marking_prepared(self):
        self.runner.prepare_main_page.side_effect = [False, True]
        self.assertEqual(self.wait(), ScriptRuntimeDecision.FAILED)
        self.assertFalse(self.runtime.idle_main_prepared)
        self.runner.wait_until.assert_not_called()
        self.runner.run.assert_not_called()
        self.assertEqual(self.wait(), ScriptRuntimeDecision.READY)
        self.assertTrue(self.runtime.idle_main_prepared)

    def test_maintenance_navigation_failure_reschedules_without_marking_prepared(self):
        def maintenance():
            self.runner.last_task_runtime_outcome = dict(status='server_update_delayed', wait_until=self.until)
            return False

        self.runner.prepare_main_page.side_effect = maintenance
        self.assertEqual(self.wait(), ScriptRuntimeDecision.RESCHEDULE)
        self.assertEqual(self.runtime.server_update_wait_until, self.until)
        self.assertFalse(self.runtime.idle_main_prepared)

    def test_maintenance_idle_keeps_existing_close_game_policy(self):
        self.runtime.server_update_wait_until = self.until
        self.assertEqual(self.wait(), ScriptRuntimeDecision.READY)
        self.runner.device.app_stop.assert_called_once_with()
        self.runner.prepare_main_page.assert_not_called()

    def test_restart_does_not_navigate_and_starts_new_idle_period(self):
        self.wait()
        self.assertEqual(self.runtime.prepare_task_execution('Restart'), ScriptRuntimeDecision.READY)
        self.runner.prepare_main_page.assert_called_once_with()
        self.assertFalse(self.runtime.idle_main_prepared)
        self.assertEqual(self.wait(), ScriptRuntimeDecision.READY)
        self.assertEqual(self.runner.prepare_main_page.call_count, 2)

    def test_next_idle_period_returns_to_courtyard_once_again(self):
        self.wait()
        self.assertEqual(self.runtime.prepare_task_execution('Pets'), ScriptRuntimeDecision.READY)
        self.assertEqual(self.wait(), ScriptRuntimeDecision.READY)
        self.assertEqual(self.wait(), ScriptRuntimeDecision.READY)
        self.assertEqual(self.runner.prepare_main_page.call_count, 2)

    def test_failed_task_preparation_keeps_current_idle_period(self):
        self.wait()
        self.runner.device.app_is_running.return_value = False
        self.runner.run.return_value = False
        self.assertEqual(self.runtime.prepare_task_execution('Pets'), ScriptRuntimeDecision.FAILED)
        self.assertTrue(self.runtime.idle_main_prepared)
        self.assertEqual(self.wait(), ScriptRuntimeDecision.READY)
        self.runner.prepare_main_page.assert_called_once_with()

    def test_directly_due_task_does_not_add_courtyard_navigation(self):
        self.assertEqual(self.runtime.prepare_task_execution('Pets'), ScriptRuntimeDecision.READY)
        self.runner.prepare_main_page.assert_not_called()

    def test_fixed_shutdown_boundary_and_preheat(self):
        now = datetime(2026, 12, 12, 12)
        with patch('module.script.runtime_controller.datetime') as clock, \
                patch('module.script.runtime_controller.Device', return_value=self.runner.device) as connect:
            clock.now.return_value = now
            self.until = now + timedelta(hours=2)
            self.wait(shutdown=False)
            for seconds in (1, 1799, 1800):
                self.until = now + timedelta(seconds=seconds)
                self.wait(shutdown=True)
            self.runner.device.emulator_stop.assert_not_called()
            self.runner.device.app_stop.assert_not_called()
            self.runner.wait_until.reset_mock()
            self.until = now + timedelta(seconds=1801)
            events = []
            self.runner.device.emulator_stop.side_effect = lambda: events.append('stop') or True
            def advance(until):
                events.append(until)
                clock.now.return_value = until
                return True
            self.runner.wait_until.side_effect = advance
            self.assertEqual(self.wait(shutdown=True), ScriptRuntimeDecision.RESCHEDULE)
            self.runner.run.assert_called_once_with('GameStartup')
            self.assertEqual(self.wait(shutdown=True), ScriptRuntimeDecision.READY)
            self.assertEqual(events, ['stop', self.until - timedelta(minutes=2), self.until])
            connect.assert_called_once_with(self.runner.config)
            self.runner.prepare_main_page.assert_called_once_with()

    def test_poll_deadlines_do_not_prevent_shutdown_or_trigger_early_wake(self):
        self.runner.config.script.optimization.idle_close_emulator_enable = True
        now = datetime.now()
        with patch('module.script.runtime_controller.Device') as connect:
            for minutes in (61, 29, None):
                next_run = now + timedelta(minutes=minutes) if minutes else None
                deadline = now + timedelta(seconds=30)
                self.assertEqual(self.runtime.handle_wait_during_idle(next_run, poll_until=deadline),
                                 ScriptRuntimeDecision.READY)
                self.runner.wait_until.assert_called_with(deadline)
            self.runner.device.emulator_stop.assert_called_once_with()
            self.runner.prepare_main_page.assert_not_called()
            self.runner.device.app_stop.assert_not_called()
            connect.assert_not_called()
            self.assertTrue(self.runtime.emulator_down)
            # A new plan now enters its two-minute startup window inside this poll.
            next_run = now + timedelta(seconds=135)
            self.assertEqual(self.runtime.handle_wait_during_idle(next_run, poll_until=deadline),
                             ScriptRuntimeDecision.RESCHEDULE)
            self.runner.run.assert_called_once_with('GameStartup')
            self.assertEqual(self.runtime.handle_wait_during_idle(next_run, poll_until=deadline),
                             ScriptRuntimeDecision.READY)
            self.assertEqual(self.runner.wait_until.call_args_list[-2].args, (now + timedelta(seconds=15),))
            connect.assert_called_once_with(self.runner.config)
            self.assertFalse(self.runtime.emulator_down)
            self.runner.prepare_main_page.assert_called_once_with()

    def test_interruption_before_preheat_keeps_offline_until_new_task(self):
        self.until = datetime.now() + timedelta(hours=1)
        self.runner.wait_until.return_value = False
        with patch('module.script.runtime_controller.Device') as connect:
            self.assertEqual(self.wait(shutdown=True), ScriptRuntimeDecision.RESCHEDULE)
            self.assertTrue(self.runtime.emulator_down)
            self.assertFalse(self.runtime.idle_waiting)
            connect.assert_not_called()
            self.assertEqual(self.runtime.prepare_task_execution('Restart'), ScriptRuntimeDecision.READY)
            connect.assert_called_once_with(self.runner.config)
            self.assertFalse(self.runtime.emulator_down)

    def test_last_minute_change_cancels_shutdown_without_consuming_requests(self):
        config = self.runner.config
        self.until = datetime.now() + timedelta(hours=1)
        for source in ('manual', 'cooperation', 'reload'):
            with self.subTest(source=source), patch.object(config, 'should_reload', return_value=source == 'reload'):
                config.manual_store.pending.return_value = {'pets': 'token'} if source == 'manual' else {}
                config.cooperation_store.pending.return_value = {'wanted_quests': 'token'} if source == 'cooperation' else {}
                self.assertEqual(self.wait(shutdown=True), ScriptRuntimeDecision.RESCHEDULE)
                self.assertFalse(self.runtime.emulator_down)
        self.runner.device.emulator_stop.assert_not_called()
        self.runner.wait_until.assert_not_called()
        config.manual_store.consume.assert_not_called()
        config.cooperation_store.consume.assert_not_called()

    def test_offline_during_maintenance_does_not_preheat(self):
        self.runtime.emulator_down = True
        self.until = datetime.now() + timedelta(minutes=1)
        self.runtime.server_update_wait_until = self.until + timedelta(hours=1)
        with patch('module.script.runtime_controller.Device') as create:
            self.assertEqual(self.wait(shutdown=True), ScriptRuntimeDecision.READY)
            self.runner.wait_until.assert_called_once_with(self.until)
            create.assert_not_called()

    def test_manual_request_during_maintenance_waits_without_consuming_the_wakeup(self):
        self.runner.device.emulator_stop.return_value = True
        self.runtime.game_startup_pending = False
        self.runtime._close_emulator_if_idle(None)
        self.runner.config.manual_store.pending.return_value = {'pets': 'token'}
        self.runner.config.pets.scheduler.execution_mode = MANUAL
        self.runtime.server_update_wait_until = self.until
        self.runner.wait_until.return_value = False
        with patch('module.script.runtime_controller.Device') as connect:
            self.assertFalse(self.runtime.has_wakeup_request())
            self.assertEqual(self.runtime.prepare_task_execution('Pets'), ScriptRuntimeDecision.RESCHEDULE)
            self.runner.wait_until.assert_called_once_with(self.until)
            connect.assert_not_called()
            self.runtime.server_update_wait_until = None
            self.assertTrue(self.runtime.has_wakeup_request())
            self.assertEqual(self.runtime.prepare_task_execution('Pets'), ScriptRuntimeDecision.RESCHEDULE)
            self.runner.run.assert_called_once_with('GameStartup')
        self.runner.config.manual_store.consume.assert_not_called()

    def test_only_polling_shuts_down_without_initializing_a_device(self):
        self.runner.config.script.optimization.idle_close_emulator_enable = True
        self.runner.__dict__.pop('device')
        with patch.object(self.runtime, '_build_platform_probe') as probe, \
                patch('module.device.device.Device') as create, \
                patch('module.script.runtime_controller.Device') as wake:
            for online in (False, True):
                self.runtime.emulator_down = False
                probe.return_value.probe_target_instance_online.return_value = online
                self.runtime.handle_wait_during_idle(None, poll_until=self.until)
                self.assertTrue(self.runtime.emulator_down)
                self.assertEqual(probe.return_value.emulator_stop.call_count, int(online))
            probe.return_value.emulator_stop.assert_called_once_with(allow_restart=False)
            create.assert_not_called()
            wake.assert_not_called()
            self.runner.prepare_main_page.assert_not_called()

    def test_cold_wait_in_last_minute_only_rechecks_queue_for_either_setting(self):
        del self.runner.device
        self.until = datetime.now() + timedelta(seconds=45)
        with patch.object(self.runtime, '_build_platform_probe') as probe, \
                patch('module.device.device.Device') as create, \
                patch('module.script.runtime_controller.Device') as wake:
            for shutdown in (False, True):
                self.assertEqual(self.wait(shutdown=shutdown), ScriptRuntimeDecision.READY)
                self.runner.wait_until.assert_called_with(self.until)
            probe.assert_not_called()
            create.assert_not_called()
            wake.assert_not_called()
        self.assertTrue(self.runtime.game_startup_pending)
        self.assertFalse(self.runtime.idle_main_prepared)
        self.runner.run.assert_not_called()
        self.runner.prepare_main_page.assert_not_called()

    def test_unconfirmed_cold_emulator_is_neither_started_nor_stopped(self):
        del self.runner.device
        self.until = datetime.now() + timedelta(hours=1)
        with patch.object(self.runtime, '_build_platform_probe') as probe, \
                patch('module.device.device.Device') as create, \
                patch('module.script.runtime_controller.Device') as wake:
            probe.return_value.probe_target_instance_online.side_effect = [None, OSError('probe failed')]
            for _ in range(2):
                self.assertEqual(self.wait(shutdown=True), ScriptRuntimeDecision.READY)
                self.assertFalse(self.runtime.emulator_down)
                self.assertEqual(self.wait(shutdown=False), ScriptRuntimeDecision.READY)
            self.assertEqual(probe.call_count, 2)
            probe.return_value.emulator_stop.assert_not_called()
            create.assert_not_called()
            wake.assert_not_called()
        self.runner.run.assert_not_called()
        self.runner.prepare_main_page.assert_not_called()

    def test_shutdown_failure_never_records_a_stopped_emulator_or_retries_every_poll(self):
        self.runner.config.script.optimization.idle_close_emulator_enable = True
        self.runner.device.emulator_stop.return_value = False
        for _ in range(2):
            self.runtime.handle_wait_during_idle(None, poll_until=self.until)
        self.assertFalse(self.runtime.emulator_down)
        self.runner.device.emulator_stop.assert_called_once_with()
        self.runner.prepare_main_page.assert_called_once_with()
        self.runtime.prepare_task_execution('Pets')
        self.runtime.handle_wait_during_idle(None, poll_until=self.until)
        self.assertEqual(self.runner.device.emulator_stop.call_count, 2)

    def test_poll_never_dispatched_even_if_its_deadline_elapsed(self):
        config = self.runner.config
        config.script.optimization.idle_close_emulator_enable = True
        now = datetime.now()
        expired = SchedulerPoll(now - timedelta(seconds=1), None)
        poll = SchedulerPoll(now + timedelta(seconds=30), now + timedelta(hours=1))
        due = SimpleNamespace(command='Pets', next_run=now)
        with patch.object(config, 'reload'), patch.object(config, 'get_next', side_effect=[expired, poll, due]), \
                patch('module.script.runtime_controller.Device') as connect:
            self.assertEqual(self.runner.get_next_task(), 'Pets')
            self.runner.device.emulator_stop.assert_called_once_with()
            self.runner.wait_until.assert_called_once_with(poll.next_run)
            connect.assert_not_called()
            self.assertEqual(self.runtime.prepare_task_execution('Pets'), ScriptRuntimeDecision.RESCHEDULE)
            self.runner.run.assert_called_once_with('GameStartup')
            self.assertEqual(self.runtime.prepare_task_execution('Pets'), ScriptRuntimeDecision.READY)
            connect.assert_called_once_with(config)


if __name__ == '__main__':
    unittest.main()
