# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey

import random
from datetime import datetime
from datetime import timedelta, time
from time import sleep

from cached_property import cached_property

from module.base.click_policy import NAVIGATION, SUBMIT
from module.base.ui_transition import StableObservation, TransitionTimeout
from module.exception import TaskEnd
from module.logger import logger
from tasks.BondlingFairyland.assets import BondlingFairylandAssets
from tasks.BondlingFairyland.sakura import BondlingSakura
from tasks.BondlingFairyland.config import BondlingMode, BondlingClass, BondlingConfig, UserStatus, parse_bondling_count_range
from tasks.Component.GeneralBattle.config_general_battle import GeneralBattleConfig
from tasks.Component.GeneralBattle.general_battle import GeneralBattle
from tasks.Component.GeneralInvite.general_invite import GeneralInvite, InviteTimeout
from tasks.Component.GeneralRoom.general_room import GeneralRoom
from tasks.Component.SwitchSoul.switch_soul import SwitchSoul
from tasks.GameUi.page import page_main, page_bondling_fairyland, page_mall
from tasks.RichMan.assets import RichManAssets


class ScriptTask(BondlingSakura, GeneralInvite, GeneralRoom, GeneralBattle, SwitchSoul, BondlingFairylandAssets, RichManAssets):
    """ 契灵 """
    ball_pos_list = [None, None, None, None, None]  # 用于记录每一个位置的球是否出现
    first_catch = True  # 用于记录是否是第一次捕捉

    def run(self):
        # 引用配置
        cong = self.config.bondling_fairyland

        if cong.bondling_check.check_enable:
            logger.hr('第一步, 检查契忆数量', 2)
            self.ui_goto_page(page_mall, confirm_wait=2.5)
            self.ui_transition(self.I_MALL_SCCALES, self.I_MALL_SCCALES_CHECK)
            self.ui_transition(self.I_MALL_BONDLINGS_SURE, self.I_MALL_BONDLINGS_ON)

            MAX_COUNT = cong.bondling_check.limit_num
            next_run_week = 2
            cu, re, total = self.O_BL_CHECK_MONEY.ocr(self.device.image)

            if cu >= MAX_COUNT:
                message = f'契忆数量: {cu} 大于 {MAX_COUNT}'
                self.save_image(content=message, push_flag=True)
                self.next_run_week(next_run_week)
                raise TaskEnd

            message = f'契忆数量: {cu} 小于 {MAX_COUNT}, 继续任务'
            logger.info(message)

        logger.hr('第二步, 切换御魂', 2)
        # 御魂切换方式一
        if cong.switch_soul_config.enable:
            self.run_switch_soul(cong.switch_soul_config.switch_group_team)
        # 御魂切换方式二
        if cong.switch_soul_config.enable_switch_by_name:
            self.run_switch_soul_by_name(
                cong.switch_soul_config.group_name,
                cong.switch_soul_config.resolve_team_name(cong.bondling_config.bondling_stone_class))

        match cong.bondling_config.bondling_mode:
            case BondlingMode.MODE1 | BondlingMode.MODE4:
                # 探查 御魂切换方式一
                if cong.bondling_find_switch.enable:
                    self.run_switch_soul(cong.bondling_find_switch.switch_group_team)
                # 探查 御魂切换方式二
                if cong.bondling_find_switch.enable_switch_by_name:
                    self.run_switch_soul_by_name(cong.bondling_find_switch.group_name, cong.bondling_find_switch.team_name)

        logger.hr('第三步, 前往契灵主界面', 2)
        self.ui_goto_page(page_bondling_fairyland)

        while 1:
            self.screenshot()
            if self.appear(self.I_CHECK_BONDLING_FAIRYLAND, interval=1):
                break
            if self.appear(self.I_BALL_HELP, interval=1):
                self.ui_goto_page(page_bondling_fairyland)
                continue

        logger.hr('第四步, 开始战斗准备', 2)
        self.current_count = 0
        self.select_bondling_count_limit(cong.bondling_config)

        match cong.bondling_config.bondling_mode:
            # 单人探查模式
            case BondlingMode.MODE1:
                self.run_search(cong.bondling_config)
            # 单人探查模式 然后刷指定契灵模式
            case BondlingMode.MODE4:
                self.run_search(cong.bondling_config)
                self.current_count = 0
                self.start_time = datetime.now()
                self.goto_ball_area()
                self.switch_ball()

        self.goto_ball_area()
        match cong.bondling_config.user_status:
            case UserStatus.handoff1:
                self.limit_count //= 2
                self.switch_ball()
            case UserStatus.handoff2:
                self.limit_count //= 2
                self.run_member()
                self.current_count = 0
                self.ui_goto_page(page_bondling_fairyland)
                self.switch_ball()
            case UserStatus.LEADER | UserStatus.ALONE:
                self.switch_ball()
            case UserStatus.MEMBER:
                self.run_member()
            case _:
                logger.error(f'未知的用户状态: {cong.bondling_config.user_status}')

    def select_bondling_count_limit(self, bondling_config):
        lower, upper = parse_bondling_count_range(bondling_config.limit_count)
        self.limit_count = lower if lower == upper else random.randint(lower, upper)
        logger.info(f'契灵本次挑战次数上限: {self.limit_count}（范围 {lower},{upper}）')

    def _team_failed(self, reason, *, notify=True):
        logger.warning(f'[契灵] {reason}')
        self.set_next_run(task='BondlingFairyland', finish=False, success=False)
        if notify:
            self.push_notify(content=f'契灵组队失败，{reason}')
        raise TaskEnd

    def _prepare_team_room(self, create):
        """求援、私有状态、创建和入房共享时限。上一场未捕获时先等原房间。"""
        step = self.ui_step('契灵求援及建房', NAVIGATION, timeout=15)
        entered = StableObservation()
        while True:
            now = step.frame()
            if self.team_popup_visible() or self.appear(self.I_UI_REWARD):
                entered.reset()
                continue
            # 建房面板有时与通用确认图标同时出现，不能把创建当作再次邀请。
            if self.appear(self.I_CREATE_TEAM):
                if not self.ensure_private(timeout=step.remaining()):
                    self._team_failed('未确认私人房间')
                if not self.create_ensure(self.I_CREATE_TEAM, confirm_prompt=True, timeout=step.remaining()):
                    self._team_failed('未确认进入房间')
                step.finish()
                return True
            if self.check_and_invite(True, deadline=step.deadline) or self.ui_dialog_visible():
                entered.reset()
                continue
            if self.is_in_room(False):
                if entered.matches(now, 0.25, '契灵房间'):
                    step.check()
                    step.finish()
                    return True
                continue
            entered.reset()
            if not create:
                continue
            if self.appear(self.I_CHECK_BONDLING_FAIRYLAND):
                step.finish('已返回探查')
                return False
            if self.appear(self.I_BALL_HELP):
                current, remaining, total = self.O_B_BALL_NUMBER.ocr(self.device.image)
                if current == 0 and remaining == total == 99:
                    logger.info('[契灵] 契忆球不足')
                    step.finish('契忆球不足')
                    return False
                step.submit(self.I_BALL_HELP)

    def run_leader(self):
        logger.hr('开始队长模式运行', 2)
        config = self.config.bondling_fairyland
        # 捕捉结果只决定下一局是否重新求援，不代表组队或交接结果。
        create = True
        while True:
            try:
                if not self._prepare_team_room(create):
                    return True
                completed = self.current_count >= self.limit_count
                if not completed and datetime.now() - self.start_time >= self.limit_time:
                    logger.info('契灵任务时间已达上限')
                    break
                if not self.run_invite(config.invite_config, is_first=create, is_over=not completed):
                    # 公共邀请已经推送了具体失败原因。
                    self._team_failed('交接邀请失败' if completed else '邀请失败', notify=False)
            except TransitionTimeout as exc:
                self._team_failed(str(exc))
            if completed:
                # 让队员看到最后一次进房，随后解散，不再点击挑战。
                sleep(3)
                logger.info(f'契灵次数 {self.current_count} 已完成，队员已进房')
                break
            create = self.run_general_battle()

        self.ui_goto_page(page_bondling_fairyland)
        if config.bondling_config.user_status == UserStatus.handoff1:
            self.current_count = 0
            self.run_member()
        self.ui_goto_page(page_main)
        self.set_next_run(task='BondlingFairyland', finish=True, success=True)
        raise TaskEnd

    def run_member(self):
        logger.hr('开始队员模式运行', 2)
        config = self.config.bondling_fairyland
        try:
            self.run_member_battles(config.invite_config.wait_time)
        except InviteTimeout as exc:
            self._team_failed(str(exc))
        if config.bondling_config.user_status == UserStatus.MEMBER:
            self.ui_goto_page(page_main)
            self.set_next_run(task='BondlingFairyland', finish=True, success=True)
            raise TaskEnd

    def switch_ball(self):
        logger.hr('开始抓捕契灵', 2)
        cong = self.config.bondling_fairyland

        bondling_config = cong.bondling_config

        logger.info(f'抓捕契灵: [{bondling_config.bondling_stone_class}] ')
        current_ball_index = 1
        match bondling_config.bondling_stone_class:
            case BondlingClass.TOMB_GUARD | BondlingClass.BONDLING_2_1:
                current_ball_index = 1
            case BondlingClass.AZURE_BASAN | BondlingClass.BONDLING_2_2:
                current_ball_index = 2
            case BondlingClass.SNOWBALL | BondlingClass.BONDLING_2_3:
                current_ball_index = 3
            case BondlingClass.LITTLE_KURO | BondlingClass.BONDLING_2_4:
                current_ball_index = 4

        while 1:

            if not self.in_search_ui(screenshot=True):
                self.ui_goto_page(page_bondling_fairyland)
                continue

            if (bondling_config.bondling_sakura_enable
                    and bondling_config.user_status == UserStatus.ALONE
                    and self.bondling_sakura_limit_reached()):
                break

            if self.ball_click(current_ball_index):
                logger.info(f'当前球号: {current_ball_index} ')
            else:
                if self.run_stone():
                    continue
                else:
                    logger.info('没有契灵石，退出')
                    self.push_notify(content='没有契灵石，退出')
                    break
            try:
                # 执行捕捉
                if self.run_catch(bondling_config):
                    logger.info(f'[契灵] 已捕捉，球号 {current_ball_index}')
                else:
                    break
            except BondlingNumberMax:
                logger.info('[契灵] 已达到数量上限，结束捕捉')
                self.save_image(push_flag=True, content='契灵数量已达上限500', wait_time=0, image_type=True)
                break

        # 退出的时候如果是在结契的界面，要退回到探查界面
        while 1:
            self.screenshot()
            if self.in_search_ui():
                break
            if self.in_catch_ui():
                self.appear_then_click(self.I_BACK_YELLOW, interval=1)
        logger.info('契灵任务完成')

        self.set_next_run(task='BondlingFairyland', finish=True, success=True)
        raise TaskEnd

    def run_stone(self):
        """拉满、召唤与二次确认分别只提交一次。保留专用的落球观察时间。"""
        self.screenshot()
        if not self.appear(self.I_STONE_SURE):
            return False
        cu, res, total = self.O_B_STONE_NUMBER.ocr(self.device.image)
        if cu == 0 and cu + res == total:
            self.push_notify("已经没有鸣契石召唤契灵了")
            return False
        select = self.ui_step('鸣契石选择数量', SUBMIT)
        stable = StableObservation()
        while True:
            now = select.frame()
            if self.ui_dialog_visible() or not self.appear(self.I_STONE_SURE):
                stable.reset()
                continue
            if not select.attempts and self.appear(self.I_BUY_PLUS):
                stable.reset()
                select.submit(self.I_BUY_PLUS)
                continue
            value = str(self.O_B_SUMMON_BALL_NUMBER.ocr(self.device.image)).strip()
            if not value.isdecimal() or not 0 < int(value) <= cu:
                stable.reset()
                continue
            if stable.matches(now, 0.5, value):
                select.check()
                select.finish()
                break

        def ready():
            return (not self.ui_dialog_visible()
                    and str(self.O_B_SUMMON_BALL_NUMBER.ocr(self.device.image)).strip() == value)

        def submitted():
            return self.appear(self.I_UI_SURE) or not self.appear(self.I_STONE_SURE)

        self.ui_transition(self.I_STONE_SURE, submitted, stage='鸣契石召唤', block_dialog=False,
                           guard=ready, policy=SUBMIT, require_input=True)
        confirm = self.ui_step('确认鸣契石召唤并等待落球', SUBMIT)
        stable.reset()
        while True:
            now = confirm.frame()
            if self.appear(self.I_UI_SURE):
                stable.reset()
                confirm.submit(self.I_UI_SURE)
                continue
            if self.ui_dialog_visible() or self.appear(self.I_STONE_SURE) or not self.in_search_ui():
                stable.reset()
                continue
            if stable.matches(now, 3, '已返回探查'):
                confirm.check()
                confirm.finish()
                return True

    def run_search(self, bondling_config: BondlingConfig):
        """
        运行探查
        :return:
        (1) 超出战斗的次数的了，(探查页面)返回False
        (2) 超过时间限制了，(探查页面)返回False
        (3) 打满五只球了，(探查界面)返回True
        """
        self.lock_team()
        while 1:
            # 检查是不是在探查界面，
            if not self.in_search_ui(screenshot=True):
                continue
            # 检查是否有挑战次数
            if self.current_count >= self.limit_count:
                logger.info('[契灵] 挑战次数已用完')
                return False
            # 检查是否到了限制时间
            if datetime.now() - self.start_time >= self.limit_time:
                logger.warning(f'没有时间,退出')
                return False

            if self.click_search():
                self.run_general_battle(self.general_battle_config)
            else:
                logger.warning(f'已满五只球')
                return True

    def run_catch(self, bondling_config: BondlingConfig):
        """
        执行捕捉的(确保进入了结契界面)
        :return:
        (1) 盘子没了，返回False (退出页面是结契界面)
        (2) 时间到了，返回False (退出页面是结契界面)
        (3) 挑战次数到了，返回False (退出页面是结契界面)
        (4) 捕获成功，返回True (退出页面是捕获的页面)
        """
        logger.hr('开始抓捕模式运行', 2)
        self.lock_team()

        def check_plate_number():
            target_plate = self.O_B_LOW_NUMBER
            match bondling_config.bondling_mode:
                case BondlingMode.MODE2 | BondlingMode.MODE4:
                    target_plate = self.O_B_LOW_NUMBER
                case BondlingMode.MODE3:
                    target_plate = self.O_B_MEDIUM_NUMBER
            self.screenshot()
            cu, res, total = target_plate.ocr(self.device.image)
            if cu == 0 and cu + res == total:
                logger.warning(f'没有契灵抓捕盘子,退出')
                return False
            return True

        def check_ball_number():
            self.screenshot()
            cu, res, total = self.O_B_BALL_NUMBER.ocr(self.device.image)
            if cu == 0 and cu + res == total and total == 99:
                logger.warning(f'没有球号，退出')
                return False
            return True

        if bondling_config.bondling_sakura_enable and bondling_config.user_status == UserStatus.ALONE:
            return self.run_bondling_sakura(can_start=check_plate_number() and check_ball_number())

        # 检查盘子
        if not check_plate_number():
            return False
        # 检查抓捕契灵剩余数量
        if not check_ball_number():
            return False

        # 开始执行循环
        success = True
        logger.hr(f'开始执行战斗循环', 2)
        while 1:
            self.screenshot()

            if self.appear(self.I_CHECK_BONDLING_FAIRYLAND):
                return True

            # 如果不在结契界面，就等待
            if not self.in_catch_ui():
                continue

            # 检查是否有盘子
            if not check_plate_number():
                logger.warning(f'没有契灵抓捕盘子,退出')
                return False
            # 检查是否有挑战次数
            if self.current_count >= self.limit_count:
                logger.info('[契灵] 挑战次数已用完')
                return False
            # 检查是否到了限制时间
            if datetime.now() - self.start_time >= self.limit_time:
                logger.warning(f'时间已经到了,退出')
                return False

            # 引用配置
            cong = self.config.bondling_fairyland
            match cong.bondling_config.user_status:
                case UserStatus.ALONE:
                    self.run_alone()
                    self.run_general_battle()
                case _:
                    if self.run_leader():
                        return success

    def is_room_dead(self) -> bool:
        # 如果在探索界面或者是出现在组队界面，那就是可能房间死了
        sleep(0.5)
        if self.appear(self.I_MATCHING) or self.appear(self.I_CHECK_EXPLORATION):
            sleep(0.5)
            if self.appear(self.I_MATCHING) or self.appear(self.I_CHECK_EXPLORATION):
                return True
        return False

    def ball_click(self, index: int) -> bool:
        """
        点击球, 进去结契战斗的界面
        :param index:
        :return:
        """
        def get_click_target(ind: int):
            if ind > 5 or ind < 1:
                raise ValueError('index must be 1-5')
            match = {
                1: self.C_STONE_1,
                2: self.C_STONE_2,
                3: self.C_STONE_3,
                4: self.C_STONE_4,
                5: self.C_STONE_5,
            }
            return match[ind]

        click_target = get_click_target(index)
        logger.info(f'点击契忆球索引: {index}')
        self.ui_transition(click_target, (self.I_STONE_SURE, self.I_BALL_HELP),
                           guard=self.in_search_ui, stage='打开契忆球')
        return not self.appear(self.I_STONE_SURE) and self.appear(self.I_BALL_HELP)

    def capture_setting(self, mode: BondlingMode) -> None:
        """
        第一次进入任务的时候触发这一项方法：为了确保用户的选择默认是正确的
        在结契的跳转页面，进入结契设置，按照模式来勾选
        :param mode:
        :return:
        """
        logger.info(f'捕捉设置模式: {mode}')
        while 1:
            self.screenshot()
            if self.appear(self.I_CAPTION_ENSURE):
                break
            if self.appear_then_click(self.I_CLICK_CAPTION, interval=1):
                continue

        while 1:
            self.screenshot()
            if self.appear(self.I_C_AUTO_TRUE):
                break
            if self.appear_then_click(self.I_C_AUTO_FALSE, interval=1):
                continue

        target_true = None
        target_false = None
        target_first = None
        if mode == BondlingMode.MODE3:
            target_true = self.I_C_MIDUM_TRUE
            target_false = self.I_C_MIDUM_FALSE
            target_first = self.I_C_FIRST_ENABLE
        elif mode == BondlingMode.MODE2:
            target_true = self.I_C_LOW_TRUE
            target_false = self.I_C_LOW_FALSE
            target_first = self.I_C_FIRST_DISABLE
        while 1:
            self.screenshot()
            if self.appear(target_true):
                break
            if self.appear_then_click(target_false, interval=1):
                continue
        while 1:
            self.screenshot()
            if not self.appear(target_first):
                break
            if self.appear_then_click(target_first, interval=1):
                continue

        # 点击确定退出
        while 1:
            self.screenshot()
            if not self.appear(self.I_CAPTION_ENSURE):
                break
            if self.appear_then_click(self.I_CAPTION_ENSURE, interval=1):
                continue

    def enter_shikigami_records(self) -> None:
        """
        进入式神录(在探查或者是结契的界面)
        :return:
        """
        while 1:
            self.screenshot()
            if self.appear(self.I_CHECK_RECORDS):
                break
            if self.appear_then_click(self.I_BF_RECORDS, interval=1):
                continue
            if self.appear_then_click(self.I_BALL_RECORDS, interval=1):
                continue

    def lock_team(self):
        self.ui_select((self.I_BALL_UNLOCK, self.I_BF_UNLOCK), (self.I_BALL_LOCK, self.I_BF_LOCK),
                       stage='锁定契灵阵容')

    @cached_property
    def limit_time(self) -> timedelta:
        if not self.config.bondling_fairyland.bondling_config.limit_time:
            return timedelta(minutes=20)
        limit_time = self.config.bondling_fairyland.bondling_config.limit_time
        return timedelta(hours=limit_time.hour, minutes=limit_time.minute, seconds=limit_time.second)

    def run_alone(self):
        """结契挑战只提交一次。保留式盘上限和共鸣确认，两者都可能遮住原按钮。"""
        step = self.ui_step('契灵单人挑战', SUBMIT)
        entered = StableObservation()
        stalled = StableObservation()
        plate_seen = prompt_sent = False
        while True:
            now = step.frame()
            if self.confirm_bondling_plate_limit():
                plate_seen = True
                stalled.reset()
                entered.reset()
                continue
            if self.ui_dialog_visible():
                entered.reset()
                stalled.reset()
                if step.attempts and not prompt_sent and self.appear(self.I_UI_SURE):
                    prompt_sent = True
                    self.ui_transition(self.I_UI_SURE, lambda: not self.appear(self.I_UI_SURE),
                                       policy=SUBMIT, block_dialog=False, stage='契灵共鸣确认',
                                       timeout=step.deadline - step.check())
                continue
            if self.appear(self.I_BALL_FIRE, threshold=0.7):
                entered.reset()
                if self.appear(self.I_BALL_FIRE):
                    # 原先每秒尝试一次，共六次。仍按原时间判断容量异常，不再重复提交。
                    if step.attempts and stalled.matches(now, 6, '挑战未生效', self.I_BALL_FIRE.roi_front):
                        logger.error('契灵挑战未生效，请检查契灵数量是否已达上限500')
                        raise BondlingNumberMax
                    step.submit(self.I_BALL_FIRE)
                else:
                    stalled.reset()
                continue
            stalled.reset()
            if (step.attempts or plate_seen) and (self.is_in_prepare(False) or self.is_in_battle(False)):
                # 进入本方法时可能已在处理上一次挑战的式盘弹窗。
                if not step.attempts or entered.matches(now, 0.25, '结契战斗'):
                    step.check()
                    step.finish()
                    return
            else:
                entered.reset()

    def _member_room_closed(self, deadline):
        # 契灵队长会主动解散来通知队员交接，不能靠房间标志短暂消失来判断。
        return (self._room_returned_home(deadline=deadline) or self.appear(self.I_GI_EXPLORE)
                or self.appear(self.I_CHECK_BONDLING_FAIRYLAND) or self.appear(self.I_BALL_HELP))

    def in_catch_ui(self, screenshot=False) -> bool:
        """
        判断是否在结契的总界面
        :return:
        """
        if screenshot:
            self.screenshot()
        return self.appear(self.I_BALL_FIRE)

    def in_search_ui(self, screenshot=False) -> bool:
        """
        判断是否在探查的总界面
        :return:
        """
        if screenshot:
            self.screenshot()
        return self.appear(self.I_BF_STORE)

    def click_search(self) -> bool:
        """
        点击探查
        :return: 如果五个球满了 就返回False。如果进入战斗不出现点击按钮那就是返回True
        """
        count = 0
        while 1:
            self.screenshot()
            if count >= 3:
                return False
            if not self.appear(self.I_BF_SEARSH):
                return True
            if self.appear_then_click(self.I_UI_SURE, interval=1):
                continue
            if self.appear_then_click(self.I_UI_CONFIRM, interval=1):
                continue
            if self.appear_then_click(self.I_BF_SEARSH, interval=2):
                count += 1
                continue
        return False

    @cached_property
    def general_battle_config(self):
        gbc = GeneralBattleConfig()
        gbc.lock_team_enable = True
        gbc.preset_enable = False
        gbc.green_enable = False
        gbc.random_click_swipt_enable = False
        return gbc

    def battle_wait(self, random_click_swipt_enable: bool) -> bool:
        """
        重写一个 战斗等待
        :return: 如果捕获成功返回True，否则返回False
        """
        self.device.stuck_record_add('BATTLE_STATUS_S')
        self.device.click_record_clear()
        # 有时候 只会点击 获得奖励和开始战斗
        win: bool = False
        while 1:
            self.screenshot()
            # 如果捕获成功
            if self.appear_then_click(self.I_CAP_SUCCESS, action=self.C_CAP_SUCCESS,  interval=1):
                win = True
                continue
            # 如果捕获失败
            if self.appear_then_click(self.I_CAP_FAILURE, action=self.C_CAP_SUCCESS, interval=1):
                win = False
                continue

            # 如果领奖励
            if self.appear(self.I_REWARD, interval=1):
                break
            if self.appear_then_click(self.I_WIN, interval=1):
                continue
            if self.appear_then_click(self.I_BATTLE_SUCCESS, interval=1):
                continue
            if self.appear_then_click(self.I_BATTLE_FAIL_ABANDON, interval=1):
                continue
            # “结契失败”是观战状态。只等队友结束，不在状态文字或底层战斗区随机操作。
            if self.appear(self.I_BATTLE_FAIL):
                continue
            if random_click_swipt_enable:
                self.random_click_swipt()

        # 确定获得奖励 无论是胜利还是失败
        if win:
            logger.debug('捕捉成功')
        else:
            logger.info("捕捉失败")
        while 1:
            self.screenshot()
            # 如果出现领奖励
            action_click = self.get_random_reward_action()
            if self.appear_then_click(self.I_REWARD, action=action_click, interval=1.5):
                continue
            if self.appear_then_click(self.I_WIN, threshold=0.6):
                continue
            if self.appear_then_click(self.I_BATTLE_SUCCESS, threshold=0.6, interval=1):
                continue
            if self.appear_then_click(self.I_BATTLE_FAIL_ABANDON, interval=1):
                continue
            if self.appear(self.I_BATTLE_FAIL):
                continue
            if not self.appear(self.I_REWARD):
                break
        logger.debug('领取奖励')
        return win

    def goto_ball_area(self):
        """进入契灵对应地域"""

        def get_click_area():
            """获取对应契灵地域点击位置"""
            cong = self.config.bondling_fairyland
            bondling_config = cong.bondling_config

            match bondling_config.bondling_stone_class:
                case BondlingClass.TOMB_GUARD | BondlingClass.AZURE_BASAN | BondlingClass.SNOWBALL | BondlingClass.LITTLE_KURO:
                    return self.C_AREA_1
                case BondlingClass.BONDLING_2_1 | BondlingClass.BONDLING_2_2 | BondlingClass.BONDLING_2_3 | BondlingClass.BONDLING_2_4:
                    return self.C_AREA_2
            return None

        self.ui_transition(self.I_BALL_AREA, self.I_CHECK_AREA, stage='打开契灵地域')
        self.ui_select(get_click_area(), lambda: not self.appear(self.I_CHECK_AREA) and self.appear(self.I_BALL_AREA),
                       guard=lambda: self.appear(self.I_CHECK_AREA), stage='选择契灵地域')


class BondlingNumberMax(Exception):
    pass


if __name__ == '__main__':
    from module.config.config import Config

    config = Config('切换账号')
    t = ScriptTask(config)
    t.run()
    # image = task.screenshot()

    # con = config.bondling_fairyland
    # task.lock_team()
    # t.switch_ball()
    # t.run_stone(True,BondlingClass.TOMB_GUARD)
    # task.run_invite(config=config.bondling_fairyland.invite_config, is_over=False, is_first=True)
