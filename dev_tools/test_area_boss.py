"""地域鬼王数量与战斗场次分离的离线回归，不连接设备。"""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from module.exception import TaskEnd
from tasks.AreaBoss.config_boss import Boss
from tasks.AreaBoss.script_task import ScriptTask


class AreaBossCountTest(unittest.TestCase):
    def task(self, reward=False, number=3):
        task = object.__new__(ScriptTask)
        task.current_count = 0
        task.config = SimpleNamespace(area_boss=SimpleNamespace(
            scheduler=SimpleNamespace(execution_mode='手动执行'),
            boss=Boss(boss_reward=reward, boss_number=number),
            general_battle=SimpleNamespace(lock_team_enable=True),
            switch_soul=SimpleNamespace(enable=False, enable_switch_by_name=False)))
        for name in ('ui_goto_page', 'switch_to_famous', 'switch_to_collect',
                     'set_next_run', 'push_notify'):
            setattr(task, name, Mock())
        return task

    def run_task(self, task):
        with self.assertRaises(TaskEnd):
            task.run()

    def test_reward_with_two_battles_counts_as_one_boss(self):
        task = self.task(reward=True)

        def reward():
            task.current_count += 2  # 同一鬼王普通60级解锁后再打极地鬼
            return True

        def fight(*args, **kwargs):
            task.current_count += 1
            return True

        task.fight_reward_boss = Mock(side_effect=reward)
        task.boss_fight = Mock(side_effect=fight)
        self.run_task(task)
        self.assertEqual(task.boss_fight.call_count, 2)
        self.assertEqual(task.current_count, 4)
        task.push_notify.assert_not_called()

    def test_reward_also_in_popular_list_is_not_counted_twice(self):
        task = self.task(reward=True)
        task.fight_reward_boss = Mock(return_value=True)
        task.boss_fight = Mock(side_effect=[False, True, True])
        self.run_task(task)
        self.assertEqual(task.boss_fight.call_count, 3)
        task.push_notify.assert_not_called()

    def test_failed_battle_does_not_hide_shortfall(self):
        task = self.task()

        def fight(*args, **kwargs):
            task.current_count += 1
            return task.current_count != 2

        task.boss_fight = Mock(side_effect=fight)
        self.run_task(task)
        task.push_notify.assert_called_once()
        self.assertIn('数量2小于要求数量3', task.push_notify.call_args.kwargs['content'])

    def test_without_reward_fights_three_candidates(self):
        task = self.task()
        task.boss_fight = Mock(return_value=True)
        self.run_task(task)
        self.assertEqual(task.boss_fight.call_count, 3)
        task.push_notify.assert_not_called()

    def test_configured_two_stops_after_two_successes(self):
        task = self.task(number=2)
        task.boss_fight = Mock(return_value=True)
        self.run_task(task)
        self.assertEqual(task.boss_fight.call_count, 2)

    def test_existing_rank_is_not_a_new_success(self):
        task = self.task()
        task.screenshot = Mock()
        task.appear = Mock(return_value=True)
        task.open_boss_detail = Mock(return_value=True)
        task.wait_until_appear = Mock(return_value=False)
        task.ui_click_until_disappear = Mock()
        task.start_fight = Mock()
        self.assertFalse(task.boss_fight(task.I_BATTLE_1))
        task.start_fight.assert_not_called()

    def test_reward_unlock_and_ultra_share_one_completion(self):
        task = self.task(reward=True)
        task.config.area_boss.boss.attack_60 = True
        task.screenshot = Mock()
        task.appear = Mock(side_effect=lambda asset: asset == task.I_AB_FILTER_OPENED)
        task.open_boss_detail = Mock(return_value=True)
        task.wait_until_appear = Mock(return_value=True)
        task.get_difficulty = Mock(return_value=False)
        task.switch_to_level_60 = Mock()
        task.switch_difficulty = Mock()
        task.switch_to_floor_1 = Mock()
        task.ui_click_until_disappear = Mock()
        task.start_fight = Mock(side_effect=[True, True])
        self.assertTrue(task.boss_fight(task.I_BATTLE_1, ultra=True))
        self.assertEqual(task.start_fight.call_count, 2)


