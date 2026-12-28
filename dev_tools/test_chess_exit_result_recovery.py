"""百鬼棋局主动退出等待期间自然结算的回归测试，不连接设备。"""
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import cv2
import numpy as np

from module.exception import GameTooManyClickError
from tasks.Chess.assets import ChessAssets
from tasks.Chess.runtime.battle_navigation import ChessBattleNavigationMixin
from tasks.Chess.script_task import ScriptTask
from tasks.GameUi.assets import GameUiAssets


ROOT = Path(__file__).resolve().parents[1]
SCREENSHOT = ROOT / "tests" / "assets" / "chess_rank8_result_1280x720.png"
RANK7_SCREENSHOT = ROOT / "tests" / "assets" / "chess_rank7_result_1280x720.png"
LOBBY_POPUP_SCREENSHOT = ROOT / "tests" / "assets" / "chess_lobby_rank_popup_1280x720.png"
RANK6_SUMMARY_SCREENSHOT = ROOT / "tests" / "assets" / "chess_rank6_reward_summary_1280x720.png"


class ResultPageExitHarness(ChessBattleNavigationMixin):
    CHESS_EXIT_TIMEOUT = 0.5
    CHESS_EXIT_SCREENSHOT_INTERVAL = 0.001

    def __init__(self, image):
        self.image = image
        self.screenshot_calls = 0
        self.clicks = []
        self.finished = []
        self.device = SimpleNamespace(stuck_record_clear=lambda: None)
        for name in (
            "I_CHESS_EXIT",
            "I_CHESS_EXIT_CONFIRM",
            "I_CHESS_EXIT_CANCEL",
            "I_GAME_OVER_1",
            "I_GAME_OVER_2",
            "I_CHESS_EXIT_TO_LOBBY",
            "I_CHESS_EXIT_TO_LOBBY_2",
        ):
            asset = getattr(ChessAssets, name, None) or getattr(GameUiAssets, name)
            setattr(self, name, asset)

    def screenshot(self):
        self.screenshot_calls += 1

    def appear(self, rule, threshold=None):
        return rule.match(self.image, threshold=rule.threshold)

    def click(self, rule):
        self.clicks.append(str(rule))

    def _finish_chess_game_after_open_lineup_missing(self, context):
        self.finished.append(context)
        self._last_game_rank = 8
        return True


class RoundLoopHarness(ScriptTask):
    def __init__(self, ended_naturally):
        self._fake_device = SimpleNamespace(stuck_record_clear=lambda: None)
        self._rank_protection_exit_requested = True
        self._rank_protection_exit_succeeded = False
        self._chess_exit_ended_naturally = ended_naturally

    @property
    def device(self):
        return self._fake_device

    def _refresh_round_state_screenshot(self):
        return False

    def _finish_chess_game_after_open_lineup_missing(self, context):
        return False

    def exit_chess_battle(self):
        return True


class DirectLobbyReturnHarness(ChessBattleNavigationMixin):
    CHESS_EXIT_TIMEOUT = 0.5
    CHESS_EXIT_SCREENSHOT_INTERVAL = 0.001
    CHESS_LOBBY_SETTLE_DELAY_RANGE = (0.0, 0.0)

    def __init__(self):
        self.state = 'rank7_result'
        self.clicks = []
        self.device = SimpleNamespace(stuck_record_clear=lambda: None)
        for name in (
            "I_CHESS_EXIT_TO_LOBBY",
            "I_CHESS_EXIT_TO_LOBBY_2",
            "I_CHESS_SHARE",
            "I_CHECK_CHESS",
            "I_CHECK_CHESS_RANK",
            "I_CHESS_RANK_GOTO_LOBBY",
            "I_BACK_RED",
            "I_REWARD_POPUP",
        ):
            setattr(self, name, getattr(GameUiAssets, name, None) or getattr(ChessAssets, name))

    def screenshot(self):
        pass

    def appear(self, rule, threshold=None):
        name = str(rule)
        if self.state == 'rank7_result':
            return name in ('I_CHESS_EXIT_TO_LOBBY', 'I_GAME_OVER_1')
        if self.state == 'lobby':
            return name == 'I_CHECK_CHESS'
        return False

    def click(self, rule):
        self.clicks.append(str(rule))

    def appear_then_click(self, rule, interval=None):
        name = str(rule)
        self.clicks.append(name)
        if name == 'I_CHESS_EXIT_TO_LOBBY':
            self.state = 'lobby'
        return True


