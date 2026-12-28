"""寄养列表用卡面和星标分别寻找候选，同一行只点一次。"""
import cv2
import numpy as np

from tasks.KekkaiUtilize.assets import KekkaiUtilizeAssets as Cards


# 各小卡模板的星级及星标在模板内的起始高度。
CARD_LAYOUT = {
    Cards.I_U_TAIKO_5: (5, 38),
    Cards.I_U_TAIKO_6: (6, 39),
    Cards.I_U_FISH_6: (6, 42),
}


def _stars(strip) -> int | None:
    """左侧六格星标，模糊或遮挡时由卡面独立判断。"""
    red, green, blue = cv2.split(strip.astype(np.int16))
    orange = (red > 155) & (red - green > 65) & (red - blue > 95) & (blue < 110)
    grey = (np.ptp(strip, axis=2) < 43) & (red > 45) & (red < 174) & (blue < 157)
    fill = orange.reshape(len(strip), 6, -1).mean(axis=(0, 2))
    empty = grey.reshape(len(strip), 6, -1).mean(axis=(0, 2))
    lit = (fill >= 0.24) & (empty < 0.3)
    unlit = (fill <= 0.12) & (empty >= 0.25)
    count = int(lit.sum())
    if lit[:count].all() and unlit[count:].all():
        return count
    return None


def _peaks(column, pattern, threshold):
    scores = cv2.matchTemplate(column, pattern, cv2.TM_CCOEFF_NORMED)
    best = scores.max(axis=1)
    # 同一行多个相似位置只保留一个峰值，实际相邻行相隔约 107 像素。
    last = -100
    for row in np.flatnonzero(best >= threshold):
        if row - last < 45 or best[row] < best[max(0, row - 22):row + 23].max():
            continue
        last = int(row)
        yield int(scores[row].argmax()), last, float(best[row])


def _art_candidates(image, targets):
    """单独搜索星标上方的卡面，星标丢失或判低也能找回目标行。"""
    for card in targets:
        _, top = CARD_LAYOUT[card]
        pattern = card.image[top - 36:top - 2, 5:57]
        for col, row, score in _peaks(image[165:604, 535:610], pattern, 0.70):
            x, y = 535 + col - 5, 165 + row + 36
            if not 204 <= y <= 594:
                continue
            # 四、五星太鼓的图案相似。只有星标和四星卡面都明确时才排除。
            if card == Cards.I_U_TAIKO_5 and _stars(image[y:y+10, x+8:x+56]) == 4:
                four = Cards.I_U_TAIKO_4.image[:28, 5:-5]
                body = image[y-33:y, x:x+62]
                if cv2.matchTemplate(body, four, cv2.TM_CCOEFF_NORMED).max() > score + 0.05:
                    continue
            yield score, card, (x, y - 39, 62, 49)


def find_cards(image, targets):
    """从同一帧按纵坐标返回目标卡和可点击区域，不依赖翻页后的固定行高。"""
    matches = []
    # 每行只保留分数最高的卡面。星标定位作为补充，处理卡面局部被遮挡的情况。
    for _, card, box in sorted(_art_candidates(image, targets), key=lambda item: item[0], reverse=True):
        if all(abs(box[1] - area[1]) >= 45 for _, area in matches):
            matches.append((card, box))
    marker = Cards.I_U_FISH_6.image[42:52, 9:40]
    for col, row, _ in _peaks(image[165:604, 543:590], marker, 0.48):
        x, y = 543 + col, 165 + row
        if y < 204:  # 上边缘残留的半行，由相邻页的重叠区域覆盖。
            continue
        if any(abs(y - 39 - area[1]) < 45 for _, area in matches):
            continue
        stars = _stars(image[y:y + 10, x:x + 48])
        if stars not in (5, 6):
            continue
        # 避开星标、卡面尖端及其闪光，允许图案与星标之间有几像素位移。
        body = image[y - 29:y + 1, x - 9:x + 53]
        best, winner = 0.55, None
        for card in targets:
            expected, top = CARD_LAYOUT[card]
            if expected != stars:
                continue
            pattern = card.image[top - 26:top - 2, 5:57]
            score = cv2.matchTemplate(body, pattern, cv2.TM_CCOEFF_NORMED).max()
            if score > best:
                best, winner = score, card
        if winner is not None:
            matches.append((winner, (x - 8, y - 39, 62, 49)))
    return sorted(matches, key=lambda item: item[1][1])
