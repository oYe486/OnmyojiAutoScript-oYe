# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey

from time import monotonic, sleep

import random
from datetime import datetime, timedelta
from module.atom.animate import RuleAnimate
from module.atom.click import RuleClick
from module.atom.gif import RuleGif
from module.atom.image import RuleImage, RuleImageGroup
from module.atom.list import RuleList
from module.atom.long_click import RuleLongClick
from module.atom.ocr import RuleOcr
from module.atom.swipe import RuleSwipe
from module.base.click_policy import AFTER_CLOSE, NAVIGATION, SELECT, SUBMIT, keep_original_clicks
from module.base.timer import Timer
from module.base.ui_transition import StableObservation, UITransition
from module.config.config import Config
from module.config.utils import convert_to_underscore
from module.device.device import Device
from module.exception import ScriptError, GameStuckError
from module.logger import logger
from module.ocr.base_ocr import OcrMode
from tasks.Component.Costume.costume_base import CostumeBase
from tasks.Component.config_base import Time
from tasks.Component.config_switch_week import Week
from tasks.GlobalGame.assets import GlobalGameAssets
from tasks.GlobalGame.config_emergency import FriendInvitation
from typing import Union


class BaseTaskParent(GlobalGameAssets, CostumeBase):
    config: Config = None
    device: Device = None

    limit_time: timedelta = None  # 限制运行的时间，是软时间，不是硬时间
    limit_count: int = None  # 限制运行的次数
    current_count: int = None  # 当前运行的次数

    def __init__(self, config: Config, device: Device = None) -> None:
        """
        :rtype: object
        """
        self.config = config
        # The open-core scheduler and screenshot benchmark supply their existing
        # device. Do not create a second device through upstream-only managers.
        self.device = device

        self.interval_timer = {}  # 这个是用来记录每个匹配的运行间隔的，用于控制运行频率
        self.start_time = datetime.now()  # 启动的时间
        self.check_costume(self.config.global_game.costume_config)
        # 战斗次数相关
        self.current_count = 0  # 战斗次数

    @property
    def device_status(self) -> bool:
        return self.device is not None

    @property
    def manual_execution(self) -> bool:
        from module.config.manual import MANUAL
        parts = type(self).__module__.split('.')
        command = parts[1] if len(parts) > 2 and parts[0] == 'tasks' else getattr(
            getattr(self.config, 'task', None), 'command', '')
        key = convert_to_underscore(command)
        model = getattr(getattr(self.config, 'model', self.config), key, None)
        return getattr(getattr(model, 'scheduler', None), 'execution_mode', None) == MANUAL

    def immediate_checkpoint(self):
        """仅由已处理完奖励、可清理退出并恢复现场的任务显式调用。"""
        callback = self.config.__dict__.get('immediate_checkpoint')
        return bool(callback(self)) if callable(callback) else False

    def idle_checkpoint(self, *, completed: int = 0, goal_complete: bool = False):
        """奖励全部处理后由任务显式调用；completed 是本次增量，不能传累计值。

        个性化任务须注册目标限制适配器并实现 idle_return_to_main，负责离队、
        关闭本任务加成等清理。未接入时此接口不改变定时任务行为。
        """
        execution = self.config.__dict__.get('idle_execution')
        if execution is not None:
            return execution.checkpoint(self, completed=completed, goal_complete=goal_complete)
        return False

    def idle_return_to_main(self):
        """具体任务需覆盖：清理本任务状态，并确认返回庭院；失败应抛出异常。"""
        raise ScriptError('闲时任务尚未实现安全退出及返回庭院')

    def idle_remaining_limits(self):
        """返回剩余 (次数, 秒数)；None 表示该项无限制，非闲时执行返回 None。

        适配任务可据此设置本片段的局部限制；不要覆盖用户原始目标配置。
        """
        from module.config.idle import limits_for
        execution = self.config.__dict__.get('idle_execution')
        if execution is None:
            return None
        count, seconds = limits_for(execution.key, getattr(self.config.model, execution.key))
        state = execution.progress
        return (max(0, count - state['count']) if count else None,
                max(0, seconds - state['seconds']) if seconds else None)

    def _burst(self) -> bool:
        """
        游戏界面突发异常检测
        :return: 没有出现返回False, 其他True
        """
        appear_invitation = self.appear(self.I_G_ACCEPT) or self.appear(self.I_G_REJECT)
        if not appear_invitation:
            return False
        logger.info('检测到悬赏邀请')
        invite_type = self.config.wanted_quests.emergency.friend_invitation
        match invite_type:
            case FriendInvitation.ACCEPT:
                # logger.info(f"接受全部邀请")
                click_button = self.I_G_ACCEPT
            case FriendInvitation.REJECT:
                # logger.info(f"拒绝全部邀请")
                click_button = self.I_G_REJECT
            case FriendInvitation.IGNORE:
                # logger.info(f"忽略全部邀请")
                click_button = self.I_G_IGNORE
            case FriendInvitation.ONLY_JADE:
                # logger.info(f"仅接受勾玉邀请")
                if self.appear(self.I_G_JADE):
                    click_button = self.I_G_ACCEPT
                else:
                    click_button = self.I_G_IGNORE
            case FriendInvitation.JADE_SUSHI_FOOD:
                # logger.info(f"接受勾协/体协/粮协邀请")
                if self.appear(self.I_G_JADE) or self.appear(self.I_G_CAT_FOOD) or self.appear(self.I_G_DOG_FOOD) or self.appear(self.I_G_SUSHI):
                    click_button = self.I_G_ACCEPT
                else:
                    click_button = self.I_G_IGNORE
            case _:
                raise ScriptError(f'未知的好友邀请类型: {invite_type}')
        if not click_button:
            raise ScriptError(f'未知的点击按钮类型: {invite_type}')
        # 点击会清空设备的识别记录，保存长战斗等等待标记。
        # 计时器仍由设备正常检查和重置，不关闭邀请处理期间的卡死检测。
        detect_record = self.device.detect_record.copy()
        timer = Timer(10).start()
        clicked = False
        try:
            while 1:
                self.device.screenshot()
                selected_visible = self.appear(target=click_button)
                if not selected_visible and not (self.appear(self.I_G_ACCEPT) or self.appear(self.I_G_REJECT)):
                    break
                if timer.reached():
                    raise GameStuckError('悬赏邀请未能按配置处理或关闭')
                if self.appear_then_click(click_button, interval=0.8):
                    clicked = True
                    continue
        finally:
            self.device.detect_record.update(detect_record)
        # 独立排队，当前任务（包括让位后待恢复的任务）结束后才执行。
        if not clicked:
            return False
        if click_button == self.I_G_ACCEPT:
            logger.info('[悬赏] 已接受邀请并确认弹窗关闭')
            self.config.cooperation_store.request('wanted_quests')
            logger.info('[协作] 悬赏已排队，等待当前任务结束后执行')
            if 17 == datetime.now().hour:
                self.push_notify("已接到悬赏邀请,记得去做呢", "接到悬赏")
        else:
            logger.info('已拒绝悬赏邀请' if click_button == self.I_G_REJECT else '已忽略悬赏邀请')
        return True

    def screenshot(self):
        """
        截图 引入中间函数的目的是 为了解决如协作的这类突发的事件
        :return:
        """
        # ⚡ 检查配置重载信号（任务执行中实时响应）
        if self.config.config_reload_event is not None and self.config.config_reload_event.is_set():
            self.config.config_reload_event.clear()
            logger.info("⚡ 任务执行中检测到配置重载信号")
            # ⚡ 清除调度器更新时间，强制下次update_scheduler()重新加载
            self.config.reload()
        
        self.device.screenshot()
        guard = getattr(self.device, 'activity_guard', None)
        if guard is not None and guard.pending and self._settlement_markers():
            if self.runtime_checkpoint():
                # Do not return the frame captured before the rest to any task.
                self.device.screenshot()
        # 判断勾协
        self._burst()

        return self.device.image

    def runtime_checkpoint(self) -> bool:
        """仅在已确认的非战斗安全页面调用；休息后调用方必须重新截图和判断。"""
        guard = getattr(self.device, 'activity_guard', None)
        if guard is None:
            return False
        from time import monotonic
        before = monotonic()
        waited = guard.checkpoint()
        execution = self.config.__dict__.get('idle_execution')
        if waited and execution is not None:
            execution.exclude_wait(monotonic() - before)
        if waited:
            # 长暂停结束后重新开始正常卡死计时，不关闭检测。
            self.device.stuck_record_clear()
            self.device.click_record_clear()
            self.device.invalidate_image_batch_cache()
        return waited

    def maybe_screenshot(self, soft_skip: bool = False):
        """
        可能截图
        :param soft_skip: True跳过截图(但保证设备一定有图才跳过,否则依然截图)
        :return:
        """
        if not soft_skip or not self.exist_image():
            return self.screenshot()
        return self.device.image

    def exist_image(self) -> bool:
        """
        判断当前设备是否有图片
        :return: 有返回True，没有返回False
        """
        return hasattr(self.device, 'image') and self.device.image is not None

    def _is_click_interval_ready(self, target, interval: float) -> bool:
        """
        检查一个操作的间隔时间是否满足
        :param target: 具有name属性的对象
        :param interval: 间隔时间
        :return: 如果不需要间隔或者时间已到，返回True，否则返回False
        """
        if interval:
            # 检查是否需要更新或创建Timer
            if target.name not in self.interval_timer or self.interval_timer[target.name].limit != interval:
                self.interval_timer[target.name] = Timer(interval)
            # 只有原来就存在的Timer才需要检查是否到达时间
            elif not self.interval_timer[target.name].reached():
                return False
        return True

    def appear(self,
               target,
               interval: float = None,
               threshold: float = None):
        """
        :param target: 匹配的目标可以是单个或列表/元组的RuleImage, RuleGif, RuleOcr
        :param interval: 点击间隔时间
        :param threshold: 匹配阈值
        :return: interval时间到达且匹配成功则返回True, 否则False
        """
        # 将 target 转换为列表格式以便统一处理
        if not isinstance(target, (list, tuple)):
            target_list = [target]
        else:
            target_list = target
        
        # 检查任意一个目标是否满足间隔要求且匹配成功
        for target_item in target_list:
            if not self._is_click_interval_ready(target_item, interval):
                continue
            
            if isinstance(target_item, RuleOcr):
                appear = self.ocr_appear(target_item, interval)
            else:
                appear = target_item.match(self.device.image, threshold=threshold)
            
            if appear:
                from module.device.diagnostic_cache import record
                record(self.device, 'match', getattr(target_item, 'name', ''),
                       getattr(target_item, 'roi_front', ()), getattr(target_item, 'max_val', None))
                if isinstance(target_item, RuleImage):
                    from module.device.live_clicks import recognized
                    recognized(self.device, target_item)
                if interval:
                    self.interval_timer[target_item.name].reset()
                return True
        
        return False

    def appear_then_click_and_wait(self, target, wait_time):
        """
        :param target: 匹配的目标可以是RuleImage, 也可以是RuleOcr
        :param wait_time: 等待时间
        :return: interval时间到达且匹配成功则返回True, 否则False
        """

        appear = self.appear(target)
        if appear:
            x, y = target.coord()
            self.device.click(x, y, control_name=target.name)
            sleep(wait_time)
            return True
        return False

    def appear_then_click(self,
                          target: RuleImage | RuleGif | RuleOcr,
                          action: Union[RuleClick, RuleLongClick] = None,
                          interval: float = 1,
                          threshold: float = None,
                          duration: float = None):
        """
        出现了就点击，默认点击图片的位置，如果添加了click参数，就点击click的位置
        :param duration: 如果是长按，可以手动指定duration，不指定默认.单位是ms！！！！
        :param action: 可以是RuleClick, 也可以是RuleLongClick
        :param target: 可以是RuleImage后续支持RuleOcr
        :param interval:
        :param threshold:
        :return: True or False
        """
        appear = self.appear(target, interval=interval, threshold=threshold)
        if appear and not action:
            x, y = target.coord()
            self.device.click(x, y, control_name=target.name)

        elif appear and action:
            x, y = action.coord()
            if isinstance(action, RuleLongClick):
                if duration is None:
                    self.device.long_click(x, y, duration=action.duration / 1000, control_name=target.name)
                else:
                    self.device.long_click(x, y, duration=duration / 1000, control_name=target.name)
            elif isinstance(action, RuleClick):
                self.device.click(x, y, control_name=target.name)

        return appear

    def wait_until_appear(self,
                          target,
                          skip_first_screenshot=False,
                          wait_time: float = None) -> bool:
        """
        等待直到出现目标
        :param target: 可以是单个 RuleImage 或 RuleImage 列表/元组
        :param skip_first_screenshot: 是否跳过第一次截图
        :param wait_time: 等待时间，单位秒
        :return: 成功返回True,超时返回False
        """
        # 将 target 转换为列表格式以便统一处理
        if not isinstance(target, (list, tuple)):
            target_list = [target]
        else:
            target_list = target
        
        wait_timer = None
        if wait_time:
            wait_timer = Timer(wait_time)
            wait_timer.start()
        while 1:
            if skip_first_screenshot:
                skip_first_screenshot = False
            else:
                self.screenshot()
            if wait_timer and wait_timer.reached():
                logger.warning(f"等待 {target_list} 超时")
                return False
            # 检查是否出现 target 列表中的任意一个元素
            if any(self.appear(target_item) for target_item in target_list):
                return True

    def wait_until_appear_then_click(self,
                                     target: RuleImage,
                                     wait_time: int = None) -> bool:
        """
        等待直到出现目标，然后点击
        :param target:
        :param wait_time:
        :return:
        """
        if self.wait_until_appear(target, wait_time=wait_time):
            x, y = target.coord()
            self.device.click(x=x, y=y, control_name=target.name)
            return True
        else:
            return False

    def wait_until_disappear(self, target: RuleImage) -> None:
        """
        等待直到消失
        :param target:
        :return:
        """
        while 1:
            self.screenshot()
            if not self.appear(target):
                break

    def wait_until_stable(self,
                          target: RuleImage,
                          timer=Timer(0.3, count=1),
                          timeout=Timer(5, count=10),
                          skip_first_screenshot=True):
        """
        等待目标稳定，即连续多次匹配成功
        :param target:
        :param timer:
        :param timeout:
        :param skip_first_screenshot:
        :return:
        """
        target._match_init = False
        timeout.reset()
        while 1:
            if skip_first_screenshot:
                skip_first_screenshot = False
            else:
                self.screenshot()

            if target._match_init:
                if target.match(self.device.image):
                    if timer.reached():
                        break
                else:
                    # button.load_color(self.device.image)
                    timer.reset()
            else:
                # target.load_color(self.device.image)
                target._match_init = True

            if timeout.reached():
                logger.warning(f'等待稳定({target})超时')
                break

    def wait_animate_stable(self, rule: RuleAnimate, interval: float = None, timeout: float = None):
        """
        不同与上面的wait_until_stable，这个将会匹配连续的两帧图片的特定区域
        @param rule:
        @param interval:
        @param timeout:
        @return:
        """
        if not isinstance(rule, RuleAnimate):
            rule = RuleAnimate(rule)
        timeout_timer = Timer(timeout).start() if timeout is not None else None
        while 1:
            if not self._is_click_interval_ready(rule, interval):
                return False

            self.screenshot()

            stable = rule.stable(self.device.image)
            if stable:
                if interval:
                    self.interval_timer[rule.name].reset()
                break

            if timeout_timer and timeout_timer.reached():
                logger.warning(f'等待动画稳定({rule})超时')
                break

    def wait_until_pos_stable(self, target: RuleImage, stable_time: float = 0.3, timeout: float = 2,
                              threshold: float = None, skip_first_screenshot: bool = True) -> bool:
        """
        等待直到在同一位置稳定出现
        :param skip_first_screenshot:
        :param threshold: target匹配阈值
        :param target: 目标图像
        :param stable_time: 判断是否稳定的时间
        :param timeout: 等待稳定的超时时间
        :return: timer时间内稳定出现则返回True, 否则False
        """
        logger.info(f'等待 {target.name} 位置稳定')
        timeout_timer = Timer(timeout).start()
        stable_timer = Timer(stable_time).start()
        pre_roi_front, cur_roi_front = None, None
        origin_roi_back = target.roi_back
        while not timeout_timer.reached():
            self.maybe_screenshot(skip_first_screenshot)
            skip_first_screenshot = False
            # 当前页面能够匹配到target
            if target.match(self.device.image, threshold=threshold):
                cur_roi_front = target.roi_front
                logger.debug(f'当前:{cur_roi_front}, 之前:{pre_roi_front}')
                target.roi_back = pre_roi_front
                # 上一次匹配到的位置还能匹配到target
                if pre_roi_front is not None and target.match(self.device.image, threshold=threshold):
                    # 到达稳定时间
                    if stable_timer.reached():
                        logger.info(f'{target.name} 位置已稳定')
                        target.roi_back = origin_roi_back
                        return True
                else:
                    stable_timer.reset()  # 上一次匹配到的位置这次匹配不到了, 重置定时器
            else:
                stable_timer.reset()  # 当前页面都匹配不到, 重置定时器
            # 记录这一次的target位置
            pre_roi_front = cur_roi_front
            # 还原target的匹配区域
            target.roi_back = origin_roi_back
        logger.warning(f'等待位置稳定({target})超时')
        return False

    def swipe(self, swipe: RuleSwipe, interval: float = None, duration: float = 0.1, wait_up_time=0):
        """

        :param interval:
        :param swipe:
        :param  duration
        :param  wait_up_time
        :return:
        """
        if not self._is_click_interval_ready(swipe, interval):
            return False

        x1, y1, x2, y2 = swipe.coord()
        self.device.swipe(p1=(x1, y1), p2=(x2, y2), control_name=swipe.name, duration=(duration, duration + 0.1), wait_up_time=wait_up_time)

        # 执行后，如果有限制时间，则重置限制时间
        if interval:
            self.interval_timer[swipe.name].reset()
            return True
        return False

    def click(self, click: Union[RuleClick, RuleLongClick, RuleOcr] = None, interval: float = None) -> bool:
        """
        点击或者长按
        :param interval:
        :param click:
        :return:
        """
        if not self._is_click_interval_ready(click, interval):
            return False

        x, y = click.coord()
        # Only explicitly marked settlement actions may burst. Match the same
        # visible settlement marker again before every extra input.
        burst = min(3, max(1, int(getattr(click, 'burst_count', 1)))) if click.name == 'SETTLEMENT_RANDOM_CLICK' else 1
        if burst > 1 and not getattr(self.config.script.anti_ban, 'settlement_burst_enable', False):
            burst = 1
        markers = self._settlement_markers() if burst > 1 and not isinstance(click, RuleLongClick) else []
        if isinstance(click, RuleLongClick):
            self.device.long_click(x=x, y=y, duration=click.duration / 1000, control_name=click.name)
        elif isinstance(click, RuleClick) or isinstance(click, RuleImage) or isinstance(click, RuleOcr):
            self.device.click(x=x, y=y, control_name=click.name)

            for _ in range(burst - 1 if markers else 0):
                low, high = getattr(click, 'burst_interval', (0.1, 0.2))
                sleep(random.uniform(max(0.1, min(low, high)), max(0.1, max(low, high))))
                self.screenshot()
                if not self.appear(markers):
                    break
                x, y = click.coord()
                self.device.click(x=x, y=y, control_name=click.name)

        # 执行后，如果有限制时间，则重置限制时间
        if interval:
            self.interval_timer[click.name].reset()
            return True
        return False

    def _settlement_markers(self):
        from tasks.Component.GeneralBattle.assets import GeneralBattleAssets as assets
        from tasks.GameUi.page import win_list, false_list

        candidates = [win_list, false_list, GlobalGameAssets.I_REWARD, assets.I_REWARD_GOLD,
                      assets.I_GREED_GHOST, assets.I_REWARD_STATISTICS]
        for name in ('I_WIN', 'I_FALSE', 'I_REWARD', 'I_REWARD_GOLD'):
            marker = getattr(self, name, None)
            if marker is not None:
                candidates.append(marker)
        exploration = getattr(self, 'I_E_REWARD_STATISTICS', None)
        if exploration is not None:
            candidates.append(exploration)
        return [marker for marker in candidates if self.appear(marker)]

    def ocr_result(self, target: RuleOcr, interval: float = None):
        """
        执行OCR识别操作

        :param target: RuleOcr对象，包含OCR识别规则和目标信息
        :param interval: 间隔时间限制，单位为秒，默认为1秒，用于控制相同OCR操作的执行频率
        :return: OCR识别结果
        :raises ValueError: 当target不是RuleOcr类型时抛出异常
        """

        if not self._is_click_interval_ready(target, interval):
            return False

        # 执行OCR识别
        result = target.ocr(self.device.image)

        # 重置计时器
        if interval:
            self.interval_timer[target.name].reset()

        return result

    def ocr_appear(self, target: RuleOcr, interval: float = None) -> bool:
        """
        ocr识别目标
        :param interval:
        :param target:
        :return: 如果target有keyword或者是keyword存在，返回是True，否则返回False
                 但是没有指定keyword，返回的是匹配到的值，具体取决于target的mode
        """

        if not self._is_click_interval_ready(target, interval):
            return False

        result = target.ocr(self.device.image)
        appear = False

        if not target.keyword or target.keyword == '':
            appear = False
        match target.mode:
            case OcrMode.FULL:  # 全匹配
                appear = result != (0, 0, 0, 0)
            case OcrMode.SINGLE:
                appear = result == target.keyword
            case OcrMode.DIGIT:
                appear = result == int(target.keyword)
            case OcrMode.DIGITCOUNTER:
                appear = result == target.ocr_str_digit_counter(target.keyword)
            case OcrMode.DURATION:
                appear = result == target.parse_time(target.keyword)

        if interval:
            self.interval_timer[target.name].reset()

        return appear

    def ocr_appear_click(self,
                         target: RuleOcr,
                         action: Union[RuleClick, RuleLongClick] = None,
                         interval: float = None,
                         duration: float = None) -> bool:
        """
        ocr识别目标，如果目标存在，则触发动作
        :param target:
        :param action:
        :param interval:
        :param duration:
        :return:
        """
        appear = self.ocr_appear(target, interval)

        if not appear:
            return False

        if action:
            self.click(action, interval)
        else:
            x, y = target.coord()
            self.device.click(x=x, y=y, control_name=target.name)
        return True

    def list_find(self, target: RuleList, name: str | list[str], max_swipe: int = 10) -> bool | tuple:
        """
        会一致在列表寻找目标，找到了就退出。
        如果是图片列表会一直往下找
        如果是纯文字的，会自动识别自己的位置，根据位置选择向前还是向后翻
        :param max_swipe: 最大滑动次数
        :param target:
        :param name:
        :return:
        """
        swipe_down = False
        swipe_distance_ratio = None
        result = None
        if not target:
            return False
        appear = False
        for _ in range(max_swipe):
            self.screenshot()
            if target.is_image:
                result = target.image_appear(self.device.image, name=name)
                swipe_down = True
            elif target.is_ocr:
                result = target.ocr_appear(self.device.image, name=name)
                swipe_down = result is not None and isinstance(result, int) and result > 0
                swipe_distance_ratio = 1
            # 结果是坐标证明找到了, 非坐标都是没找到
            if result is not None and isinstance(result, tuple):
                appear = True
                break
            if swipe_distance_ratio:
                x1, y1, x2, y2 = target.swipe_pos(number=swipe_distance_ratio, after=swipe_down)
            else:
                x1, y1, x2, y2 = target.swipe_pos(after=swipe_down)
            self.device.swipe(p1=(x1, y1), p2=(x2, y2))
            sleep(random.uniform(0.8, 1.3))  # 等待滑动完成, 待优化
        if appear:
            return result
        return False

    def list_appear_click(self, target: RuleList, interval: float = None) -> bool:

        if not self._is_click_interval_ready(target, interval):
            return False

        appear = self.list_find(target, name=target.array[0])

        if isinstance(appear, tuple) and interval:
            x, y = appear
            self.device.click(x, y)
            self.interval_timer[target.name].reset()
            return True
        return False

    def set_next_run(self, task: str = None, finish: bool = True,
                     success: bool = True, server: bool = True, target: datetime = None) -> None:
        """以本次完成时刻计算。旧任务的 finish 参数仅作调用兼容。"""
        finished_at = datetime.now().replace(microsecond=0)
        self.config.task_delay(task, start_time=finished_at, success=success, server=server, target=target)

    def custom_next_run(self, task: str, custom_time: Time = None, time_delta: float = 1) -> None:
        """
        设置下次自定义运行时间
        :param task: 任务名称，大驼峰的
        :param custom_time: 可以自定义的下次运行时间
        :param time_delta: 下次运行日期为几天后，默认为第二天
        :return:
        """
        target_time = (datetime.now() + timedelta(days=time_delta)).replace(hour=custom_time.hour,
                                                                            minute=custom_time.minute,
                                                                            second=custom_time.second)
        self.set_next_run(task, target=target_time)

    def next_run_week(self, target_day: int = 1, push_notify: bool = True):
        """周任务走统一规划。仅在触发条件成立时改期的任务使用指定星期。"""
        from module.config.schedule_rules import WEEKLY
        name = self.config.task.command
        key = convert_to_underscore(name)
        scheduler = getattr(self.config.model, key).scheduler
        if key in WEEKLY:
            # 每周商店、每周奖励与秘闻可选星期，六道之门固定周一。
            self.set_next_run(task=name)
            day = getattr(scheduler, 'weekly_day', Week.mon)
        else:
            day = target_day if isinstance(target_day, Week) else list(Week)[target_day - 1]
            days = (list(Week).index(day) - datetime.today().weekday()) % 7 or 7
            self.custom_next_run(task=name, custom_time=scheduler.server_update, time_delta=days)
        if push_notify:
            self.push_notify(content=f'下次执行安排在{day.value}')

    #  ---------------------------------------------------------------------------------------------------------------
    #
    #  ---------------------------------------------------------------------------------------------------------------
    def ui_reward_appear_click(self, screenshot=False, action=None) -> bool:
        """
        如果出现 ‘获得奖励’ 就点击
        :return:
        """
        if not action:
            action = self.C_UI_REWARD
        if screenshot:
            self.screenshot()
        return self.appear_then_click(self.I_UI_REWARD, action=action, interval=0.4, threshold=0.6)

    def ui_get_reward(self, click_image: RuleImage or RuleOcr or RuleClick, click_interval: float = 1):
        """
        传进来一个点击图片 或是 一个ocr， 会点击这个图片，然后等待‘获得奖励’，
        最后当获得奖励消失后 退出
        :param click_interval:
        :param click_image:
        :return:
        """
        _timer = Timer(10)
        _timer.start()
        while 1:
            self.screenshot()

            if self.ui_reward_appear_click():
                sleep(0.5)
                while 1:
                    self.screenshot()
                    # 等待动画结束
                    if not self.appear(self.I_UI_REWARD, threshold=0.6):
                        logger.info('领取奖励成功')
                        break

                    # 一直点击
                    if self.ui_reward_appear_click():
                        continue
                break
            if _timer.reached():
                logger.warning('领取奖励超时')
                break

            if isinstance(click_image, RuleImage):
                if self.appear_then_click(click_image, interval=click_interval):
                    continue
            elif isinstance(click_image, RuleOcr):
                if self.ocr_appear_click(click_image, interval=click_interval):
                    continue
            elif isinstance(click_image, RuleClick):
                if self.click(click_image, interval=click_interval):
                    continue

        return True

    def ui_step(self, stage, policy, timeout=15):
        return UITransition(self, stage, policy, monotonic() + timeout, clock=monotonic)

    def ui_dialog_visible(self):
        from tasks.GameUi.assets import GameUiAssets
        return self.appear(self.I_UI_SURE) or self.appear(self.I_UI_CONFIRM) or self.appear(GameUiAssets.I_CANCEL)

    def ui_wait_value(self, observe, *, stage, timeout=15, stable=0.25):
        """只读新帧。None 表示当前帧不可信，零也是有效的计数结果。"""
        step = self.ui_step(stage, SELECT, timeout)
        reading = StableObservation()
        while True:
            now = step.frame()
            value = observe()
            if value is None:
                reading.reset()
            elif reading.matches(now, stable, value):
                step.check()
                step.finish()
                return value

    def ui_scroll_find(self, swipe, targets, *, guard, timeout=30):
        """列表逐页查找。滑动后连续观察，目标刚露出时不再翻页，停稳后再交给调用方。"""
        step = self.ui_step(swipe.name, NAVIGATION, timeout)
        found = StableObservation()
        panel = StableObservation()
        scrolled = False
        while True:
            now = step.frame()
            if self.ui_dialog_visible() or self.appear(self.I_UI_REWARD) or not guard():
                found.reset()
                panel.reset()
                continue
            target = next((item for item in targets if self.appear(item)), None)
            if target is not None:
                panel.reset()
                if found.matches(now, 0.5, target.name, target.roi_front):
                    step.check()
                    step.finish()
                    return target
                continue
            found.reset()
            if panel.matches(now, NAVIGATION.retry if scrolled else NAVIGATION.stable, swipe.name):
                step.check()
                if self.swipe(swipe, interval=2):
                    scrolled = True
                    panel.reset()

    def ui_tap_once(self, target, *, guard, stage=None, timeout=5, skip=None):
        """面板内无独立选中素材的位置。只提交一次，后续结果必须由调用者验证。"""
        step = self.ui_step(stage or target.name, AFTER_CLOSE, timeout)
        while True:
            step.frame()
            if skip is not None and skip():
                step.finish('已跳过')
                return False
            if guard() and step.submit(target):
                step.finish('已提交')
                return True

    def ui_transition(self, target, result, *, policy=NAVIGATION, stage=None, timeout=15,
                      guard=None, block_dialog=True, require_input=False):
        """只用于明确指定的一步操作。多张按钮图代表同一入口，不能用于串联操作。

        result 可为图像、图像列表或只读当前帧的判据。guard 只授权当前帧的输入。
        固定区域必须另有可见的来源依据。超时抛错，避免调用者在错误页面继续。
        """
        buttons = target if isinstance(target, (tuple, list)) else (target,)
        if not buttons or any(not isinstance(b, (RuleImage, RuleImageGroup, RuleOcr, RuleClick)) for b in buttons):
            raise TypeError('界面跳转需要图像按钮或有来源判据的点击区域')
        if guard is None and any(isinstance(b, RuleClick) for b in buttons):
            raise ValueError('固定点击区域必须提供来源判据')
        step = self.ui_step(stage or buttons[0].name, policy, timeout)
        arrived = StableObservation()
        markers = result if isinstance(result, (tuple, list)) else (result,)
        while True:
            now = step.frame()
            if block_dialog and self.ui_dialog_visible():
                arrived.reset()
                continue
            if callable(result):
                done = result()
                key, position = True, ()
            else:
                marker = next((item for item in markers if self.appear(item)), None)
                if isinstance(marker, RuleImageGroup):
                    marker = marker.appear_target
                done = marker is not None
                if done:
                    key = marker.name
                    position = marker.area if isinstance(marker, RuleOcr) else marker.roi_front
            if done:
                if require_input and not step.attempts:
                    raise GameStuckError(f'{step.stage}提交前已出现结果，停止操作')
                if arrived.matches(now, 0.25, key, position):
                    step.check()
                    step.finish()
                    return True
                continue
            arrived.reset()
            if step.attempts >= policy.attempts:
                continue
            for button in buttons:
                if not isinstance(button, RuleClick) and not self.appear(button):
                    continue
                current = button.appear_target if isinstance(button, RuleImageGroup) else button
                if step.attempts and current.name != step.submitted_key:
                    continue
                if guard is not None and not guard():
                    break
                position = current.area if isinstance(current, RuleOcr) else None
                step.submit(current, position=position)
                break

    def ui_select(self, target, selected, **kwargs):
        return self.ui_transition(target, selected, policy=SELECT, **kwargs)

    def ui_claim_reward(self, target, *, guard=None, block_dialog=True, timeout=15):
        """明确会出现奖励层的领取或兑换。只提交一次，旧奖励不能代替本次回执。"""
        deadline = monotonic() + timeout
        self.ui_transition(target, lambda: self.appear(self.I_UI_REWARD, threshold=0.6),
                           policy=SUBMIT, guard=guard, block_dialog=block_dialog, require_input=True, timeout=timeout)
        self.ui_dismiss_reward(timeout=10 if keep_original_clicks(self) else deadline - monotonic())
        return True

    def ui_dismiss_reward(self, *, timeout=10):
        """调用方已看到奖励。只在奖励仍清晰可见时点击原随机区域。"""
        visible = lambda: self.appear(self.I_UI_REWARD, threshold=0.6)
        return self.ui_transition(self.C_UI_REWARD, lambda: not visible(), guard=visible,
                                  stage='关闭奖励', timeout=min(10, timeout))

    def ui_click(self, click, stop, interval=1, timeout=None):
        """
        循环的一个操作，直到出现stop
        :param click: 可以是单个元素或元素列表
        :param stop: 可以是单个元素或元素列表
        :param interval: 点击间隔时间
        :param timeout: 超时时间（秒），默认为None表示不启用超时检测
        :return: 如果超时返回False，否则返回True
        """
        # 将 stop 转换为列表格式以便统一处理
        if not isinstance(stop, (list, tuple)):
            stop = [stop]
        # 将 click 转换为列表格式以便统一处理
        if not isinstance(click, (list, tuple)):
            click_list = [click]
        else:
            click_list = click

        # 未迁移的活动仍使用原来的无操作超时，其他任务显式 timeout 限制整个调用。
        legacy = timeout is not None and keep_original_clicks(self)
        deadline = None if timeout is None else monotonic() + timeout
        while 1:
            self.screenshot()

            # 检查是否超时
            if deadline is not None and monotonic() >= deadline:
                logger.warning(f"ui_click 在 {timeout} 秒后超时")
                return False

            # 检查是否出现 stop 列表中的任意一个元素
            if any(self.appear(stop_item) for stop_item in stop):
                return True

            # 遍历 click_list 中的每个元素，依次尝试点击
            clicked = False
            for click_item in click_list:
                if isinstance(click_item, RuleImage) and self.appear_then_click(click_item, interval=interval):
                    clicked = True
                    break  # 找到并点击了一个元素后跳出循环
                elif isinstance(click_item, RuleClick) and self.click(click_item, interval=interval):
                    clicked = True
                    break  # 找到并点击了一个元素后跳出循环
                elif isinstance(click_item, RuleOcr) and self.ocr_appear_click(click_item, interval=interval):
                    clicked = True
                    break  # 找到并点击了一个元素后跳出循环

            # 如果没有点击任何元素，短暂休眠避免过度消耗CPU
            if not clicked:
                sleep(0.1)
            elif legacy:
                deadline = monotonic() + timeout

    def ui_click_until_disappear(self, click, interval: float = 1):
        """
        点击一个按钮直到消失
        :param interval:
        :param click:
        :return:
        """
        while 1:
            self.screenshot()
            if not self.appear(click):
                break
            elif self.appear_then_click(click, interval=interval):
                continue

    def ui_click_until_smt_disappear(self, click, stop, interval: float = 1):
        """
        点击一个按钮/区域/文字直到stop消失
        """
        while 1:
            self.screenshot()
            if not self.appear(stop):
                break
            if isinstance(click, RuleImage) or isinstance(click, RuleGif):
                self.appear_then_click(click, interval=interval)
                continue
            if isinstance(click, RuleClick):
                self.click(click, interval)
                continue
            if isinstance(click, RuleOcr):
                self.click(click)
                continue

    def push_notify(self, content='', title=None, image_type=False):
        """
        父类中定义一个 push_notify 方法，子类可以重写它。
        默认情况下可以什么都不做，或者给出一个提示。
        """
        logger.warning(f"[BaseTaskParent] push_notify 被调用，但未在子类中具体实现。内容：{content}, 标题：{title}")
