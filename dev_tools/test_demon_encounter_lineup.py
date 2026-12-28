"""逢魔阵容用局部素材、合成高亮和虚拟时钟回放，不连接设备。"""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from module.exception import GameStuckError, TaskEnd
from tasks.DemonEncounter.config import DemonEncounter
from tasks.DemonEncounter.script_task import ScriptTask


def paste(frame, icon):
    image = icon.image
    x, y, w, h = icon.roi_front
    frame[y:y+h, x:x+w] = image


class BossLineupTest(unittest.TestCase):
    def setUp(self):
        task = self.task = ScriptTask.__new__(ScriptTask)
        task.config = None
        task.device = SimpleNamespace()
        self.now = 0
        self.clicks = []
        self.locked = np.zeros((720, 1280, 3), np.uint8)
        paste(self.locked, task.I_BOSS_GATHER)
        self.open = self.locked.copy()
        paste(self.open, task.I_LINEUP_UNLOCKED)
        paste(self.locked, task.I_LINEUP_LOCKED)
        self.ready = np.zeros_like(self.locked)
        paste(self.ready, task.I_PREPARE_HIGHLIGHT_1)
        paste(self.ready, task.I_PRESET)
        self.started = np.zeros_like(self.locked)
        task.device.detect_record = {'BATTLE_STATUS_S'}
        task.boss_preset = ('逢魔', '歌姬')
        task._soul_rows = lambda rule, image: (
            [('逢魔', (70, 570, 40, 22))] if rule is task.O_LINEUP_GROUP else
            [('歌姬', (260, 485, 46, 22)), ('歌姬二', (260, 605, 60, 22))])
        task.swipe = Mock()

    def panel(self, group, team, deploy=True, offset=0):
        task = self.task
        frame = np.zeros_like(self.locked)
        for i in range(8):
            y = 238 + 63*i - offset
            frame[max(y, 234):min(y+56, 697), 35:157] = (248, 211, 150) if group == i+1 else (222, 208, 189)
        for i, icon in enumerate(task.LINEUP_NUMBERS):
            y = 256 + 120*i
            frame[y-13:y+13, 226:249] = icon.image
            if team == i+1:
                for x in (190, 665):
                    frame[y-23:y+94, x:x+4] = (80, 24, 220)
                frame[y+94:y+96, 190:669] = (80, 24, 220)
        paste(frame, task.I_LINEUP_PANEL)
        if deploy:
            paste(frame, task.I_PRESET_ENSURE)
        return frame

    def replay(self, *frames):
        def shot():
            self.now += 0.3
            self.task.device.image = frames[min(len(self.clicks), len(frames)-1)]

        self.task.screenshot = shot
        self.task.click = lambda button: self.clicks.append(button.name)
        with patch('tasks.base_task_parent.monotonic', side_effect=lambda: self.now):
            self.task.unlock_boss_lineup()
            # 集结自然结束，无需点击右下角阵容入口。
            frames = frames[:len(self.clicks)] + frames[len(self.clicks)+1:]
            self.task.prepare_boss_lineup()
            self.task.ready_boss()

    def test_unlock_then_prepare_from_bottom_left(self):
        self.replay(self.locked, self.open, self.ready, self.panel(1, 1, False), self.panel(6, 1),
                    self.panel(6, 3), self.ready, self.started)
        self.assertEqual(self.clicks, ['I_LINEUP_LOCKED', 'I_PRESET', 'LINEUP_GROUP',
                                       'LINEUP_TEAM', 'I_PRESET_ENSURE', 'I_PREPARE_HIGHLIGHT_1'])

    def test_daily_preset_shared_by_normal_and_extreme(self):
        task = self.task
        encounter = DemonEncounter(
            switch_soul={'enable': True, 'switch_group_team': '6,1'},
            best_demon_soul_config={'enable': True, 'best_demon_shinkirou': '旧,极'})
        task.config = SimpleNamespace(demon_encounter=encounter)
        for name in ('check_time', 'ui_goto_page', 'run_switch_soul',
                     'execute_lantern', 'execute_boss', 'run_switch_soul_by_name', 'set_next_run'):
            setattr(task, name, Mock(return_value=True))
        with patch('tasks.DemonEncounter.script_task.datetime') as clock:
            clock.now.return_value.weekday.return_value = 1
            with self.assertRaises(TaskEnd):
                task.run()
            self.assertIsNone(task.boss_preset)
            task.run_switch_soul.assert_not_called()
            encounter.demon_soul_config.enable = True
            encounter.demon_soul_config.demon_shinkirou = '逢魔,通用'
            for extreme in (False, True):
                encounter.best_demon_boss_config.best_demon_shinkirou_select = extreme
                with self.assertRaises(TaskEnd):
                    task.run()
                self.assertIs(task.sel_boss, task.I_DE_BOSS_BEST if extreme else task.I_DE_BOSS)
                task.run_switch_soul.assert_not_called()
                self.assertEqual(task.boss_preset, ('逢魔', '通用'))
                task.run_switch_soul_by_name.assert_called_with('逢魔', '通用')

    def test_six_member_default_has_deploy_but_is_not_the_target(self):
        self.replay(self.open, self.ready, self.panel(1, 1), self.panel(6, 1),
                    self.panel(6, 3), self.ready, self.started)
        self.assertEqual(self.clicks, ['I_PRESET', 'LINEUP_GROUP', 'LINEUP_TEAM',
                                       'I_PRESET_ENSURE', 'I_PREPARE_HIGHLIGHT_1'])

    def test_incompatible_target_never_falls_back_to_first_team(self):
        with self.assertRaises(GameStuckError):
            self.replay(self.open, self.ready, self.panel(6, 1), self.panel(6, 3, False))
        self.assertEqual(self.clicks, ['I_PRESET', 'LINEUP_TEAM'])

    def test_no_preset_still_unlocks_and_clicks_prepare(self):
        self.task.boss_preset = None
        self.replay(self.locked, self.open, self.ready, self.started)
        self.assertEqual(self.clicks, ['I_LINEUP_LOCKED', 'I_PREPARE_HIGHLIGHT_1'])

    def test_wrong_group_after_selection_does_not_deploy(self):
        with self.assertRaises(GameStuckError):
            self.replay(self.open, self.ready, self.panel(6, 1), self.panel(1, 3))
        self.assertEqual(self.clicks, ['I_PRESET', 'LINEUP_TEAM'])

    def test_deploy_no_response_is_not_repeated_even_if_prepare_visible(self):
        panel = self.panel(6, 3)
        paste(panel, self.task.I_PREPARE_HIGHLIGHT_1)
        with self.assertRaises(GameStuckError):
            self.replay(self.open, self.ready, panel)
        self.assertEqual(self.clicks, ['I_PRESET', 'I_PRESET_ENSURE'])

    def test_unlock_never_toggles_twice(self):
        with self.assertRaises(GameStuckError):
            self.replay(self.locked)
        self.assertEqual(self.clicks, ['I_LINEUP_LOCKED'])

    def test_missing_lock_or_reward_never_clicks(self):
        for frame in (self.open.copy(), self.locked.copy()):
            frame[540:590, 790:842] = 0
            with self.assertRaises(GameStuckError):
                self.replay(frame)
        paste(self.open, self.task.I_UI_REWARD)
        with self.assertRaises(GameStuckError):
            self.replay(self.open)
        self.assertFalse(self.clicks)

    def test_partial_rows_and_adjacent_border(self):
        task = self.task
        task.device.image = self.panel(6, 3)
        self.assertNotIn(8, task._group_rows())
        self.assertTrue(task._team_active(496))
        self.assertFalse(task._team_active(616))
        task.device.image = self.panel(8, 4, offset=40)
        self.assertNotIn(1, task._group_rows())
        self.assertTrue(task._group_active(task._group_rows()[8]))


if __name__ == '__main__':
    unittest.main()
