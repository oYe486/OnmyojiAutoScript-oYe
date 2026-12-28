# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
from time import monotonic, sleep

import random
from datetime import datetime, timedelta
from module.exception import TaskEnd
from module.logger import logger
from tasks.Component.GeneralBattle.general_battle import GeneralBattle
from tasks.Component.GeneralBuff.general_buff import GeneralBuff
from tasks.Component.GeneralInvite.general_invite import GeneralInvite, InviteTimeout
from tasks.Component.GeneralRoom.general_room import GeneralRoom
from tasks.Component.SwitchSoul.switch_soul import SwitchSoul
from tasks.GameUi.page import page_main, page_soul_zones
from tasks.Orochi.assets import OrochiAssets
from tasks.Orochi.config import Orochi, UserStatus, Layer
from tasks.Component.GeneralBuff.config_buff import BuffClass

"""八岐大蛇"""


class ScriptTask(GeneralBattle, GeneralInvite, GeneralBuff, GeneralRoom, SwitchSoul, OrochiAssets):
    soul_full_push = True
    SETTLEMENT_CLEAR_CONFIRM_FRAMES = 6
    REWARD_INTERVAL = 1.5
    GREED_GHOST_WAIT = 1.5
    NOTIFY_BATTLE_EVENTS = True
    _orochi_active_layer = None
    _SHORT_LAYERS = (Layer.ONE, Layer.TWO, Layer.THREE, Layer.FOUR, Layer.FIVE, Layer.SIX,
                     Layer.SEVEN, Layer.EIGHT, Layer.NINE, Layer.TEN, Layer.ELEVEN)

    def run(self):

        settings = self.config.orochi.next_day_orochi_config
        limit_count = settings.limit_count
        layer = settings.layer
        # 快捷预设已在配置层展开。战斗中热重载不能改变本次实际挑战的层数。
        self._orochi_active_layer = layer
        orochi_switch_soul = self.config.orochi.switch_soul
        if orochi_switch_soul.enable:
            groups = {
                Layer.TEN: orochi_switch_soul.ten_switch,
                Layer.ELEVEN: orochi_switch_soul.eleven_switch,
                Layer.TWELVE: orochi_switch_soul.twelve_switch,
                Layer.THIRTEEN: orochi_switch_soul.thirteen_switch,
            }
            group_team = groups.get(layer)
            if group_team is not None:
                self.run_switch_soul(group_team)

        limit_time = self.config.orochi.orochi_config.limit_time
        self.current_count = 0
        self.limit_count: int = limit_count
        self.limit_time: timedelta = timedelta(hours=limit_time.hour, minutes=limit_time.minute,
                                               seconds=limit_time.second)

        config: Orochi = self.config.orochi
        if not self.is_in_battle(True):
            if config.orochi_config.soul_buff_enable:
                self.check_buff(BuffClass.SOUL)

        success = True
        match config.orochi_config.user_status:
            case UserStatus.LEADER:
                success = self.run_leader(layer)
            case UserStatus.MEMBER:
                success = self.run_member()
            case UserStatus.ALONE:
                self.run_alone(layer)
            case _:
                logger.error('未知的用户状态')

        # 记得关掉
        if config.orochi_config.soul_buff_enable:
            self.check_buff(BuffClass.SOUL_CLOSE)

        # 快捷预设只控制层数与次数，调度统一使用调度器配置。
        self.set_next_run('Orochi', finish=True, success=success)

        datetime_now = datetime.now()
        # 个人突破
        self.set_next_run(task='RealmRaid', target=datetime_now)
        # 花合战
        # self.set_next_run(task='TalismanPass', target=datetime_now)
        # 集体任务
        # self.set_next_run(task='CollectiveMissions', target=datetime_now)
        # 御魂整理
        if self.config.orochi.next_day_orochi_config.soulstidy_enabled or self.limit_count >= 99:
            self.set_next_run(task='SoulsTidy', target=datetime_now)
        # 真八岐大蛇
        if self.config.true_orochi.true_orochi_config.current_success >= 1:
            self.set_next_run(task='TrueOrochi', target=datetime_now)

        raise TaskEnd

    def orochi_enter(self) -> bool:
        return self.ui_transition(self.I_OROCHI, self.I_FORM_TEAM, stage='进入御魂')

    def run_leader(self, layer):
        logger.info('[御魂] 队长模式')
        self.ui_goto_page(page_soul_zones)
        self.orochi_enter()
        self.check_layer(self.L_LAYER_LIST, layer)
        self.check_lock(self.config.orochi.general_battle_config.lock_team_enable)
        self.create_private_team(self.I_FORM_TEAM)

        # 邀请队友
        success = True
        is_first = True
        # 这个时候我已经进入房间了哦
        while 1:
            self.screenshot()
            # 无论胜利与否, 都会出现是否邀请一次队友
            # 区别在于，失败的话不会出现那个勾选默认邀请的框
            if self.check_and_invite(self.config.orochi.invite_config.default_invite):
                continue

            # 检查猫咪奖励
            if self.check_pet_reward():
                continue

            if self.current_count >= self.limit_count:
                if self.is_in_room():
                    logger.info('[御魂] 已达到次数上限，结束任务')
                    break

            if datetime.now() - self.start_time >= self.limit_time:
                if self.is_in_room():
                    logger.info('[御魂] 已达到时间上限，结束任务')
                    break

            # 如果没有进入房间那就不需要后面的邀请
            if not self.is_in_room(is_screenshot=False):
                if self.is_room_dead():
                    logger.warning('御魂任务失败')
                    self.save_image(wait_time=0, push_flag=True, image_type=True, content='Orochi task failed')
                    success = False
                    break
                continue

            # 点击挑战
            if not is_first:
                if self.run_invite(config=self.config.orochi.invite_config):
                    self.run_general_battle(config=self.config.orochi.general_battle_config)
                else:
                    # 邀请失败，退出任务
                    logger.warning('邀请失败并退出本次御魂任务')
                    success = False
                    break

            # 第一次会邀请队友
            if is_first:
                if not self.run_invite(config=self.config.orochi.invite_config, is_first=True):
                    logger.warning('邀请失败并退出本次御魂任务')
                    success = False
                    break
                else:
                    is_first = False
                    self.run_general_battle(config=self.config.orochi.general_battle_config)

        return success

    def run_member(self):
        logger.info('[御魂] 队员模式')

        def finished():
            if self.current_count >= self.limit_count:
                logger.info('[御魂] 已达到次数上限，结束任务')
                return True
            if datetime.now() - self.start_time >= self.limit_time:
                logger.info('[御魂] 已达到时间上限，结束任务')
                return True
            return False

        config = self.config.orochi
        try:
            self.run_member_battles(config.invite_config.wait_time, battle_config=config.general_battle_config,
                                    check_reward=self.check_pet_reward, finished=finished)
        except InviteTimeout as exc:
            self.push_notify(content=str(exc))
            return False
        return True

    def run_alone(self, layer):
        logger.info('[御魂] 单人模式')
        self.ui_goto_page(page_soul_zones)
        self.orochi_enter()
        self.check_layer(self.L_LAYER_LIST, layer)
        self.check_lock(self.config.orochi.general_battle_config.lock_team_enable)

        while 1:
            self.screenshot()

            # 检查猫咪奖励
            if self.check_pet_reward():
                continue

            if self.current_count >= self.limit_count:
                logger.info('[御魂] 已达到次数上限，结束任务')
                break
            if datetime.now() - self.start_time >= self.limit_time:
                logger.info('[御魂] 已达到时间上限，结束任务')
                break
            # 点击挑战
            if self.appear(self.I_COMMON_FIRE):
                self.start_solo_battle(self.I_COMMON_FIRE)
                self.run_general_battle(config=self.config.orochi.general_battle_config)

    def is_room_dead(self) -> bool:
        # 如果在探索界面或者是出现在组队界面，那就是可能房间死了
        sleep(0.5)
        if self.appear(self.I_MATCHING) or self.appear(self.I_CHECK_EXPLORATION):
            sleep(0.5)
            if self.appear(self.I_MATCHING) or self.appear(self.I_CHECK_EXPLORATION):
                return True
        return False

    def _settlement_diagnostic(self):
        """每战只抽一档。层数未知时采用神罚、虚无的等待范围。"""
        layer = self._orochi_active_layer
        try:
            if layer is None:
                layer = self.config.orochi.next_day_orochi_config.layer
            layer = Layer(layer)
        except (AttributeError, TypeError, ValueError):
            layer = None
        bounds = (18, 22) if layer in self._SHORT_LAYERS else (35, 40)
        return layer.value if layer else '未知', random.uniform(*bounds)

    def _settlement_handoff(self):
        return self.appear((self.I_COMMON_FIRE, self.I_GI_IN_ROOM, self.I_GI_EMOJI_1, self.I_GI_EMOJI_2,
                            self.I_PET_PRESENT, self.I_I_ACCEPT, self.I_UI_SURE))

    def _settlement_target(self, followup):
        # 新版结算同帧也有贪食鬼、金币和统计图标。文字漏帧时加成图标只用于等待。
        for target in (self.I_TAP_CONTINUE, self.I_SETTLEMENT_SOUL_BUFF, self.I_REWARD, self.I_GREED_GHOST):
            if self.appear(target):
                return target
        if followup:
            for target in (self.I_REWARD_GOLD, self.I_REWARD_STATISTICS):
                if self.appear(target):
                    return None if self._settlement_handoff() else target
        return None

    def _settlement_blocked(self):
        return self.ui_dialog_visible() or self.team_popup_visible()

    def _claim_orochi_reward(self, target):
        action = self.get_random_reward_action()
        if target is self.I_GREED_GHOST:
            return self.click(action, interval=self.REWARD_INTERVAL)
        return self.appear_then_click(target, action=action, interval=self.REWARD_INTERVAL)

    def _settlement_popup(self, reward_visible):
        """仅在已确认的结算中处理弹窗，禁止穿透到下层奖励。"""
        full = self.appear(self.I_SOUL_FULL_ENSURE)
        if not full and not self.appear(self.I_BACK_RED):
            return False
        # “知道了”和红叉也会出现在结算后的房间、邀请或宠物宝藏上。
        if not reward_visible and self._settlement_handoff():
            return False
        if self._settlement_blocked():
            return True
        if full:
            confirmed = self.click(self.I_SOUL_FULL_ENSURE, interval=1)
            if confirmed and self.NOTIFY_BATTLE_EVENTS and self.soul_full_push:
                self.soul_full_push = False
                self.push_notify('御魂溢出')
                self.set_next_run(task='SoulsTidy', target=datetime.now())
        elif self.current_count == 1 and self.click(self.I_BACK_RED, interval=1):
            # 首场未选自选御魂才退回一次计数。关闭动画残留时不能继续扣次。
            self.current_count -= 1
        return True

    def battle_wait(self, random_click_swipt_enable: bool) -> bool:
        marker = 'BATTLE_STATUS_S'
        had_marker = marker in self.device.detect_record
        self.device.stuck_record_add(marker)
        self.device.click_record_clear()
        try:
            return self._wait_orochi_settlement(random_click_swipt_enable)
        finally:
            # 队员等待可能已持有长战斗标记。保留原作用域，不重置设备计时。
            if had_marker:
                self.device.detect_record.add(marker)
            else:
                self.device.detect_record.discard(marker)

    def _wait_orochi_settlement(self, random_click_swipt_enable):
        layer, delay = self._settlement_diagnostic()
        warn_at = monotonic() + delay
        legacy_since = None
        reward_ready = 0
        settling = False
        clicked = False
        clear_frames = 0
        while True:
            self.screenshot()
            now = monotonic()
            if self.appear(self.I_FALSE):
                logger.warning('战斗失败')
                if self.NOTIFY_BATTLE_EVENTS:
                    self.push_notify(content='战斗失败')
                self.ui_click_until_disappear(self.I_FALSE)
                return False

            target = self._settlement_target(clicked)
            if (not clicked and warn_at is not None and now >= warn_at
                    and target in (None, self.I_SETTLEMENT_SOUL_BUFF)):
                logger.warning(f'[御魂] {layer}等待 {delay:.2f} 秒仍未确认可领取的奖励，继续观察')
                warn_at = None

            settling = settling or target is not None
            if settling and self._settlement_popup(target is not None):
                legacy_since = None
                clear_frames = 0
                continue

            # 贪食鬼、金币和统计也在新版结算上。单独留下时先等动画，每帧复查文字。
            delayed = target in (self.I_GREED_GHOST, self.I_REWARD_GOLD, self.I_REWARD_STATISTICS)
            if not delayed:
                legacy_since = None
            if target is not None:
                clear_frames = 0
                if target is self.I_SETTLEMENT_SOUL_BUFF or self._settlement_blocked():
                    legacy_since = None
                    continue
                if target is self.I_TAP_CONTINUE:
                    if self.click(target, interval=self.REWARD_INTERVAL):
                        clicked = True
                    continue
                if delayed:
                    if legacy_since is None:
                        legacy_since = now
                    if now - legacy_since < self.GREED_GHOST_WAIT:
                        continue
                if now >= reward_ready and self._claim_orochi_reward(target):
                    clicked = True
                    reward_ready = monotonic() + self.REWARD_INTERVAL
                continue

            if self.appear(self.I_WIN):
                clear_frames = 0
                if not self._settlement_blocked():
                    self.appear_then_click(self.I_WIN, action=self.get_random_win_action(), interval=0.8)
                continue
            if self.appear((self.I_IN_BATTLE_AUTO, self.I_IN_BATTLE_FIRE, self.I_BATTLE_INFO)):
                clear_frames = 0
                if (random_click_swipt_enable and not settling and not self.appear(self.I_UI_REWARD)
                        and not self._settlement_blocked()):
                    self.random_click_swipt()
                settling = clicked
                continue

            # 超时、胜利鼓和未提交过的短暂标志都不能单独证明领奖已完成。
            if settling:
                clear_frames += 1
                if clear_frames >= self.SETTLEMENT_CLEAR_CONFIRM_FRAMES:
                    if clicked:
                        return True
                    settling = False


if __name__ == '__main__':
    from module.config.config import Config

    c = Config('yys1')
    t = ScriptTask(c)
    # t.battle_wait(False)
    t.run()
