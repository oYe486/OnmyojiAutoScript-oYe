# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
from module.atom.image import RuleImage
from module.exception import GameStuckError
from tasks.Component.RightActivity.assets import RightActivityAssets
from tasks.GameUi.game_ui import GameUi
from tasks.GameUi.page import page_main


class RightActivity(GameUi, RightActivityAssets):
    def enter(self, target: RuleImage, *, arrived=None):
        ready = self.ui_goto_page(page_main)
        if arrived is not None and not ready:
            raise GameStuckError('未进入庭院，停止打开活动')
        self.ui_transition(self.I_TOGGLE_BUTTON, target)
        if arrived is None:
            self.ui_click_until_disappear(target, interval=3)
        else:
            self.ui_transition(target, arrived)

    def right_open(self):
        self.ui_select(self.I_RA_CLOSE, self.I_RA_OPEN)

    def right_close(self):
        self.ui_select(self.I_RA_OPEN, self.I_RA_CLOSE)


