# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
from datetime import time
from enum import Enum

from pydantic import BaseModel, Field, model_validator


class ScheduleRule(str, Enum):
    FILTER = 'Filter'  # 默认的基于过滤器，（按照开发者设定的调度规则进行调度）
    FIFO = 'FIFO'  # 先来后到，（按照任务的先后顺序进行调度）
    PRIORITY = 'Priority'  # 基于优先级，同一个优先级的任务按照先来后到的顺序进行调度，优先级高的任务先调度


class Optimization(BaseModel):
    startup_task_shuffle_enable: bool = Field(default=False, description='startup_task_shuffle_enable_help')
    screenshot_interval: float = Field(default=0.3, description='screenshot_interval_help')
    combat_screenshot_interval: float = Field(default=1.0, description='combat_screenshot_interval_help')
    task_hoarding_duration: float = Field(default=0, description='task_hoarding_duration_help')
    idle_close_emulator_enable: bool = Field(default=False, description='idle_close_emulator_enable_help')
    schedule_rule: ScheduleRule = Field(default=ScheduleRule.FILTER, description='schedule_rule_help')

    @model_validator(mode='before')
    @classmethod
    def migrate_idle_strategy(cls, values):
        if not isinstance(values, dict) or 'idle_close_emulator_enable' in values:
            return values
        if values.get('when_task_queue_empty') not in ('close_emulator_or_goto_main', 'close_emulator_or_close_game'):
            return values
        # 旧设置的零间隔表示不主动关闭模拟器。仅在迁移开关时读取，运行时使用固定间隔。
        limit = values.get('close_emulator_limit_time')
        if isinstance(limit, str):
            try:
                limit = time.fromisoformat(limit)
            except ValueError:
                return values
        return {**values, 'idle_close_emulator_enable': limit not in (time.min, 0)}
