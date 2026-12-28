# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
import time

from datetime import datetime

from module.atom.image import RuleImage
from module.base.ui_transition import TransitionTimeout
from module.exception import TaskEnd
from module.logger import logger
from tasks.AreaBoss.assets import AreaBossAssets
from tasks.AreaBoss.config_boss import AreaBossFloor
from tasks.Component.GeneralBattle.general_battle import GeneralBattle
from tasks.Component.SwitchSoul.switch_soul import SwitchSoul
from tasks.GameUi.page import page_area_boss


class ScriptTask(AreaBossAssets, GeneralBattle, SwitchSoul):
    """ 地域鬼王 """
    def run(self) -> bool:
        """
        运行脚本
        :return:
        """
        # 检查当前时间是否在允许的任务执行时间段内(6点到24点)
        now = datetime.now()
        if not self.manual_execution and now.hour < 6:
            logger.info('地域鬼王尚未开放，等待至今天 06:00')
            self.set_next_run(task='AreaBoss', target=now.replace(hour=6, minute=0, second=0, microsecond=0))
            raise TaskEnd

        # 直接手动关闭这个锁定阵容的设置
        self.config.area_boss.general_battle.lock_team_enable = False
        con = self.config.area_boss.boss

        if self.config.area_boss.switch_soul.enable:
            self.run_switch_soul(self.config.area_boss.switch_soul.switch_group_team)

        if self.config.area_boss.switch_soul.enable_switch_by_name:
            self.run_switch_soul_by_name(self.config.area_boss.switch_soul.group_name,
                                         self.config.area_boss.switch_soul.team_name)

        self.ui_goto_page(page_area_boss)

        # 打一次悬赏
        # 通用 current_count 统计战斗场次，同一鬼王的普通60级和极地鬼会各记一次。
        # 这里单独统计完整挑战成功的鬼王，避免提前结束。
        completed_bosses = 0
        if con.boss_reward:
            completed_bosses += int(bool(self.fight_reward_boss()))

        # 切换到对应集合
        if con.use_collect:
            # 收藏
            self.switch_to_collect()
        else:
            # 热门
            self.switch_to_famous()

        flag = self.config.area_boss.boss.attack_60
        # 挑战鬼王次数
        boss_number = self.config.area_boss.boss.boss_number

        battle_list = [self.I_BATTLE_1, self.I_BATTLE_2, self.I_BATTLE_3]
        for item in battle_list:
            if completed_bosses >= boss_number:
                break
            completed_bosses += int(bool(self.boss_fight(item, flag=flag)))

        logger.info(f'本次完成鬼王数量: {completed_bosses} / {boss_number}')
        if completed_bosses < boss_number:
            self.push_notify(content=f'本次完成鬼王数量{completed_bosses}小于要求数量{boss_number}，候选可能已挑战、未解锁或战斗失败，请查看')
        self.set_next_run(task='AreaBoss', success=True)
        # 以抛出异常的形式结束
        raise TaskEnd

    def boss_fight(self, battle: RuleImage, ultra: bool = False, fileter_open: bool = True, flag: bool = False) -> bool:
        """
            完成挑战一个鬼王的全流程
            从打开筛选界面开始 到关闭鬼王详情界面结束
        @param battle: 挑战按钮,鬼王头像也可,只要点击能进入详情界面
        @type battle:
        @param ultra: 是否需要切换到极地鬼
        @type ultra:
        @return:    True        本次完成挑战
                    False       已挑战、无法进入或挑战失败
        @rtype:
        """
        self.screenshot()
        if fileter_open and not self.appear(self.I_AB_FILTER_OPENED):
            self.open_filter()
        # 如果打不开鬼王详情界面,直接退出
        if not self.open_boss_detail(battle, 3):
            return False
        return self._fight_open_boss(ultra=ultra, flag=flag)

    def _fight_open_boss(self, *, ultra: bool = False, flag: bool = False) -> bool:
        # 如果已经打过该BOSS,直接跳过不打了
        if not self.wait_until_appear(self.I_AB_GROUP_RANK_NONE, wait_time=3):
            logger.info("[地域鬼王] 已获得小组排名，跳过本目标")
            self.ui_click_until_disappear(self.I_BACK_RED, interval=3)
            return False

        if ultra:
            if not self.get_difficulty():
                # 判断是否能切换到极地鬼
                if not self.appear(self.I_AB_DIFFICULTY_NORMAL) and self.config.area_boss.boss.attack_60:
                    self.switch_to_level_60()
                    if not self.start_fight():
                        logger.warning("[地域鬼王] 本次挑战失败")
                        self.wait_until_appear(self.I_BACK_RED)
                        self.ui_click_until_disappear(self.I_BACK_RED, interval=3)
                        return False
                else:
                    self.ui_click_until_disappear(self.I_BACK_RED, interval=3)
                    return False
                # 切换到 极地鬼
            self.switch_difficulty(True)

            # 调整悬赏层数
            match self.config.area_boss.boss.reward_floor:
                case AreaBossFloor.ONE:
                    self.switch_to_floor_1()
                case AreaBossFloor.TEN:
                    self.switch_to_floor_10()
                case AreaBossFloor.DEFAULT:
                    logger.debug('[地域鬼王] 沿用当前层数')

        if flag:
            # 热门切换到极地鬼进行战斗
            self.switch_difficulty(True)
        result = True
        if not self.start_fight():
            result = False
            logger.warning("地域鬼王战斗失败")
        self.wait_until_appear(self.I_BACK_RED)
        self.ui_click_until_disappear(self.I_BACK_RED, interval=1)
        return result

    def _reward_screen(self):
        """必须识别到奖励，或确实返回了可挑战的详情。过场不能判为无奖励。"""
        if self.ui_dialog_visible() or self.appear(self.I_WIN):
            return None
        if self.appear([self.I_REWARD, self.I_REWARD_GOLD]):
            return True
        if self.appear(self.I_BACK_RED) and self.appear(self.I_FIRE):
            return False
        return None

    def _save_boss_screen(self, *, reward=False):
        """利用原有两秒截图等待观察画面。后续挑战和领奖仍分别重新识别。"""
        def detail():
            if not self.ui_dialog_visible() and self.appear(self.I_BACK_RED) and self.appear(self.I_FIRE):
                return tuple(self.I_FIRE.roi_front)
            return None

        try:
            self.ui_wait_value(self._reward_screen if reward else detail, timeout=2,
                               stage='地域鬼王奖励截图' if reward else '地域鬼王详情截图')
        except TransitionTimeout:
            # 与原截图时机一致，保存最后一帧作诊断，不能由此认定可以点击。
            logger.warning('[地域鬼王] 截图观察超时，仅留存最后一帧用于排查')
        self.save_image(wait_time=0)
        logger.info('[地域鬼王] 已请求保存奖励截图' if reward else '[地域鬼王] 已请求保存详情截图')

    def start_fight(self) -> bool:
        self._save_boss_screen()
        self.start_solo_battle(self.I_FIRE, source=self.I_BACK_RED)
        return self.run_general_battle(self.config.area_boss.general_battle)

    def battle_wait(self, random_click_swipt_enable: bool) -> bool:
        """
        等待战斗结束 ！！！
        很重要 这个函数是原先写的， 优化版本在tasks/Secret/script_task下。本着不改动原先的代码的原则，所以就不改了
        :param random_click_swipt_enable:
        :return:
        """
        # 有的时候是长战斗，需要在设置stuck检测为长战斗
        # 但是无需取消设置，因为如果有点击或者滑动的话 handle_control_check会自行取消掉
        self.device.stuck_record_add('BATTLE_STATUS_S')
        self.device.click_record_clear()
        win: bool = False
        while 1:
            self.screenshot()
            # 如果出现赢 就点击
            if self.appear(self.I_WIN, threshold=0.8) or self.appear(self.I_DE_WIN):
                logger.debug('[地域鬼王] 已识别胜利画面')
                win = True
                break

            # 如果出现失败 就点击，返回False
            if self.appear(self.I_FALSE, threshold=0.8):
                self.save_image(wait_time=0, content='❌ 战斗失败', push_flag=True)
                logger.debug('[地域鬼王] 已识别失败画面')
                win = False
                break

            # 跳过胜利动画直接见到奖励时，也只在下方复核后留一次截图。
            if self.appear(self.I_REWARD, threshold=0.6) or self.appear(self.I_REWARD_GOLD, threshold=0.8):
                win = True
                break
            if random_click_swipt_enable:
                self.random_click_swipt()

        # 再次确认战斗结果
        logger.debug('[地域鬼王] 复核战斗结果')
        while 1:
            self.screenshot()
            if win:
                # 点击赢了
                if self.ui_dialog_visible():
                    continue
                if self._click_battle_win(interval=0.5):
                    continue
                if not self.appear(self.I_WIN):
                    self._save_boss_screen(reward=True)
                    # 过场漏认一帧时，仍由原胜利流程按专用间隔处理。
                    if self.appear(self.I_WIN):
                        continue
                    break
            else:
                # 如果失败且 点击失败后
                if self.appear_then_click(self.I_FALSE, threshold=0.6):
                    continue
                if not self.appear(self.I_FALSE, threshold=0.6):
                    return False
        # 最后保证能点击 获得奖励
        if not self.ui_wait_value(self._reward_screen, stage='地域鬼王确认奖励'):
            # 有些的战斗没有下面的奖励，所以直接返回
            logger.info("[地域鬼王] 暂无奖励，退出战斗")
            return win
        logger.debug('[地域鬼王] 开始领取奖励')
        claim = self._reward_clicker((self.I_REWARD, self.I_REWARD_GOLD), interval=1.5)
        while 1:
            self.screenshot()
            if claim():
                continue
            if not self.appear(self.I_REWARD) and not self.appear(self.I_REWARD_GOLD):
                break

        return win

    def switch_to_level_60(self):
        while 1:
            self.screenshot()
            if self.appear(self.I_AB_LEVEL_60):
                break
            if self.appear(self.I_AB_LEVEL_HANDLE):
                x, y = self.I_AB_LEVEL_HANDLE.front_center()
                self.S_AB_LEVEL_RIGHT.roi_front = (x, y, 10, 10)
                self.swipe(self.S_AB_LEVEL_RIGHT)

    def get_difficulty(self) -> bool:
        """
        @return:    True           极地鬼
                    False           普通地鬼
        @rtype: bool
        """
        self.screenshot()
        return self.appear(self.I_AB_DIFFICULTY_JI)

    def switch_difficulty(self, ultra: bool = True):
        """
            切换普通地鬼/极地鬼
        @param ultra:  是否切换到极地鬼
                    True        切换到极地鬼
                    False       切换到普通地鬼
        @type ultra:
        """
        _from = self.I_AB_DIFFICULTY_NORMAL if ultra else self.I_AB_DIFFICULTY_JI
        _to = self.I_AB_DIFFICULTY_JI if ultra else self.I_AB_DIFFICULTY_NORMAL
        self.ui_select(_from, _to, stage='切换地域鬼王难度')

    def switch_to_floor_1(self):
        """
            更改层数为一层
        """
        # _Floor = ["壹星", "贰星", "叁星", "肆星", "伍星", "陆星", "柒星", "捌星", "玖星", "拾星"]
        # 打开选择列表
        self.ui_click(self.C_AB_JI_FLOOR_SELECTED, self.I_AB_JI_FLOOR_LIST_CHECK, interval=3)
        while 1:
            self.screenshot()
            if self.appear(self.I_AB_JI_FLOOR_ONE):
                self.click(self.I_AB_JI_FLOOR_ONE)
                logger.info("[地域鬼王] 选择层数 1")
                break
            self.swipe(self.S_AB_FLOOR_DOWN, interval=1)
            # 等待滑动动画
            self.wait_until_appear(self.I_AB_JI_FLOOR_ONE, False, 1)

    def switch_to_floor_10(self):
        """
            更改层数为十层
        """
        # 打开选择列表
        self.ui_click(self.C_AB_JI_FLOOR_SELECTED, self.I_AB_JI_FLOOR_LIST_CHECK, interval=3)
        while 1:
            self.screenshot()
            if self.appear(self.I_AB_JI_FLOOR_TEN):
                self.click(self.I_AB_JI_FLOOR_TEN)
                logger.info("[地域鬼王] 选择层数 10")
                break
            self.wait_until_appear(self.I_AB_JI_FLOOR_TEN, False, 1)

    def fight_reward_boss(self) -> bool:
        slots = (
            (self.C_AB_BOSS_REWARD_PHOTO_1, self.S_AB_FILTER_DOWN),
            (self.C_AB_BOSS_REWARD_PHOTO_2, self.S_AB_FILTER_DOWN),
            (self.C_AB_BOSS_REWARD_PHOTO_3, self.S_AB_FILTER_DOWN),
            (self.C_AB_BOSS_REWARD_PHOTO_MINUS_2, self.S_AB_FILTER_UP),
            (self.C_AB_BOSS_REWARD_PHOTO_MINUS_1, self.S_AB_FILTER_UP),
        )
        best_slot = None
        best_count = 0
        for photo, scroll in slots:
            if not self._open_reward_boss(photo, scroll):
                continue
            if self.wait_until_appear(self.I_AB_GROUP_RANK_NONE, wait_time=3):
                count = self.O_AB_NUM_OF_CHALLENGE.ocr_digit(self.device.image)
                logger.info(f'悬赏鬼王 {photo.name} 挑战数: {count}')
                if count >= 20_000:
                    return self._fight_open_boss(ultra=True)
                if count > best_count:
                    best_slot = (photo, scroll)
                    best_count = count
            self.ui_click_until_disappear(self.I_BACK_RED)

        if best_slot is None or not self._open_reward_boss(*best_slot):
            return False
        # 列表重新打开后复核详情，避免列表位置变化时误打低挑战数目标。
        count = self.O_AB_NUM_OF_CHALLENGE.ocr_digit(self.device.image)
        if count < best_count:
            logger.warning(f'悬赏鬼王挑战数复核失败，筛选时 {best_count}，重新打开后 {count}')
            self.ui_click_until_disappear(self.I_BACK_RED)
            return False
        logger.info(f'挑战悬赏鬼王 {best_slot[0].name}，挑战数 {count}')
        return self._fight_open_boss(ultra=True)

    def _open_reward_boss(self, photo, scroll) -> bool:
        self.switch_to_reward()
        # 从固定的列表端点定位，扫描与回选使用相同的滚动方向。
        for _ in range(3):
            self.swipe(scroll)
        time.sleep(1)
        return self.open_boss_detail(photo, 3)

    def open_boss_detail(self, battle: RuleImage, try_num: int = 3) -> bool:
        """
            打开鬼王详情界面
        @param battle:
        @type battle:
        @param try_num: 重试次数
        @type try_num:
        @return:    True        打开成功
                    False       打开失败
        @rtype:
        """
        try_num = 3 if try_num <= 0 else try_num

        while try_num > 0:
            self.click(battle, interval=3)
            if self.wait_until_appear(self.I_BACK_RED, wait_time=3):
                # 打开鬼王详情界面失败,直接返回
                return True
            try_num -= 1
        return False

    def open_filter(self):
        return self.ui_transition(self.I_FILTER, self.I_AB_FILTER_OPENED, stage='打开地域鬼王筛选')

    def _select_filter(self, button, title):
        self.ui_transition(self.I_FILTER, [title, self.I_AB_FILTER_OPENED], stage='定位地域鬼王分类')
        if not self.appear(title):
            self.ui_select(button, title, guard=lambda: self.appear(self.I_AB_FILTER_OPENED),
                           stage='切换地域鬼王分类')

    def switch_to_collect(self):
        self._select_filter(self.C_AB_COLLECTION_BTN, self.I_AB_FILTER_TITLE_COLLECTION)

    def switch_to_famous(self):
        self._select_filter(self.I_AB_FAMOUS, self.I_AB_FILTER_TITLE_FAMOUS)

    def switch_to_reward(self):
        self._select_filter(self.C_AB_REWARD_BTN, self.I_AB_FILTER_TITLE_REWARD)


if __name__ == '__main__':
    from module.config.config import Config
    from module.device.device import Device

    c = Config('switch')
    d = Device(c)
    t = ScriptTask(c, d)
    # time.sleep(3)
    # t.switchFloor2One()
    # t.switch2Level60()
    t.run()
