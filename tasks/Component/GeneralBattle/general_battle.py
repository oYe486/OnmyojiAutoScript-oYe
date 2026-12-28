# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
import inspect
import random
import time
from copy import copy
from datetime import datetime, timedelta
from time import monotonic, perf_counter

from module.atom.click import RuleClick
from module.base.click_policy import SELECT, SUBMIT, keep_original_clicks
from module.base.ui_transition import StableObservation
from module.logger import logger, runtime_log
from module.server.i18n import I18n
from tasks.Component.BossNum.boss_num import BossNumCheck
from tasks.Component.GeneralBattle.assets import GeneralBattleAssets
from tasks.Component.GeneralBattle.config_general_battle import GreenMarkType, GeneralBattleConfig
from tasks.Component.GeneralBuff.config_buff import BuffClass
from tasks.Component.GeneralBuff.general_buff import GeneralBuff
from tasks.Component.GeneralInvite.assets import GeneralInviteAssets
from tasks.Duel.assets import DuelAssets
from tasks.GameUi.page import exit_list, friends_list, win_list, false_list, prepare_highlight_list
from tasks.Orochi.assets import OrochiAssets
from tasks.GameUi.game_ui import GameUi
from tasks.GameUi.page import page_main


# 隔离任务沿用原区域，不改写共享素材或其他任务的落点。
_ORIGINAL_RANDOM_CLICK = RuleClick((104, 79, 1050, 507), (255, 65, 100, 100), name='random_click')
_ORIGINAL_REWARD_BOTTOM = RuleClick((606, 603, 325, 87), (606, 603, 325, 87), name='reward_bottom')


