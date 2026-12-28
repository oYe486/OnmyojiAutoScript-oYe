# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
import copy
import datetime
import operator
import threading

from dataclasses import dataclass
from datetime import datetime, timedelta
from cached_property import cached_property
from threading import Lock

from module.base.filter import Filter
from module.config.config_updater import ConfigUpdater
from module.config.config_manual import ConfigManual
from module.config.config_watcher import ConfigWatcher
from module.config.config_menu import ConfigMenu
from module.config.config_model import ConfigModel
from module.config.config_state import ConfigState
from module.config.scheduler import TaskScheduler
from module.config.schedule_planner import plan_next
from module.config.idle import IDLE, IdleStore, select_idle
from module.config.manual import MANUAL, ManualStore, CooperationStore
from module.config.capabilities import unavailable_reason
from module.config.utils import *
from module.notify.notify import Notifier

from module.exception import ScriptError
from module.logger import logger, runtime_log


@dataclass(frozen=True)
class SchedulerPoll:
    """A scheduler recheck has a deadline, but is never an executable task."""
    next_run: datetime
    next_task_run: datetime | None


class Function:
    def __init__(self, key: str, data: dict):
        """
        输入的是每一个ConfigModel的一个字段对象
        :param data:
        """
        if isinstance(data, dict) is False:
            self.enable = False
            self.command = "Unknown"
            self.next_run = DEFAULT_TIME
            return
        if data.get("scheduler") is None:
            self.enable = False
            self.command = "Unknown"
            self.next_run = DEFAULT_TIME
            return

        self.enable: bool = data['scheduler']['enable']
        self.command: str = ConfigModel.type(key)
        next_run = data['scheduler']['next_run']
        if isinstance(next_run, str):
            next_run = datetime.strptime(next_run, "%Y-%m-%d %H:%M:%S")
        self.next_run: datetime = next_run
        priority = data['scheduler']['priority']
        if isinstance(priority, str):
            priority = int(priority)
        self.priority: int = priority
        if not isinstance(self.priority, int):
            logger.error(f"Invalid priority: {self.priority}")

        # self.enable = deep_get(data, keys="Scheduler.Enable", default=False)
        # self.command = deep_get(data, keys="Scheduler.Command", default="Unknown")
        # self.next_run = deep_get(data, keys="Scheduler.NextRun", default=DEFAULT_TIME)

    def __str__(self):
        enable = "Enable" if self.enable else "Disable"
        return f"{self.command} ({enable}, {self.priority}, {str(self.next_run)})"

    __repr__ = __str__

    def __eq__(self, other):
        if not isinstance(other, Function):
            return False

        if self.command == other.command and self.next_run == other.next_run:
            return True
        else:
            return False


def name_to_function(name):
    """
    Args:
        name (str):

    Returns:
        Function:
    """
    function = Function({})
    function.command = name
    function.enable = True
    return function


