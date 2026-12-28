# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
from copy import copy
from datetime import time
from enum import Enum
from time import sleep
from time import monotonic
import random

import numpy as np
from cached_property import cached_property

from module.base.click_policy import SUBMIT, keep_original_clicks
from module.base.timer import Timer
from module.base.ui_transition import StableObservation, TransitionTimeout
from module.exception import GameStuckError
from module.logger import logger, runtime_log
from tasks.BondlingFairyland.assets import BondlingFairylandAssets
from tasks.Component.GeneralBattle.assets import GeneralBattleAssets
from tasks.Component.GeneralInvite.assets import GeneralInviteAssets
from tasks.Component.GeneralInvite.config_invite import InviteConfig, InviteNumber, FindMode
from tasks.GameUi.courtyard_actions import refresh_unknown_courtyard
from tasks.GameUi.page import exit_list
from tasks.base_task import BaseTask


class InviteTimeout(TransitionTimeout):
    """整轮组队等待到期，不包含单次接受未确认或战斗本身的超时。"""


class FriendList(str, Enum):
    RECENT_FRIEND = 'recent_friend'
    GUILD_FRIEND = 'guild_friend'
    FRIEND = 'friend'
    OTHER_FRIEND = 'other_friend'


class RoomType(str, Enum):
    # 房间只可以两个人的： 探索
    NORMAL_2 = 'normal_2'
    # 房间可以两三个人的： 觉醒、御魂、日轮、石距（石距是单次没有锁定阵容）
    NORMAL_3 = 'normal_3'
    # 永生之海不一样
    ETERNITY_SEA = 'eternity_sea'
    # 经验妖怪和金币妖怪
    NORMAL_5 = 'normal_5'


