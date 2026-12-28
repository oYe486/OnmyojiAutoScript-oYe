# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
from copy import copy
from time import monotonic

from module.atom.click import RuleClick
from module.atom.image import RuleImage
from module.atom.ocr import RuleOcr
from module.base.click_policy import SUBMIT
from module.base.ui_transition import StableObservation
from module.exception import GameStuckError
from module.logger import logger
from tasks.Component.Buy.assets import BuyAssets
from tasks.base_task import BaseTask
from typing import Union
from tasks.GameUi.assets import GameUiAssets


class Buy(BaseTask, BuyAssets):

    def _open_purchase(self, entry, markers):
        """只在本次物品入口有响应时接管购买框。上次残留的确认框不能授权购买。"""
        def ready():
            if self.ui_dialog_visible() or self.appear(self.I_UI_REWARD, threshold=0.6):
                return False
            return not isinstance(entry, RuleClick) or self.appear(
                [GameUiAssets.I_CHECK_MALL, GameUiAssets.I_CHECK_MALL_2])

        deadline = monotonic() + 10
        self.ui_transition(entry, [self.I_BUY_RMB, *markers], guard=ready, require_input=True,
                           block_dialog=False, stage='打开商品', timeout=deadline - monotonic())
        if self.appear(self.I_BUY_RMB):
            self._cancel_paid_offer(timeout=deadline - monotonic())
            return False
        return True

    def _cancel_paid_offer(self, *, timeout):
        logger.warning('出现魂玉购买提示，取消本次购买')
        self.ui_transition(self.C_BUY_CANCEL, lambda: not self.appear(self.I_BUY_RMB),
                           guard=lambda: self.appear(self.I_BUY_RMB) and not self.appear(self.I_UI_REWARD, threshold=0.6),
                           policy=SUBMIT,
                           block_dialog=False, stage='取消魂玉购买', timeout=timeout)

    def _purchase_number(self):
        """数量与拉满按钮随商品上下移动。只调整当次 OCR 副本。"""
        if not self.appear(self.I_BUY_PLUS):
            return None
        rule = copy(self.O_BUY_NUMBER)
        x, _, w, h = rule.roi
        # 数字识别区的上沿在拉满按钮上方 6 像素。
        rule.roi = (x, self.I_BUY_PLUS.roi_front[1] - 6, w, h)
        value = rule.ocr(self.device.image)
        return value if isinstance(value, int) and value > 0 else None

    def _set_purchase_number(self, number):
        """每次数量变化均须在新图上得到确认。未变化时禁止再次增加。"""
        if number is not None and (not isinstance(number, int) or number <= 0):
            raise ValueError('购买数量必须为正整数')
        # 指定数量最多增加 number-1 次，拉满按钮只按一次。
        button = self.I_BUY_PLUS if number is None else self.I_BUY_ADD
        previous = expected = None
        step = self.ui_step('选择购买数量', SUBMIT, timeout=6)
        stable = StableObservation()
        while True:
            now = step.frame()
            if self.appear(self.I_BUY_RMB):
                self._cancel_paid_offer(timeout=step.remaining())
                return None
            covered = self.ui_dialog_visible() or self.appear(self.I_UI_REWARD, threshold=0.6)
            current = None if covered else self._purchase_number()
            if current is None or current == previous:
                stable.reset()
                continue
            step.check()
            if previous is not None:
                if not stable.matches(now, 0.25, current):
                    continue
                if current < previous or (number is not None and current != previous + 1):
                    raise GameStuckError('购买数量变化异常，停止购买')
                step.finish()
                if number is None or current == number:
                    return current
                expected = current
                previous = None
                stable.reset()
                step = self.ui_step('增加购买数量', SUBMIT, timeout=6)
                continue
            if expected is not None and current != expected:
                raise GameStuckError('确认后的购买数量发生变化，停止购买')
            if number is not None and current >= number:
                if not stable.matches(now, 0.25, current):
                    continue
                if current > number:
                    raise GameStuckError('当前数量超过目标，停止购买')
                step.finish()
                return current
            stable.reset()
            if self.appear(button) and step.submit(button, key=(button.name, current)):
                previous = current

    def _checkout(self, button, ready):
        """购买确认最多一次。只有本次确认后出现奖励才算成功。"""
        step = self.ui_step('确认购买', SUBMIT)
        receipt = StableObservation()
        while True:
            now = step.frame()
            if self.appear(self.I_BUY_RMB):
                self._cancel_paid_offer(timeout=step.remaining())
                return False
            if self.appear(GameUiAssets.I_CANCEL):
                self.ui_transition(GameUiAssets.I_CANCEL, lambda: not self.appear(GameUiAssets.I_CANCEL),
                                   guard=lambda: not self.appear(self.I_UI_REWARD, threshold=0.6),
                                   policy=SUBMIT, block_dialog=False, stage='取消购买', timeout=step.remaining())
                return False
            if self.appear(self.I_UI_REWARD, threshold=0.6):
                if not step.attempts:
                    raise GameStuckError('购买前存在未处理奖励')
                if not receipt.matches(now, 0.25, '奖励'):
                    continue
                step.check()
                step.finish()
                self.ui_dismiss_reward(timeout=step.remaining())
                return True
            receipt.reset()
            if not step.attempts and not self.ui_dialog_visible() and ready():
                step.submit(button)

    def buy_one(self, start_click: Union[RuleImage, RuleOcr, RuleClick],
                check_image: RuleImage, check_image2: RuleImage = None):
        markers = [check_image] if check_image2 is None else [check_image, check_image2]
        if not self._open_purchase(start_click, markers):
            return False
        return self._checkout(self.C_BUY_ONE, lambda: self.appear(markers))

    def buy_more(self, start_click: Union[RuleImage, RuleOcr, RuleClick], number: int = None):
        if not self._open_purchase(start_click, [self.I_BUY_PLUS]):
            return False
        confirmed = self._set_purchase_number(number)
        if confirmed is None:
            return False
        return self._checkout(self.C_BUY_MORE, lambda: self._purchase_number() == confirmed)

    def buy_check_money(self, target: RuleOcr, minimum: int):
        """
        检查钱是否足够
        :param target:
        :param minimum:
        :return:
        """
        self.screenshot()
        if not isinstance(target, RuleOcr):
            logger.error('目标不是RuleOcr类型')
            return False
        current = target.ocr(self.device.image)
        if '万' in current:
            logger.info('金币足够')
            return True
            # 使用正则表达式提取字符串中的数字
        else:
            current = int(current)
        # if not isinstance(current, int):
        #     logger.warning('OCR识别当前金币失败')
        #     return False
        if current >= minimum:
            logger.info('金币足够')
            return True
        logger.info('金币不足')
        return False

    def buy_lottery_box(self, start_click: Union[RuleImage, RuleOcr, RuleClick],
                        check_image: RuleImage, check_image2: RuleImage = None):
        markers = [check_image] if check_image2 is None else [check_image, check_image2]
        if not self._open_purchase(start_click, markers):
            return False
        return self.ui_transition(markers, lambda: not self.appear(markers), policy=SUBMIT,
                                  stage='同心奖箱确认', require_input=True,
                                  guard=lambda: not self.appear(self.I_BUY_RMB)
                                  and not self.appear(self.I_UI_REWARD, threshold=0.6))


if __name__ == '__main__':
    from module.config.config import Config

    c = Config('du')
    # d = Device(c)
    t = Buy(c)
