# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
from module.base.click_policy import NAVIGATION, SUBMIT
from module.base.ui_transition import StableObservation, TransitionTimeout
from module.exception import TaskEnd
from module.logger import logger
from tasks.GameUi.game_ui import GameUi
from tasks.GameUi.page import page_main, page_nawu
from tasks.TalismanPass.assets import TalismanPassAssets
from tasks.TalismanPass.config import TalismanConfig, LevelReward
from tasks.TalismanPass.page import page_daily, page_accomplishment, page_newbie

""" 花合战 """


class ScriptTask(GameUi, TalismanPassAssets):

    def run(self):
        # self.main_goto_daily()
        con: TalismanConfig = self.config.talisman_pass.talisman
        self.ui_goto_page(page_daily)

        # 收取全部奖励
        if self.in_task():
            self.get_all()
        # 收取花合战等级奖励
        self.get_flower(con.level_reward)

        if con.get_accomplishments:
            self.get_accomplishment_reward()
        if con.get_newbie:
            self.get_newbie_reward()
        if con.get_nawu:
            self.get_nawu_reward()

        self.set_next_run(task='TalismanPass', success=True, finish=True)
        raise TaskEnd('TalismanPass')

    def get_nawu_reward(self):
        """
        纳物库截图
        :return:
        """
        self.ui_goto_page(page_nawu)
        self.push_notify(title='获取纳物库截图', image_type=True)

    def get_newbie_reward(self):
        """
        获取新手奖励
        :return:
        """
        if not self.ui_goto_page(page_newbie):
            return
        self.ui_transition(self.I_YC_ROAD, self.I_RESUPPLY)
        self.ui_transition(self.I_RESUPPLY, self.I_RESUPPLY_PAGE)
        try:
            self.ui_transition(self.I_ONE_COLLECT, self.I_UI_REWARD, policy=SUBMIT, timeout=3,
                               require_input=True, guard=lambda: self.appear(self.I_RESUPPLY_PAGE))
        except TransitionTimeout:
            logger.info('未确认新手奖励')
            return
        self.save_image(task_name="新手奖励", wait_time=1)
        self.ui_dismiss_reward()

    def get_all(self):
        if not self.wait_until_appear(self.I_TP_GET_ALL, wait_time=2):
            return
        self.ui_transition(self.I_TP_GET_ALL,
                           lambda: self.appear(self.I_UI_REWARD, threshold=0.6)
                           or (not self.appear(self.I_TP_GET_ALL)
                               and self.appear([self.I_CHECK_DAILY, self.I_TP_GOTO, self.I_TP_EXP])), policy=SUBMIT)
        if self.appear(self.I_UI_REWARD, threshold=0.6):
            self.ui_dismiss_reward()

    def get_accomplishment_reward(self):
        if not self.ui_goto_page(page_accomplishment):
            return
        while True:
            try:
                self.ui_transition(self.C_ACCOMPLISHMENTS_3_CLICK,
                                   [self.I_UI_REWARD, self.I_ACCOMPLISHMENTS_3],
                                   policy=SUBMIT, timeout=3,
                                   guard=lambda: self.appear(page_accomplishment.check_button))
            except TransitionTimeout:
                logger.info('未确认成就奖励，停止领取')
                return
            if not self.appear(self.I_UI_REWARD):
                return
            self.ui_dismiss_reward()
            self.device.click_record_clear()

    def get_flower(self, level: LevelReward = LevelReward.TWO):
        choices = {LevelReward.ONE: self.I_TP_LEVEL_1, LevelReward.TWO: self.I_TP_LEVEL_2,
                   LevelReward.THREE: self.I_TP_LEVEL_3}
        if not self.wait_until_appear(self.I_RED_POINT_LEVEL, wait_time=2):
            return
        self.ui_transition(self.I_RED_POINT_LEVEL, [self.I_TP_GET_ALL, choices[level]])
        choice = choices[level]
        step = self.ui_step('领取花合战等级奖励', SUBMIT)
        idle_since = step.started
        chosen = confirmed = False
        while True:
            now = step.frame()
            if self.appear(self.I_UI_REWARD, threshold=0.6):
                self.ui_dismiss_reward(timeout=step.remaining())
                idle_since = step.check()
                continue
            if now - idle_since >= 2:
                step.finish('结束领取')
                return
            if chosen and not confirmed and self.appear(self.I_UI_CONFIRM):
                self.ui_transition(self.I_UI_CONFIRM, lambda: not self.appear(self.I_UI_CONFIRM),
                                   block_dialog=False, policy=SUBMIT, timeout=step.remaining())
                confirmed = True
                idle_since = step.check()
            elif not chosen and self.appear(choice):
                self.ui_transition(choice, [self.I_UI_CONFIRM, self.I_UI_REWARD], block_dialog=False,
                                   policy=SUBMIT, timeout=step.remaining(),
                                   guard=lambda: not self.ui_dialog_visible(), require_input=True)
                chosen = True
                idle_since = step.check()
            elif not self.ui_dialog_visible() and self.appear(self.I_TP_GET_ALL):
                if step.submit(self.I_TP_GET_ALL):
                    idle_since = step.check()

    def in_task(self) -> bool:
        try:
            return self.ui_transition(self.I_TP_TASK, [self.I_TP_GOTO, self.I_TP_EXP], timeout=3)
        except TransitionTimeout:
            logger.warning('未找到花合战任务')
            return False

    def main_goto_daily(self):
        if not self.ui_goto_page(page_main):
            return False
        step = self.ui_step('前往花合战', NAVIGATION)
        arrived = StableObservation()
        while True:
            now = step.frame()
            if self.appear(self.I_CHECK_DAILY):
                if arrived.matches(now, 0.25, True):
                    step.finish()
                    return True
                continue
            arrived.reset()
            if self.appear(self.I_TP_SKIP):
                self.ui_transition(self.I_TP_SKIP, lambda: not self.appear(self.I_TP_SKIP),
                                   policy=SUBMIT, timeout=step.remaining())
            elif self._daily_close_hint():
                self.ui_transition(self.C_CLICK_AREA, lambda: not self._daily_close_hint(),
                                   guard=self._daily_close_hint, policy=SUBMIT, timeout=step.remaining())
            elif self.appear(self.I_MAIN_GOTO_DAILY) and not self.ui_dialog_visible():
                step.submit(self.I_MAIN_GOTO_DAILY)

    def _daily_close_hint(self):
        return self.ocr_text_threshold(self.O_CLICK_CLOSE_1) or self.ocr_text_threshold(self.O_CLICK_CLOSE_2)


import cv2
from numpy import uint8, fromfile
from pathlib import Path

def load_image(file: str):
    file = Path(file)
    img = cv2.imdecode(fromfile(file, dtype=uint8), -1)
    img = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)

    height, width, channels = img.shape
    if height != 720 or width != 1280:
        logger.error(f'Image size is {height}x{width}, not 720x1280')
        return None
    return img


if __name__ == '__main__':
    from module.config.config import Config

    c = Config('4399-1')
    # d = Device(c)
    t = ScriptTask(c)
    # t.screenshot()
    # d.image = load_image(r"D:\共享文件夹\Screenshots\花合战\1 (1).png")
    # t.main_goto_daily()
    # t.run()
    t.get_newbie_reward()
