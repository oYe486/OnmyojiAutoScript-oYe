"""任务出口离线回归，设备、画面、OCR 与写盘全部用替身。"""
from datetime import datetime, timedelta
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from module.config.config_model import ConfigModel
from module.config.manual import MANUAL
from module.exception import GameStuckError, TaskEnd
from tasks.ActivitySimple.script_task import ScriptTask as ActivitySimple
from tasks.AreaBoss.script_task import ScriptTask as AreaBoss
from tasks.BondlingFairyland.config import BondlingMode, UserStatus
from tasks.BondlingFairyland.script_task import ScriptTask as BondlingFairyland
from tasks.DemonEncounter.script_task import ScriptTask as DemonEncounter
from tasks.Duel.script_task import ScriptTask as Duel
from tasks.FrogBoss.script_task import ScriptTask as FrogBoss
from tasks.GuildBanquet.script_task import ScriptTask as GuildBanquet
from tasks.KekkaiActivation.script_task import ScriptTask as KekkaiActivation
from tasks.MemoryScrolls.script_task import ScriptTask as MemoryScrolls
from tasks.MysteryShop.script_task import ScriptTask as MysteryShop
from tasks.Nian.script_task import ScriptTask as Nian
from tasks.TrueOrochi.script_task import ScriptTask as TrueOrochi


def task_stub(cls):
    task = cls.__new__(cls)
    model = ConfigModel()
    task.config = SimpleNamespace(model=model, **vars(model))
    task.device = Mock()
    for method in ('ui_goto_page', 'screenshot', 'set_next_run', 'push_notify', 'save_image',
                   'run_switch_soul', 'run_switch_soul_by_name'):
        setattr(task, method, Mock())
    return task


class WindowTest(unittest.TestCase):
    def test_demon_encounter_closed_does_not_overwrite_retry_with_success(self):
        task = task_stub(DemonEncounter)
        for hour in (16, 23):
            with self.subTest(hour=hour), patch('tasks.DemonEncounter.script_task.datetime') as clock:
                clock.now.return_value = datetime(2026, 12, 31, hour, 59)
                with self.assertRaises(TaskEnd):
                    task.run()
                task.set_next_run.assert_called_once_with(task='DemonEncounter', success=False)
                task.set_next_run.reset_mock()
        task.ui_goto_page.assert_not_called()

    def test_closed_duel_and_area_boss_use_next_opening(self):
        for cls, hour, target in (
            (AreaBoss, 5, datetime(2026, 12, 31, 6)),
            (Duel, 11, datetime(2026, 12, 31, 12)),
            (Duel, 23, datetime(2027, 1, 1, 12)),
        ):
            name = cls.__module__.split('.')[1]
            with self.subTest(task=name, hour=hour), patch(cls.__module__ + '.datetime') as clock:
                task = task_stub(cls)
                clock.now.return_value = datetime(2026, 12, 31, hour, 59, 59)
                with self.assertRaises(TaskEnd):
                    task.run()
                task.set_next_run.assert_called_once_with(task=name, target=target)
                task.ui_goto_page.assert_not_called()

    def test_manual_entry_still_bypasses_window(self):
        for cls, key in ((AreaBoss, 'area_boss'), (Duel, 'duel'), (DemonEncounter, 'demon_encounter')):
            with self.subTest(key=key), patch(cls.__module__ + '.datetime') as clock:
                task = task_stub(cls)
                getattr(task.config, key).scheduler.execution_mode = MANUAL
                clock.now.return_value = datetime(2026, 12, 31, 3)
                task.ui_goto_page.side_effect = TaskEnd
                with self.assertRaises(TaskEnd):
                    task.run()
                task.ui_goto_page.assert_called_once()
                task.set_next_run.assert_not_called()


