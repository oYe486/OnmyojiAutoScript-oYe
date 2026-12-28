# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
import time

from module.base.click_policy import SUBMIT
from module.base.timer import Timer
from module.exception import GameStuckError
from module.logger import logger
from tasks.GameUi.game_ui import GameUi
from tasks.GameUi.page import page_travel
from tasks.RichMan.assets import RichManAssets
from tasks.RichMan.config import ThousandThings as ConfigThousandThings

""" 珍旅居 """


class ThousandThings(GameUi, RichManAssets):

    def execute_tt(self, con: ConfigThousandThings) -> None:
        """
        :param con:
        :return:
        """
        logger.hr('Start Thousand Things')
        if not con.enable:
            logger.info('Thousand Things is disabled')
            return
        self.ui_goto_page(page_travel)

        # 唤妖借出 获得灯币
        self.share_shishen()

        self.ui_transition(self.I_TT_ENTER, self.I_TT_CHECK, stage='进入珍旅居商店')

        # 黑蛋碎片
        if con.black_daruma_fragment:
            self.tt_buy_black_daruma_scrap()
        # 体力
        if con.ap:
            self.tt_buy_ap()
        # 蓝票
        if con.mystery_amulet:
            self.tt_buy_mystery_amulet()
        self.save_image()
        while 1:
            self.screenshot()
            if self.appear(self.I_TT_ENTER):
                break
            if self.appear_then_click(self.I_BACK_RED, interval=1):
                continue
        logger.info('Exit Thousand Things')

    def tt_buy_mystery_amulet(self) -> bool:
        """

        :return: 成功购买返回True，找不到或者是钱不够返回False
        """
        self.screenshot()
        if not self.appear(self.I_TT_TICKET_BULE):
            logger.info('No mystery amulet')
            return False
        if not self.tt_check_money(2000):
            return False
        self.ui_transition(self.O_TT_BLUE_TICKET, self.I_TT_BUY_UP, require_input=True)
        logger.info('Buy mystery amulet')
        self.tt_get_reward(self.I_TT_BUY_CONFIRM)
        logger.info('Buy mystery amulet success')
        time.sleep(0.5)
        return True

    def tt_buy_black_daruma_scrap(self):
        self.screenshot()
        if not self.appear(self.I_TT_BLACK):
            logger.info('No black daruma scrap')
            return False
        if not self.tt_check_money(350):
            return False
        self.ui_transition(self.O_TT_BLACK, self.I_TT_BUY_UP, require_input=True)
        logger.info('Buy black daruma scrap')
        self.tt_get_reward(self.I_TT_BUY_CONFIRM)
        logger.info('Buy black daruma scrap success')
        time.sleep(0.5)
        return True

    def share_shishen(self):
        click_count = 0
        while 1:
            self.screenshot()
            if click_count >= 6:
                logger.warning('无法进入唤妖借出')
                return
            if self.appear(self.I_TT_SHARE2):
                break
            if self.appear_then_click(self.I_TT_SHARE1, interval=1):
                click_count += 1
                continue
            if self.appear_then_click(self.I_TT_SHARE0, interval=1):
                click_count += 1
                continue

        self._confirm_sharing()

        # 如果有就收取
        timer_check = Timer(3)
        timer_check.start()
        while 1:
            self.screenshot()

            # 获得奖励
            if self.ui_reward_appear_click():
                timer_check.reset()
                continue
            if self.appear_then_click(self.I_TT_SHARE3, interval=1):
                self.save_image()
                logger.info("借出式神")
                timer_check.reset()
                continue
            if self.appear_then_click(self.I_TT_SHARE2, interval=1):
                timer_check.reset()
                continue
            if self.appear_then_click(self.I_TT_SHARE1, interval=1):
                break
            if timer_check.reached():
                break
        while 1:
            self.screenshot()
            if self.appear(self.I_TT_ENTER):
                break
            if self.appear_then_click(self.I_BACK_RED, interval=1):
                continue

    def _confirm_sharing(self):
        def ready():
            return self.appear(self.I_TT_SHARE2) and not self.ui_dialog_visible()

        self.ui_tap_once(self.C_C_SHARE2, guard=ready)
        self.ui_tap_once(self.C_C_SHARE1, guard=ready, skip=lambda: self.appear(self.I_UI_SURE))
        if not self.wait_until_appear(self.I_UI_SURE, wait_time=5):
            raise GameStuckError('借出式神未出现更换确认')
        self.ui_transition(self.I_UI_SURE, lambda: not self.appear(self.I_UI_SURE),
                           policy=SUBMIT, block_dialog=False, require_input=True, stage='确认更换式神')

    def tt_buy_ap(self):
        self.screenshot()
        if not self.appear(self.I_TT_AP):
            logger.info('No ap')
            return False
        if not self.tt_check_money(600):
            return False
        self.ui_transition(self.O_TT_AP, self.I_TT_BUY_UP, require_input=True)

        # 本帧先读数量，增加和确认必须使用同一次识别结果。
        number = None

        def two():
            nonlocal number
            number = self.O_TT_NUMBER.ocr(self.device.image) if self.appear(self.I_TT_BUY_CONFIRM) else None
            return number == 2

        self.ui_transition(self.I_TT_BUY_UP, two, stage='珍旅居体力数量', policy=SUBMIT,
                           guard=lambda: number == 1)
        return self.ui_claim_reward(self.I_TT_BUY_CONFIRM, guard=two)

    def tt_check_money(self, mix: int) -> bool:
        self.screenshot()
        current = self.O_S_TOTAL.ocr(self.device.image)
        if not isinstance(current, int):
            logger.warning('OCR current money failed')
            return False
        if current >= mix:
            logger.info('Money is enough')
            return True
        logger.info('Money is not enough')
        return False

    def tt_get_reward(self, image_button):
        return self.ui_claim_reward(image_button, guard=lambda: self.appear(self.I_TT_BUY_UP))


if __name__ == '__main__':
    from module.config.config import Config
    from module.device.device import Device
    c = Config('wy')
    d = Device(c)
    t = ThousandThings(c, d)

    t.execute_tt(t.config.rich_man.thousand_things)




