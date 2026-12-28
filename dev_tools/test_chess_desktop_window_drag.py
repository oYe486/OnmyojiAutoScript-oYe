"""百鬼棋局桌面 window_win32 按住拖动的离线回归。"""
import inspect
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from tasks.Chess.runtime.press_and_drag import Press_and_Drag, _press_and_drag_window_win32


class FakeDesktopDevice:
    def __init__(self, method='window_win32'):
        self.config = SimpleNamespace(
            script=SimpleNamespace(device=SimpleNamespace(control_method=method))
        )
        self.handle_control_check = Mock()
        self.swipe_window_win32 = Mock(side_effect=AssertionError('固定慢速滑动不应再被使用'))
        self.swipe_adb = Mock(side_effect=AssertionError('桌面拖动不得调用 ADB'))
        self.sent = []

    def _logical_to_client(self, x, y):
        # 与真实测试窗口相同的非1:1窗口缩放情形。
        return x * 0.5, y * (480.0 / 720.0)

    def _resolve_target(self, x, y):
        return 4242, int(x), int(y)

    def _to_target_client(self, target, x, y):
        return int(x), int(y)


def decode_point(lparam):
    return lparam & 0xFFFF, (lparam >> 16) & 0xFFFF


class ChessDesktopWindowDragTests(unittest.TestCase):
    def test_window_win32_uses_timed_window_messages_and_never_adb(self):
        device = FakeDesktopDevice()
        source, target = (312, 456), (80, 646)
        now = [10.0]

        def advance(seconds):
            now[0] += seconds

        with patch('tasks.Chess.runtime.press_and_drag.time.perf_counter', side_effect=lambda: now[0]), \
                patch('tasks.Chess.runtime.press_and_drag.time.sleep', side_effect=advance), \
                patch('win32api.PostMessage') as post, \
                patch('tasks.Chess.runtime.press_and_drag.logger'):
            Press_and_Drag(
                device,
                p1=source,
                p2=target,
                hold_duration=0.5,
                point_random=(-3, -3, 3, 3),
                swipe_duration=0.5,
                name='CHESS_SELL_UNKNOWN_HAND_CARD',
            )
        device.handle_control_check.assert_called_once_with(
            'CHESS_SELL_UNKNOWN_HAND_CARD'
        )
        device.swipe_window_win32.assert_not_called()
        device.swipe_adb.assert_not_called()
        self.assertAlmostEqual(now[0] - 10.0, 0.5 + 0.5 + 0.14, places=6)
        calls = post.call_args_list
        self.assertEqual(len(calls), 2 + 20)
        first, last = calls[0], calls[-1]
        # 按下/移动保持 MK_LBUTTON，最后必须以 WM_LBUTTONUP 释放。
        self.assertEqual(first.args[0], 4242)
        self.assertEqual(first.args[1:3], (0x0201, 1))
        self.assertEqual(last.args[0], 4242)
        self.assertEqual(last.args[1:3], (0x0202, 0))
        for call in calls[1:-1]:
            self.assertEqual(call.args[1:3], (0x0200, 1))
        start = decode_point(first.args[3])
        end = decode_point(last.args[3])
        # 用缩放后的源/终点检查边界（x为1/2，y为2/3）。
        self.assertTrue(source[0] * 0.5 - 2 <= start[0] <= source[0] * 0.5 + 2)
        self.assertTrue(source[1] * 2 / 3 - 2 <= start[1] <= source[1] * 2 / 3 + 2)
        self.assertTrue(target[0] * 0.5 - 2 <= end[0] <= target[0] * 0.5 + 2)
        self.assertTrue(target[1] * 2 / 3 - 2 <= end[1] <= target[1] * 2 / 3 + 2)
        points = [decode_point(c.args[3]) for c in calls[:-1]]
        self.assertEqual(points[0], start)
        self.assertEqual(points[-1], end)
        # 从左上卖到左下目标，途中x应平滑递减，不能退回起点或瞬移越界。
        xs = [p[0] for p in points[1:]]
        self.assertTrue(all(a >= b for a, b in zip(xs, xs[1:])))
        self.assertGreater(len(set(xs)), 10)

    def test_duration_is_controlled_and_independent_of_drag_distance(self):
        device = FakeDesktopDevice('window_win32')
        observed = []
        for p1, p2 in [((90, 260), (700, 420)), ((90, 260), (95, 260))]:
            now = [20.0]
            with patch('tasks.Chess.runtime.press_and_drag.time.perf_counter', side_effect=lambda: now[0]), \
                    patch('tasks.Chess.runtime.press_and_drag.time.sleep', side_effect=lambda s: now.__setitem__(0, now[0] + s)), \
                    patch('win32api.PostMessage') as post, \
                    patch('tasks.Chess.runtime.press_and_drag.logger'):
                Press_and_Drag(
                    device, p1=p1, p2=p2, hold_duration=0.6,
                    point_random=(-2, -2, 2, 2), swipe_duration=0.45,
                )
            observed.append((now[0] - 20.0, len(post.call_args_list)))
        self.assertEqual(observed[0], observed[1])
        self.assertAlmostEqual(observed[0][0], 0.6 + 0.45 + 0.14, places=6)
        self.assertEqual(device.swipe_window_win32.call_count, 0)
        self.assertEqual(device.swipe_adb.call_count, 0)

    def test_window_backend_receives_the_requested_durations(self):
        sig = inspect.signature(_press_and_drag_window_win32)
        self.assertEqual(sig.parameters['hold_duration'].default, inspect.Parameter.empty)
        self.assertEqual(sig.parameters['swipe_duration'].default, inspect.Parameter.empty)


if __name__ == '__main__':
    unittest.main()
