# This Python file uses the following encoding: utf-8

from datetime import datetime, timedelta
from enum import Enum
from module.exception import RequestHumanTakeover, GameNotRunningError
from typing import Any, Protocol

from module.device.device import Device
from module.device.platform2 import Platform
from module.logger import logger


IDLE_SHUTDOWN_INTERVAL = timedelta(minutes=30)
EMULATOR_STARTUP_LEAD = timedelta(minutes=2)


class ScriptRuntimeOwner(Protocol):
    """
    运行时控制器依赖的最小调度器接口。
    """
    config: Any
    device: Device
    _emulator_down: bool
    last_task_runtime_outcome: dict[str, Any] | None
    __dict__: dict[str, Any]

    def wait_until(self, future: datetime) -> bool:
        """
        等待到指定时间，返回等待是否完整结束。
        """

    def run(self, command: str) -> bool:
        """
        执行指定任务命令。
        """

    def prepare_main_page(self) -> bool:
        """通过共用导航准备进入空闲等待时的庭院状态。"""


class ScriptRuntimeDecision(str, Enum):
    """
    运行时控制器对当前分支给出的调度决策。
    """
    READY = 'ready'
    RESCHEDULE = 'reschedule'
    FAILED = 'failed'


class ScriptRuntimeController:
    """
    负责调度器运行环境保障，包括空闲策略、模拟器预热与游戏状态修正。
    """

    def __init__(self, script: ScriptRuntimeOwner) -> None:
        """
        Args:
            script: 调度器对象，提供运行时所需的配置、设备与等待接口。
        """
        self.script = script
        self.game_startup_pending = True
        self._idle_login_pending = False
        self.idle_main_prepared = False
        self.idle_waiting = False
        self._idle_shutdown_failed = False
        self.meta_demon_residency_requested = False
        self._idle_invitation_handler = None
        self.server_update_wait_until: datetime | None = None
        self.server_update_wait_log_until: datetime | None = None

    @property
    def config(self):
        return self.script.config

    @property
    def device(self) -> Device:
        return self.script.device

    @property
    def emulator_down(self) -> bool:
        return self.script._emulator_down

    @emulator_down.setter
    def emulator_down(self, value: bool) -> None:
        self.script._emulator_down = value

    @staticmethod
    def _format_datetime(value: datetime | None) -> str:
        if value is None:
            return 'None'
        return value.strftime('%Y-%m-%d %H:%M:%S')

    def _clear_server_update_wait_if_expired(self) -> None:
        if self.server_update_wait_until is None:
            return
        if datetime.now() >= self.server_update_wait_until:
            logger.info(
                '[维护] 等待结束时间 '
                f'{self._format_datetime(self.server_update_wait_until)}，恢复正常调度'
            )
            self.server_update_wait_until = None
            self.server_update_wait_log_until = None

    def _is_server_update_wait_active(self) -> bool:
        self._clear_server_update_wait_if_expired()
        return self.server_update_wait_until is not None

    def _wait_for_server_update_window(self, context: str) -> ScriptRuntimeDecision:
        """
        在停服等待窗口内安静等待到边界，避免反复重调度和重复拉起环境。

        Args:
            context: 当前等待发生的上下文，用于中断日志。

        Returns:
            ScriptRuntimeDecision: 等待后的调度决策。
        """
        if not self._is_server_update_wait_active():
            return ScriptRuntimeDecision.READY

        wait_until = self.server_update_wait_until
        if wait_until is None:
            return ScriptRuntimeDecision.READY

        if self.server_update_wait_log_until != wait_until:
            logger.info(
                '[维护] 暂停执行至 '
                f'{self._format_datetime(wait_until)}'
            )
            self.server_update_wait_log_until = wait_until

        if not self.script.wait_until(wait_until):
            logger.info(f'[维护] 配置已变化，重新检查调度')
            return ScriptRuntimeDecision.RESCHEDULE

        self._clear_server_update_wait_if_expired()
        return ScriptRuntimeDecision.READY

    def _get_runtime_outcome(self) -> dict[str, Any] | None:
        outcome = getattr(self.script, 'last_task_runtime_outcome', None)
        if not isinstance(outcome, dict):
            return None
        return outcome

    def _consume_server_update_delay_outcome(self, source: str) -> ScriptRuntimeDecision | None:
        outcome = self._get_runtime_outcome()
        if outcome is None or outcome.get('status') != 'server_update_delayed':
            return None

        wait_until = outcome.get('wait_until')
        if isinstance(wait_until, datetime):
            self.server_update_wait_until = wait_until
            self.server_update_wait_log_until = None
        logger.info(
            f'{source} 因维护延后，'
            f'等待至 {self._format_datetime(self.server_update_wait_until)}'
        )
        return ScriptRuntimeDecision.RESCHEDULE

    def _build_platform_probe(self) -> Platform:
        """
        构造无需初始化设备即可探测、关闭目标模拟器的平台对象。

        Returns:
            Platform: 已注入当前配置和目标 serial 的平台探测对象。
        """
        probe = Platform()
        probe.config = self.config
        probe.serial = str(self.config.script.device.serial)
        return probe

    def _ensure_emulator_running(self, reason: str | None = None) -> None:
        """
        确保模拟器处于启动状态。

        Args:
            reason: 当需要拉起模拟器时输出到日志的原因说明。
        """
        if self.emulator_down:
            if reason:
                logger.info(reason)
            self.script.device = Device(self.config)
            self.emulator_down = False
            return

        _ = self.device

    def _run_restart_recovery(self, reason: str) -> ScriptRuntimeDecision:
        """
        通过 `Restart` 任务恢复游戏运行环境。

        Args:
            reason: 触发恢复的原因说明。

        Returns:
            ScriptRuntimeDecision:
                `RESCHEDULE` 表示恢复成功但需要回到主调度器重新选任务，
                `FAILED` 表示恢复失败。
        """
        logger.info(reason)
        if not self.script.run('Restart'):
            logger.warning('[恢复] 重启任务失败')
            return ScriptRuntimeDecision.FAILED

        decision = self._consume_server_update_delay_outcome('Restart recovery')
        if decision is not None:
            return decision

        self.server_update_wait_until = None
        self.server_update_wait_log_until = None

        if not self.device.app_is_running():
            logger.warning('[恢复] 重启后游戏仍未运行')
            return ScriptRuntimeDecision.FAILED

        logger.info('[恢复] 重启完成，重新检查任务队列')
        return ScriptRuntimeDecision.RESCHEDULE

    def _prepare_game_login(self, reason: str) -> ScriptRuntimeDecision:
        """首次打开和主动关机后的登录独立于异常恢复，每次只尝试一次。"""
        idle_wakeup = self._idle_login_pending
        if not (self.game_startup_pending or idle_wakeup):
            return self._run_restart_recovery(reason)

        logger.info('空闲关机后唤醒并登录游戏' if idle_wakeup else '首次执行任务，打开并登录游戏')
        # 在调用前消耗机会，失败也不能无限绕过异常恢复限制。
        self.game_startup_pending = False
        self._idle_login_pending = False
        success = self.script.run('GameStartup')
        decision = self._consume_server_update_delay_outcome('Game startup')
        if decision is not None:
            # 停服等待没有真正尝试启动，等待结束后仍可正常打开游戏。
            self.game_startup_pending = not idle_wakeup
            self._idle_login_pending = idle_wakeup
            return decision
        if not success or not self.device.app_is_running():
            logger.warning('[启动] 游戏启动或登录失败')
            return ScriptRuntimeDecision.FAILED
        return ScriptRuntimeDecision.RESCHEDULE

    def _ensure_game_running(
        self,
        allow_server_update_skip: bool = False
    ) -> ScriptRuntimeDecision:
        """
        确保模拟器和游戏都处于运行状态。

        Args:
            allow_server_update_skip: 是否允许在停服等待窗口内跳过本轮恢复。

        Returns:
            ScriptRuntimeDecision: 当前分支后续应如何处理。
        """
        if allow_server_update_skip:
            wait_decision = self._wait_for_server_update_window('idle preparation')
            if wait_decision is not ScriptRuntimeDecision.READY:
                return wait_decision

        self._ensure_emulator_running('Wake emulator before ensuring game state')

        if not self.device.app_is_running() or self._idle_login_pending:
            return self._prepare_game_login('Game is not running during idle preparation')

        self.game_startup_pending = False

        return ScriptRuntimeDecision.READY

    def _ensure_game_closed(self) -> ScriptRuntimeDecision:
        """
        确保模拟器已启动，但游戏处于关闭状态。
        """
        self._ensure_emulator_running('Wake emulator before ensuring close_game state')
        if self.device.app_is_running():
            logger.info('[空闲] 正在关闭游戏')
            self.device.app_stop()
            return ScriptRuntimeDecision.READY

        logger.debug('[空闲] 游戏已关闭')
        return ScriptRuntimeDecision.READY

    def _prepare_idle_goto_main(self) -> ScriptRuntimeDecision:
        """
        每轮空闲等待只回庭院一次，后续刷新保持当前页面。
        停服窗口内改为关闭游戏，避免停留在停服弹窗。
        """
        if self._is_server_update_wait_active():
            logger.info('[维护] 关闭游戏，跳过返回庭院')
            return self._ensure_game_closed()
        if self.idle_main_prepared and not self._idle_login_pending:
            return ScriptRuntimeDecision.READY

        decision = self._ensure_game_running(allow_server_update_skip=True)
        if decision is not ScriptRuntimeDecision.READY:
            return decision
        logger.info('[空闲] 返回庭院后等待任务')
        if not self.script.prepare_main_page():
            decision = self._consume_server_update_delay_outcome('Idle main page preparation')
            if decision is not None:
                return decision
            logger.warning('[空闲] 等待前未能返回庭院')
            return ScriptRuntimeDecision.FAILED
        self.idle_main_prepared = True
        return ScriptRuntimeDecision.READY

    def prepare_task_execution(self, task: str) -> ScriptRuntimeDecision:
        """
        在任务真正执行前补齐运行环境。

        Args:
            task: 即将执行的任务名，使用调度器中的下划线命名。

        Returns:
            ScriptRuntimeDecision: 当前轮次应继续执行、重新调度或中断。
        """
        self._idle_shutdown_failed = False
        if task == 'Restart':
            if self.emulator_down:
                self._ensure_emulator_running('[模拟器] 重启恢复前唤醒模拟器')
            self.game_startup_pending = False
            self._idle_login_pending = False
            self.idle_main_prepared = False
            return ScriptRuntimeDecision.READY

        wait_decision = self._wait_for_server_update_window(f'task `{task}` preparation')
        if wait_decision is not ScriptRuntimeDecision.READY:
            return wait_decision

        self._ensure_emulator_running('[模拟器] 任务执行前唤醒模拟器')

        try:
            running = self.device.app_is_running()
        except RequestHumanTakeover as e:
            # adb 重试 3 次都连不上 → "无法确认游戏是否在前台"。
            # 翻译为 GameNotRunningError,沿调用栈上抛,
            # 由 Script._handle_task_exception 统一走 Restart 恢复分支。
            raise GameNotRunningError(f'Failed to query app state before task `{task}` (likely adb disconnected): {e}') \
                from e

        # 模拟器可能自行恢复前台应用，仍需确认角色登录完成再派发任务。
        if not running or self._idle_login_pending:
            return self._prepare_game_login(f'Game is not running before task `{task}`')

        self.game_startup_pending = False
        # 任务将自行重新识别当前页面；下一轮空闲等待再回庭院一次。
        self.idle_main_prepared = False
        return ScriptRuntimeDecision.READY

    def has_wakeup_request(self) -> bool:
        """只读检查新请求，令牌仍由执行器在准备成功后消费。"""
        if self._is_server_update_wait_active():
            return False
        return bool(self.config.manual_store.pending() or (
            self.idle_waiting and self.config.cooperation_store.pending()))

    def _close_emulator_if_idle(self, next_run: datetime | None) -> ScriptRuntimeDecision:
        """只用真实任务时间判断关机，忽略调度器的轮询间隔。"""
        if self.emulator_down or self._idle_shutdown_failed:
            return ScriptRuntimeDecision.READY
        if next_run is not None and next_run <= datetime.now() + IDLE_SHUTDOWN_INTERVAL:
            return ScriptRuntimeDecision.READY
        # 冷启动时避免仅为了关机就创建设备、启动模拟器。
        platform = self.script.__dict__.get('device')
        cold_start = platform is None
        if cold_start:
            platform = self._build_platform_probe()
            try:
                online = platform.probe_target_instance_online()
            except Exception as exc:
                logger.warning(f'[模拟器] 无法确认目标实例状态，{exc}')
                online = None
            if online is not True:
                self.emulator_down = online is False
                self._idle_shutdown_failed = online is None
                return ScriptRuntimeDecision.READY

        # Selecting the task, publishing the overview and probing may take time.
        self.config.start_watching()
        if self.config.should_reload() or self.has_wakeup_request():
            return ScriptRuntimeDecision.RESCHEDULE
        logger.info('未来 30 分钟内无任务，关闭模拟器')
        # Windows 默认会在关机失败时重新启动模拟器再关机。首次等待不允许拉起。
        stopped = platform.emulator_stop(allow_restart=False) if cold_start else platform.emulator_stop()
        if stopped:
            self.emulator_down = True
            self._idle_login_pending = True
        else:
            # 平台层已经重试，避免每 30 秒重复执行整套关机流程。
            self._idle_shutdown_failed = True
            logger.warning('模拟器关闭失败，本轮空闲不再尝试关闭')
        return ScriptRuntimeDecision.READY

    def _wait_while_offline(self, next_run: datetime | None, deadline: datetime) -> ScriptRuntimeDecision:
        """轮询到点时只重选任务，等真正进入预热窗口再唤醒模拟器。"""
        if self._is_server_update_wait_active():
            return self._wait_until(min(deadline, self.server_update_wait_until))
        if next_run is None:
            return self._wait_until(deadline)
        wake_at = next_run - EMULATOR_STARTUP_LEAD
        if wake_at >= deadline:
            return self._wait_until(deadline)
        if wake_at > datetime.now() and not self.script.wait_until(wake_at):
            return ScriptRuntimeDecision.RESCHEDULE
        self._ensure_emulator_running('Wake emulator before next task')
        return self._wait_goto_main(deadline)

    def _wait_until(self, deadline: datetime) -> ScriptRuntimeDecision:
        if not self.script.wait_until(deadline):
            return ScriptRuntimeDecision.RESCHEDULE
        return ScriptRuntimeDecision.READY

    def _wait_goto_main(self, next_run: datetime) -> ScriptRuntimeDecision:
        """本轮首次等待前回庭院，之后原地等待。"""
        decision = self._prepare_idle_goto_main()
        if decision is not ScriptRuntimeDecision.READY:
            return decision
        self.device.release_during_wait()
        return self._wait_until(next_run)

    def handle_wait_during_idle(
        self, next_run: datetime | None, *, poll_until: datetime | None = None
    ) -> ScriptRuntimeDecision:
        """next_run 是真实计划，poll_until 只限制本轮最多等到何时。"""
        deadline = poll_until or next_run
        if deadline is None:
            raise ValueError('Idle wait requires a scheduler deadline')
        self.idle_waiting = True
        try:
            if self.config.script.optimization.idle_close_emulator_enable:
                decision = self._close_emulator_if_idle(next_run)
                if decision is not ScriptRuntimeDecision.READY:
                    return decision
            else:
                self._idle_shutdown_failed = False
            # 首次派发前只监听队列。回庭院会触发懒加载 Device，离线预热也会提前启动。
            # 等到期后由调度器重选任务，再由 prepare_task_execution 创建首个设备。
            if self.script.__dict__.get('device') is None:
                return self._wait_until(deadline)
            if self.emulator_down:
                return self._wait_while_offline(next_run, deadline)
            return self._wait_goto_main(deadline)
        finally:
            self.idle_waiting = False

    def poll_idle_invitation(self) -> bool:
        """Check an already running game without navigation or startup."""
        if not self.idle_waiting or self.emulator_down or self._is_server_update_wait_active():
            return False
        # Never instantiate Device here: that could launch an offline emulator.
        device = self.script.__dict__.get('device')
        if device is None or not device.app_is_running():
            return False
        from tasks.base_task_parent import BaseTaskParent
        if self._idle_invitation_handler is None:
            self._idle_invitation_handler = BaseTaskParent(config=self.config, device=device)
        handler = self._idle_invitation_handler
        handler.config, handler.device = self.config, device
        # A deliberately idle screen has no progress deadline. Begin one bounded
        # invitation transaction; _burst retains normal stuck checks and its own
        # fixed 10-second timeout on every subsequent screenshot.
        device.stuck_record_clear()
        try:
            device.screenshot()
            return handler._burst()
        finally:
            device.release_during_wait()