class GeneralBattle(GeneralBuff, GeneralBattleAssets, BossNumCheck):
    """
    使用这个通用的战斗必须要求这个任务的config有config_general_battle
    """
    I_WIN = win_list
    I_FALSE = false_list
    I_PREPARE_HIGHLIGHT = prepare_highlight_list
    REWARD_RANDOM_BLOCKED_TOP = 628
    # 由自动进入奖励页的任务启用，不点击胜利过渡页。
    wait_for_reward_page = False

    def run_general_battle(self, config: GeneralBattleConfig = None, buff: BuffClass or list[BuffClass] = None,
                           boss_num_enable: bool = False) -> bool:
        """
        运行脚本
        :return:
        """
        # 本人选择的策略是只要进来了就算一次，不管是不是打完了
        log_started = perf_counter()
        self.current_count += 1
        task_label = I18n.trans_zh_cn(self.config.task.command) if self.config.task else '通用战斗'
        task_run_time = datetime.now() - self.start_time
        # 格式化时间，只保留整数部分的秒
        task_run_time_seconds = timedelta(seconds=int(task_run_time.total_seconds()))
        logger.info(f'[战斗开始] {task_label} · 开始第 {self.current_count}/{self.limit_count} 场，'
                    f'已运行 {task_run_time_seconds}/{self.limit_time}')

        if config is None:
            config = GeneralBattleConfig()

        # 如果更换队伍
        if self.current_count == 1:
            self.switch_preset_team(config.preset_enable, config.preset_group, config.preset_team)

        # 打开buff
        self.check_buff(buff, False)

        if keep_original_clicks(self):
            if self.wait_until_appear_then_click(self.I_PREPARE_HIGHLIGHT, wait_time=5):
                self.ui_click_until_disappear(self.I_PREPARE_HIGHLIGHT, interval=1)
        else:
            self._prepare_battle()

        # 绿标
        self.green_mark(config.green_enable, config.green_mark)

        win = self._battle_wait(config.random_click_swipt_enable, boss_num_enable)
        runtime_log.battle_result(win, log_started)
        return win

    def _prepare_battle(self):
        """同一准备按钮重新稳定 2 秒才补点，含首次最多 3 次。"""
        step = self.ui_step('战斗准备', SELECT)
        # 返回和好友图标在准备页也可见，只用战斗及结算专属标志排除残留按钮。
        started = (self.I_IN_BATTLE_AUTO, self.I_IN_BATTLE_FIRE, self.I_BATTLE_INFO,
                   self.I_WIN, self.I_FALSE, self.I_REWARD, self.I_REWARD_GOLD, self.I_REWARD_STATISTICS)
        seen = False
        gone = StableObservation()
        while True:
            now = step.frame()
            if self.ui_dialog_visible() or self.appear(self.I_UI_REWARD):
                gone.reset()
                continue
            if self.appear(self.I_PREPARE_HIGHLIGHT) and not self.appear(started):
                gone.reset()
                seen = True
                step.submit(self.I_PREPARE_HIGHLIGHT.appear_target)
            elif not seen and now - step.started >= 5:
                step.finish('未出现准备')
                return
            elif seen and gone.matches(now, 0.25, '准备结束'):
                step.check()
                step.finish()
                return

    def _battle_wait(self, random_click_swipt_enable: bool, boss_num_enable: bool = False) -> bool:
        """
        调用 battle_wait 的兼容入口。
        不少任务（AreaBoss、Secret 等）仍用旧签名重写 battle_wait(random_click_swipt_enable)，
        按实际签名决定是否传 boss_num_enable，避免 TypeError。
        """
        self.boss_num_read = self.boss_num_full = False
        params = inspect.signature(self.battle_wait).parameters
        if 'boss_num_enable' in params or any(v.kind == inspect.Parameter.VAR_KEYWORD for v in params.values()):
            return self.battle_wait(random_click_swipt_enable, boss_num_enable=boss_num_enable)
        if boss_num_enable:
            logger.warning('当前 battle_wait 重写不支持 boss_num_enable，忽略门票检测')
        return self.battle_wait(random_click_swipt_enable)

    def check_take_over_battle(self, is_screenshot: bool, config: GeneralBattleConfig = None,
                               boss_num_enable: bool = False):
        """
        中途接入战斗，并且接管
        :return:  赢了返回True， 输了返回False, 不是在战斗中返回None
        """
        if is_screenshot:
            self.screenshot()
        if not self.is_in_battle():
            return None

        if config is None:
            config = GeneralBattleConfig()

        if self.is_in_prepare(False):
            while 1:
                self.screenshot()
                if self.appear_then_click(self.I_PREPARE_HIGHLIGHT, interval=1.5):
                    continue
                if not self.appear(self.I_BUFF):
                    break

            # 被接管的战斗，只有准备阶段才可以点绿标。
            # 因为如果是战斗中，无法保证点击的时候是否出现动画
            self.wait_until_disappear(self.I_BUFF)
            self.green_mark(config.green_enable, config.green_mark)

        # 本人选择的策略是只要进来了就算一次，不管是不是打完了
        log_started = perf_counter()
        self.current_count += 1
        task_label = I18n.trans_zh_cn(self.config.task.command) if self.config.task else '通用战斗'
        task_run_time = datetime.now() - self.start_time
        # 格式化时间，只保留整数部分的秒
        task_run_time_seconds = timedelta(seconds=int(task_run_time.total_seconds()))
        logger.info(f'[战斗开始] {task_label} · 中途接入第 {self.current_count}/{self.limit_count} 场，'
                    f'已运行 {task_run_time_seconds}/{self.limit_time}')
        win = self._battle_wait(config.random_click_swipt_enable, boss_num_enable)
        runtime_log.battle_result(win, log_started)
        return win

    def _try_read_boss_num(self, enabled: bool) -> None:
        """每场战斗只读一次结算页门票；读不到保持沉默，下一轮再试。"""
        if not enabled or self.boss_num_read:
            return
        ticket = self.read_settle_boss_num()
        if ticket is None or ticket[1] != 50:
            return
        self.boss_num_read = True
        self.log_boss_num(*ticket)
        if ticket[0] == 50:
            self.boss_num_full = True
            logger.info('超鬼王门票已满')

    def _poll_boss_num(self, enabled: bool, interval: float = 0.5) -> None:
        """结算页停留期间节流轮询，避免每次截图都跑一次 OCR。"""
        if not enabled or self.boss_num_read:
            return
        now = time.monotonic()
        if now - self._boss_num_last_try < interval:
            return
        self._boss_num_last_try = now
        self._try_read_boss_num(True)

    def _poll_boss_num_for(self, enabled: bool, seconds: float = 3.0, interval: float = 0.2) -> None:
        """奖励页点完前停留一会儿，等「点击屏幕继续」那一帧的门票出现。"""
        if not enabled or self.boss_num_read:
            return
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline and not self.boss_num_read:
            self.screenshot()
            self._try_read_boss_num(True)
            time.sleep(interval)

    def _reward_clicker(self, markers, interval):
        """同一轮领奖的多个图标共用间隔。等待期间仍由战斗循环检查溢出和退出。"""
        legacy = keep_original_clicks(self)
        ready_at = 0.0

        def claim():
            nonlocal ready_at
            if not legacy and (monotonic() < ready_at or self.ui_dialog_visible()):
                return False
            action = self.get_random_reward_action()
            if not any(self.appear_then_click(marker, action=action, interval=interval) for marker in markers):
                return False
            if not legacy:
                ready_at = monotonic() + interval
            return True

        return claim

    def battle_wait(self, random_click_swipt_enable: bool, boss_num_enable: bool = False) -> bool:
        """
        等待战斗结束 ！！！
        很重要 这个函数是原先写的， 优化版本在tasks/Secret/script_task下。本着不改动原先的代码的原则，所以就不改了
        :param random_click_swipt_enable:
        :param boss_num_enable: 是否在战斗结算页检测超鬼王门票（默认关闭，仅觉醒等主动开启的任务生效）
        :return:
        """
        self.boss_num_read = False
        self.boss_num_full = False
        self._boss_num_last_try = 0.0
        # 有的时候是长战斗，需要在设置stuck检测为长战斗
        # 但是无需取消设置，因为如果有点击或者滑动的话 handle_control_check会自行取消掉
        self.device.stuck_record_add('BATTLE_STATUS_S')
        self.device.click_record_clear()
        win: bool = False
        while 1:
            self.screenshot()
            self._poll_boss_num(boss_num_enable)
            # 如果出现赢 就点击, 第二个是针对封魔的图片
            if self.appear(self.I_WIN, threshold=0.8) or self.appear(self.I_DE_WIN):
                if self.wait_for_reward_page:
                    continue
                logger.debug("已识别胜利画面")
                if self.appear(self.I_DE_WIN):
                    self.ui_click_until_disappear(self.I_DE_WIN)
                win = True
                break

            # 如果出现失败 就点击，返回False
            if self.appear(self.I_FALSE, threshold=0.8):
                logger.debug("已识别失败画面")
                win = False
                break

            # 胜利动画可能在两次截图之间结束；奖励福袋或金币漏识别时，
            # 仍可用领奖阶段已有的统计图标进入结算，避免一直等待战斗结果。
            if self.appear(self.I_REWARD, threshold=0.6) or self.appear(self.I_REWARD_STATISTICS):
                win = True
                break

            # 如果领奖励出现金币
            if self.appear(self.I_REWARD_GOLD, threshold=0.8):
                win = True
                break
            if random_click_swipt_enable and (
                    not self.wait_for_reward_page
                    or self.appear(self.I_IN_BATTLE_AUTO) or self.appear(self.I_IN_BATTLE_FIRE)):
                self.random_click_swipt()

        # 再次确认战斗结果
        logger.debug("正在复核战斗结果")
        while 1:
            self.screenshot()
            self._poll_boss_num(boss_num_enable)
            if win:
                if not self.wait_for_reward_page and self._click_battle_win(interval=0.5):
                    continue
                if self.appear(self.I_REWARD) or self.appear(self.I_REWARD_GOLD) or self.appear(self.I_GREED_GHOST) or self.appear(self.I_REWARD_STATISTICS):
                    break
            else:
                # 如果失败且 点击失败后
                if self.appear_then_click(self.I_FALSE, threshold=0.6):
                    continue
                if not self.appear(self.I_FALSE, threshold=0.6):
                    return False

        logger.debug("开始领取战斗奖励")
        claim = self._reward_clicker((self.I_REWARD, self.I_REWARD_GOLD, self.I_REWARD_STATISTICS), interval=1)
        while 1:
            self.screenshot()
            self._poll_boss_num(boss_num_enable)
            if claim():
                continue
            if self.appear_then_click(self.I_SOUL_FULL_ENSURE):
                self.push_notify("御魂溢出")
                self.set_next_run(task='SoulsTidy', target=datetime.now())
                continue
            if not (self.appear(self.I_REWARD) or self.appear(self.I_REWARD_GOLD) or self.appear(self.I_GREED_GHOST) or self.appear(self.I_REWARD_STATISTICS)):
                # 手指还没点走的最后一帧往往会短暂显示「点击屏幕继续」，超鬼王门票就在这一帧
                self._poll_boss_num_for(boss_num_enable)
                break

        return win

    def green_mark(self, enable: bool = False, mark_mode: GreenMarkType = GreenMarkType.GREEN_MAIN):
        """
        绿标， 如果不使能就直接返回
        :param enable:
        :param mark_mode:
        :return:
        """
        if enable:
            logger.debug("绿标已启用")
            x, y = None, None
            match mark_mode:
                case GreenMarkType.GREEN_LEFT1:
                    x, y = self.C_GREEN_LEFT_1.coord()
                    runtime_log.changed("battle.mark", "[战斗] 绿标位置为左侧第 1 位")
                case GreenMarkType.GREEN_LEFT2:
                    x, y = self.C_GREEN_LEFT_2.coord()
                    runtime_log.changed("battle.mark", "[战斗] 绿标位置为左侧第 2 位")
                case GreenMarkType.GREEN_LEFT3:
                    x, y = self.C_GREEN_LEFT_3.coord()
                    runtime_log.changed("battle.mark", "[战斗] 绿标位置为左侧第 3 位")
                case GreenMarkType.GREEN_LEFT4:
                    x, y = self.C_GREEN_LEFT_4.coord()
                    runtime_log.changed("battle.mark", "[战斗] 绿标位置为左侧第 4 位")
                case GreenMarkType.GREEN_LEFT5:
                    x, y = self.C_GREEN_LEFT_5.coord()
                    runtime_log.changed("battle.mark", "[战斗] 绿标位置为左侧第 5 位")
                case GreenMarkType.GREEN_MAIN:
                    x, y = self.C_GREEN_MAIN.coord()
                    runtime_log.changed("battle.mark", "[战斗] 绿标位置为主界面")

            # 等待那个准备的消失
            while 1:
                self.screenshot()
                if not self.appear(self.I_PREPARE_HIGHLIGHT):
                    break

            time.sleep(0.3)
            # 点击绿标
            self.device.click(x, y)

    def switch_preset_team(self, enable: bool = False, preset_group: int = 1, preset_team: int = 1):
        """
        切换预设的队伍， 要求是在不锁定队伍时的情况下
        :param enable:
        :param preset_group:
        :param preset_team:
        :return:
        """
        if not enable:
            logger.debug("预设未启用")
            return None
        if preset_team == -1 or preset_group == -1:
            logger.info("预设组或预设队伍无效")
            return None

        if preset_group not in range(1, 8) or preset_team not in range(1, 5):
            logger.warning('预设分组或队伍超出范围')
            return False

        panel = (self.I_PRESET_ENSURE, self.I_PRESENT_LESS_THAN_5)
        self.ui_transition((self.I_PRESET, self.I_PRESET_WIT_NUMBER, self.O_PRESET, self.O_PRESET_FULL),
                           panel, stage='打开战斗预设', timeout=5)
        # 分组和队伍没有独立的选中图。两次均需重新确认面板，不从同一张截图连点。
        for target in (getattr(self, f'C_PRESET_GROUP_{preset_group}'),
                       getattr(self, f'C_PRESET_TEAM_{preset_team}')):
            self.ui_tap_once(target, guard=lambda: not self.ui_dialog_visible() and self.appear(panel), timeout=3)
        return self.ui_transition(self.I_PRESET_ENSURE, lambda: not self.appear(panel),
                                  stage='确认战斗预设', policy=SUBMIT, timeout=5, require_input=True)

    def _original_random_action(self):
        match random.randint(0, 2):
            case 0:
                self.click(_ORIGINAL_RANDOM_CLICK, interval=20)
            case 1:
                self.swipe(self.S_BATTLE_RANDOM_LEFT, interval=20)
            case 2:
                self.swipe(self.S_BATTLE_RANDOM_RIGHT, interval=20)
        self.device.stuck_record_add('BATTLE_STATUS_S')

    def _battle_click_blocked(self):
        return (self.ui_dialog_visible() or self.appear(self.I_UI_REWARD)
                or self.appear(self.I_SOUL_FULL_ENSURE)
                or self.appear(GeneralInviteAssets.I_ALREADY_IN_TEAM_POPUP, threshold=0.9))

    def random_click_swipt(self):
        """沿用旧入口和抽取节奏。只在本轮新图仍确认战斗且无遮挡时点按。"""
        if random.randint(0, 500) > 3:  # 每轮 4/501，另受 20 秒间隔限制
            time.sleep(0.4)
            return
        if keep_original_clicks(self):
            self._original_random_action()
            return
        # is_in_battle 还包含胜负、返回及好友入口，不能据此授权随机落点。
        if not self.appear((self.I_IN_BATTLE_AUTO, self.I_IN_BATTLE_FIRE, self.I_BATTLE_INFO)):
            return
        if self._battle_click_blocked() or self.appear((
                self.I_PREPARE_HIGHLIGHT, self.I_PREPARE_DARK, self.I_WIN, self.I_DE_WIN, self.I_FALSE,
                self.I_REWARD, self.I_REWARD_GOLD, self.I_REWARD_STATISTICS, self.I_GREED_GHOST,
                OrochiAssets.I_TAP_CONTINUE, OrochiAssets.I_SETTLEMENT_SOUL_BUFF, OrochiAssets.I_PET_PRESENT)):
            return
        if self.click(self.C_RANDOM_CLICK, interval=20):
            self.device.stuck_record_add('BATTLE_STATUS_S')

    def get_random_win_action(self):
        """普通战斗由 appear_then_click 在当前帧匹配到的胜利图标内随机取点。"""
        if keep_original_clicks(self):
            return random.choice([self.C_WIN_1, self.C_WIN_2, self.C_WIN_3])
        return None

    def _click_battle_win(self, interval):
        # 胜利图标可能仍露在弹窗后面。检测到胜利后才检查遮挡，避免每张战斗图都扫描弹窗。
        if not keep_original_clicks(self) and (not self.appear(self.I_WIN) or self._battle_click_blocked()):
            return False
        return self.appear_then_click(self.I_WIN, action=self.get_random_win_action(), interval=interval)

    @classmethod
    def _safe_reward_action(cls, action):
        """裁去整条加成栏。复制时保留任务的落点分布、动作名及已有连点设置。"""
        if not isinstance(action, RuleClick):
            return None
        roi = action.roi_front
        if not isinstance(roi, (tuple, list)) or len(roi) != 4 or not all(isinstance(v, int) for v in roi):
            return None
        x, y, w, h = roi
        if not (0 <= x < x + w <= 1280 and 0 <= y < cls.REWARD_RANDOM_BLOCKED_TOP and h > 0):
            return None
        if y + h <= cls.REWARD_RANDOM_BLOCKED_TOP:
            return action
        clipped = copy(action)
        clipped.roi_front = clipped.roi_back = (x, y, w, cls.REWARD_RANDOM_BLOCKED_TOP - y)
        return clipped

    def get_random_reward_action(self, actions=None):
        """默认在底栏上方随机取点，任务显式指定的左右区域仍按原组合抽取。"""
        if keep_original_clicks(self):
            if actions is None:
                actions = [_ORIGINAL_REWARD_BOTTOM, self.C_REWARD_LEFT, self.C_REWARD_RIGHT]
            return random.choice(actions if isinstance(actions, list) else [actions])
        if actions is None:
            return self.C_REWARD_BOTTOM
        if not isinstance(actions, (list, tuple)):
            actions = [actions]
        safe = [item for action in actions if (item := self._safe_reward_action(action)) is not None]
        return random.choice(safe) if safe else self.C_REWARD_BOTTOM

    def exit_battle(self) -> bool:
        """
        在战斗的时候强制退出战斗
        :return:
        """
        self.ui_click(exit_list, self.I_UI_CONFIRM, interval=1)
        self.ui_click(self.I_UI_CONFIRM, [self.I_FALSE, self.I_WIN], interval=1)
        self.ui_click_until_disappear(self.I_FALSE, interval=1)
        self.ui_click_until_disappear(self.I_WIN, interval=1)
        return True

    # 判断是否在战斗中
    def is_in_battle(self, is_screenshot: bool = True) -> bool:
        """
        判断是否在战斗中
        :return:
        """
        if is_screenshot:
            self.screenshot()
        if self.appear(friends_list):
            return True
        if self.appear([self.I_IN_BATTLE_AUTO, self.I_IN_BATTLE_FIRE]):
            return True
        if self.appear(exit_list + [self.I_BATTLE_INFO, DuelAssets.I_D_VICTORY, DuelAssets.I_D_FAIL, self.I_WIN, self.I_FALSE]):
            return True
        else:
            return False

    def is_in_prepare(self, is_screenshot: bool = True) -> bool:
        """
        判断是否在准备中
        :return:
        """
        if is_screenshot:
            self.screenshot()
        if self.appear([self.I_BUFF, self.I_PREPARE_HIGHLIGHT, self.I_PREPARE_DARK, self.I_PRESET]):
            return True
        else:
            return False

    def start_solo_battle(self, button, *, ticket=None, source=None):
        """仅用于单人副本。提交后必须看到准备、战斗或结算，空白过场不能计次。"""
        markers = (self.I_PREPARE_HIGHLIGHT, self.I_PREPARE_DARK, self.I_PRESET, self.I_PRESET_WIT_NUMBER,
                   self.I_IN_BATTLE_AUTO, self.I_IN_BATTLE_FIRE, self.I_BATTLE_INFO, self.I_WIN, self.I_FALSE,
                   *friends_list, *exit_list)

        def started():
            return (not self.appear(button) and (source is None or not self.appear(source))
                    and self.appear(markers))

        def ready():
            if source is not None and not self.appear(source):
                return False
            if self.appear([self.I_UI_REWARD, OrochiAssets.I_PET_PRESENT]):
                return False
            if ticket is None:
                return True
            count = str(ticket.ocr(self.device.image)).strip()
            return count.isdecimal() and int(count) > 0

        return self.ui_transition(button, started, stage='单人挑战', policy=SUBMIT,
                                  guard=ready, require_input=True)

    def check_lock(self, enable: bool, lock_image=None, unlock_image=None):
        """
        检测是否锁定队伍，
        :param enable:
        :param lock_image:
        :param unlock_image:
        :return:
        """
        if not lock_image:
            lock_image = GeneralInviteAssets.I_LOCK
        if not unlock_image:
            unlock_image = GeneralInviteAssets.I_UNLOCK

        source, selected = (unlock_image, lock_image) if enable else (lock_image, unlock_image)
        self.ui_select(source, selected, stage='锁定阵容' if enable else '解锁阵容')

    def check_pet_reward(self) -> bool:
        """
        检查并领取猫咪奖励（首次战斗）
        :return: True 如果出现并点击了猫咪奖励, False 否则
        """
        if self.current_count > 1:
            return False

        legacy = keep_original_clicks(self)
        target = OrochiAssets.I_PET_PRESENT
        if not self.appear(target, interval=1 if legacy else None):
            return False
        self.save_image(task_name='Pets', wait_time=1)
        # 保存截图可能更新画面。复核时才消耗点击间隔，禁用截图保存也能正常领取。
        if not legacy and self._battle_click_blocked():
            return False
        if self.appear_then_click(target, action=self.C_WIN_3 if legacy else None, interval=1):
            logger.info('领取猫咪奖励')
            return True
        return False

    def check_buff(self, buff=None, goto_main=True):
        """
        检测是否开启buff
        :param buff:
        :param goto_main:
        :return:
        """
        if not buff:
            return
        if goto_main:
            GameUi(self.config, self.device).ui_goto_page(page_main)
            self.open_buff()
        else:
            self.ui_transition(self.I_BUFF, self.I_CLOUD, stage="打开战斗加成")

        if isinstance(buff, BuffClass):
            buff = [buff]
        match_method = {
            BuffClass.AWAKE: (self.awake, True),
            BuffClass.SOUL: (self.soul, True),
            BuffClass.GOLD_50: (self.gold_50, True),
            BuffClass.GOLD_100: (self.gold_100, True),
            BuffClass.EXP_50: (self.exp_50, True),
            BuffClass.EXP_100: (self.exp_100, True),
            BuffClass.AWAKE_CLOSE: (self.awake, False),
            BuffClass.SOUL_CLOSE: (self.soul, False),
            BuffClass.GOLD_50_CLOSE: (self.gold_50, False),
            BuffClass.GOLD_100_CLOSE: (self.gold_100, False),
            BuffClass.EXP_50_CLOSE: (self.exp_50, False),
            BuffClass.EXP_100_CLOSE: (self.exp_100, False),
        }
        for b in buff:
            func, is_open = match_method[b]
            func(is_open)

        if goto_main:
            self.close_buff()
        else:
            self.ui_transition(self.I_BUFF, lambda: not self.appear(self.I_CLOUD), stage='关闭战斗加成')


import cv2
from numpy import uint8, fromfile
from pathlib import Path

def load_image(file: str):
    file = Path(file)
    img = cv2.imdecode(fromfile(file, dtype=uint8), -1)
    img = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)

    # height, width, channels = img.shape
    # if height != 720 or width != 1280:
    #     logger.error(f'Image size is {height}x{width}, not 720x1280')
    #     return None
    return img

if __name__ == '__main__':
    from module.config.config import Config

    c = Config('du')
    t = GeneralBattle(c)
    t.device.image = load_image("D:\共享文件夹\Screenshots\大号 7点34分18 2026-06-27.png")
    # t.check_buff([BuffClass.EXP_50, BuffClass.GOLD_50])
    # t.battle_wait(True)
    t.is_in_battle()
