"""离线检查寄养手势范围、按压时序和各控制后端，不连接设备。"""
import unittest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

import cv2
import numpy as np

from module.device.control import Control
from module.device.env import IS_WINDOWS
from module.device.method.minitouch import CommandBuilder
from module.device.method.scrcpy import const
from module.device.method.utils import play_touch_path
from module.exception import GameStuckError, TaskEnd
from tasks.KekkaiUtilize.config import SelectFriendList
from tasks.KekkaiUtilize.friend_list import scrollbar_pressed, scrollbar_y
from tasks.KekkaiUtilize.gestures import page_path, scrollbar_path
from tasks.KekkaiUtilize.script_task import ScriptTask


PATH = [(188, 192, 0.1), (190, 350, 0.02), (189, 565, 0.12)]


def device_for(method):
    device = Control.__new__(Control)
    device.config = SimpleNamespace(script=SimpleNamespace(device=SimpleNamespace(control_method=method)))
    device.handle_control_check = Mock()
    device._invalidate_image_batch_cache = Mock()
    device.sleep = Mock()
    device.swipe_adb = Mock()
    return device


class KekkaiUtilizeGesturesTest(unittest.TestCase):
    def check_motion(self, path, down):
        ys = [y for _, y, _ in path]
        self.assertEqual(ys, sorted(ys, reverse=not down))
        self.assertTrue(all(0 < delay < 0.2 for _, _, delay in path))
        self.assertLess(sum(delay for _, _, delay in path), 1)
        speeds = [abs(y2 - y1) for y1, y2 in zip(ys, ys[1:])]
        self.assertGreater(speeds[len(speeds) // 2], max(speeds[0], speeds[-1]))

    def test_knob_starts_inside_circle_and_drags_down_near_bottom(self):
        for y in (192, 281, 367, 500, 524):
            with self.subTest(y=y):
                for _ in range(16):
                    path = scrollbar_path(ScriptTask.S_U_END, y)
                    self.check_motion(path, True)
                    self.assertIn(path[0][0], range(185, 193))
                    self.assertLessEqual(abs(path[0][1] - y), 4)
                    self.assertTrue(all(abs(x - 189) <= 45 for x, _, _ in path))
                    self.assertGreaterEqual(path[-1][1] - path[0][1], 20)
                    self.assertIn(path[-1][1], range(510, 553))

    def test_knob_can_leave_rail_and_release_short_of_the_lowest_point(self):
        for x in (149, 229):
            with patch('module.atom.swipe.np.random.randint', side_effect=[189, 192, x, 514]):
                path = scrollbar_path(ScriptTask.S_U_END, 192)
            self.assertEqual(path[-1][:2], (x, 514))
            self.assertTrue(any(abs(p[0] - 189) > 10 for p in path[1:-1]))

    def test_pressed_bottom_frame_cannot_finish_refresh_before_release(self):
        def frame(y, pressed):
            image = np.zeros((720, 1280, 3), dtype=np.uint8)
            cv2.circle(image, (189, y), 17 if pressed else 15, (175, 131, 68), -1)
            self.assertEqual(scrollbar_y(image), y)
            self.assertEqual(scrollbar_pressed(image), pressed)
            return image

        task = ScriptTask.__new__(ScriptTask)
        task.device = SimpleNamespace(image=frame(192, False), swipe_path=Mock())
        task._active_friend_list = Mock(return_value=SelectFriendList.DIFFERENT_SERVER)
        frames = iter([frame(281, True)] + [frame(524, True)] * 3 + [frame(524, False)] * 3)
        task.screenshot = Mock(side_effect=lambda: setattr(task.device, 'image', next(frames)))
        with patch('tasks.KekkaiUtilize.script_task.time') as clock:
            clock.monotonic.side_effect = lambda: clock.sleep.call_count * 0.25
            task._refresh_cross_server_list()
        self.assertEqual(task.screenshot.call_count, 7)
        task.device.swipe_path.assert_called_once()

    def test_friend_tab_never_uses_cross_server_drag(self):
        task = ScriptTask.__new__(ScriptTask)
        task.device = SimpleNamespace(swipe_path=Mock())
        task._active_friend_list = Mock(return_value=SelectFriendList.SAME_SERVER)
        with self.assertRaises(GameStuckError):
            task._refresh_cross_server_list()
        task.device.swipe_path.assert_not_called()

    def test_lost_or_still_pressed_knob_times_out_without_repeating_drag(self):
        for pressed in (False, True):
            with self.subTest(pressed=pressed):
                task = ScriptTask.__new__(ScriptTask)
                first = np.zeros((720, 1280, 3), dtype=np.uint8)
                cv2.circle(first, (189, 192), 15, (175, 131, 68), -1)
                after = np.zeros_like(first)
                if pressed:
                    cv2.circle(after, (189, 524), 17, (175, 131, 68), -1)
                task.device = SimpleNamespace(image=first, swipe_path=Mock())
                task._active_friend_list = Mock(return_value=SelectFriendList.DIFFERENT_SERVER)
                task.screenshot = Mock(side_effect=lambda: setattr(task.device, 'image', after))
                with patch('tasks.KekkaiUtilize.script_task.time') as clock:
                    clock.monotonic.side_effect = lambda: clock.sleep.call_count * 0.25
                    with self.assertRaises(GameStuckError):
                        task._refresh_cross_server_list()
                    self.assertEqual(clock.monotonic(), 15)
                task.device.swipe_path.assert_called_once()

    def test_scanning_and_returning_leave_an_overlap(self):
        for reverse in (True, False):
            paths = [page_path(ScriptTask.S_U_UP, reverse=reverse) for _ in range(24)]
            for path in paths:
                self.check_motion(path, reverse)
                self.assertTrue(all(330 <= x < 515 and 170 <= y < 590 for x, y, _ in path))
                self.assertIn(abs(path[0][1] - path[-1][1]), range(296, 321))
                self.assertLessEqual(abs(path[0][0] - path[-1][0]), 14)
            self.assertGreater(len({p[0][:2] for p in paths}), 1)
            self.assertGreater(len({p[-1][2] for p in paths}), 1)

    def test_taps_are_scoped_to_task_even_on_exit_or_error(self):
        for error in (TaskEnd, GameStuckError):
            device = device_for('minitouch')
            device.click_minitouch = Mock()
            device.long_click_minitouch = Mock()
            task = ScriptTask.__new__(ScriptTask)
            task.device = device
            task.config = SimpleNamespace(kekkai_utilize=SimpleNamespace(utilize_config=SimpleNamespace()))
            task.interval_timer = {}
            task.appear = Mock(return_value=True)

            def check():
                task.click(task.I_UTILIZE_FRIEND_GROUP)
                task.appear_then_click(task.I_U_ENTER_REALM)
                raise error()

            task.check_utilize_add = check
            with self.assertRaises(error):
                task.run()
            self.assertEqual(device.long_click_minitouch.call_count, 2)
            for action, button in zip(device.long_click_minitouch.call_args_list,
                                      (task.I_UTILIZE_FRIEND_GROUP, task.I_U_ENTER_REALM)):
                x, y, duration = action.args
                left, top, width, height = button.roi_front
                self.assertTrue(left <= x < left + width and top <= y < top + height)
                self.assertTrue(0.06 <= duration <= 0.12)
            device.click(10, 15)
            device.click_minitouch.assert_called_once_with(10, 15)
            self.assertEqual(device.handle_control_check.call_count, 3)
            self.assertEqual(device._invalidate_image_batch_cache.call_count, 3)

    def test_adb_uses_a_single_command_with_total_duration(self):
        device = device_for('adb')
        device.swipe_path(PATH, control_name='u_end')
        device.swipe_adb.assert_called_once_with((188, 192), (189, 565), duration=0.24)
        device.handle_control_check.assert_called_once_with('u_end')
        device._invalidate_image_batch_cache.assert_called_once()

    def test_adb_pages_are_shorter_and_slower_in_both_directions(self):
        for reverse in (True, False):
            device = device_for('adb')
            task = ScriptTask.__new__(ScriptTask)
            task.config, task.device = device.config, device
            task.device.image = Mock()
            task._wait_friend_list_stable = Mock(return_value=False)
            self.assertFalse(task._move_friend_list(None, reverse=reverse))
            self.assertEqual(device.swipe_adb.call_count, 2)
            for swipe in device.swipe_adb.call_args_list:
                p1, p2 = swipe.args
                self.assertEqual(p2[1] > p1[1], reverse)
                self.assertIn(abs(p2[1] - p1[1]), range(225, 256))
                self.assertTrue(0.75 < swipe.kwargs['duration'] < 0.96)

    def test_interrupted_move_releases_the_last_confirmed_point(self):
        touch = Mock()
        touch.move.side_effect = [None, RuntimeError('interrupted')]
        with self.assertRaisesRegex(RuntimeError, 'interrupted'):
            play_touch_path(PATH, touch.down, touch.move, touch.up, Mock())
        touch.up.assert_called_once_with(190, 350)

    def test_invalid_input_and_control_errors_send_no_gesture(self):
        device = device_for('adb')
        for path in ([], PATH[:1], [*PATH, (10, 40, -1)], [*PATH, (10, 40, float('nan'))]):
            with self.assertRaises(ValueError):
                device.swipe_path(path)
        device.handle_control_check.side_effect = GameStuckError()
        with self.assertRaises(GameStuckError):
            device.swipe_path(PATH)
        device.swipe_adb.assert_not_called()

    def test_minitouch_sends_one_batch_including_hold_and_release(self):
        device = device_for('minitouch')
        builder = CommandBuilder(SimpleNamespace(max_x=1280, max_y=720, orientation=0,
                                                 config=SimpleNamespace(DEVICE_OVER_HTTP=False)))
        device.minitouch_builder = builder
        device.minitouch_send = Mock()
        device.swipe_path(PATH)
        device.minitouch_send.assert_called_once_with()
        self.assertEqual(builder.to_minitouch().splitlines(), [
            'd 0 188 192 100', 'c', 'w 100', 'm 0 190 350 100', 'c', 'w 20',
            'm 0 189 565 100', 'c', 'w 120', 'u 0', 'c',
        ])

    def test_uiautomator_moves_to_the_last_point_before_release(self):
        device = device_for('uiautomator2')
        device.u2 = Mock()
        device.swipe_path(PATH)
        self.assertEqual(device.u2.touch.mock_calls, [
            call.down(188, 192), call.move(190, 350), call.move(189, 565), call.up(189, 565)])
        self.assertEqual(device.sleep.call_args_list, [call(0.1), call(0.02), call(0.12)])

    def test_scrcpy_uses_one_contact(self):
        device = device_for('scrcpy')
        device.scrcpy_ensure_running = Mock()
        device._scrcpy_control_socket_lock = nullcontext()
        device._scrcpy_control = Mock()
        device.swipe_path(PATH)
        self.assertEqual(device._scrcpy_control.touch.call_args_list, [
            call(188, 192, const.ACTION_DOWN), call(190, 350, const.ACTION_MOVE),
            call(189, 565, const.ACTION_MOVE), call(189, 565, const.ACTION_UP)])
        self.assertEqual(device.sleep.call_args_list, [call(0.1), call(0.02), call(0.12)])

    @unittest.skipUnless(IS_WINDOWS, 'Windows 消息后端')
    def test_window_message_scales_the_whole_path(self):
        from module.device.method import windows_impl as win

        device = device_for('window_message')
        device.control_handle_list = [11, 22]
        device.window_scale_rate = 1.25
        with patch.object(win, 'SendMessage'), patch.object(win, 'PostMessage') as post, \
                patch.object(win.time, 'sleep') as sleep:
            device.swipe_path(PATH)
        self.assertEqual(post.call_args_list, [
            call(22, win.WM_LBUTTONDOWN, 0, win.MAKELONG(150, 153)),
            call(22, win.WM_MOUSEMOVE, win.MK_LBUTTON, win.MAKELONG(152, 280)),
            call(22, win.WM_MOUSEMOVE, win.MK_LBUTTON, win.MAKELONG(151, 452)),
            call(22, win.WM_LBUTTONUP, 0, win.MAKELONG(151, 452))])
        self.assertEqual(sleep.call_args_list, [call(0.1), call(0.02), call(0.12)])