class GeneralInvite(BaseTask, GeneralInviteAssets, BondlingFairylandAssets):
    uses_team_scene_assets = True

    @staticmethod
    def invite_wait_seconds(wait_time: time) -> int:
        return wait_time.hour * 3600 + wait_time.minute * 60 + wait_time.second

    @staticmethod
    def _invite_remaining(deadline, limit=15):
        if deadline is None:
            return limit
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise TransitionTimeout('等待队友超时')
        return min(remaining, limit)

    def team_popup_visible(self) -> bool:
        """只在组队流程检查。两种选项都会改变队伍，底层房间标志仍可能完全可见。"""
        if not self.appear(self.I_ALREADY_IN_TEAM_POPUP, threshold=0.9):
            return False
        self._room_member_checks = {}
        runtime_log.throttle('room.popup', '[组队] 已在队伍中，等待提示消失', 10)
        return True

    def run_invite(self, config: InviteConfig, is_first: bool = False, is_over: bool = True) -> bool:
        """首次邀请、补邀、进房和人数复核共用配置的等待时间。交接时只等人，不开战。"""
        runtime_log.forget('room.ready')
        logger.hr('邀请好友')
        seconds = self.invite_wait_seconds(config.wait_time)
        deadline = monotonic() + seconds
        try:
            if not self.ensure_enter(deadline=deadline):
                reason = '未进入组队房间'
            elif not self.ensure_room_type(config.invite_number):
                reason = '邀请人数超过房间容量'
            elif self._wait_for_members(config, is_first, is_over, deadline):
                return True
            else:
                reason = '等待队友时已离开房间'
        except TransitionTimeout as exc:
            reason = f'{exc}（等待上限 {seconds} 秒）'
        logger.warning(f'[组队] 队长邀请失败，{reason}')
        self.push_notify(content=f'队长邀请失败，{reason}')
        return False

    def _wait_for_members(self, config, is_first, is_over, deadline):
        required = 2 if config.invite_number == InviteNumber.TWO else 1
        interval = 20 if is_first else 30
        retry_at = monotonic() + interval
        if is_first:
            self.invite_friends(config, deadline=deadline)
        while True:
            self._invite_remaining(deadline)
            self.screenshot()
            self._invite_remaining(deadline)
            if self.team_popup_visible():
                continue
            if self.appear(self.I_MATCHING):
                return False
            if not self.is_in_room(False):
                continue
            if self.ui_dialog_visible() or self.appear(self.I_UI_REWARD):
                self._room_member_checks = {}
                continue
            if self.room_type and self.room_has_members(self.room_type, required):
                self._invite_remaining(deadline)
                runtime_log.changed('room.ready', f'[组队] 已满足 {required} 位队友要求')
                if not is_over or self.click_fire(self.room_type, required, deadline=deadline):
                    return True
                continue

            runtime_log.throttle('room.ready', '[组队] 等待队友加入')
            if monotonic() >= retry_at:
                retry_at = monotonic() + interval
                self.invite_friends(config, deadline=deadline)

    def ensure_enter(self, *, deadline=None) -> bool:
        """等到可用的组队界面，遮挡和空白帧不能启动邀请。"""
        if deadline is None:
            deadline = monotonic() + 15
        while True:
            self._invite_remaining(deadline)
            self.screenshot()
            self._invite_remaining(deadline)
            if self.team_popup_visible() or self.ui_dialog_visible() or self.appear(self.I_UI_REWARD):
                continue
            if self.appear(self.I_MATCHING):
                return False
            if self.is_in_room(False) or self.appear((self.I_ADD_2, self.I_ADD_5_4, self.I_LOCK_SEA, self.I_UNLOCK_SEA)):
                if self.room_type is not None:
                    return True
                # 入房动画中加号尚未出现，不缓存识别失败的房型。
                self.__dict__.pop('room_type', None)

    def switch_friend_tab(self, index: int, *, deadline=None):
        """保留普通、契灵和探索的页签素材，不在不同样式间交替点击。"""
        if index not in range(4):
            raise ValueError('无效的好友标签索引')
        selected = [getattr(self, f'I_FLAG_{index + 1}_ON')]
        buttons = [getattr(self, f'I_FLAG_{index + 1}_OFF')]
        if index < 2:
            prefix = ('I_SELECT_FRIEND', 'I_SELECT_KUAQU')[index]
            selected.append(getattr(self, prefix + '_ON'))
            buttons.append(getattr(self, prefix + '_OFF'))
        rgb = (self.I_HAOYOU, self.I_LIAOYOU, self.I_KUAQU, None)[index]
        if rgb is not None:
            buttons.append(rgb)

        def active():
            return self.appear(selected) or (rgb is not None and self.appear_rgb(rgb))

        return self.ui_select(buttons, active, stage='切换好友栏', timeout=self._invite_remaining(deadline),
                              guard=lambda: self._friend_panel() and self._invite_unobstructed(deadline))

    # 判断是否在房间里面
    def is_in_room(self, is_screenshot: bool = True) -> bool:
        """
        判断是否在房间里面
        :return:
        """
        if is_screenshot:
            self.screenshot()
        in_room = (self.appear(self.I_GI_IN_ROOM)
                   or self.appear(self.I_GI_EMOJI_1)
                   or self.appear(self.I_GI_EMOJI_2))
        if in_room and not self.team_popup_visible():
            if getattr(self, '_room_animation_timer', None) is None:
                self._room_animation_timer = Timer(random.uniform(3, 5)).start()
                self._room_member_checks = {}
            return True
        # if self.appear(self.I_MATCHING):
        #     return False
        self._room_animation_timer = None
        self._room_member_checks = {}
        return False

    def room_has_members(self, room_type: RoomType, required: int = 1) -> bool:
        """Confirm occupancy on the current screenshot, after entry animation.

        Teammates can join before the first screenshot: no empty-seat history
        is required. Confirm two missing-slot observations at least 0.3 seconds
        apart. An empty seat, lost room marker or absent button resets the vote.
        """
        slots = {
            RoomType.NORMAL_2: [('I_ADD_1', 'I_ADD_2')],
            RoomType.NORMAL_3: [('I_ADD_1',), ('I_ADD_2',)],
            RoomType.NORMAL_5: [('I_ADD_5_1',), ('I_ADD_5_2',),
                                ('I_ADD_5_3',), ('I_ADD_5_4',)],
            RoomType.ETERNITY_SEA: [('I_ADD_SEA',)],
        }[room_type][:required]
        key = (room_type, required)
        if not self.is_in_room(False):
            return False
        checks = self._room_member_checks
        empty_now = any(self.appear(getattr(self, name))
                        for alternatives in slots for name in alternatives)
        fire_visible = (self.appear_rgb(self.I_FIRE_SEA)
                        if room_type == RoomType.ETERNITY_SEA
                        else self.appear(self.I_FIRE, threshold=0.7))
        if (not self._room_animation_timer.reached() or empty_now
                or not fire_visible):
            checks.pop(key, None)
            return False
        now = monotonic()
        previous, count = checks.get(key, (now, 0))
        if count == 0 or now - previous >= 0.3:
            count += 1
            checks[key] = (now, count)
        return count >= 2

    def exit_room(self) -> bool:
        if not self.is_in_room():
            return False
        buttons = (self.I_BACK_YELLOW, self.I_BACK_YELLOW_SEA)
        absent = StableObservation()

        def left_or_confirming():
            if self.team_popup_visible() or self.appear(self.I_UI_REWARD):
                absent.reset()
                return False
            if self.appear(self.I_UI_SURE):
                return True
            if self.is_in_room(False) or self.ui_dialog_visible():
                absent.reset()
                return False
            # 返回和确认框之间可能有空白帧，等候延迟出现的确认框。
            return absent.matches(monotonic(), 0.75, '房间消失')

        self.ui_transition(buttons, left_or_confirming, block_dialog=False, stage='退出房间',
                           guard=lambda: self.is_in_room(False) and not self.ui_dialog_visible()
                           and not self.appear(self.I_UI_REWARD))
        if self.appear(self.I_UI_SURE):
            self.ui_transition(self.I_UI_SURE, lambda: not self.team_popup_visible()
                               and not self.appear(self.I_UI_SURE) and not self.is_in_room(False),
                               guard=lambda: not self.team_popup_visible() and not self.appear(self.I_UI_REWARD),
                               policy=SUBMIT, block_dialog=False, stage='确认退出房间')
        return True

    def click_fire(self, room_type: RoomType, required: int = 1, *, allow_solo: bool = False, deadline=None):
        """Start only after rechecking members; solo starts must be explicit."""
        fire_asset = self.I_FIRE_SEA if room_type == RoomType.ETERNITY_SEA else self.I_FIRE
        deadline = min(monotonic() + 15, deadline) if deadline is not None else monotonic() + 15
        submitted = False
        left = StableObservation()
        while True:
            self.screenshot()
            now = monotonic()
            if now >= deadline:
                raise TransitionTimeout('组队挑战未确认离开房间')
            if not self.is_in_room(False):
                if not submitted or keep_original_clicks(self):
                    return submitted
                # 房间标志会被动画和弹窗短暂遮住。按钮残留时仍等待，不再提交。
                if (self.team_popup_visible() or self.ui_dialog_visible() or self.appear(self.I_UI_REWARD)
                        or self.appear(fire_asset, threshold=0.7)):
                    left.reset()
                elif left.matches(now, 0.25, '已离开房间'):
                    return True
                continue
            left.reset()
            # 首次输入已由入场动画、人数双帧和当前帧复核保护。响应慢时只观察，不再提交挑战。
            if submitted or not self._room_animation_timer.reached():
                continue
            if not allow_solo and not self.room_has_members(room_type, required):
                runtime_log.throttle('room.ready', f'[组队] 等待确认 {required} 位队友到场')
                return False
            if self.ui_dialog_visible() or self.appear(self.I_UI_REWARD):
                self._room_member_checks = {}
                continue
            if monotonic() < deadline:
                submitted = self.appear_then_click(fire_asset, interval=1, threshold=0.7)
                if submitted:
                    logger.info('[组队] 已提交挑战，等待离开房间')

    @cached_property
    def room_type(self) -> RoomType:
        """
        只需要在队长进入的时候判断一次就可以了，任务后面之间使用

        :return:
        """
        room_type = self.check_room_type(image=self.device.image)
        logger.info(f'房间类型: {room_type}')
        return room_type

    def check_room_type(self, image: np.array = None, pre_type: RoomType = None) -> RoomType:
        """
        检查房间类型
        :param image:
        :param pre_type: 可以先指定这个类型，如果不指定，就自动检查
        :return:
        """

        def check_3(img) -> bool:
            appear = False
            if self.I_ADD_1.match(img) and self.I_ADD_2.match(img):
                appear = True
            return appear

        def check_2(img) -> bool:
            appear = False
            # 通用逻辑：没有第一个添加位，但有第二个添加位（双人房）
            if not self.I_ADD_1.match(img) and self.I_ADD_2.match(img):
                appear = True
            # 兼容探索等界面：只要检测到 I_ADD_2 且没有 I_ADD_5_4 等多人标识
            elif self.I_ADD_2.match(img) and not self.I_ADD_5_4.match(img) and not self.I_LOCK_SEA.match(img):
                appear = True
            # 兼容 BondlingFairyland 等特殊界面：只有 I_ADD_1 存在，且没有多人房标识
            elif self.I_ADD_1.match(img) and not self.I_ADD_2.match(img) and not self.I_ADD_5_4.match(img):
                appear = True
            return appear

        def check_5(img) -> bool:
            appear = False
            if self.I_ADD_5_1.match(img) and self.I_ADD_5_2.match(img) \
                    and self.I_ADD_5_3.match(img) and self.I_ADD_5_4.match(img):
                appear = True
            return appear

        def check_eternity_sea(img) -> bool:
            appear = False
            if self.I_LOCK_SEA.match(img) or self.I_UNLOCK_SEA.match(img):
                appear = True
            return appear

        room_type = None
        if pre_type is not None:
            match pre_type:
                case RoomType.NORMAL_2:
                    room_type = RoomType.NORMAL_2 if check_2(image) else None
                case RoomType.NORMAL_3:
                    room_type = RoomType.NORMAL_3 if check_3(image) else None
                case RoomType.NORMAL_5:
                    room_type = RoomType.NORMAL_5 if check_5(image) else None
                case RoomType.ETERNITY_SEA:
                    room_type = RoomType.ETERNITY_SEA if check_eternity_sea(image) else None
        if room_type:
            return room_type

        # 自动检测顺序：优先检测特殊房间，再检测普通房间
        if room_type is None and check_eternity_sea(image):
            room_type = RoomType.ETERNITY_SEA
            return room_type
        if room_type is None and check_5(image):
            room_type = RoomType.NORMAL_5
            return room_type
        if room_type is None and check_3(image):
            room_type = RoomType.NORMAL_3
            return room_type
        if room_type is None and check_2(image):
            room_type = RoomType.NORMAL_2
            return room_type

        logger.warning(f'无法识别房间类型，当前UI元素状态: ADD_1:{self.I_ADD_1.match(image)}, ADD_2:{self.I_ADD_2.match(image)}, ADD_5_4:{self.I_ADD_5_4.match(image)}')
        return room_type

    def ensure_room_type(self, friend_number: int = None) -> bool:
        """
        确认设定的邀请人数是否会超出房间的最大
        :param friend_number: 这个输入的是用户选项中的invite_number
        :return:  如果超出了，就返回False
        """
        if isinstance(friend_number, InviteNumber):
            if friend_number == InviteNumber.ONE:
                friend_number = 1
            elif friend_number == InviteNumber.TWO:
                friend_number = 2

        if friend_number == 2:
            if self.room_type == RoomType.NORMAL_2:
                # 整个房间就可以两个人，还邀请两个 这个是报错的
                logger.error('房间只能容纳一人,但邀请了两人')
                return False
            elif self.room_type == RoomType.ETERNITY_SEA:
                # 永生之海，只能邀请一个人
                logger.error('房间只能容纳一人,但邀请了两人')
                return False
            return True
        return True

    @cached_property
    def friend_class(self) -> list[str]:
        return ['好友', '最近', '跨区', '寮友', '蔡友', '路区', '察友', '区']

    def _friend_panel(self):
        return self.appear([self.I_INVITE_ENSURE, self.I_LOAD_FRIEND])

    def _invite_unobstructed(self, deadline):
        # 悬赏、商店也复用选人组件，只有组队邀请需要检测旧队伍提示。
        return deadline is None or not (self.team_popup_visible() or self.appear(self.I_UI_REWARD))

    def _friend_columns(self):
        return self.O_FRIEND_NAME_1, self.O_FRIEND_NAME_2

    def _friend_mark(self):
        return self.I_SELECTED

    def _friend_row(self, name):
        """同帧查两栏。使用完整名字和行内勾选标记，不改共享 OCR 规则。"""
        hits = []
        for source in self._friend_columns():
            x, y, w, h = source.roi
            for result in source.detect_and_ocr(self.device.image):
                if result.ocr_text != name:
                    continue
                left, top = map(int, result.box.min(axis=0))
                right, bottom = map(int, result.box.max(axis=0))
                if not (0 <= left < right <= w and 0 <= top < bottom <= h):
                    continue
                rule = copy(source)
                rule.area = (x + left, y + top, right - left, bottom - top)
                hits.append(rule)
        if len(hits) > 1:
            raise GameStuckError('好友列表有重名，停止选择')
        return hits[0] if hits else None

    def _friend_checked(self, row):
        mark = copy(self._friend_mark())
        mark.roi_front = list(mark.roi_front)
        x, _, w, _ = row.roi
        _, y, _, height = row.area
        mark.roi_back = (x + w - 55, y + height // 2 - 40, 72, 80)
        return self.appear(mark)

    def detect_select(self, name: str = None, *, deadline=None) -> bool:
        if not name:
            return False
        step = self.ui_step('选择指定好友', SUBMIT, timeout=self._invite_remaining(deadline, 8))
        selected = StableObservation()
        while True:
            now = step.frame()
            if not self._invite_unobstructed(deadline):
                selected.reset()
                continue
            row = self._friend_row(name) if self._friend_panel() and not self.ui_dialog_visible() else None
            if row is None:
                selected.reset()
                if not step.attempts and now - step.started >= 2:
                    step.finish('未找到')
                    return False
                continue
            if self._friend_checked(row):
                if selected.matches(now, 0.25, row.name, row.area):
                    step.check()
                    step.finish()
                    return True
                continue
            selected.reset()
            step.submit(row, position=row.area)

    def _other_friend_checked(self, row):
        """任意其他行有勾时不能发送，未命中好友时也不能以确认按钮送出旧选择。"""
        mark = copy(self._friend_mark())
        for column in self._friend_columns():
            x, y, w, h = column.roi
            for _, _, top, _, height in mark.match_all(self.device.image, roi=(x + w - 55, y - 20, 72, h + 40)):
                if row is None or column.name != row.name:
                    return True
                if abs(top + height // 2 - row.area[1] - row.area[3] // 2) > 40:
                    return True
        return False

    def _finish_friend_selection(self, name, selected, button=None, *, deadline=None):
        def ready():
            if not self._invite_unobstructed(deadline):
                return False
            row = self._friend_row(name) if selected else None
            if selected and (row is None or not self._friend_checked(row)):
                return False
            return not self._other_friend_checked(row)

        self.ui_transition(button or self.I_INVITE_ENSURE,
                           lambda: self._invite_unobstructed(deadline) and not self._friend_panel(),
                           timeout=self._invite_remaining(deadline),
                           policy=SUBMIT, guard=ready, require_input=selected, stage='确认邀请')
        if selected:
            logger.info('[邀请] 已提交邀请，确认面板关闭')
        return selected

    def invite_friend(self, name: str = None, find_mode: FindMode = FindMode.AUTO_FIND, *, deadline=None) -> bool:
        logger.debug('准备打开好友列表')
        buttons = (self.I_ADD_2, self.I_ADD_1, self.I_ADD_5_4, self.I_ADD_SEA)
        self.screenshot()
        while not self._invite_unobstructed(deadline):
            self._invite_remaining(deadline)
            self.screenshot()
        if not self._friend_panel() and not self.appear(buttons):
            return True
        self.ui_transition(buttons, lambda: self._invite_unobstructed(deadline) and self._friend_panel(),
                           guard=lambda: self._invite_unobstructed(deadline),
                           timeout=self._invite_remaining(deadline), stage='打开邀请列表')

        # 尝试获取通用列表标签
        list_1 = self.O_F_LIST_1.ocr(self.device.image) if hasattr(self, 'O_F_LIST_1') else None
        list_2 = self.O_F_LIST_2.ocr(self.device.image) if hasattr(self, 'O_F_LIST_2') else None
        list_3 = self.O_F_LIST_3.ocr(self.device.image) if hasattr(self, 'O_F_LIST_3') else None
        list_4 = self.O_F_LIST_4.ocr(self.device.image) if hasattr(self, 'O_F_LIST_4') else None

        # 如果通用标签未识别到，尝试 Bondling 特有的标签
        if not any([list_1, list_2, list_3, list_4]):
            if hasattr(self, 'O_FRIEND'):
                list_1 = self.O_FRIEND.ocr(self.device.image)
            if hasattr(self, 'O_KUAQU'):
                list_2 = self.O_KUAQU.ocr(self.device.image)

        if list_1: list_1 = list_1.replace(' ', '').replace('、', '')
        if list_2: list_2 = list_2.replace(' ', '').replace('、', '')
        if list_3: list_3 = list_3.replace(' ', '').replace('、', '')
        if list_4: list_4 = list_4.replace(' ', '').replace('、', '')

        aliases = {'蔡友': '寮友', '路区': '跨区', '察友': '寮友', '区': '跨区'}
        for index, label in enumerate((list_1, list_2, list_3, list_4)):
            if not label or label not in self.friend_class:
                continue
            label = aliases.get(label, label)
            if find_mode == FindMode.RECENT_FRIEND and label != '最近':
                continue
            logger.info(f'当前在 {label} 中查找好友')
            self.switch_friend_tab(index, deadline=deadline)
            if self.detect_select(name, deadline=deadline):
                return self._finish_friend_selection(name, True, deadline=deadline)
        logger.warning('未找到好友')
        return self._finish_friend_selection(name, False, deadline=deadline)

    def invite_friends(self, config: InviteConfig, *, deadline=None) -> None:
        """
        看情况邀请两个好友
        :return:
        """
        self._invite_remaining(deadline)
        success = self.invite_friend(config.friend_1, config.find_mode, deadline=deadline)
        if not success:
            logger.warning('[邀请] 第 1 位好友邀请失败')
        # 如果是邀请第二个人
        if config.invite_number == InviteNumber.TWO:
            self._invite_remaining(deadline)
            success = self.invite_friend(config.friend_2, config.find_mode, deadline=deadline)
            if not success:
                logger.warning('[邀请] 第 2 位好友邀请失败')
        sleep(self._invite_remaining(deadline, 0.5))

    def invite_again(self, default_invite: bool = True, *, deadline=None) -> bool:
        if not self.wait_until_appear(self.I_UI_SURE, wait_time=self._invite_remaining(deadline)):
            raise TransitionTimeout('等待再次邀请确认框超时')
        source, selected = (self.I_I_NO_DEFAULT, self.I_I_DEFAULT) if default_invite else (
            self.I_I_DEFAULT, self.I_I_NO_DEFAULT)
        self.ui_select(source, selected, guard=lambda: self.appear(self.I_UI_SURE) and self._can_confirm_invite(),
                       timeout=self._invite_remaining(deadline),
                       block_dialog=False, stage='设置默认邀请')
        return self._confirm_invite(deadline=deadline)

    def _can_confirm_invite(self):
        return not (self.team_popup_visible() or self.appear(self.I_UI_REWARD) or self.appear(self.I_CREATE_TEAM))

    def _confirm_invite(self, *, deadline=None):
        return self.ui_transition(self.I_UI_SURE, lambda: not self.team_popup_visible() and not self.appear(self.I_UI_SURE),
                                  guard=self._can_confirm_invite, timeout=self._invite_remaining(deadline),
                                  block_dialog=False, policy=SUBMIT, stage='再次邀请确认')

    def check_and_invite(self, default_invite: bool = True, *, deadline=None) -> bool:
        if not self.appear(self.I_UI_SURE) or not self._can_confirm_invite():
            return False
        # 挑战失败时可能没有默认邀请选项。
        if default_invite and self.appear([self.I_I_DEFAULT, self.I_I_NO_DEFAULT]):
            return self.invite_again(True, deadline=deadline)
        return self._confirm_invite(deadline=deadline)

    def _invite_battle_visible(self):
        return self.appear(exit_list) or self.appear((
            GeneralBattleAssets.I_IN_BATTLE_AUTO, GeneralBattleAssets.I_IN_BATTLE_FIRE,
            GeneralBattleAssets.I_BATTLE_INFO, GeneralBattleAssets.I_PREPARE_HIGHLIGHT_1,
            GeneralBattleAssets.I_PREPARE_HIGHLIGHT_2, GeneralBattleAssets.I_PREPARE_DARK,
        ))

    def check_then_accept(self, *, deadline=None) -> bool:
        """一次接受最多观察 5 秒。仅确认进房才返回 True，秒开由外层接管。"""
        if self.team_popup_visible() or not self.appear(self.I_I_ACCEPT):
            return False
        if self.appear(self.I_I_ACCEPT_JY):
            runtime_log.throttle('room.accept', '[组队] 跳过寄养邀请', 20)
            return False

        until = monotonic() + 5
        if deadline is not None:
            until = min(until, deadline)
        logger.info('[组队] 识别到队长邀请，准备接受')
        submitted = set()
        while monotonic() < until:
            self.screenshot()
            if monotonic() >= until:
                break
            if self.team_popup_visible() or self.appear(self.I_UI_REWARD):
                continue
            if self.appear(self.I_I_ACCEPT_JY):
                return False
            if self._invite_battle_visible():
                return False
            if self.is_in_room(False):
                return True
            for button in (self.I_I_NO_DEFAULT, self.I_UI_SURE, self.I_I_ACCEPT_DEFAULT, self.I_I_ACCEPT):
                if not self.appear(button):
                    continue
                if button.name not in submitted and monotonic() < until:
                    self.click(button)
                    submitted.add(button.name)
                break
        logger.warning('[组队] 本次接受未确认进房，继续等待队长邀请')
        return False

    def _room_returned_home(self, *, deadline):
        """房间解散可能直接落到庭院。保留原解散判据，换肤另行确认来源和遮挡。"""
        if not self.appear(self.I_GI_HOME):
            return False
        remaining = deadline - monotonic()
        if remaining > 0:
            refresh_unknown_courtyard(self, remaining)
        return True

    def _member_room_closed(self, deadline):
        if self._room_returned_home(deadline=deadline) or self.appear(self.I_GI_EXPLORE):
            return True
        if self.is_in_room(False) and (self.appear(self.I_FIRE) or self.appear(self.I_FIRE_SEA)):
            logger.warning('队长已离开，退出房间')
            self.exit_room()
            return True
        return False

    def _wait_for_team_start(self, deadline):
        """只在新图上确认战斗或准备标志。弹窗和房间过渡空帧都不代表已开战。"""
        logger.info('[组队] 等待队长开战')
        while monotonic() < deadline:
            self.screenshot()
            if monotonic() >= deadline:
                break
            if self.team_popup_visible():
                continue
            if self._member_room_closed(deadline):
                if monotonic() >= deadline:
                    break
                logger.info('[组队] 房间已解散')
                return False
            if self._invite_battle_visible():
                return True
        raise InviteTimeout('队员等待开战超时')

    def wait_battle(self, wait_time: time) -> bool:
        """保留其他组队任务只等待本场开战的布尔接口。"""
        seconds = self.invite_wait_seconds(wait_time)
        try:
            return self._wait_for_team_start(monotonic() + seconds)
        except InviteTimeout as exc:
            self.push_notify(content=str(exc))
            if seconds and not self.team_popup_visible() and self.is_in_room(False):
                self.exit_room()
            return False

    def run_member_battles(self, wait_time, *, battle_config=None, check_reward=None, finished=None):
        """契灵与御魂共用。每场从等待邀请计时，确认解散或达标才正常返回。"""
        seconds = self.invite_wait_seconds(wait_time)
        deadline = monotonic() + seconds
        marker = 'BATTLE_STATUS_S'
        had_marker = marker in self.device.detect_record
        awaiting_dismissal = False
        try:
            while monotonic() < deadline:
                if marker not in self.device.detect_record:
                    self.device.stuck_record_add(marker)
                self.screenshot()
                if monotonic() >= deadline:
                    break
                if self.team_popup_visible():
                    continue
                if check_reward and check_reward():
                    continue
                if finished and finished():
                    return
                if not self.appear(self.I_I_ACCEPT) or self.appear(self.I_I_ACCEPT_JY):
                    awaiting_dismissal = False
                elif not awaiting_dismissal:
                    self.check_then_accept(deadline=deadline)
                    # 真实点击会清空等待标记，只恢复长等待，不重置卡死计时。
                    if marker not in self.device.detect_record:
                        self.device.stuck_record_add(marker)
                    if monotonic() >= deadline or self.team_popup_visible():
                        continue
                    # 单次接受超时后仍在显示的同一条邀请不能重新授权输入。
                    awaiting_dismissal = self.appear(self.I_I_ACCEPT)
                if self.is_in_room(False):
                    runtime_log.changed('room.member', '[组队] 已进入组队房间')
                    if not self._wait_for_team_start(deadline):
                        return
                    self.run_general_battle(config=battle_config)
                elif self._invite_battle_visible() and self.is_in_prepare(False):
                    self.run_general_battle(config=battle_config)
                elif self.is_in_battle(False):
                    # 接管时可能已是过渡帧。真实的失败对局同样算一次，None 不算。
                    if self.check_take_over_battle(False, config=battle_config) is None:
                        continue
                else:
                    continue
                awaiting_dismissal = False
                deadline = monotonic() + seconds
                runtime_log.changed('room.member', '[组队] 等待队长邀请')
            raise InviteTimeout(f'队员等待邀请超时（{seconds} 秒）')
        finally:
            if had_marker:
                self.device.detect_record.add(marker)
            else:
                self.device.detect_record.discard(marker)


if __name__ == '__main__':
    from module.config.config import Config

    c = Config('du')
    t = GeneralInvite(c)

    # t.run_invite(c.orochi.invite_config, is_first=True)
    t.screenshot()
    print(t.appear(t.I_FIRE, threshold=0.8))
