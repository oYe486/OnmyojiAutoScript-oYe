# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey

from cached_property import cached_property
from copy import copy
from module.base.click_policy import SUBMIT
from module.base.ui_transition import TransitionTimeout
from module.exception import TaskEnd
from module.logger import logger
from tasks.Component.GeneralBattle.config_general_battle import GeneralBattleConfig
from tasks.Component.GeneralBattle.general_battle import GeneralBattle
from tasks.Component.GeneralBuff.config_buff import BuffClass
from tasks.Component.SwitchSoul.switch_soul import SwitchSoul
from tasks.GameUi.page import page_secret_zones
from tasks.Restart.assets import RestartAssets
from tasks.Secret.assets import SecretAssets
from tasks.Secret.config import Secret
from tasks.WeeklyTrifles.assets import WeeklyTriflesAssets

""" 秘闻 """


class ScriptTask(GeneralBattle, SwitchSoul, SecretAssets):
    lay_list = ['壹', '贰', '叁', '肆', '伍', '陆', '柒', '捌', '玖', '拾']

    @cached_property
    def match_layer(self) -> dict:
        return {
            '壹': 1, '贰': 2,
            '叁': 3, '肆': 4,
            '伍': 5, '陆': 6,
            '柒': 7, '捌': 8,
            '玖': 9, '拾': 10,
        }

    @cached_property
    def battle_config(self) -> GeneralBattleConfig:
        conf = self.config.model.secret.general_battle
        # 为了开启金币加成
        conf.lock_team_enable = False
        return conf

    def run(self):
        secret: Secret = self.config.secret
        con = secret.secret_config
        if secret.switch_soul.enable:
            self.run_switch_soul(secret.switch_soul.switch_group_team)
        if secret.switch_soul.enable_switch_by_name:
            self.run_switch_soul_by_name(secret.switch_soul.group_name, secret.switch_soul.team_name)
        if not self.ui_goto_page(page_secret_zones):
            raise TransitionTimeout('秘闻副本导航失败，已中止进入')

        # 进入
        success = True
        self.ui_transition(self.I_SE_ENTER, self.I_SE_FIRE)
        try:
            self.ui_wait_value(lambda: True if self.appear(self.I_SE_FIRE)
                               and self.appear(self.I_SE_PLACEMENT) else None, stage='秘闻副本布阵', timeout=3)
        except TransitionTimeout:
            logger.warning('进入失败。您之前必须已进入秘闻副本。')
            success = False

        # 开始
        logger.info('开始秘闻副本')
        first_battle = True
        while 1:
            self.screenshot()
            if not success:
                logger.warning('秘闻副本进入失败，跳过')
                break
            if not self.appear(self.I_SE_FIRE):
                continue
            if self.appear(self.I_SE_FINISHED_1):
                logger.info('秘闻副本完成')
                break
            layer = self.find_battle()
            logger.info(f'[秘闻] 当前第 {layer} 层')
            if not layer:
                if self.appear(WeeklyTriflesAssets.I_WT_SE_SHARE):
                    logger.info('[秘闻] 已完成本周目标，跳过')
                    break
                continue
            if layer >= 6:
                first_battle = False
            if first_battle and layer <= 5:
                first_battle = False
                buff = []
                if con.secret_gold_50:
                    buff.append(BuffClass.GOLD_50)
                if con.secret_gold_100:
                    buff.append(BuffClass.GOLD_100)
                self.click_battle()
                success = self.run_general_battle(self.battle_config, buff=buff)
                continue
            if not first_battle and layer == 6:
                # 第六次关闭加成，但是发现没有这个接口。。。！！！居然没有注意到
                buff = []
                if con.secret_gold_50:
                    buff.append(BuffClass.GOLD_50_CLOSE)
                if con.secret_gold_100:
                    buff.append(BuffClass.GOLD_100_CLOSE)
                self.click_battle()
                success = self.run_general_battle(self.battle_config, buff=buff)
                continue
            elif not first_battle and layer == 9 and con.layer_9:
                self.click_battle()
                success = self.run_general_battle(self.battle_config)
                continue
            elif not first_battle and layer == 10 and con.layer_10:
                self.click_battle()
                success = self.run_general_battle(self.battle_config)
                break
            elif not first_battle:
                # 其他层
                self.click_battle()
                success = self.run_general_battle(self.battle_config)
                continue

        self.save_image()
        if con.secret_gold_50 or con.secret_gold_100:
            buff = [BuffClass.GOLD_50_CLOSE, BuffClass.GOLD_100_CLOSE]
            self.check_buff(buff)

        self.next_run_week(1)
        raise TaskEnd('Secret')

    def find_battle(self, screenshot: bool = False) -> int or None:
        """
        自动寻找挑战的层数并且选定 , 找不到会向下划一点
        :return: 如果找得到返回层数，找不到返回None
        """

        if screenshot:
            self.screenshot()
        if self.appear(self.I_CHAT_CLOSE_BUTTON):
            self.ui_transition(self.I_CHAT_CLOSE_BUTTON, lambda: not self.appear(self.I_CHAT_CLOSE_BUTTON),
                               policy=SUBMIT)
        if not self.appear(self.I_SE_FIRE) or self.ui_dialog_visible():
            return None
        if self._visible_secret_row() is None:
            # 保留原三秒翻页间隔，未通关行提前停稳时不必等待整段动画。
            if self.swipe(self.S_SE_DOWN_SEIPE, interval=3):
                try:
                    self.ui_wait_value(self._visible_secret_row, stage='秘闻翻页', timeout=2, stable=0.5)
                except TransitionTimeout:
                    return None
            return None

        step = self.ui_step('选择秘闻层数', SUBMIT, timeout=3)
        while True:
            step.frame()
            row = self._visible_secret_row()
            if row is None:
                return None
            position, last = row
            layer = self._secret_layer(position)
            if not layer and last and position[1] > 520:
                layer = 10  # 沿用最末行勾玉未识别时的十层兜底
            if not layer:
                return None
            button = copy(self.C_SE_CLICK_LAYER)
            button.roi_front = position
            if step.submit(button, key=(layer, last)):
                step.finish('已选层')
                return layer

    def _visible_secret_row(self):
        if not self.appear(self.I_SE_FIRE) or self.ui_dialog_visible() or self.appear(self.I_CHAT_CLOSE_BUTTON):
            return None
        for last, ocr in enumerate((self.O_SE_NO_PASS, self.O_SE_NO_PASS_LAST)):
            box = ocr.ocr(self.device.image)
            if box and len(box) == 4 and box[2] > 0 and box[3] > 0:
                return tuple(box), bool(last)
        return None

    def _secret_layer(self, position):
        jade = copy(self.O_SE_JADE)
        jade.roi = [int(position[0]) - 118, int(position[1]) + 37, *jade.roi[2:]]
        count = jade.ocr(self.device.image)
        if not isinstance(count, int) or count > 70:
            return None
        if count < 7:
            return 1 if self.O_SE_GOLD.ocr(self.device.image) in (10000, 18000) else None
        return count // 7

    def click_battle(self):
        self.start_solo_battle(self.I_SE_FIRE)

    def battle_wait(self, random_click_swipt_enable: bool) -> bool:
        # 重写
        self.device.stuck_record_add('BATTLE_STATUS_S')
        self.device.click_record_clear()
        # 战斗过程 随机点击和滑动 防封
        while 1:
            self.screenshot()
            if self.appear(self.I_SE_BATTLE_WIN):
                logger.debug('战斗胜利')
                while 1:
                    self.screenshot()
                    if self.appear_then_click(RestartAssets.I_HARVEST_CHAT_CLOSE, interval=2):
                        continue
                    if self.appear_then_click(self.I_SE_BATTLE_WIN, interval=2):
                        continue
                    if not self.appear(self.I_SE_BATTLE_WIN):
                        break
                return True
            if self.appear_then_click(self.I_WIN, interval=1):
                continue
            if self.appear(self.I_REWARD):
                logger.debug('战斗胜利')
                self.ui_click_until_disappear(self.I_REWARD)
                return True

            if self.appear(self.I_FALSE):
                logger.warning('战斗失败')
                self.save_image(wait_time=0, push_flag=True, image_type=True, content="❌ 战斗失败")
                self.ui_click_until_disappear(self.I_FALSE)
                return False


if __name__ == '__main__':
    from module.config.config import Config

    c = Config('du')
    t = ScriptTask(c)
    t.screenshot()

    t.run()
    # t.find_battle(False)
