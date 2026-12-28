# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
from time import sleep

import re
from cached_property import cached_property
from datetime import datetime
from module.atom.image import RuleImage
from module.base.click_policy import NAVIGATION, SUBMIT
from module.base.timer import Timer
from module.base.ui_transition import StableObservation
from module.exception import GameStuckError, TaskEnd
from module.logger import logger, runtime_log
from tasks.Component.GeneralInvite.general_invite import GeneralInvite
from tasks.GameUi.courtyard_actions import CourtyardRecovery, submit_panel_entry
from tasks.GameUi.page import page_main, page_exploration
from tasks.Secret.script_task import ScriptTask as SecretScriptTask
from tasks.WantedQuests.assets import WantedQuestsAssets
from tasks.WantedQuests.config import CooperationType, CooperationSelectMask
from typing import List

""" 悬赏封印 """


class ScriptTask(SecretScriptTask, GeneralInvite, WantedQuestsAssets):
    # 定义检查次数
    play_count = 0
    secret_layer = {"柒", "捌", "玖", "拾", "番外", "七", "八", "九", "十", "7", "8", "9", "10"}

    def run(self):

        con = self.config.wanted_quests

        switch_souled = False
        while 1:
            if not self.pre_work():
                # 无法完成预处理 很有可能你已经完成了悬赏任务
                logger.warning('你可能已完成悬赏任务')
                self.next_run()
                raise TaskEnd

            if not switch_souled:
                if con.switch_soul.enable:
                    self.run_switch_soul(con.switch_soul.switch_group_team)
                if con.switch_soul.enable_switch_by_name:
                    self.run_switch_soul_by_name(con.switch_soul.group_name, con.switch_soul.team_name)
                switch_souled = True

            # 执行悬赏
            self.play_run()
            self.next_run()
            raise TaskEnd

    def play_run(self):
        self.ui_goto_page(page_exploration)
        number_challenge = self._wanted_challenge_tickets()
        wq_timer = Timer(3)
        wq_timer.start()
        self.limit_count = 20
        while 1:
            self.screenshot()

            if self.appear(self.I_WQ_BOX):
                logger.info("检测到奖励宝箱，尝试领取")
                self.ui_get_reward(self.I_WQ_BOX)
                wq_timer.reset()
                continue

            if self.current_count >= self.limit_count:
                logger.warning(f'战斗次数超标（{self.current_count}次），强制退出')
                self.push_notify(content=f'战斗次数超标（{self.current_count}次），强制退出')
                break

            target_found = False
            wq_instances = [
                (self.O_WQ_TEXT_1, self.O_WQ_NUM_1),
                (self.O_WQ_TEXT_2, self.O_WQ_NUM_2),
                (self.O_WQ_TEXT_3, self.O_WQ_NUM_3)
            ]
            for text_obj, num_obj in wq_instances:
                detected_str = text_obj.detect_text(self.device.image)
                if "印" in detected_str:
                    current, remaining, total = num_obj.ocr(self.device.image)
                    valid = total > 0 and 0 <= current <= total and remaining == total - current
                    if valid and remaining == 0:
                        continue
                    if not valid:
                        logger.warning('悬赏侧栏进度无法确认，打开详情复核')
                    # 侧栏 0/6 可能被识别为 076；无效结果不能代表任务已完成。
                    # execute_mission 始终从详情重读实际数量，不猜测侧栏数字。
                    result = self.execute_mission(text_obj, remaining if valid else 0, number_challenge)
                    self.ui_goto_page(page_exploration)
                    if result is False:
                        # 详情明确已完成时继续检查其余条目，不重复重置无任务计时。
                        continue
                    wq_timer.reset()
                    target_found = True
                    # 战斗或取消追踪会使左列任务上移，重新从第一项识别。
                    break

            if target_found:
                continue

            # if self.appear(self.I_WQ_CHECK_TASK):
            #     logger.info('悬赏发现残留任务，尝试处理')
            #     # self.save_image(task_name='悬赏发现残留任务', wait_time=0, image_type='png')
            #     x, y, w, h = self.I_WQ_CHECK_TASK.roi_front
            #     self.I_WQ_CHECK_TASK_CLICK.roi_front = (x - 70, y, w + 30, h)
            #     logger.info(f'调整点击区域至: {self.I_WQ_CHECK_TASK_CLICK.roi_front}')
            #     self.execute_mission(self.I_WQ_CHECK_TASK_CLICK, 1, number_challenge, flag=True)
            #     # self.save_image(task_name='悬赏发现残留任务,战斗结束', wait_time=0, image_type='png')
            #     wq_timer.reset()
            #     continue

            if wq_timer.reached():
                logger.info('[悬赏] 无未完成目标，结束任务')
                # self.save_image(task_name='无未完成悬赏', wait_time=0, image_type='png')
                break

    def next_run(self):
        self.config.task_delay(task='WantedQuests', start_time=datetime.now(), success=True)

    def pre_work(self):
        """
        前置工作，
        :return:
        """
        self.play_count += 1
        if self.play_count >= 3:
            raise GameStuckError('悬赏准备重复失败，不能确认本轮已完成')
        entry = None
        self.screenshot()
        if not self.appear(self.I_WQ_PANEL):
            if not self.ui_goto_page(page_main):
                raise GameStuckError('悬赏准备未能返回庭院')
            entry = self.ui_step('进入悬赏封印', NAVIGATION)
        done_timer = Timer(5)
        prepare_timer = Timer(30).start()
        if entry is not None:
            recovery = CourtyardRecovery(entry, prepare_timer)
        empty_panel_timer = None
        while 1:
            if entry is not None:
                entry.frame()
            else:
                self.screenshot()
            if prepare_timer.reached():
                raise GameStuckError('悬赏面板追踪准备超时')
            if self.appear(self.I_WQ_PANEL):
                if self.ui_dialog_visible() or self.appear(self.I_UI_REWARD):
                    empty_panel_timer = None
                    continue
                if entry is not None:
                    entry.finish()
                    entry = None
                trace_visible = self.appear(self.I_TRACE_ENABLE)
                exploration_visible = self.appear(self.I_WQ_GOTO_EXPLORATION)
                if not trace_visible and not exploration_visible:
                    # The title can appear before the buttons finish loading.
                    # Require fresh frames with a continuously stable empty panel.
                    if empty_panel_timer is None:
                        empty_panel_timer = Timer(1).start()
                    elif empty_panel_timer.reached():
                        logger.info('悬赏面板稳定确认无一键追踪及前往探索按钮，本次悬赏已完成')
                        return False
                    sleep(0.1)
                    continue
                empty_panel_timer = None
                if self.appear(self.I_TARCE_DISENABLE) and exploration_visible:
                    break
                self.appear_then_click(self.I_TRACE_ENABLE, interval=3)
                continue
            empty_panel_timer = None
            if self.appear(self.I_BACK_RED):
                if not done_timer.started():
                    done_timer.start()
            if done_timer.started() and done_timer.reached():
                raise GameStuckError('悬赏面板标题未确认，不能判定本轮已完成')
            if entry is not None:
                submit_panel_entry(self, recovery, 'wanted')
        # 已追踪所有任务
        runtime_log.changed('wanted.tracked', '[悬赏] 所有目标已追踪')

        # 存在协作任务则邀请
        self.screenshot()
        if any(self.appear(button) for button in self.cooperation_buttons):
            if self.config.wanted_quests.wanted_quests_config.invite_friend_name:
                self.all_cooperation_invite(self.config.wanted_quests.wanted_quests_config.invite_friend_name)
            else:
                self.invite_five()
        self._goto_wanted_exploration()
        return True

    def _goto_wanted_exploration(self):
        """从追踪后的面板直达探索，确认实际页面后才更新导航状态。"""
        timer = Timer(15).start()
        while 1:
            self.screenshot()
            panel_visible = self.appear(self.I_WQ_PANEL)
            if not panel_visible and self.appear(page_exploration.check_button):
                self.ui_current = page_exploration
                return
            if timer.reached():
                raise GameStuckError('悬赏前往探索后未确认探索页面')
            if panel_visible and self.appear(self.I_TARCE_DISENABLE):
                self.appear_then_click(self.I_WQ_GOTO_EXPLORATION, interval=1)

    def _wanted_challenge_tickets(self):
        # 左侧独立数字为式神挑战券；右侧当前数/容量是突破券。
        return self.O_WQ_NUMBER.ocr(self.device.image)

    @staticmethod
    def _wanted_monster_name(title):
        text = re.sub(r'\s+', '', title)
        match = re.fullmatch(r'(?:悬赏目标[:：]击败\d+个|自己击败)(.+)', text)
        return match.group(1) if match else None

    def _wanted_blacklist(self):
        value = self.config.wanted_quests.wanted_quests_config.unwanted_boss_names
        return {re.sub(r'\s+', '', name) for name in re.split(r'[,，、;；\r\n]+', value)
                if name.strip()}

    def _wanted_detail_visible(self):
        return self.appear(self.I_WQ_DETAIL) or self.appear(self.I_WQ_DETAIL_COOPERATION)

    def _open_wanted_detail(self, ocr, flag=False):
        timer = Timer(10).start()
        visible_timer = Timer(1)
        clicks = 0
        while 1:
            self.screenshot()
            if timer.reached():
                raise GameStuckError('悬赏妖怪进攻详情未打开或未稳定')
            if self._wanted_detail_visible():
                # 标题会在详情淡入时提前出现，背景数字此时仍可能透出。
                if visible_timer.start().reached():
                    return True
                continue
            visible_timer.clear()
            if flag and not self.appear(self.I_WQ_CHECK_TASK):
                return False
            if clicks < 5 and self.click(ocr, interval=1):
                clicks += 1

    def _read_wanted_detail_remaining(self):
        timer = Timer(3).start()
        while True:
            current, remaining, total = self.O_WQ_DETAIL_PROGRESS.ocr(self.device.image)
            if timer.reached():
                break
            if total > 0 and 0 <= current <= total and remaining == total - current:
                return remaining
            self.screenshot()
            if timer.reached() or not self._wanted_detail_visible():
                break
        raise GameStuckError('悬赏目标进度识别失败')

    def _close_wanted_detail(self, cancel_tracking=False):
        timer = Timer(10).start()
        cancelled = False
        while 1:
            self.screenshot()
            detail = self._wanted_detail_visible()
            if not detail and self.appear(page_exploration.check_button):
                if cancel_tracking and not cancelled:
                    raise GameStuckError('悬赏详情已关闭，但未确认取消追踪')
                self.ui_current = page_exploration
                return
            if timer.reached():
                raise GameStuckError('悬赏取消追踪或关闭详情未确认')
            if not detail:
                continue
            if cancel_tracking:
                cancel_visible = self.appear(self.I_WQ_DETAIL_CANCEL_TRACK)
                # 必须看到正向的“追踪”按钮；过渡帧或漏识别不视为取消成功。
                if not cancel_visible and self.appear(self.I_WQ_DETAIL_TRACK):
                    cancelled = True
                else:
                    if cancel_visible and not cancelled:
                        self.appear_then_click(self.I_WQ_DETAIL_CANCEL_TRACK, interval=1)
                    continue
            self.appear_then_click(self.I_WQ_DETAIL_CLOSE, interval=1)

    def _select_wanted_route(self, remaining, tickets, excluded=()):
        unreadable = False
        visible = False
        for slot in range(1, 5):
            goto = getattr(self, f'I_GOTO_{slot}')
            if goto.name in excluded:
                continue
            if not self.appear(goto):
                continue
            visible = True
            kind = re.sub(r'\s+', '', getattr(self, f'O_WQ_TYPE_{slot}').ocr(self.device.image))
            # 类型 ROI 覆盖宽度不同的标签，可能带有后面的少量关卡文字。
            if kind.startswith('式神'):
                if tickets < 10:
                    continue
                battle = 'CHALLENGE'
            elif kind.startswith('秘闻'):
                battle = 'SECRET'
            elif kind.startswith('探索'):
                # 探索流程尚未接入，继续查找可用的秘闻路线。
                continue
            else:
                unreadable = True
                continue
            info = re.sub(r'\s+', '', getattr(self, f'O_WQ_INFO_{slot}').ocr(self.device.image))
            info = info.replace('（', '(').replace('）', ')').replace('：', ':')
            count = re.search(r'数量:(\d+)\)', info)
            if not count or int(count.group(1)) <= 0:
                unreadable = True
                continue
            if battle == 'SECRET' and self.config.wanted_quests.wanted_quests_config.enable_secret_layer_h:
                layer = re.search(r'[·•.]([^·•.()]+)\(数量:', info)
                if not layer:
                    unreadable = True
                    continue
                if layer.group(1) in self.secret_layer:
                    logger.info(f'[{info}] 高层秘闻跳过')
                    continue
            per_battle = int(count.group(1))
            battles = min((remaining + per_battle - 1) // per_battle, 5)
            return battle, battles, goto
        if unreadable or (not visible and not excluded):
            raise GameStuckError('悬赏关卡类型或怪物数量识别失败')
        return None

    def execute_mission(self, ocr, num_want: int, num_challenge: int, flag=False):
        # 保留旧调用参数；数量与挑战券以已打开详情页的新截图为准。
        logger.hr('开始悬赏任务')
        if not self._open_wanted_detail(ocr, flag):
            return
        blacklist = self._wanted_blacklist()
        if blacklist:
            target = self._wanted_monster_name(self.O_WQ_DETAIL_TARGET.ocr(self.device.image))
            if not target:
                raise GameStuckError('悬赏目标名称无法确认，未执行战斗或取消追踪')
            if target in blacklist:
                logger.info(f'跳过悬赏妖怪：{target}')
                self._close_wanted_detail(cancel_tracking=True)
                return
        remaining = self._read_wanted_detail_remaining()
        if remaining == 0:
            self._close_wanted_detail()
            return False
        excluded = set()
        while True:
            route = self._select_wanted_route(remaining, self._wanted_challenge_tickets(), excluded)
            if route is None:
                if excluded:
                    raise GameStuckError('悬赏可用路线均未能进入，保留追踪等待重试')
                logger.warning('没有可挑战的悬赏，取消本项追踪')
                self._close_wanted_detail(cancel_tracking=True)
                return
            battle, num, goto = route
            logger.info(f'悬赏选择 {battle} 路线 {goto.name}，计划 {num} 次')
            result = self.challenge(goto, num) if battle == 'CHALLENGE' else self.secret(goto, num)
            if result is not False:
                return
            excluded.add(goto.name)
            logger.warning(f'悬赏路线 {goto.name} 未进入，尝试其他路线')

    def _enter_wanted_route(self, goto, fire):
        """点击不延长入口总超时；仍在详情才允许切换另一条路线。"""
        timer = Timer(15).start()
        while True:
            self.screenshot()
            detail = self._wanted_detail_visible()
            if not detail and self.appear(fire):
                return True
            if timer.reached():
                if detail:
                    return False
                raise GameStuckError('悬赏已离开详情但未确认战斗入口')
            if detail:
                self.appear_then_click(goto, interval=2)

    def challenge(self, goto, num):
        if not self._enter_wanted_route(goto, self.I_WQC_FIRE):
            return False
        self.start_solo_battle(self.I_WQC_FIRE)
        self.run_general_battle()

    def secret(self, goto, num=1):
        if not self._enter_wanted_route(goto, self.I_WQSE_FIRE):
            return False
        for i in range(num):
            if self.current_count >= self.limit_count:
                return
            if not self.wait_until_appear(self.I_WQSE_FIRE, wait_time=15):
                raise GameStuckError('悬赏秘闻挑战入口未出现')
            # 秘闻在开战前可能插入对话。挑战只提交一次，对话保留专用点击位置和间隔。
            step = self.ui_step('悬赏秘闻准备或对话', SUBMIT, timeout=30)
            entered = StableObservation()
            while True:
                now = step.frame()
                if self.ui_dialog_visible():
                    entered.reset()
                    continue
                if self.appear(self.I_WQSE_FIRE):
                    entered.reset()
                    step.submit(self.I_WQSE_FIRE)
                    continue
                if not step.attempts:
                    continue
                if self.appear(self.I_BACK_RED, threshold=0.7):
                    entered.reset()
                    step.check()
                    self.click(self.C_SECRET_CHAT, interval=0.8)
                    continue
                if (not self.appear(self.I_CHECK_SECRET_ZONES)
                        and (self.is_in_prepare(False) or self.is_in_battle(False) or self.appear(self.I_SE_BATTLE_WIN))):
                    if entered.matches(now, 0.25, '秘闻战斗'):
                        step.check()
                        step.finish()
                        break
                else:
                    entered.reset()
            success = self.run_general_battle()
            # 战斗结束对话
            end_timer = Timer(30).start()
            while 1:
                self.screenshot()
                if self.appear(self.I_WQSE_FIRE):
                    break
                if self.appear(self.I_CHECK_SECRET_ZONES):
                    break
                if self.appear(self.I_SE_ENTER):
                    break
                if end_timer.reached():
                    raise GameStuckError('悬赏秘闻战后对话未结束')
                if self.click(self.C_SECRET_CHAT, interval=1):
                    continue
        logger.info('秘闻任务完成')

    def invite_random(self, add_button: RuleImage):
        if not self._cooperation_allowed(add_button):
            return False
        if not self._open_cooperation_invite(add_button):
            return False
        return self._invite_random_rows()

    def _friend_panel(self):
        return self.appear(self.I_WQ_INVITE_ENSURE)

    def _friend_columns(self):
        return self.O_WQ_INVITE_COLUMN_1, self.O_WQ_INVITE_COLUMN_2

    def _friend_mark(self):
        return self.I_WQ_INVITE_SELECTED

    def _cancel_cooperation(self):
        self.ui_transition(self.I_CANCEL, lambda: not self._friend_panel() and self.appear(self.I_WQ_PANEL),
                           guard=self._friend_panel, policy=SUBMIT, block_dialog=False, stage='取消悬赏邀请')
        return False

    def _invite_random_rows(self):
        # 仍按本任务规定的五个区域依次选人，不能跨过遮挡或弹窗继续点旧坐标。
        def ready():
            return self._friend_panel() and not self.ui_dialog_visible()

        for slot in range(1, 6):
            self.ui_tap_once(getattr(self, f'I_WQ_FRIEND_{slot}'), guard=ready, stage=f'悬赏好友位置{slot}')
        if not self.wait_until_appear(self.I_WQ_INVITE_SELECTED, wait_time=3):
            logger.info('[悬赏] 未选择协作好友，跳过邀请')
            return self._cancel_cooperation()
        return self.ui_transition(self.I_WQ_INVITE_ENSURE, lambda: not self._friend_panel(),
                                  guard=lambda: self.appear(self.I_WQ_INVITE_SELECTED),
                                  policy=SUBMIT, require_input=True, stage='发送悬赏邀请')

    def invite_five(self):
        """
        邀请好友，默认点五个
        :return:
        """

        logger.hr('按协作类型邀请好友')
        for button in self.cooperation_buttons:
            self.invite_random(button)

    @property
    def cooperation_buttons(self):
        return tuple(getattr(self, f'I_WQ_INVITE_{slot}') for slot in range(1, 5))

    def _cooperation_click(self, button):
        for slot, candidate in enumerate(self.cooperation_buttons, 1):
            if candidate is button:
                return getattr(self, f'C_WQ_INVITE_{slot}')
        raise ValueError('不是当前悬赏面板的邀请按钮')

    def _open_cooperation_invite(self, button):
        """逐帧复核协作类型，只在对应红色加号内部点击，不延长总超时。"""
        timer = Timer(10).start()
        while 1:
            self.screenshot()
            if self.appear(self.I_WQ_INVITE_ENSURE):
                return True
            if timer.reached():
                raise GameStuckError('悬赏邀请好友表单未打开')
            # 弹窗打开的过渡帧可能暂时识别不到两侧界面，继续等待，
            # 不能把入口被遮挡当作协作被取消而交给探索流程。
            if not self.appear(self.I_WQ_PANEL) or not self.appear(button):
                continue
            # 弹窗、入口及奖励必须用同一帧判断；内部再次截图会在
            # 弹窗恰好打开时把底层入口消失误判为不允许邀请。
            if not self._cooperation_allowed(button, refresh=False):
                return False
            self.click(self._cooperation_click(button), interval=2.5)

    def all_cooperation_invite(self, name: str):
        """
            所有的协作任务依次邀请
        @param name: 被邀请的朋友名
        @return:

        """
        ret = self.get_cooperation_info()
        if len(ret) == 0:
            logger.info("未找到协作")
            return False
        typeMask = CooperationSelectMask[self.config.wanted_quests.wanted_quests_config.cooperation_type.value]
        for item in ret:
            # 该任务是需要邀请的任务类型
            if not (item['type'] & typeMask):
                logger.info("协作类型 %s 但需要类型 %s ,跳过", item['type'], typeMask)
                continue
            '''
               尝试5次 如果邀请失败 等待20s 重新尝试
               阴阳师BUG: 好友明明在线 但邀请界面找不到该好友(好友未接受任何协作任务的情况下)
           '''
            index = 0
            while index < 5:
                # 好友接受后列表可能变化，每次尝试都重新核对当前位置的奖励。
                if not self._cooperation_allowed(item['inviteBtn']):
                    break
                if self.cooperation_invite(item['inviteBtn'], name):
                    item['inviteResult'] = True
                    break
                index += 1
                if index < 5:
                    logger.info("%s 未找到,等待20秒,剩余 %d 次邀请", name, 5 - index)
                    sleep(20)
        return ret

    def _cooperation_allowed(self, btn: RuleImage, *, refresh=True) -> bool:
        """两种邀请方式共用筛选；使用新截图，不沿用上次邀请前的位置。"""
        mask = CooperationSelectMask[self.config.wanted_quests.wanted_quests_config.cooperation_type.value]
        if mask == CooperationSelectMask.NoInvite:
            return False
        for item in self.get_cooperation_info(refresh=refresh):
            if item['inviteBtn'] is btn:
                return bool(item['type'] & mask)
        # 无法识别奖励类型时不自动邀请。
        return False

    def cooperation_invite(self, btn: RuleImage, name: str):
        """
            单个协作任务邀请
        @param btn:
        @param name:
        @return:
        """
        if not self._open_cooperation_invite(btn):
            return False

        # 两栏只选一个完整匹配的名字。切换跨区后仍给名单预留原有刷新时间。
        if not self.detect_select(name):
            self.ui_tap_once(self.I_WQ_INVITE_DIFF_SVR, stage='悬赏邀请切换跨区',
                             guard=lambda: self._friend_panel() and not self.ui_dialog_visible()
                             and not self.appear(self.I_WQ_INVITE_SELECTED))
            sleep(2)
            if not self.detect_select(name):
                return self._cancel_cooperation()
        return self._finish_friend_selection(name, True, button=self.I_WQ_INVITE_ENSURE)

    def get_cooperation_info(self, *, refresh=True) -> List:
        """
            获取协作任务详情
        @return: 协作任务类型与邀请按钮
        """
        if refresh:
            self.screenshot()
        retList = []
        if not self.appear(self.I_WQ_PANEL):
            return retList
        for index, btn in enumerate(self.cooperation_buttons):
            if not self.appear(btn):
                continue
            if self.appear(self.__getattribute__("I_WQ_COOPERATION_TYPE_JADE_" + str(index + 1))):
                retList.append({'type': CooperationType.Jade, 'inviteBtn': btn})
                continue
            if self.appear(self.__getattribute__("I_WQ_COOPERATION_TYPE_DOG_FOOD_" + str(index + 1))):
                retList.append({'type': CooperationType.Food, 'inviteBtn': btn})
                continue
            if self.appear(self.__getattribute__("I_WQ_COOPERATION_TYPE_CAT_FOOD_" + str(index + 1))):
                retList.append({'type': CooperationType.Food, 'inviteBtn': btn})
                continue
            if self.appear(self.__getattribute__("I_WQ_COOPERATION_TYPE_SUSHI_" + str(index + 1))):
                retList.append({'type': CooperationType.Sushi, 'inviteBtn': btn})
                continue
            # NOTE 因为食物协作里面也有金币奖励 ,所以判断金币协作放在最后面
            if self.appear(self.__getattribute__("I_WQ_COOPERATION_TYPE_GOLD_" + str(index + 1))):
                retList.append({'type': CooperationType.Gold, 'inviteBtn': btn})
                continue

        return retList


if __name__ == '__main__':
    from module.config.config import Config

    c = Config('16448-切换')
    t = ScriptTask(c)
    t.screenshot()

    # t.play_run()
    t.run()
