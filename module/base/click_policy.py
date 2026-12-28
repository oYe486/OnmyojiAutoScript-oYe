"""只在声明了页面反馈的操作中使用。未接入的点击保留原有设备时序。"""
import os
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass


# 这些任务暂不迁移。只按实际任务类判定，避免共享设备或配置切换给下一任务留下状态。
EXCLUDED_TASKS = frozenset({'MetaDemon'})
_EXCLUDED_MODULES = tuple(f'tasks.{name}.' for name in EXCLUDED_TASKS)


def keep_original_clicks(task):
    return any(base.__module__.startswith(_EXCLUDED_MODULES) for base in type(task).__mro__)


@dataclass(frozen=True)
class ClickPolicy:
    kind: str
    reaction: tuple[float, float]
    stable: float
    attempts: int = 3
    retry: float = 2.0


NAVIGATION = ClickPolicy('导航', (0.35, 0.65), 0.35)
# 式神录和预设按钮需同时可见。两帧相隔 0.3 秒即可满足稳定要求，仍保留导航反应时间。
PRESET_ENTRY = ClickPolicy('预设入口', NAVIGATION.reaction, 0.25)
AFTER_CLOSE = ClickPolicy('关闭面板后', (0.40, 0.70), 0.50)
SELECT = ClickPolicy('选择', (0.25, 0.50), 0.25)
SUBMIT = ClickPolicy('提交', (0.25, 0.50), 0.25, attempts=1)


def trace_enabled():
    return os.environ.get('OAS_CLICK_TRACE') == '1'


@dataclass
class PreparedClick:
    device: object
    name: str
    consumed: bool = False
    backend: float = 0.0


_prepared = ContextVar('prepared_click', default=None)


@contextmanager
def prepared_click(device, name):
    """上层已用新截图等待反应时间。仅抵扣同设备、同动作的一次通用等待。"""
    click = PreparedClick(device, name)
    token = _prepared.set(click)
    try:
        yield click
    finally:
        _prepared.reset(token)


def consume_prepared_click(device, name):
    click = _prepared.get()
    if click is not None and not click.consumed and click.device is device and click.name == name:
        click.consumed = True
        return click
    return None
