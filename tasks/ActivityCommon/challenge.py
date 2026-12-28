# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
from datetime import datetime, timedelta
from module.atom.ocr import RuleOcr
from module.base.click_policy import NAVIGATION, SUBMIT
from module.base.timer import Timer
from module.base.ui_transition import StableObservation, TransitionTimeout
from module.exception import GameStuckError, TaskEnd
from module.logger import logger
from tasks.ActivityCommon.config import NumberType, ModeType
from tasks.Component.GeneralBattle.general_battle import GeneralBattle
from tasks.Component.SwitchSoul.switch_soul import SwitchSoul
from tasks.GameUi.page import page_main
from tasks.Restart.assets import RestartAssets
from tasks.ActivityCommon.assets import ActivityCommonAssets
from tasks.ActivityCommon.config import ActiveType
from tasks.Component.GeneralBattle.config_general_battle import GeneralBattleConfig


class ActivityNavigation:
    def _best_challenge(self, templates):
        matches = (target for target in templates if self.appear(target))
        return max(matches, key=lambda target: target.max_val, default=None)

    def _activity_page(self, entries, destinations, timeout=30):
        """活动路径由素材动态组成。每个入口保留自己的重试预算，共享总时限。"""
        step = self.ui_step('活动页面', NAVIGATION, timeout)
        steps = {}
        arrived = StableObservation()
        while True:
            now = step.frame()
            if self.appear(self.I_UI_REWARD, threshold=0.6):
                arrived.reset()
                self.ui_dismiss_reward(timeout=step.remaining())
                continue
            if self.ui_dialog_visible():
                arrived.reset()
                continue
            chat = RestartAssets.I_HARVEST_CHAT_CLOSE
            target = chat if self.appear(chat) else None
            if target is None:
                best = self._best_challenge(destinations)
                if best is not None:
                    if arrived.matches(now, 0.25, best.name, best.roi_front):
                        step.check()
                        step.finish()
                        return best
                    continue
                target = next((entry for entry in entries if self.appear(entry)), None)
            arrived.reset()
            if target is None:
                continue
            if steps.get(target.name) is not step:
                if target.name not in steps:
                    steps[target.name] = self.ui_step(target.name, NAVIGATION, step.remaining())
                step = steps[target.name]
                step.source.reset()
                continue
            step.submit(target)


