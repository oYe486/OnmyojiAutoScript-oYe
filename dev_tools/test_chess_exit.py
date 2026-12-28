"""用上游截图回放本地的任务、页面匹配和登录恢复流程。"""
from copy import copy
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

from tasks.Chess.script_task import ScriptTask
from tasks.Component.GeneralBattle.assets import GeneralBattleAssets
from tasks.Component.Login.service import LoginService


def frame(name):
    path = Path(__file__).resolve().parents[1] / 'tests' / 'assets' / f'chess_{name}_1280x720.png'
    bgr = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_COLOR)
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)


def offline_task(cls):
    task = object.__new__(cls)
    task.interval_timer = {}
    task.device = SimpleNamespace(click=Mock(), stuck_record_clear=Mock())
    for name in ('I_CHECK_CHESS', 'I_BACK_RED', 'I_CHECK_CHESS_RANK', 'I_CHESS_RANK_GOTO_LOBBY',
                 'I_CHESS_EXIT_TO_LOBBY', 'I_CHESS_EXIT_TO_LOBBY_2', 'I_CHESS_SHARE'):
        setattr(task, name, copy(getattr(task, name)))
    return task


class ChessExitTest(unittest.TestCase):
    @patch('tasks.Chess.runtime.battle_navigation.time.sleep')
    def test_direct_return_from_both_results_rechecks_lobby(self, sleep):
        lobby = frame('lobby_weekly_coin_full')
        for rank, button in ((7, 'I_CHESS_EXIT_TO_LOBBY'), (8, 'I_CHESS_EXIT_TO_LOBBY_2')):
            with self.subTest(rank=rank):
                task = offline_task(ScriptTask)
                frames = iter([frame(f'rank{rank}_result'), lobby, lobby])
                task.screenshot = Mock(side_effect=lambda: setattr(task.device, 'image', next(frames)))
                self.assertTrue(task.return_to_chess_lobby())
                self.assertEqual(task.screenshot.call_count, 3)
                task.device.click.assert_called_once()
                self.assertEqual(task.device.click.call_args.kwargs['control_name'], button)
                self.assertTrue(5 <= sleep.call_args.args[0] <= 6)

    def test_login_handles_reward_before_visible_rank_button(self):
        service = offline_task(LoginService)
        service.click = Mock()
        service.device.image = frame('reward_popup')
        self.assertTrue(service.appear(service.I_CHESS_RANK_GOTO_LOBBY))
        self.assertTrue(service._login_popup())
        service.click.assert_called_once_with(GeneralBattleAssets.C_REWARD_LEFT, interval=1.5)
        service.click.reset_mock()
        service.device.image = frame('rank4_result')
        self.assertTrue(service._login_popup())
        service.click.assert_called_once_with(service.I_CHESS_RANK_GOTO_LOBBY, interval=1.5)

    def test_login_only_accepts_unobscured_lobby(self):
        service = offline_task(LoginService)
        service.device.image = frame('lobby_rank_popup')
        self.assertFalse(service._login_recovered())
        service.device.image = frame('lobby_weekly_coin_full')
        self.assertTrue(service._login_recovered())

    def test_login_respects_reward_even_if_rank_title_is_missing(self):
        service = offline_task(LoginService)
        service.click = Mock()
        service.device.image = frame('reward_popup')
        service.I_CHECK_CHESS_RANK.match = Mock(return_value=False)
        self.assertTrue(service._login_popup())
        service.click.assert_called_once_with(GeneralBattleAssets.C_REWARD_LEFT, interval=1.5)
