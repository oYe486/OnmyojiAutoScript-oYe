# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
import difflib

import copy
from module.atom.image import RuleImage

from module.base.click_policy import SUBMIT
from module.base.timer import Timer
from module.base.ui_transition import StableObservation, TransitionTimeout
from module.exception import BigGodSignInError, TaskEnd
from module.logger import logger
from module.ocr.common import BoxedResult
from tasks.Component.GeneralBuff.general_buff import GeneralBuff
from tasks.Component.Summon.summon import Summon
from tasks.DailyTrifles.assets import DailyTriflesAssets
from tasks.DailyTrifles.big_god import BigGodApp
from tasks.DailyTrifles.big_god_welfare import BigGodWelfare
from tasks.DailyTrifles.page import page_store_sign, page_mall_special, page_summon_store, page_shikigami_debris, page_guild_wish
from tasks.GameUi.page import page_summon, page_guild, page_friends, page_main
from tasks.Restart.back_up.back_up_log import BackUp
from tasks.Restart.login import LoginHandler
from tasks.GameUi.page import win_list
from typing import List, Callable

class ScriptTask(Summon, DailyTriflesAssets, GeneralBuff):
    """ 每日琐事 """

    def run(self):
        con = self.config.daily_trifles.trifles_config
        # 日志备份
        if con.enable_backup_log:
            logger.info('[日常] 开始处理日志备份')
            BackUp().run()

        if con.enable_mail or con.enable_courtyard_affairs:
            login_handler = LoginHandler(config=self.config, device=self.device)
            if con.enable_mail:
                logger.info('[日常] 开始处理邮件领取')
                self.ui_goto_page(page_main)
                login_handler.harvest(con.enable_mail)
            if con.enable_courtyard_affairs:
                logger.info('[日常] 开始处理庭院事务')
                self.ui_goto_page(page_main)
                login_handler.courtyard_affairs()

        # 每日召唤
        if con.one_summon:
            logger.info('[日常] 开始处理每日召唤')
            self.summon_one()
        # 召唤厕纸
        if con.broken_amulet:
            logger.info('[日常] 开始处理召唤厕纸')
            self._broken_amulet(con.broken_amulet)
        # 式神集结
        if con.shikigami_massed:
            logger.info('[日常] 开始处理式神集结')
            self.massed_run()
        if con.copper_box:
            # 召唤商店 铜铃礼包
            logger.info('[日常] 开始处理铜铃礼包')
            self.run_summon_store()
        # 友情点 （现在已经可以通过庭院任务获取了）
        # if con.friend_love:
        #     logger.info('[日常] 开始处理友情点')
        #     self.run_friend_love()
        # 吉闻
        if con.luck_msg:
            logger.info('[日常] 开始处理吉闻')
            self.run_luck_msg()
        # 商店签到
        if con.store_sign:
            logger.info('[日常] 开始处理商店签到')
            self.run_store_sign()
        # 购买寿司体力
        if con.buy_sushi_count > 0:
            logger.info('[日常] 开始处理购买寿司体力')
            self.run_buy_sushi()
        # 招募寮成员
        if con.recruit_members:
            logger.info('[日常] 开始处理招募寮成员')
            self.run_recruit_members()
        # 抽奖箱抽奖
        if con.lottery_box:
            logger.info('[日常] 开始处理抽奖箱抽奖')
            self.check_lottery_box()
        # 召唤式神碎片
        if con.shikigami_debris:
            logger.info('[日常] 开始处理召唤式神碎片')
            self.run_shikigami_debris()
        if self.config.daily_trifles.guild_donate.enable:
            self.run_guild_donate()

        if con.big_god_sign_in:
            logger.info('[日常] 开始处理大神签到')
            try:
                BigGodApp(self.device).sign_in()
            except BigGodSignInError as e:
                message = f"大神签到失败: {e}"
                logger.error(message)
                self.push_notify(content=message)
            else:
                BigGodWelfare(self).run()

        self.set_next_run('DailyTrifles', success=True, finish=False)
        raise TaskEnd('DailyTrifles')

    def run_guild_donate(self):
        logger.hr('寮碎片捐赠', 2)
        self.ui_goto_page(page_guild_wish)
        timeout_timer = Timer(2).start()
        while not timeout_timer.reached():
            self.screenshot()
            if self.appear(self.I_DT_GW_THANKS):
                self.ui_click(self.I_DT_GW_THANKS, self.I_DT_GW_THANKED, interval=0.8)
                timeout_timer.reset()
                continue
        self.appear_then_click(self.I_BACK_RED)
        donate_datas: list = [
            (self.config.daily_trifles.guild_donate.guild_member_list_v,
             lambda : self.switch_select(self.I_DT_GW_GUILD_MEMBER_SELECTED, self.I_DT_GW_FRIEND_SELECTED, self.I_DT_GW_SELECT_GUILD_MEMBER),
             self.config.daily_trifles.guild_donate.name_check),
            (self.config.daily_trifles.guild_donate.friend_list_v,
             lambda : self.switch_select(self.I_DT_GW_FRIEND_SELECTED, self.I_DT_GW_GUILD_MEMBER_SELECTED, self.I_DT_GW_SELECT_FRIEND),
             self.config.daily_trifles.guild_donate.name_check)
        ]
        all_done = True
        for name_list, switch_func, name_check in donate_datas:
            # 分别执行两个名单，前一个名单失败也不能跳过后一个名单。
            donate_ret = self.donate(name_list, switch_func, name_check)
            all_done = all_done and donate_ret
        if self.config.daily_trifles.guild_donate.auto_get_rewards:
            self.guild_donate_get_reward()

    def donate(self, name_list: List[str], switch_func: Callable, name_check: bool) -> bool:
        """执行碎片捐赠流程

        :param name_list: 待捐赠碎皮的名称列表
        :param switch_func: 切换好友/阴阳寮/...的方法
        :param name_check: 是否使用ocr检查用户名
        :return: 是否全部捐赠成功 (出现检索名称后为空或者碎皮不足都是False, 仅全部捐成功才是True)
        """
        all_done = True
        for name in name_list:
            switch_func()
            self.swipe(self.S_DT_GW_OPEN_SEARCH, interval=1.2)  # 向下滑动拉出搜索框
            # 从按照交换搜索切换到按名称搜索
            self.switch_select(self.I_DT_GW_SEARCH_BY_NAME, self.I_DT_GW_SEARCH_BY_SWAP, self.I_DT_GW_SELECT_BY_NAME)
            self.appear_then_click(self.I_DT_GW_CLEAR_SEARCH)  # 清除搜索框内容
            self.ui_click(self.C_DT_GW_INPUT_SEARCH, self.I_DT_GW_CONFIRM, interval=1.5)  # 点击搜索框
            self.click(self.C_DT_GW_CLICK_INPUT)  # 点击名称输入框
            # uiautomator2 通过 FastInputIME 传输 UTF-8 文本，并在必要时回退到 set_text
            logger.debug('[日常] 正在输入祈愿目标')
            self.device.u2.send_keys(name, clear=True)
            self.ui_click_until_disappear(self.I_DT_GW_CONFIRM, interval=1.5)  # 点击确定
            donate_btn = self.I_DT_GW_DONATE
            if name_check:  # 若有多个相同前缀名称, 则需要取出一样的或最相近的名称
                name_roi = self.find_target_name(name)
                if name_roi is None:
                    logger.warning('[日常] 未确认祈愿目标')
                    all_done = False
                    continue
                # 设置赠与按钮back与对应name同一行
                donate_btn.roi_back = [name_roi[0]-5, name_roi[1] - 15, 850, 90]  # 设置赠与按钮back区域和对应name同一行
            self.I_DT_GW_FULL.roi_back = donate_btn.roi_back  # 设置已捐满标志back区域和赠与按钮同一行
            self.I_DT_GW_INSUFFICIENT.roi_back = donate_btn.roi_back  # 设置碎片不足标志back区域和赠与按钮同一行
            donate_ret = self.process_donate(donate_btn, name)
            all_done = all_done and donate_ret  # 有一次没成功则all_done永远False
        return all_done

    def process_donate(self, donate_btn: RuleImage, name: str) -> bool:
        """捐赠式神碎片
        TODO: 游戏有bug,搜索结束之后会突然神经展开全部寮友/好友,会有一瞬间识别到了好友,点击捐赠结果实际捐错人了

        :param name: 被捐方名称
        :param donate_btn: 赠与按钮
        :return: 捐赠是否成功(点击了捐赠/确定/识别到已满都认为成功)
        """
        timeout_timer = Timer(3).start()
        donated = False  # 判断是否已执行捐赠
        while not timeout_timer.reached():
            self.screenshot()
            if self.appear(self.I_DT_GW_SEARCH_EMPTY):
                logger.warning('未找到祈愿记录，跳过')
                if self.config.daily_trifles.guild_donate.notify_enable:
                    self.config.notifier.push(title='好友搜索失败', content=f'{name} 搜索失败, 没有搜索到对应用户, 无法捐赠')
                return False
            if not donated and self.appear_then_click(donate_btn, interval=2.5):
                timeout_timer.reset()
                # 点击后，等待所有弹窗消失（确认、奖励），然后重新定位
                post_click_timeout = Timer(3).start()
                while not post_click_timeout.reached():
                    self.screenshot()
                    # 处理确认弹窗
                    if self.appear(self.I_UI_SURE, interval=0.6):
                        self.ui_get_reward(self.I_UI_SURE, click_interval=1.5)
                        donated = True
                    # 如果没有弹窗了，退出子循环
                    if not self.appear(self.I_UI_REWARD) and not self.appear(self.I_UI_REWARD):
                        break
                if donated:
                    # 处理了弹窗，视为捐赠成功
                    logger.info('[日常] 碎片捐赠成功')
                    return True
                else:
                    # 子循环结束后，重新定位目标行（因为如果被搜索到的玩家有多个，被赠与方被赠送满了就会下沉到最后位置）
                    new_roi = self.find_target_name(name)
                    if new_roi is None:
                        logger.info('[日常] 捐赠后该条目已消失')
                        return False
                    # 更新三个按钮的 ROI
                    new_roi_back = [new_roi[0] - 5, new_roi[1] - 15, 850, 90]
                    donate_btn.roi_back = new_roi_back
                    self.I_DT_GW_FULL.roi_back = new_roi_back
                    self.I_DT_GW_INSUFFICIENT.roi_back = new_roi_back
                    logger.debug(f"捐赠后更新识别区域 {new_roi_back}")
                    continue

            if self.appear(self.I_DT_GW_INSUFFICIENT, interval=0.6):
                logger.info('[日常] 碎片不足，跳过捐赠')
                if self.config.daily_trifles.guild_donate.notify_enable:
                    self.config.notifier.push(title='捐赠碎片不足', content=f'捐给{name}的碎片不足, 请上线查看')
                return False
            if self.appear(self.I_DT_GW_FULL, interval=0.6):
                logger.info('[日常] 碎片捐赠成功')
                donated = True
        return donated

    def find_target_name(self, name) -> List[int]:
        """寻找目标名称
        :param name: 名称
        :return: [x, y, w, h]
        """
        timeout_timer = Timer(3).start()
        name_roi: List[int] = None
        # TODO: 这里只找了第一页, 若相似名称过多后续需要添加翻页继续找功能
        while not timeout_timer.reached():
            self.screenshot()
            if self.appear(self.I_DT_GW_SEARCH_EMPTY):  # 空的直接退出
                if self.config.daily_trifles.guild_donate.notify_enable:
                    self.config.notifier.push(title='好友搜索失败', content=f'没有搜索到对应用户 {name}, 无法捐赠')
                return None
            text_results = self.O_DT_GW_NAME.detect_and_ocr(self.device.image)
            mx_similarity = 0.5
            for result in text_results:
                if result.ocr_text == name:
                    return self.extract_roi(result)  # 名称一模一样则直接返回
                similarity = difflib.SequenceMatcher(None, result.ocr_text, name).ratio()
                if similarity > mx_similarity:
                    mx_similarity = similarity
                    name_roi = self.extract_roi(result)
            if name_roi is None:
                continue
            return name_roi  # 找到了直接退出
        return name_roi

    def extract_roi(self, result: BoxedResult) -> list[int]:
        """从ocr结果提取对应的roi坐标"""
        x = self.O_DT_GW_NAME.roi[0] + result.box[0, 0]
        y = self.O_DT_GW_NAME.roi[1] + result.box[0, 1]
        w, h = result.box[1, 0] - result.box[0, 0], result.box[2, 1] - result.box[0, 1]
        return [x, y, w, h]

    def guild_donate_get_reward(self):
        """领取捐赠碎片的奖励"""
        timeout_timer = Timer(3).start()
        has_reward = False
        while not timeout_timer.reached():
            self.screenshot()
            if self.appear(self.I_BACK_RED, interval=0.6):
                break
            if self.appear(self.I_DT_GW_DONATE_RECORD_RED):
                self.ui_click(self.I_DT_GW_DONATE_RECORD, self.I_BACK_RED, interval=1.2)
                has_reward = True
                continue
        if not has_reward:
            logger.info('[日常] 当前无奖励可领')
            return
        timeout_timer.reset()
        while not timeout_timer.reached():
            self.screenshot()
            if self.ui_reward_appear_click():
                continue
            if self.appear_then_click(self.I_UI_SURE, interval=0.6):
                continue
            if self.appear_then_click(self.I_DT_GW_DONATE_RECORD_THANKS, interval=1.5):  # 受赠界面的一键感谢
                timeout_timer.reset()
                continue
            if self.appear(self.I_DT_GW_DONATE_RED, interval=2.5):  # 赠予界面的一键领取
                self.ui_click(self.I_DT_GW_GIVE, self.I_DT_GW_ONE_COLLECT)
                self.appear_then_click(self.I_DT_GW_ONE_COLLECT, interval=0.6)
                timeout_timer.reset()
                continue
        self.ui_click_until_disappear(self.I_BACK_RED)

    def switch_select(self, target: RuleImage, other: RuleImage, select: RuleImage):
        """切换选中的元素"""
        while True:
            self.screenshot()
            if self.appear(target):
                break
            if self.appear_then_click(select, interval=0.6):
                continue
            if self.appear_then_click(other, interval=1.8):
                continue

    def run_shikigami_debris(self):
        if not self.ui_goto_page(page_shikigami_debris):
            return
        self.ui_transition(self.I_PAGE_SHIKIGAMI_DEBRIS, self.I_UI_SURE, policy=SUBMIT,
                           block_dialog=False, require_input=True, guard=lambda: not self.ui_dialog_visible())
        self.ui_transition(self.I_UI_SURE, lambda: not self.appear(self.I_UI_SURE),
                           policy=SUBMIT, block_dialog=False)

    def check_lottery_box(self):
        if not self.ui_goto_page(page_guild) or not self.wait_until_appear(self.I_LOTTERY_BOX, wait_time=2):
            logger.info('未发现抽奖箱')
            return
        self.ui_transition(self.I_LOTTERY_BOX, self.I_LOTTERY_BOX_PAGE, timeout=5)
        previous = None
        confirmed = None
        step = self.ui_step('抽奖箱', SUBMIT)
        reading = StableObservation()
        while True:
            now = step.frame()
            if self.appear(self.I_UI_REWARD, threshold=0.6):
                reading.reset()
                self.ui_dismiss_reward(timeout=step.remaining())
                continue
            if self.ui_dialog_visible() or not self.appear(self.I_LOTTERY_BOX_PAGE):
                reading.reset()
                continue
            current, remaining, total = self.ocr_result(self.O_LOTTERY_NUMBER)
            if total <= 0 or not 0 <= current <= total or current + remaining != total:
                reading.reset()
                continue
            # 上一抽的回执不能被随后回闪的旧余额或另一总数替代。
            if previous is None and confirmed is not None and (current, total) != confirmed:
                reading.reset()
                continue
            # 奖励关闭后次数可能尚未更新。仅承认同一总数下恰好扣除的一次。
            if previous is not None and previous != (current + 1, total):
                reading.reset()
                continue
            if previous is not None or current == 0:
                if not reading.matches(now, 0.25, (current, total)):
                    continue
                step.check()
                step.finish()
                logger.info(f'[抽奖] 已确认剩余 {current}/{total} 次')
                if current == 0:
                    return
                confirmed = current, total
                previous = None
                step = self.ui_step('抽奖箱', SUBMIT)
                reading.reset()
                continue
            reading.reset()
            if step.submit(self.S_SWIPE_LOTTERY_BOX, key=(current, total), position=self.I_LOTTERY_BOX_PAGE.roi_front,
                           action=lambda: self.swipe(self.S_SWIPE_LOTTERY_BOX, interval=0.5)):
                previous = (current, total)

    def run_summon_store(self):
        if not self.ui_goto_page(page_summon_store):
            return
        # 幸运商店、免费入口、免费确认是三个不同按钮。旧按钮残留不能再次兑换。
        over = self.I_SUMMON_STORE_FREE_OVER
        free = self.I_SUMMON_STORE_FREE
        confirm = self.I_SUMMON_STORE_FREE_1
        try:
            self.ui_transition(self.I_SUMMON_STORE_LUCKY, [over, free], timeout=3)
            if not self.appear(over):
                self.ui_transition(free, [over, confirm], policy=SUBMIT, timeout=3, require_input=True,
                                   block_dialog=False, guard=lambda: not self.ui_dialog_visible())
                if self.appear(confirm):
                    self.ui_transition(confirm, [over, self.I_UI_REWARD], policy=SUBMIT, timeout=3,
                                       require_input=True, block_dialog=False)
                    if self.appear(self.I_UI_REWARD):
                        self.ui_dismiss_reward()
        except TransitionTimeout:
            logger.info('召唤商店未确认免费礼包')
            return

        remaining = [(self.I_FREE_1, self.I_FREE_1_OVER), (self.I_FREE_2, self.I_FREE_2_OVER),
                     (self.I_FREE_3, self.I_FREE_3_OVER)]

        def available():
            if not self.appear(over) or self.ui_dialog_visible():
                return None
            if self.appear(self.I_UI_REWARD, threshold=0.6):
                return self.I_UI_REWARD
            for button, taken in remaining:
                if not self.appear(taken) and self.appear(button):
                    return button
            if all(self.appear(taken) for _, taken in remaining):
                return False
            return None

        claimed = False
        while remaining:
            try:
                target = self.ui_wait_value(available, stage='确认可领铜铃礼包', timeout=3)
                if target is False:
                    break
                if target is self.I_UI_REWARD:
                    self.ui_dismiss_reward()
                    continue
                pair = next(pair for pair in remaining if pair[0] is target)
                self.ui_transition(target, lambda taken=pair[1]: self.appear(taken)
                                   or self.appear(self.I_UI_REWARD, threshold=0.6),
                                   policy=SUBMIT, timeout=3, guard=lambda: self.appear(over))
                remaining.remove(pair)
            except TransitionTimeout:
                logger.info('未确认铜铃礼包领取状态')
                break
            if self.appear(self.I_UI_REWARD, threshold=0.6):
                self.ui_dismiss_reward()
            claimed = True
        if claimed:
            self.save_image(wait_time=0, task_name='铜铃礼包')

    def massed_run(self):
        if not self.ui_goto_page(page_summon):
            return
        self.screenshot()
        if not self.appear(self.I_MASSED):
            return
        self.ui_transition(self.I_MASSED, [self.I_AFTER_ON, self.I_BATTLE])
        if self.appear(self.I_AFTER_ON):
            self.ui_transition(self.I_AFTER_ON, self.I_BATTLE, policy=SUBMIT)

        had_marker = 'BATTLE_STATUS_S' in self.device.detect_record
        try:
            self._run_trials()
        finally:
            if not had_marker:
                self.device.detect_record.discard('BATTLE_STATUS_S')

    def _run_trials(self):
        # 一轮试炼只挑战一次。识别胜利并处理结算后才允许进入下一轮。
        trial = self.ui_step('式神集结试炼', SUBMIT)
        battle = None
        unchanged = StableObservation()
        while True:
            now = (battle or trial).frame()
            if self.appear(win_list):
                if self.appear_then_click(win_list, interval=1):
                    trial = self.ui_step('式神集结试炼', SUBMIT)
                    battle = None
                unchanged.reset()
                continue
            if self.appear(self.I_CLICK_ANY_POSITION):
                self.ui_transition(self.I_CLICK_ANY_POSITION, lambda: not self.appear(self.I_CLICK_ANY_POSITION),
                                   policy=SUBMIT, timeout=(battle or trial).remaining())
                unchanged.reset()
                continue
            if battle is not None:
                if not self.appear(self.I_BATTLE) or self.ui_dialog_visible():
                    unchanged.reset()
                elif unchanged.matches(now, 4, True):
                    logger.info('试炼未进入战斗，停止挑战')
                    return
                continue
            if self.appear(self.I_BATTLE) and not self.ui_dialog_visible():
                if trial.submit(self.I_BATTLE):
                    self.device.stuck_record_add('BATTLE_STATUS_S')
                    trial.finish('已提交')
                    battle = self.ui_step('等待集结试炼结算', SUBMIT, self.device.stuck_timer_long.limit)
                continue
            if self.appear(self.I_AFTER_ON):
                self.ui_transition(self.I_AFTER_ON, self.I_BATTLE, policy=SUBMIT, timeout=trial.remaining())
            elif self.appear(self.I_MASSED):
                self.ui_transition(self.I_MASSED, [self.I_AFTER_ON, self.I_BATTLE], timeout=trial.remaining())

    def run_luck_msg(self):
        if not self.ui_goto_page(page_friends):
            return
        self._friend_page(self.I_LUCK_TITLE, [self.I_LUCK_MSG])
        logger.info('开始查看吉闻')
        self._friend_reward([self.I_ONE_CLICK_BLESS, self.I_CLICK_BLESS], '收取吉闻超时')

    def run_friend_love(self):
        if not self.ui_goto_page(page_friends):
            return
        self._friend_page(self.I_L_LOVE, [self.I_L_FRIENDS, self.I_L_FRIENDS_SELECT])
        logger.info('开始好友点赞')
        self._friend_reward([self.I_L_COLLECT], '收取友情点超时')

    def _friend_page(self, destination, entries):
        remaining = [self.I_FRIENDSHIP_UP, *entries]
        step = self.ui_step('打开好友面板', SUBMIT)
        while True:
            step.frame()
            if self.appear(destination):
                return
            button = next((item for item in remaining if self.appear(item)), None)
            if button is None:
                continue
            following = [destination, *(entry for entry in remaining if entry is not button and not self.appear(entry))]
            self.ui_transition(button, lambda button=button, following=following: not self.appear(button)
                               or self.appear(following), timeout=step.remaining())
            remaining.remove(button)

    def _friend_reward(self, buttons, message):
        # 一键祝福可能先打开确认面板。每种按钮只点一次，奖励层优先。
        step = self.ui_step(message, SUBMIT, timeout=5)
        sent = set()
        try:
            while True:
                step.frame()
                if self.appear(self.I_UI_REWARD, threshold=0.6):
                    self.ui_dismiss_reward(timeout=step.remaining())
                    return
                if self.ui_dialog_visible():
                    continue
                target = next((item for item in reversed(buttons) if self.appear(item)), None)
                if target is not None and target.name not in sent and step.submit(target):
                    sent.add(target.name)
                    step.finish('已提交')
                    step = self.ui_step(message, SUBMIT, step.remaining())
        except TransitionTimeout:
            self.save_image(content=message, wait_time=0, image_type=True, push_flag=True)

    def run_store_sign(self):
        if not self.ui_goto_page(page_store_sign):
            return
        self.reject_invite()
        try:
            self.ui_transition(self.I_GIFT_RECOMMEND, self.I_GIFT_SIGN, timeout=5)
        except TransitionTimeout:
            self.save_image(content="每日签到超时", push_flag=True, wait_time=0, image_type=True)
            return
        self.reject_invite()
        try:
            self.ui_claim_reward(self.I_GIFT_SIGN, timeout=10)
        except TransitionTimeout:
            self.save_image(content="未发现每日签到", push_flag=True, wait_time=0, image_type=True)
            return
        logger.info('领取商店签到奖励')

    def _sushi_price(self, marker):
        if not self.appear(marker):
            return None
        x, y, width, height = marker.roi_front
        price_ocr = copy.copy(self.O_STORE_SUSHI_PRICE)
        price_ocr.roi = [x + width, y + height - 30, 60, 30]
        text = str(price_ocr.detect_text(self.device.image)).strip()
        if not text.isdecimal():
            return None
        price = int(text)
        return price if price >= 60 and (price - 60) % 20 == 0 else None

    def run_buy_sushi(self):
        limit = self.config.daily_trifles.trifles_config.buy_sushi_count
        if limit <= 0 or not self.ui_goto_page(page_mall_special):
            return
        item, pay = self.I_SPECIAL_SUSHI, self.I_STORE_COST_TYPE_JADE

        def offer():
            if self.ui_dialog_visible() or self.appear([pay, self.I_UI_REWARD]):
                return None
            return self._sushi_price(item)

        price = self.ui_wait_value(offer, stage='核对体力标价')
        while (price - 60) // 20 < limit:
            self.ui_transition(item, pay, policy=SUBMIT, require_input=True,
                               guard=lambda price=price: offer() == price, stage='打开体力购买')
            # 先核对确认框的实际价格。确认后，商品页旧报价不能授权下一笔。
            def paid(price=price):
                return (self.appear(self.I_UI_REWARD, threshold=0.6) or offer() == price + 20)

            self.ui_transition(pay, paid, policy=SUBMIT, require_input=True,
                               guard=lambda price=price: self._sushi_price(pay) == price, stage='购买体力')
            logger.info(f'[购买] 体力购买已收到回执，价格 {price} 勾玉')
            price += 20
            if self.appear(self.I_UI_REWARD, threshold=0.6):
                self.ui_dismiss_reward()
                if (price - 60) // 20 < limit:
                    self.ui_wait_value(lambda price=price: price if offer() == price else None, stage='确认体力新标价')

    def run_recruit_members(self):
        self.ui_goto_page(page_guild)
        flush_count = 0
        timer = Timer(5)
        timer.start()
        while flush_count < 5:
            self.screenshot()
            if timer.reached():
                self.push_notify(content="招募寮成员超时，或没有管理权限")
                return
            if self.appear_then_click(self.I_POSTS):
                timer.reset()
                continue
            if self.appear_then_click(self.I_MEMBER_FLUSH, interval=1):
                flush_count += 1
                timer.reset()
                continue
            if self.appear_then_click(self.I_MEMBER_ADD, interval=0.5):
                timer.reset()
                continue
            if self.appear_then_click(self.I_RECRUIT_MEMBERS, interval=1):
                timer.reset()
                continue
            if self.appear_then_click(self.I_GUILD_MANAGEMENT_1, interval=1):
                timer.reset()
                continue
            if self.appear_then_click(self.I_GUILD_MANAGEMENT, interval=1):
                continue
            if self.appear_then_click(self.I_GUILD_INFO, interval=1):
                timer.reset()
                continue
        logger.info('进入招募成员')

    def _broken_amulet(self, num: int):
        if num <= 0 or not self.ui_goto_page(page_summon):
            return
        number = self.ui_wait_value(
            lambda: self.O_BA_AMOUNT_1.ocr(self.device.image) if self.appear(self.I_BM_ENTER) else None,
            stage='核对碎符数量')
        if number <= 0:
            logger.info('[碎符] 暂无可用符咒')
            return
        self.ui_transition(self.I_BM_ENTER, self.I_BM_CONFIRM, policy=SUBMIT, require_input=True,
                           guard=lambda: self.O_BA_AMOUNT_1.ocr(self.device.image) == number)
        count = 10

        def balance():
            if self.ui_dialog_visible() or not self.appear(self.I_BM_CONFIRM):
                return None
            current, _, cost = self.O_BA_AMOUNT_2.ocr(self.device.image)
            return current if cost == 10 and current >= 0 else None

        while count < min(number, num):
            # 只接受从入口余额逐批扣减的结果。提交前的 guard 会用新图连续复核。
            before = number - count
            if before <= 10:
                break
            self.ui_transition(self.I_BM_AGAIN, lambda before=before: balance() == before - 10, policy=SUBMIT,
                               guard=lambda before=before: balance() == before, require_input=True, stage='再次碎符')
            self.device.click_record_clear()
            count += 10
            logger.info(f'[碎符] 本批已确认消耗 10 张，剩余 {before - 10} 张')
        self.ui_transition(self.I_BM_CONFIRM, lambda: not self.appear(self.I_BM_CONFIRM), policy=SUBMIT)
        logger.info(f'碎符完成 {count}')


if __name__ == '__main__':
    from module.config.config import Config

    c = Config('du')
    t = ScriptTask(c)

    # t.run()
    t.run_guild_donate()
