# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey

from module.atom.click import RuleClick
from module.base.timer import Timer
from module.exception import GameStuckError, TaskEnd
from module.logger import logger
from tasks.Component.GeneralBattle.general_battle import GeneralBattle
from tasks.Component.GeneralInvite.general_invite import GeneralInvite, RoomType
from tasks.Component.GeneralRoom.general_room import GeneralRoom
from tasks.Component.SwitchSoul.switch_soul import SwitchSoul
from tasks.ExperienceYoukai.assets import ExperienceYoukaiAssets
from tasks.GameUi.courtyard_actions import refresh_unknown_courtyard
from tasks.GameUi.page import page_main, page_team
from tasks.Component.GeneralBuff.config_buff import BuffClass
from tasks.Restart.assets import RestartAssets


class ScriptTask(GeneralBattle, GeneralRoom, GeneralInvite, SwitchSoul, ExperienceYoukaiAssets):
    """ 经验妖怪 """

    # 排名及经验面板下方，避开右下角的分享按钮。
    C_EXP_SETTLEMENT_CONTINUE = RuleClick(
        roi_front=(530, 674, 220, 36), roi_back=(530, 674, 220, 36),
        name='experience_settlement_continue',
    )

    def run(self):
        # 切换御魂
        if self.config.experience_youkai.switch_soul.enable:
            self.run_switch_soul(self.config.experience_youkai.switch_soul.switch_group_team)

        if self.config.experience_youkai.switch_soul.enable_switch_by_name:
            self.run_switch_soul_by_name(self.config.experience_youkai.switch_soul.group_name,
                                         self.config.experience_youkai.switch_soul.team_name)

        # 开启加成
        con = self.config.experience_youkai.experience_youkai
        if con.buff_exp_50_click or con.buff_exp_100_click:
            buff = []
            if con.buff_exp_50_click:
                buff.append(BuffClass.EXP_50)
            if con.buff_exp_100_click:
                buff.append(BuffClass.EXP_100)
            self.check_buff(buff)

        count = 0
        while count < 2:
            self.ui_goto_page(page_team)
            self.check_zones('经验妖怪')
            # 开始
            if not self.create_room():
                self.experience_exit(con)
            self.ensure_public()
            self.create_ensure()
            # 进入到了房间里面
            wait_timer = Timer(50)
            wait_timer.start()
            while 1:
                self.screenshot()

                if not self.is_in_room(False):
                    continue
                if wait_timer.reached():
                    logger.warning('等待队友超时，退出房间并延后任务')
                    self.exit_room()
                    self.experience_exit(con, success=False)
                if self.room_has_members(RoomType.NORMAL_5):
                    if not self.click_fire(RoomType.NORMAL_5):
                        continue
                    logger.info('房间人数确认完成，开始挑战')
                    count += 1
                    self.run_general_battle()
                    break
        # 退出 (要么是在组队界面要么是在庭院)
        self.experience_exit(con)

    def battle_wait(self, random_click_swipt_enable: bool) -> bool:
        self.device.stuck_record_add('BATTLE_STATUS_S')
        self.device.click_record_clear()
        while True:
            self.screenshot()
            if self.appear((self.I_EXP_WIN, self.I_DE_WIN)):
                logger.debug('已识别胜利画面')
                self.finish_settlement()
                return True
            if self.appear(self.I_FALSE):
                logger.warning('战斗失败')
                self.finish_settlement()
                return False
            if self.appear_then_click(self.I_PREPARE_HIGHLIGHT, interval=1):
                logger.info('点击准备')

    def finish_settlement(self):
        timeout = Timer(30).start()
        stable = Timer(1)
        return_page = None
        chat_close = RestartAssets.I_HARVEST_CHAT_CLOSE

        while not timeout.reached():
            current_page = None
            # 弹窗可能覆盖经验页，经验页也可能同时命中通用胜利素材。
            if self.appear(chat_close):
                self.appear_then_click(chat_close, interval=1)
            elif self.appear(self.I_EXP_WIN):
                self.appear_then_click(
                    self.I_EXP_WIN, action=self.C_EXP_SETTLEMENT_CONTINUE, interval=1,
                )
            elif self.appear(self.I_DE_WIN):
                self.appear_then_click(self.I_DE_WIN, interval=1)
            elif self.appear(self.I_FALSE):
                self.appear_then_click(self.I_FALSE, interval=1)
            elif self.ui_page_appear(page_team):
                current_page = page_team
            elif self.ui_page_appear(page_main):
                current_page = page_main
            else:
                # 战后可能直接落在未适配庭院，绕过 ui_goto_page。往返后重新观察一秒。
                refresh_unknown_courtyard(self, timeout.remain())

            if current_page is None:
                stable.clear()
            elif current_page is not return_page:
                stable.reset()
            elif stable.reached():
                self.ui_current = current_page
                return
            return_page = current_page
            self.screenshot()

        raise GameStuckError('经验妖怪结算未退出（30秒内未确认返回组队或庭院）')

    def experience_exit(self, con, success=True):
        if con.buff_exp_50_click or con.buff_exp_100_click:
            buff = [BuffClass.EXP_50_CLOSE, BuffClass.EXP_100_CLOSE]
            self.check_buff(buff)

        self.set_next_run(task='ExperienceYoukai', success=success, finish=True)
        raise TaskEnd('ExperienceYoukai')


if __name__ == '__main__':
    from module.config.config import Config

    c = Config('du')
    t = ScriptTask(c)
    t.run()
