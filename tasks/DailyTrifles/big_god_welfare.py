"""网易大神返回游戏后，经庭院曜领取游戏内福利。"""
import time
from copy import deepcopy

import cv2
import numpy as np

from module.atom.base_atom import BaseAtom
from module.exception import GameStuckError
from module.logger import logger
from tasks.DailyTrifles.assets import DailyTriflesAssets as A
from tasks.GameUi.courtyard import panel_button
from tasks.GameUi.courtyard_actions import refresh_unknown_courtyard
from tasks.GameUi.page import page_main
from tasks.GlobalGame.assets import GlobalGameAssets
from tasks.Restart.assets import RestartAssets


_TABS = (
    ('日常', A.I_YAO_DAILY_SELECTED, A.I_YAO_DAILY_UNSELECTED),
    ('活动', A.I_YAO_ACTIVITY_SELECTED, A.I_YAO_ACTIVITY_UNSELECTED),
    ('通知', A.I_YAO_NOTICE_SELECTED, A.I_YAO_NOTICE_UNSELECTED),
)


def _matches(image, rule):
    """使用实际搜索区原点，合并同一按钮的相邻响应，不改写共享规则的点击区域。"""
    x, y, width, height = rule.roi_back
    source = image[y:y + height, x:x + width]
    template = rule.image
    h, w = template.shape[:2]
    if source.shape[0] < h or source.shape[1] < w:
        return []
    scores = cv2.matchTemplate(source, template, cv2.TM_CCOEFF_NORMED)
    rows, cols = np.where(scores > rule.threshold)
    if not len(rows):
        return []
    boxes = [(int(col), int(row), w, h) for row, col in zip(rows, cols)]
    indices = cv2.dnn.NMSBoxes(boxes, scores[rows, cols].tolist(), rule.threshold, 0.3)
    matches = []
    for index in indices:
        dx, dy, _, _ = boxes[index]
        # 归一化相关系数不能区分亮暗页签，也会命中弹窗下方变暗的按钮。
        patch = source[dy:dy + h, dx:dx + w]
        if cv2.absdiff(patch, template).mean() <= 30:
            matches.append((x + dx, y + dy, w, h))
    return matches


def _one(image, rule):
    matches = _matches(image, rule)
    return matches[0] if len(matches) == 1 else None


def _tabs(image):
    """三个文字都须可辨，且恰好一栏选中。返回选中栏和通知文字的当前位置。"""
    selected = []
    notice = None
    for name, bright, dark in _TABS:
        on, off = _one(image, bright), _one(image, dark)
        if bool(on) == bool(off):
            return None
        if on:
            selected.append(name)
        if name == '通知':
            notice = on or off
    return (selected[0], notice) if len(selected) == 1 else None


