"""Replay DemonEncounter waits with real Device timers, without game input."""
from datetime import datetime, timedelta
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from module.base.timer import Timer
from module.device.device import Device
from module.exception import GameStuckError, TaskEnd
from tasks.DemonEncounter.script_task import ScriptTask


class DemonEncounterBattleTest(unittest.TestCase):
    def replay(self, frames):
        task = ScriptTask.__new__(ScriptTask)
        device = Device.__new__(Device)
        task.device = device
        device.image = None
        device.detect_record = set()
        device.stuck_timer = Timer(60, count=60)
        device.stuck_timer_long = Timer(300, count=300)
        device.stuck_timer._current = device.stuck_timer_long._current = 1000
        device.click_record_clear = Mock()
        device.app_is_running = Mock(return_value=True)
        state = {'time': 1000, 'visible': set(), 'clicks': []}
        sequence = iter(frames)

        def screenshot():
            state['time'], state['visible'] = next(sequence)
            # Satisfy frame-count confirmation as well as elapsed seconds.
            device.stuck_timer._reach_count = 61
            device.stuck_timer_long._reach_count = 301
            device.stuck_record_check()

        def click(asset, **kwargs):
            if asset.name not in state['visible']:
                return False
            device.stuck_record_clear()  # Real device clicks clear wait markers.
            state['clicks'].append(asset.name)
            return True

        task.screenshot = Mock(side_effect=screenshot)
        task.appear = Mock(side_effect=lambda asset: asset.name in state['visible'])
        task.appear_then_click = Mock(side_effect=click)
        clock = patch('module.base.timer.time.time', side_effect=lambda: state['time'])
        return task, state, clock

    def test_prepare_clicks_keep_long_wait_until_victory_and_reward(self):
        task, state, clock = self.replay([
            (1000, {'I_PREPARE_HIGHLIGHT'}),
            (1002, {'I_PREPARE_HIGHLIGHT'}),
            (1063, set()),  # Original failure: 61 seconds after preparing.
            (1200, {'I_DE_WIN'}),
            (1201, {'I_REWARD'}),
            (1262, {'I_BOSS_GATHER'}),  # Reward click also clears the marker.
        ])
        with clock:
            self.assertTrue(task.battle_wait(False))
        self.assertEqual(state['clicks'], [
            'I_PREPARE_HIGHLIGHT', 'I_PREPARE_HIGHLIGHT', 'I_DE_WIN', 'I_REWARD'])
        self.assertEqual(task.device.detect_record, set())
        task.device.app_is_running.assert_not_called()

    def test_boss_prepare_restores_long_wait_before_next_frame(self):
        task, state, clock = self.replay([
            (1000, {'I_PREPARE_HIGHLIGHT'}),
            (1001, {'I_PREPARE_HIGHLIGHT'}),
            (1002, set()), (1003, set()),
            (1200, {'I_DE_WIN'}),
            (1201, {'I_REWARD'}),
            (1262, {'I_BOSS_GATHER'}),
        ])
        task.config = None
        task._clear_lineup = Mock(return_value=True)
        task._panel_visible = Mock(return_value=False)
        task.click = Mock(side_effect=lambda button: task.appear_then_click(task.I_PREPARE_HIGHLIGHT))
        with clock, patch('tasks.base_task_parent.monotonic', side_effect=lambda: state['time']):
            self.assertTrue(task.battle_wait(False, boss=True))
        self.assertEqual(state['clicks'], ['I_PREPARE_HIGHLIGHT', 'I_DE_WIN', 'I_REWARD'])
        self.assertEqual(task.device.detect_record, set())

    def test_stuck_battle_still_times_out_after_long_limit(self):
        task, _, clock = self.replay([(1061, set()), (1301, set()), (1501, set())])
        original_timer = task.device.stuck_timer_long
        with clock, self.assertRaises(GameStuckError):
            task.battle_wait(False)
        self.assertNotIn('BATTLE_STATUS_S', task.device.detect_record)
        task.device.app_is_running.assert_called_once()
        self.assertIs(task.device.stuck_timer_long, original_timer)
        self.assertEqual(original_timer.limit, 300)

    def test_battle_waits_up_to_500_seconds_after_prepare(self):
        task, _, clock = self.replay([
            (1000, {'I_PREPARE_HIGHLIGHT'}), (1301, set()),
            (1500, {'I_BATTLE_OVER'})])
        original_timer = task.device.stuck_timer_long
        with clock:
            self.assertTrue(task.battle_wait(False))
        self.assertIs(task.device.stuck_timer_long, original_timer)
        self.assertEqual(original_timer.limit, 300)
        task.device.app_is_running.assert_not_called()

    def test_failure_click_restores_long_wait(self):
        task, state, clock = self.replay([
            (1000, {'I_FALSE'}), (1061, set()), (1062, {'I_DE_FIND'})])
        with clock:
            self.assertTrue(task.battle_wait(False))
        self.assertEqual(state['clicks'], ['I_FALSE'])
        self.assertEqual(task.device.detect_record, set())

    def test_normal_exit_removes_only_owned_marker(self):
        for end in ('I_DE_FIND', 'I_BATTLE_OVER'):
            with self.subTest(end=end):
                task, _, clock = self.replay([(1001, {end})])
                task.device.detect_record.add('OTHER_WAIT')
                with clock:
                    self.assertTrue(task.battle_wait(False))
                self.assertEqual(task.device.detect_record, {'OTHER_WAIT'})

    def test_exception_removes_battle_marker(self):
        task, _, clock = self.replay([])
        original_timer = task.device.stuck_timer_long
        task.screenshot.side_effect = RuntimeError('capture failed')
        with clock, self.assertRaisesRegex(RuntimeError, 'capture failed'):
            task.battle_wait(False)
        self.assertEqual(task.device.detect_record, set())
        self.assertIs(task.device.stuck_timer_long, original_timer)

    def test_next_page_uses_short_timeout_again(self):
        task, _, clock = self.replay([(1061, {'I_DE_FIND'})])
        with clock:
            self.assertTrue(task.battle_wait(False))
            with self.assertRaises(GameStuckError):
                task.device.stuck_record_check()

    def test_gather_exception_removes_battle_marker(self):
        task, _, clock = self.replay([])
        original_timer = task.device.stuck_timer_long
        task.screenshot = Mock()
        task.appear.side_effect = lambda asset: asset.name in {'I_BOSS_FIRE', 'I_BOSS_GATHER'}
        task.O_DE_BOSS_PEOPLE = Mock()
        task.O_DE_BOSS_PEOPLE.ocr.return_value = (1, 299, 300)
        task.unlock_boss_lineup = Mock()
        task.prepare_boss_lineup = Mock()
        task.wait_until_disappear = Mock(side_effect=RuntimeError('gather failed'))
        with clock, patch('tasks.DemonEncounter.script_task.time.sleep'), \
                self.assertRaisesRegex(RuntimeError, 'gather failed'):
            task.execute_boss()
        self.assertEqual(task.device.detect_record, set())
        self.assertIs(task.device.stuck_timer_long, original_timer)

    def test_gather_uses_500_seconds_and_restores_timer(self):
        task, state, clock = self.replay([])
        original_timer = task.device.stuck_timer_long
        with clock:
            with task._long_battle_wait():
                self.assertEqual(task.device.stuck_timer_long.limit, 500)
                state['time'] = 1400
                task.device.stuck_timer._reach_count = 61
                task.device.stuck_timer_long._reach_count = 301
                self.assertFalse(task.device.stuck_record_check())
            self.assertIs(task.device.stuck_timer_long, original_timer)
            self.assertEqual(task.device.detect_record, set())

    def test_eight_actual_search_clicks_defer_the_entire_task(self):
        task, _, clock = self.replay([(1000 + i, set()) for i in range(18)])
        now = datetime(2026, 11, 24, 18, 8, 53)
        task.config = Mock(demon_encounter=SimpleNamespace(
            encounter_config=SimpleNamespace(enable_boss=True),
            demon_soul_config=SimpleNamespace(enable=False),
            best_demon_boss_config=SimpleNamespace(best_demon_shinkirou_select=True),
        ))
        task.check_time = Mock(return_value=True)
        task.run_switch_soul = Mock()
        task.ui_goto_page = Mock(return_value=True)
        task.execute_lantern = Mock()
        task.set_next_run = Mock()
        task.ui_click_until_smt_disappear = Mock(return_value=False)
        task.click = Mock(side_effect=[False, True] * 8)
        task.ui_click = Mock()
        with clock, patch('tasks.DemonEncounter.script_task.randint', return_value=277) as draw, \
                patch('tasks.DemonEncounter.script_task.datetime') as wall_clock, self.assertRaises(TaskEnd):
            wall_clock.now.return_value = now
            task.run()
        draw.assert_called_once_with(240, 300)
        self.assertEqual(task.boss_search_clicks, 8)
        self.assertEqual(task.click.call_count, 16)
        self.assertEqual(task.screenshot.call_count, 18)
        task.ui_click.assert_not_called()
        task.set_next_run.assert_not_called()
        task.config.task_delay.assert_called_once_with(
            'DemonEncounter', server=False, target=now + timedelta(seconds=277))
        task.run_switch_soul.assert_not_called()
        task.ui_goto_page.assert_called_once()
        task.execute_lantern.assert_called_once()

    def test_boss_found_after_eighth_click_enters_gathering(self):
        task, _, clock = self.replay(
            [(1000 + i * 2, set()) for i in range(8)]
            + [(1016, {'I_BEST_BOSS_FIRE'}), (1017, {'I_BOSS_GATHER'})])
        task.sel_boss = task.I_DE_BOSS_BEST
        task.ui_click_until_smt_disappear = Mock(return_value=False)
        task.click = Mock(return_value=True)
        task.O_DE_BOSS_PEOPLE = Mock()
        task.O_DE_BOSS_PEOPLE.ocr.return_value = (1, 299, 300)
        task.unlock_boss_lineup = Mock()
        task.prepare_boss_lineup = Mock()
        task.wait_until_disappear = Mock()
        task.run_general_battle = Mock()
        task.con = Mock()
        task.set_next_run = Mock()
        with clock, patch('tasks.DemonEncounter.script_task.time.sleep'):
            task.execute_boss()
        self.assertEqual(task.click.call_count, 8)
        task.wait_until_disappear.assert_called_once_with(task.I_BOSS_GATHER)
        task.prepare_boss_lineup.assert_called_once_with()
        task.unlock_boss_lineup.assert_called_once_with()
        task.run_general_battle.assert_called_once_with(task.con, boss=True)
        task.set_next_run.assert_not_called()


if __name__ == '__main__':
    unittest.main()
