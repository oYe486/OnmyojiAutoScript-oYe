# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey

import zerorpc
import zmq
import re
import cv2
import time
import os
import inflection
import json

from datetime import date
import threading
from module.device.device import Device
from typing import Any, Callable
from datetime import datetime, timedelta
from pathlib import Path
from cached_property import cached_property
from pydantic import BaseModel, ValidationError
from threading import Thread
from multiprocessing.queues import Queue
from module.config.utils import convert_to_underscore, filepath_config
from module.config.config import Config, SchedulerPoll
from module.config.startup_order import StartupTaskOrder
from module.device.env import IS_WINDOWS
from module.base.utils import load_module
from module.base.decorator import del_cached_property
from module.atom.scatter import RuleScatter
from module.logger import logger, runtime_log
from module.exception import *
from module.server.i18n import I18n
from module.image.rpc import ensure_image_server_ready, set_image_low_spec_mode
from module.ocr.preparation import OcrPreparation
from module.ocr.rpc import (
    ensure_ocr_server_ready,
    set_ocr_logging_enabled,
    set_ocr_low_spec_mode,
    set_ocr_model_size,
)
from module.script import ScriptRuntimeController, ScriptRuntimeDecision
from module.script.activity_guard import ActivityGuard
from tasks.Restart.server_update import delay_pending_tasks_for_server_update, is_server_update_window
from module.server.error_evidence import persist

_log_switch_lock = threading.Lock()#线程锁


