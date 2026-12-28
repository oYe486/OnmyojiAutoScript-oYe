# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
import random
from enum import Enum
from module.base.click_policy import NAVIGATION, SUBMIT
from module.base.ui_transition import StableObservation, TransitionTimeout
from module.exception import TaskEnd, RequestHumanTakeover
from module.logger import logger
from tasks.CollectiveMissions.assets import CollectiveMissionsAssets
from tasks.CollectiveMissions.config import MissionsType
from tasks.GameUi.game_ui import GameUi
from tasks.GameUi.page import page_guild
from tasks.RichMan.page import page_shrine
from tasks.DailyTrifles.assets import DailyTriflesAssets


class MC(str, Enum):
    BL = '契灵'
    AW1 = '觉醒一'
    AW2 = '觉醒二'
    AW3 = '觉醒三'
    GR1 = '御灵一'
    GR2 = '御灵二'
    GR3 = '御灵三'
    SO1 = '御魂一'
    SO2 = '御魂二'
    FRIEND = '结伴同行'
    UNKNOWN = '未知'
    FEED = '养成'  # 喂N卡


class ScriptTask(GameUi, CollectiveMissionsAssets):
    """ 集体任务 """
    missions: list = []  # 用于记录三个的任务的种类

    def run_juan_jade(self):
        self.ui_goto_page(page_guild)
        self.ui_transition(DailyTriflesAssets.I_GUILD_INFO, self.I_ADD_GUID_ICON)
        self.ui_transition(self.I_ADD_GUID_ICON, self.I_HUA_LUN_BUTTON)
        for _ in range(2):
            self.screenshot()
            if not self.appear(self.I_HUA_LUN_BUTTON) or self.ui_dialog_visible():
                return
            self.swipe(self.S_SWIPE_HUA_LUN_BUTTON)
        if self.wait_until_appear(self.I_JUAN_GIDE, wait_time=2):
            self.ui_transition(self.I_JUAN_GIDE, lambda: not self.appear(self.I_JUAN_GIDE), policy=SUBMIT)

    def run(self):

        if self.config.collective_missions.missions_config.juan_jade:
            self.run_juan_jade()

        if not self.config.collective_missions.missions_config.donate_materials:
            self.set_next_run(task='CollectiveMissions', success=True, finish=True)
            raise TaskEnd('CollectiveMissions')

        missions_type = self.config.collective_missions.missions_config.missions_type

        target = MC.GR3
        target_1 = MC.GR1
        match missions_type:
            case MissionsType.AW:
                logger.info('Selecting 觉醒三')
                target = MC.AW3
                target_1 = MC.AW1
            case MissionsType.GR:
                logger.info('Selecting 御灵三')
                target = MC.GR3
                target_1 = MC.GR1
            case MissionsType.SO:
                logger.info('Selecting 御魂一')
                target = MC.SO1
                target_1 = MC.SO2
            case MissionsType.FEED:
                logger.info('Selecting N卡')
                target = MC.FEED
                target_1 = None

        remain = self.goto_cm_main()

        self.select_gr(target)
        if not self._donate_all(0, target, 1, remain):
            if target_1:
                self.ui_transition(self.I_BACK_RED, self.I_CM_RECORDS)
                self.select_gr(target_1)
                if not self._donate_all(0, target_1, 3, remain):
                    self.save_image(wait_time=0, push_flag=True, content=f'⚠️{target_1.value} 材料不足')

        # 设置任务结束
        self.next_run_task()

    def check_cm_number(self):
        logger.info('Checking CM number')
        # 判断今天是否已经完成了， 还是多少次数的任务
        self.screenshot()
        while 1:
            self.screenshot()
            if self.ui_reward_appear_click(True):
                continue
            if self.appear_then_click(self.I_CM_REWARDS, interval=1):
                continue
            current, remain, total = self.O_CM_NUMBER.ocr(self.device.image)
            if current == total == 30:
                # 设置任务结束
                self.next_run_task()
                break
            else:
                return remain

    def goto_cm_main(self):
        self.ui_goto_page(page_shrine)
        self.ui_transition(self.I_CM_CM, self.I_CM_RECORDS)
        logger.info('Start to detect missions')
        return self.check_cm_number()

    def next_run_task(self):
        self.screenshot()
        current, remain, total = self.O_CM_NUMBER.ocr(self.device.image)
        if not (current == total == 30):
            self.push_notify(content=f'❌ 集体任务未完成 | {current}/{total}')

        self.set_next_run(task='CollectiveMissions', success=True, finish=True)
        raise TaskEnd('CollectiveMissions')

    def select_gr(self, target):
        # 刷新计数只在操作发送后增加；同一画面的多帧 OCR 不算多次刷新。
        total = 0
        unchanged = 0
        step = self.ui_step('刷新集体任务', NAVIGATION)
        reading = StableObservation()
        while True:
            now = step.frame()
            if self.ui_dialog_visible() or not self.appear([self.I_CM_RECORDS, self.I_CM_FLUSH]):
                reading.reset()
                continue
            current = self.O_CM_2.ocr(self.device.image)
            if not current:
                reading.reset()
                continue
            if current == target or (step.attempts and current != step.submitted_key):
                if not reading.matches(now, 0.25, current):
                    continue
                step.check()
                step.finish()
                if current == target:
                    return
                step = self.ui_step('刷新集体任务', NAVIGATION)
                unchanged = 0
                reading.reset()
                continue
            reading.reset()
            if total >= 30:
                if now - step.last_click >= NAVIGATION.retry:
                    self.save_image(wait_time=0, push_flag=True, content='集体任务已刷新30次，结束任务')
                    self.next_run_task()
                continue
            if step.attempts >= NAVIGATION.attempts:
                # 到达三次输入上限后只读。保留原来连续五次同名才退出的判断。
                if now - step.last_click >= NAVIGATION.retry:
                    unchanged += 1
                    if unchanged >= 5:
                        self.push_notify(content=f'连续5次识别结果均为{current}，停止重复操作')
                        self.next_run_task()
                continue
            if self.appear(self.I_CM_FLUSH) and step.submit(self.I_CM_FLUSH, key=current):
                total += 1
                unchanged += 1
                self.device.click_record_clear()

    def _donate_all(self, index: int, target: MissionsType, num: int, incomplete_num: int):
        """
        捐赠材料
        :param index: 0, 1, 2 三个任务的位置
        :return:
        """
        match_click = {
            0: self.C_CM_1,
            1: self.C_CM_2,
            2: self.C_CM_3,
        }
        while 1:
            self.ui_transition(match_click[index], self.I_CM_PRESENT,
                               guard=lambda: self.appear(self.I_CM_RECORDS)
                               and self.O_CM_2.ocr(self.device.image) == target)
            # 开始捐材料
            logger.info('Start to donate')
            # 判断哪一个的材料最多
            self.screenshot()
            max_index = 0
            max_number = 0
            total_number = 0
            for i, ocr in enumerate([self.O_CM_1_MATTER, self.O_CM_2_MATTER,
                                     self.O_CM_3_MATTER, self.O_CM_4_MATTER]):
                curr, remain, total = ocr.ocr(self.device.image)
                total_number += total
                if total > max_number:
                    max_number = total
                    max_index = i
            # 综合判断是否需要推送
            logger.info(f'{target.value} 需要数量: {num * incomplete_num}')
            self.screenshot()
            if total_number < num * incomplete_num:
                return False
            else:
                logger.info(f'{target.value} 总量剩余{total_number}')
                self._swipe_cm(max_index)
                remaining = self.check_cm_number()
                if not 0 <= remaining < incomplete_num:
                    logger.warning('尚未确认集体任务捐赠进度，停止继续提交')
                    self.next_run_task()
                incomplete_num = remaining

    def _swipe_cm(self, max_index: int):
        match_swipe = {
            0: self.S_CM_MATTER_1,
            1: self.S_CM_MATTER_2,
            2: self.S_CM_MATTER_3,
            3: self.S_CM_MATTER_4,
        }
        # 窗口消息模式保留随机点加号，其他控制方式保留原有滑动和次数限制。
        buttons = (self.I_CM_ADD_1, self.I_CM_ADD_2, self.I_CM_ADD_3, self.I_CM_ADD_4)
        window_control = self.config.script.device.control_method == 'window_message'
        step = self.ui_step('选择捐赠材料', NAVIGATION, timeout=30)
        count = 0
        sent = None
        while True:
            now = step.frame()
            if self.ui_dialog_visible() or not self.appear(self.I_CM_PRESENT):
                continue
            if self.appear(self.I_CM_MATTER):
                break
            if window_control:
                if count > 30:
                    raise RequestHumanTakeover
                if sent is not None and now - sent < 0.7:
                    continue
                visible = [button for button in buttons if self.appear(button)]
                if visible and self.click(random.choice(visible), interval=0.7):
                    count += 1
                    sent = step.check()
            elif count >= 5:
                if step.check() - sent >= 2.5:
                    raise RequestHumanTakeover
            elif self.swipe(match_swipe[max_index], interval=2.5):
                sent = step.check()
                count += 1

        # 捐赠一次可能出现两次奖励。等待第二份时不得重新提交捐赠。
        self.ui_transition(self.I_CM_PRESENT, self.I_UI_REWARD, policy=SUBMIT, require_input=True,
                           guard=lambda: self.appear(self.I_CM_MATTER), timeout=3)
        self.ui_dismiss_reward()
        try:
            self.ui_wait_value(lambda: True if self.appear(self.I_UI_REWARD, threshold=0.6) else None,
                               stage='确认双倍捐赠奖励', timeout=3)
        except TransitionTimeout:
            logger.info('未出现第二份捐赠奖励')
        else:
            self.ui_dismiss_reward()
        logger.info('捐赠完成')
        return True


if __name__ == '__main__':
    from module.config.config import Config

    c = Config('代挂0528')
    t = ScriptTask(c)
    t.run()

