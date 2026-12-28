# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey

from module.base.click_policy import SUBMIT
from module.base.timer import Timer
from module.base.ui_transition import StableObservation
from module.exception import GameStuckError
from module.logger import logger
from random import randint
from tasks.Component.GeneralRoom.assets import GeneralRoomAssets
from tasks.base_task import BaseTask


class GeneralRoom(BaseTask, GeneralRoomAssets):

    def create_private_team(self, entry):
        """普通副本组队。只有真正进入房间后才能开始邀请。"""
        self.ui_transition(entry, self.I_CHECK_TEAM, stage='进入组队')
        if not self.create_room():
            raise GameStuckError('未找到创建房间入口')
        self.ensure_private()
        self.create_ensure()

    def create_room(self) -> bool:
        self._room_visibility = None
        checks = (self.I_CREATE_ENSURE, self.I_CREATE_ENSURE_2)
        if not self.wait_until_appear((self.I_CREATE_ROOM, *checks), wait_time=2):
            logger.warning('没有创建房间按钮')
            return False
        return self.ui_transition(self.I_CREATE_ROOM, checks, stage='打开创建房间')

    def _room_setup_clear(self):
        return not self.team_popup_visible() and not self.appear(self.I_UI_REWARD)

    def _ensure_visibility(self, buttons, selected, stage, timeout=15):
        self._room_visibility = None
        if not self.ui_select(buttons, lambda: self._room_setup_clear() and self.appear(selected),
                              guard=self._room_setup_clear, stage=stage, timeout=timeout):
            return False
        self._room_visibility = selected
        return True

    def ensure_private(self, *, timeout=15) -> bool:
        return self._ensure_visibility((self.I_ENSURE_PRIVATE_FALSE, self.I_ENSURE_PRIVATE_FALSE_2),
                                       (self.I_ENSURE_PRIVATE, self.I_ENSURE_PRIVATE_2), '选择私人房间', timeout)

    def ensure_public(self) -> bool:
        return self._ensure_visibility((self.I_ENSURE_PUBLIC_FALSE, self.I_ENSURE_PUBLIC_FALSE_2),
                                       (self.I_ENSURE_PUBLIC, self.I_ENSURE_PUBLIC_2), '选择公开房间')

    def create_ensure(self, button=None, *, confirm_prompt=False, timeout=15) -> bool:
        """复查本次设置，仅提交一次。部分副本建房后还有一次专用确认。"""
        visibility = getattr(self, '_room_visibility', None)
        self._room_visibility = None
        if not visibility:
            raise GameStuckError('未确认房间公开状态')
        buttons = (button,) if button is not None else (self.I_CREATE_ENSURE, self.I_CREATE_ENSURE_2)
        step = self.ui_step('确认创建房间', SUBMIT, timeout=timeout)
        entered = StableObservation()
        while True:
            now = step.frame()
            if not self._room_setup_clear():
                entered.reset()
                continue
            if self.ui_dialog_visible():
                entered.reset()
                if step.attempts and confirm_prompt and self.appear(self.I_UI_SURE):
                    confirm_prompt = False
                    self.ui_transition(self.I_UI_SURE, lambda: self._room_setup_clear() and not self.appear(self.I_UI_SURE),
                                       policy=SUBMIT, block_dialog=False, stage='建房后确认',
                                       guard=self._room_setup_clear,
                                       timeout=step.remaining())
                continue
            current = next((item for item in buttons if self.appear(item)), None)
            if current is None and self.is_in_room(False):
                if not step.attempts:
                    raise GameStuckError('创建提交前已在房间，无法确认房间来源')
                if entered.matches(now, 0.25, '已进入房间'):
                    step.check()
                    step.finish()
                    return True
                continue
            entered.reset()
            if current is not None and self.appear(visibility):
                step.submit(current)

    def exit_team(self) -> bool:
        """
        在组队界面 退出组队的界面， 返回到庭院或者是你一开始进入的入口
        :return:
        """
        if self.appear(self.I_CHECK_TEAM):
            logger.info('退出组队界面')
            while 1:
                self.screenshot()
                if not self.appear(self.I_CHECK_TEAM):
                    return True
                if self.appear_then_click(self.I_BACK_YELLOW, interval=1):
                    continue
        return False

    def check_zones(self, name: str) -> bool:
        """
        确认副本的名称，并选中
        :param name:
        :return:
        """
        # list_find 只负责滚动到目标附近；选中或滚动后的列表位置可能变化。
        # 后续点击必须使用当前截图重新识别的坐标，不能重复使用首次坐标。
        if not self.list_find(self.L_TEAM_LIST, name):
            raise GameStuckError(f'组队列表未找到副本：{name}')
        list_name = name
        if name == '愤怒的石距' or name == '喷怒的石距':
            name = '价悠的石距'
        self.O_GR_ZONES_NAME.keyword = name
        click_timer = Timer(1.1)
        click_timer.start()
        timeout = Timer(15).start()
        clicks = 0
        while 1:
            self.screenshot()

            if self.ocr_appear(self.O_GR_ZONES_NAME):
                break
            # https://github.com/runhey/OnmyojiAutoScript/issues/488
            # 只能说朴实无华
            text_ocr = self.O_GR_ZONES_NAME.ocr(self.device.image)
            if name == '石距' and name in text_ocr:
                break
            if timeout.reached():
                raise GameStuckError(f'组队副本标题确认超时：{list_name}')
            if click_timer.reached():
                if clicks >= 3:
                    raise GameStuckError(f'组队副本选择失败（已点击3次）：{list_name}')
                pos = self.L_TEAM_LIST.ocr_appear(self.device.image, list_name)
                # 整数是滚动方向，(0, 0) 是空识别；都不是可点击位置。
                if not isinstance(pos, tuple) or len(pos) != 2:
                    continue
                x, y = pos
                left, top, width, height = self.L_TEAM_LIST.roi_back
                if not (left + 5 < x < left + width - 5
                        and top + 5 < y < top + height - 5):
                    continue
                click_timer.reset()
                self.device.click(x=x + randint(-5, 5), y=y + randint(-5, 5))
                clicks += 1

        return True

