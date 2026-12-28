# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey

import os
from module.atom.click import RuleClick
from module.base.ui_transition import TransitionTimeout
from module.exception import TaskEnd
from module.logger import logger
from tasks.ActivityCommon.challenge import ActivityNavigation
from tasks.Component.GeneralBattle.general_battle import GeneralBattle
from tasks.Component.SwitchSoul.switch_soul import SwitchSoul
from tasks.GameUi.page import page_main


class ScriptTask(ActivityNavigation, SwitchSoul, GeneralBattle):
    """ 委派 """
    delegate_panel = None

    def run(self):
        # 加载所有图片
        over_img = "over.png"
        goto_delegate_folder1 = "./tasks/ActivityCommon/委派"
        goto_delegate_folder2 = "./tasks/ActivityCommon/委派"
        goto_delegate_folder3 = "./tasks/ActivityCommon/委派"

        self.ui_goto_page(page_main)

        self.goto_delegate(self._load_image_template(goto_delegate_folder1), over_img)
        logger.hr("已进入灵视界面", 1)
        self.goto_delegate(self._load_image_template(goto_delegate_folder2), over_img)
        logger.hr("已进入委派界面", 1)
        self.start_delegate()
        self.goto_delegate(self._load_image_template(goto_delegate_folder3), over_img)

        logger.hr("委派任务结束", 1)
        # 回到庭院
        self.ui_goto_page(page_main)
        self.set_next_run()
        raise TaskEnd

    def goto_delegate(self, goto_challenge_templates, over_img):
        panels = [t for t in goto_challenge_templates if os.path.basename(t.file) == over_img]
        entries = [t for t in goto_challenge_templates if t not in panels]
        try:
            self.delegate_panel = self._activity_page(entries, panels)
        except TransitionTimeout:
            self.ui_goto_page(page_main)
            self.set_next_run()
            raise TaskEnd

    def start_delegate(self):
        click_list = []
        x, y, h, w = 180,540,18,45
        for i in range(7):
            C1 = RuleClick(roi_front=(x,y,h,w), roi_back=(x,y,h,w), name=f"click{i}")
            click_list.append(C1)
            x += 140

        logger.info("开始委派")
        for click in click_list:
            self.ui_tap_once(click, guard=lambda: self.delegate_panel is not None
                             and self.appear(self.delegate_panel) and not self.ui_dialog_visible()
                             and not self.appear(self.I_UI_REWARD))


if __name__ == '__main__':
    from module.config.config import Config

    c = Config('wy')
    t = ScriptTask(c)

    t.run()
