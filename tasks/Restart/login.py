# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey

from dataclasses import replace
from copy import deepcopy
from time import monotonic, time

from module.base.click_policy import NAVIGATION, SUBMIT
from module.base.timer import Timer
from module.base.ui_transition import StableObservation, TransitionTimeout
from module.exception import GameStuckError, RequestHumanTakeover
from module.logger import logger
from tasks.Component.GeneralBuff.general_buff import GeneralBuff
from tasks.Component.LoginHarvest.login_base import LoginBase
from tasks.Restart.login_assets import LOGIN_SCREEN_TEMPLATES, LoginChannelAssets
from tasks.GameUi.assets import GameUiAssets
from tasks.GameUi.courtyard import courtyard_page_visible
from tasks.GameUi.courtyard_actions import (
    CourtyardRecovery, CourtyardRefreshTimeout, refresh_unknown_courtyard, submit_panel_entry,
)
from tasks.Restart.assets import RestartAssets


# 小纸人进场后才停在固定位置。等待时持续复核皮肤和遮挡，点击后只等面板。
AFFAIRS_ENTRY = replace(NAVIGATION, stable=3.0, attempts=1)


def courtyard_affairs_recent(config):
    last = config.idle_store.read_task_state('CourtyardAffairs').get('completed_at')
    return isinstance(last, (int, float)) and 0 <= time() - last < 3600


