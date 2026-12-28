"""在任务自己的旧字段迁移完成后解析定时规则。无文件操作，不触碰已排好的时间。"""
from datetime import time, timedelta

from module.config.schedule_rules import PROFILES
from tasks.Component.config_scheduler import TimingRule as Rule


def migrate_schedules(model):
    for key in PROFILES:
        migrate_schedule(key, getattr(model, key))


def migrate_schedule(key, task):
    """整份配置和单任务导入必须在注入新字段默认值之前识别旧版规则。"""
    profile = PROFILES.get(key)
    if profile is None:
        return
    scheduler = task.scheduler
    old = 'timing_rule' not in scheduler.model_fields_set
    # 旧表单允许保存零间隔。沿用该任务的默认值，避免下一轮立即重复。
    for name in ('success_interval', 'failure_interval'):
        if getattr(scheduler, name) <= timedelta(0):
            setattr(scheduler, name, type(scheduler).model_fields[name].default)
    if old and key in {'hunt', 'abyss_shadows'}:
        # 旧任务同时取两个天数的较大值，界面只保留一个天数。
        scheduler.delay_date = max(scheduler.delay_date, min(31, scheduler.success_interval.days))
    if key == 'demon_encounter' and not time(17) <= scheduler.server_update < time(23):
        scheduler.server_update = time(17)
    if profile.rules == (Rule.TASK,):
        scheduler.timing_rule = Rule.TASK
    elif old:
        if key == 'mystery_shop' and task.shop_config.time_of_mystery != time.min:
            scheduler.timing_rule = Rule.TASK
            scheduler.server_update = task.shop_config.time_of_mystery
        elif key == 'kekkai_utilize' or 'scheduler' not in task.model_fields_set:
            scheduler.timing_rule = profile.default
        else:
            # 09:00 只在此处用于识别旧配置，运行时没有特殊时刻。
            scheduler.timing_rule = Rule.INTERVAL if scheduler.server_update == time(9) else Rule.DAILY
    elif scheduler.timing_rule not in profile.rules:
        raise ValueError(f'{key} 不支持所选定时规则')
