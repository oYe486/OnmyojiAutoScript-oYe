# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
from datetime import time
from enum import Enum
from pydantic import BaseModel, Field, field_validator
from tasks.Component.config_base import ConfigBase, Time, TimeDelta
from tasks.Component.config_scheduler import Scheduler, TimingRule
from tasks.Utils.config_enum import ShikigamiClass


class SelectFriendList(str, Enum):
    """寄养面板的两个页签，仅用于运行时导航。"""
    SAME_SERVER = 'same_server'
    DIFFERENT_SERVER = 'different_server'


class UtilizeRule(str, Enum):
    TAIKO = '勾玉优先'
    FISH = '体力优先'


class UtilizeScheduler(Scheduler):
    priority: int = Field(default=2, description='priority_help')
    timing_rule: TimingRule = Field(default=TimingRule.CROSS_DAY, description='timing_rule_help')
    success_interval: TimeDelta = Field(default=TimeDelta(hours=6), description='success_interval_help')
    failure_interval: TimeDelta = Field(default=TimeDelta(hours=6), description='failure_interval_help')
    server_update: Time = Field(default=time(9), description='kekkai_utilize_time_help')


class UtilizeConfig(BaseModel):
    utilize_rule: UtilizeRule = Field(default=UtilizeRule.TAIKO, title='蹭卡类型', description='utilize_rule_help')
    is_utilize_harvest: bool = Field(default=True, title='是否领取蹭卡收获')
    shikigami_class: ShikigamiClass = Field(default=ShikigamiClass.N, description='shikigami_class_help')
    shikigami_order: int = Field(default=4, description='shikigami_order_help')

    @field_validator('utilize_rule', mode='before')
    @classmethod
    def migrate_utilize_rule(cls, value):
        if value in ('default', 'kaiko'):
            return UtilizeRule.TAIKO
        if value == 'fish':
            return UtilizeRule.FISH
        return value


class KekkaiUtilize(ConfigBase):
    scheduler: UtilizeScheduler = Field(default_factory=UtilizeScheduler)
    utilize_config: UtilizeConfig = Field(default_factory=UtilizeConfig)