class Script:
    _ocr: OcrPreparation | None = None
    _ocr_due: datetime | None = None

    def __init__(self, config_name: str ='oas') -> None:
        logger.hr('Start', level=0)
        self.server = None
        self.state_queue: Queue = None
        self._emulator_down = False
        self.runtime = ScriptRuntimeController(self)
        self._ocr = OcrPreparation()
        self.gui_update_task: Callable = None  # 回调函数, gui进程注册当每次config更新任务的时候更新gui的信息
        self.config_name = config_name
        self.startup_task_order = StartupTaskOrder()
        # Failure count of tasks
        # Key: str, task name, value: int, failure count
        self.failure_record = {}
        self._error_restart_count = 0
        self._error_restart_pending = False
        self.last_task_runtime_outcome: dict[str, Any] | None = None
        # 运行loop的线程
        self.loop_thread: Thread = None
        # 低配模式属于进程级运行参数，只在脚本进程创建时读取一次。
        # OASX 中途修改配置不会影响正在运行的脚本。
        self.low_spec_mode = bool(self.config.script.device.low_spec_mode)
        set_image_low_spec_mode(self.low_spec_mode)
        set_ocr_low_spec_mode(self.low_spec_mode)
        # 低配模式与普通模式统一使用现有 PaddleOCR medium 模型，
        # 避免小模型降低关键文字的识别稳定性。
        set_ocr_model_size('medium')
        self.resource_precache_enable = bool(
            self.config.script.device.resource_precache_enable
        )
        if self.low_spec_mode:
            logger.info(
                'Low spec mode enabled: frame cache=10s, '
                'OCR model=medium, OCR timeout=30s, OCR cache=2s, '
                'image threshold unchanged'
            )

    @cached_property
    def config(self) -> "Config":
        try:
            from module.config.config import Config
            config = Config(config_name=self.config_name)
            config.startup_task_order = self.startup_task_order
            device = self.__dict__.get('device')
            if device is not None:
                # The device is shared across tasks; keep its live settings
                # bound to the same configuration used by the scheduler.
                device.config = config
            return config
        except RequestHumanTakeover:
            logger.critical('脚本需要人工处理，请检查错误日志和截图')
            exit(1)
        except Exception as e:
            logger.exception(e)
            exit(1)

    @cached_property
    def device(self) -> Device | None:
        try:
            from module.device.device import Device
            device = Device(config=self.config)
            return device
        except Exception as e:
            if isinstance(e, RequestHumanTakeover):
                logger.critical('脚本需要人工处理，请检查错误日志和截图')
            else:
                logger.exception(e)
            self._error_context = ('Device', e)
            self.save_error_log()
            exit(1)

    @cached_property
    def checker(self):
        """
        占位函数，在alas中是检查服务器是否正常的
        :return:
        """
        return None

    def save_error_log(self):
        # Diagnostic failures must not consume the original exception or change recovery.
        command, exc = self.__dict__.pop('_error_context', ('', None))
        try:
            opts = self.config.script.error
            if opts.save_error:
                folder = persist(Path('log/error'), self.config_name, command, exc,
                                 self.__dict__.get('device'), getattr(logger, 'log_file', None), opts)
                logger.warning(f'已保存异常现场 {folder}')
        except Exception as error:
            logger.warning(f'异常现场保存不完整: {type(error).__name__}')

    def init_server(self, port: int) -> int:
        """
        初始化zerorpc服务，返回端口号
        :return:
        """
        self.server = zerorpc.Server(self)
        try:
            self.server.bind(f'tcp://127.0.0.1:{port}')
            return port
        except zmq.error.ZMQError:
            logger.error(f"Ocr server cannot bind on port {port}")
            return None

    def run_server(self) -> None:
        """
        启动zerorpc服务
        :return:
        """
        self.server.run()

    def gui_args(self, task: str) -> str:
        """
        获取给gui显示的参数
        :return:
        """
        return self.config.gui_args(task=task)

    def gui_menu(self) -> str:
        """
        获取给gui显示的菜单
        :return:
        """
        return self.config.gui_menu

    def gui_task(self, task: str) -> str:
        """
        获取给gui显示的任务 的参数的具体值
        :return:
        """
        return self.config.model.gui_task(task=task)

    def gui_set_task(self, task: str, group: str, argument: str, value) -> bool:
        """
        设置给gui显示的任务 的参数的具体值
        :return:
        """
        # 验证参数
        task = convert_to_underscore(task)
        group = convert_to_underscore(group)
        argument = convert_to_underscore(argument)
        # pandtic验证
        if isinstance(value, str):
            if len(value) == 8:
                try:
                    value = datetime.strptime(value, '%H:%M:%S').time()
                except ValueError:
                    pass


        path = f'{task}.{group}.{argument}'
        task_object = getattr(self.config.model, task, None)
        group_object = getattr(task_object, group, None)
        argument_object = getattr(group_object, argument, None)

        if argument_object is None:
            logger.error(f'[配置] 找不到字段 {path}')
            return False

        try:
            setattr(group_object, argument, value)
            argument_object = getattr(group_object, argument, None)
            logger.info(f'[配置] 更新字段 {path}')
            self.config.save()  # 我是没有想到什么方法可以使得属性改变自动保存的
            return True
        except ValidationError as e:
            logger.error(f'[配置] {path} 校验失败，{type(e).__name__}')
            return False

    @zerorpc.stream
    def gui_mirror_image(self):
        """
        获取给gui显示的镜像
        :return: cv2的对象将 numpy 数组转换为字节串。接下来MsgPack 进行序列化发送方将图像数据转换为字节串
        """
        # return msgpack.packb(cv2.imencode('.jpg', self.device.screenshot())[1].tobytes())
        img = cv2.cvtColor(self.device.screenshot(), cv2.COLOR_RGB2BGR)
        self.device.stuck_record_clear()
        ret, buffer = cv2.imencode('.jpg', img)
        yield buffer.tobytes()

    def _gui_update_tasks(self) -> None:
        """
        获取更新任务后 pending waiting 的任务 和 当前的任务的数据。打包给gui显示
        :return:
        """
        schedule = self.config.get_schedule_data()
        data = {"task": schedule["running"],
                "pending": schedule["pending"], "waiting": schedule["waiting"]}

        if self.gui_update_task is not None:
            self.gui_update_task(data)

    def _gui_set_status(self, status: str) -> None:
        """
        设置给gui显示的状态
        :param status: 可以在gui中显示的状态 有 "Init", "Empty"(不显示), "Run"(运行中), "Error", "Free"(空闲)
        :return:
        """
        data = {"status": status}
        if self.gui_update_task is not None:
            self.gui_update_task(data)

    def gui_task_list(self) -> str:
        """
        获取给gui显示的任务列表
        :return:
        """
        result = {}
        for key, value in self.config.model.dict().items():
            if isinstance(value, str):
                continue
            if "scheduler" not in value:
                continue

            scheduler = value["scheduler"]
            item = {"enable": scheduler["enable"],
                    "next_run": str(scheduler["next_run"])}
            key = self.config.model.type(key)
            result[key] = item
        return json.dumps(result)

    def wait_until(self, future):
        """
        Wait until a specific time.

        Args:
            future (datetime):

        Returns:
            bool: True if wait finished, False if config changed.
        """
        # A maintenance wait inside an immediate handoff still has a live
        # parent task. Keep its model available until the handoff finishes.
        if self._ocr is not None and not self.immediate_execution.servicing:
            self._ocr.pause()
        future = future + timedelta(seconds=1)
        self.config.start_watching()
        next_invitation_check = 0
        while 1:
            now = datetime.now()
            if now > future:
                return True
            if self.runtime.has_wakeup_request():
                return False
            if (self._ocr is not None and self._ocr_due is not None
                    and self._ocr_due - now <= timedelta(seconds=15)
                    and not self.runtime._is_server_update_wait_active()):
                self._ocr.prepare()
                self._ocr_due = None
            now_monotonic = time.monotonic()
            if now_monotonic >= next_invitation_check:
                handled_invitation = self.runtime.poll_idle_invitation()
                next_invitation_check = time.monotonic() + 5
                if handled_invitation and self.config.cooperation_store.pending():
                    return False
            # if self.stop_event is not None:
            #     if self.stop_event.is_set():
            #         logger.info("Update event detected")
            #         logger.info(f"[{self.config_name}] exited. Reason: Update")
            #         exit(0)

            time.sleep(1)

            if self.config.should_reload():
                return False

    @cached_property
    def activity_guard(self):
        return ActivityGuard(lambda: self.config, self.config_name,
                             refresh=self._refresh_activity_config)

    def _refresh_activity_config(self):
        event = self.config.config_reload_event
        # Current server processes do not supply a shared reload event. Poll
        # metadata too, so a long rest can respond to saved frontend settings.
        stamp = Path(filepath_config(self.config_name)).stat().st_mtime_ns
        previous = getattr(self, '_activity_config_stamp', stamp)
        if stamp != previous or (event is not None and event.is_set()):
            if event is not None:
                event.clear()
            self.config.reload()
            self.config.scheduler_update_dt = None
        self._activity_config_stamp = stamp

    def get_next_task(self) -> str:
        """
        获取下一个任务的名字, 大驼峰。
        :return:
        """
        while True:
            self.config.reload(prune_manual=True)
            task = self.config.get_next()
            # 驻守必须显式开启；普通任务启用、清票结束或旧内存标记均不授权驻守。
            if (self.config.meta_demon.scheduler.enable
                    and self.config.meta_demon.meta_demon_config.resident_enable
                    and not getattr(task, 'manual_request', None)
                    and task.next_run > datetime.now()):
                logger.debug('超鬼王已启用，进入驻守助战检查')
                self.run_meta_demon_resident()
                if self._error_restart_pending:
                    return 'Restart'
                self.config.reload(prune_manual=True)
                task = self.config.get_next()
            polling = isinstance(task, SchedulerPoll)
            self.config.task = None if polling else task
            if self.state_queue:
                self.publish_schedule()
            now = datetime.now()
            # 任务时间到了返回任务名称
            if task.next_run <= now:
                if polling:
                    continue
                if (not getattr(task, 'manual_request', None)
                        and (getattr(task, 'cooperation_request', None) or getattr(task, 'retry_request', None)
                             or not self.config.is_manual(task.command))
                        and self.activity_guard.checkpoint(allow_manual_interrupt=True)):
                    continue
                return task.command
            self.activity_guard.reset_continuous()
            # 根据策略执行等待逻辑
            self._ocr_due = task.next_task_run if polling else task.next_run
            try:
                decision = self.runtime.handle_wait_during_idle(
                    self._ocr_due, poll_until=task.next_run)
            finally:
                self._ocr_due = None
            if decision == ScriptRuntimeDecision.RESCHEDULE:
                logger.info('[空闲] 收到刷新请求，重新检查任务队列')
                del_cached_property(self, "config")
            elif decision == ScriptRuntimeDecision.FAILED:
                logger.warning('[空闲] 准备失败，重新加载配置并调度')
                del_cached_property(self, "config")
            if self._error_restart_pending:
                return 'Restart'

    def exception_handler(self, e: Exception, command: str) -> None:
        # 处理御魂溢出
        from tasks.Utils.post_diagnotor import PostDiagnotor, AnalyzeType
        image = getattr(self.__dict__.get('device'), 'image', None)
        # image为None则不做处理
        if image is None:
            return
        analyse_type = PostDiagnotor().handle(e=e, command=command, image=image)
        if analyse_type == AnalyzeType.SoulOverflow:
            self.config.task_call('SoulsTidy')
            time.sleep(1)

    def _reset_task_runtime_outcome(self) -> None:
        self.last_task_runtime_outcome = None
        if 'config' in self.__dict__:
            self.config.task_runtime_outcome = None

    def _set_task_runtime_outcome(self, task: str, status: str, wait_until: datetime | None = None) -> None:
        outcome = {
            'task': task,
            'status': status,
        }
        if wait_until is not None:
            outcome['wait_until'] = wait_until
        self.last_task_runtime_outcome = outcome
        if 'config' in self.__dict__:
            self.config.task_runtime_outcome = outcome

    def _capture_task_runtime_outcome(self, command: str) -> None:
        outcome = getattr(self.config, 'task_runtime_outcome', None)
        self.last_task_runtime_outcome = outcome if isinstance(outcome, dict) else None
        if self.last_task_runtime_outcome is None:
            return
        status = self.last_task_runtime_outcome.get('status')
        if status == 'server_update_delayed':
            wait_until = self.last_task_runtime_outcome.get('wait_until')
            logger.info(f'{command} runtime outcome: server_update_delayed (wait_until={wait_until})')
            if isinstance(wait_until, datetime):
                self.runtime.server_update_wait_until = wait_until
                self.runtime.server_update_wait_log_until = None

    def _delay_tasks_for_server_update(self, task: str, reason: str) -> bool:
        if not is_server_update_window():
            return False

        delay_target = delay_pending_tasks_for_server_update(self.config, reason=reason)
        self._set_task_runtime_outcome(task=task, status='server_update_delayed', wait_until=delay_target)
        return True

    def prepare_main_page(self) -> bool:
        """Prepare the courtyard once when entering idle wait without loading a separate task."""
        from module.atom.click import RuleClick
        from tasks.GameUi.game_ui import GameUi
        from tasks.GameUi.page import page_main

        self._reset_task_runtime_outcome()
        RuleClick.reset_task_points()
        set_ocr_logging_enabled(self.config.global_game.ocr.save_ocr_log)
        try:
            self.device.stuck_record_clear()
            self.device.screenshot()
            return bool(GameUi(config=self.config, device=self.device).ui_goto_page(page_main))
        except (GamePageUnknownError, GameStuckError, GameTooManyClickError, GameNotRunningError) as exc:
            if self._delay_tasks_for_server_update(
                    task='IdleMainPage', reason=f'{type(exc).__name__} while preparing idle courtyard'):
                self._capture_task_runtime_outcome('IdleMainPage')
                return False
            self._handle_task_exception(exc, 'IdleMainPage')
            return False
        except Exception as exc:
            self._handle_task_exception(exc, 'IdleMainPage')
            return False

    @cached_property
    def immediate_execution(self):
        from module.script.immediate import ImmediateExecution
        return ImmediateExecution(self)

    def publish_schedule(self):
        if self.state_queue:
            self.state_queue.put({'_task_pid': os.getpid(),
                                  '_active_task': self.config.model.running_task,
                                  'schedule': self.config.get_schedule_data()})

    def _finish_task_page(self, command: str) -> None:
        """正常结束后确认庭院；超鬼王保留活动页供驻守使用。"""
        if command in ('MetaDemon', 'Restart', 'GameStartup'):
            return
        outcome = getattr(self.config, 'task_runtime_outcome', None)
        if isinstance(outcome, dict) and outcome.get('status') == 'server_update_delayed':
            return
        from tasks.GameUi.game_ui import GameUi
        from tasks.GameUi.page import page_main

        logger.info(f'{command} 任务结束，返回庭院')
        self.device.screenshot()
        if not GameUi(config=self.config, device=self.device).ui_goto_page(page_main):
            raise GameStuckError(f'{command} 任务结束后返回庭院失败')
        self.runtime.idle_main_prepared = True

    def run_meta_demon_resident(self):
        """Run observation through the normal device/guard/error lifecycle."""
        from module.config.config import Function
        # Observation must not start the game or run environment preparation,
        # which may navigate away from the page selected by the user.
        device = self.__dict__.get('device')
        if (not self.config.meta_demon.scheduler.enable
                or not self.config.meta_demon.meta_demon_config.resident_enable
                or device is None or self._emulator_down
                or self.runtime._is_server_update_wait_active()
                or not device.app_is_running()):
            return
        previous = self.config.task
        previous_activity = self.config.__dict__.get('meta_demon_resident_activity')

        def activity(active):
            if active:
                # Assistance may leave the courtyard confirmed by the previous
                # task. Disabling residency must restore the normal idle policy.
                self.runtime.idle_main_prepared = False
            command = 'MetaDemon' if active else ''
            if self.config.model.running_task != command:
                self.config.model.running_task = command
                self.publish_schedule()

        self.config.meta_demon_resident_activity = activity
        self.config.task = Function('meta_demon', self.config.model.model_dump()['meta_demon'])
        try:
            self.config.model.running_task = ''
            self.publish_schedule()
            if self._ocr is not None:
                self._ocr.wait_ready()
            self.device.stuck_record_clear()
            self.device.click_record_clear()
            RuleScatter.begin_task('MetaDemon')
            try:
                self.run('MetaDemon', resident=True)
            finally:
                RuleScatter.end_task('MetaDemon')
        finally:
            if self._ocr is not None:
                self._ocr.pause()
            self.config.model.running_task = ''
            self.config.task = previous
            if previous_activity is None:
                self.config.__dict__.pop('meta_demon_resident_activity', None)
            else:
                self.config.meta_demon_resident_activity = previous_activity
            self.publish_schedule()

    def run(self, command: str, *, resident=False) -> bool:
        """
        :param command:  大写驼峰命名的任务名字
        :return:
        """
        from module.config.capabilities import unavailable_reason
        if resident and (command != 'MetaDemon' or not (
                self.config.meta_demon.scheduler.enable
                and self.config.meta_demon.meta_demon_config.resident_enable)):
            return True
        reason = unavailable_reason(command)
        if reason:
            logger.error(reason)
            return False
        if command == 'start' or command == 'goto_main':
            logger.error(f'Invalid command `{command}`')

        if command == 'Restart':
            self._check_error_restart_allowed(command)
        # Login and recovery may be invoked inside environment preparation.
        if self._ocr is not None and command in ('GameStartup', 'Restart'):
            self._ocr.wait_ready()
        if command == 'Restart':
            # 消费本次恢复请求。若重启本身再次出错，保留新请求。
            self._error_restart_pending = False
        self.config.immediate_checkpoint = self.immediate_execution.checkpoint
        self._reset_task_runtime_outcome()
        from module.atom.click import RuleClick
        RuleClick.reset_task_points()
        set_ocr_logging_enabled(self.config.global_game.ocr.save_ocr_log)
        guard = self.activity_guard
        # Also applies to recovery runs which bypass get_next_task().
        from module.config.config import Config
        manual = False if resident else Config.is_manual(self.config, command)
        selected = getattr(self.config, 'task', None)
        if getattr(selected, 'cooperation_request', None) or getattr(selected, 'retry_request', None):
            manual = False
        if getattr(selected, 'command', None) == command and getattr(selected, 'manual_request', None):
            manual = True
        if command in ('GameStartup', 'Restart') and getattr(selected, 'manual_request', None):
            manual = True
        if resident:
            manual = False  # Automatic listening/assists never inherit an exemption.
        waited = False if manual else guard.checkpoint()
        device = self.device
        # Do not attribute an earlier task's frames to a new startup failure.
        if device is not None:
            getattr(device, '__dict__', {}).pop('_diagnostic_cache', None)
        if waited:
            device.stuck_record_clear()
            device.click_record_clear()
            device.invalidate_image_batch_cache()
        previous_guard = getattr(device, 'activity_guard', None)
        device.activity_guard = None if manual else guard
        guard.start()
        from module.config.idle import IDLE, IdleExecution, limits_for
        from module.config.utils import convert_to_underscore
        idle_execution = None
        log_scope = runtime_log.begin()
        try:
            try:
                idle_key = convert_to_underscore(command)
                idle_model = getattr(getattr(self.config, 'model', None), idle_key, None)
                idle_scheduler = getattr(idle_model, 'scheduler', None)
                if (not resident and idle_scheduler is not None and idle_scheduler.execution_mode == IDLE
                        and not getattr(selected, 'cooperation_request', None)
                        and not self._error_restart_pending):
                    if limits_for(idle_key, idle_model) is None:
                        logger.warning(f'{command}: 闲时任务尚未适配或缺少有效目标限制')
                        return True
                    idle_execution = IdleExecution(self.config, idle_key)
                    self.config.idle_execution = idle_execution
                if command == 'GameStartup':
                    # 首次启动和空闲唤醒都只打开游戏并确认登录。
                    if self._delay_tasks_for_server_update(command, 'Initial game startup'):
                        return False
                    from tasks.Restart.login import LoginHandler
                    self.device.app_start(planned=True)
                    if not LoginHandler(config=self.config, device=self.device).app_handle_login():
                        self._request_error_restart(command)
                        return False
                    return True
                if command == 'Restart':
                    if self._delay_tasks_for_server_update(command, 'Error recovery'):
                        self._capture_task_runtime_outcome(command)
                        return True
                    from tasks.Restart.script_task import ScriptTask as RestartTask
                    self._error_restart_count += 1
                    limit = self.config.model.restart.restart_config.error_restart_limit
                    logger.warning(f'异常重启游戏 {self._error_restart_count}/{limit}')
                    RestartTask(config=self.config, device=self.device).run()
                    return True
                self.device.screenshot()
                module_name = 'script_task'
                module_path = str(Path.cwd() / 'tasks' / command / (module_name + '.py'))
                logger.debug(f'module_path: {module_path}, module_name: {module_name}')
                task_module = load_module(module_name, module_path)
                instance = task_module.ScriptTask(config=self.config, device=self.device)
                if resident:
                    instance.run_resident()
                else:
                    try:
                        instance.run()
                    except TaskEnd:
                        self._finish_task_page(command)
                        raise
                    self._finish_task_page(command)
                    return True
            finally:
                # Include failing tasks, before error handling/recovery starts.
                guard.finish()
                if idle_execution is not None:
                    idle_execution.finish()
        except Exception as e:
            return self._handle_task_exception(e, command)
        finally:
            runtime_log.end(log_scope)
            device.activity_guard = previous_guard
            self.config.__dict__.pop('idle_execution', None)
            requested = self.config.__dict__.pop('meta_demon_residency_requested', None)
            if requested is not None:
                self.runtime.meta_demon_residency_requested = bool(requested)
        return False

    def _prepare_emulator_window(self) -> None:
        """选出第一项可执行任务后，再处理已有的模拟器窗口。"""
        settings = self.config.script.device
        if not IS_WINDOWS or settings.run_background_only:
            return
        from module.device.platform2.platform_windows import minimize_by_name, show_window_by_name
        if settings.emulator_window_minimize:
            minimize_by_name(settings.handle)
        else:
            show_window_by_name(settings.handle)

    def loop(self):
        if self._ocr is None:
            self._ocr = OcrPreparation()
        try:
            return self._schedule_loop()
        finally:
            self._ocr.close()
            self._ocr = None

    def _schedule_loop(self):
        with _log_switch_lock:
            logger.set_file_logger(self.config_name, do_cleanup=True)
        start_day = date.today()
        logger.info(f'[调度] 启动配置 {self.config_name}')
        if self.resource_precache_enable:
            logger.info('[启动] 正在预热 OCR 模型')
            try:
                self._ocr.wait_ready(active=False)
            except Exception as exc:
                logger.exception(exc)
                raise ScriptError('OCR model resource precache failed') from exc
            logger.info('[启动] OCR 预热完成')
        self.config.model.running_task = ''

        # Snapshot once per process start, after warmup; UI overview refreshes
        # and later Config object replacements only reuse the resulting ranks.
        self.config.update_scheduler()
        self.startup_task_order.initialize(
            self.config.pending_task,
            enabled=self.config.script.optimization.startup_task_shuffle_enable,
        )
        if self.state_queue is not None:
            self.state_queue.put({'_startup_task_order': self.startup_task_order,
                                  '_startup_pid': os.getpid(),
                                  'schedule': self.config.get_schedule_data()})

        while 1:
            self._ocr.pause()
            if date.today() > start_day:
                with _log_switch_lock:
                    logger.set_file_logger(self.config_name, do_cleanup=True)
                start_day = date.today()

            task = ""
            try:
                # Get task
                task = 'Restart' if self._error_restart_pending else self.get_next_task()
                selected = None if self._error_restart_pending else getattr(self.config, 'task', None)
                manual_request = getattr(selected, 'manual_request', None)
                retry_request = getattr(selected, 'retry_request', None)
                # Overlap loading with device preparation. Never consume a
                # queued request or start a task timer before the model is ready.
                if not getattr(self.runtime, 'server_update_wait_until', None):
                    self._ocr.prepare(active=True)
                if self.__dict__.get('device') is None:
                    self._prepare_emulator_window()
                decision = self.runtime.prepare_task_execution(task)
                if decision == ScriptRuntimeDecision.READY:
                    self._ocr.wait_ready()
            except Exception as e:
                self._handle_task_exception(e, task)
                # 本轮 prepare 失败,重新调度
                del_cached_property(self, 'config')
                continue

            if decision == ScriptRuntimeDecision.RESCHEDULE:
                logger.info(f'[调度] {task} 准备阶段请求重新调度')
                del_cached_property(self, 'config')
                continue
            if decision == ScriptRuntimeDecision.FAILED:
                logger.warning(f'[调度] {task} 准备失败，重新加载配置并调度')
                del_cached_property(self, 'config')
                continue

            # Run
            if getattr(selected, 'cooperation_request', None):
                if not self.config.consume_cooperation_request(selected):
                    continue
            if manual_request or retry_request:
                from module.config.utils import convert_to_underscore
                key = convert_to_underscore(task)
                # Preparation may have reloaded configuration. Recheck before
                # consuming exactly the selected request, immediately before run.
                self.config.reload()
                scheduler = getattr(self.config.model, key).scheduler
                from module.config.idle import IDLE
                if (not scheduler.enable or not self.config.is_manual(task)
                        or not self.config.manual_store.consume(key, manual_request or retry_request)):
                    continue
            source = ('异常恢复' if task == 'Restart' else '手动请求' if manual_request else
                      '手动任务重试' if retry_request else '协作悬赏' if getattr(selected, 'cooperation_request', None)
                      else '闲时' if getattr(self.config, 'normal_pending_task', None) == [] else '定时')
            log_started = time.perf_counter()
            logger.info(f'[调度] 开始执行 `{task}`，来源为{source}')
            self.device.stuck_record_clear()
            self.device.click_record_clear()
            logger.hr(task, level=0)
            self.config.model.running_task = task
            self.publish_schedule()
            RuleScatter.begin_task(task)
            try:
                success = self.run(inflection.camelize(task))
            finally:
                RuleScatter.end_task(task)
            self.config.model.running_task = ''
            self.publish_schedule()
            logger.info(f'[调度] 结束执行 `{task}`，{"正常返回" if success else "未成功"}，'
                        f'耗时 {time.perf_counter() - log_started:.1f} 秒')

            # Check failures
            # failed = deep_get(self.failure_record, keys=task, default=0)
            failed = self.failure_record[task] if task in self.failure_record else 0
            failed = 0 if success else failed + 1
            # deep_set(self.failure_record, keys=task, value=failed)
            self.failure_record[task] = failed
            if failed > self.config.model.restart.restart_config.error_restart_limit:
                logger.critical(f'[恢复] {task} 恢复后再次失败，脚本已停止，请检查任务设置和错误截图')
                # 恢复后再次失败时停止脚本。
                self.config.notifier.push(
                    title=f'{I18n.trans_zh_cn(task)}{task}',
                    content=f"<{self.config_name}> 任务恢复后再次失败，脚本已停止，请上线查看"
                )
                # 关闭模拟器
                if self.config.script.error.error_repeated:
                    self.device.emulator_stop()
                exit(1)

            if success:
                del_cached_property(self, 'config')
                continue
            elif self.config.script.error.handle_error:
                # self.config.task_delay(success=False)
                del_cached_property(self, 'config')
                # self.checker.check_now()
                continue
            else:
                break

    def _check_error_restart_allowed(self, command: str) -> None:
        """异常退出、任务报错和恢复重试共用当前配置进程的次数上限。"""
        settings = self.config.model.restart.restart_config
        if not settings.error_restart:
            self._error_restart_pending = False
            logger.critical('异常重启已关闭，停止脚本')
            self.config.notifier.push(
                title='异常重启',
                content=f'<{self.config_name}> 异常重启已关闭，脚本已停止，请手动处理',
            )
            raise SystemExit(1)
        limit = settings.error_restart_limit
        if self._error_restart_count >= limit:
            self._error_restart_pending = False
            logger.critical(f'[恢复] {command} 已达到重启上限 {self._error_restart_count}/{limit}，停止脚本')
            self.config.notifier.push(
                title=f'{I18n.trans_zh_cn(command)}{command}',
                content=f'<{self.config_name}> 异常重启次数已达上限 {limit} 次，脚本已停止，请上线查看',
            )
            raise SystemExit(1)

    def _request_error_restart(self, command: str) -> None:
        """恢复请求只保存在进程内，实际重启时计次。"""
        self._check_error_restart_allowed(command)
        self._error_restart_pending = True

    def _handle_task_exception(self, e: Exception, command: str) -> bool:
        """
        统一处理任务执行 / 准备阶段抛出的异常。
        Returns:
            True  -> 视为正常结束或已请求恢复,
                     调度器继续推进
            False -> 视为失败,脚本继续运行
        对致命异常 (ScriptError / RequestHumanTakeover / 未识别 Exception)
        在内部直接 exit(1)。
        """
        if isinstance(e, TaskEnd):
            self._capture_task_runtime_outcome(command)
            return True

        self._error_context = (command, e)
        self.save_error_log()
        if isinstance(e, GameNotRunningError):
            logger.warning(e)
            self.exception_handler(e=e, command=command)
            self._request_error_restart(command)
            return True

        if isinstance(e, (GameStuckError, GameTooManyClickError)):
            logger.error(e)
            self.exception_handler(e=e, command=command)
            self.config.notifier.push(title=f'{I18n.trans_zh_cn(command)}{command}',
                                      content=f"<{self.config_name}> GameStuckError or GameTooManyClickError")
            self._request_error_restart(command)
            logger.warning('任务异常，10 秒后执行重启恢复；如正在手动操作，请停止脚本')
            self.device.sleep(10)
            return False

        if isinstance(e, GameBugError):
            logger.warning(e)
            self.exception_handler(e=e, command=command)
            logger.warning('游戏客户端异常，申请重启恢复')
            self._request_error_restart(command)
            self.device.sleep(10)
            return False

        if isinstance(e, GamePageUnknownError):
            logger.info('请检查服务器维护状态和网络连接')
            logger.critical('无法确认当前游戏页面')
            self.exception_handler(e=e, command=command)
            self.config.notifier.push(
                title=f'{I18n.trans_zh_cn(command)}{command}',
                content=f"<{self.config_name}> GamePageUnknownError",
            )
            self._request_error_restart(command)
            self.device.sleep(10)
            return False

        if isinstance(e, ScriptError):
            logger.critical(e)
            self.exception_handler(e=e, command=command)
            logger.critical('请保留对应时间的日志和截图以便排查')
            self.config.notifier.push(
                title=f'{I18n.trans_zh_cn(command)}{command}',
                content=f"<{self.config_name}> ScriptError",
            )
            exit(1)

        if isinstance(e, RequestHumanTakeover):
            logger.critical(e)
            self.exception_handler(e=e, command=command)
            logger.critical('脚本需要人工处理，请检查错误日志和截图')
            self.config.notifier.push(
                title=f'{I18n.trans_zh_cn(command)}{command}',
                content=f"<{self.config_name}> RequestHumanTakeover",
            )
            exit(1)

        # generic
        logger.exception(e)
        self.exception_handler(e=e, command=command)
        self.config.notifier.push(
            title=f'{I18n.trans_zh_cn(command)}{command}',
            content=f"<{self.config_name}> Exception occured",
        )
        exit(1)
        return False

    def start_loop(self) -> None:
        """
        创建一个线程，运行loop
        :return:
        """
        if self.loop_thread is None:
            self.loop_thread = Thread(target=self.loop, name='Script_loop')
            self.loop_thread.start()


if __name__ == "__main__":
    ensure_image_server_ready()
    ensure_ocr_server_ready()
    script = Script("oas1")
    script.loop()
