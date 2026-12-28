"""离线验证结界寄养从任务结束到写入下次执行时间的链路。"""
import unittest
from datetime import datetime, timedelta
from unittest.mock import Mock, patch

from module.config.config import Config
from module.config.config_model import ConfigModel
from module.exception import GameStuckError, TaskEnd
from tasks.KekkaiUtilize.script_task import ScriptTask


class KekkaiUtilizeScheduleTest(unittest.TestCase):
    def setUp(self):
        self.settings = {'success_interval': '00 06:00:00', 'server_update': '07:30:00'}
        data = {'kekkai_utilize': {'scheduler': self.settings}}
        read = patch.object(ConfigModel, 'read_json', return_value=data)
        write = patch.object(ConfigModel, 'write_json')
        read.start()
        self.addCleanup(read.stop)
        self.write = write.start()
        self.addCleanup(write.stop)
        self.config = Config('offline-utilize')

    def schedule(self, finished_at, success=True, **kwargs):
        self.write.reset_mock()
        self.config.task_delay('KekkaiUtilize', start_time=finished_at, success=success, **kwargs)
        self.write.assert_called_once()
        return self.config.kekkai_utilize.scheduler.next_run

    def test_only_interval_crossing_midnight_uses_configured_clock(self):
        for hour, minute, second, expected in (
            (6, 0, 0, datetime(2026, 12, 31, 12)),
            (17, 59, 59, datetime(2026, 12, 31, 23, 59, 59)),
            (18, 0, 0, datetime(2027, 1, 1, 7, 30)),
            (23, 35, 0, datetime(2027, 1, 1, 7, 30)),
        ):
            with self.subTest(hour=hour):
                self.assertEqual(self.schedule(datetime(2026, 12, 31, hour, minute, second)), expected)

    def test_default_nine_and_multi_day_interval_use_date_reached(self):
        self.settings.update(server_update='09:00:00', delay_date=4)
        finished = datetime(2026, 12, 14, 20)
        self.assertEqual(self.schedule(finished), datetime(2026, 12, 15, 9))
        self.settings['success_interval'] = '01 06:00:00'
        self.assertEqual(self.schedule(finished), datetime(2026, 12, 16, 9))

    def test_reload_uses_latest_custom_interval_and_ignores_manual_and_idle_modes(self):
        self.settings['success_interval'] = '00 01:15:32'
        self.assertEqual(self.schedule(datetime(2026, 12, 14, 10)), datetime(2026, 12, 14, 11, 15, 32))
        self.write.reset_mock()
        for mode in ('手动执行', '闲时执行'):
            self.settings['execution_mode'] = mode
            self.config.task_delay('KekkaiUtilize', success=True)
            self.write.assert_not_called()

    def test_full_run_counts_from_finish_even_when_remaining_time_is_shorter(self):
        task = ScriptTask.__new__(ScriptTask)
        task.config = self.config
        task.start_time = datetime(2026, 12, 14, 17, 55)
        task.device = Mock()
        task.ui_goto_page = Mock()
        task.realm_goto_grown = Mock()
        task.appear = Mock(side_effect=[True, False])
        task.grown_goto_utilize = Mock(return_value=True)
        task.run_utilize = Mock(return_value=True)
        task.O_UTILIZE_RES_TIME = Mock()
        task.O_UTILIZE_RES_TIME.ocr.return_value = timedelta(minutes=45)
        task.check_max_lv = Mock()
        task.check_utilize_harvest = Mock()
        task.check_box_ap_or_exp = Mock()
        task.check_guild_ap_or_assets = self.write.assert_not_called
        with patch('tasks.base_task_parent.datetime') as clock, self.assertRaises(TaskEnd):
            clock.now.return_value = datetime(2026, 12, 14, 18)
            task.run()
        self.write.assert_called_once()
        saved = self.write.call_args.args[1]['kekkai_utilize']['scheduler']
        self.assertEqual(saved['next_run'], '2026-12-15 07:30:00')

    def test_unconfirmed_countdown_does_not_schedule_success(self):
        task = ScriptTask.__new__(ScriptTask)
        task.config = self.config
        task.device = Mock()
        task.ui_goto_page = Mock()
        task.realm_goto_grown = Mock()
        task.appear = Mock(return_value=False)
        task.O_UTILIZE_RES_TIME = Mock()
        task.O_UTILIZE_RES_TIME.ocr.return_value = timedelta(0)
        with self.assertRaises(GameStuckError):
            task.run()
        self.write.assert_not_called()

    def test_explicit_target_and_failure_are_not_forced_to_next_day(self):
        self.settings.update(float_time='00:05:00', failure_interval='00 00:10:00')
        now = datetime(2026, 12, 14, 23, 58)
        target = now + timedelta(hours=12)
        self.assertEqual(self.schedule(now, target=target), target)
        retry = now + timedelta(minutes=5)
        self.assertEqual(self.schedule(now, success=False, server=False, target=retry), retry)
        self.assertEqual(self.schedule(now, success=False), now + timedelta(minutes=10))
        self.assertEqual(self.schedule(now, server=False), now + timedelta(hours=6))

    def test_random_delay_once_and_within_planned_date(self):
        self.settings['float_time'] = '00:05:00'
        with patch('module.config.schedule_planner.random.randint', side_effect=lambda low, high: high) as draw:
            self.assertEqual(self.schedule(datetime(2026, 12, 14, 17, 59)), datetime(2026, 12, 14, 23, 59, 59))
            draw.assert_called_once_with(0, 59)
            draw.reset_mock()
            self.assertEqual(self.schedule(datetime(2026, 12, 14, 18)), datetime(2026, 12, 15, 7, 35))
            draw.assert_called_once_with(0, 300)
