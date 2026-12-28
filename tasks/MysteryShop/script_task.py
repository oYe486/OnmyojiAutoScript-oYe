# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
from module.base.click_policy import SUBMIT
from module.base.ui_transition import StableObservation

from module.exception import TaskEnd
from module.logger import logger
from tasks.Component.GeneralInvite.config_invite import FindMode
from tasks.Component.GeneralInvite.general_invite import GeneralInvite
from tasks.GameUi.page import page_mall
from tasks.MysteryShop.assets import MysteryShopAssets
from tasks.MysteryShop.config import ShopConfig, ShareConfig
from tasks.RichMan.mall.friendship_points import FriendshipPoints

"""神秘商店"""


class ScriptTask(FriendshipPoints, MysteryShopAssets, GeneralInvite):

    def run(self):
        day_of_week = self.start_time.weekday()
        if not self.manual_execution and day_of_week != 2 and day_of_week != 5:
            logger.info('[神秘商店] 今日未开放')
            self.next_time(False)
        self.ui_goto_page(page_mall)
        self.ui_transition(self.I_ME_ENTER, self.I_MS_SHARE)
        logger.info('[神秘商店] 进入商店')
        con = self.config.mystery_shop
        self.share(con.share_config)
        while 1:
            self.run_shop(con.shop_config)
            if not self.next_one():
                break
        self.shop_reward()
        logger.info('[神秘商店] 退出商店')
        self.back_mall()

        self.next_time(True)

    def next_one(self):
        """只切换一次。下一家须有稳定的好友名称，过场 OCR 空值不算翻页。"""
        step = self.ui_step('切换好友商店', SUBMIT)
        stable = StableObservation()
        while True:
            now = step.frame()
            if self.ui_dialog_visible() or self.appear(self.I_UI_REWARD):
                stable.reset()
                continue
            if not step.attempts and not self.appear(self.I_MS_NEXT):
                if stable.matches(now, 0.5, '没有下一家'):
                    step.finish('已到末页')
                    return False
                continue
            own = self.appear(self.I_MS_SHARE)
            name = '' if own else (self.O_MS_FRIEND.ocr(self.device.image) or '').strip()
            if not own and not name:
                stable.reset()
                continue
            if not step.attempts:
                stable.reset()
                step.submit(self.I_MS_NEXT, key=(own, name))
                continue
            if own or (own, name) == step.submitted_key:
                stable.reset()
                continue
            if stable.matches(now, 0.5, name):
                step.check()
                step.finish()
                return True

    def run_shop(self, shop_config: ShopConfig = None):
        """
        在当前的商店进行购买
        :return:
        """
        if shop_config.mystery_amulet:
            while self.buy_mall_one(buy_button=self.I_MS_BLUE, buy_check=self.I_MS_CHECK_BLUE,
                                    money_ocr=self.O_MALL_RESOURCE_5, buy_money=85):
                pass
        if shop_config.black_daruma_scrap:
            while self.buy_mall_one(buy_button=self.I_MS_BLACK, buy_check=self.I_MS_CHECK_BLACK,
                                    money_ocr=self.O_MALL_RESOURCE_5, buy_money=60):
                pass
        if shop_config.shop_kaiko_3:
            while self.buy_mall_one(buy_button=self.I_MS_TAIKO_3, buy_check=self.I_MS_CHECK_TAIKO_3,
                                    money_ocr=self.O_MALL_RESOURCE_5, buy_money=45):
                pass
        if shop_config.shop_kaiko_4:
            while self.buy_mall_one(buy_button=self.I_MS_TAIKO_4, buy_check=self.I_MS_CHECK_TAIKO_4,
                                    money_ocr=self.O_MALL_RESOURCE_5, buy_money=80):
                pass

    def share(self, share_config: ShareConfig = None):
        logger.info('[神秘商店] 检查分享设置')
        if not share_config.enable:
            logger.info('[神秘商店] 未开启分享')
            return

        if share_config.share_friend_1 == '':
            logger.info('[神秘商店] 未配置分享好友')
            return
        self.ui_transition(self.I_MS_SHARE, self.I_INVITE_ENSURE)
        if not self.invite_friend(share_config.share_friend_1):
            logger.warning('[神秘商店] 未找到第 1 位分享好友')

        if share_config.share_friend_2 != '':
            self.ui_transition(self.I_MS_SHARE, self.I_INVITE_ENSURE)
            if not self.invite_friend(share_config.share_friend_2):
                logger.warning('[神秘商店] 未找到第 2 位分享好友')

        if share_config.share_friend_3 != '':
            self.ui_transition(self.I_MS_SHARE, self.I_INVITE_ENSURE)
            if not self.invite_friend(share_config.share_friend_3):
                logger.warning('[神秘商店] 未找到第 3 位分享好友')

        if share_config.share_friend_4 != '':
            self.ui_transition(self.I_MS_SHARE, self.I_INVITE_ENSURE)
            if not self.invite_friend(share_config.share_friend_4):
                logger.warning('[神秘商店] 未找到第 4 位分享好友')

        if share_config.share_friend_5 != '':
            self.ui_transition(self.I_MS_SHARE, self.I_INVITE_ENSURE)
            if not self.invite_friend(share_config.share_friend_5):
                logger.warning('[神秘商店] 未找到第 5 位分享好友')

    def invite_friend(self, name: str = None, find_mode: FindMode = FindMode.AUTO_FIND) -> bool:
        """
        重写
        :param find_mode:
        :param name:
        :return:
        """

        for index in (0, 1):
            self.switch_friend_tab(index)
            if self.detect_select(name):
                return self._finish_friend_selection(name, True)
        return self._finish_friend_selection(name, False)

    def shop_reward(self):
        logger.info('[神秘商店] 检查奖励')
        self.screenshot()
        number = self.O_MS_RECORDS.ocr(self.device.image)
        if not isinstance(number, int):
            logger.info('[神秘商店] 暂无可领取奖励')
            return
        logger.info(f'[神秘商店] 奖励数量 {number}')
        if number >= 3:
            self.ui_claim_reward(self.I_MS_REWARD_3)
        if number >= 5:
            self.ui_claim_reward(self.I_MS_REWARD_5)
        if number >= 10:
            self.ui_claim_reward(self.I_MS_REWARD_10)
        logger.info('[神秘商店] 本轮领取结束')

    def next_time(self, success: bool = True):
        self.set_next_run(task='MysteryShop', success=success)
        raise TaskEnd('MysteryShop')


if __name__ == '__main__':
    from module.config.config import Config

    c = Config('du')
    t = ScriptTask(c)
    t.screenshot()

    # t.run_shop(t.config.mystery_shop.shop_config)
    t.run()