class Challenge(ActivityNavigation, SwitchSoul, GeneralBattle, ActivityCommonAssets):
    """ 战斗 """
    SoulsFUll = False
    fire = None
    each_limit_second = 0
    challenge_folder = "./tasks/ActivityCommon/挑战"
    temp_folder = "./tasks/ActivityCommon/临时"
    temp_challenge_templates = []
    active_type = ActiveType.battle

    def run_config(self, config):
        battle_active_type = config.activity_common_config.active_type
        self.active_type = battle_active_type
        goto_challenge_folder = f"./tasks/ActivityCommon/{battle_active_type}"

        # 加载进入挑战界面图片列表
        goto_challenge_templates = self._load_image_template(goto_challenge_folder, threshold=0.84)
        # 加载挑战图片列表
        challenge_templates = self._load_image_template(self.challenge_folder, roi_front=(1100, 540, 170, 170), roi_back=(819,471,457,244))

        self.temp_challenge_templates = self._load_image_template(self.temp_folder, threshold=0.8)

        logger.hr(f"开始 {battle_active_type} 任务", 2)

        # 切换御魂
        if config.switch_soul_config.enable:
            self.run_switch_soul(config.switch_soul_config.switch_group_team)
        if config.switch_soul_config.enable_switch_by_name:
            self.run_switch_soul_by_name(config.switch_soul_config.group_name, config.switch_soul_config.team_name)

        # 跳转到活动挑战页面
        self.goto_challenge(config, goto_challenge_templates, challenge_templates)

        # 开始战斗流程
        self.start_battle(config)

        if config.activity_common_config.active_souls_clean:
            self.set_next_run(task='SoulsTidy', target=datetime.now())

        self.push_notify(f"✅ {battle_active_type} 挑战完成")
        self.set_next_run()
        raise TaskEnd

    def enter_battle(self) -> bool:
        """每场只提交一次。临时弹窗可能与挑战图同时可见，先处理弹窗。"""
        step = self.ui_step('活动挑战', SUBMIT)
        started = StableObservation()
        handled = set()
        try:
            while True:
                now = step.frame()
                if self.is_in_battle(False) or self.is_in_prepare(False):
                    if started.matches(now, 0.25, True):
                        step.check()
                        step.finish()
                        return True
                    continue
                started.reset()
                prompt = next((t for t in self.temp_challenge_templates if self.appear(t)), None)
                if prompt is not None:
                    if prompt.name not in handled:
                        self.ui_transition(prompt, lambda prompt=prompt: not self.appear(prompt), policy=SUBMIT,
                                           timeout=step.remaining(), block_dialog=False)
                        handled.add(prompt.name)
                    continue
                if self.ui_dialog_visible() or self.appear(self.I_UI_REWARD):
                    continue
                if self.appear(self.fire):
                    step.submit(self.fire)
                elif not step.attempts and self.appear(self.I_BACK_RED):
                    self.ui_transition(self.I_BACK_RED, lambda: not self.appear(self.I_BACK_RED),
                                       timeout=step.remaining())
        except TransitionTimeout:
            logger.warning('未确认进入活动战斗，停止本轮挑战')
            return False

    def start_battle(self, config):

        limit_time = config.activity_common_config.limit_time
        enable = config.activity_common_config.enable
        if enable:
            # 限制次数
            self.limit_count = config.activity_common_config.limit_count
            # 限制时间
            self.limit_time: timedelta = timedelta(hours=limit_time.hour, minutes=limit_time.minute,
                                                   seconds=limit_time.second)
        # 每场战斗限制秒数
        self.each_limit_second = config.activity_common_config.each_limit_second

        # 切换预设的队伍上阵， 要求是在不锁定队伍时的情况下
        preset_enable = config.switch_soul_config.preset_enable
        switch_group_team = config.switch_soul_config.switch_group_team
        preset_group, preset_team = self.switch_parser(switch_group_team)

        general_battle_config = GeneralBattleConfig(
            lock_team_enable=not preset_enable,
            preset_enable=preset_enable,
            preset_group=preset_group,
            preset_team=preset_team
        )

        while True:
            if enable:
                if datetime.now() - self.start_time > self.limit_time:
                    self.push_notify(f"{self.limit_time} 时间限制已到，结束任务", image_type=False)
                    break
                if self.current_count >= self.limit_count:
                    self.push_notify(f"{self.limit_count} 次数限制已到，结束任务", image_type=False)
                    break
            # 判断是否有更高优先级任务，去执行新任务
            if config.activity_common_config.enable_check_first_priority_task:
                self._check_first_priority_task()
            # 是否判断门票次数 OCR识别
            if config.check_battle_config.enable:
                if self.check_battle(config):
                    break
            # 进入战斗
            if not self.enter_battle():
                break
            # 开始战斗
            self.run_general_battle(general_battle_config)

    def battle_wait(self, random_click_swipt_enable: bool):
        self.device.stuck_record_add(300)
        self.device.click_record_clear()
        click_list = [self.I_WIN, self.I_FALSE, self.I_UI_REWARD, self.I_REWARD, self.I_REWARD_GOLD, self.I_GREED_GHOST,
                      self.I_REWARD_STATISTICS, self.I_REWARD_PURPLE_SNAKE_SKIN,
                      self.I_SOUL_JADE]
        run_timer = Timer(self.each_limit_second)
        if self.each_limit_second > 0:
            run_timer.start()
        while 1:
            self.screenshot()

            if self.appear(self.fire):
                logger.info('战斗完成,退出')
                break

            if self.appear(self.temp_challenge_templates):
                logger.info('检测到临时,退出')
                break

            if run_timer.started() and run_timer.reached():
                logger.info(f'已到本场战斗时间{self.each_limit_second}秒, 退出')
                self.exit_battle()
                run_timer.reset()
                continue

            # 处理战斗类元素
            action_click = self.get_random_reward_action([self.C_REWARD_LEFT])
            if any(self.appear_then_click(item, action=action_click, interval=1) for item in click_list):
                continue
            if self.active_type != ActiveType.huanjing:
                if self.appear_then_click(self.I_BACK_RED):
                    continue
            # 误点聊天频道会自动关闭
            if self.appear_then_click(RestartAssets.I_HARVEST_CHAT_CLOSE):
                self.device.stuck_record_add('BATTLE_STATUS_S')
                continue
            if self.appear_then_click(self.I_SOUL_FULL_ENSURE):
                if not self.SoulsFUll:
                    self.push_notify("御魂溢出")
                    self.SoulsFUll = True
                    self.set_next_run(task='SoulsTidy', target=datetime.now())
                continue

            if random_click_swipt_enable:
                self.random_click_swipt()

    def check_battle(self, config):

        # 使用实例属性缓存，基于config生成唯一标识
        cache_key = id(config.check_battle_config)

        if not hasattr(self, '_battle_cache'):
            self._battle_cache = {}

        if cache_key not in self._battle_cache:
            con = config.check_battle_config
            roi = tuple(map(int, con.ocr_number_roi.split(',')))
            mode = con.ocr_number_mode
            limit_ocr_number = con.limit_ocr_number
            number_type = con.number_type
            O_NUMBER = RuleOcr(roi=roi, area=roi, mode=mode, method="Default", keyword="", name="number")

            self._battle_cache[cache_key] = {
                'roi': roi,
                'mode': mode,
                'limit_ocr_number': limit_ocr_number,
                'number_type': number_type,
                'O_NUMBER': O_NUMBER
            }

        # 使用缓存的数据
        cached = self._battle_cache[cache_key]
        roi = cached['roi']
        mode = cached['mode']
        limit_ocr_number = cached['limit_ocr_number']
        number_type = cached['number_type']
        O_NUMBER = cached['O_NUMBER']

        logger.info(f"RuleOcr(roi={roi}, area={roi}, mode=f'{mode}', method=\"Default\", keyword=\"\", name=\"number\")")
        self.wait_until_stable(
            self.fire,
            timer=Timer(limit=0.5, count=2),
            timeout=Timer(2, count=10)
        )

        if mode == ModeType.DigitCounter:
            cu, res, total = self.ocr_result(O_NUMBER)
            if 0 < total == cu + res:
                should_notify = False
                if number_type == NumberType.Ticket:
                    if cu <= limit_ocr_number:
                        should_notify = True
                elif number_type == NumberType.Battle:
                    if cu >= limit_ocr_number:
                        should_notify = True

                if should_notify:
                    self.push_notify(content=f"限制{limit_ocr_number}次已完成: {cu}/{total}", image_type=False)
                    return True
        return False

    def goto_challenge(self, config, goto_challenge_templates, challenge_templates):
        if not self.ui_goto_page(page_main):
            raise GameStuckError('活动挑战未能返回庭院')
        self.fire = self._activity_page(goto_challenge_templates, challenge_templates)
        logger.info(f'活动挑战按钮 {self.fire}，置信度 {self.fire.max_val}')


if __name__ == '__main__':
    from module.config.config import Config

    c = Config('du')
    t = Challenge(c)
    # t.screenshot()

    config = c.activity_common
    # config = c.activity_common_2

    t.run_config(config)
    # t.check_battle(config)
