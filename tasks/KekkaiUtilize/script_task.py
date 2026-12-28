# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
import random
import re
import time
from copy import copy
from dataclasses import dataclass, field
from datetime import timedelta, datetime

from module.atom.image import RuleImage
from module.atom.ocr import RuleOcr
from module.base.click_policy import SUBMIT
from module.base.timer import Timer
from module.base.ui_transition import TransitionTimeout
from module.device.control import timed_taps
from module.exception import GameStuckError, TaskEnd
from module.logger import logger
from tasks.Component.ReplaceShikigami.replace_shikigami import ReplaceShikigami
from tasks.GameUi.page import page_realm, page_guild, page_main
from tasks.KekkaiUtilize.assets import KekkaiUtilizeAssets
from tasks.KekkaiUtilize.card_recognition import find_cards
from tasks.KekkaiUtilize.config import UtilizeRule, SelectFriendList
from tasks.KekkaiUtilize.friend_list import (
    card_column_empty, list_unchanged, nickname_mask, nickname_mask_changed, rows_changed,
    black_nickname_column, nickname_outline, same_outline, scrollbar_hidden, scrollbar_pressed, scrollbar_y,
)
from tasks.KekkaiUtilize.gestures import page_path, scrollbar_path
from tasks.Utils.config_enum import ShikigamiClass
from tasks.GameUi.game_ui import GameUi


TAIKO_PRIORITY = 67
TAIKO_MAX = 76
FISH_MAX = 151
LIST_STABLE_SECONDS = 0.5
KNOB_NEAR_BOTTOM = 500  # 实图最下方圆心 y≈524，留出约 24 像素。
KNOB_RESPONSE_SECONDS = 3  # 游戏可能在手势结束后才开始移动圆钮。
PAGE_RESPONSE_SECONDS = 3


NAME_COLUMN = (330, 165, 197, 439)


@dataclass(frozen=True)
class FriendCard:
    name: str
    card: RuleImage
    reward: tuple[str, int]
    outline: object = field(default=None, compare=False, repr=False)


