# This Python file uses the following encoding: utf-8
# @brief    Ryou Dokan Toppa (阴阳竂道馆突破功能)
# @author   jackyhwei
# @note     draft version without full test
# github    https://github.com/roarhill/oas

from copy import deepcopy
from dataclasses import replace
from time import monotonic, sleep

import cv2
from cached_property import cached_property
from datetime import datetime
from enum import Enum
from module.base.click_policy import AFTER_CLOSE, NAVIGATION
from module.base.timer import Timer
from module.base.ui_transition import StableObservation, UITransition
from module.exception import GameStuckError, TaskEnd
from module.logger import logger, log_path, normalize_log_name
from pathlib import Path
from tasks.AbyssShadows.assets import AbyssShadowsAssets
from tasks.AbyssShadows.config import AbyssShadows
from tasks.AbyssShadows.config import BattleOrder, BattleLevel
from tasks.Component.GeneralBattle.general_battle import GeneralBattle
from tasks.Component.SwitchSoul.switch_soul import SwitchSoul
from tasks.GameUi.page import page_guild, page_shikigami_records


# 单个敌人最大战斗次数(防止同一敌人无限重试)
MAX_BATTLE_COUNT = 2
ABYSS_ENTRY_TIMEOUT = 30
ABYSS_ENTRY_SAMPLE_INTERVAL = 0.35
ABYSS_ENTRY_POSITION_TOLERANCE = 4
ABYSS_LIST_PIXEL_TOLERANCE = 3
ABYSS_NAVIGATION_TIMEOUT = 15
ABYSS_SOUL_RETURN = replace(NAVIGATION, retry=5.0)
ABYSS_REPORT_STABLE_SECONDS = 1.5


class AreaType:
    """ 暗域类型 """
    DRAGON = AbyssShadowsAssets.I_ABYSS_DRAGON  # 神龙暗域
    PEACOCK = AbyssShadowsAssets.I_ABYSS_PEACOCK  # 孔雀暗域
    FOX = AbyssShadowsAssets.I_ABYSS_FOX  # 白藏主暗域
    LEOPARD = AbyssShadowsAssets.I_ABYSS_LEOPARD  # 黑豹暗域

    @cached_property
    def name(self) -> str:
        """

        :return:
        """
        return Path(self.file).stem.upper()

    def __str__(self):
        return self.name

    __repr__ = __str__


class EmemyType(Enum):
    """ 敌人类型 """
    BOSS = 1  # 首领
    GENERAL = 2  # 副将
    ELITE = 3  # 精英


class CilckArea:
    """ 点击区域 """
    GENERAL_1 = AbyssShadowsAssets.C_GENERAL_1_CLICK_AREA
    GENERAL_2 = AbyssShadowsAssets.C_GENERAL_2_CLICK_AREA
    ELITE_1 = AbyssShadowsAssets.C_ELITE_1_CLICK_AREA
    ELITE_2 = AbyssShadowsAssets.C_ELITE_2_CLICK_AREA
    ELITE_3 = AbyssShadowsAssets.C_ELITE_3_CLICK_AREA
    BOSS = AbyssShadowsAssets.C_BOSS_CLICK_AREA

    @cached_property
    def name(self) -> str:
        """

        :return:
        """
        return Path(self.file).stem.upper()

    def __str__(self):
        return self.name

    __repr__ = __str__