class AreaBossRewardSelectionTest(unittest.TestCase):
    def setUp(self):
        self.task = task = object.__new__(ScriptTask)
        self.slots = (
            task.C_AB_BOSS_REWARD_PHOTO_1,
            task.C_AB_BOSS_REWARD_PHOTO_2,
            task.C_AB_BOSS_REWARD_PHOTO_3,
            task.C_AB_BOSS_REWARD_PHOTO_MINUS_2,
            task.C_AB_BOSS_REWARD_PHOTO_MINUS_1,
        )
        task.device = SimpleNamespace(image=None)
        task.switch_to_reward = Mock()
        task.swipe = Mock()
        task.open_boss_detail = Mock(side_effect=self.open_detail)
        task.ui_click_until_disappear = Mock(side_effect=self.close_detail)
        task.wait_until_appear = Mock(side_effect=lambda *args, **kwargs: task.device.image != 2)
        task.O_AB_NUM_OF_CHALLENGE = Mock()
        task._fight_open_boss = Mock(side_effect=self.fight_open_detail)
        self.fought = []
        self.locked = {4}
        sleep = patch('tasks.AreaBoss.script_task.time.sleep')
        sleep.start()
        self.addCleanup(sleep.stop)

    def open_detail(self, photo, tries):
        self.assertIsNone(self.task.device.image)
        slot = self.slots.index(photo)
        scroll = self.task.S_AB_FILTER_DOWN if slot < 3 else self.task.S_AB_FILTER_UP
        self.assertEqual([call.args[0] for call in self.task.swipe.call_args_list[-3:]],
                         [scroll] * 3)
        if slot in self.locked:
            return False
        self.task.device.image = slot
        return True

    def close_detail(self, _):
        self.task.device.image = None

    def fight_open_detail(self, *, ultra):
        self.assertTrue(ultra)
        self.fought.append(self.task.device.image)
        return True

    def test_exact_threshold_fights_first_target_without_reopening(self):
        self.task.O_AB_NUM_OF_CHALLENGE.ocr_digit.return_value = 20000
        self.assertTrue(self.task.fight_reward_boss())
        self.assertEqual(self.fought, [0])
        self.task.open_boss_detail.assert_called_once_with(self.slots[0], 3)
        self.task.ui_click_until_disappear.assert_not_called()

    def test_stops_at_first_qualifying_target_even_if_later_count_is_higher(self):
        counts = [18000, 20100, 30000, 21285, 40000]
        self.task.O_AB_NUM_OF_CHALLENGE.ocr_digit.side_effect = counts.__getitem__
        self.assertTrue(self.task.fight_reward_boss())
        self.assertEqual(self.fought, [1])
        self.assertEqual(self.task.open_boss_detail.call_count, 2)

    def test_skips_played_target_and_fights_at_bottom_of_list(self):
        counts = [18000, 19999, 30000, 21285, 40000]
        self.task.O_AB_NUM_OF_CHALLENGE.ocr_digit.side_effect = counts.__getitem__
        self.assertTrue(self.task.fight_reward_boss())
        self.assertEqual(self.fought, [3])
        self.assertEqual(self.task.open_boss_detail.call_count, 4)

    def test_all_below_threshold_still_selects_highest_count(self):
        counts = [12000, 19999, 30000, 16000, 40000]
        self.task.O_AB_NUM_OF_CHALLENGE.ocr_digit.side_effect = counts.__getitem__
        self.assertTrue(self.task.fight_reward_boss())
        self.assertEqual(self.fought, [1])

    def test_does_not_fight_if_reopened_target_has_lower_count(self):
        self.task.O_AB_NUM_OF_CHALLENGE.ocr_digit.side_effect = [18000, 19285, 17000, 18000]
        self.assertFalse(self.task.fight_reward_boss())
        self.assertEqual(self.fought, [])
        self.assertIsNone(self.task.device.image)

    def test_unreadable_counts_are_not_selected(self):
        self.task.O_AB_NUM_OF_CHALLENGE.ocr_digit.return_value = 0
        self.assertFalse(self.task.fight_reward_boss())
        self.assertEqual(self.fought, [])


if __name__ == '__main__':
    unittest.main()