class DirectLobbyReturnWithPopupHarness(DirectLobbyReturnHarness):
    """返回大厅后已有段位说明弹窗，必须先关闭再认定为可操作大厅。"""

    def __init__(self):
        super().__init__()
        self.clicks = []

    def appear(self, rule, threshold=None):
        name = str(rule)
        if self.state == 'rank7_result':
            return name in ('I_CHESS_EXIT_TO_LOBBY', 'I_GAME_OVER_1')
        if self.state == 'lobby_popup':
            return name in ('I_CHECK_CHESS', 'I_BACK_RED', 'I_CHESS_START')
        if self.state == 'lobby':
            return name in ('I_CHECK_CHESS', 'I_CHESS_START')
        return False

    def appear_then_click(self, rule, interval=None, **kwargs):
        name = str(rule)
        self.clicks.append(name)
        if name == 'I_CHESS_EXIT_TO_LOBBY':
            self.state = 'lobby_popup'
        elif name == 'I_BACK_RED':
            self.state = 'lobby'
        return True


class StaleLobbyFrameHarness(DirectLobbyReturnHarness):
    """模拟游戏卡顿：点返回后先闪一帧像大厅，随即又回到第六名总结页。"""

    CHESS_LOBBY_SETTLE_DELAY_RANGE = (5.0, 6.0)

    def __init__(self):
        super().__init__()
        self.state = 'rank7_result'

    def appear(self, rule, threshold=None):
        name = str(rule)
        if self.state == 'stale_lobby':
            return name == 'I_CHECK_CHESS'
        if self.state == 'summary':
            return name == 'I_CHESS_SHARE'
        if self.state == 'rank7_result':
            return name in ('I_CHESS_EXIT_TO_LOBBY', 'I_GAME_OVER_1')
        if self.state == 'lobby':
            return name == 'I_CHECK_CHESS'
        return False

    def appear_then_click(self, rule, interval=None):
        name = str(rule)
        self.clicks.append(name)
        if name == 'I_CHESS_EXIT_TO_LOBBY':
            self.state = 'stale_lobby'
        return True

    def click(self, rule):
        name = getattr(rule, 'name', str(rule))
        self.clicks.append(name)
        if name == 'reward_left':
            self.state = 'lobby'


class DualExitEntryHarness(ChessBattleNavigationMixin):
    """模拟新旧两种返回入口，验证任一命中后都点确认并进入返回大厅。"""

    CHESS_EXIT_TIMEOUT = 1.0
    CHESS_EXIT_SCREENSHOT_INTERVAL = 0.001

    def __init__(self, matched_name):
        self.matched_name = matched_name
        self.state = 'gameplay'
        self.clicks = []
        self.return_called = False
        self.device = SimpleNamespace(stuck_record_clear=lambda: None)
        for name in (
            'I_CHESS_EXIT', 'I_CHESS_EXIT_SQUARE', 'I_CHESS_EXIT_CONFIRM',
            'I_CHESS_EXIT_CANCEL', 'I_GAME_OVER_1', 'I_GAME_OVER_2',
            'I_CHESS_EXIT_TO_LOBBY', 'I_CHESS_EXIT_TO_LOBBY_2',
        ):
            setattr(self, name, SimpleNamespace(name=name))

    def screenshot(self):
        pass

    def appear(self, rule, threshold=None):
        name = getattr(rule, 'name', str(rule))
        if self.state == 'gameplay':
            return name == self.matched_name
        if self.state == 'dialog':
            return name in ('I_CHESS_EXIT_CONFIRM', 'I_CHESS_EXIT_CANCEL')
        if self.state == 'lobby':
            return name == 'I_CHECK_CHESS'
        return False

    def click(self, rule):
        name = getattr(rule, 'name', str(rule))
        self.clicks.append(name)
        if self.state == 'gameplay' and name == self.matched_name:
            self.state = 'dialog'
        elif self.state == 'dialog' and name == 'I_CHESS_EXIT_CONFIRM':
            self.state = 'lobby'

    def return_to_chess_lobby(self):
        self.return_called = True
        return True


