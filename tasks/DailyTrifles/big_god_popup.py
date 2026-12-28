"""网易大神弹窗识别。返回原始安卓竖屏截图中的操作位置。"""
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np


@lru_cache(maxsize=4)
def _template(name):
    path = Path(__file__).with_name(f'big_god_{name}.png')
    return cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_GRAYSCALE)


def _portrait(image):
    if not isinstance(image, np.ndarray) or image.ndim != 3 or image.shape[2] != 3:
        return None
    height, width = image.shape[:2]
    if image.dtype != np.uint8 or width < 360 or not 1.5 <= height / width <= 2.4:
        return None
    return image if width == 720 else cv2.resize(image, (720, round(height * 720 / width)))


def _locate(gray, template, left, top, right, end):
    scores = cv2.matchTemplate(gray[top:end, left:right], template, cv2.TM_CCOEFF_NORMED)
    _, score, _, (x, y) = cv2.minMaxLoc(scores)
    if score >= 0.82:
        return left + x + template.shape[1] // 2, top + y + template.shape[0] // 2


def _update_cross(gray, bx, by):
    # 更新说明行数会变，从「立即更新」下方找叉号。半透明底色会透出帖子文字。
    left, top = bx - 50, by + 90
    area = gray[top:top + 160, left:left + 100]
    dy, dx = np.mgrid[-10:10, -10:10] + 0.5
    cross = (abs(abs(dx) - abs(dy)) <= 1) & (np.maximum(abs(dx), abs(dy)) < 8)
    template = cv2.GaussianBlur(cross.astype(np.uint8) * 255, (5, 5), 1)
    scores = cv2.matchTemplate(area, template, cv2.TM_CCOEFF_NORMED)
    _, confidence, _, (x, y) = cv2.minMaxLoc(scores)
    x, y = x + 10, y + 10
    if confidence < 0.70 or abs(x - 50) > 16 or not 26 <= y <= len(area) - 26:
        return None

    # 外圈很淡，四段圆弧都应比内侧亮。用中位数降低背景文字的影响。
    icon = area[y - 26:y + 26, x - 26:x + 26]
    dy, dx = np.mgrid[-26:26, -26:26] + 0.5
    radius = np.hypot(dx, dy)
    for arc in (dx > abs(dy), dx < -abs(dy), dy > abs(dx), dy < -abs(dx)):
        rim = np.median(icon[arc & (abs(radius - 23.5) < 1.5)])
        if rim < np.median(icon[arc & (abs(radius - 21) < 1)]) + 12:
            return None
    return left + x, top + y


def update_panel(image) -> tuple[bool, tuple[int, int] | None]:
    """返回是否看到更新提示及可用的关闭点。只看到部分弹窗时拦截底层操作。"""
    frame = _portrait(image)
    if frame is None:
        return False, None
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    mid = len(gray) // 2
    title = _locate(gray, _template('update_title'), 120, mid - 420, 440, mid + 10)
    button = _locate(gray, _template('update_now'), 264, mid - 5, 456, mid + 360)
    if not title or not button:
        return bool(title or button), None
    tx, ty = title
    bx, by = button
    # 归一化模板也会命中被遮暗的文字，复核白色标题区和黑色按钮本体。
    if (abs(bx - tx - 78) > 16 or by - ty < 240
            or (gray[ty - 70:ty + 70, tx - 106:tx + 106] > 210).mean() < 0.4
            or (gray[by - 20:by + 20, bx - 130:bx + 130] < 50).mean() < 0.75):
        return True, None
    point = _update_cross(gray, bx, by)
    if point is None:
        return True, None
    scale = image.shape[1] / 720
    return True, (round(point[0] * scale), round(point[1] * scale))


def login_panel(image):
    """返回弹窗类型和按钮中心。标题与按钮分别匹配，残缺的弹窗只拦截底层操作。"""
    frame = _portrait(image)
    if frame is None:
        return None
    scale = image.shape[1] / 720
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    mid, bottom = len(gray) // 2, len(gray)

    prompt = _template('relogin')
    title = _locate(gray, prompt[:40, :304], 140, mid - 170, 580, mid + 110)
    if title:
        x, y = title
        button = _locate(gray, prompt[90:, 257:377], x + 75, y + 55, x + 255, y + 125)
        if button:
            bx, by = button
            area = frame[by - 20:by + 20, bx - 60:bx + 60]
            blue, green, red = area.transpose(2, 0, 1)
            if ((area.min(axis=2) > 220).mean() > 0.5
                    and ((blue > 150) & (red < 140) & (green < 170)).mean() > 0.05):
                return 'relogin', (round(bx * scale), round(by * scale))
        return 'relogin', None

    login = _template('login')
    other = _locate(gray, login[115:155], 220, bottom - 280, 500, bottom)
    if other:
        x, y = other
        button = _locate(gray, login[10:50], x - 100, y - 145, x + 100, y - 65)
        if button:
            bx, by = button
            blue, green, red = frame[by - 20:by + 20, bx - 120:bx + 120].transpose(2, 0, 1)
            if ((red > 205) & (green < 135) & (blue < 135)).mean() > 0.75:
                return 'login', (round(bx * scale), round(by * scale))
        return 'login', None
    return None


@lru_cache(maxsize=1)
def _success_title():
    path = Path(__file__).with_name('big_god_sign_success.png')
    return cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_GRAYSCALE)


def sign_popup_close(image: np.ndarray) -> tuple[int, int] | None:
    """仅在「签到成功」标题和下方圆圈内的叉号同时匹配时允许关闭。"""
    if not isinstance(image, np.ndarray) or image.ndim != 3 or image.shape[2] not in (3, 4):
        return None
    height, width = image.shape[:2]
    if image.dtype != np.uint8 or width < 360 or not 1.5 <= height / width <= 2.4:
        return None
    scale = width / 720
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    gray = cv2.resize(gray, (720, round(height / scale)))
    top = gray.shape[0] // 2 - 340
    score = cv2.matchTemplate(gray[top:top + 200, 65:340], _success_title(), cv2.TM_CCOEFF_NORMED)
    _, confidence, _, (_, title_y) = cv2.minMaxLoc(score)
    if confidence < 0.82:
        return None

    # 弹窗背后是变化的帖子文字，单独匹配两条斜线并检查外围圆环的局部对比度。
    y0 = top + title_y + 475
    area = gray[y0:y0 + 160, 300:420]
    dy, dx = np.mgrid[-9:10, -9:10]
    cross = ((abs(abs(dx) - abs(dy)) <= 1) & (np.maximum(abs(dx), abs(dy)) <= 7))
    matches = cv2.matchTemplate(area, cross.astype(np.uint8), cv2.TM_CCOEFF_NORMED)
    _, confidence, _, (x, y) = cv2.minMaxLoc(matches)
    if confidence < 0.70:
        return None
    x, y = x + 9, y + 9
    if not (26 <= x < area.shape[1] - 26 and 26 <= y < area.shape[0] - 26):
        return None
    icon = area[y - 26:y + 27, x - 26:x + 27]
    dy, dx = np.mgrid[-26:27, -26:27]
    radius = np.hypot(dx, dy)
    for arc in (dx > abs(dy), dx < -abs(dy), dy > abs(dx), dy < -abs(dx)):
        rim = icon[arc & (abs(radius - 22) < 1)].mean()
        if (rim < icon[arc & (abs(radius - 18) < 1)].mean() + 24
                or rim < icon[arc & (abs(radius - 25) < 1)].mean() + 7):
            return None
    return round((300 + x) * scale), round((y0 + y) * scale)
