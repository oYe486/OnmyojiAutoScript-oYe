"""定时计划的统一入口。只计算，不读写文件，不访问执行队列和设备。"""
from dataclasses import dataclass
from datetime import datetime, time, timedelta
import random

from module.config.schedule_rules import PROFILES, WEEKLY
from module.config.utils import nearest_future
from tasks.Component.config_scheduler import ExecutionMode, TimingRule as Rule
from tasks.Component.config_switch_week import Week
from tasks.GuildBanquet.config import Weekday


@dataclass(frozen=True)
class Plan:
    next_run: datetime | None
    latest: datetime | None
    reason: str
    can_recalculate: bool = True


def _seconds(clock: time) -> int:
    return clock.hour * 3600 + clock.minute * 60 + clock.second


def _weekly(now, day, clock):
    days = (day - now.weekday()) % 7 or 7
    return datetime.combine(now.date() + timedelta(days=days), clock)


def _frog_round(now, advance):
    # 本轮已经参与，预约下一场。夜间休息到次日中午。
    cutoff = now.replace(minute=0, second=0, microsecond=0)
    if now.hour < 10:
        cutoff = cutoff.replace(hour=12)
    elif now.hour < 22:
        cutoff += timedelta(hours=4 - now.hour % 2)
    else:
        cutoff = cutoff.replace(hour=12) + timedelta(days=1)
    # 旧配置可以填零或超过一轮的时长，下注时刻必须落在该轮内。
    seconds = max(1, min(_seconds(advance), 2 * 3600 - 1))
    return cutoff - timedelta(seconds=seconds), cutoff


def _open_time(key, task, target):
    """显式时间、重试和周期都遵守硬性开放窗口。"""
    s = task.scheduler
    if key in ('demon_retreat', 'abyss_shadows'):
        return s.within_open_window(target)
    if key == 'demon_encounter' and not 17 <= target.hour < 23:
        day = target.date() + timedelta(days=int(target.hour >= 23))
        clock = s.server_update if 17 <= s.server_update.hour < 23 else time(17)
        return datetime.combine(day, clock)
    if key == 'area_boss' and target.hour < 6:
        return datetime.combine(target.date(), time(6))
    if key == 'duel' and not 12 <= target.hour < 23:
        return datetime.combine(target.date() + timedelta(days=int(target.hour >= 23)), time(12))
    if key == 'mystery_shop' and target.weekday() not in (2, 5):
        clock = target.time() if s.timing_rule == Rule.INTERVAL else s.server_update
        return min(_weekly(target, day, clock) for day in (2, 5))
    if key == 'hunt':
        start = time(6) if target.weekday() < 4 else time(17)
        if not start <= target.time() <= time(23):
            return s.next_open_run(target)
    if key == 'dokan' and task.dokan_config.weekend_abyss_enable and target.weekday() >= 4:
        return _weekly(target, 0, s.server_update)
    return target


def _task_success(key, task, now):
    s = task.scheduler
    if key in WEEKLY:
        day = getattr(s, 'weekly_day', Week.mon)
        return _weekly(now, list(Week).index(day), s.server_update), f'每{day.value} {s.server_update}'
    if key == 'guild_banquet':
        cfg = task.guild_banquet_time
        days = list(Weekday)
        return min(_weekly(now, days.index(cfg.day_1), cfg.run_time_1),
                   _weekly(now, days.index(cfg.day_2), cfg.run_time_2)), '下一次寮宴会'
    if key == 'mystery_shop':
        return min(_weekly(now, day, s.server_update) for day in (2, 5)), '神秘商店每周三、周六'
    if key == 'frog_boss':
        return _frog_round(now, task.frog_boss_config.before_end_frog)[0], '下一轮对弈竞猜'
    if key == 'demon_encounter':
        day = now.date() + timedelta(days=int(now.hour >= 17))
        clock = s.server_update if 17 <= s.server_update.hour < 23 else time(17)
        return datetime.combine(day, clock), '逢魔之时开放时段'
    if key == 'demon_retreat':
        return s.next_weekly_run(now, completed=True), '下周六首领退治'
    if key == 'abyss_shadows':
        return s.next_daily_run(now), '狭间暗域开放日'
    if key == 'hunt':
        days = max(s.delay_date, s.success_interval.days, 1)
        day = now.date() + timedelta(days=days)
        return datetime.combine(day, s.execution_time(day)), '麒麟' if day.weekday() < 4 else '阴界之门'
    raise ValueError(f'任务缺少专用时间计算规则：{key}')


