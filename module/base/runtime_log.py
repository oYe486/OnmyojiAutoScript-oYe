"""只在显式标注的状态提示上合并重复输出，绝不参与任务计时。"""
from copy import copy
from contextvars import ContextVar
from dataclasses import dataclass, field
import logging
import os
import re
from time import perf_counter


# 引号包围的 JSON、字典值、查询参数、认证头和命令行选项。
_PRIVATE = re.compile(
    r"""(?i)(?<!\w)(?:[\w-]+[_-])?(?:password|passwd|pwd|token|accessToken|refreshToken|"""
    # Secret 也是秘闻的任务名。仅保留任务事件中的固定后缀，字段赋值照常脱敏。
    r"""cookie|authorization|secret(?![ \t]+(?:执行结束(?:，|$)|[─═]{3,}|→ |下次执行 |任务结束，|准备失败，|"""
    r"""准备阶段请求重新调度|恢复后再次失败，|已达到重启上限 |runtime outcome:))|api[_-]?key|account|密码|账号|令牌)"""
    r"""["']?(?:[ \t]*[:=：]\s*|[ \t]+)(?:bearer\s+)?"""
    r"""(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[^\s&,;}\]]+)""")
_HEADER = re.compile(r'(?im)\b(?:authorization|(?:set-)?cookie)\s*:\s*[^\r\n]+')
_BEARER = re.compile(r'(?i)\bbearer\s+\S+')
_ACTION = re.compile(r'^\[[\d.]+s\] (Click|Swipe|Drag) .*? @ (.+)$')


def redact(text):
    text = _HEADER.sub('[认证头已隐藏]', text)
    text = _PRIVATE.sub('[敏感字段已隐藏]', text)
    text = _BEARER.sub('[认证信息已隐藏]', text)
    return re.sub(r'(?i)(https?://)[^/\s@]+@', r'\1[认证信息已隐藏]@', text)


class SafeFormatter(logging.Formatter):
    def format(self, record):
        # 使用标准 traceback，保留堆栈但不展开局部变量。异常文本也经过过滤。
        return redact(super().format(record))


class MonitorFormatter(SafeFormatter):
    def format(self, record):
        view = copy(record)
        view.msg, view.args = display_message(record.getMessage()), ()
        return super().format(view)


def display_message(message):
    """文件保留原始计时和动作，浏览接口和实时监控共用简短展示。"""
    if os.environ.get('OAS_CLICK_TRACE') == '1':
        return message
    match = _ACTION.fullmatch(message)
    if match:
        action, target = match.groups()
        verb = {'Click': '点击', 'Swipe': '滑动', 'Drag': '拖动'}[action]
        if action == 'Click' and re.search(r' \d+\.\d+$', target):
            verb = '长按'
        return f'[{verb}] {target}'
    for action, label in (('Swipe', '滑动'), ('Drag', '拖动')):
        if re.match(r'^\[[\d.]+s\] ' + action + r' \(', message):
            return f'[{label}]'
    return message


@dataclass
class _State:
    message: str
    emitted: float
    level: int
    skipped: int = 0


@dataclass
class _Run:
    states: dict = field(default_factory=dict)
    retired_skips: int = 0
    wins: int = 0
    losses: int = 0
    seconds: float = 0.0


class RuntimeLog:
    def __init__(self, log):
        self.log = log
        self._run = ContextVar('runtime_log', default=None)

    def begin(self):
        return self._run.set(_Run())

    def _current(self):
        run = self._run.get()
        if run is None:
            run = _Run()
            self._run.set(run)
        return run

    def changed(self, key, message, *, interval=None, level=logging.INFO, stacklevel=2):
        states = self._current().states
        now = perf_counter()
        state = states.get(key)
        if (level < logging.ERROR and state and state.message == message and state.level == level
                and (interval is None or now - state.emitted < interval)):
            state.skipped += 1
            return
        suffix = f'（上个状态合并 {state.skipped} 条重复提示）' if state and state.skipped else ''
        states[key] = _State(message, now, level)
        self.log.log(level, '%s%s', message, suffix, stacklevel=stacklevel)

    def forget(self, key):
        """新阶段重新报告首次状态，不影响其他状态或任何业务计时。"""
        run = self._current()
        state = run.states.pop(key, None)
        if state:
            run.retired_skips += state.skipped

    def once(self, key, message):
        if key not in self._current().states:
            self.changed(key, message, stacklevel=3)

    def throttle(self, key, message, seconds=20, *, level=logging.INFO):
        self.changed(key, message, interval=seconds, level=level, stacklevel=3)

    def summary(self, key, message):
        state = self._current().states.pop(key, None)
        if state:
            self.log.info('%s，距上次提示 %.1f 秒，合并 %d 条重复提示',
                          message, perf_counter() - state.emitted, state.skipped, stacklevel=2)

    def battle_result(self, result, started):
        elapsed = perf_counter() - started
        run = self._current()
        if result is True:
            run.wins += 1
            label = '胜利'
        elif result is False:
            run.losses += 1
            label = '失败'
        else:
            self.log.info('[战斗结束] 结果未确认，耗时 %.1f 秒', elapsed)
            return
        run.seconds += elapsed
        self.log.info('[战斗结束] %s，耗时 %.1f 秒', label, elapsed)

    def end(self, token):
        run = self._current()
        self._run.reset(token)
        count = run.wins + run.losses
        if count:
            self.log.info('[通用战斗汇总] 胜 %d 场，负 %d 场，平均耗时 %.1f 秒',
                          run.wins, run.losses, run.seconds / count)
        skipped = run.retired_skips + sum(state.skipped for state in run.states.values())
        if skipped:
            self.log.info('[日志] 本次另合并 %d 条重复状态提示', skipped)
