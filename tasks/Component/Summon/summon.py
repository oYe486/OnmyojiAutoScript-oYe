# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
from copy import copy

import random
import re
from module.base.click_policy import SUBMIT
from module.exception import GameStuckError
from module.logger import logger
from tasks.Component.Summon.assets import SummonAssets
from tasks.GameUi.game_ui import GameUi
from tasks.GameUi.page import page_summon
from tasks.base_task import BaseTask


class Summon(GameUi, BaseTask, SummonAssets):


    def summon(self):
        """在已确认的画符页随机画一笔，不修改其他任务复用的手势。"""
        choices = (self.S_RANDOM_SWIPE_1, self.S_RANDOM_SWIPE_2,
                   self.S_RANDOM_SWIPE_3, self.S_RANDOM_SWIPE_4)
        swipe = copy(choices[random.randint(0, 3)])
        swipe.name = 'S_RANDOM_SWIPE'
        return self.swipe(swipe, interval=0.5)

    def summon_one(self):
        self._summon_once(free=False)

    def summon_free_once(self):
        self._summon_once(free=True)

    def _summon_once(self, *, free):
        self.screenshot()
        if free or not self.appear(self.I_BLUE_TICKET):
            if not self.ui_goto_page(page_summon):
                raise GameStuckError('未进入召唤页面')
        if free:
            self.ui_transition(self.I_SUMMON_FREE, self.I_SUMMON_FREE_PAGE)
        ticket = self.I_FREE_BLUE_TICKET if free else self.I_BLUE_TICKET
        counter = self.O_FREE_TICKET if free else self.O_ONE_TICKET

        def available():
            if free and not self.appear(self.I_SUMMON_FREE_PAGE):
                return None
            if self.ui_dialog_visible() or not self.appear(ticket):
                return None
            text = str(counter.ocr(self.device.image) or '').strip()
            digits = re.fullmatch(r'[xX×]?\s*([0-9]+)', text)
            return int(digits.group(1)) if digits else 0

        count = self.ui_wait_value(available, stage='核对召唤券')
        if count <= 0:
            logger.warning('没有可用的召唤券或数量不明确')
            return
        opened = [self.I_ONE_TICKET, self.I_BACK_CLOSE, self.I_CANCEL]
        if free:
            opened.extend([self.I_SKIP_SUMMON, self.I_CLICK_TO_CONTINUE, self.I_SM_CONFIRM, self.I_SM_CONFIRM_2])
        self.ui_transition(ticket, opened, policy=SUBMIT, block_dialog=False,
                           guard=lambda: available() == count, require_input=True, stage='选择单次召唤')
        self._finish_summon(free)

    def _finish_summon(self, free):
        # 画符、跳过和结果确认分别处理。动画期间原界面残留也不能再画一次。
        draw = self.ui_step('单次召唤', SUBMIT, timeout=30)
        continued = skipped = False
        results = (self.I_SM_CONFIRM, self.I_SM_CONFIRM_2)
        while True:
            draw.frame()
            result = next((item for item in results if self.appear(item)), None)
            if result is not None:
                if result is self.I_SM_CONFIRM_2:
                    self.push_notify('抽卡出货了')
                self.ui_transition(result, lambda: not self.appear(results),
                                   policy=SUBMIT, block_dialog=False, timeout=draw.remaining())
                draw.finish()
                return
            if free and continued and self.appear(self.I_UI_SURE):
                target = self.I_UI_SURE
            elif self.appear(self.I_CANCEL):
                target = self.I_CANCEL  # 误入语音召唤
            elif self.appear(self.I_BACK_CLOSE):
                target = self.I_BACK_CLOSE
            elif self.ui_dialog_visible():
                continue
            elif free and not continued and self.appear(self.I_CLICK_TO_CONTINUE):
                self.save_image(task_name='免费召唤', image_type=True)
                target = self.I_CLICK_TO_CONTINUE
            elif free and not skipped and self.appear(self.I_SKIP_SUMMON):
                target = self.I_SKIP_SUMMON
            else:
                if not (skipped or continued) and self.appear(self.I_ONE_TICKET):
                    draw.submit(self.I_ONE_TICKET, action=self.summon)
                continue
            self.ui_transition(target, lambda target=target: not self.appear(target), policy=SUBMIT,
                               block_dialog=False, timeout=draw.remaining())
            if target is self.I_UI_SURE:
                draw.finish()
                return
            if target is self.I_CLICK_TO_CONTINUE:
                continued = True
            if target is self.I_SKIP_SUMMON:
                skipped = True


if __name__ == '__main__':
    from module.config.config import Config

    c = Config('4399')
    t = Summon(c)

    t.summon_free_once()