class BigGodWelfare:
    def __init__(self, task):
        self.task = task
        self.reward = deepcopy(GlobalGameAssets.I_UI_REWARD)

    def _wait(self, stage, probe, *, stable=0.35, timeout=8, optional=False, recover_home=False):
        """仅成功换肤后重开一次识别窗口，仍受本轮福利总时限约束。"""
        deadline = min(self.deadline, time.monotonic() + timeout)
        previous = since = None
        while time.monotonic() < deadline:
            image = self.task.screenshot()
            result = probe(image)
            now = time.monotonic()
            if now >= deadline:
                break
            if recover_home and result is None and refresh_unknown_courtyard(
                    self.task, min(15, self.deadline - now)):
                recover_home = False
                previous = since = None
                deadline = min(self.deadline, time.monotonic() + timeout)
                continue
            if result is None or result != previous:
                previous, since = result, now
            elif now - since >= stable:
                return result
            time.sleep(0.15)
        if not optional or time.monotonic() >= self.deadline:
            raise GameStuckError(f'大神签到超时，未确认{stage}')

    def _tap(self, roi, name):
        x, y = BaseAtom().coord_list(roi)
        self.task.device.click(x, y, control_name=name)

    def _courtyard(self, image):
        return (self.task.ui_page_appear(page_main)
                and not self.task.appear([GlobalGameAssets.I_UI_CONFIRM, GlobalGameAssets.I_UI_SURE,
                                          self.task.I_CANCEL, RestartAssets.I_LOGIN_SCROOLL_CLOSE, self.reward])
                and not _one(image, A.I_YAO_CLOSE) and not _tabs(image))

    def _entrance(self, image):
        if image.shape[:2] not in ((720, 1280), (720, 1276)) or not self._courtyard(image):
            return None
        if image.shape[1] == 1276:
            # 标注图右侧比标准截图短 4 像素。保留左侧入口原点，不拉伸模板。
            image = cv2.copyMakeBorder(image, 0, 0, 0, 4, cv2.BORDER_CONSTANT)
        button = panel_button(image, 'yao')
        if button:
            return button.name, tuple(button.roi_front)

    def _open_yao(self):
        entrance = self._wait('庭院曜入口', self._entrance, recover_home=True)
        name, roi = entrance
        for attempt in range(3):
            if attempt:
                self._wait('原庭院曜入口', lambda image: entrance if self._entrance(image) == entrance else None,
                           stable=2)
            logger.info(f'曜入口 {name}，点击范围 {roi}')
            self._tap(roi, name)
            self.task.ui_current = None
            tabs = self._wait('曜页签', _tabs, timeout=6, optional=True)
            if tabs:
                return tabs
        raise GameStuckError('点击曜三次后仍未确认日常、活动、通知页签')

    def _open_center(self, tabs):
        if tabs[0] != '通知':
            self._tap(tabs[1], A.I_YAO_NOTICE_UNSELECTED.name)

        previous = None

        def notice(image):
            nonlocal previous
            current = _tabs(image)
            if not current or current[0] != '通知':
                previous = None
                return None
            # 滚动中即使还没有完整卡片，也不能因连续空匹配而补滑。
            sample = image[171:572:8, 265:1024:8]
            moving = previous is not None and cv2.absdiff(sample, previous).mean() > 5
            previous = sample.copy()
            return None if moving else _matches(image, A.I_YAO_WELFARE)

        for attempt in range(7):
            banners = self._wait('选中的通知页及稳定列表', notice, stable=0.8)
            if len(banners) == 1:
                self._tap(banners[0], A.I_YAO_WELFARE.name)
                return
            if banners or attempt == 6:
                break
            # 向下浏览列表，手指在通知内容区内由下向上滑。
            self.task.swipe(A.S_YAO_NOTICES, duration=0.3)
        raise GameStuckError('曜通知中未找到唯一的大神福利中心入口')

    def _center(self, image):
        if _one(image, self.reward) or not _one(image, A.I_BIG_GOD_CENTER):
            return None
        # 每天可领每日，满 3、5、7 天时第二行还会出现每周奖励。以当前按钮为准。
        daily = _matches(image, A.I_BIG_GOD_DAILY)
        weekly = _matches(image, A.I_BIG_GOD_WEEKLY)
        if not daily and not weekly:
            return None
        close = _one(image, A.I_BIG_GOD_CENTER_CLOSE)
        if not close:
            return None
        claims = sorted(_matches(image, A.I_BIG_GOD_CLAIM), key=lambda box: (box[1], box[0]))
        return close, claims

    def _claim_all(self):
        previous = []

        def refreshed(image):
            current = self._center(image)
            if current and previous and len(current[1]) >= len(previous):
                # 按钮减少时，下一行可能上移至同一位置。原列表未刷新时不重复提交。
                last = previous[0]
                if any(abs(x - last[0]) < 8 and abs(y - last[1]) < 8 for x, y, _, _ in current[1]):
                    return None
            return current

        while True:
            close, claims = self._wait('福利中心及领奖列表刷新', refreshed, stable=1)
            if not claims:
                self._tap(close, A.I_BIG_GOD_CENTER_CLOSE.name)
                return
            logger.info(f'福利中心检测到 {len(claims)} 个领奖按钮')
            previous = claims
            self._tap(claims[0], A.I_BIG_GOD_CLAIM.name)
            self._wait('获得奖励弹窗', lambda image: _one(image, self.reward), stable=0.15)
            self.task.click(A.C_BIG_GOD_REWARD_DISMISS)

    def _return_to_main(self):
        def notice_close(image):
            tabs = _tabs(image)
            if tabs and tabs[0] == '通知' and not _one(image, A.I_BIG_GOD_CENTER):
                return _one(image, A.I_YAO_CLOSE)

        close = self._wait('福利中心关闭并返回通知页', notice_close)
        self._tap(close, A.I_YAO_CLOSE.name)
        self._wait('曜关闭并返回庭院', lambda image: self._courtyard(image) or None, recover_home=True)
        self.task.ui_current = page_main

    def run(self):
        if not self.task.ui_goto_page(page_main, skip_first_screenshot=False):
            raise GameStuckError('大神签到后无法返回庭院，停止领取游戏内福利')
        self.deadline = time.monotonic() + 90
        tabs = self._open_yao()
        self._open_center(tabs)
        self._claim_all()
        self._return_to_main()
        logger.info('大神签到结束，已确认回到庭院')
