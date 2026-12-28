"""百鬼棋局运行时专用的按住并拖动操作。"""

import time

import numpy as np

import module.device.method.scrcpy.const as scrcpy_const
from module.base.utils import (
    ensure_int,
    ensure_time,
    point2str,
    random_rectangle_point,
)
from module.device.method.minitouch import insert_swipe
from module.logger import logger


def Press_and_Drag(
    device,
    p1,
    p2,
    hold_duration=0.5,
    point_random=(-10, -10, 10, 10),
    swipe_duration=0.5,
    name='Press_and_Drag',
):
    """在起点按住后拖到终点；仅供 Chess 手牌、棋盘和御魂操作。"""
    device.handle_control_check(name)
    p1, p2 = ensure_int(p1, p2)
    action_log = '按住拖动 %s -> %s' % (
        point2str(*p1),
        point2str(*p2),
    )
    method = device.config.script.device.control_method
    start = time.perf_counter()

    if method == 'minitouch':
        _press_and_drag_minitouch(
            device,
            p1,
            p2,
            hold_duration=hold_duration,
            point_random=point_random,
        )
    elif method == 'uiautomator2':
        _press_and_drag_uiautomator2(
            device,
            p1,
            p2,
            hold_duration=hold_duration,
            point_random=point_random,
            swipe_duration=swipe_duration,
        )
    elif method == 'scrcpy':
        _press_and_drag_scrcpy(
            device,
            p1,
            p2,
            hold_duration=hold_duration,
            point_random=point_random,
        )
    elif method == 'window_win32':
        _press_and_drag_window_win32(
            device,
            p1,
            p2,
            hold_duration=hold_duration,
            point_random=point_random,
            swipe_duration=swipe_duration,
        )
    else:
        logger.warning(
            f'控制方式 {method} 不支持按住后拖动, 回退为 ADB 滑动'
        )
        device.swipe_adb(
            p1,
            p2,
            duration=ensure_time(hold_duration + swipe_duration),
        )

    elapsed = time.perf_counter() - start
    logger.info(f'[{elapsed:.2f}s] {action_log}')


def _randomized_points(p1, p2, point_random):
    p1 = np.array(p1) - random_rectangle_point(point_random)
    p2 = np.array(p2) - random_rectangle_point(point_random)
    return p1, p2


def _press_and_drag_window_win32(
    device,
    p1,
    p2,
    hold_duration,
    point_random,
    swipe_duration,
):
    """桌面版按住拖动：直接向目标窗口投递可控节拍的鼠标消息。

    不复用 ``swipe_window_win32`` 的固定速度（实测约195像素/秒，按距离
    无限拖长，且忽略棋局传入的时长）。这里沿用棋局的 hold_duration 与
    swipe_duration：先按住，再在 swipe_duration 内分步移到终点，在终点
    稍停后释放。仅走窗口消息，不调用全局鼠标API、不移动系统光标。
    """
    import win32api
    import win32con

    p1, p2 = _randomized_points(p1, p2, point_random)
    # 复用编译后端已验证的 DPI 缩放、子窗口查找和客户区转换。
    start_x, start_y = device._logical_to_client(float(p1[0]), float(p1[1]))
    end_x, end_y = device._logical_to_client(float(p2[0]), float(p2[1]))
    resolved = device._resolve_target(int(round(start_x)), int(round(start_y)))
    target = resolved[0] if isinstance(resolved, tuple) else resolved

    def post(message, wparam, x, y):
        client_x, client_y = device._to_target_client(
            target, int(round(x)), int(round(y))
        )
        lparam = win32api.MAKELONG(int(client_x), int(client_y))
        win32api.PostMessage(target, message, wparam, lparam)

    hold_duration = max(0.0, float(hold_duration))
    swipe_duration = max(0.0, float(swipe_duration))
    # Windows 的 sleep 粒度较粗，约每25ms一个采样；按绝对截止时刻发送，
    # 避免每个 sleep 的误差累加把0.5秒路程拖成1秒以上。
    move_steps = max(12, min(24, int(round(swipe_duration / 0.025))))
    current_x, current_y = start_x, start_y
    down_sent = False
    try:
        post(win32con.WM_LBUTTONDOWN, win32con.MK_LBUTTON, start_x, start_y)
        down_sent = True
        time.sleep(hold_duration)
        move_start = time.perf_counter()
        for step in range(1, move_steps + 1):
            fraction = step / move_steps
            target_time = move_start + swipe_duration * fraction
            wait = target_time - time.perf_counter()
            if wait > 0:
                time.sleep(wait)
            current_x = start_x + (end_x - start_x) * fraction
            current_y = start_y + (end_y - start_y) * fraction
            post(
                win32con.WM_MOUSEMOVE, win32con.MK_LBUTTON,
                current_x, current_y,
            )
        # 与 scrcpy/minitouch 分支一致：到终点稍停，让落点先被游戏确认再松手。
        time.sleep(0.14)
    finally:
        if down_sent:
            post(win32con.WM_LBUTTONUP, 0, current_x, current_y)


def _press_and_drag_minitouch(
    device,
    p1,
    p2,
    hold_duration,
    point_random,
):
    p1, p2 = _randomized_points(p1, p2, point_random)
    points = insert_swipe(p0=p1, p3=p2, speed=20)
    builder = device.minitouch_builder

    builder.down(*points[0]).commit().wait(int(hold_duration * 1000))
    device.minitouch_send()
    for point in points[1:]:
        builder.move(*point).commit().wait(10)
    device.minitouch_send()
    builder.move(*p2).commit().wait(140)
    builder.move(*p2).commit().wait(140)
    device.minitouch_send()
    builder.up().commit()
    device.minitouch_send()


def _press_and_drag_uiautomator2(
    device,
    p1,
    p2,
    hold_duration,
    point_random,
    swipe_duration,
):
    p1, p2 = _randomized_points(p1, p2, point_random)
    middle = (p1 + p2) // 2
    path = [
        (int(p1[0]), int(p1[1]), hold_duration),
        (int(middle[0]), int(middle[1]), swipe_duration / 2),
        (int(p2[0]), int(p2[1]), swipe_duration / 2),
        (int(p2[0]), int(p2[1]), 0),
    ]
    device._drag_along(path)


def _press_and_drag_scrcpy(
    device,
    p1,
    p2,
    hold_duration,
    point_random,
):
    device.scrcpy_ensure_running()
    with device._scrcpy_control_socket_lock:
        p1, p2 = _randomized_points(p1, p2, point_random)
        points = insert_swipe(p0=p1, p3=p2, speed=4, min_distance=2)
        device._scrcpy_control.touch(*p1, scrcpy_const.ACTION_DOWN)
        device.sleep(hold_duration)
        for point in points[1:-1]:
            device._scrcpy_control.touch(*point, scrcpy_const.ACTION_MOVE)
            device.sleep(0.002)
        device._scrcpy_control.touch(*p2, scrcpy_const.ACTION_MOVE)
        device.sleep(0.14)
        device._scrcpy_control.touch(*p2, scrcpy_const.ACTION_UP)
        device.sleep(0.05)
