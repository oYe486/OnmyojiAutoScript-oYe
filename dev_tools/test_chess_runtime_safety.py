"""离线验证 YYS 棋局循环在本地的结束条件与异常处理。"""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from module.exception import GameWaitTooLongError, TaskEnd
from tasks.Chess.config import Chess
from tasks.Chess.script_task import ScriptTask


class ChessRuntimeTest(unittest.TestCase):
    def setUp(self):
        task = self.task = object.__new__(ScriptTask)
        task.config = SimpleNamespace(chess=Chess())
        task.device = SimpleNamespace(image=object(), stuck_record_clear=Mock())
        task.screenshot = Mock()
        task._recover_interrupted_chess_game = Mock()
        task.ui_goto_page = Mock()
        task.run_one_game = Mock(return_value=6)
        task.push_notify = Mock()
        task.set_next_run = Mock()

    def finish(self):
        with self.assertRaises(TaskEnd):
            self.task.run()
        self.task.set_next_run.assert_called_once_with(task='Chess', success=True, finish=True)

    @patch('tasks.Chess.runtime.economy.time.sleep')
    def test_extra_coins_do_not_trigger_full_and_weekly_full_stops_before_start(self, sleep):
        task = self.task
        task.config.chess.chess_config.coin_full_exit = True
        task.O_COIN_WEEKLY = Mock()
        task.O_COIN_WEEKLY.ocr.side_effect = ['600/1500', '600/600']
        self.finish()
        self.assertEqual(task.screenshot.call_count, 2)
        task.run_one_game.assert_not_called()
        task.push_notify.assert_called_once()
        self.assertIn('600/600', task.push_notify.call_args.kwargs['content'])

    def test_full_after_match_stops_even_when_another_match_is_configured(self):
        task = self.task
        task.config.chess.chess_config.coin_full_exit = True
        task.config.chess.chess_config.run_count = 2
        task.O_COIN_WEEKLY = Mock()
        task.O_COIN_WEEKLY.ocr.side_effect = ['390/600', '600/600']
        self.finish()
        task.run_one_game.assert_called_once()
        task.push_notify.assert_called_once()

    def test_top_four_triggers_three_successful_exits_after_count_reached(self):
        task = self.task
        task.config.chess.chess_config.rank_protection = True
        task._coin_is_full = Mock()
        requests = []

        def play():
            self.assertLess(len(requests), 4)
            requests.append(task._rank_protection_exit_requested)
            if task._rank_protection_exit_requested:
                task._rank_protection_exit_succeeded = True
                return None
            return 4

        task.run_one_game.side_effect = play
        self.finish()
        self.assertEqual(requests, [False, True, True, True])
        task._coin_is_full.assert_not_called()

    def test_lost_round_markers_time_out(self):
        task = self.task
        task._refresh_round_state_screenshot = Mock(return_value=False)
        task._finish_chess_game_after_open_lineup_missing = Mock(return_value=False)
        task._read_round_number = Mock(return_value=None)
        task._read_chess_mode = Mock(return_value=None)
        task._is_in_chess_game = Mock(return_value=False)
        with patch('tasks.Chess.script_task.time') as clock:
            clock.monotonic.side_effect = [0, task.UNKNOWN_STATE_TIMEOUT + 1]
            with self.assertRaisesRegex(GameWaitTooLongError, 'lost all markers'):
                task.run_one_round(2)
