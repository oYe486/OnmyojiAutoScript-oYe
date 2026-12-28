"""町中实图识别和导航失败即停止；不启动设备或OCR。"""
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

from module.exception import GameStuckError, TaskEnd
from tasks.DemonEncounter.config import DemonEncounter
from tasks.DemonEncounter.script_task import LanternClass, ScriptTask
from tasks.Component.SwitchSoul.switch_soul import SwitchSoul
from tasks.GameUi.page import page_main, page_town, page_shikigami_records, page_demon_encounter
from tasks.GameUi.page import page_demon_encounter_selection


class DemonEncounterNavigationTest(unittest.TestCase):
    def task(self):
        task = ScriptTask.__new__(ScriptTask)
        task.config = SimpleNamespace(demon_encounter=DemonEncounter())
        for name in ('check_time', 'ui_goto_page', 'execute_lantern',
                     'execute_boss', 'set_next_run'):
            setattr(task, name, Mock(return_value=True))
        return task

    def test_defaults_and_legacy_options(self):
        config = DemonEncounter()
        self.assertEqual(config.encounter_config.model_dump(), {
            'enable_100ap': False, 'enable_four': True, 'enable_boss': True})
        self.assertEqual(list(config.model_dump()), [
            'scheduler', 'encounter_config', 'best_demon_boss_config', 'demon_soul_config'])
        legacy = dict(enable_100ap=True, enable_four=False, enable_boss=False)
        self.assertEqual(DemonEncounter(switch_soul=legacy).encounter_config.model_dump(), legacy)
        updated = DemonEncounter(switch_soul=legacy, encounter_config={'enable_100ap': False})
        self.assertFalse(updated.encounter_config.enable_100ap)
        self.assertFalse(updated.encounter_config.enable_boss)

    def test_import_accepts_only_known_legacy_fields(self):
        from module.server.config_manager import ConfigManager, ConfigValidationError

        data = {'switch_soul': {'enable': True, 'switch_group_team': '6,1', 'enable_four': False},
                'best_demon_soul_config': {'enable': True, 'best_demon_namazu': '旧,极'}}
        result = ConfigManager.validate_task_value('demon_encounter', data)
        self.assertFalse(result['encounter_config']['enable_four'])
        self.assertNotIn('switch_soul', result)
        self.assertNotIn('best_demon_soul_config', result)
        data['switch_soul']['unknown'] = True
        with self.assertRaises(ConfigValidationError):
            ConfigManager.validate_task_value('demon_encounter', data)

    def test_disabled_fights_skip_lantern_and_direct_challenges(self):
        task = self.task()
        task.config.demon_encounter = DemonEncounter(switch_soul={'enable_four': False, 'enable_boss': False})
        task.device = Mock()
        task.screenshot = Mock()
        task.appear = Mock(return_value=True)
        task.wait_until_appear = Mock()
        task.check_lantern = Mock(side_effect=[LanternClass.BOSS, LanternClass.BATTLE] * 2)
        task._boss = Mock()
        task._battle = Mock()
        del task.execute_lantern
        with patch('tasks.DemonEncounter.script_task.Timer'), patch('time.sleep'), \
                patch.object(task.O_DE_COUNTER, 'ocr', return_value=(0, 4, 4)), self.assertRaises(TaskEnd):
            task.run()
        self.assertEqual(task.check_lantern.call_count, 4)
        task._boss.assert_not_called()
        task._battle.assert_not_called()
        task.execute_boss.assert_not_called()

    def test_navigation_timeout_stops_before_lanterns_boss_and_success_schedule(self):
        task = self.task()
        task.ui_goto_page.return_value = False
        with self.assertRaisesRegex(GameStuckError, '停止点灯'):
            task.run()
        task.ui_goto_page.assert_called_once_with(page_demon_encounter)
        task.execute_lantern.assert_not_called()
        task.execute_boss.assert_not_called()
        task.set_next_run.assert_not_called()

    def test_soul_navigation_failure_stops_before_soul_switch_and_lanterns(self):
        task = self.task()
        task.run_switch_soul_by_name = Mock()
        task._daily_boss = Mock(return_value=('shinkirou', True))
        task.config.demon_encounter.demon_soul_config.enable = True
        task.config.demon_encounter.demon_soul_config.demon_shinkirou = '逢魔,一队'
        task.ui_goto_page.return_value = False
        with self.assertRaisesRegex(GameStuckError, '未到达式神录'):
            task.run()
        task.ui_goto_page.assert_called_once_with(page_shikigami_records)
        task.run_switch_soul_by_name.assert_not_called()
        task.execute_lantern.assert_not_called()
        task.execute_boss.assert_not_called()
        task.set_next_run.assert_not_called()

    def test_successful_navigation_preserves_normal_execution(self):
        task = self.task()
        with self.assertRaises(TaskEnd):
            task.run()
        task.execute_lantern.assert_called_once()
        task.execute_boss.assert_called_once()
        task.set_next_run.assert_called_once()

    def test_common_soul_navigation_failure_never_opens_presets_or_starts_lanterns(self):
        old_cache = SwitchSoul._current_switch_soul
        self.addCleanup(setattr, SwitchSoul, '_current_switch_soul', old_cache)
        for by_name in (False, True):
            with self.subTest(by_name=by_name):
                task = self.task()
                task.ui_goto_page.return_value = False
                task.click_preset = Mock()
                SwitchSoul._current_switch_soul = '-'
                with self.assertRaisesRegex(GameStuckError, '未到达式神录'):
                    if by_name:
                        task.run_switch_soul_by_name('逢魔', '一队')
                    else:
                        task.run_switch_soul('2,4')
                task.click_preset.assert_not_called()
                task.execute_lantern.assert_not_called()
                task.execute_boss.assert_not_called()
                task.set_next_run.assert_not_called()
                self.assertEqual(SwitchSoul._current_switch_soul, '-')

    def test_actual_town_frame_with_bottom_menu_is_town_not_courtyard(self):
        task = self.task()
        path = Path(__file__).parent / 'fixtures/courtyard/town_expanded_menu.png'
        image = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), 1)[:, :, ::-1].copy()
        task.device = SimpleNamespace(image=image, click=Mock())
        task.interval_timer = {}
        task.screenshot = Mock()
        self.assertFalse(task.ui_page_appear(page_main))
        self.assertTrue(task.ui_page_appear(page_town))
        self.assertIs(task.ui_get_current_page(), page_town)
        task.device.click.assert_not_called()

    def test_bottom_menu_alone_is_not_a_courtyard_marker(self):
        task = self.task()
        path = Path(__file__).parent / 'fixtures/courtyard/expanded_menu.png'
        task.device = SimpleNamespace(image=cv2.imdecode(
            np.frombuffer(path.read_bytes(), np.uint8), 1)[:, :, ::-1].copy())
        task.interval_timer = {}
        self.assertFalse(task.ui_page_appear(page_main))


