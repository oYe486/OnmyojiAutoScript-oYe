# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
import time

from module.base.click_policy import SUBMIT
from module.logger import logger
from tasks.Component.Buy.buy import Buy
from tasks.RichMan.config import Scales as ScalesConfig
from tasks.RichMan.mall.navbar import MallNavbar
from tasks.Utils.config_enum import DemonClass


class Scales(Buy, MallNavbar):

    def execute_scales(self, con: ScalesConfig = None):
        logger.hr('蛇皮商店', 2)
        if not con:
            con = self.config.rich_man.scales
        if not con.enable:
            logger.info('鳞丸未启用')
            return
        self._enter_scales()

        # 朴素的御魂
        if con.orochi_scales:
            self._scales_orochi()
        # 潮汐御魂
        if con.picture_book_scrap:
            self._scales_sea()
        self.save_image()

    def _scales_buy_confirm(self, start_click):
        if not self._open_purchase(start_click, [self.I_SCA_SELECT_1, self.I_BUY_PLUS]):
            return None
        if self.appear(self.I_SCA_SELECT_1):
            return self._scales_selection_ready
        number = self._set_purchase_number(None)
        if number is None:
            return None
        return lambda: not self.appear(self.I_BUY_RMB) and self._purchase_number() == number

    def _scales_selection_ready(self):
        return self.appear(self.I_SCA_SELECT_1) and not self.appear(self.I_BUY_RMB)

    def _scales_buy_more(self, start_click):
        ready = self._scales_buy_confirm(start_click)
        if ready is None:
            return False
        rewards = (self.I_SCA_SIX_STAR, self.I_SCA_REWARD)
        self.ui_transition(self.C_BUY_MORE, rewards, guard=ready, require_input=True,
                           policy=SUBMIT, stage='兑换朴素御魂')
        return self.ui_transition(self.C_SCA_SOULS_GET_1,
                                  lambda: self.appear(start_click) and not self.appear(rewards),
                                  guard=lambda: self.appear(rewards), stage='收取朴素御魂')

    def _scales_buy_sea_more(self, start_click):
        ready = self._scales_buy_confirm(start_click)
        if ready is None:
            return False
        rewards = (self.I_SCA_REWARD, self.I_SCA_SIX_STAR, self.I_UI_REWARD)

        def returned():
            return (not self.appear([self.I_BUY_PLUS, self.I_BUY_SEA, *rewards])
                    and self.appear(self.I_SCA_PICTURE_BOOK))

        self.ui_transition(self.I_BUY_SEA, lambda: self.appear(rewards) or returned(),
                           guard=ready, require_input=True, policy=SUBMIT, stage='兑换潮汐御魂')
        return self.ui_transition(self.C_SCA_SOULS_GET_1, returned, guard=lambda: self.appear(rewards),
                                  stage='收取潮汐御魂')

    def _scales_orochi(self):
        logger.hr('朴素的御魂', 2)
        # 检查是否出现了购买按钮
        if not self.wait_until_appear(self.I_SCA_OROCHI_SCALES, wait_time=3):
            logger.warning('朴素御魂未出现')
            self.save_image(wait_time=0, image_type=True, push_flag=True, content="未发现紫色蛇皮")
            return
        self._scales_buy_more(self.I_SCA_OROCHI_SCALES)

    def _scales_sea(self):
        logger.hr('潮汐御魂', 2)
        # 检查是否出现了购买按钮
        if not self.wait_until_appear(self.I_SCA_PICTURE_BOOK, wait_time=3):
            logger.warning('潮汐御魂未出现')
            self.save_image(wait_time=0, image_type=True, push_flag=True, content="未发现潮汐御魂")
            return
        buy_sea_count = 0
        while 1:
            if not self._scales_buy_sea_more(self.I_SCA_PICTURE_BOOK):
                break
            time.sleep(0.5)
            buy_sea_count += 1
            if buy_sea_count > 3:
                logger.warning('无兑换次数，退出')
                break


if __name__ == '__main__':
    from module.config.config import Config

    c = Config('mi')
    t = Scales(c)

    t.execute_scales()

    # 朴素的御魂
    # con = c.rich_man.scales
    # t._scales_orochi(con.orochi_scales)
    # t._scales_sea(buy_number=30)