def _automatic(key, task, now, success, server):
    s = task.scheduler
    if key == 'wanted_quests':
        return s.next_refresh_run(now), '悬赏封印下一轮'
    if not success:
        if key == 'demon_encounter' and not 17 <= now.hour < 23:
            return _open_time(key, task, now), '等待逢魔开放'
        if key == 'mystery_shop' and now.weekday() not in (2, 5):
            return _open_time(key, task, now), '等待神秘商店开放'
        return now + s.failure_interval, f'失败后重试，间隔 {s.failure_interval}'
    if key == 'dokan' and task.dokan_config.weekend_abyss_enable and now.weekday() >= 3:
        return _weekly(now, 0, s.server_update), '道馆跳过周末，安排在周一'
    if not server and key != 'demon_retreat':
        return now + s.success_interval, f'成功后间隔 {s.success_interval}'
    if PROFILES[key].rules == (Rule.TASK,) or s.timing_rule == Rule.TASK:
        return _task_success(key, task, now)
    if s.timing_rule == Rule.DAILY:
        day = now.date() + timedelta(days=s.delay_date)
        return datetime.combine(day, s.server_update), f'完成后第 {s.delay_date} 天 {s.server_update}'
    target = now + s.success_interval
    if s.timing_rule == Rule.CROSS_DAY and target.date() > now.date():
        return datetime.combine(target.date(), s.server_update), f'间隔 {s.success_interval} 后跨日，改用 {s.server_update}'
    return target, f'成功后间隔 {s.success_interval}'


def _delay_limit(key, task, now, base):
    close = time(23, 59, 59)
    if key in ('demon_retreat', 'demon_encounter', 'duel', 'hunt'):
        close = time(22, 59, 59)
    elif key == 'guild_banquet':
        close = time(21, 59, 59)
    elif key == 'wanted_quests' and base.hour < 18:
        close = time(17, 59, 59)
    end = datetime.combine(base.date(), close)
    if key == 'frog_boss':
        _, cutoff = _frog_round(now, task.frog_boss_config.before_end_frog)
        end = min(end, cutoff - timedelta(seconds=1))
    remaining = max(0, int((end - base).total_seconds()))
    return min(_seconds(task.scheduler.float_time), remaining)


def plan_next(task: str, task_config, now: datetime, *, success=True, target=None,
              server=True, preview=False) -> Plan:
    """now 是任务结束或用户重算的本地时刻。预览不抽签，返回最早和最晚时间。"""
    s = task_config.scheduler
    if s.execution_mode != ExecutionMode.TIMED:
        return Plan(None, None, '手动与闲时执行不使用定时计划', False)
    if task not in PROFILES:
        raise ValueError(f'未注册定时规则：{task}')
    now = now.replace(microsecond=0)
    if target is not None:
        # 单次指令不和周期取最小值，也不叠加随机延迟。
        value = nearest_future(target if isinstance(target, list) else [target]).replace(microsecond=0)
        if task in ('abyss_shadows', 'demon_retreat'):
            value = max(now, value)
        planned = _open_time(task, task_config, value)
        reason = '单次指定执行时间' if success is None else '任务指定下次执行时间'
        if success is False:
            reason = '任务指定重试时间'
        if planned != value:
            reason += '，顺延至开放时刻'
        return Plan(planned, planned, reason)
    if success is None:
        raise ValueError('请提供任务结果或指定下次执行时间')
    if task == 'kekkai_activation' and success:
        return Plan(None, None, '需在游戏中读取结界卡剩余时间，或直接指定下次执行时间', False)

    base, reason = _automatic(task, task_config, now, success, server)
    earliest = _open_time(task, task_config, base)
    if earliest != base:
        reason += '，顺延至开放时刻'
    # 普通失败遵守重试时长。保留有独立重试窗口的活动原有浮动规则。
    jitter = server and (success or task in ('demon_retreat', 'abyss_shadows', 'wanted_quests'))
    maximum = _delay_limit(task, task_config, now, earliest) if jitter else 0
    if preview:
        return Plan(earliest, earliest + timedelta(seconds=maximum), reason)
    if maximum:
        delay = random.randint(0, maximum)
        reason += f'，随机延迟 {delay} 秒'
        earliest += timedelta(seconds=delay)
    return Plan(earliest, earliest, reason)
