# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
from time import sleep

from datetime import datetime
from module.base.click_policy import SUBMIT
from module.base.timer import Timer
from module.base.ui_transition import StableObservation
from module.exception import TaskEnd
from module.logger import logger
from tasks.AbyssShadows.assets import AbyssShadowsAssets
from tasks.Component.GeneralBattle.config_general_battle import GeneralBattleConfig
from tasks.Component.GeneralBattle.general_battle import GeneralBattle
from tasks.Component.SwitchSoul.switch_soul import SwitchSoul
from tasks.DemonRetreat.assets import DemonRetreatAssets
from tasks.DemonRetreat.config import DemonRetreat
from tasks.GameUi.page import page_guild


class ScriptTask(GeneralBattle, SwitchSoul, DemonRetreatAssets, AbyssShadowsAssets):
    """
    首领退治
    """
    def run(self):
        cfg: DemonRetreat = self.config.demon_retreat

        # 手动到期、旧配置和排队延误也必须遵守开放时段。
        now = datetime.now()
        if not self.manual_execution and not cfg.scheduler.is_open(now):
            self.set_next_run(task='DemonRetreat', target=cfg.scheduler.next_weekly_run(now))
            raise TaskEnd

        if cfg.switch_soul_config.enable:
            self.run_switch_soul(cfg.switch_soul_config.switch_group_team)
        if cfg.switch_soul_config.enable_switch_by_name:
            self.run_switch_soul_by_name(cfg.switch_soul_config.group_name, cfg.switch_soul_config.team_name)

        # 进入妖怪退治
        if not self.goto_demon_retreat():
            logger.warning("进入退治失败")
            self.set_next_run(task='DemonRetreat', finish=True, server=True, success=False)
            raise TaskEnd

        # 首领退治战斗
        success = self.demon_retreat()

        self._collect_retreat_reward()

        # 设置下次运行时间
        if success:
            logger.info(f"下次首领退治时间为下周六")
            self.set_next_run(task='DemonRetreat', success=True)
        else:
            self.set_next_run(task="DemonRetreat", finish=True, server=True, success=False)
        raise TaskEnd

    def _collect_retreat_reward(self):
        results = (self.I_REWARD_ALL, self.I_RANK_LSIT)
        self.ui_transition(self.I_PRAY, (self.I_HUNT, *results), stage='返回退治神社')
        self.ui_transition(self.I_HUNT, results, stage='打开退治奖励')
        # 排行标题可能先加载，不能只看标题就判定没有奖励。
        if self.wait_until_appear(self.I_REWARD_ALL, skip_first_screenshot=True, wait_time=3):
            self.save_image(push_flag=True, content='已挑战完成')
            self.ui_claim_reward(self.I_REWARD_ALL)
        else:
            self.ui_transition(self.I_DEMON_BACK_CHECK, (self.I_HUNT, self.I_SHRINE),
                               guard=lambda: self.appear(self.I_RANK_LSIT) and not self.appear(self.I_REWARD_ALL),
                               stage='离开退治奖励')

    def goto_demon_retreat(self) -> bool:
        """
        进入首领退治
        """
        logger.info("进入首领退治")
        if not self.ui_goto_page(page_guild):
            return False

        destinations = (self.I_OPEN_RETREAT, self.I_HUNT_CHECK, self.I_REWARD_ALL, self.I_RANK_LSIT)
        self.ui_transition(self.I_SHRINE, (self.I_HUNT, *destinations), stage='进入神社')
        for attempt in range(10):
            self.ui_transition(self.I_HUNT, (*destinations, self.I_QUIT_BACK), stage='进入首领退治',
                               block_dialog=False, guard=lambda: not self.ui_dialog_visible())
            if self._retreat_ready():
                return True
            # 仅确认只有排行、没有奖励时退出。返回后保留原来的重试间隔。
            self.ui_transition(self.I_DEMON_BACK_CHECK, (self.I_HUNT, self.I_SHRINE),
                               guard=lambda: self.appear(self.I_RANK_LSIT), stage='离开退治排行')
            if attempt < 9:
                sleep(20)
                self.ui_transition(self.I_SHRINE, (self.I_HUNT, *destinations), stage='返回神社')
        return False

    def _retreat_ready(self):
        step = self.ui_step('检查首领退治', SUBMIT)
        stable = StableObservation()
        while True:
            now = step.frame()
            if self.appear(self.I_REWARD_ALL) and not self.ui_dialog_visible():
                self.save_image(push_flag=True, content='已挑战完成')
                self.ui_claim_reward(self.I_REWARD_ALL)
                self.set_next_run(task='DemonRetreat', success=True)
                raise TaskEnd
            if self.appear(self.I_UI_CONFIRM) and step.attempts:
                self.ui_transition(self.I_UI_CONFIRM, lambda: not self.appear(self.I_UI_CONFIRM)
                                   and self.appear(self.I_HUNT_CHECK) and not self.appear(self.I_OPEN_RETREAT),
                                   policy=SUBMIT, block_dialog=False, stage='确认开启首领退治')
                return True
            if self.appear(self.I_QUIT_BACK) and not step.attempts:
                self.ui_transition(self.I_QUIT_BACK, lambda: not self.appear(self.I_QUIT_BACK),
                                   policy=SUBMIT, block_dialog=False, stage='取消退出首领退治')
                stable.reset()
                continue
            if self.ui_dialog_visible():
                stable.reset()
                continue
            if self.appear(self.I_OPEN_RETREAT):
                stable.reset()
                step.submit(self.I_OPEN_RETREAT)
                continue
            if self.appear(self.I_RANK_LSIT):
                if stable.matches(now, 3, '只有排行'):
                    step.finish('未开放')
                    return False
            elif self.appear(self.I_HUNT_CHECK):
                if stable.matches(now, 0.75, '退治'):
                    step.finish()
                    return True
            else:
                stable.reset()

    def demon_retreat(self):
        cfg: DemonRetreat = self.config.demon_retreat
        logger.hr('demon retreat', 2)

        # 来晚了直接进入战斗
        if not set(self.O_LATER_ENTER_CHECK.ocr(image=self.device.image)).intersection(set("集结")):
            logger.info("稍后到达")
            self.ui_transition(self.I_ENTER_FIRE, lambda: not self.appear(self.I_ENTER_FIRE)
                               and (self.is_in_prepare(False) or self.is_in_battle(False)),
                               policy=SUBMIT, stage='进入退治战斗')
            self.device.stuck_record_add('BATTLE_STATUS_S')
            success = self.run_demon_battle(cfg.general_battle)
        else:
            # 集结文字可能先于按钮出现，空白过场不能作为已进入战斗的依据。
            self.device.stuck_record_add('BATTLE_STATUS_S')
            try:
                self.ui_wait_value(
                    lambda: True if not self.appear(self.I_DEMON_GATHER)
                    and (self.is_in_prepare(False) or self.is_in_battle(False)) else None,
                    stage='等待退治集结', timeout=self.device.stuck_timer_long.limit)
            finally:
                self.device.stuck_record_clear()
            self.device.stuck_record_add('BATTLE_STATUS_S')
            success = self.run_demon_battle(cfg.general_battle)

        return success




    def run_demon_battle(self, config: GeneralBattleConfig = None) -> bool:
        """
        重写通用战斗
        三轮战斗 战斗过程中检测挑战
        """
        logger.hr("通用战斗开始", 2)
        self.current_count += 1
        logger.info(f"当前次数: {self.current_count}")
        if config is None:
            config = GeneralBattleConfig()

        # 如果没有锁定队伍。那么可以根据配置设定队伍
        if not config.lock_team_enable:
            logger.info("锁定阵容未启用")
            # 如果更换队伍
            if self.current_count == 1:
                self.switch_preset_team(config.preset_enable, config.preset_group, config.preset_team)

            # 点击准备按钮
            self.wait_until_appear(self.I_PREPARE_HIGHLIGHT)
            self.wait_until_appear(self.I_BUFF)
            self.ui_transition(self.I_PREPARE_HIGHLIGHT, lambda: not self.appear(self.I_BUFF),
                               policy=SUBMIT, stage='退治准备')

            logger.info("点击准备确认按钮")

            # 照顾一下某些模拟器慢的
            sleep(0.1)

        # 绿标
        self.wait_until_disappear(self.I_BUFF)
        if self.is_in_battle(False):
            self.green_mark(config.green_enable, config.green_mark)

        win = self.battle_wait(config.random_click_swipt_enable)
        if win:
            return True
        else:
            return False




    def battle_wait(self, random_click_swipt_enable: bool) -> bool:
        """
        重写 三轮战斗 战斗过程中点击准备 返回到寮信息界面
        :param random_click_swipt_enable:
        :return:
        """
        config = self.config.demon_retreat.general_battle

        self.device.stuck_record_add('BATTLE_STATUS_S')
        self.device.click_record_clear()

        # 战斗过程 随机点击和滑动 防封 并点击 准备
        stuck_timer = Timer(180)
        stuck_timer.start()
        while 1:
            self.screenshot()
            if self.appear(self.I_WIN):
                logger.info('战斗胜利')
                self.ui_click_until_disappear(self.I_WIN)
                return True
            # 战斗过程中出现准备
            if self.appear(self.I_PREPARE_HIGHLIGHT):
                self.switch_preset_team(config.preset_enable, config.preset_group, config.preset_team)
                if self.appear_then_click(self.I_PREPARE_HIGHLIGHT, interval=1.5):
                    self.device.stuck_record_clear()
                    self.device.stuck_record_add('BATTLE_STATUS_S')
            # 如果出现失败 就点击，返回False
            if self.appear(self.I_FALSE, threshold=0.8):
                logger.info("战斗结果为失败")
                self.ui_click_until_disappear(self.I_FALSE)
                return False
            # 如果三分钟还没打完，再延长五分钟
            if stuck_timer and stuck_timer.reached():
                stuck_timer = None
                self.device.stuck_record_clear()
                self.device.stuck_record_add('BATTLE_STATUS_S')


if __name__ == '__main__':
    from module.config.config import Config
    from module.device.device import Device
    c = Config('du')
    d = Device(c)
    t = ScriptTask(c, d)
    t.screenshot()

    t.run()