class ActivationTest(unittest.TestCase):
    def setUp(self):
        self.task = task_stub(KekkaiActivation)
        self.cfg = self.task.config.kekkai_activation.activation_config
        self.cfg.exchange_before = False
        self.cfg.exchange_max = True
        for method in ('harvest_card', 'goto_cards', 'check_card_status', 'check_card_effect',
                       'check_max_lv', 'appear', 'O_CARD_ALL_TIME'):
            setattr(self.task, method, Mock(return_value=True))
        self.task.O_CARD_ALL_TIME.ocr_duration.return_value = timedelta(hours=16)
        sleep = patch('tasks.KekkaiActivation.script_task.time.sleep')
        sleep.start()
        self.addCleanup(sleep.stop)

    def test_card_expiry_measured_at_ocr_and_submitted_after_cleanup(self):
        for active in (True, False):
            with self.subTest(active=active), patch('tasks.KekkaiActivation.script_task.datetime') as clock:
                self.task.check_card_effect.return_value = active
                clock.now.return_value = datetime(2026, 12, 31, 21)

                def cleanup(*args):
                    self.task.set_next_run.assert_not_called()
                    clock.now.return_value += timedelta(minutes=5)

                self.task.check_max_lv.side_effect = cleanup
                with self.assertRaises(TaskEnd):
                    self.task.run()
                self.task.check_max_lv.assert_called_once()
                self.task.set_next_run.assert_called_once_with(
                    task='KekkaiActivation', target=datetime(2027, 1, 1, 13))
                self.task.check_max_lv.reset_mock()
                self.task.set_next_run.reset_mock()

    def test_invalid_timer_or_cleanup_failure_never_records_success(self):
        self.task.check_max_lv.side_effect = GameStuckError
        for remaining in (None, timedelta(0), timedelta(hours=1)):
            with self.subTest(remaining=remaining):
                self.task.O_CARD_ALL_TIME.ocr_duration.return_value = remaining
                with self.assertRaises(GameStuckError):
                    self.task.run()
                self.task.set_next_run.assert_not_called()
        self.task.check_max_lv.assert_called_once()

    def test_no_available_card_retries(self):
        self.cfg.change_card_type = False
        with self.assertRaises(TaskEnd):
            self.task._card_not_found()
        self.task.set_next_run.assert_called_once_with(task='KekkaiActivation', success=False)