class Config(ConfigState, ConfigManual, ConfigWatcher, ConfigMenu):

    def __init__(self, config_name: str, task=None) -> None:
        """

        :param config_name:
        :param task:
        """
        super().__init__(config_name)  # 调用 ConfigState 的初始化方法
        super(ConfigManual, self).__init__()
        super(ConfigWatcher, self).__init__()
        super(ConfigMenu, self).__init__()
        self._loaded_mtime = self.get_mtime()
        self.model = ConfigModel(config_name=config_name)
        # A saved running_task is not evidence of a live execution.
        self.model.running_task = ''
        self.scheduler_update_dt = None  # 调度器更新时间

    def __getattr__(self, name):
        """
        一开始是打算直接继承ConfigModel的，但是pydantic会接管所有的变量
        故而选择持有ConfigModel
        :param name:
        :return:
        """
        try:
            return getattr(self.model, name)
        except AttributeError:
            # 这个导致 大量的无用log
            # logger.error(f'can not ask this variable {name}')
            return None  # 或者抛出异常，或者返回其他默认值

    @cached_property
    def lock_config(self) -> Lock:
        return Lock()

    @cached_property
    def notifier(self):
        notifier = Notifier(self.model.script.error.notify_config, enable=self.model.script.error.notify_enable)
        notifier.config_name = self.config_name.upper()
        logger.info(f'Notifier: {notifier.config_name}')
        return notifier

    def gui_args(self, task: str) -> str:
        """
        获取给gui显示的参数
        :return:
        """
        return self.model.gui_args(task=task)

    def get_arg(self, task: str, group: str, argument: str):
        """

        :param task:
        :param group:
        :param argument:
        :return: str/int/float
        """
        try:
            return self.data[task][group][argument]
        except:
            logger.exception(f'have no arg {task}.{group}.{argument}')

    def set_arg(self, task: str, group: str, argument: str, value) -> None:
        """

        :param task:
        :param group:
        :param argument:
        :param value:
        :return:
        """
        try:
            self.data[task][group][argument] = value
        except:
            logger.exception(f'have no arg {task}.{group}.{argument}')

    def reload(self, *, prune_manual=False):
        # Snapshot tokens BEFORE reading the latest configuration. A request
        # created during that read must not be erased using an older decision.
        requests = self.manual_store.snapshot() if prune_manual else {}
        active = self.model.running_task
        loaded_mtime = self.get_mtime()
        self.model = ConfigModel(config_name=self.config_name)
        self._loaded_mtime = loaded_mtime
        self.model.running_task = active
        for key, (token, _) in requests.items():
            scheduler = getattr(getattr(self.model, key, None), 'scheduler', None)
            if (unavailable_reason(key) or scheduler is None or not scheduler.enable
                    or scheduler.execution_mode != MANUAL):
                self.manual_store.consume(key, token)

    def save(self) -> None:
        """
        保存配置文件
        :return:
        """
        self.model.save()

    @cached_property
    def idle_store(self):
        return IdleStore(self.config_name)

    @cached_property
    def manual_store(self):
        return ManualStore(self.config_name)

    @cached_property
    def cooperation_store(self):
        return CooperationStore(self.config_name)

    def consume_cooperation_request(self, selected):
        """Consume the selected token only after runtime preparation succeeds."""
        token = getattr(selected, 'cooperation_request', None)
        return (selected.command == 'WantedQuests' and bool(token)
                and self.cooperation_store.consume('wanted_quests', token))

    def is_manual(self, task):
        model = getattr(getattr(self, 'model', None), convert_to_underscore(task), None)
        return getattr(getattr(model, 'scheduler', None), 'execution_mode', None) == MANUAL

    def update_scheduler(self) -> None:
        """
        更新调度器， 设置pending_task and waiting_task
        :return:
        """
        pending_task = []
        waiting_task = []
        error = []
        self.scheduler_update_dt = datetime.now()
        manual_requests = {}
        manual_retries = {}
        cooperation_requests = self.cooperation_store.pending()
        cooperation_pending = []
        for key, (token, run_at) in self.manual_store.snapshot().items():
            scheduler = getattr(getattr(self.model, key, None), 'scheduler', None)
            if (unavailable_reason(key) or scheduler is None or not scheduler.enable
                    or scheduler.execution_mode != MANUAL):
                # Queries and running tasks may hold an old model. Only filter
                # this view; destructive cleanup requires an explicit reload.
                continue
            if run_at is None:
                manual_requests[key] = token
            else:
                manual_retries[key] = (token, datetime.fromisoformat(run_at))
        manual_pending = []
        manual_keys = []
        for key, value in self.model.dict().items():
            if unavailable_reason(key):
                continue
            func = Function(key, value)
            if key == 'wanted_quests' and key in cooperation_requests:
                func.enable = True
                func.next_run = self.scheduler_update_dt
                func.cooperation_request = cooperation_requests[key]
                cooperation_pending.append(func)
                continue
            if not func.enable:
                continue
            if value['scheduler'].get('execution_mode') == MANUAL:
                manual_keys.append(key)
            if key in manual_requests:
                func.next_run = self.scheduler_update_dt
                func.manual_request = manual_requests[key]
                manual_pending.append(func)
                continue
            if value['scheduler'].get('execution_mode') == MANUAL:
                if key not in manual_retries:
                    continue
                func.retry_request, func.next_run = manual_retries[key]
            if value['scheduler'].get('execution_mode') == IDLE:
                continue
            if key == 'abyss_shadows' and isinstance(func.next_run, datetime):
                scheduler = self.model.abyss_shadows.scheduler
                effective = max(func.next_run, self.scheduler_update_dt)
                if not scheduler.is_open(effective):
                    func.next_run = scheduler.within_open_window(effective)
            if key == 'demon_retreat' and isinstance(func.next_run, datetime):
                scheduler = self.model.demon_retreat.scheduler
                effective = max(func.next_run, self.scheduler_update_dt)
                if not scheduler.is_open(effective):
                    func.next_run = scheduler.next_weekly_run(effective)
            if not isinstance(func.next_run, datetime):
                error.append(func)
            elif func.next_run < self.scheduler_update_dt:
                pending_task.append(func)
            else:
                waiting_task.append(func)

        # f = Filter(regex=r"(.*)", attr=["command"])
        # f.load(self.SCHEDULER_PRIORITY)
        if pending_task:
            pending_task = TaskScheduler.schedule(rule=self.model.script.optimization.schedule_rule,
                                                  pending=pending_task)
            order = self.__dict__.get('startup_task_order')
            if self.model.script.optimization.startup_task_shuffle_enable:
                # Filter/FIFO do not themselves honor numeric priority. Establish
                # strict groups even when the startup draw did not shuffle.
                pending_task = sorted(pending_task, key=operator.attrgetter("priority"))
                if order is not None:
                    pending_task = order.apply(pending_task, running=self.model.running_task)
            # 防止正在运行的任务被新上来的pending队列中的任务给顶替掉
            if self.model.running_task and pending_task:
                for i, obj in enumerate(pending_task):
                    if obj.command == self.model.running_task:
                        pending_task.insert(0, pending_task.pop(i))
                        logger.debug(f'{self.model.running_task} is running')
                        break
        if waiting_task:
            # waiting_task = f.apply(waiting_task)
            waiting_task = sorted(waiting_task, key=operator.attrgetter("next_run"))
        if error:
            pending_task = error + pending_task

        manual_order = {key: index for index, key in enumerate(manual_requests)}
        manual_pending.sort(key=lambda task: manual_order[convert_to_underscore(task.command)])
        pending_task = cooperation_pending + pending_task
        self.pending_task = manual_pending + pending_task
        self.waiting_task = waiting_task
        self.normal_pending_task = manual_pending + pending_task
        self.normal_waiting_task = waiting_task.copy()
        self.idle_status = []
        self.idle_ready_at = None
        idle_keys = [key for key in self.model.model_fields
                     if not unavailable_reason(key)
                     and getattr(getattr(self.model, key), 'scheduler', None) is not None
                     and getattr(self.model, key).scheduler.enable
                     and getattr(self.model, key).scheduler.execution_mode == IDLE]
        if idle_keys:
            candidates, self.idle_status, self.idle_ready_at = select_idle(
                self, self.scheduler_update_dt, manual_pending + pending_task, waiting_task)
            if not self.pending_task and candidates:
                key = candidates[0]
                task = Function(key, self.model.dict()[key])
                task.next_run = self.scheduler_update_dt
                self.pending_task = [task]
        self.manual_status = [
            {'name': ConfigModel.type(key),
             'status': '等待执行' if key in manual_requests or key in manual_retries else '等待手动执行'}
            for key in manual_keys]
        self.immediate_status = [{'name': ConfigModel.type(key)} for key in manual_requests]

    def get_next(self) -> Function | SchedulerPoll:
        """
        获取下一个要执行的任务
        :return:
        """
        self.update_scheduler()

        if self.pending_task:
            queue = ' → '.join(f.command for f in self.pending_task)
            runtime_log.changed(('queue', self.config_name), f'[调度] 待执行 {len(self.pending_task)} 项，{queue}')
            task = self.pending_task[0]
            self.task = task
            logger.debug("[调度] 选中 %s", task)
            return task

        # The 30-second refresh is not work. Keep it out of the task queue and
        # carry the real horizon separately for emulator shutdown and preheat.
        if not self.waiting_task or self.manual_status or self.idle_status:
            scheduled = self.waiting_task[0].next_run if self.waiting_task else None
            poll_at = self.scheduler_update_dt + timedelta(seconds=30)
            if self.idle_ready_at is not None:
                poll_at = min(poll_at, self.idle_ready_at)
            if scheduled is None or poll_at < scheduled:
                horizon = self.idle_ready_at or scheduled
                message = f'下次计划 {horizon}' if horizon else '暂无后续计划，等待请求或配置变化'
                runtime_log.throttle(('queue', self.config_name), f'[空闲] {message}', 300)
                return SchedulerPoll(poll_at, self.idle_ready_at or scheduled)

        task = copy.deepcopy(self.waiting_task[0])
        runtime_log.throttle(('queue', self.config_name),
                             f'[空闲] 下一项为 {task.command}，计划 {task.next_run}', 300)
        return task

    def get_schedule_data(self) -> dict[str, dict]:
        """
        按当前配置刷新总览；没有启用任务时返回空列表，不选择执行任务。
        :return:
        """
        self.update_scheduler()
        running = {}
        if self.pending_task:
            task = self.pending_task[0]
            running = {"name": task.command, "next_run": str(task.next_run)}

        pending = []
        for p in self.pending_task[1:]:
            item = {"name": p.command, "next_run": str(p.next_run)}
            pending.append(item)

        waiting = []
        for w in self.waiting_task:
            if self.is_manual(w.command) and not getattr(w, 'retry_request', None):
                continue
            item = {"name": w.command, "next_run": str(w.next_run)}
            waiting.append(item)

        data = {"running": running, "pending": pending, "waiting": waiting}
        if self.immediate_status:
            data['immediate'] = self.immediate_status
        if self.manual_status:
            data['manual'] = self.manual_status
            if self.model.running_task and self.is_manual(self.model.running_task):
                data['running'] = {'name': self.model.running_task, 'next_run': str(self.scheduler_update_dt)}
                data['pending'] = [{'name': task.command, 'next_run': str(task.next_run)}
                                   for task in self.pending_task if task.command != self.model.running_task]
        if self.idle_status:
            active = self.model.running_task
            if active and any(item['name'] == active for item in self.idle_status):
                data['running'] = {'name': active, 'next_run': str(self.scheduler_update_dt)}
                data['pending'] = [{'name': task.command, 'next_run': str(task.next_run)}
                                   for task in self.normal_pending_task]
                for item in self.idle_status:
                    if item['name'] == active:
                        item['status'] = '闲时执行中'
            # Idle tasks have their own state rather than their obsolete next_run.
            idle_names = {item['name'] for item in self.idle_status}
            data['waiting'] = [item for item in waiting if item['name'] not in idle_names]
            data['idle'] = self.idle_status
        # A queued request is not the task currently inside its game flow.
        # Preserve the active task even after it saved a future next_run or
        # changed execution mode, and put every other request in pending order.
        active = self.model.running_task
        if self.pending_task or active:
            data['active_task'] = active or ''
        active_model = getattr(self.model, convert_to_underscore(active), None) if active else None
        if active == 'Restart' or (active and getattr(getattr(active_model, 'scheduler', None), 'enable', False)):
            data['running'] = {'name': active, 'next_run': str(self.scheduler_update_dt)}
            data['pending'] = [{'name': task.command, 'next_run': str(task.next_run)}
                               for task in self.pending_task if task.command != active]
            data['waiting'] = [item for item in data['waiting'] if item['name'] != active]
        suspended = self.__dict__.get('suspended_tasks', [])
        if suspended:
            names = {item['name'] for item in suspended}
            if data['running'].get('name') in names:
                data['running'] = {}
            data['pending'] = [item for item in data['pending'] if item['name'] not in names]
            data['waiting'] = [item for item in data['waiting'] if item['name'] not in names]
            # A live suspended task is still pending resumption. Keep it in
            # the standard queue too, so every overview refresh/client retains
            # its row even without support for the extra suspension metadata.
            resume = [{'name': item['name'],
                       'next_run': item.get('next_run', str(self.scheduler_update_dt))}
                      for item in suspended if item['name'] != active]
            immediate_names = {item['name'] for item in self.immediate_status}
            requested = [item for item in data['pending'] if item['name'] in immediate_names]
            ordinary = [item for item in data['pending'] if item['name'] not in immediate_names]
            data['pending'] = requested + resume + ordinary
            data['suspended'] = list(suspended)
        return data

    def task_call(self, task: str = None, force_call=True):
        """
        回调任务，这会是在任务结束后调用
        :param task: 调用的任务的大写名称
        :param force_call:
        :return:
        """
        task = convert_to_underscore(task)
        if unavailable_reason(task):
            logger.warning(unavailable_reason(task))
            return False
        if self.model.deep_get(self.model, keys=f'{task}.scheduler.next_run') is None:
            raise ScriptError(f"Task to call: `{task}` does not exist in user config")

        task_enable = self.model.deep_get(self.model, keys=f'{task}.scheduler.enable')
        if self.model.deep_get(self.model, keys=f'{task}.scheduler.execution_mode') in (IDLE, MANUAL):
            return False
        if force_call or task_enable:
            logger.info(f"Task call: {task}")
            next_run = datetime.now().replace(
                microsecond=0
            )
            self.model.deep_set(self.model, keys=f'{task}.scheduler.next_run', value=next_run)
            getattr(self.model, task).scheduler.plan_reason = '任务联动触发'
            self.save()
            return True
        else:
            logger.info(f"Task call: {task} (skipped because disabled by user)")
            return False

    def safe_save(self, update):
        """重载后通过回调修改新对象，保留其他进程对无关字段的修改。"""
        with self.lock_config:
            self.reload()
            update()
            self.save()

    def task_delay(self, task: str, start_time: datetime = None,
                   success: bool = None, server: bool = True, target: datetime = None) -> None:
        """兼容旧入口。start_time 表示计算基准，任务调用方统一传完成时刻。"""
        now = start_time or datetime.now()
        task = convert_to_underscore(task or self.task.command)
        with self.lock_config:
            self.reload()
            task_object = getattr(self.model, task, None)
            scheduler = getattr(task_object, 'scheduler', None)
            if scheduler is None or unavailable_reason(task):
                logger.warning(f'No schedulable task named {task}')
                return
            if scheduler.execution_mode in (IDLE, MANUAL):
                return
            if success is None and target is None:
                raise ScriptError('设置下次执行时间需要任务结果或指定时间')
            plan = plan_next(task, task_object, now, success=success, server=server, target=target)
            if plan.next_run is None:
                logger.warning(plan.reason)
                return
            scheduler.next_run = plan.next_run
            scheduler.plan_reason = plan.reason
            self.save()
        logger.info(f'[计划] {task} 下次执行 {plan.next_run}（{plan.reason}）')


if __name__ == '__main__':
    config = Config(config_name='oas1')
    config.notifier.push(title="0000", content="dddddddd")

    # print(config.get_next())