class ScriptTask(GeneralBattle, SwitchSoul, AbyssShadowsAssets):
    """ 狭间暗域 """
    boss_fight_count = 0  # 首领战斗次数
    general_fight_count = 0  # 副将战斗次数
    elite_fight_count = 0  # 精英战斗次数
    error_count = 0
    area_fight_count = 0
    each_limit_second = 0

    @cached_property
    def killed_targets(self):
        """当前任务在本区域已处理的目标。"""
        return set()

    def get_selected_areas(self):
        boss_type_list = []
        cfg: AbyssShadows = self.config.abyss_shadows
        dragon = cfg.abyss_shadows_boss_type.dragon
        peacock = cfg.abyss_shadows_boss_type.peacock
        fox = cfg.abyss_shadows_boss_type.fox
        leopard = cfg.abyss_shadows_boss_type.leopard
        if dragon:
            boss_type_list.append(AreaType.DRAGON)
        if peacock:
            boss_type_list.append(AreaType.PEACOCK)
        if fox:
            boss_type_list.append(AreaType.FOX)
        if leopard:
            boss_type_list.append(AreaType.LEOPARD)
        return boss_type_list

    def get_attack_sequence(self):
        order_mapping = {
            BattleOrder.ELITE_GENERAL_BOSS: [EmemyType.ELITE, EmemyType.GENERAL, EmemyType.BOSS],
            BattleOrder.ELITE_BOSS_GENERAL: [EmemyType.ELITE, EmemyType.BOSS, EmemyType.GENERAL],
            BattleOrder.GENERAL_ELITE_BOSS: [EmemyType.GENERAL, EmemyType.ELITE, EmemyType.BOSS],
            BattleOrder.GENERAL_BOSS_ELITE: [EmemyType.GENERAL, EmemyType.BOSS, EmemyType.ELITE],
            BattleOrder.BOSS_ELITE_GENERAL: [EmemyType.BOSS, EmemyType.ELITE, EmemyType.GENERAL],
            BattleOrder.BOSS_GENERAL_ELITE: [EmemyType.BOSS, EmemyType.GENERAL, EmemyType.ELITE],
        }
        return order_mapping[self.config.abyss_shadows.abyss_shadows_boss_type.attack_order]

    def _abyss_frame(self, deadline: float, stage: str) -> float:
        """只在阶段限时内使用新截图，点击和弹窗均不延长等待。"""
        self.screenshot()
        now = monotonic()
        if now >= deadline:
            raise GameStuckError(f'狭间暗域{stage}超时')
        return now

    @cached_property
    def _detail_close(self):
        # 详情红叉与战报红叉同时可见，只在本任务的详情区域寻找公共红叉。
        close = deepcopy(self.I_BACK_RED)
        close.roi_back = (984, 78, 70, 70)
        return close

    def _enemy_panel_visible(self) -> bool:
        return self.appear(self.I_ABYSS_GOTO_ENEMY) or self.appear(self.I_ABYSS_FIRE)

    def _open_abyss_records(self):
        """按前景层依次退出详情、战报，再从暗域进入式神录。"""
        deadline = monotonic() + ABYSS_NAVIGATION_TIMEOUT
        entry = UITransition(self, '狭间暗域换魂前进入式神录', AFTER_CLOSE, deadline, clock=monotonic)
        arrived = StableObservation()
        closed_detail = closed_report = False
        while True:
            now = entry.frame()
            if self.appear([self.I_UI_SURE, self.I_UI_CONFIRM, self.I_CANCEL, self.I_UI_REWARD]):
                arrived.reset()
                continue
            if self.appear(self.I_CHECK_RECORDS):
                if arrived.matches(now, 0.25, '式神录', self.I_CHECK_RECORDS.roi_front):
                    entry.check()
                    entry.finish()
                    return
                continue
            arrived.reset()
            if self.appear(self._detail_close):
                if not entry.attempts and not closed_detail and self._enemy_panel_visible():
                    entry.check()
                    entry.end_processing()
                    self.click(self._detail_close)
                    closed_detail = True
                continue
            if self._enemy_panel_visible():
                continue
            if self.appear(self.I_ABYSS_MAP):
                if not entry.attempts and not closed_report and self.appear(self.I_ABYSS_MAP_EXIT):
                    entry.check()
                    entry.end_processing()
                    self.click(self.I_ABYSS_MAP_EXIT)
                    closed_report = True
                continue
            if self.appear(self.I_ABYSS_MAP_EXIT):
                continue
            if self.appear(self.I_ABYSS_NAVIGATION) and self.appear(self.I_ABYSS_SHIKI):
                entry.submit(self.I_ABYSS_SHIKI, position=(
                    *self.I_ABYSS_NAVIGATION.roi_front[:2], *self.I_ABYSS_SHIKI.roi_front[:2]))

    def _save_return_frame(self, stage: str):
        """复用当前识别帧，保存失败不影响导航，不触发推送。"""
        account = self.config.switch_account_config.config
        if account.enable and not account.enable_save_image:
            return
        try:
            folder = Path(log_path) / '狭间暗域' / normalize_log_name(self.config.config_name) / '换魂返回'
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / f'{datetime.now():%Y%m%d_%H%M%S_%f}_{stage}.jpg'
            image = cv2.cvtColor(self.device.image, cv2.COLOR_RGB2BGR)
            ok, data = cv2.imencode('.jpg', image, [cv2.IMWRITE_JPEG_QUALITY, 90])
            if ok:
                path.write_bytes(data.tobytes())
                logger.info(f'狭间换魂截图 {path}')
            else:
                logger.warning(f'狭间换魂截图编码失败 {stage}')
        except (OSError, cv2.error) as exc:
            logger.warning(f'狭间换魂截图保存失败 {stage} {exc}')

    def _leave_abyss_records(self):
        """预设和式神录共用返回键，限制重试，确认回到暗域再选怪。"""
        deadline = monotonic() + ABYSS_NAVIGATION_TIMEOUT
        back = UITransition(self, '狭间暗域换魂后返回暗域', ABYSS_SOUL_RETURN, deadline, clock=monotonic)
        arrived = StableObservation()
        self._trace_next_report = False
        next_sample = 0
        while True:
            now = back.frame()
            if back.attempts and now >= next_sample:
                self._save_return_frame('返回后观察')
                next_sample = now + 1
            if (self.appear([self.I_UI_SURE, self.I_UI_CONFIRM, self.I_CANCEL, self.I_UI_REWARD])
                    or self._enemy_panel_visible()
                    or self.appear(self._detail_close)
                    or self.appear(self.I_ABYSS_MAP) or self.appear(self.I_ABYSS_MAP_EXIT)):
                arrived.reset()
                continue
            records = self.appear(self.I_CHECK_RECORDS)
            preset = self._preset_visible()
            if not records and not preset and self.appear(self.I_ABYSS_NAVIGATION) and self.appear(self.I_ABYSS_SHIKI):
                position = (*self.I_ABYSS_NAVIGATION.roi_front[:2], *self.I_ABYSS_SHIKI.roi_front[:2])
                if arrived.matches(now, 0.25, '暗域', position):
                    self._save_return_frame('已回暗域')
                    back.check()
                    back.finish()
                    self._trace_next_report = True
                    return
                continue
            arrived.reset()
            if (records or preset) and self.appear(self.I_RECORD_SOUL_BACK):
                if back.submit(self.I_RECORD_SOUL_BACK):
                    self._save_return_frame(f'返回第{back.attempts}次点击帧')
                    next_sample = 0

    def switch_enemy_soul(self, enemy_type: EmemyType, in_abyss: bool = True):
        """只装备下一类敌人的御魂；相同预设沿用当前装备。"""
        cfg = getattr(self.config.abyss_shadows, f'{enemy_type.name.lower()}_switch_soul_config')
        # 保留同时启用编号和名称时的执行顺序，并规范化编号供比较。
        preset = []
        if cfg.enable:
            preset.append(('number', self.switch_parser(cfg.switch_group_team)))
        if cfg.enable_switch_by_name:
            preset.append(('name', (cfg.group_name, cfg.team_name)))
        preset = tuple(preset)
        if not preset or preset == getattr(self, '_abyss_soul_preset', None):
            return

        logger.info(f'切换 {enemy_type.name} 御魂预设: {preset}')
        if in_abyss:
            self._open_abyss_records()
        elif not self.ui_goto_page(page_shikigami_records):
            raise GameStuckError('狭间暗域换魂前未到达式神录')

        # 直接使用切换组件，避免域内切换被通用页面导航带回庭院。
        self._abyss_soul_preset = None
        SwitchSoul._current_switch_soul = '-'
        self.click_preset()
        confirmed = None
        for mode, target in preset:
            if mode == 'number':
                self.switch_souls(target)
                cache_key = cfg.switch_group_team
                if cfg.enable_switch_by_name:
                    confirmed = self._numbered_soul_identity(target)
            elif not self._same_numbered_soul(confirmed, *target):
                self.switch_soul_by_name(*target)
                cache_key = self._named_soul_key(*target)
        if in_abyss:
            self._leave_abyss_records()
        self._abyss_soul_preset = preset
        SwitchSoul._current_switch_soul = cache_key

    def run(self):
        """ 狭间暗域主函数

        :return:
        """

        cfg: AbyssShadows = self.config.abyss_shadows
        now = datetime.now()
        if not self.manual_execution and not cfg.scheduler.is_open(now):
            logger.info("今天不是狭间暗域开放日，安排周五执行")
            self.set_next_run(task='AbyssShadows', target=cfg.scheduler.within_open_window(now))
            raise TaskEnd

        attack_sequence = self.get_attack_sequence()
        self._abyss_soul_preset = None
        self.switch_enemy_soul(attack_sequence[0], in_abyss=False)

        # 进入狭间
        self.goto_abyss_shadows()

        boss_type_list = self.get_selected_areas()
        logger.info(f"战斗区域列表(按顺序): {boss_type_list}")

        # 循环遍历【每一个区域】：区域1完整打完 → 区域2完整打完 → 区域3完整打完
        while self.area_fight_count < len(boss_type_list):
            target_area = boss_type_list[self.area_fight_count]
            logger.info(f"=====开始处理区域 {target_area.name}=====")
            # 切换至当前目标区域
            while 1:
                if cfg.abyss_shadows_boss_type.open:
                    self.open_abyss_shadows()
                if self.select_boss(target_area):
                    break
                else:
                    self.device.click_record_clear()
                    self.error_count += 1
                    wait_time = 30
                    logger.warning(f"进入{target_area.name}失败, 等待{wait_time}秒")
                    sleep(wait_time)
                    if self.error_count >= 6:
                        self.save_image(content='未能进入狭间暗域区域', wait_time=0, push_flag=True, image_type=True)
                        self.set_next_run(task='AbyssShadows', finish=True, server=True, success=True)
                        raise TaskEnd

            # 等待可进攻
            self.device.stuck_record_add('BATTLE_STATUS_S')
            logger.info(f"{target_area.name} 集结中,等待可进攻时间")
            self.wait_until_appear(self.I_BATTLE_TO_START)
            self.device.stuck_record_clear()

            # 【重置当前区域击杀清单和战斗计数器】
            # 每次切换暗域都归零，确保新区域拥有完整的攻击配额
            self.killed_targets.clear()
            self.boss_fight_count = 0
            self.general_fight_count = 0
            self.elite_fight_count = 0
            self.error_count = 0
            # 按顺序击杀当前区域全部敌人
            for enemy_type in attack_sequence:
                self.switch_enemy_soul(enemy_type)
                self.find_enemy(enemy_type)

            logger.info(f'[狭间暗域] {target_area.name} 遍历完成，累计攻击次数 '
                        f'首领 {self.boss_fight_count}，副将 {self.general_fight_count}，精英 {self.elite_fight_count}')

            # 准备下一个区域
            self.area_fight_count += 1
            if self.area_fight_count < len(boss_type_list):
                next_area = boss_type_list[self.area_fight_count]
                self.change_area(next_area)

        # 所有区域全部打完
        logger.info(f"✅ 全部选择区域执行完毕: {boss_type_list}")
        self._open_battle_report(monotonic() + ABYSS_NAVIGATION_TIMEOUT)
        self.save_image(content='所有区域战斗全部完成', push_flag=True, image_type=True)

        self.next_run()

    def next_run(self):
        self.set_next_run(task='AbyssShadows', finish=True, server=True, success=True)
        raise TaskEnd

    def check_current_area(self):
        """ 获取当前区域
        :return AreaType
        """
        while 1:
            self.screenshot()
            if self.appear(self.I_PEACOCK_AREA):
                return AreaType.PEACOCK
            elif self.appear(self.I_DRAGON_AREA):
                return AreaType.DRAGON
            elif self.appear(self.I_FOX_AREA):
                return AreaType.FOX
            elif self.appear(self.I_LEOPARD_AREA):
                return AreaType.LEOPARD
            else:
                continue

    def change_area(self, area_name: AreaType) -> bool:
        """ 切换到下个区域
        :return
        """
        logger.info(f"切换到 {area_name.name} 区域")
        while 1:
            self.screenshot()
            # 先关闭地图界面，避免遮挡切换区域按钮
            if self.appear(self.I_ABYSS_MAP):
                self.click(self.I_ABYSS_MAP_EXIT, interval=2)
                continue
            # 判断当前区域是否正确
            current_area = self.check_current_area()
            if current_area == area_name:
                logger.info(f"当前区域 {current_area.name} 正确")
                break
            # 切换区域界面
            if self.appear(self.I_ABYSS_DRAGON_OVER):
                self.select_boss(area_name)
                logger.info(f"选择 {area_name.name}")
                continue
            # 点击切换区域按钮
            if self.appear_then_click(self.I_CHANGE_AREA, interval=4):
                continue

        return True

    def goto_abyss_shadows(self) -> bool:
        """确认神社列表及入口位置稳定后进入狭间。"""
        logger.debug('准备进入狭间暗域')
        if not self.ui_goto_page(page_guild):
            raise GameStuckError('前往狭间暗域时未确认阴阳寮页面')

        entry = deepcopy(self.I_ABYSS_SHADOWS)
        previous_position = None
        previous_list = None
        clicked = False
        deadline = monotonic() + ABYSS_ENTRY_TIMEOUT
        while monotonic() < deadline:
            sleep(ABYSS_ENTRY_SAMPLE_INTERVAL)
            frame = self.screenshot()
            if monotonic() >= deadline:
                break

            if clicked:
                if self.appear(self.I_ABYSS_SHADOWS_SURE):
                    logger.debug('已经在狭间暗域主界面')
                    return True
                continue

            if not self.appear(self.I_SHRINE_SCHEDULE):
                previous_position = previous_list = None
                if self.ui_page_appear(page_guild) and self.appear_then_click(self.I_RYOU_SHENSHE, interval=1):
                    logger.info("进入神社")
                continue

            if self.appear(entry):
                position = tuple(entry.roi_front[:2])
                if previous_position is not None and all(
                    abs(current - previous) <= ABYSS_ENTRY_POSITION_TOLERANCE
                    for current, previous in zip(position, previous_position)
                ):
                    self.click(entry)
                    clicked = True
                    logger.info("狭间暗域入口位置已稳定，点击进入")
                previous_position = position
                previous_list = None
                continue

            # 标题未出现时，先确认列表已经滑稳，再决定是否继续滑动。
            previous_position = None
            current_list = entry.corp(frame)
            if (previous_list is not None
                    and cv2.norm(previous_list, current_list, cv2.NORM_L1)
                    <= ABYSS_LIST_PIXEL_TOLERANCE * current_list.size
                    and self.swipe(self.S_TO_ABBSY_SHADOWS, interval=3)):
                previous_list = None
            else:
                previous_list = current_list.copy()

        if clicked:
            raise GameStuckError('点击狭间暗域入口后未确认主界面，导航超时')
        raise GameStuckError('未确认神社列表中的狭间暗域入口位置稳定，导航超时')

    def open_abyss_shadows(self) -> bool:
        logger.info("准备开启狭间")
        if not self.appear(self.I_OPEN_ABYSS_SHADOWS, interval=1):
            logger.info("未找到开启狭间入口, 说明狭间已开启")
            return True

        # 根据配置选择难度
        cfg: AbyssShadows = self.config.abyss_shadows
        battle_level = cfg.abyss_shadows_boss_type.battle_level
        level_map = {
            BattleLevel.EASY: (self.I_BATTLE_LEVEL_EASY, self.I_BATTLE_LEVEL_EASY_SURE),
            BattleLevel.NORMAL: (self.I_BATTLE_LEVEL_NORMAL, self.I_BATTLE_LEVEL_NORMAL_SURE),
            BattleLevel.HARD: (self.I_BATTLE_LEVEL_HARD, self.I_BATTLE_LEVEL_HARD_SURE),
        }
        level_img, level_sure_img = level_map[battle_level]
        logger.info(f"选择难度: {battle_level.value}")

        while 1:
            self.screenshot()
            if self.appear(level_sure_img, interval=1):
                break
            if self.appear_then_click(level_img, interval=1):
                continue
            if self.appear_then_click(self.I_CHANGE_BATTLE_LEVEL, interval=1):
                continue
        while 1:
            self.screenshot()
            if self.appear_then_click(self.I_OPEN_ABYSS_SHADOWS, interval=1):
                continue
            if self.appear(self.I_UI_SURE, interval=1):
                self.ui_click_until_disappear(self.I_UI_SURE)
                break

    def select_boss(self, area_name: AreaType) -> bool:
        """ 选择暗域类型
        :return
        """
        logger.info(f"开始选择暗域类型: {area_name.name}")
        click_times = 0
        while 1:
            self.screenshot()
            # 区域图片与入口图片不一致，使用点击进去

            if self.appear(self.I_ABYSS_DRAGON_OVER) or self.appear(self.I_ABYSS_DRAGON):
                match area_name:
                    case AreaType.DRAGON:
                        is_click = self.click(self.C_ABYSS_DRAGON, interval=2)
                    case AreaType.PEACOCK:
                        is_click = self.click(self.C_ABYSS_PEACOCK, interval=2)
                    case AreaType.FOX:
                        is_click = self.click(self.C_ABYSS_FOX, interval=2)
                    case AreaType.LEOPARD:
                        is_click = self.click(self.C_ABYSS_LEOPARD, interval=2)
                if is_click:
                    click_times += 1
                    logger.info(f"点击区域 {area_name.name} {click_times} 次")
                if click_times >= 3:
                    logger.info(f"选择首领: {area_name.name} 失败")
                    return False
                continue
            if self.appear(self.I_ABYSS_NAVIGATION):
                break
        return True

    def find_enemy(self, enemy_type: EmemyType) -> bool:
        """按敌人类型派发，选怪时统一确认战报。"""
        logger.info(f"寻找敌人类型: {enemy_type.name}")
        match enemy_type:
            case EmemyType.BOSS:
                success = self.run_boss_fight()
            case EmemyType.GENERAL:
                success = self.run_general_fight()
            case EmemyType.ELITE:
                success = self.run_elite_fight()
            case _:
                success = False
        return success

    def run_boss_fight(self) -> bool:
        """ 首领战斗  """
        cfg: AbyssShadows = self.config.abyss_shadows
        # 顺位寮模式: 每个boss只攻击一次; 非顺位寮模式: 咬到死(MAX_BATTLE_COUNT次)
        max_count = 1 if cfg.abyss_shadows_boss_type.sequential_mode else MAX_BATTLE_COUNT
        target = CilckArea.BOSS
        # 已确认击杀直接跳过
        if target in self.killed_targets:
            logger.info(f"{target.name} 已击杀，跳过")
            return True

        success = False
        # 咬到死模式: 循环攻击直到怪物死亡或次数上限
        while self.boss_fight_count < max_count:
            if self.click_emeny_area(target):
                success = True
                logger.info(f"攻击首领 {target.name} 第 {self.boss_fight_count + 1}/{max_count} 次")
                self.battle_fight("boss")
                self.boss_fight_count += 1
                # 顺位寮模式：打一次就标记已击杀，不再重试
                if cfg.abyss_shadows_boss_type.sequential_mode:
                    self.killed_targets.add(target)
                    break
                # 咬到死模式：不标记击杀，继续循环尝试下一次攻击
            else:
                self.killed_targets.add(target)
                break

        if success:
            logger.info(f'首领战斗完成，已攻击 {self.boss_fight_count} 次')
        return success

    def run_general_fight(self) -> bool:
        """ 副将战斗  """
        cfg: AbyssShadows = self.config.abyss_shadows
        # 顺位寮模式: 每个敌人只攻击一次; 非顺位寮模式: 咬到死(MAX_BATTLE_COUNT次)
        max_count = 1 if cfg.abyss_shadows_boss_type.sequential_mode else MAX_BATTLE_COUNT
        general_list = [CilckArea.GENERAL_2, CilckArea.GENERAL_1]
        logger.info(f"开始副将战斗{'(顺位寮模式)' if cfg.abyss_shadows_boss_type.sequential_mode else '(咬到死模式)'}")
        for general in general_list:
            # 已确认击杀直接跳过
            if general in self.killed_targets:
                logger.info(f"{general.name} 已击杀，跳过")
                continue

            attempts = 0
            # 咬到死模式: 循环攻击同一只副将直到死亡或次数上限
            while attempts < max_count:
                if self.click_emeny_area(general):
                    attempts += 1
                    logger.info(f"攻击副将 {general.name} 第 {attempts}/{max_count} 次")
                    self.battle_fight("general")
                    self.general_fight_count += 1
                    # 顺位寮模式：打一次就标记已击杀，不再重试
                    if cfg.abyss_shadows_boss_type.sequential_mode:
                        self.killed_targets.add(general)
                        break
                    # 咬到死模式：不标记击杀，继续循环尝试下一次攻击
                else:
                    self.killed_targets.add(general)
                    break
        return True

    def run_elite_fight(self) -> bool:
        """ 精英战斗  """
        cfg: AbyssShadows = self.config.abyss_shadows
        # 顺位寮模式: 每个敌人只攻击一次; 非顺位寮模式: 咬到死(MAX_BATTLE_COUNT次)
        max_count = 1 if cfg.abyss_shadows_boss_type.sequential_mode else MAX_BATTLE_COUNT
        elite_list = [CilckArea.ELITE_1, CilckArea.ELITE_2, CilckArea.ELITE_3]
        logger.info(f"开始精英战斗{'(顺位寮模式)' if cfg.abyss_shadows_boss_type.sequential_mode else '(咬到死模式)'}")
        for elite in elite_list:
            # 已确认击杀直接跳过
            if elite in self.killed_targets:
                logger.info(f"{elite.name} 已击杀，跳过")
                continue

            attempts = 0
            # 咬到死模式: 循环攻击同一只精英直到死亡或次数上限
            while attempts < max_count:
                if self.click_emeny_area(elite):
                    attempts += 1
                    logger.info(f"攻击精英 {elite.name} 第 {attempts}/{max_count} 次")
                    self.battle_fight("elite")
                    self.elite_fight_count += 1
                    # 顺位寮模式：打一次就标记已击杀，不再重试
                    if cfg.abyss_shadows_boss_type.sequential_mode:
                        self.killed_targets.add(elite)
                        break
                    # 咬到死模式：不标记击杀，继续循环尝试下一次攻击
                else:
                    self.killed_targets.add(elite)
                    break
        return True

    def _open_battle_report(self, deadline: float):
        """战报打开后入口仍可匹配，先确认前景，打开一次后只等待标题。"""
        report = UITransition(self, '狭间暗域打开战报', NAVIGATION, deadline, clock=monotonic)
        opened = StableObservation()
        trace = getattr(self, '_trace_next_report', False)
        self._trace_next_report = False
        next_sample = 0
        while True:
            now = report.frame()
            if trace and report.attempts and now >= next_sample:
                self._save_return_frame('战报点击后观察')
                next_sample = now + 1
            if (self._enemy_panel_visible() or self.appear(self._detail_close)
                    or self.ui_dialog_visible() or self.appear(self.I_UI_REWARD)):
                opened.reset()
                continue
            if self.appear(self.I_ABYSS_MAP):
                if opened.matches(now, 0.25, '战报', self.I_ABYSS_MAP.roi_front):
                    if trace:
                        self._save_return_frame('已打开战报')
                    report.check()
                    report.finish()
                    return
                continue
            opened.reset()
            if (not report.attempts and not self.appear(self.I_ABYSS_MAP_EXIT) and self.appear(self.I_ABYSS_NAVIGATION)
                    and self.appear(self.I_ABYSS_SHIKI)):
                if report.submit(self.I_ABYSS_NAVIGATION) and trace:
                    self._save_return_frame('战报点击帧')

    def _wait_after_enemy_action(self, target, deadline: float, stage: str):
        """前往后可能弹出跨区确认，挑战后可能提示奖励上限。"""
        confirmed = False
        ready = StableObservation()
        while True:
            now = self._abyss_frame(deadline, stage)
            if self.appear(self.I_UI_REWARD):
                ready.reset()
                continue
            if self.appear(self.I_UI_SURE):
                ready.reset()
                if not confirmed:
                    self.click(self.I_UI_SURE)
                    confirmed = True
                continue
            if self.appear([self.I_UI_CONFIRM, self.I_CANCEL]) or not self.appear(target):
                ready.reset()
                continue
            # 挑战按钮会立刻用于点击，准备标志只作到达判据，沿用原自动开战流程。
            if target is not self.I_ABYSS_FIRE or ready.matches(now, 0.25, target.name, target.roi_front):
                return

    def goto_fire(self, click_area: CilckArea) -> bool:
        """当前帧已确认挑战按钮时返回 True，仅两次选怪后均停留在战报时返回 False。"""
        deadline = monotonic() + ABYSS_NAVIGATION_TIMEOUT
        self._open_battle_report(deadline)
        for attempt in (1, 2):
            # 首次和重试均从刚确认的战报页面点击。每次都完整观察点击结果。
            self.click(click_area)
            logger.info(f'选择狭间目标 {click_area.name} 第 {attempt} 次')
            report_since = None
            ready = StableObservation()
            while True:
                now = self._abyss_frame(deadline, f'确认 {click_area.name} 详情')
                if self.ui_dialog_visible() or self.appear(self.I_UI_REWARD):
                    report_since = None
                    ready.reset()
                    continue
                button = next((b for b in (self.I_ABYSS_FIRE, self.I_ABYSS_GOTO_ENEMY) if self.appear(b)), None)
                if button is not None:
                    report_since = None
                    if not ready.matches(now, 0.25, button.name, button.roi_front):
                        continue
                    if button is self.I_ABYSS_FIRE:
                        return True
                    self.click(button)
                    logger.info(f'前往 {click_area.name}，等待自动寻路')
                    self._wait_after_enemy_action(self.I_ABYSS_FIRE, deadline, f'前往 {click_area.name} 后等待挑战')
                    return True

                # 过场或无法识别的画面不计入战报稳定时间。
                ready.reset()
                if self.appear(self._detail_close) or not self.appear(self.I_ABYSS_MAP):
                    report_since = None
                elif report_since is None:
                    report_since = now
                elif now - report_since >= ABYSS_REPORT_STABLE_SECONDS:
                    break

        logger.info(f'{click_area.name} 两次点击后均停留在战报，按已击破跳过')
        return False

    def click_emeny_area(self, click_area: CilckArea) -> bool:
        """从战报选择目标，确认挑战并进入准备页后才计入进攻。"""
        if not self.goto_fire(click_area):
            return False

        self.click(self.I_ABYSS_FIRE)
        logger.info(f'点击挑战 {click_area.name}')
        self._wait_after_enemy_action(
            self.I_PREPARE_HIGHLIGHT, monotonic() + ABYSS_NAVIGATION_TIMEOUT,
            f'挑战 {click_area.name} 后等待战斗准备',
        )
        return True

    def battle_fight(self, battle_type) -> bool:
        """
        狭间暗域的准备和战斗
        """
        logger.hr(f"准备战斗", 2)
        cfg: AbyssShadows = self.config.abyss_shadows

        if battle_type == "elite":
            # 每场战斗限制秒数
            config = cfg.elite_general_battle_config
            self.each_limit_second = cfg.battle_limit_second.elite_limit_second
        elif battle_type == "general":
            config = cfg.general_general_battle_config
            self.each_limit_second = cfg.battle_limit_second.general_limit_second
        elif battle_type == "boss":
            config = cfg.boss_general_battle_config
            self.each_limit_second = cfg.battle_limit_second.boss_limit_second
        else:
            self.each_limit_second = 0

        run_timer = Timer(self.each_limit_second)
        if self.each_limit_second > 0:
            run_timer.start()

        # 切换预设的队伍上阵， 要求是在不锁定队伍时的情况下
        self.switch_preset_team(config.preset_enable, config.preset_group, config.preset_team)
        self.current_count += 1
        logger.info(f'[狭间暗域] 第 {self.current_count} 场开始')
        while 1:
            self.screenshot()
            if run_timer.started() and run_timer.reached():
                logger.info(f'已到本场战斗时间{self.each_limit_second}秒, 退出')
                self.exit_battle()
                run_timer.reset()
                continue
            if self.appear_then_click(self.I_PREPARE_HIGHLIGHT, interval=1):
                self.device.stuck_record_add('BATTLE_STATUS_S')
                continue
            if self.appear_then_click(self.I_WIN, interval=1):
                continue
            if self.appear_then_click(self.I_REWARD, interval=1):
                continue
            if self.appear(self.I_ABYSS_NAVIGATION):
                return True


if __name__ == "__main__":
    from module.config.config import Config

    config = Config('du')
    t = ScriptTask(config)
    t.run()

    # t.battle_fight()
