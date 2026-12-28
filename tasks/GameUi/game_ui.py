# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
from time import monotonic, sleep

from collections import deque
from module.atom.image import RuleImage, RuleImageGroup
from module.atom.ocr import RuleOcr
from module.atom.base_atom import BaseAtom
from module.base.click_policy import NAVIGATION, keep_original_clicks
from module.base.decorator import run_once
from module.base.timer import Timer
from module.base.ui_transition import StableObservation, TransitionTimeout, UITransition
from module.exception import (GameNotRunningError, GamePageUnknownError)
from module.logger import logger, runtime_log
from tasks.Component.GeneralBattle.assets import GeneralBattleAssets
from tasks.GameUi.assets import GameUiAssets
from tasks.GameUi.courtyard import courtyard_page_visible, matching_skins
from tasks.GameUi.courtyard_actions import CourtyardRecovery, CourtyardRefreshTimeout, refresh_unknown_courtyard
from tasks.GameUi.page import (Page, PageRegistry, courtyard_entrances, page_main, page_login, page_exploration,
                               page_guild, page_kirin, page_town, page_summon, legacy_courtyard_entrances)
from tasks.Hyakkiyakou.assets import HyakkiyakouAssets
from tasks.Restart.assets import RestartAssets
from tasks.SixRealms.assets import SixRealmsAssets
from tasks.base_task import BaseTask
from tasks.GameUi.page import win_list, false_list
from tasks.GlobalGame.assets import GlobalGameAssets


_COURTYARD_KINDS = {page_exploration: 'I_MAIN_GOTO_EXPLORATION',
                    page_town: 'I_MAIN_GOTO_TOWN',
                    page_summon: 'I_MAIN_GOTO_SUMMON'}


def _page_label(page):
    name = str(page)
    return {'page_store_sign': '商店签到', 'page_mall_special': '商店杂货',
            'page_summon_store': '召唤商店', 'page_shikigami_debris': '式神碎片'}.get(name, name)


class _NavigationLog:
    """仅记录本次 ui_goto 的输出，不参与导航决策或点击计时。"""

    def __init__(self):
        self.total_started = monotonic()
        self.steps = 0
        self.path = None
        self.edge = None
        self.reason = None
        self.retries = 0
        self.started = 0

    def route(self, path):
        if path != self.path:
            self.path = path
            logger.attr("路径", path)

    def begin(self, current, destination):
        edge = f'{_page_label(current)} → {_page_label(destination)}'
        if edge != self.edge:
            self.edge = edge
            self.started = monotonic()
            self.retries = 0
            self.reason = None
            logger.attr('页面切换', edge)
            return
        self.retries += 1
        if self.retries == 1 or self.retries % 5 == 0:
            logger.attr('导航重试', f'{edge}，第 {self.retries} 次，上一轮{self.reason or "未确认到达"}')

    def missing_link(self):
        if self.reason != '无页面链接':
            logger.error(f'[导航] {self.edge} 无页面链接')
        self.reason = '无页面链接'

    def arrived(self, destination):
        detail = f'，导航重试 {self.retries} 次' if self.retries else ''
        logger.info(f'[导航] [{monotonic() - self.started:.1f}s] 到达页面 {_page_label(destination)}{detail}')
        self.steps += 1
        self.edge = None

    def completed(self, destination):
        if self.steps > 1:
            logger.info(f'[导航] 全程共 {self.steps} 步，'
                        f'总耗时 {monotonic() - self.total_started:.1f} 秒')

    def failed(self, error):
        stage = self.edge or self.path or '页面未知'
        reason = f'，上轮{self.reason}' if self.reason else ''
        logger.error(f'[导航] {stage}，重试 {self.retries} 次{reason}，{error}')


