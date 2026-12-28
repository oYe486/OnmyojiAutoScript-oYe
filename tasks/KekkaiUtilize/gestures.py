"""寄养列表的连续翻页和滚动条拖动。"""
import random

from module.atom.swipe import RuleSwipe


def _path(start, end, bend_x, *, press, travel, release):
    """起步和收尾较慢，中段加速。横向弧线始终在三个控制点的范围内。"""
    x1, y1 = start
    x2, y2 = end
    steps = round(travel / random.uniform(0.016, 0.022))
    path = [(x1, y1, press + travel / steps)]
    for index in range(1, steps):
        t = index / steps
        progress = t * t * (3 - 2 * t)
        remaining = 1 - progress
        x = remaining ** 2 * x1 + 2 * remaining * progress * bend_x + progress ** 2 * x2
        y = y1 + (y2 - y1) * progress
        path.append((round(x), round(y), travel / steps))
    path.append((x2, y2, release))
    return path


def scrollbar_path(rail: RuleSwipe, y: int):
    """从圆钮内部按下，向下划弧到接近底部。短距离补拖时减小横向偏移。"""
    x, _, width, height = rail.roi_front
    gesture = RuleSwipe((x, y - height // 2, width, height), rail.roi_back, mode='default')
    x1, y1, x2, y2 = map(int, gesture.coord())
    y2 = max(y2, y1 + 20)
    scale = min(1.0, (y2 - y1) / 80)
    drift = round(rail.roi_back[2] * scale / 2)
    x2 = x1 + round((x2 - x1) * scale)
    bend_x = x1 + random.randint(-drift, drift)
    return _path((x1, y1), (x2, y2), bend_x,
                 press=random.uniform(0.08, 0.14),
                 travel=0.18 + abs(y2 - y1) / random.uniform(760, 950),
                 release=random.uniform(0.09, 0.16))


def page_path(swipe: RuleSwipe, *, reverse: bool, linear: bool = False):
    """单次移动不足三行，给下一屏留出至少一行重叠。"""
    x, y, width, _ = swipe.roi_front
    lower = (random.randrange(x, x + width), y + random.randint(-12, 12))
    # ADB 直线滑动在抬手前无法减速，缩短位移并放慢，给惯性滚动留出余量。
    distance = random.randint(225, 255) if linear else y - swipe.roi_back[1] + random.randint(-12, 12)
    upper = (lower[0] + random.randint(-14, 14), lower[1] - distance)
    bend_x = lower[0] + random.randint(-20, 20)
    start, end = (upper, lower) if reverse else (lower, upper)
    return _path(start, end, bend_x,
                 press=random.uniform(0.04, 0.09),
                 travel=random.uniform(0.65, 0.73) if linear else random.uniform(0.36, 0.52),
                 release=random.uniform(0.07, 0.13))