class TaskResultTest(unittest.TestCase):
    def test_guild_banquet_and_frog_round_delegate_to_planner(self):
        banquet = task_stub(GuildBanquet)
        with patch('tasks.GuildBanquet.script_task.Timer') as timer:
            timer.return_value.reached.return_value = True
            with self.assertRaises(TaskEnd):
                banquet.run()
        banquet.set_next_run.assert_called_once_with(task='GuildBanquet', success=True)

        frog = task_stub(FrogBoss)
        frog.enter = Mock()
        frog.appear = Mock(side_effect=lambda rule: rule is frog.I_BETTED)
        with patch('tasks.base_task_parent.monotonic', side_effect=iter(i / 4 for i in range(50))), \
                self.assertRaises(TaskEnd):
            frog.run()
        frog.set_next_run.assert_called_once_with(task='FrogBoss', success=True)

    def test_mystery_shop_closed_day_and_completed_day(self):
        task = task_stub(MysteryShop)
        task.start_time = datetime(2026, 12, 14)  # 周一
        with self.assertRaises(TaskEnd):
            task.run()
        task.ui_goto_page.assert_not_called()
        task.set_next_run.assert_called_once_with(task='MysteryShop', success=False)
        task.set_next_run.reset_mock()
        with self.assertRaises(TaskEnd):
            task.next_time(True)
        task.set_next_run.assert_called_once_with(task='MysteryShop', success=True)

    def test_true_orochi_first_run_and_weekly_limit(self):
        task = task_stub(TrueOrochi)
        task.config.notifier = Mock()
        task.config.safe_save = Mock(side_effect=lambda update: update())
        task.next_run_week = Mock()
        cfg = task.config.true_orochi.true_orochi_config
        cfg.current_success = 1
        with patch('tasks.TrueOrochi.script_task.datetime') as clock:
            clock.now.return_value = datetime(2026, 12, 14)
            with self.assertRaises(TaskEnd):
                task.check_times(True)
            task.set_next_run.assert_called_once_with(target=clock.now.return_value)
        task.next_run_week.assert_not_called()
        cfg.current_success = 2
        with self.assertRaises(TaskEnd):
            task.check_times(True)
        task.next_run_week.assert_called_once_with(1)
        task.set_next_run.assert_called_once()
        task.config.safe_save.assert_called_once()
        self.assertEqual(cfg.current_success, 0)

    def test_memory_scrolls_cross_task_plan_does_not_replace_own(self):
        for auto in (True, False):
            with self.subTest(auto=auto):
                task = task_stub(MemoryScrolls)
                task.ui_click = task.goto_scroll = task.check_ms_s_50 = Mock()
                task.custom_next_run = Mock()
                task.ms_s_50_full = True
                cfg = task.config.memory_scrolls.memory_scrolls_finish
                cfg.auto_finish_memoryscrolls = auto
                cfg.auto_finish_exploration = True
                cfg.auto_finish_goryourealm = False
                with self.assertRaises(TaskEnd):
                    task.run()
                task.custom_next_run.assert_any_call(task='Exploration', custom_time=cfg.next_run_time, time_delta=1)
                if auto:
                    task.custom_next_run.assert_any_call(task='MemoryScrolls', custom_time=cfg.next_run_time, time_delta=1)
                    task.set_next_run.assert_not_called()
                else:
                    task.custom_next_run.assert_called_once()
                    task.set_next_run.assert_called_once_with(task='MemoryScrolls', success=True)

    def test_bondling_does_not_commit_before_finishing_existing_capture_path(self):
        task = task_stub(BondlingFairyland)
        cfg = task.config.bondling_fairyland
        cfg.bondling_check.check_enable = False
        cfg.bondling_config.bondling_mode = BondlingMode.MODE1
        cfg.bondling_config.user_status = UserStatus.ALONE
        cfg.bondling_config.bondling_sakura_enable = False
        task.appear = task.in_search_ui = Mock(return_value=True)
        task.run_search = Mock(return_value=True)
        task.goto_ball_area = Mock(side_effect=task.set_next_run.assert_not_called)
        task.ball_click = task.run_stone = Mock(return_value=False)
        with self.assertRaises(TaskEnd):
            task.run()
        task.run_search.assert_called_once()
        task.goto_ball_area.assert_called_once()
        task.set_next_run.assert_called_once()

    def test_nian_cooldown_and_timeout_are_distinct(self):
        task = task_stub(Nian)
        task.check_zones = Mock()
        task.check_cd = Mock(return_value=timedelta(minutes=3))
        with patch('tasks.Nian.script_task.datetime') as clock:
            clock.now.return_value = datetime(2026, 12, 14, 23, 59)
            with self.assertRaises(TaskEnd):
                task.run()
        task.set_next_run.assert_called_once_with(task='Nian', success=False, target=datetime(2026, 12, 15, 0, 2))
        task.set_next_run.reset_mock()
        task.check_cd.return_value = False
        task.appear = Mock(side_effect=[True, False])
        task.is_in_battle = task.is_in_prepare = Mock(return_value=False)
        with patch('tasks.Nian.script_task.Timer') as timer:
            timer.return_value.reached.return_value = True
            with self.assertRaises(TaskEnd):
                task.run()
        task.set_next_run.assert_called_once_with(task='Nian', success=False)

    def test_simple_activity_missing_challenge_is_not_success(self):
        task = task_stub(ActivitySimple)
        task.get_best_fire = Mock(return_value=False)
        with patch('tasks.ActivitySimple.script_task.Timer') as timer:
            timer.return_value.start.return_value.reached.return_value = True
            with self.assertRaises(TaskEnd):
                task.run()
        task.set_next_run.assert_called_once_with(success=False)


if __name__ == '__main__':
    unittest.main()
