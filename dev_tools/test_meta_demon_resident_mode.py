"""Friend-only residency must never probe or consume own summon tickets."""
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock, patch

from dev_tools import test_meta_demon_resident as resident
from dev_tools import test_meta_demon_friend_settlement_tickets as settlement
from module.exception import TaskEnd
from module.config.config_model import ConfigModel
from tasks.MetaDemon.config import MetaDemon
from tasks.MetaDemon.config import BossType
from module.script import ScriptRuntimeDecision


class ResidentModeTest(unittest.TestCase):
    def test_either_switch_off_blocks_scheduler_and_wrapper_despite_stale_completion(self):
        for enabled, resident_enabled in ((False, False), (False, True), (True, False)):
            for stale in (False, True):
                with self.subTest(enabled=enabled, resident=resident_enabled, stale=stale):
                    runner = resident.ResidentTest().runner()
                    runner.config.meta_demon.scheduler.enable = enabled
                    runner.config.meta_demon.meta_demon_config.resident_enable = resident_enabled
                    runner.runtime.meta_demon_residency_requested = stale
                    runner.config.meta_demon_residency_requested = stale
                    runner.run = Mock(side_effect=AssertionError('residency not authorized'))
                    previous = runner.config.task
                    before = runner.config.model.model_dump()
                    runner.run_meta_demon_resident()
                    runner.run.assert_not_called()
                    runner.device.app_is_running.assert_not_called()
                    runner.publish_schedule.assert_not_called()
                    self.assertIs(runner.config.task, previous)
                    self.assertEqual(runner.config.model.model_dump(), before)
                    # Even direct dispatch must reject residency before touching
                    # device, guard, runtime callbacks or task imports.
                    from script import Script
                    self.assertTrue(Script.run(runner, 'MetaDemon', resident=True))
                    runner.device.screenshot.assert_not_called()
                    runner.activity_guard.start.assert_not_called()
                    waiting = SimpleNamespace(command='Pets', next_run=datetime.now() + timedelta(hours=1))
                    due = SimpleNamespace(command='WantedQuests', next_run=datetime.now() - timedelta(seconds=1))
                    runner.run_meta_demon_resident = Mock()
                    runner.runtime.handle_wait_during_idle = Mock(return_value=ScriptRuntimeDecision.READY)
                    with patch.object(runner.config, 'reload'), patch.object(
                            runner.config, 'get_next', side_effect=[waiting, due]):
                        self.assertEqual(runner.get_next_task(), 'WantedQuests')
                    runner.run_meta_demon_resident.assert_not_called()
                    runner.runtime.handle_wait_during_idle.assert_called_once()

    def test_hot_off_at_every_safe_boundary_prevents_next_challenge(self):
        for switch in ('task', 'resident'):
            for boundary in ('reload', 'rest', 'selection', 'lineup', 'battle'):
                with self.subTest(switch=switch, boundary=boundary):
                    task = resident.ResidentTest().task()
                    task.cur_boss_type, task.cur_boss_name = BossType.FOUR_STARS, '鬼切'
                    task.appear = Mock(side_effect=lambda rule: rule is task.I_MD_FIRE or rule is task.I_MD_FRIEND_OWNER)
                    task._refresh_current_boss_type = Mock()
                    task._select_attack = Mock(return_value=True)
                    task._prepare_lineup = Mock(return_value=True)
                    task.check_and_switch_powerful = Mock(return_value=True)
                    task.start_battle = Mock()
                    def disable(*args, **kwargs):
                        if switch == 'task':
                            task.conf.scheduler.enable = False
                        else:
                            task.conf.meta_demon_config.resident_enable = False
                        return True
                    def select(**kwargs):
                        task._friend_active = True
                        if boundary == 'selection':
                            disable()
                        return True
                    task._try_friend_boss.side_effect = select
                    if boundary == 'reload':
                        task.config.reload.side_effect = disable
                    elif boundary == 'rest':
                        task.device.activity_guard = Mock()
                        task.device.activity_guard.checkpoint.side_effect = disable
                    elif boundary == 'lineup':
                        task._prepare_lineup.side_effect = disable
                    elif boundary == 'battle':
                        task.start_battle.side_effect = disable
                    with self.assertRaises(TaskEnd):
                        task._resident_loop()
                    self.assertEqual(task.start_battle.call_count, int(boundary == 'battle'))
                    task.check_and_switch_ticket.assert_not_called()
                    task.set_next_run.assert_not_called()
                    self.assertFalse(task.config.meta_demon_residency_requested)
                    if boundary == 'lineup':
                        task.check_and_switch_powerful.assert_not_called()

    def test_finished_normal_task_never_requests_residency_with_switch_off(self):
        task = resident.ResidentTest().task()
        task._resident_mode = False
        task.conf.meta_demon_config.resident_enable = False
        task.config.meta_demon_residency_requested = True
        with self.assertRaises(TaskEnd):
            task.finish_task()
        self.assertFalse(task.config.meta_demon_residency_requested)
        task.ui_goto_page.assert_not_called()

    def test_default_and_saved_switch(self):
        self.assertFalse(MetaDemon().meta_demon_config.resident_enable)
        saved = MetaDemon(meta_demon_config={'resident_enable': True}).model_dump()
        self.assertTrue(MetaDemon(**saved).meta_demon_config.resident_enable)

    def test_switch_is_exposed_in_task_parameters(self):
        fields = ConfigModel().script_task('MetaDemon')['meta_demon_config']
        field = next(item for item in fields if item['name'] == 'resident_enable')
        self.assertFalse(field['value'])

    def test_hot_disable_after_settlement_checkpoint_stops_residency(self):
        task, _ = settlement.FriendSettlementTicketsTest().task(ticket=True)

        def reload():
            if task.config.reload.call_count >= 2:
                task.conf.meta_demon_config.resident_enable = False

        task.config.reload.side_effect = reload
        with patch('tasks.MetaDemon.resident.time.sleep', side_effect=TaskEnd), self.assertRaises(TaskEnd):
            task._resident_loop()
        task.check_and_switch_ticket.assert_not_called()
        task.start_battle.assert_not_called()
        self.assertFalse(task.config.meta_demon_residency_requested)

    def test_normal_run_skips_entry_synthesis_and_tickets(self):
        task = resident.ResidentTest().task()
        task.conf.meta_demon_config.resident_enable = True
        task.before_run = Mock()
        original_close = task.ui_close
        with self.assertRaises(TaskEnd):
            task.run()
        task._enter_boss_page.assert_not_called()
        task.check_and_synthesize.assert_not_called()
        task.check_and_switch_ticket.assert_not_called()
        task.set_next_run.assert_called_once_with(task='MetaDemon', success=True)
        self.assertTrue(task.config.meta_demon_residency_requested)
        self.assertIs(task.ui_close, original_close)

    def test_last_friend_settlement_waits_even_with_tickets(self):
        task, _ = settlement.FriendSettlementTicketsTest().task(ticket=True)
        task.conf.meta_demon_config.resident_enable = True
        task.has_summon_ticket = True
        with patch('tasks.MetaDemon.resident.time.sleep', side_effect=TaskEnd), self.assertRaises(TaskEnd):
            task._resident_loop()
        task._return_to_self_discovery.assert_not_called()
        task.check_and_switch_ticket.assert_not_called()
        task.start_battle.assert_not_called()
        task.set_next_run.assert_not_called()

    def test_high_fatigue_does_not_probe_or_insert_own_boss(self):
        task = resident.ResidentTest().task()
        task.conf.meta_demon_config.resident_enable = True
        task._friend_active = True
        task.has_summon_ticket = True
        task._read_fatigue = Mock(side_effect=AssertionError('must skip ticket priority'))
        task._return_to_self_discovery = Mock()
        self.assertTrue(task._prioritize_ticket_boss())
        task._return_to_self_discovery.assert_not_called()
        task.check_and_switch_ticket.assert_not_called()

    def test_live_own_boss_from_previous_mode_is_not_attacked(self):
        task = resident.ResidentTest().task()
        task.conf.meta_demon_config.resident_enable = True
        task._resident_summoned_boss = True
        task.appear = Mock(side_effect=lambda rule: rule is task.I_MD_FIRE)
        task.start_battle = Mock()
        with patch('tasks.MetaDemon.resident.time.sleep', side_effect=TaskEnd), self.assertRaises(TaskEnd):
            task._resident_loop()
        task._try_friend_boss.assert_called_once()
        task.start_battle.assert_not_called()
        task.check_and_switch_ticket.assert_not_called()

    def test_due_task_precedes_friend_only_observation(self):
        task = resident.ResidentTest().task(pending=True)
        task.conf.meta_demon_config.resident_enable = True
        with self.assertRaises(TaskEnd):
            task._resident_loop()
        task._try_friend_boss.assert_not_called()
        task.check_and_switch_ticket.assert_not_called()

    def test_other_page_pauses_friend_only_mode_without_navigation(self):
        task = resident.ResidentTest().task()
        task.conf.meta_demon_config.resident_enable = True
        task._boss_page_visible.return_value = False
        with patch('tasks.MetaDemon.resident.time.sleep', side_effect=TaskEnd), self.assertRaises(TaskEnd):
            task._resident_loop()
        task._try_friend_boss.assert_not_called()
        task._enter_boss_page.assert_not_called()
        task.ui_goto_page.assert_not_called()
        task.click.assert_not_called()

    def test_eligible_friend_is_attacked(self):
        task, state = settlement.FriendSettlementTicketsTest().task(ticket=True)
        task.conf.meta_demon_config.resident_enable = True

        def select(**kwargs):
            state['view'] = 'friend'
            task.cur_boss_type, task.cur_boss_name = 5, '夜刀神'
            return True

        task._try_friend_boss.side_effect = select
        with self.assertRaises(TaskEnd):
            task._resident_loop()
        task.start_battle.assert_called_once()
        task.check_and_switch_ticket.assert_not_called()


if __name__ == '__main__':
    unittest.main()
