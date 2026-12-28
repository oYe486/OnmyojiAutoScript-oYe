# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
from module.base.timer import Timer
from module.exception import GameStuckError, TaskEnd
from module.logger import logger
from tasks.GameUi.page import page_main, page_soul_zones
from tasks.Restart.login import LoginHandler, courtyard_affairs_recent
from tasks.Orochi.config import Layer
from tasks.Orochi.script_task import ScriptTask as OrochiScriptTask
from tasks.Pets.config import PetsConfig

"""喂宠物 猫咪"""


class ScriptTask(OrochiScriptTask):
    _orochi_active_layer = Layer.TEN
    GREED_GHOST_WAIT = 2
    NOTIFY_BATTLE_EVENTS = False

    def run(self):
        con: PetsConfig = self.config.pets.pets_config
        if con.pets_courtyard_affairs and courtyard_affairs_recent(self.config):
            logger.info('一小时内已完成庭院事务，本次跳过')
        elif con.pets_courtyard_affairs:
            if not self.ui_goto_page(page_main):
                raise GameStuckError('宠物喂养返回庭院失败')
            logger.info('通过庭院事务完成宠物喂养')
            handler = LoginHandler(config=self.config, device=self.device)
            if not handler.courtyard_affairs():
                raise GameStuckError('未确认庭院事务完成，停止宠物魂十')

        # 打一次魂十
        if con.orochi_enable:
            self.orochi_ten()

        self.set_next_run(task='Pets', success=True, finish=True)
        raise TaskEnd('Pets')

    def orochi_ten(self):
        # 使用八岐大蛇的魂十御魂方案
        switch_soul = self.config.orochi.switch_soul
        if switch_soul.enable:
            self.run_switch_soul(switch_soul.ten_switch)

        if not self.ui_goto_page(page_soul_zones):
            raise GameStuckError('宠物魂十导航失败，停止进入御魂')
        self.orochi_enter()

        self.check_layer(self.L_LAYER_LIST, Layer.TEN)
        self.check_lock(True)
        count_orochi_ten = 0
        settlement_timeout = None
        challenge_confirm = Timer(1, count=2)
        while 1:
            self.screenshot()
            if settlement_timeout is not None and settlement_timeout.reached():
                raise GameStuckError('宠物魂十结算后未返回挑战页')
            # 检查猫咪奖励
            if self.check_pet_reward():
                challenge_confirm.reset()
                continue

            if count_orochi_ten >= 1:
                # 战斗结算退出后，宠物宝藏可能尚在播放入场动画。
                # 领取后必须等挑战页稳定出现，才能交给下一项任务。
                if self.appear_then_click(self.I_REWARD, action=self.get_random_reward_action(), interval=1.5):
                    challenge_confirm.reset()
                    continue
                if self.appear(self.I_COMMON_FIRE):
                    if challenge_confirm.reached():
                        logger.info('宠物魂十已完成，奖励处理结束')
                        break
                else:
                    challenge_confirm.reset()
                continue
            # 否则点击挑战
            if self.appear(self.I_COMMON_FIRE):
                self.start_solo_battle(self.I_COMMON_FIRE)
                self.config.orochi.general_battle_config.lock_team_enable = True
                self.run_general_battle(config=self.config.orochi.general_battle_config)
                count_orochi_ten += 1
                settlement_timeout = Timer(30).start()
                challenge_confirm.reset()
                continue


if __name__ == '__main__':
    from module.config.config import Config
    from module.device.device import Device

    c = Config('du')
    d = Device(c)
    t = ScriptTask(c, d)
    t.screenshot()

    t.run()