class StartGameLoopHarness(ScriptTask):
    GAME_ENTER_TIMEOUT = 0.2
    SLOW_POLL_INTERVAL = 0.001
    CHESS_START_MAX_TRIES = 3

    def __init__(self, state='lobby_popup', start_works=True):
        self.state = state
        self.start_works = start_works
        self.clicks = []
        self._fake_device = SimpleNamespace(stuck_record_clear=lambda: None)

    @property
    def device(self):
        return self._fake_device

    def screenshot(self):
        pass

    def appear(self, rule, interval=None, threshold=None):
        name = str(rule)
        if self.state == 'lobby_popup':
            return name in ('I_CHECK_CHESS', 'I_BACK_RED', 'I_CHESS_START')
        if self.state == 'lobby':
            return name == 'I_CHESS_START'
        if self.state == 'ingame':
            return name == 'I_OPEN_LINEUP'
        return False

    def appear_then_click(self, rule, interval=None, **kwargs):
        name = str(rule)
        if not self.appear(rule):
            return False
        self.clicks.append(name)
        if name == 'I_BACK_RED':
            self.state = 'lobby'
        elif name == 'I_CHESS_START' and self.start_works:
            self.state = 'ingame'
        return True


class ChessExitResultRecoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        image = cv2.imdecode(np.fromfile(str(SCREENSHOT), dtype=np.uint8), cv2.IMREAD_COLOR)
        cls.image_rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
        rank7 = cv2.imdecode(np.fromfile(str(RANK7_SCREENSHOT), dtype=np.uint8), cv2.IMREAD_COLOR)
        cls.rank7_rgb = cv2.cvtColor(rank7, cv2.COLOR_BGR2RGB)
        popup = cv2.imdecode(np.fromfile(str(LOBBY_POPUP_SCREENSHOT), dtype=np.uint8), cv2.IMREAD_COLOR)
        cls.popup_rgb = cv2.cvtColor(popup, cv2.COLOR_BGR2RGB)
        summary = cv2.imdecode(np.fromfile(str(RANK6_SUMMARY_SCREENSHOT), dtype=np.uint8), cv2.IMREAD_COLOR)
        cls.summary_rgb = cv2.cvtColor(summary, cv2.COLOR_BGR2RGB)

    def test_rank8_result_page_is_settlement_not_active_exit(self):
        self.assertFalse(ChessAssets.I_OPEN_LINEUP.match(self.image_rgb))
        self.assertTrue(ChessAssets.I_GAME_OVER_1.match(self.image_rgb))
        self.assertTrue(GameUiAssets.I_CHESS_EXIT_TO_LOBBY_2.match(self.image_rgb))
        self.assertFalse(GameUiAssets.I_CHESS_EXIT.match(self.image_rgb))
        self.assertFalse(GameUiAssets.I_CHESS_EXIT_CONFIRM.match(self.image_rgb))
        self.assertFalse(GameUiAssets.I_CHESS_EXIT_CANCEL.match(self.image_rgb))

    def test_active_exit_wait_switches_to_settlement_flow(self):
        task = ResultPageExitHarness(self.image_rgb)
        self.assertTrue(task.exit_chess_battle())
        self.assertTrue(task._chess_exit_ended_naturally)
        self.assertEqual(task.finished, ["active_exit_wait"])
        self.assertEqual(task.clicks, [])

    def test_either_round_or_square_exit_entry_starts_active_exit(self):
        for matched_name in ('I_CHESS_EXIT', 'I_CHESS_EXIT_SQUARE'):
            with self.subTest(entry=matched_name), \
                    patch('tasks.Chess.runtime.battle_navigation.logger'):
                task = DualExitEntryHarness(matched_name)
                self.assertTrue(task.exit_chess_battle())
                self.assertEqual(
                    task.clicks[:2], [matched_name, 'I_CHESS_EXIT_CONFIRM']
                )
                self.assertTrue(task.return_called)
                self.assertEqual(task.state, 'lobby')

    def test_rank7_two_button_result_hits_return_lobby_not_continue_spectating(self):
        self.assertFalse(ChessAssets.I_OPEN_LINEUP.match(self.rank7_rgb))
        self.assertTrue(ChessAssets.I_GAME_OVER_1.match(self.rank7_rgb))
        rule = GameUiAssets.I_CHESS_EXIT_TO_LOBBY
        self.assertTrue(rule.match(self.rank7_rgb))
        # Left "返回大厅" button; the right-hand button is "继续观战".
        self.assertEqual(tuple(rule.roi_front[:2]), (384, 591))
        self.assertEqual(rule.front_center(), (470, 614))
        self.assertFalse(GameUiAssets.I_CHESS_EXIT_TO_LOBBY_2.match(self.rank7_rgb))
        self.assertFalse(GameUiAssets.I_CHESS_SHARE.match(self.rank7_rgb))
        self.assertFalse(GameUiAssets.I_CHECK_CHESS.match(self.rank7_rgb))

    def test_natural_settlement_is_not_counted_as_voluntary_exit(self):
        task = RoundLoopHarness(ended_naturally=True)
        self.assertIsNone(task.run_one_round(8))
        self.assertFalse(task._rank_protection_exit_succeeded)

    def test_real_voluntary_exit_still_counts_as_success(self):
        task = RoundLoopHarness(ended_naturally=False)
        self.assertIsNone(task.run_one_round(8))
        self.assertTrue(task._rank_protection_exit_succeeded)

    def test_direct_lobby_return_without_share_page_succeeds_after_one_click(self):
        task = DirectLobbyReturnHarness()
        self.assertTrue(task.return_to_chess_lobby())
        self.assertEqual(task.clicks, ['I_CHESS_EXIT_TO_LOBBY'])
        self.assertEqual(task.state, 'lobby')

    def test_lobby_rank_popup_matches_start_background_but_exposes_close_button(self):
        self.assertTrue(ChessAssets.I_CHESS_START.match(self.popup_rgb))
        self.assertTrue(GameUiAssets.I_CHECK_CHESS.match(self.popup_rgb))
        close = GameUiAssets.I_BACK_RED
        self.assertTrue(close.match(self.popup_rgb, threshold=0.9))
        self.assertEqual(close.front_center(), (999, 89))

    def test_rank6_reward_summary_matches_share_but_not_lobby(self):
        self.assertTrue(GameUiAssets.I_CHESS_SHARE.match(self.summary_rgb))
        self.assertFalse(GameUiAssets.I_CHECK_CHESS.match(self.summary_rgb))
        self.assertFalse(GameUiAssets.I_CHESS_EXIT_TO_LOBBY.match(self.summary_rgb))
        self.assertFalse(GameUiAssets.I_CHESS_EXIT_TO_LOBBY_2.match(self.summary_rgb))
        self.assertFalse(GameUiAssets.I_CHECK_CHESS_RANK.match(self.summary_rgb))

    def test_transient_lobby_frame_waits_random_5_to6_and_keeps_processing_summary(self):
        task = StaleLobbyFrameHarness()
        waits = []
        transitioned = [False]

        def fake_sleep(seconds):
            if seconds >= 1.0:
                waits.append(seconds)
                if not transitioned[0]:
                    task.state = 'summary'
                    transitioned[0] = True

        with patch('tasks.Chess.runtime.battle_navigation.time.sleep', side_effect=fake_sleep), \
                patch('tasks.Chess.runtime.battle_navigation.random.uniform',
                      side_effect=[5.37, 5.91]) as draw, \
                patch('tasks.Chess.runtime.battle_navigation.logger'):
            self.assertTrue(task.return_to_chess_lobby())
        self.assertEqual([c.args for c in draw.call_args_list], [(5.0, 6.0), (5.0, 6.0)])
        self.assertEqual(waits, [5.37, 5.91])
        self.assertEqual(task.clicks, ['I_CHESS_EXIT_TO_LOBBY', 'reward_left'])
        self.assertEqual(task.state, 'lobby')

    def test_lobby_return_closes_rank_popup_before_reporting_ready(self):
        task = DirectLobbyReturnWithPopupHarness()
        self.assertTrue(task.return_to_chess_lobby())
        self.assertEqual(task.clicks, ['I_CHESS_EXIT_TO_LOBBY', 'I_BACK_RED'])
        self.assertEqual(task.state, 'lobby')

    def test_start_wait_closes_popup_then_clicks_start_once(self):
        task = StartGameLoopHarness(state='lobby_popup', start_works=True)
        task._wait_until_in_chess_game(timeout=0.2, retry_start=True)
        self.assertEqual(task.clicks, ['I_BACK_RED', 'I_CHESS_START'])
        self.assertEqual(task.state, 'ingame')

    def test_unresponsive_start_stops_after_three_clicks(self):
        task = StartGameLoopHarness(state='lobby', start_works=False)
        with self.assertRaises(GameTooManyClickError):
            task._wait_until_in_chess_game(timeout=5, retry_start=True)
        self.assertEqual(task.clicks, ['I_CHESS_START'] * 3)


if __name__ == "__main__":
    unittest.main()
