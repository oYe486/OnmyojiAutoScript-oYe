"""旧棋局配置和公共调度兼容性，仅使用临时数据库。"""
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from module.config.config import Config
from module.config.config_model import ConfigModel
from module.config.idle import ADAPTERS, IDLE, NATURAL_GOALS, TIMED, WEEKLY, IdleStore
from module.config.manual import CooperationStore, ManualStore
from tasks.Chess.strategy.lineup import LineupBond


class ChessScheduleTest(unittest.TestCase):
    def setUp(self):
        saving = patch.object(ConfigModel, 'save')
        self.saved = saving.start()
        self.addCleanup(saving.stop)
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.config = Config('template')
        for key in ConfigModel.model_fields:
            scheduler = getattr(getattr(self.config.model, key), 'scheduler', None)
            if scheduler is not None:
                scheduler.enable = False
        self.config.idle_store = IdleStore('test', Path(temp.name) / 'idle.sqlite3')
        self.config.manual_store = ManualStore('test', Path(temp.name) / 'manual.sqlite3')
        self.config.cooperation_store = CooperationStore('test', Path(temp.name) / 'cooperation.sqlite3')
        self.scheduler = self.config.chess.scheduler
        self.scheduler.enable = True
        self.scheduler.next_run = datetime.now() - timedelta(days=1)

    def test_removed_lineup_uses_upstream_default_without_rewriting_input(self):
        for old in ('反击姑获鸟', 'counter_ubume', 'COUNTER_UBUME', '海国'):
            with self.subTest(lineup=old):
                settings = dict(lineup_bond=old, run_count=7, rank_protection=True)
                original = dict(chess_config=settings, scheduler=dict(execution_mode=IDLE))
                model = ConfigModel(chess=original)
                expected = LineupBond.HAIGUO if old == '海国' else LineupBond.QIJIAOSHAN
                self.assertEqual(model.chess.chess_config.lineup_bond, expected)
                self.assertEqual(model.chess.chess_config.run_count, 7)
                self.assertTrue(model.chess.chess_config.rank_protection)
                self.assertEqual(model.chess.scheduler.execution_mode, IDLE)
                self.assertEqual(original['chess_config']['lineup_bond'], old)
        self.saved.assert_not_called()

    def test_idle_has_no_adapter_or_wakeup_even_with_legacy_weekly_block(self):
        self.assertNotIn('chess', ADAPTERS)
        self.assertNotIn('chess', NATURAL_GOALS)
        self.scheduler.execution_mode = IDLE
        self.scheduler.idle_goal = WEEKLY
        before = self.scheduler.next_run
        self.config.idle_store.block('chess', datetime.now() + timedelta(days=2), '旧停刷记录')
        data = self.config.get_schedule_data()
        self.assertEqual(data['idle'][0]['name'], 'Chess')
        self.assertEqual(data['idle'][0]['status'], '待适配')
        self.assertIsNone(data['idle'][0]['resume_at'])
        self.assertFalse(self.config.pending_task)
        self.assertIsNone(self.config.idle_ready_at)
        self.assertEqual(self.scheduler.next_run, before)
        self.saved.assert_not_called()

    def test_timed_schedule_ignores_old_weekly_block_and_keeps_database(self):
        self.scheduler.execution_mode = TIMED
        self.config.idle_store.block('chess', datetime.now() + timedelta(days=2), '旧停刷记录')
        self.assertEqual(self.config.get_next().command, 'Chess')
        self.assertIsNotNone(self.config.idle_store.blocked('chess', datetime.now()))
