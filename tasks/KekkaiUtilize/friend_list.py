"""寄养列表的滚动条、好友行和结界卡列。坐标按游戏横屏截图计算。"""
import cv2
import numpy as np


def _scrollbar_widths(image):
    red, green, blue = cv2.split(image[165:577, 168:210].astype(np.int16))
    gold = (red - green > 28) & (green - blue > 24) & (green > 65)
    return gold.sum(axis=1)


def scrollbar_y(image) -> int | None:
    """仅用于跨区刷新，松开和按住放大时均可定位圆钮中心。"""
    rows = np.flatnonzero(_scrollbar_widths(image) >= 16)
    if not 18 <= rows.size <= 35 or rows[-1] - rows[0] >= 35:
        return None
    return 165 + int(rows[0] + rows[-1]) // 2


def scrollbar_pressed(image) -> bool:
    """实图松开时最宽约 31 像素，按住后中间多行增至 33～34 像素。"""
    widths = _scrollbar_widths(image)
    return 29 <= np.count_nonzero(widths >= 16) <= 35 and np.count_nonzero(widths >= 33) >= 5


def scrollbar_hidden(image) -> bool:
    """区分短列表的纯色底板和仍有轨道、但圆钮未识别的情况。"""
    track = image[174:570, 181:197]
    return 140 <= track.mean() <= 220 and track.std(axis=(0, 1)).max() < 8


def nickname_mask(image):
    """只保留昵称区较暗的文字轮廓，排除底板和行间横线。"""
    mask = cv2.cvtColor(image[174:594, 332:472], cv2.COLOR_RGB2GRAY) < 120
    mask[mask.sum(axis=1) > 110] = False
    return mask


def black_nickname_column(strip):
    """跨区每行上方是黑色昵称，下方是蓝色区服。只保留暗色、低色差笔画。"""
    darkest = strip.min(axis=2)
    brightest = strip.max(axis=2)
    ink = (brightest < 160) & (brightest - darkest <= 40)
    return np.where(ink[:, :, None], strip, np.uint8(195))


def nickname_outline(image, area, *, cross_server=False):
    """保留卡片同行的完整昵称列，仅用于本轮回找。排除空行、横线、噪声和截断行。"""
    center = area[1] + area[3] // 2
    if center - 40 < 165 or center + 40 > 604:
        return None
    strip = image[center - 40:center + 40, 330:527]
    if cross_server:
        strip = black_nickname_column(strip)
    ink = cv2.cvtColor(strip, cv2.COLOR_RGB2GRAY) < 120
    ink[ink.sum(axis=1) > 150] = False
    rows = np.flatnonzero(ink.sum(axis=1) >= 3)
    if not 100 <= ink.sum() <= 3000 or not rows.size:
        return None
    if rows[0] < 2 or rows[-1] >= 78 or not 10 <= rows[-1] - rows[0] <= 35:
        return None
    return ink.astype(np.uint8)


def same_outline(original, current):
    if original is None or current is None:
        return False
    # 允许卡面定位造成的小幅纵向偏差，比较整行，不能仅匹配昵称前缀。
    padded = np.pad(current, ((5, 5), (0, 0)))
    return cv2.matchTemplate(padded, original, cv2.TM_CCORR_NORMED).max() >= 0.94


def nickname_mask_changed(original, after) -> bool:
    # 滑到边界后可能回弹到原名单上下 1～2 像素处。
    current = nickname_mask(after)
    return all(np.count_nonzero(original[2:-2] != current[i:i + len(original) - 4]) >= 150
               for i in (2, 1, 3, 0, 4))


def rows_changed(before, after) -> bool:
    """只根据昵称区的文字变化判断翻页，忽略头像、圆钮、选中高亮和卡片刷新。"""
    return nickname_mask_changed(nickname_mask(before), after)


def list_unchanged(before, after) -> bool:
    """名单移动后还要等待卡片列刷新完成，普通翻页不看圆钮。"""
    if before.shape != after.shape:
        return False
    if cv2.absdiff(before[169:597, 330:515], after[169:597, 330:515]).mean() >= 2:
        return False
    icons = cv2.absdiff(before[165:604, 538:605], after[165:604, 538:605])
    if np.count_nonzero(icons > 45) >= 100:
        return False
    # 最后两格中仅一格由灰变橙时，整列差异可能不足 100 个通道。
    # 比较局部红蓝色差，不把亮度浮动当作刷新，也不提前判星。
    def chroma(image):
        strip = image[165:604, 578:605]
        return strip[:, :, 0].astype(np.int16) - strip[:, :, 2]

    return np.count_nonzero(np.abs(chroma(before) - chroma(after)) > 100) < 18


def card_column_empty(image) -> bool:
    """仅在整列都是空白底色时停止向下找，低星或其他卡种仍要继续翻页。"""
    column = cv2.cvtColor(image[170:596, 545:599], cv2.COLOR_RGB2GRAY)
    # 空行之间有水平分隔线，沿水平方向检测卡面纹理，忽略这些线。
    edges = cv2.Sobel(column, cv2.CV_16S, 1, 0, ksize=3)
    return 140 <= column.mean() <= 220 and np.count_nonzero(np.abs(edges) > 60) < 40