class LoginHandler(LoginBase, RestartAssets, GameUiAssets, LoginChannelAssets, GeneralBuff):
    character: str

    def __init__(self, *wargs, **kwargs):
        super().__init__(*wargs, **kwargs)
        self.O_LOGIN_SPECIFIC_SERVE = deepcopy(self.O_LOGIN_SPECIFIC_SERVE)
        self.set_specific_usr(self.config.restart.login_character_config.character)
        self.mail_harvested = 0  # 添加执行标记

    def app_handle_login(self) -> bool:
        self.device.stuck_record_clear()
        self.device.click_record_clear()
        self._app_handle_login()
        return True

    def courtyard_affairs(self):
        """每日琐事和宠物喂养共用回执。只在确认成功或暂无事务后记完成时间。"""
        if not self._run_courtyard_affairs():
            return False
        self.config.idle_store.update_task_state('CourtyardAffairs', completed_at=time())
        return True

    def _run_courtyard_affairs(self):
        entry = self.ui_step('进入庭院事务', AFFAIRS_ENTRY)
        recovery = CourtyardRecovery(entry)
        arrived = StableObservation()
        try:
            while True:
                now = entry.frame()
                if self.appear(self.I_COURTYARD_AFFAIRS_PAGE):
                    if self.ui_dialog_visible() or self.appear(self.I_UI_REWARD):
                        arrived.reset()
                    elif arrived.matches(now, 0.25, self.I_COURTYARD_AFFAIRS_PAGE.name):
                        entry.check()
                        entry.finish()
                        break
                    continue
                arrived.reset()
                if submit_panel_entry(self, recovery, 'affairs'):
                    entry.deadline = min(entry.deadline, entry.last_click + 2)
        except CourtyardRefreshTimeout:
            raise
        except TransitionTimeout:
            logger.warning(f'进入庭院事务超时，已点击 {entry.attempts} 次，未确认事务面板')
            return False

        step = self.ui_step('庭院事务', SUBMIT)
        claimed_at = None
        daily = confirmed = submitted = False
        while True:
            now = step.frame()
            if self.appear(self.I_NO_TASKS_COMPLETE):
                step.finish('暂无可完成事务')
                logger.info('[庭院] 暂无可完成事务')
                return True
            if self.appear(self.I_SUCCESS_CLAIMED):
                step.finish()
                logger.info('✅ 庭院事务领取成功！')
                return True
            if confirmed:
                continue
            if self.appear(self.I_UI_CONFIRM):
                if claimed_at is None or not step.submit(self.I_UI_CONFIRM):
                    continue
                confirmed = True
            elif self.ui_dialog_visible() or not self.appear(self.I_COURTYARD_AFFAIRS_PAGE):
                continue
            elif not submitted and self.appear(self.I_COMPLETE_WITH_ONE_CLICK):
                # 切到日常后，原来的未选中页签仍可见时不能再提交。
                if claimed_at is not None and self.appear(self.I_DAILY):
                    continue
                if not step.submit(self.I_COMPLETE_WITH_ONE_CLICK):
                    continue
                submitted = True
                claimed_at = step.last_click
            elif not daily and self.appear(self.I_DAILY):
                # 一键完成后优先等回执，不因下一帧同时识别到日常就立刻切页。
                if claimed_at is not None and now - claimed_at < 1:
                    continue
                if not step.submit(self.I_DAILY):
                    continue
                daily = True
                submitted = False
            else:
                continue
            step.finish('已提交')
            step = self.ui_step('庭院事务', SUBMIT, step.remaining())

    def _app_handle_login(self):
        """登录期间使用十分钟无操作检测，结束后恢复设备原有计时器。"""
        previous_timers = self.device.stuck_timer, self.device.stuck_timer_long
        self.device.stuck_timer = Timer(600).start()
        self.device.stuck_timer_long = Timer(600).start()
        try:
            self._handle_login()
        finally:
            self.device.stuck_timer, self.device.stuck_timer_long = previous_timers
            self.device.stuck_record_clear()

    def _login_recovered(self):
        return False

    def _login_popup(self):
        return False

    def _handle_login(self, timeout_timer=None):
        """
        最终是在庭院界面
        :return:
        """
        logger.hr('应用登录')
        unknown_courtyard = Timer(5)
        icons = [deepcopy(icon) for icon in LOGIN_SCREEN_TEMPLATES]
        observation = None
        while 1:
            if timeout_timer and timeout_timer.reached():
                return False
            self.screenshot()
            if timeout_timer and timeout_timer.reached():
                return False
            # 只有连续两帧都进入图标分支才继承计时，弹窗和丢帧均中断观察。
            previous, observation = observation, None
            # 渠道服登陆页面
            if self.appear(self.I_QD_READ_AND_AGREED):
                raise RequestHumanTakeover('渠道服登录需要手动确认协议，请完成登录后再启动配置')

            if self._login_recovered():
                return True
            if courtyard_page_visible(self.device.image):
                if self.appear(self.I_LOGIN_SCROOLL_CLOSE, threshold=0.9):
                    self.appear_then_click(self.I_LOGIN_SCROOLL_CLOSE, interval=2, threshold=0.9)
                    continue
                logger.info('✅ 识别到已适配庭院，登录成功')
                return True
            if refresh_unknown_courtyard(self, timeout_timer.remain() if timeout_timer else 15):
                unknown_courtyard.clear()
                continue
            if self.appear([self.I_LOGIN_SCROOLL_OPEN, self.I_LOGIN_SCROOLL_CLOSE]):
                if not unknown_courtyard.started():
                    unknown_courtyard.start()
                elif unknown_courtyard.reached():
                    raise GameStuckError('未识别到已适配的庭院皮肤，请检查庭院皮肤及画面遮挡')
            else:
                unknown_courtyard.clear()

            # 4399登录会遇到活动-点击叉号
            if self._login_popup():
                continue
            if self.appear_then_click(self.I_LOGIN_CLOSE, interval=1):
                logger.info('4399登录会遇到活动-点击叉号')
                continue
            if self.appear_then_click(self.I_ACCEPT_AGREEMENT, interval=1):
                logger.info('接受协议')
                continue

            # 点击取消
            if self.appear_then_click(self.I_CANCEL, interval=0.6):
                logger.info('点击取消按钮')
                continue
            # 右上角的红色的关闭
            if self.appear_then_click(self.I_BACK_RED, interval=1.6):
                logger.info('点击红色关闭按钮')
                continue
            # 左上角的黄色关闭
            if self.appear_then_click(self.I_BACK_YELLOW, interval=0.6):
                logger.info('点击黄色关闭按钮')
                continue
            # 创建角色, 误入新区直接重启
            if self.appear(self.I_CREATE_ACCOUNT):
                logger.warning('创建角色, 误入新区直接重启')
                raise GameStuckError('出现创建角色界面')

            # 位置也作为键，移动一个像素或更换模板都从当前帧重新计时。
            icon = next((rule for rule in icons if self.appear(rule)), None)
            if icon is not None:
                observation = previous or StableObservation()
                if observation.matches(monotonic(), 2, (icon.name, tuple(icon.roi_front))):
                    if timeout_timer and timeout_timer.reached():
                        return False
                    self.click(self.C_LOGIN_ENTER_GAME, interval=3)
                continue

            # 同服多角色选择页
            if self.appear(self.I_LOGIN_SPECIFIC_SERVE, interval=0.6) and self.ocr_appear_click(self.O_LOGIN_SPECIFIC_SERVE, interval=0.6):
                logger.info('[登录] 已选择同服角色')
                while True:
                    self.screenshot()
                    if timeout_timer and timeout_timer.reached():
                        return False
                    if self.appear(self.I_LOGIN_SPECIFIC_SERVE):
                        self.click(self.C_LOGIN_ENSURE_LOGIN_CHARACTER_IN_SAME_SVR, interval=2)
                        continue
                    break
                logger.info('登录指定用户')
                continue

    def harvest(self, enable_mail=False):
        """
        获得奖励
        :return: 如果没有发现任何奖励后退出
        """
        logger.hr('收取奖励')
        timer_harvest = Timer(2)  # 如果连续2秒没有发现任何奖励，退出
        while 1:
            self.screenshot()

            # 是否启用插画？-点击取消
            if self.appear_then_click(self.I_CANCEL):
                logger.info('是否启用插画？-点击取消')
                continue
            # 红色的关闭
            if self.appear_then_click(self.I_BACK_RED, interval=1):
                timer_harvest.reset()
                continue
            # 点击'获得奖励'
            if self.ui_reward_appear_click():
                timer_harvest.reset()
                continue
            # 获得奖励
            if self.appear_then_click(self.I_REWARD, interval=0.2):
                timer_harvest.reset()
                continue
            # 偶尔会打开到聊天频道
            if self.appear_then_click(self.I_HARVEST_CHAT_CLOSE, interval=1):
                timer_harvest.reset()
                continue
            # 偶尔会进入其他页面
            # 左上角的黄色关闭
            if self.appear_then_click(self.I_BACK_YELLOW, interval=0.6):
                timer_harvest.reset()
                logger.info('关闭黄色关闭按钮')
                continue
            if self.appear_then_click(self.I_LIAO_MESSAGE, interval=1):
                timer_harvest.reset()
                logger.info('关闭寮消息通知')
                continue
            # 关闭阴阳师精灵提示
            if self.appear_then_click(self.I_LOGIN_LOGIN_ONMYOJI_GENIE):
                logger.info("关闭阴阳师精灵提示")
                continue
            # 各种邀请框
            self.reject_invite()

            # # 勾玉
            # if self.appear_then_click(self.I_HARVEST_JADE, interval=1.5):
            #     timer_harvest.reset()
            #     continue
            # # 签到
            # if self.appear_then_click(self.I_HARVEST_SIGN, interval=1.5):
            #     self.wait_until_appear(self.I_HARVEST_SIGN_2, wait_time=2)
            #     timer_harvest.reset()
            #     continue
            # # 某些活动的特殊签到，有空看到就删掉
            # if self.appear_then_click(self.I_HARVEST_SIGN_3, interval=0.7):
            #     timer_harvest.reset()
            #     continue
            # if self.appear_then_click(self.I_HARVEST_SIGN_4, interval=1):
            #     timer_harvest.reset()
            #     continue
            # if self.appear_then_click(self.I_HARVEST_SIGN_2, interval=1.5):
            #     self.wait_until_appear(self.I_LOGIN_RED_CLOSE, wait_time=2)
            #     timer_harvest.reset()
            #     continue
            # # 999天的签到福袋
            # if self.appear_then_click(self.I_HARVEST_SIGN_999, interval=1.5):
            #     timer_harvest.reset()
            #     continue
            # # 体力
            # if self.appear_then_click(self.I_HARVEST_AP, interval=1, threshold=0.7):
            #     timer_harvest.reset()
            #     continue
            # # 御魂觉醒加成
            # if self.appear_then_click(self.I_HARVEST_SOUL, interval=1):
            #     timer_harvest.reset()
            #     continue
            # # 寮包
            # if self.appear_then_click(self.I_HARVEST_GUILD_REWARD, interval=2):
            #     timer_harvest.reset()
            #     continue
            # 自选御魂
            # if self.appear(self.I_HARVEST_SOUL_1):
            #     logger.info('Select soul 1')
            #     self.ui_click(self.I_HARVEST_SOUL_1, stop=self.I_HARVEST_SOUL_2)
            #     self.ui_click(self.I_HARVEST_SOUL_2, stop=self.I_HARVEST_SOUL_3, interval=3)
            #     self.ui_click_until_disappear(click=self.I_HARVEST_SOUL_3)
            #     timer_harvest.reset()
            #     continue

            # 判断是否勾选了收取邮件（不收取邮件可以查看每日收获）
            if enable_mail:
                # 只执行一次邮件收取
                if self.mail_harvested < 3:
                    if self.appear(self.I_MAIL_RED_DOTS, interval=1) and self.appear_then_click(
                            self.I_HARVEST_MAIL_TOP_RIGHT, interval=1):
                        if self.wait_until_appear(self.I_HARVEST_MAIL_TITLE, wait_time=2):
                            while 1:
                                self.screenshot()
                                # 如果没有出现 ‘收取全部’ 也没有出现 ‘还未读的邮件’ 那就可以退出了
                                if not self.appear(self.I_HARVEST_MAIL_ALL) and not self.appear(
                                        self.I_HARVEST_MAIL_OPEN) and not self.appear(self.I_CANCEL):
                                    logger.info('邮件已全部收取')
                                    break
                                if self.appear_then_click(self.I_CANCEL, interval=1):
                                    continue
                                if self.appear_then_click(self.I_HARVEST_MAIL_ALL, interval=1):
                                    self.wait_until_appear_then_click(self.I_HARVEST_MAIL_CONFIRM, wait_time=2)
                                    continue
                                if self.appear_then_click(self.I_HARVEST_MAIL_OPEN, interval=1):
                                    continue
                        timer_harvest.reset()
                        self.mail_harvested += 1  # 设置标记为已执行
                        continue

            # 3秒内没有发现任何奖励，退出
            if not timer_harvest.started():
                timer_harvest.start()
            else:
                if timer_harvest.reached():
                    logger.info('没有更多奖励')
                    return

    def set_specific_usr(self, character: str):
        self.character = character
        self.O_LOGIN_SPECIFIC_SERVE.keyword = character

# if __name__ == '__main__':
#     from module.config.config import Config
#     c = Config('wy')
#     t = LoginHandler(c)
#     t.app_handle_login()
