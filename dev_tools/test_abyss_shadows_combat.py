"""用现有狭间素材离线回放战报选怪、寻路和发起挑战。"""
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

import cv2
import numpy as np

from module.exception import GameStuckError
from tasks.AbyssShadows.config import AbyssShadows
from tasks.AbyssShadows.script_task import CilckArea, EmemyType, ScriptTask
from tasks.Component.SwitchSoul.switch_soul import SwitchSoul


class AbyssShadowsCombatTest(unittest.TestCase):
    def setUp(self):
        task = self.task = object.__new__(ScriptTask)
        task.config = SimpleNamespace(abyss_shadows=AbyssShadows())
        task.interval_timer = {}
        task.battle_fight = Mock()
        self.now = 100
        for clock in (
            patch.multiple('tasks.AbyssShadows.script_task', monotonic=lambda: self.now, sleep=self.advance),
            patch('module.base.timer.time', SimpleNamespace(time=lambda: self.now)),
        ):
            clock.start()
            self.addCleanup(clock.stop)

        # 模板匹配会更新点击区域，测试使用副本。
        for name in ('I_ABYSS_NAVIGATION', 'I_ABYSS_SHIKI', 'I_ABYSS_MAP', 'I_ABYSS_MAP_EXIT', 'I_BACK_RED',
                     'I_ABYSS_GOTO_ENEMY', 'I_ABYSS_FIRE', 'I_UI_SURE', 'I_PREPARE_HIGHLIGHT'):
            setattr(task, name, deepcopy(getattr(task, name)))
        field = (task.I_ABYSS_NAVIGATION, task.I_ABYSS_SHIKI)
        close = deepcopy(task.I_BACK_RED)
        close.roi_front[:2] = [1003, 93]
        self.frames = {
            'field': self.frame(*field),
            'map': self.frame(*field, task.I_ABYSS_MAP, task.I_ABYSS_MAP_EXIT),
            'loading': self.frame(*field, task.I_ABYSS_MAP, task.I_ABYSS_MAP_EXIT, close),
            'overlay': self.frame(*field, task.I_ABYSS_MAP_EXIT, close, task.I_ABYSS_GOTO_ENEMY),
            'detail': self.frame(*field, task.I_ABYSS_MAP_EXIT, task.I_ABYSS_GOTO_ENEMY),
            'challenge': self.frame(*field, task.I_ABYSS_FIRE),
            'confirm': self.frame(task.I_UI_SURE),
            'prepare': self.frame(task.I_PREPARE_HIGHLIGHT.targets[0]),
            'unknown': self.frame(),
        }

    @staticmethod
    def frame(*rules):
        image = np.zeros((720, 1280, 3), dtype=np.uint8)
        for rule in rules:
            x, y = rule.roi_front[:2]
            h, w = rule.image.shape[:2]
            image[y:y + h, x:x + w] = rule.image
        return image

    def advance(self, seconds):
        self.now += seconds

    def replay(self, start, *steps):
        """每次合法点击后播放对应帧序列，末帧保持到下次点击。"""
        self.times = []
        pages = [start]
        deadline = self.now + 60

        def click(x, y, *, control_name):
            self.assertLess(len(self.times), len(steps), f'额外点击 {control_name}')
            expected, *after = steps[len(self.times)]
            self.assertEqual(control_name, expected.name)
            self.times.append(self.now)
            pages[:] = after

        def screenshot():
            self.advance(0.25)
            self.assertLess(self.now, deadline, '未在限时内退出')
            key = pages.pop(0) if len(pages) > 1 else pages[0]
            self.task.device.image = self.frames[key].copy()
            return self.task.device.image

        self.task.device = SimpleNamespace(click=click)
        self.task.screenshot = screenshot

    def test_opening_report_never_clicks_through_a_dialog(self):
        task = self.task
        for marker in (task.I_UI_CONFIRM, task.I_CANCEL):
            with self.subTest(marker=marker.name):
                self.frames['blocked'] = self.frame(task.I_ABYSS_NAVIGATION, task.I_ABYSS_SHIKI, marker)
                self.replay('blocked')
                with self.assertRaisesRegex(GameStuckError, '打开战报'):
                    task._open_battle_report(self.now + 3)
                self.assertFalse(self.times)

    def test_map_must_settle_before_selecting_a_fixed_enemy_area(self):
        task = self.task
        self.replay('field',
                    (task.I_ABYSS_NAVIGATION, 'map', 'unknown', 'map'),
                    (CilckArea.BOSS, 'challenge'), (task.I_ABYSS_FIRE, 'prepare'))
        self.assertTrue(task.click_emeny_area(CilckArea.BOSS))
        self.assertGreaterEqual(self.times[1] - self.times[0], 1)

    def test_no_enemy_input_through_overlay_or_transient_challenge(self):
        task = self.task
        self.frames['blocked_detail'] = self.frame(task.I_ABYSS_GOTO_ENEMY, task.I_UI_CONFIRM)
        self.frames['blocked_fire'] = self.frame(task.I_ABYSS_FIRE, task.I_CANCEL)
        self.replay('map',
                    (CilckArea.BOSS, 'challenge', 'blocked_detail', 'detail'),
                    (task.I_ABYSS_GOTO_ENEMY, 'challenge', 'blocked_fire', 'challenge'),
                    (task.I_ABYSS_FIRE, 'prepare'))
        self.assertTrue(task.click_emeny_area(CilckArea.BOSS))
        self.assertEqual(len(self.times), 3)
        self.assertGreaterEqual(self.times[1] - self.times[0], 1)
        self.assertGreaterEqual(self.times[2] - self.times[1], 1)

    def test_persistent_overlay_cannot_authorize_challenge_or_mark_defeated(self):
        task = self.task
        self.frames['blocked'] = self.frame(task.I_ABYSS_MAP, task.I_ABYSS_FIRE, task.I_UI_CONFIRM)
        self.replay('map', (CilckArea.BOSS, 'blocked'))
        with self.assertRaises(GameStuckError):
            task.click_emeny_area(CilckArea.BOSS)
        self.assertEqual(len(self.times), 1)
        self.assertFalse(task.killed_targets)
        self.assertEqual(self.now, 115)

    def test_second_selection_opens_detail_then_walks_to_challenge(self):
        task = self.task
        target = CilckArea.ELITE_3
        self.replay('field',
                    (task.I_ABYSS_NAVIGATION, 'field', 'map'),
                    (target, 'map'),
                    (target, 'map', 'map', 'detail'),
                    (task.I_ABYSS_GOTO_ENEMY, 'detail', 'map', 'unknown', 'challenge'),
                    (task.I_ABYSS_FIRE, 'challenge', 'unknown', 'prepare'))
        self.assertTrue(task.click_emeny_area(target))
        self.assertEqual(len(self.times), 5)
        self.assertGreaterEqual(self.times[2] - self.times[1], 1.5)
        self.assertTrue(task.appear(task.I_PREPARE_HIGHLIGHT))

    def test_delayed_prompts_after_departure_and_challenge(self):
        task = self.task
        self.replay('map',
                    (CilckArea.BOSS, 'detail'),
                    (task.I_ABYSS_GOTO_ENEMY, 'unknown', 'confirm'),
                    (task.I_UI_SURE, 'unknown', 'challenge'),
                    (task.I_ABYSS_FIRE, 'unknown', 'confirm'),
                    (task.I_UI_SURE, 'unknown', 'prepare'))
        self.assertTrue(task.click_emeny_area(CilckArea.BOSS))
        self.assertEqual(len(self.times), 5)
        self.assertTrue(task.appear(task.I_PREPARE_HIGHLIGHT))

    def test_defeated_general_stays_on_report_and_selects_next_in_order(self):
        task = self.task
        task.config.abyss_shadows.abyss_shadows_boss_type.sequential_mode = True
        self.replay('map',
                    (CilckArea.GENERAL_2, 'map'),
                    (CilckArea.GENERAL_2, 'map'),
                    (CilckArea.GENERAL_1, 'detail'),
                    (task.I_ABYSS_GOTO_ENEMY, 'challenge'),
                    (task.I_ABYSS_FIRE, 'prepare'))
        task.find_enemy(EmemyType.GENERAL)
        self.assertGreaterEqual(self.times[1] - self.times[0], 1.5)
        self.assertGreaterEqual(self.times[2] - self.times[1], 1.5)
        self.assertIn(CilckArea.GENERAL_2, task.killed_targets)
        task.battle_fight.assert_called_once_with('general')
        self.assertEqual(task.general_fight_count, 1)

    def test_interrupted_report_cannot_prove_defeat(self):
        task = self.task
        target = CilckArea.ELITE_3
        self.replay('map',
                    (target, 'map'),
                    (target, 'map', 'map', 'map', 'map', 'unknown', 'map', 'map', 'detail'),
                    (task.I_ABYSS_GOTO_ENEMY, 'challenge'),
                    (task.I_ABYSS_FIRE, 'prepare'))
        self.assertTrue(task.click_emeny_area(target))
        self.assertEqual(len(self.times), 4)

    def test_detail_close_appears_before_button_with_report_still_visible(self):
        task = self.task
        self.replay('map',
                    (CilckArea.ELITE_3, *(['loading'] * 10), 'overlay'),
                    (task.I_ABYSS_GOTO_ENEMY, 'challenge'),
                    (task.I_ABYSS_FIRE, 'prepare'))
        self.assertTrue(task.click_emeny_area(CilckArea.ELITE_3))
        self.assertEqual(len(self.times), 3)

    def test_defeated_boss_does_not_close_report(self):
        task = self.task
        self.replay('map', (CilckArea.BOSS, 'map'), (CilckArea.BOSS, 'map'))
        task.find_enemy(EmemyType.BOSS)
        self.assertEqual(len(self.times), 2)
        self.assertGreaterEqual(self.now - self.times[1], 1.5)
        self.assertIn(CilckArea.BOSS, task.killed_targets)
        task.battle_fight.assert_not_called()

    def test_repeat_mode_reopens_report_after_battle_and_stops_at_two(self):
        task = self.task
        task.config.abyss_shadows.abyss_shadows_boss_type.sequential_mode = False
        self.replay('map',
                    (CilckArea.BOSS, 'challenge'),
                    (task.I_ABYSS_FIRE, 'prepare', 'field'),
                    (task.I_ABYSS_NAVIGATION, 'map'),
                    (CilckArea.BOSS, 'detail'),
                    (task.I_ABYSS_GOTO_ENEMY, 'challenge'),
                    (task.I_ABYSS_FIRE, 'prepare'))
        task.find_enemy(EmemyType.BOSS)
        self.assertEqual(task.boss_fight_count, 2)
        self.assertEqual(task.battle_fight.call_count, 2)
        self.assertEqual(len(self.times), 6)

    def test_unconfirmed_pages_never_count_as_defeated(self):
        task = self.task
        target = CilckArea.ELITE_1
        for stage, steps in (
            ('打开战报', [(task.I_ABYSS_NAVIGATION, 'field')]),
            ('选怪', [(target, 'map', 'unknown')]),
            ('第二次选怪', [(target, 'map'), (target, 'map', 'unknown')]),
            ('寻路', [(target, 'detail'), (task.I_ABYSS_GOTO_ENEMY, 'map')]),
            ('挑战', [(target, 'detail'), (task.I_ABYSS_GOTO_ENEMY, 'challenge'),
                      (task.I_ABYSS_FIRE, 'unknown')]),
        ):
            with self.subTest(stage=stage):
                task.killed_targets.clear()
                task.interval_timer.clear()
                self.replay('field' if stage == '打开战报' else 'map', *steps)
                with self.assertRaises(GameStuckError):
                    task.find_enemy(EmemyType.ELITE)
                self.assertEqual(len(self.times), len(steps))
                self.assertFalse(task.killed_targets)
                task.battle_fight.assert_not_called()
                self.assertEqual(task.elite_fight_count, 0)

    def setup_switch(self):
        task = self.task
        task.config.config_name = '离线_测试'
        task.config.switch_account_config = SimpleNamespace(config=SimpleNamespace(enable=True, enable_save_image=False))
        cfg = task.config.abyss_shadows.general_switch_soul_config
        cfg.enable = True
        cfg.switch_group_team = '3,4'
        task.click_preset = Mock()
        task.switch_souls = Mock()
        cache = patch.object(SwitchSoul, '_current_switch_soul', '3,3')
        cache.start()
        self.addCleanup(cache.stop)
        for name in ('I_CHECK_RECORDS', 'I_RECORD_SOUL_BACK'):
            setattr(task, name, deepcopy(getattr(task, name)))
        self.frames['records'] = self.frame(task.I_CHECK_RECORDS, task.I_RECORD_SOUL_BACK)

    def test_switch_closes_each_layer_once_and_waits_for_records(self):
        self.setup_switch()
        task = self.task
        original_roi = task.I_BACK_RED.roi_back
        self.replay('overlay',
                    (task.I_BACK_RED, 'overlay', 'map'),
                    (task.I_ABYSS_MAP_EXIT, 'map', 'unknown', 'field'),
                    (task.I_ABYSS_SHIKI, 'field', 'records'),
                    (task.I_RECORD_SOUL_BACK, 'field'))
        task.switch_enemy_soul(EmemyType.GENERAL)
        task.switch_enemy_soul(EmemyType.GENERAL)
        self.assertEqual(len(self.times), 4)
        self.assertEqual(task.I_BACK_RED.roi_back, original_roi)
        task.click_preset.assert_called_once()
        task.switch_souls.assert_called_once_with((3, 4))
        self.assertEqual(SwitchSoul._current_switch_soul, '3,4')

    def test_switch_never_clicks_through_unconfirmed_layers(self):
        self.setup_switch()
        task = self.task
        for page, steps in (
            ('detail', []),  # 只有底层红叉
            ('loading', []),  # 两个红叉都在，前往尚未加载
            ('overlay', [(task.I_BACK_RED, 'overlay')]),
            ('map', [(task.I_ABYSS_MAP_EXIT, 'map')]),
            ('field', [(task.I_ABYSS_SHIKI, 'field')] * 3),
        ):
            with self.subTest(page=page):
                self.replay(page, *steps)
                with self.assertRaises(GameStuckError):
                    task.switch_enemy_soul(EmemyType.GENERAL)
                self.assertEqual(len(self.times), len(steps))
        task.ui_goto_page = Mock(return_value=False)
        with self.assertRaises(GameStuckError):
            task.switch_enemy_soul(EmemyType.GENERAL, in_abyss=False)
        task.click_preset.assert_not_called()
        task.switch_souls.assert_not_called()
        self.assertEqual(SwitchSoul._current_switch_soul, '3,3')

    def test_field_must_settle_and_a_lost_records_click_can_recover(self):
        self.setup_switch()
        task = self.task
        self.replay('map',
                    (task.I_ABYSS_MAP_EXIT, 'field', 'unknown', 'field'),
                    (task.I_ABYSS_SHIKI, 'field', 'field', 'confirm', 'field'),
                    (task.I_ABYSS_SHIKI, 'records'),
                    (task.I_RECORD_SOUL_BACK, 'field'))
        task.switch_enemy_soul(EmemyType.GENERAL)
        self.assertEqual(len(self.times), 4)
        self.assertGreaterEqual(self.times[1] - self.times[0], 1.25)
        self.assertGreaterEqual(self.times[2] - self.times[1], 3)
        task.switch_souls.assert_called_once_with((3, 4))
        self.assertEqual(SwitchSoul._current_switch_soul, '3,4')

    def test_no_records_retry_through_loading_or_unrelated_panels(self):
        self.setup_switch()
        task = self.task
        for after in ('map', 'loading', 'unknown', 'confirm', 'detail', 'challenge'):
            with self.subTest(after=after):
                start = self.now
                self.replay('field', (task.I_ABYSS_SHIKI, 'field', after))
                with self.assertRaisesRegex(GameStuckError, '换魂前进入式神录'):
                    task.switch_enemy_soul(EmemyType.GENERAL)
                self.assertEqual(self.now - start, 15)
                self.assertEqual(len(self.times), 1)
        task.click_preset.assert_not_called()
        task.switch_souls.assert_not_called()

    def test_stuck_field_retries_have_one_deadline(self):
        self.setup_switch()
        task = self.task
        start = self.now
        self.replay('field', *[(task.I_ABYSS_SHIKI, 'field')] * 3)
        with self.assertRaisesRegex(GameStuckError, '换魂前进入式神录'):
            task.switch_enemy_soul(EmemyType.GENERAL)
        self.assertEqual(self.now - start, 15)
        self.assertEqual(len(self.times), 3)
        self.assertGreaterEqual(self.times[0] - start, 0.5)
        for a, b in zip(self.times, self.times[1:]):
            self.assertGreaterEqual(b - a, 2)
        self.assertEqual(SwitchSoul._current_switch_soul, '3,3')

    def test_unconfirmed_return_does_not_cache_preset(self):
        self.setup_switch()
        task = self.task
        self.replay('records', (task.I_RECORD_SOUL_BACK, 'unknown'))
        with self.assertRaises(GameStuckError):
            task.switch_enemy_soul(EmemyType.GENERAL)
        task.switch_souls.assert_called_once_with((3, 4))
        self.assertIsNone(task._abyss_soul_preset)
        self.assertEqual(SwitchSoul._current_switch_soul, '-')

    def test_single_records_frame_must_not_start_equipping(self):
        self.setup_switch()
        task = self.task
        self.replay('field', (task.I_ABYSS_SHIKI, 'records', 'unknown'))
        with self.assertRaisesRegex(GameStuckError, '换魂前进入式神录'):
            task.switch_enemy_soul(EmemyType.GENERAL)
        task.click_preset.assert_not_called()
        task.switch_souls.assert_not_called()

    def test_single_field_frame_must_not_cache_equipment(self):
        self.setup_switch()
        task = self.task
        self.replay('records', (task.I_RECORD_SOUL_BACK, 'field', 'unknown'))
        with self.assertRaisesRegex(GameStuckError, '换魂后返回暗域'):
            task.switch_enemy_soul(EmemyType.GENERAL)
        self.assertEqual(SwitchSoul._current_switch_soul, '-')
        self.assertIsNone(task._abyss_soul_preset)

    def test_slow_return_does_not_double_click_and_traces_first_report(self):
        self.setup_switch()
        task = self.task
        task.config.switch_account_config.config.enable_save_image = True
        self.replay('records', (task.I_RECORD_SOUL_BACK, *(['records'] * 16), 'field'),
                    (task.I_ABYSS_NAVIGATION, 'unknown', 'map'))
        with TemporaryDirectory() as root, patch('tasks.AbyssShadows.script_task.log_path', root):
            task._leave_abyss_records()
            task._open_battle_report(self.now + 15)
            folder = Path(root) / '狭间暗域' / '离线_测试' / '换魂返回'
            for stage in ('返回第1次点击帧', '返回后观察', '已回暗域', '战报点击帧', '战报点击后观察', '已打开战报'):
                file = next(folder.glob(f'*_{stage}.jpg'))
                image = cv2.imdecode(np.frombuffer(file.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
                self.assertEqual(image.shape, (720, 1280, 3))
            with patch.object(task, '_save_return_frame') as save:
                task._open_battle_report(self.now + 15)
                save.assert_not_called()
        self.assertEqual(len(self.times), 2)

    def test_loading_resets_return_retry_and_unknown_report_does_not_reenter(self):
        self.setup_switch()
        task = self.task
        self.replay('records', (task.I_RECORD_SOUL_BACK, *(['records'] * 12), 'unknown', 'records'),
                    (task.I_RECORD_SOUL_BACK, 'field'), (task.I_ABYSS_NAVIGATION, 'unknown'))
        task._leave_abyss_records()
        self.assertGreaterEqual(self.times[1] - self.times[0], 8.5)
        with self.assertRaisesRegex(GameStuckError, '打开战报超时'):
            task._open_battle_report(self.now + 15)
        self.assertEqual(len(self.times), 3)

    def test_stuck_records_return_is_bounded(self):
        self.setup_switch()
        task = self.task
        start = self.now
        steps = [(task.I_RECORD_SOUL_BACK, 'records')] * 3
        self.replay('records', *steps)
        with self.assertRaisesRegex(GameStuckError, '换魂后返回暗域'):
            task._leave_abyss_records()
        self.assertEqual(len(self.times), 3)
        for a, b in zip(self.times, self.times[1:]):
            self.assertEqual(b - a, 5.25)
        self.assertEqual(self.now - start, 15)