class DemonEncounterSelectionTest(unittest.TestCase):
    def image_with(self, *rules):
        image = np.zeros((720, 1280, 3), dtype=np.uint8)
        for rule in rules:
            template = rule.image
            x, y = rule.roi_front[:2]
            h, w = template.shape[:2]
            image[y:y+h, x:x+w] = template
        return image

    def task(self, stage='selection', stuck=False):
        task = ScriptTask.__new__(ScriptTask)
        path = Path(__file__).parent / 'fixtures/demon_encounter/selection.png'
        selection = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), 1)[:, :, ::-1].copy()
        real_world = self.image_with(page_demon_encounter.check_button)
        town = self.image_with(page_town.check_button, task.I_TOWN_GOTO_DEMON_ENCOUNTER)
        state = {'stage': stage, 'now': 1000}
        task.interval_timer = {}
        task.device = SimpleNamespace(image=selection, click=Mock())

        def screenshot():
            state['now'] += 0.5
            task.device.image = {'selection': selection, 'real': real_world, 'town': town}[state['stage']]

        def click(*args, **kwargs):
            if kwargs['control_name'] == 'I_TOWN_GOTO_DEMON_ENCOUNTER':
                state['stage'] = 'selection'
            elif kwargs['control_name'] == 'I_DEMON_ENCOUNTER_REAL_WORLD' and not stuck:
                state['stage'] = 'real'
            else:
                self.assertEqual(kwargs['control_name'], 'I_DEMON_ENCOUNTER_REAL_WORLD')

        task.device.click.side_effect = click
        task.screenshot = Mock(side_effect=screenshot)
        task.try_close_unknown_page = Mock(side_effect=AssertionError('must not back out of selection'))
        return task, state, patch('module.base.timer.time.time', side_effect=lambda: state['now'])

    def test_attached_frame_is_selection_not_lantern_page_or_courtyard(self):
        task, _, clock = self.task()
        with clock:
            self.assertFalse(task.ui_page_appear(page_main))
            self.assertFalse(task.ui_page_appear(page_demon_encounter))
            self.assertIs(task.ui_get_current_page(), page_demon_encounter_selection)
        task.device.click.assert_not_called()

    def test_starting_on_selection_clicks_real_world_once_then_confirms_old_page(self):
        task, _, clock = self.task()
        with clock:
            self.assertTrue(task.ui_goto_page(page_demon_encounter))
        self.assertIs(task.ui_current, page_demon_encounter)
        calls = task.device.click.call_args_list
        self.assertEqual([c.kwargs['control_name'] for c in calls], ['I_DEMON_ENCOUNTER_REAL_WORLD'])
        self.assertTrue(991 <= calls[0].kwargs['x'] <= 1101)
        self.assertTrue(488 <= calls[0].kwargs['y'] <= 518)

    def test_real_town_navigation_handles_intermediate_selection_without_backtracking(self):
        task, _, clock = self.task(stage='town')
        with clock, patch('tasks.GameUi.game_ui.sleep'):
            self.assertTrue(task.ui_goto_page(page_demon_encounter))
        self.assertEqual([c.kwargs['control_name'] for c in task.device.click.call_args_list],
                         ['I_TOWN_GOTO_DEMON_ENCOUNTER', 'I_DEMON_ENCOUNTER_REAL_WORLD'])

    def test_unconfirmed_entry_has_fixed_timeout_and_never_reclicks_or_backs_out(self):
        for stage in ('selection', 'town'):
            with self.subTest(stage=stage):
                task, state, clock = self.task(stage=stage, stuck=True)
                with clock, patch('tasks.GameUi.game_ui.sleep'), self.assertRaisesRegex(GameStuckError, '15秒'):
                    task.ui_goto_page(page_demon_encounter)
                names = [c.kwargs['control_name'] for c in task.device.click.call_args_list]
                self.assertEqual(names.count('I_DEMON_ENCOUNTER_REAL_WORLD'), 1)
                self.assertNotIn('I_BACK_YELLOW', names)
                self.assertLess(state['now'], 1030)

    def test_old_direct_real_world_page_remains_supported_without_extra_clicks(self):
        task, _, clock = self.task(stage='real')
        with clock:
            self.assertTrue(task.ui_goto_page(page_demon_encounter))
        task.device.click.assert_not_called()

    def test_town_direct_to_old_page_needs_no_selection_click(self):
        task, state, clock = self.task(stage='town')
        task.device.click.side_effect = lambda *args, **kwargs: state.update(stage='real')
        with clock, patch('tasks.GameUi.game_ui.sleep'):
            self.assertTrue(task.ui_goto_page(page_demon_encounter))
        self.assertEqual([c.kwargs['control_name'] for c in task.device.click.call_args_list],
                         ['I_TOWN_GOTO_DEMON_ENCOUNTER'])

    def test_delayed_transition_does_not_repeat_entry_click(self):
        task, state, clock = self.task(stuck=True)
        original_screenshot = task.screenshot.side_effect
        def screenshot():
            if task.device.click.call_count and state['now'] >= 1004:
                state['stage'] = 'real'
            original_screenshot()
        task.screenshot.side_effect = screenshot
        with clock:
            self.assertTrue(task.ui_goto_page(page_demon_encounter))
        task.device.click.assert_called_once()


if __name__ == '__main__':
    unittest.main()
