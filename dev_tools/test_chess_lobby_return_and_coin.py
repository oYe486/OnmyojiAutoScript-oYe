"""百鬼棋局新结算链返回及本周鼬乐币上限的离线回归。"""
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import cv2
import numpy as np

from module.exception import TaskEnd
from tasks.Chess.assets import ChessAssets
from tasks.Chess.runtime.battle_navigation import ChessBattleNavigationMixin
from tasks.Chess.script_task import ScriptTask
from tasks.GameUi.assets import GameUiAssets


ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "tests" / "assets"


def rgb(name):
    image = cv2.imdecode(np.fromfile(str(ASSETS / name), dtype=np.uint8), cv2.IMREAD_COLOR)
    return cv2.cvtColor(image, cv2.COLOR_BGR2RGB)


class RewardThenRankFlowHarness(ChessBattleNavigationMixin):
    """实机顺序：排名4 → 返回→1个人总结→2段位进度→3获得奖励→4排名→大厅。"""

    CHESS_EXIT_TIMEOUT = 20.0
    CHESS_EXIT_SCREENSHOT_INTERVAL = 0.001
    CHESS_LOBBY_SETTLE_DELAY_RANGE = (5.0, 6.0)

    def __init__(self):
        self.state = 'rank4_initial'
        self.clicks = []
        self.device = SimpleNamespace(stuck_record_clear=lambda: None)
        for name in (
            "I_CHESS_EXIT_TO_LOBBY", "I_CHESS_EXIT_TO_LOBBY_2",
            "I_CHESS_SHARE", "I_CHECK_CHESS", "I_CHECK_CHESS_RANK",
            "I_CHESS_RANK_GOTO_LOBBY", "I_BACK_RED", "I_REWARD_POPUP",
        ):
            setattr(self, name, getattr(GameUiAssets, name, None) or getattr(ChessAssets, name))

    def screenshot(self):
        pass

    def appear(self, rule, threshold=None):
        name = str(rule)
        if self.state == 'summary':
            return name == 'I_CHESS_SHARE'
        if self.state == 'progress':
            return False
        if self.state == 'obtain_reward':
            # 真实图片上两者同时高分：底层返回键不可点，必须先识别奖励弹窗。
            return name in ('I_REWARD_POPUP', 'I_CHESS_RANK_GOTO_LOBBY')
        if self.state in ('rank4_initial', 'rank4_final'):
            return name in ('I_CHECK_CHESS_RANK', 'I_CHESS_RANK_GOTO_LOBBY')
        if self.state == 'lobby':
            return name == 'I_CHECK_CHESS'
        return False

    def appear_then_click(self, rule, interval=None, **kwargs):
        name = str(rule)
        self.clicks.append(name)
        if name == 'I_CHESS_RANK_GOTO_LOBBY':
            self.state = 'summary' if self.state == 'rank4_initial' else 'lobby'
        return True

    def click(self, rule):
        name = getattr(rule, 'name', str(rule))
        self.clicks.append(name)
        if name == 'reward_left':
            self.state = {
                'summary': 'progress',
                'progress': 'obtain_reward',
                'obtain_reward': 'rank4_final',
            }[self.state]


class CoinHarness(ScriptTask):
    def __init__(self, raw):
        self._device = SimpleNamespace(image='lobby-frame')
        self.O_COIN_WEEKLY = SimpleNamespace(ocr=Mock(return_value=raw))
        self.O_COIN = SimpleNamespace(ocr=Mock(side_effect=AssertionError('不能读额外鼬乐币区域')))

    @property
    def device(self):
        return self._device


class ChessLobbyReturnAndCoinTests(unittest.TestCase):
    def test_reward_popup_title_matches_real_popup_and_underlying_return_also_matches(self):
        image = rgb('chess_reward_popup_1280x720.png')
        self.assertTrue(ChessAssets.I_REWARD_POPUP.match(image))
        self.assertGreater(ChessAssets.I_REWARD_POPUP.max_val, 0.99)
        # 证明必须先处理奖励弹窗：底层排名页返回键确实会在压暗画面里命中。
        self.assertTrue(GameUiAssets.I_CHESS_RANK_GOTO_LOBBY.match(image))

    def test_reward_popup_is_dismissed_by_blank_click_not_underlying_return(self):
        task = RewardThenRankFlowHarness()
        now = [100.0]

        def advance(seconds):
            now[0] += float(seconds)

        with patch('tasks.Chess.runtime.battle_navigation.time.monotonic', side_effect=lambda: now[0]), \
                patch('tasks.Chess.runtime.battle_navigation.time.sleep', side_effect=advance), \
                patch('tasks.Chess.runtime.battle_navigation.random.uniform', return_value=5.5), \
                patch('tasks.Chess.runtime.battle_navigation.logger'):
            self.assertTrue(task.return_to_chess_lobby())
        self.assertEqual(task.state, 'lobby')
        self.assertEqual(
            task.clicks,
            [
                'I_CHESS_RANK_GOTO_LOBBY', 'reward_left', 'reward_left',
                'reward_left', 'I_CHESS_RANK_GOTO_LOBBY',
            ],
        )
        # 奖励弹窗阶段点三次中的最后一次是安全空白；期间从未点底层返回键。
        self.assertEqual(task.clicks[3], 'reward_left')
        # 真返回前在最终排名页才允许第二次点“返回大厅”。
        self.assertEqual(task.clicks.count('I_CHESS_RANK_GOTO_LOBBY'), 2)

    def test_weekly_coin_uses_dedicated_600_region_not_extra_1500(self):
        self.assertEqual(tuple(ScriptTask.O_COIN_WEEKLY.roi), (396, 659, 87, 25))
        self.assertEqual(tuple(ScriptTask.O_COIN.roi), (141, 659, 87, 25))
        task = CoinHarness('600/600')
        self.assertTrue(task._coin_is_full())
        task.O_COIN_WEEKLY.ocr.assert_called_once_with('lobby-frame')
        task.O_COIN.ocr.assert_not_called()
        self.assertEqual(task._read_coin()['current'], 600)
        self.assertEqual(task._read_coin()['total'], 600)

    def test_coin_full_push_message_names_weekly_limit_and_check_point(self):
        task = object.__new__(ScriptTask)
        task.push_notify = Mock()
        ScriptTask._notify_chess_weekly_coin_full(task, '对局结束回到大厅后')
        task.push_notify.assert_called_once()
        content = task.push_notify.call_args.kwargs['content']
        self.assertIn('本周鼬乐币', content)
        self.assertIn('600/600', content)
        self.assertIn('当周上限', content)
        self.assertIn('对局结束回到大厅后', content)
        self.assertIn('任务结束', content)


if __name__ == '__main__':
    unittest.main()