class GameUi(BaseTask, GameUiAssets, GeneralBattleAssets):
    ui_current: Page = None
    ui_close = [GlobalGameAssets.I_UI_CONFIRM, GlobalGameAssets.I_UI_SURE,
                GameUiAssets.I_CANCEL,
                win_list, false_list, GlobalGameAssets.I_REWARD,
                SixRealmsAssets.I_EXIT_SIXREALMS,
                GameUiAssets.I_BACK_RED, GameUiAssets.I_BACK_BLUE, GameUiAssets.I_BACK_YELLOW,
                GeneralBattleAssets.I_EXIT_OLD, GeneralBattleAssets.I_EXIT,
                GameUiAssets.I_SKIP_BUTTON,
                RestartAssets.I_HARVEST_CHAT_CLOSE,
                HyakkiyakouAssets.I_HEND
                ]

    def __init__(self, config, device=None):
        super().__init__(config, device)
        # Global pages and each task's explicitly imported page module register
        # themselves. Scanning every folder also executes leftover open-core
        # navigator modules, which use a different Page API and registry.

    @property
    def ui_pages(self) -> list[Page]:
        return PageRegistry.all()

    def ui_page_appear(self, page: Page, skip_first_screenshot: bool = True, interval: float = None):
        """
        判断当前页面是否为page
        """
        self.maybe_screenshot(skip_first_screenshot)
        # 六套背景可独立确认庭院，避免“封/完成”被遮挡时连入口定位都无法开始。
        if page is page_main and not keep_original_clicks(self):
            return (courtyard_page_visible(self.device.image)
                    and not self.appear([GameUiAssets.I_BACK_RED, GameUiAssets.I_BACK_YELLOW]))
        return self.appear(page.check_button, interval)

    def ui_confirm_courtyard(self):
        """返回后的新图复核。仅在允许重新导航的步骤使用，普通页面查询保持只读。"""
        self.screenshot()
        if self.ui_page_appear(page_main) or refresh_unknown_courtyard(self):
            self.ui_current = page_main
            return True
        if self.ui_current is page_main:
            self.ui_current = None
        return False

    def ui_wait_until_appear(self, page: Page, timeout: float = 5, interval: float = 0.5,
                             skip_first_screenshot: bool = True) -> bool:
        """
        等待页面出现
        :param page: 等待的页面
        :param timeout: 超时时间
        :param interval: 检查间隔时间
        :param skip_first_screenshot:
        :return: 页面出现返回True, 否则返回False
        """
        logger.debug("[导航] 等待%s", _page_label(page))
        timeout_timer = Timer(timeout).start()
        while not timeout_timer.reached():
            if self.ui_page_appear(page, skip_first_screenshot, interval=interval):
                return True
            if page is page_main and refresh_unknown_courtyard(self, timeout_timer.remain()):
                return True
            skip_first_screenshot = False
        return False

    def ui_get_current_page(self, skip_first_screenshot=False) -> Page:
        """
        获取当前页面
        :param skip_first_screenshot:
        :return:
        """

        @run_once
        def app_check():
            if not self.device.app_is_running():
                raise GameNotRunningError("游戏未运行")

        @run_once
        def minicap_check():
            if self.config.script.device.control_method == "uiautomator2":
                self.device.uninstall_minicap()

        @run_once
        def rotation_check():
            self.device.get_orientation()

        timeout = Timer(15, count=20).start()
        while 1:
            self.maybe_screenshot(skip_first_screenshot)
            skip_first_screenshot = False
            # 如果10S还没有到底，那么就抛出异常
            if timeout.reached():
                break
            # Known pages
            for page in self.ui_pages:
                if not page.check_button:
                    continue
                if (self.ui_page_appear(page=page, interval=None)
                        or (page is page_main and refresh_unknown_courtyard(self, timeout.remain()))):
                    runtime_log.throttle('navigation.page', f'[当前页面] {_page_label(page)}', 20)
                    self.ui_current = page
                    return page
            # Try to close unknown page
            if self.try_close_unknown_page():
                timeout = Timer(15, count=20).start()
                sleep(0.5)
            else:
                app_check()
        # Unknown page, need manual switching
        logger.warning("未知的UI页面")
        # logger.attr("截图方式", self.config.script.device.screenshot_method)
        # logger.attr("控制方式", self.config.script.device.control_method)
        # logger.warning(f"支持的页面: {[str(page) for page in self.ui_pages]}")
        logger.critical("请在探索页面, 启动脚本")
        raise GamePageUnknownError

    def ui_goto(self, destination: Page, confirm_wait=0, skip_first_screenshot=True, timeout: int = 60) -> bool:
        """
        Args:
            destination (Page):
            confirm_wait:
            skip_first_screenshot:
        :return: find destination page or timeout reached
        """
        # 如果当前页面就是目标页面，直接返回
        if self.ui_current == destination:
            return True

        runtime_log.forget('navigation.page')
        logger.attr("UI前往页面", _page_label(destination))
        # 初始化
        timeout_timer = Timer(timeout).start()
        confirm_timer = Timer(confirm_wait, count=int(confirm_wait // 0.5)).start()
        close_unknown_timer = Timer(6).start()
        # 构建路径映射
        path_dict = self.build_reverse_path_dict(destination)
        courtyard_attempts = {}
        navigation_log = _NavigationLog()

        found = False
        while not timeout_timer.reached():
            if found:
                navigation_log.completed(destination)
                confirm_timer.wait()
                return True
            confirm_timer.reset()
            path = path_dict.get(self.ui_current, None)
            # 找不到路径则重新获取页面重试
            if not path:
                self.ui_get_current_page()
                continue
            # logger.attr(f"Current page", self.ui_current)
            show_paths: str = ' → '.join(_page_label(p) for p in path)
            navigation_log.route(show_paths)
            # 遍历路径
            try:
                found = self._execute_path(path, timeout_timer, courtyard_attempts, navigation_log)
            except CourtyardRefreshTimeout:
                # 即使旧任务没有检查 ui_goto_page 的返回值，也不能继续操作未知庭院。
                raise
            except TransitionTimeout as error:
                # 已提交的跳转不得通过外层重选路径重新获得点击次数。
                navigation_log.failed(error)
                return False
            if not found:
                if close_unknown_timer.reached_and_reset():
                    self.try_close_unknown_page(skip_screenshot=False)
                    self.ui_current = None
        else:
            navigation_log.failed(f'未到达{_page_label(destination)}，导航超时 {timeout} 秒')
        return False

    def ui_goto_page(self, page: Page, confirm_wait=0, skip_first_screenshot=True, timeout: int = 60) -> bool:
        """
        前往指定page，自动调用获取当前页面方法，其他参数同ui_goto
        """
        self.ui_get_current_page()
        return self.ui_goto(page, confirm_wait, skip_first_screenshot, timeout)

    def ui_button_interval_reset(self, button):
        """
        Reset interval of some button to avoid mistaken clicks

        Args:
            button (Button):
        """
        if getattr(button, 'name', None) and button.name in self.interval_timer:
            self.interval_timer[button.name].reset()

    def build_reverse_path_dict(self, destination: Page) -> dict[Page, list[Page]]:
        """
        构建从每个页面到目标页面的最短路径（反向 BFS）

        Returns:
            dict[Page, list[Page]] -> {start_page: [page1, ...destinationPage], ...}
        """
        paths = {destination: [destination]}
        queue = deque([destination])
        while queue:
            cur = queue.popleft()
            for page in self.ui_pages:
                if page not in paths and cur in page.links:
                    # page -> cur
                    paths[page] = [page] + paths[cur]
                    queue.append(page)
        return paths

    def build_reverse_paths(self, destination: Page) -> list[tuple[Page, list[Page]]]:
        """
        构建从每个页面到目标页面的最短路径（反向 BFS）
        路径从短到长排序

        Returns:
            [(start_page, [page1, ...destinationPage]), ...]
        """
        paths = self.build_reverse_path_dict(destination)
        # 转换成列表并按路径长度排序, 短到长
        sorted_paths = sorted(paths.items(), key=lambda kv: len(kv[1]))
        return sorted_paths

    def try_close_unknown_page(self, skip_screenshot: bool = True):
        """
        尝试关闭未知界面
        :return: 执行了关闭返回True, 否则False
        """
        self.maybe_screenshot(skip_screenshot)
        # timer = Timer(None).start()
        # logger.warning('⚠️ 未知页面, 尝试点击UI按钮, 切换到支持的页面')
        for close in self.ui_close:
            if self.appear_then_click(close, interval=1.5):
                # logger.info(f'⚠️ [{timer.current():.1f}s] 点击按钮 {close} 在 {self.ui_current} 页')
                return True
        # logger.warning('❌ 当前页没有可点击的UI按钮')
        return False

    def _ordinary_navigation(self):
        # 逢魔等任务通过重写等待方法处理特殊中间页，保留原有调用链。
        return (not keep_original_clicks(self) and not getattr(self, 'uses_task_click_timing', False)
                and getattr(self.ui_wait_until_appear, '__func__', None) is GameUi.ui_wait_until_appear)

    def _navigation_button(self, current, destination, groups, submitted=None):
        image = self.device.image
        kind = _COURTYARD_KINDS.get(destination) if current == page_main else None
        if kind:
            skins = matching_skins(image)
            if len(skins) != 1:
                return None, skins
            skin, = skins
            button = courtyard_entrances.original_button(skin, kind)
            if submitted and button and (button.name, skins) != submitted:
                return None, skins
            return button, skins

        # 底栏和其他普通链接仍只匹配自身图标。
        for group in groups:
            best = None
            for item in group:
                if submitted and (item.name, ()) != submitted:
                    continue
                if item.match(image) and (best is None or item.max_val > best.max_val):
                    best = item
                    if best.max_val > 0.9:
                        break
            if best is not None:
                return best, ()
        return None, ()

    def _navigate_images(self, current, destination, groups, timeout, alternate=None):
        """普通图像入口共享同一批截图。已点过入口后只允许在原页重试该入口。"""
        step = UITransition(self, f'{current} → {destination}', NAVIGATION,
                            monotonic() + min(15, timeout.remain()), clock=monotonic)
        recovery = CourtyardRecovery(step, timeout)
        arrival = StableObservation()
        skin_route = current == page_main and destination in _COURTYARD_KINDS
        reported = False
        while not timeout.reached():
            now = step.frame()
            if timeout.reached():
                break
            arrived = destination if self.ui_page_appear(destination) else None
            source_visible = not arrived and self.ui_page_appear(current)
            if not arrived and alternate and step.attempts and not source_visible and self.ui_page_appear(alternate):
                arrived = alternate
            # 返回时可能抽到未适配皮肤。离开庭院的操作一旦提交，不再穿插其他导航。
            if not arrived and not source_visible and (destination is page_main
                    or (current is page_main and not step.attempts)):
                if recovery.refresh():
                    arrival.reset()
                    continue
            # 已确认目标页时，交给该页原有的附加操作关闭登录卷轴等遮挡。
            # 仍在原页面时，即使这个按钮也是目标页的附加操作也不能穿透。
            handled = (arrived.additional or ()) if arrived else ()
            if any(self.appear(b) for b in (self.I_UI_CONFIRM, self.I_UI_SURE, self.I_CANCEL, self.I_UI_REWARD,
                                            RestartAssets.I_LOGIN_SCROOLL_CLOSE) if b not in handled):
                arrival.reset()
                continue
            if arrived:
                if arrival.matches(now, 0.25, arrived.name):
                    step.check()
                    step.finish()
                    return arrived
                continue
            arrival.reset()
            if not source_visible:
                continue

            best, leaders = self._navigation_button(current, destination, groups,
                                                    step.submitted_key if step.attempts else None)
            if best is None:
                if skin_route:
                    if not reported and not step.attempts and now - recovery.search_started >= 1:
                        logger.warning(f'庭院 → {destination} 未确认唯一皮肤及点击区域，匹配结果 {sorted(leaders)}')
                        reported = True
                    continue
                if not step.attempts and now - recovery.search_started >= 0.6:
                    step.finish('入口未匹配')
                    return False
                continue
            if timeout.reached():
                break
            key = (best.name, leaders)
            if isinstance(best, RuleImage):
                step.submit(best, key=key, action=lambda: self.click(best, interval=0.5))
            else:
                step.submit(best, key=key, action=lambda: self.appear_then_click(best, interval=0.5))
        raise TransitionTimeout(f'页面导航 {current} → {destination} 超时')

    def _execute_path(self, path: list, timeout_timer, courtyard_attempts=None, navigation_log=None):
        """
        执行路径
        :param path: currentPage,page1,page2,...,destinationPage
        :param timeout_timer: 超时定时器
        :return: currentPage==destinationPage
        """
        if courtyard_attempts is None:
            courtyard_attempts = {}
        if navigation_log is None:
            navigation_log = _NavigationLog()
        path = list(path)
        for i, current_page in enumerate(path):
            if timeout_timer.reached():
                return False
            # 当前页不等于路径中对应页, 尝试下一页
            if self.ui_current != current_page:
                continue
            self.run_additional(current_page, interval=0.6, skip_first_screenshot=False, timeout_timer=timeout_timer)
            # 如果已经是最后一页，不再跳转
            if i == len(path) - 1:
                if len(path) == 1:
                    logger.info(f'[导航] 已到达页面 {_page_label(current_page)}')
                break
            next_page = path[i + 1]
            navigation_log.begin(current_page, next_page)
            if current_page == page_login and next_page == page_main:
                from tasks.Restart.login import LoginHandler
                handler = LoginHandler(config=self.config, device=self.device)
                if not handler._handle_login(timeout_timer):
                    return False
                self.ui_current = next_page
                navigation_log.arrived(next_page)
                continue
            # 获取页面跳转操作 - 现在返回按钮列表
            buttons = current_page.links.get(next_page, [])
            if not buttons:
                navigation_log.missing_link()
                continue

            # 尝试所有可能的按钮
            operated = False
            # 三个庭院入口共用双帧确认和补点上限。超鬼王继续走原有独立流程。
            skin_route = current_page == page_main and next_page in _COURTYARD_KINDS and not keep_original_clicks(self)
            if skin_route or self._ordinary_navigation():
                groups = [b if isinstance(b, (tuple, list)) else [b] for b in buttons]
                # 仅将明确的普通导航交给公共重试，OCR、特殊链接及各任务的提交动作仍走原流程。
                if skin_route or all(isinstance(b, (RuleImage, RuleImageGroup)) and
                       ('_GOTO_' in b.name or b.name.startswith('I_BACK_') or b is self.I_EXPLORATION_EXPAND)
                       for group in groups for b in group):
                    # 麒麟战后可能先退到阴阳寮，再退到町中。仅在本次返程接受这些中间页。
                    alternate = None
                    if path[i:] == [page_kirin, page_town, page_main]:
                        alternate = page_guild
                    elif i > 0 and path[i - 1:] == [page_kirin, page_guild, page_main]:
                        alternate = page_town
                    landed = self._navigate_images(current_page, next_page, groups, timeout_timer, alternate)
                    if landed:
                        if landed != next_page:
                            if next_page == page_main:
                                path.insert(i + 1, landed)  # 保留庭院为最终目标
                            else:
                                path[i + 1] = landed
                        self.ui_current = landed
                        navigation_log.arrived(landed)
                    else:
                        navigation_log.reason = '入口未匹配'
                    continue
            for button in buttons:
                if timeout_timer.reached():
                    return False

                # 尝试点击当前按钮
                clicked = self.appear_then_operate(button, interval=0.5, skip_first_screenshot=False,
                                                   courtyard_target=next_page if current_page == page_main else None,
                                                   timeout_timer=timeout_timer)
                if not clicked:
                    continue
                operated = True

                # 等待页面跳转完成
                max_wait_timer = Timer(6).start()
                page_arrived = False

                while not max_wait_timer.reached():
                    if timeout_timer.reached():
                        return False
                    wait = 3
                    if next_page is page_main and not keep_original_clicks(self):
                        wait = min(15, timeout_timer.remain())
                    if self.ui_wait_until_appear(next_page, timeout=wait, skip_first_screenshot=False):
                        self.ui_current = next_page
                        page_arrived = True
                        break
                    sleep(0.2)  # 短暂等待

                if page_arrived:
                    # 成功跳转到下一页，跳出按钮循环
                    break

            if not operated and self._try_courtyard_fallback(
                    current_page, next_page, timeout_timer, courtyard_attempts):
                self.ui_current = next_page
            if self.ui_current == next_page:
                navigation_log.arrived(next_page)
            else:
                navigation_log.reason = '操作后未确认到达' if operated else '未触发入口操作'

        return self.ui_current == path[-1]

    def _courtyard_obstructed(self):
        markers = [GlobalGameAssets.I_UI_CONFIRM, GlobalGameAssets.I_UI_SURE,
                   self.I_CANCEL, RestartAssets.I_LOGIN_SCROOLL_CLOSE]
        if not keep_original_clicks(self):
            markers.append(GlobalGameAssets.I_UI_REWARD)
        return self.appear(markers)

    def _try_courtyard_fallback(self, current_page, destination, timeout_timer, attempts):
        kind = _COURTYARD_KINDS.get(destination)
        if not keep_original_clicks(self) or current_page != page_main or kind is None or attempts.get(kind, 0) >= 3:
            return False

        def ready():
            if timeout_timer.reached():
                return False
            self.device.screenshot()
            if not self.ui_page_appear(page_main):
                return False
            return not self._courtyard_obstructed()

        if not ready():
            return False
        catalog = legacy_courtyard_entrances
        first = catalog.infer(self.device.image, kind)
        if first is None:
            return False
        sleep(0.35)
        if not ready():
            return False
        if catalog.infer(self.device.image, kind) != first:
            return False
        if timeout_timer.reached():
            return False
        skin, roi = first
        attempts[kind] = attempts.get(kind, 0) + 1
        logger.info(f'庭院交叉定位: skin={skin}, target={kind}, attempt={attempts[kind]}')
        # 沿用图像点击的随机落点算法，使用保存的原始区域而非匹配后的坐标。
        x, y = BaseAtom().coord_list(roi)
        self.device.click(x, y, control_name=f'Courtyard_{kind}')
        # 点击只代表尝试；目标页识别成功后才更新导航状态。
        return self.ui_wait_until_appear(destination, timeout=6, skip_first_screenshot=False)

    def run_additional(self, page: Page, interval: float = None, skip_first_screenshot: bool = True, *, timeout_timer=None):
        """执行页面附加操作"""
        if not page.additional:
            return
        if self._ordinary_navigation() and all(isinstance(b, RuleImage) for b in page.additional):
            # 同帧检查所有附加入口。没有遮挡时不再为每个不存在的按钮分别等 0.6 秒。
            pending = list(page.additional)
            until = monotonic() + (interval or 0)
            while pending:
                self.maybe_screenshot(skip_first_screenshot)
                skip_first_screenshot = False
                if timeout_timer is not None and timeout_timer.remain() <= 0:
                    raise TransitionTimeout(f'页面 {page} 附加操作超时')
                if self.appear(self.I_UI_REWARD):
                    if monotonic() >= until:
                        break
                    continue
                for btn in pending:
                    if not self.appear(btn) or not self.ui_page_appear(page):
                        continue
                    if timeout_timer is not None and timeout_timer.remain() <= 0:
                        raise TransitionTimeout(f'页面 {page} 附加操作超时')
                    if self.click(btn, interval=0.5):
                        logger.info(f'页面 {page} 附加操作 {btn} 已点击')
                        pending.remove(btn)
                        break
                else:
                    if monotonic() >= until:
                        break
            return
        for btn in page.additional:
            if self.appear_then_operate(btn, interval=interval, skip_first_screenshot=skip_first_screenshot):
                logger.info(f'页面 {page} 附加操作 {btn} 已点击')
                skip_first_screenshot = False

    def appear_then_operate(self, targets, interval: float = None, skip_first_screenshot: bool = True,
                            *, courtyard_target=None, timeout_timer=None):
        """
        出现对应目标执行操作(点击图像, 滑动列表至array第一个元素并点击, 点击OCR, 点击)
        :param targets: 目标
        :param interval: 间隔
        :param skip_first_screenshot: 是否跳过首次截图
        :return: 是否成功操作
        """
        timer = Timer(interval).start()
        targets = [targets] if not isinstance(targets, (list, tuple)) else targets
        if courtyard_target is not None and not keep_original_clicks(self):
            # 保留逢魔、寄养等任务自己的到达等待和点击节奏。
            stable = StableObservation()
            for _ in range(2):
                if timeout_timer.reached():
                    return False
                self.screenshot()
                if not self.ui_page_appear(page_main):
                    # 专用导航在入口复核时也可能遇到换肤。刷新后从新帧重新定位，
                    # 不能把返回前的观察计入本次点击的稳定时长。
                    refresh_unknown_courtyard(self, timeout_timer.remain())
                    return False
                if self._courtyard_obstructed():
                    return False
                best, leaders = self._navigation_button(page_main, courtyard_target, [targets])
                if best is None or timeout_timer.reached():
                    return False
                if stable.matches(monotonic(), 0.35, (best.name, leaders), best.roi_front):
                    return self.click(best, interval=0.5)
                sleep(0.35)
            return False
        while 1:
            if timer.reached():
                return False
            self.maybe_screenshot(skip_first_screenshot)

            match_results = []
            for item in targets:
                # 自动兼容嵌套
                if isinstance(item, RuleOcr):
                    if self.ocr_appear_click(item, interval=0.5):
                        return True
                elif item.match(self.device.image):
                    match_results.append((item, item.max_val))
                    if item.max_val > 0.9:
                        break

            if match_results:
                best = max(match_results, key=lambda x: x[1])[0]
                if self.appear_then_click(best, interval=0.5):
                    return True

    def ui_goto_active(self, active: str = ''):
        """
        跳转到指定的活动页面
        参数:
            active (str): 要跳转的目标活动名称，默认为空字符串
        返回值:
            bool: 成功点击目标活动时返回True
        """
        if active == '':
            logger.warning('❌指定的活动页面未传值!')
            return False
        self.ui_goto_page(page_all_active)
        self.O_OCR_ACTIVE.keyword = active
        while 1:
            self.screenshot()
            if self.ocr_appear_click(self.O_OCR_ACTIVE):
                return True
            else:
                sleep(1)


if __name__ == '__main__':
    from module.config.config import Config
    from tasks.GameUi.page import PageRegistry, page_all_active
    from tasks.GameUi.page import page_main, page_summon, page_exploration, page_town, page_shikigami_records

    c = Config('切换账号')
    game = GameUi(config=c)
    # print(len(game.ui_pages))
    # for page in game.ui_pages:
    #     print(page)
    # game.ui_goto_page(page_main)
    # game.ui_goto_page(page_awake_zones)
    while 1:
        game.ui_goto_page(page_summon)
        game.ui_goto_page(page_town)

        game.ui_goto_page(page_shikigami_records)
        game.ui_goto_page(page_exploration)
        game.ui_goto_page(page_main)

    # game.ui_goto_active('版本活动')
