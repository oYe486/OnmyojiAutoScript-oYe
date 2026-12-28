# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
from module.base.ui_transition import TransitionTimeout

from module.logger import logger
from tasks.GameUi.game_ui import GameUi
from tasks.GameUi.page import page_summon
from tasks.RichMan.assets import RichManAssets
from tasks.RichMan.config import Shrine as ConfigShrine


class Shrine(GameUi, RichManAssets):

    def execute_shrine(self, con: ConfigShrine):
        logger.hr('神龛')
        if not con.enable:
            logger.info('神社已禁用')
            return
        self.ui_goto_page(page_summon)

        self.ui_transition(self.C_C_SHRINE, self.I_S_NEXT_PERIOD, stage='进入神龛',
                           guard=lambda: self.appear(self.I_CHECK_SUMMON))
        logger.info('进入神龛')
        if con.black_daruma:
            self.shrine_black_daruma()
        if con.white_daruma_five:
            self.shrine_white_five()
        if con.white_daruma_four:
            self.shrine_white_four()
        self.save_image(wait_time=0)

    def shrine_check_money(self, mix: int) -> bool:
        self.screenshot()
        current = self.O_TT_TOTOL.ocr(self.device.image)
        if not isinstance(current, int):
            logger.warning('OCR识别当前金币失败')
            return False
        if current >= mix:
            logger.info('金币足够')
            return True
        logger.info('金币不足')
        logger.warning(f"⚠️当前御札{current}，不足{mix}")
        return False

    def _check_bought(self, target) -> bool:
        """
        检查是否已经购买, 弃用，无法识别任何文字
        :return: True 已经购买
        """
        self.screenshot()
        result = target.ocr(self.device.image)
        if '已' in result or '兑' in result or '换' in result:
            logger.info('已购买')
            return True
        logger.info('未购买')
        return False

    def _back_to_shrine(self):
        self.ui_transition(self.I_BACK_RED, lambda: self.appear(self.I_S_NEXT_PERIOD)
                           and not self.appear(self.I_BACK_RED), stage='返回神龛')

    def shrine_black_daruma(self):
        logger.hr('Shrine black daruma', 2)
        self.screenshot()
        if not self.shrine_check_money(1500):
            return
        if not self.appear(self.I_S_BLACK):
            logger.info('已购买黑达摩')
            return

        try:
            self.ui_transition(self.I_S_BLACK, self.I_S_CONFIRM_BLACK, timeout=3)
        except TransitionTimeout:
            logger.info('未出现黑达摩兑换确认，跳过')
            self._back_to_shrine()
            return
        self.ui_claim_reward(self.I_S_CONFIRM_BLACK)
        self._back_to_shrine()

    def shrine_white_five(self):
        logger.hr('Shrine white five', 2)
        self.screenshot()
        if not self.appear(self.I_S_WHITE_FIVE):
            logger.info('白蛋5星不可用')
            return
        if not self.shrine_check_money(1200):
            return
        self.ui_transition(self.I_S_WHITE_FIVE, self.I_S_CHECK_WHITE_FIVE)
        self.screenshot()
        if not self.appear(self.I_S_BUY_WHITE_FIVE, threshold=0.9):
            logger.info('已购买白蛋5星')
            self._back_to_shrine()
            return
        self.ui_transition(self.I_S_BUY_WHITE_FIVE, self.I_S_CONFIRM_WHITE_FIVE)
        self.ui_claim_reward(self.I_S_CONFIRM_WHITE_FIVE)
        self._back_to_shrine()

    def shrine_white_four(self):
        logger.hr('Shrine white four', 2)
        self.screenshot()
        if not self.appear(self.I_S_WHITE_FOUR):
            logger.info('白蛋4星不可用')
            return
        if not self.shrine_check_money(400):
            return
        self.ui_transition(self.I_S_WHITE_FOUR, self.I_S_CHECK_WHITE_FOUR)
        self.screenshot()
        if not self.appear(self.I_S_BUY_WHITE_FOUR, threshold=0.9):
            logger.info('已购买白蛋4星')
            self._back_to_shrine()
            return
        self.ui_transition(self.I_S_BUY_WHITE_FOUR, self.I_S_CONFIRM_WHITE_FOUR)
        self.ui_claim_reward(self.I_S_CONFIRM_WHITE_FOUR)
        self._back_to_shrine()



if __name__ == '__main__':
    from module.config.config import Config

    c = Config('mi')
    # d = Device(c)
    t = Shrine(c)

    # t.shrine_white_four()
    t.execute_shrine(t.config.model.rich_man.shrine)
    # t.screenshot()
    # print(t.appear(t.I_S_BUY_WHITE_FIVE, threshold=0.9))

