"""公共战斗的点击区域与画面复核。使用仓库模板和虚拟时钟，不连接设备。"""
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

from module.atom.click import RuleClick
from tasks.Component.GeneralBattle.config_general_battle import GeneralBattleConfig
from tasks.Component.GeneralBattle.general_battle import GeneralBattle
from tasks.Orochi.assets import OrochiAssets


BATTLE_MODULE = 'tasks.Component.GeneralBattle.general_battle'
ASSETS = Path(__file__).resolve().parents[1] / 'tasks/Component/GeneralBattle'
BOTTOM = (606, 603, 325, 25)
IN_BATTLE = (255, 65, 100, 100)


def frame(rule, x, y):
    image = np.zeros((720, 1280, 3), dtype=np.uint8)
    height, width = rule.image.shape[:2]
    image[y:y + height, x:x + width] = rule.image
    return image


class BattleClickAreaTest(unittest.TestCase):
    def setUp(self):
        self.now = 100.
        clock = patch('module.base.timer.time', SimpleNamespace(time=lambda: self.now))
        clock.start()
        self.addCleanup(clock.stop)
        self.task = self.make_task()

    @staticmethod
    def make_task(cls=GeneralBattle):
        task = cls.__new__(cls)
        task.current_count = 1
        task.interval_timer = {}
        task.device = SimpleNamespace(click=Mock(), stuck_record_add=Mock(), click_record_clear=Mock())
        task.swipe = Mock()
        task.save_image = Mock()
        return task

    def assert_inside(self, point, roi):
        x, y, w, h = roi
        self.assertTrue(x <= point[0] < x + w and y <= point[1] < y + h, (point, roi))

    @staticmethod
    def visible(*names):
        def check(target, **kwargs):
            if isinstance(target, (tuple, list)):
                return any(check(item) for item in target)
            return target.name in names
        return check

    def test_source_and_runtime_areas_match_and_sampling_stays_inside(self):
        t = self.task
        for path, action, expected in (('finish_click.json', t.C_REWARD_BOTTOM, BOTTOM),
                                      ('gb/click.json', t.C_RANDOM_CLICK, IN_BATTLE)):
            with self.subTest(path=path):
                data = json.loads((ASSETS / path).read_text(encoding='utf-8'))
                item, = [row for row in data if row['itemName'] == action.name]
                for key, actual in [('roiFront', action.roi_front), ('roiBack', action.roi_back)]:
                    self.assertEqual(tuple(map(int, item[key].split(','))), expected)
                    self.assertEqual(actual, expected)
                points = {action.coord() for _ in range(60)}
                self.assertGreater(len(points), 1)
                for point in points:
                    self.assert_inside(point, expected)
        self.assertEqual(BOTTOM[1] + BOTTOM[3], 628)

    def test_real_win_skin_changes_between_detection_and_click(self):
        t = self.task
        t.I_WIN = deepcopy(t.I_WIN)
        t.I_REWARD = deepcopy(t.I_REWARD)
        original, skin = t.I_WIN.targets[:2]
        reward = frame(t.I_REWARD, 570, 491)
        pages = iter([frame(original, 311, 55), frame(skin, 550, 150), reward, reward, np.zeros_like(reward)])
        t.screenshot = lambda: setattr(t.device, 'image', next(pages))
        self.assertTrue(t.battle_wait(False))
        win, claim = t.device.click.call_args_list
        self.assertEqual(win.kwargs['control_name'], t.I_WIN.name)
        self.assert_inside(win.args, (550, 150, skin.image.shape[1], skin.image.shape[0]))
        self.assertEqual(claim.kwargs['control_name'], t.I_REWARD.name)
        self.assert_inside(claim.args, BOTTOM)

    def test_win_obscured_by_dialog_does_not_consume_the_next_attempt(self):
        t = self.task
        for overlay in ('I_UI_SURE', 'I_UI_REWARD', 'I_SOUL_FULL_ENSURE', 'I_ALREADY_IN_TEAM_POPUP'):
            t.appear = self.visible(t.I_WIN.name, overlay)
            self.assertFalse(t._click_battle_win(interval=0.8))
        t.device.click.assert_not_called()
        t.appear = self.visible(t.I_WIN.name)
        self.assertTrue(t._click_battle_win(interval=0.8))
        t.device.click.assert_called_once()

    def test_pet_rechecks_position_and_uses_only_the_matched_gift(self):
        t = self.task
        with patch.object(OrochiAssets, 'I_PET_PRESENT', deepcopy(OrochiAssets.I_PET_PRESENT)) as gift:
            t.device.image = frame(gift, 869, 180)
            t.save_image.side_effect = lambda **kw: setattr(t.device, 'image', frame(gift, 877, 188))
            self.assertTrue(t.check_pet_reward())
            t.save_image.assert_called_once_with(task_name='Pets', wait_time=1)
            t.device.click.assert_called_once()
            self.assertEqual(gift.roi_front[:2], [877, 188])
            self.assert_inside(t.device.click.call_args.args, gift.roi_front)
            self.assertEqual(t.device.click.call_args.kwargs['control_name'], gift.name)

    def test_pet_skipped_save_does_not_consume_click_interval_or_override_count(self):
        t = self.task
        with patch.object(OrochiAssets, 'I_PET_PRESENT', deepcopy(OrochiAssets.I_PET_PRESENT)) as gift:
            t.device.image = frame(gift, 873, 184)
            self.assertTrue(t.check_pet_reward())
            self.assertFalse(t.check_pet_reward())
            self.now += 2
            t.current_count = 2
            self.assertFalse(t.check_pet_reward())
            t.device.click.assert_called_once()

    def test_gift_disappears_or_is_covered_during_capture(self):
        for after in (set(), {'I_PET_PRESENT', 'I_UI_SURE'}, {'I_PET_PRESENT', 'I_ALREADY_IN_TEAM_POPUP'}):
            with self.subTest(after=after):
                t = self.make_task()
                t.appear = self.visible('I_PET_PRESENT')
                t.save_image.side_effect = lambda **kw: setattr(t, 'appear', self.visible(*after))
                self.assertFalse(t.check_pet_reward())
                t.device.click.assert_not_called()

    def test_default_reward_keeps_clear_of_both_sides_and_explicit_sides_still_work(self):
        t = self.task
        self.assertIs(t.get_random_reward_action(), t.C_REWARD_BOTTOM)
        self.assertIs(t.get_random_reward_action(t.C_REWARD_LEFT), t.C_REWARD_LEFT)
        self.assertIs(t.get_random_reward_action([t.C_REWARD_LEFT]), t.C_REWARD_LEFT)
        with patch(BATTLE_MODULE + '.random.choice', side_effect=lambda areas: areas[-1]) as choose:
            self.assertIs(t.get_random_reward_action([t.C_REWARD_LEFT, t.C_REWARD_RIGHT]), t.C_REWARD_RIGHT)
            choose.assert_called_once_with([t.C_REWARD_LEFT, t.C_REWARD_RIGHT])

    def test_clip_old_bottom_and_full_width_without_mutating_shared_actions(self):
        t = self.task
        for roi, expected in [((606, 603, 325, 87), BOTTOM), ((0, 620, 1280, 100), (0, 620, 1280, 8)),
                              ((1250, 627, 30, 90), (1250, 627, 30, 1))]:
            with self.subTest(roi=roi):
                original = RuleClick(roi, roi, 'custom', profile='More', functional=False)
                safe = t.get_random_reward_action(original)
                self.assertEqual((safe.roi_front, safe.roi_back), (expected, expected))
                self.assertEqual((original.roi_front, original.roi_back), (roi, roi))
                self.assertEqual((safe.name, safe.profile, safe.functional), ('custom', 'More', False))
                for _ in range(10):
                    self.assert_inside(safe.coord(), expected)

    def test_unusable_areas_are_removed_before_sampling(self):
        t = self.task
        for roi in ((0, 628, 1280, 92), (1279, 719, 1, 1), (60, 45, 0, 10), (-1, 0, 10, 10),
                    (0, 0, 1281, 10), (0, 0, 12, -1), (2, 0, None, 8)):
            with self.subTest(roi=roi):
                bad = RuleClick(roi, roi, 'bad')
                self.assertIs(t.get_random_reward_action(bad), t.C_REWARD_BOTTOM)
                self.assertIs(t.get_random_reward_action([bad, t.C_REWARD_RIGHT]), t.C_REWARD_RIGHT)
        self.assertIs(t.get_random_reward_action([]), t.C_REWARD_BOTTOM)
        self.assertIs(t.get_random_reward_action(object()), t.C_REWARD_BOTTOM)

    def test_clipped_marked_burst_keeps_switch_and_stops_on_missing_marker(self):
        t = self.task
        area = (10, 620, 100, 80)
        original = RuleClick(area, area, name='SETTLEMENT_RANDOM_CLICK')
        original.burst_count = 3
        original.burst_interval = (0.12, 0.16)
        safe = t.get_random_reward_action(original)
        settings = SimpleNamespace(settlement_burst_enable=False)
        t.config = SimpleNamespace(script=SimpleNamespace(anti_ban=settings))
        t.screenshot = Mock()
        t._settlement_markers = Mock(return_value=[t.I_REWARD])
        t.appear = Mock(side_effect=[True, False])
        t.click(safe)
        t.device.click.assert_called_once()
        t._settlement_markers.assert_not_called()
        settings.settlement_burst_enable = True
        t.device.click.reset_mock()
        with patch('tasks.base_task_parent.sleep') as sleep:
            t.click(safe)
        self.assertEqual(t.screenshot.call_count, 2)
        self.assertEqual(t.device.click.call_count, 2)
        for args in sleep.call_args_list:
            self.assertTrue(0.12 <= args.args[0] <= 0.16)
        for event in t.device.click.call_args_list:
            self.assert_inside((event.kwargs['x'], event.kwargs['y']), (10, 620, 100, 8))
        self.assertEqual(original.roi_front, area)

    def test_random_action_requires_active_unobstructed_battle_even_when_draw_hits(self):
        t = self.task
        with patch(BATTLE_MODULE + '.random.randint', return_value=0):
            for marker in ('I_WIN', 'I_FALSE', 'I_DE_WIN', 'I_UI_SURE', 'I_UI_REWARD', 'I_SOUL_FULL_ENSURE',
                           'I_ALREADY_IN_TEAM_POPUP', 'I_REWARD', 'I_REWARD_GOLD', 'I_REWARD_STATISTICS',
                           'I_GREED_GHOST', 'I_TAP_CONTINUE', 'I_SETTLEMENT_SOUL_BUFF', 'I_PET_PRESENT',
                           'I_PREPARE_DARK', t.I_PREPARE_HIGHLIGHT.name):
                with self.subTest(marker=marker):
                    t.appear = self.visible('I_IN_BATTLE_AUTO', marker)
                    t.random_click_swipt()
                    t.device.click.assert_not_called()
            t.appear = self.visible()
            t.random_click_swipt()
        t.device.click.assert_not_called()
        t.device.stuck_record_add.assert_not_called()
        t.swipe.assert_not_called()

    def test_random_click_obeys_twenty_second_interval_and_only_restores_timer_after_input(self):
        t = self.task
        with patch(BATTLE_MODULE + '.random.randint', return_value=3) as draw:
            for marker, delta in [('I_IN_BATTLE_AUTO', 0), ('I_BATTLE_INFO', 19.9), ('I_IN_BATTLE_FIRE', 0.2)]:
                t.appear = self.visible(marker)
                self.now += delta
                t.random_click_swipt()
            self.assertEqual(draw.call_count, 3)
            draw.assert_called_with(0, 500)
        self.assertEqual(t.device.click.call_count, 2)
        for event in t.device.click.call_args_list:
            self.assert_inside((event.kwargs['x'], event.kwargs['y']), IN_BATTLE)
        t.swipe.assert_not_called()
        self.assertEqual(t.device.stuck_record_add.call_count, 2)
        t.device.stuck_record_add.assert_called_with('BATTLE_STATUS_S')

    def test_random_miss_keeps_wait_and_skips_extra_matching(self):
        self.assertFalse(GeneralBattleConfig().random_click_swipt_enable)
        t = self.task
        t.appear = Mock()
        with patch(BATTLE_MODULE + '.random.randint', return_value=4), patch(BATTLE_MODULE + '.time.sleep') as sleep:
            t.random_click_swipt()
        sleep.assert_called_once_with(0.4)
        t.appear.assert_not_called()
        t.device.click.assert_not_called()
        t.swipe.assert_not_called()

    def test_isolated_inherited_behavior_does_not_change_shared_rules(self):
        cls = type('IsolatedBattle', (GeneralBattle,), {'__module__': 'tasks.MetaDemon.script_task'})
        isolated = self.make_task(cls)
        with patch(BATTLE_MODULE + '.random.choice', side_effect=lambda choices: choices[0]):
            self.assertIs(isolated.get_random_win_action(), isolated.C_WIN_1)
            self.assertEqual(isolated.get_random_reward_action().roi_front, (606, 603, 325, 87))
        isolated.click = Mock()
        with patch(BATTLE_MODULE + '.random.randint', side_effect=[0, 0, 0, 1, 0, 2]):
            for _ in range(3):
                isolated.random_click_swipt()
        self.assertEqual(isolated.click.call_args.args[0].roi_front, (104, 79, 1050, 507))
        self.assertEqual(isolated.swipe.call_count, 2)
        self.assertIsNone(self.task.get_random_win_action())
        self.assertEqual(self.task.get_random_reward_action().roi_front, BOTTOM)
        self.assertEqual(self.task.C_RANDOM_CLICK.roi_front, IN_BATTLE)