class ScriptTask(GameUi, ReplaceShikigami, KekkaiUtilizeAssets):
    """结界蹭卡"""

    uses_task_click_timing = True
    _page_names = None
    O_FRIEND_NAMES = RuleOcr(roi=NAME_COLUMN, area=NAME_COLUMN, mode="Full", method="Default",
                             keyword="", name="utilize_friend_names")

    @timed_taps(0.06, 0.12)
    def run(self):
        con = self.config.kekkai_utilize.utilize_config

        # 育成界面去蹭卡
        utilized = self.check_utilize_add()
        # 查看育成满级
        self.check_max_lv(con.shikigami_class)
        # 检查蹭卡收获
        if con.is_utilize_harvest:
            self.check_utilize_harvest()
        # 收体力盒子或者是经验盒子
        self.check_box_ap_or_exp()
        # 收取寮资金和体力
        self.check_guild_ap_or_assets()

        if utilized:
            self.set_next_run(task='KekkaiUtilize', finish=True)
        raise TaskEnd

    def check_utilize_add(self) -> bool:
        self.ui_goto_page(page_realm)

        attempts = 0
        while True:
            # 每次寄养后回育成界面确认是否成功，包括最后一次尝试。
            self.realm_goto_grown()
            if not self.appear(self.I_UTILIZE_ADD):
                # OCR 读不到倒计时也会返回零。只用正值确认寄养，不用它计算下次计划。
                remaining_time = self.O_UTILIZE_RES_TIME.ocr(self.device.image)
                if not isinstance(remaining_time, timedelta) or remaining_time <= timedelta(0):
                    raise GameStuckError('未识别到寄养剩余时间')
                logger.info(f'蹭卡剩余时间: {remaining_time}')
                return True
            if attempts >= 2:
                self.push_notify(content='两次尝试均未完成寄养，5分钟后重试')
                self.set_next_run(task='KekkaiUtilize', success=False, server=False,
                                  target=datetime.now() + timedelta(minutes=5))
                return False
            attempts += 1
            if self.grown_goto_utilize():
                con = self.config.kekkai_utilize.utilize_config
                self.run_utilize(con.shikigami_class, con.shikigami_order)
            self.ui_goto_page(page_realm)

    def check_max_lv(self, shikigami_class: ShikigamiClass = ShikigamiClass.N):
        """
        在结界界面，进入式神育成，检查是否有满级的，如果有就换下一个
        退出的时候还是结界界面
        :return:
        """
        self.realm_goto_grown()
        self.ui_click_until_disappear(self.I_RS_SMART_EXCHANGE)
        # if self.appear(self.I_RS_LEVEL_MAX):
        #     # 存在满级的式神
        #     logger.info('存在满级式神并替换')
        #     self.unset_shikigami_max_lv()
        #     self.switch_shikigami_class(shikigami_class)
        #     self.set_shikigami(shikigami_order=7, stop_image=self.I_RS_NO_ADD)
        # else:
        #     logger.info('没有满级式神')
        # if self.detect_no_shikigami():
        #     logger.warning('没有任何式神育成房间')
        #     self.switch_shikigami_class(shikigami_class)
        #     self.set_shikigami(shikigami_order=7, stop_image=self.I_RS_NO_ADD)
        # 进入寮结界
        self.ui_goto_page(page_realm)

    def recive_guild_ap_or_assets(self):
        for i in range(1, 5):
            # 在寮的主界面 检查是否有收取体力或者是收取寮资金
            if self.check_guild_ap_or_assets():
                logger.info(f'[寄养] 第 {i} 次检查已确认寮收获')
                return
            else:
                logger.warning(f'第[{i}]次检查寮收获失败')
                self.ui_goto_page(page_main)

    def check_guild_ap_or_assets(self, ap_enable: bool = True, assets_enable: bool = True) -> bool:
        """
        在寮的主界面 检查是否有收取体力或者是收取寮资金
        如果有就顺带收取
        :return:
        """
        if not self.ui_goto_page(page_guild):
            return False
        step = self.ui_step('检查寮收获', SUBMIT, timeout=15)
        collected = False
        assets_opened = assets_claimed = False
        idle = step.started
        while True:
            now = step.frame()
            if self.appear(self.I_UI_REWARD, threshold=0.6):
                self.ui_dismiss_reward(timeout=step.remaining())
                if assets_opened:
                    assets_claimed = True
                idle = step.check()
                continue
            if now - idle >= 2:
                return False
            if self.ui_dialog_visible():
                continue
            if collected and not self.appear(self.I_GUILD_AP):
                step.finish()
                return True
            if self.appear(self.I_GUILD_EXPAND):
                self.ui_transition(self.I_GUILD_EXPAND, lambda: not self.appear(self.I_GUILD_EXPAND),
                                   timeout=step.remaining())
            elif assets_enable and self.appear(self.I_GUILD_ASSETS_RECEIVE):
                if assets_claimed:
                    continue
                self.ui_transition(self.I_GUILD_ASSETS_RECEIVE,
                                   lambda: self.appear(self.I_UI_REWARD, threshold=0.6)
                                   or not self.appear(self.I_GUILD_ASSETS_RECEIVE),
                                   policy=SUBMIT, timeout=step.remaining())
                assets_claimed = True
            elif assets_enable and not assets_opened and not assets_claimed and self.appear(
                    self.I_GUILD_ASSETS, threshold=0.6):
                # 保留原来的低阈值识别，提交时复核同一位置。
                if not step.submit(self.I_GUILD_ASSETS):
                    continue
                assets_opened = True
            elif assets_opened and not assets_claimed:
                # 资金确认框可能慢于体力图标出现，不能同时发起两次领取。
                continue
            elif ap_enable and not collected and self.appear(self.I_GUILD_AP):
                try:
                    # 三秒只等体力回执，奖励层由外层在本轮剩余时间内关闭。
                    self.ui_transition(self.I_GUILD_AP, lambda: self.appear(self.I_UI_REWARD, threshold=0.6),
                                       policy=SUBMIT, require_input=True, timeout=min(3, step.remaining()),
                                       guard=lambda: not self.appear(self.I_GUILD_ASSETS_RECEIVE))
                except TransitionTimeout:
                    return False
                collected = True
            else:
                continue
            idle = step.check()

    def check_box_ap_or_exp(self):
        """
        收体力盒子或者是经验盒子
        """
        # 先是体力盒子
        def _check_ap_box():
            # 点击盒子
            timer_ap = Timer(6)
            timer_ap.start()
            while 1:
                self.screenshot()

                if self.appear(self.I_UI_REWARD):
                    while 1:
                        self.screenshot()
                        if not self.appear(self.I_UI_REWARD):
                            break
                        if self.appear_then_click(self.I_UI_REWARD, self.C_UI_REWARD, interval=1, threshold=0.6):
                            continue
                    logger.info('奖励盒子')
                    break

                if self.appear_then_click(self.I_BOX_AP, interval=1):
                    continue
                if self.appear_then_click(self.I_AP_EXTRACT, interval=2):
                    continue
                if timer_ap.reached():
                    logger.warning('提取体力盒超时')
                    break

        # 经验盒子
        def _check_exp_box():
            time_exp = Timer(2)
            time_exp.start()
            while 1:
                self.screenshot()
                # 如果出现结界皮肤， 表示收取好了
                if self.appear(self.I_REALM_SHIN) and not self.appear(self.I_BOX_EXP, threshold=0.6):
                    break
                # 如果出现收取确认，表明进入到了有满级的
                if self.appear(self.I_UI_SURE):
                    self.screenshot()
                    if not self.appear(self.I_CANCEL):
                        logger.debug('没有取消按钮')
                        continue
                    while 1:
                        self.screenshot()
                        if not self.appear(self.I_UI_SURE):
                            break
                        if self.appear_then_click(self.I_UI_SURE, interval=1):
                            continue
                    break

                # if self.appear(self.I_EXP_EXTRACT):
                #     # 如果达到今日领取的最大，就不领取了
                #     cur, res, totol = self.O_BOX_EXP.ocr(self.device.image)
                #     if cur == res == totol == 0:
                #         continue
                #     if cur == totol and cur + res == totol:
                #         logger.info('经验盒已达最大不收集')
                #         break
                if self.appear_then_click(self.I_BOX_EXP, threshold=0.6, interval=1):
                    continue
                if self.appear_then_click(self.I_EXP_EXTRACT, interval=1):
                    break

                if time_exp.reached():
                    logger.warning('提取经验盒超时')
                    break

        self.screenshot()
        box_ap = self.appear(self.I_BOX_AP)
        box_exp = self.appear(self.I_BOX_EXP, threshold=0.6) or self.appear(self.I_BOX_EXP_MAX, threshold=0.6)
        if box_ap:
            _check_ap_box()
            logger.info('提取体力盒完成')
            self.ui_goto_page(page_realm)
        if box_exp:
            _check_exp_box()
            logger.info('提取经验盒完成')

    def check_utilize_harvest(self) -> bool:
        """
        在寮结界界面检查是否有收获
        :return: 如果没有返回False, 如果有就收菜返回True
        """
        self.screenshot()
        appear = self.appear(self.I_UTILIZE_EXP)
        if not appear:
            logger.info('没有利用收获')
            return False

        # 收获
        self.ui_get_reward(self.I_UTILIZE_EXP)
        return True

    def realm_goto_grown(self):
        """
        进入式神育成界面
        :return:
        """
        while 1:
            self.screenshot()

            if self.in_shikigami_growth():
                break

            if self.appear_then_click(self.I_SHI_GROWN, interval=1):
                continue
        logger.info('进入式神育成')

    def grown_goto_utilize(self):
        """
        从式神育成界面到 蹭卡界面
        :return:
        """
        self.screenshot()
        if not self.appear(self.I_UTILIZE_ADD):
            logger.info('[寄养] 当前没有加成')
            return False

        while 1:
            self.screenshot()

            # 面板已打开时，背景里的加号仍可能匹配成功。
            if self._active_friend_list() is not None or self.appear(self.I_U_ENTER_REALM):
                break
            if self.appear_then_click(self.I_UTILIZE_ADD, interval=2):
                continue
        logger.info('[寄养] 打开寄养列表')
        return True

    def _active_friend_list(self) -> SelectFriendList | None:
        friends = self.appear(self.I_UTILIZE_FRIEND_GROUP)
        zones = self.appear(self.I_UTILIZE_ZONES_GROUP)
        if friends == zones:
            return None
        return SelectFriendList.SAME_SERVER if friends else SelectFriendList.DIFFERENT_SERVER

    def _wait_friend_list_stable(self, group: SelectFriendList, *, switch=False, before_swipe=None) -> bool:
        """翻页要先确认昵称区有变化，再确认名单和卡片稳定半秒。未翻动返回 False。"""
        deadline = time.monotonic() + 15
        next_click = 0
        anchor = None
        anchor_changed = False
        stable_since = 0
        while time.monotonic() < deadline:
            self.screenshot()
            active = self._active_friend_list()
            now = time.monotonic()
            if now >= deadline:
                break
            if active != group:
                anchor = None
                if switch and active is not None and now >= next_click:
                    tab = (self.I_UTILIZE_FRIEND_GROUP if group == SelectFriendList.SAME_SERVER
                           else self.I_UTILIZE_ZONES_GROUP)
                    self.click(tab)
                    next_click = now + 1.5
                time.sleep(0.25)
                continue

            changed = before_swipe is None or rows_changed(before_swipe, self.device.image)
            # 旧画面、回弹和只刷新了卡片的画面都不能作为翻页成功的依据。
            if anchor is None or changed != anchor_changed or not list_unchanged(anchor, self.device.image):
                anchor = self.device.image.copy()
                anchor_changed = changed
                stable_since = now
            required = LIST_STABLE_SECONDS if changed else PAGE_RESPONSE_SECONDS
            remaining = stable_since + required - now
            if remaining <= 0:
                return changed
            time.sleep(min(0.25, remaining))
        raise GameStuckError(f'寄养列表未能稳定显示 {group.value}')

    def _drag_cross_server_knob(self, start_y: int) -> int:
        """发出一次下拖，等游戏响应后返回最新的稳定圆心。"""
        # 起点本就在底部时，旧画面也符合位置条件，先等游戏响应。
        before = self.device.image.copy() if start_y >= KNOB_NEAR_BOTTOM else None
        self.device.swipe_path(scrollbar_path(self.S_U_END, start_y), control_name=self.S_U_END.name)
        released_at = time.monotonic()
        deadline = released_at + 15
        anchor = None
        anchor_y = start_y
        stable_since = 0
        while time.monotonic() < deadline:
            self.screenshot()
            image = self.device.image
            on_cross_server = self._active_friend_list() == SelectFriendList.DIFFERENT_SERVER
            y = scrollbar_y(image) if on_cross_server else None
            now = time.monotonic()
            if now >= deadline:
                break
            if y is None or scrollbar_pressed(image):
                # 暂时丢失、仍按住或页签不明时不能补拖或切栏。
                anchor = None
                time.sleep(0.25)
                continue
            near_bottom = y >= KNOB_NEAR_BOTTOM
            moved = abs(y - anchor_y) > 2 or near_bottom != (anchor_y >= KNOB_NEAR_BOTTOM)
            if anchor is None or moved or not list_unchanged(anchor, image):
                anchor, anchor_y, stable_since = image.copy(), y, now
            if before is not None and (abs(y - start_y) > 2 or not list_unchanged(before, image)):
                before = None
            # 每次移动重新计时。到位后只需半秒，未响应或停在半路时等足观察期。
            required = LIST_STABLE_SECONDS if near_bottom and before is None else KNOB_RESPONSE_SECONDS
            remaining = stable_since + required - now
            if remaining <= 0:
                logger.debug(f'跨区圆钮 y={start_y} → {y}，拖动结束后等待 {now - released_at:.2f} 秒')
                return y
            time.sleep(min(0.25, remaining))
        raise GameStuckError('跨区刷新未能确认圆钮松开并稳定')

    def _refresh_cross_server_list(self) -> None:
        """只在跨区切栏刷新前下拖圆钮，初始位置不能说明名单已翻到底。"""
        group = SelectFriendList.DIFFERENT_SERVER
        if self._active_friend_list() != group:
            raise GameStuckError('未确认跨区页签，停止刷新')
        y = scrollbar_y(self.device.image)
        if y is None:
            # 短列表可能没有滚动条。仅在轨道隐藏且确实无法翻页时放行。
            if scrollbar_hidden(self.device.image) and not self._move_friend_list(group, reverse=False):
                return
            raise GameStuckError('未识别到寄养列表滚动条圆钮')
        for _ in range(2):
            y = self._drag_cross_server_knob(y)
            if y >= KNOB_NEAR_BOTTOM:
                return
        raise GameStuckError('跨区刷新未确认圆钮到达底部附近')

    def _open_friend_list(self, group: SelectFriendList) -> None:
        self._page_names = None
        self._wait_friend_list_stable(group, switch=True)
        if group == SelectFriendList.DIFFERENT_SERVER:
            self._refresh_cross_server_list()
            self._wait_friend_list_stable(SelectFriendList.SAME_SERVER, switch=True)
            self._wait_friend_list_stable(group, switch=True)

    def run_utilize(self, shikigami_class: ShikigamiClass = ShikigamiClass.N,
                    shikigami_order: int = 7) -> bool:
        logger.hr('开始寄养')
        if not self._select_optimal_resource_card():
            return False
        # 沿用刚读到目标收益的这一帧，不再等待或重复读取。
        if not self.appear_then_click(self.I_U_ENTER_REALM, interval=None):
            logger.warning('找不到进入结界按钮')
            return False

        wait_timer = Timer(20)
        wait_timer.start()
        while 1:
            self.screenshot()
            if self.appear(self.I_U_ADD_1) or self.appear(self.I_U_ADD_2):
                logger.debug('出现进入好友结界按钮')
                break
            if self.appear(self.I_CHECK_FRIEND_REALM_1):
                self.wait_until_stable(self.I_CHECK_FRIEND_REALM_1)
                logger.debug('出现进入好友结界按钮')
                break
            if self.appear(self.I_CHECK_FRIEND_REALM_3):
                self.wait_until_stable(self.I_CHECK_FRIEND_REALM_3)
                logger.debug('出现进入好友结界按钮')
                break
            if wait_timer.reached():
                self.save_image(wait_time=0, push_flag=False, content='进入好友结界超时', image_type='png')
                logger.warning('出现好友结界超时')
                return False
            if self.appear_then_click(self.I_CHECK_FRIEND_REALM_2, interval=1.5):
                logger.info('Click too fast to enter the friend\'s realm pool')
                continue
        logger.info('[寄养] 已进入好友结界')

        # 判断好友的有两个位置还是一个坑位
        stop_image = None
        self.screenshot()
        if self.appear(self.I_U_ADD_1):  # 右侧第一个有（无论左侧有没有）
            logger.debug('右侧有一个')
            stop_image = self.I_U_ADD_1
        elif self.appear(self.I_U_ADD_2) and not self.appear(self.I_U_ADD_1):  # 右侧第二个有 但是最左边的没有，这表示只留有一个坑位
            logger.debug('右侧有两个')
            stop_image = self.I_U_ADD_2
        if not stop_image:
            # 没有坑位可能是其他人的手速太快了抢占了
            self.save_image(content='没有坑位了', wait_time=0, push_flag=False, image_type='png')
            logger.warning('没有坑位可能是其他人的手速太快了抢占了')
            return False
        # 切换式神的类型
        self.switch_shikigami_class(shikigami_class)
        # 上式神
        self.set_shikigami(shikigami_order, stop_image)
        return True

    def _select_optimal_resource_card(self) -> bool:
        """合并好友和跨区收益。只有优先资源达到满收益时才提前寄养。"""
        rule = self.config.kekkai_utilize.utilize_config.utilize_rule
        targets = {self.I_U_FISH_6: '斗鱼'}
        if rule == UtilizeRule.TAIKO:
            targets.update({self.I_U_TAIKO_5: '太鼓', self.I_U_TAIKO_6: '太鼓'})
            perfect = ('太鼓', TAIKO_MAX)
        elif rule == UtilizeRule.FISH:
            perfect = ('斗鱼', FISH_MAX)
        else:
            raise ValueError(f'未知的蹭卡类型 {rule}')

        # 先完成好友栏全部记录，才进入跨区触发拖底、切回好友、再切跨区的刷新。
        records = {}
        pages = {}
        for group in (SelectFriendList.SAME_SERVER, SelectFriendList.DIFFERENT_SERVER):
            self._open_friend_list(group)
            logger.info(f'[寄养] 扫描{group.value}，优先寻找{perfect[0]}，目标收益 {perfect[1]}')
            records[group] = []
            for entry in self._scan_cards(group, targets, pages):
                records[group].append(entry)
                if entry.reward == perfect:
                    return self._record_selection(entry.reward)
                if rule == UtilizeRule.TAIKO and entry.reward == ('太鼓', TAIKO_PRIORITY):
                    # 同屏已定位的候选也要立即收窄，后续翻页和跨区沿用本轮筛选。
                    targets.pop(self.I_U_FISH_6, None)
                    targets.pop(self.I_U_TAIKO_5, None)

        rewards = [entry.reward for entries in records.values() for entry in entries]
        if rule == UtilizeRule.TAIKO and ('太鼓', TAIKO_PRIORITY) in rewards:
            best = ('太鼓', TAIKO_PRIORITY)
        else:
            fish = [value for kind, value in rewards if kind == '斗鱼']
            if not fish:
                return False
            best = ('斗鱼', max(fish))

        # 回找独立于扫描筛选，首张 67 可能是五星太鼓。
        logger.info(f'[寄养] 共记录 {len(rewards)} 个候选，回找{best[0]}，收益 {best[1]}')
        for group in reversed(records):
            wanted = [entry for entry in records[group] if entry.reward == best]
            if not wanted:
                continue
            reverse = group == SelectFriendList.DIFFERENT_SERVER
            if not reverse:
                self._open_friend_list(group)
            if self._find_recorded_friend(group, wanted, reverse=reverse, limit=pages[group] + 2):
                return self._record_selection(best)
        logger.warning('未能重新找到记录的最高收益，放弃本次寄养')
        return False

    def _friend_names(self, group):
        """每页只识别一次，空结果也复用。切栏或确认翻页时失效。"""
        if self._page_names is not None:
            return self._page_names
        self._name_mask = nickname_mask(self.device.image)
        image = self.device.image
        if group == SelectFriendList.DIFFERENT_SERVER:
            # 保留设备原图供卡面、选中状态和翻页检查使用。
            image = image.copy()
            x, y, w, h = NAME_COLUMN
            image[y:y+h, x:x+w] = black_nickname_column(image[y:y+h, x:x+w])
        # 昵称框相对裁剪区定位。同一行被分开的文字按横坐标拼回全名。
        parts = []
        for result in self.O_FRIEND_NAMES.detect_and_ocr(image):
            text = (result.ocr_text or '').strip()
            if text:
                y = NAME_COLUMN[1] + round(float(result.box[:, 1].mean()))
                parts.append((y, int(result.box[:, 0].min()), text))
        rows = []
        for y, x, text in sorted(parts):
            if not rows or y - rows[-1][0] > 12:
                rows.append((y, []))
            rows[-1][1].append((x, text))
        self._page_names = [(y, ''.join(text for _, text in sorted(row))) for y, row in rows]
        return self._page_names

    @staticmethod
    def _row_name(names, area):
        center = area[1] + area[3] // 2
        matches = [name for y, name in names if abs(y - center) <= 40]
        return matches[0] if len(matches) == 1 else ''

    def _read_friend_card(self, group, card, area, kind, name, *, reselect=False, expected_outline=None):
        if nickname_mask_changed(self._name_mask, self.device.image):
            return None
        cross_server = group == SelectFriendList.DIFFERENT_SERVER
        outline = nickname_outline(self.device.image, area, cross_server=cross_server)
        click = copy(self.C_SELECT_CARD)
        click.roi_front = area
        self.click(click)
        for delay in ((0.56, 0.68), (0.75, 0.88)):
            time.sleep(random.uniform(*delay))
            self.screenshot()
            if self._active_friend_list() != group:
                raise GameStuckError('寄养选卡时好友页签发生变化')
            if not self._card_selected(area):
                continue
            # 只比较文字轮廓，不再调用昵称 OCR。名单变化时旧行号已不可靠。
            if nickname_mask_changed(self._name_mask, self.device.image):
                continue
            if reselect:
                if expected_outline is not None and not same_outline(
                        expected_outline, nickname_outline(self.device.image, area, cross_server=cross_server)):
                    continue
                # 点击期间卡片可能刷新，不能仅凭相同资源和数字认定仍是原卡。
                if not any(abs(box[1] - area[1]) <= 8
                           for _, box in find_cards(self.device.image, (card,))):
                    continue
            reward = self.check_card_num()
            if reward[0] == kind and reward[1] > 0:
                identity = '已识别' if name else ('仅轮廓' if outline is not None else '无法确认')
                logger.info(f'[寄养] {group.value} 候选 {card.name}，{kind}收益 {reward[1]}，昵称{identity}')
                return FriendCard(name, card, reward, outline)
        logger.warning(f'未确认 {card} 的选中行、昵称或收益，跳过')
        return None

    def _scan_cards(self, group, targets, pages):
        """只在开栏或滑动后已经稳定的最后一帧定位卡片。"""
        timer = Timer(300).start()
        # 每次扫栏独立去重，跨区同名好友和最终回选不受影响。
        recorded = set()
        pages[group] = 0
        while True:
            pages[group] += 1
            if timer.reached():
                raise GameStuckError('寄养列表扫描超时')
            cards = find_cards(self.device.image, targets)
            if not cards and card_column_empty(self.device.image):
                return
            names = self._friend_names(group) if cards else []
            for card, area in cards:
                if timer.reached():
                    raise GameStuckError('寄养列表扫描超时')
                if card not in targets:
                    continue
                name = self._row_name(names, area)
                if (name, card) in recorded:
                    continue
                entry = self._read_friend_card(group, card, area, targets[card], name)
                if entry:
                    if entry.name:
                        recorded.add((entry.name, entry.card))
                    yield entry
            if not self._move_friend_list(group, reverse=False):
                return

    def _find_recorded_friend(self, group, wanted, *, reverse, limit):
        """优先按昵称和轮廓定位，身份信息缺失时逐行复核同种同星卡的实际收益。"""
        timer = Timer(300).start()
        cards = {entry.card for entry in wanted}
        kind, value = wanted[0].reward
        for page in range(1, limit + 1):
            if timer.reached():
                raise GameStuckError('寄养好友回找超时')
            if not reverse and card_column_empty(self.device.image):
                logger.info(f'[寄养] {group.value} 回找第 {page} 页卡列为空，结束该栏')
                return False
            names = self._friend_names(group)
            for card, area in find_cards(self.device.image, cards):
                name = self._row_name(names, area)
                expected = None
                if not name or not any(e.card == card and e.name == name for e in wanted):
                    outline = nickname_outline(self.device.image, area, cross_server=reverse)
                    expected = next((e.outline for e in wanted if e.card == card
                                     and same_outline(e.outline, outline)), None)
                    if expected is not None:
                        logger.info(f'[寄养] {group.value} 第 {page} 页昵称轮廓匹配，复核收益')
                    elif any(e.card == card and (not e.name or not name)
                             and (e.outline is None or outline is None) for e in wanted):
                        logger.info(f'[寄养] {group.value} 第 {page} 页昵称信息不足，按 {card.name} 复核收益')
                    else:
                        continue
                entry = self._read_friend_card(group, card, area, kind, name, reselect=True,
                                               expected_outline=expected)
                if entry and entry.reward == (kind, value):
                    return True
            if page == limit:
                break
            if not self._move_friend_list(group, reverse=reverse):
                return False
        logger.warning(f'[寄养] {group.value} 回找 {limit} 页未命中，结束该栏')
        return False

    def _card_selected(self, area) -> bool:
        # 滑动后行位置并不固定，按当前卡片高度定位右边的紫色选中条。
        _, y, _, h = area
        for template in (self.I_SELECT_REALM_ON_1, self.I_SELECT_REALM_ON_2,
                         self.I_SELECT_REALM_ON_3, self.I_SELECT_REALM_ON_4):
            marker = copy(template)
            marker.roi_front = template.roi_front.copy()
            marker.roi_back = (template.roi_back[0], y - 16, template.roi_back[2], h + 32)
            if self.appear(marker):
                return True
        return False

    def _record_selection(self, reward) -> bool:
        message = f'选中寄养 {reward[0]}，收益 {reward[1]}'
        logger.info(message)
        self.save_image(push_flag=False, wait_time=0, content=message)
        return True

    def _move_friend_list(self, group, *, reverse: bool) -> bool:
        """比较滑动前和稳定后的列表，连续两次不动才视为到达列表边界。"""
        name = 'utilize_reverse' if reverse else 'utilize_next'
        linear = self.config.script.device.control_method.lower() == 'adb'
        for _ in range(2):
            before = self.device.image.copy()
            path = page_path(self.S_U_UP, reverse=reverse, linear=linear)
            self.device.swipe_path(path, control_name=name)
            if self._wait_friend_list_stable(group, before_swipe=before):
                self._page_names = None
                self.device.click_record_clear()
                return True
        return False

    def check_card_num(self) -> tuple[str, int]:
        """读取当前选中行的详情，避免把多个数字片段拼成 67、76 或 151。"""
        raw_text = self.O_CARD_NUM.ocr(self.device.image) or ''
        fish = any(c in raw_text for c in '体カ力')
        taiko = any(c in raw_text for c in '勾玉')
        numbers = re.findall(r'\d+', raw_text)
        if fish == taiko or len(numbers) != 1 or '-' in raw_text:
            logger.warning(f'结界卡收益识别失败 {raw_text!r}')
            return 'unknown', 0
        value = int(numbers[0])
        # 勾玉达到 67 后只有 67 和 76 两档，中间数值需要重新识别。
        valid = 0 < value <= FISH_MAX if fish else (0 < value <= TAIKO_PRIORITY or value == TAIKO_MAX)
        if not valid:
            logger.warning(f'结界卡收益异常 {raw_text!r}')
            return 'unknown', 0
        return ('斗鱼' if fish else '太鼓'), value


if __name__ == "__main__":
    from module.config.config import Config

    c = Config('du')
    t = ScriptTask(c)
    t.check_box_ap_or_exp()
