"""Validate a scheduler draft without mutating live settings, then optionally commit it."""
import re
from datetime import datetime, time, timedelta

from pydantic import TypeAdapter, ValidationError

from module.config.config_model import ConfigModel
from module.config.idle import TIMED, TIME_FIELDS
from module.config.schedule_planner import Plan, plan_next
from module.config.utils import merge_config_changes, update_config_json
from tasks.Component.config_base import TimeDelta


_INTERVAL = TypeAdapter(TimeDelta)


def _parse_field(field, value):
    """Use the server schema, never a client-supplied type or range."""
    kind = field['type']
    if kind == 'enum' and value in field['enumEnum']:
        return value
    if kind == 'boolean':
        if type(value) is bool:
            return value
        if isinstance(value, str) and value.lower() in ('true', 'false', '0', '1'):
            return value.lower() in ('true', '1')
    if kind == 'integer' and (type(value) is int or isinstance(value, str) and re.fullmatch(r'-?[0-9]+', value)):
        number = int(value)
        # ConfigBase substitutes defaults on out-of-range legacy input. An
        # interactive edit must be rejected instead, before model validation.
        if 'minimum' in field and number < field['minimum']:
            raise ValueError(f'不能小于 {field["minimum"]}')
        if 'maximum' in field and number > field['maximum']:
            raise ValueError(f'不能大于 {field["maximum"]}')
        return number
    if isinstance(value, str):
        if kind == 'time':
            return datetime.strptime(value, '%H:%M:%S').time()
        if kind == 'date_time':
            return datetime.strptime(value, '%Y-%m-%d %H:%M:%S')
        if kind == 'time_delta':
            interval = _INTERVAL.validate_python(value)
            if field['name'] in ('success_interval', 'failure_interval') and interval <= timedelta(0):
                raise ValueError('间隔必须大于零')
            return interval
    raise ValueError('格式或选项不正确')


def _draft(model, key, changes):
    fields = {v['name']: v for v in model.script_task(key).get('scheduler', [])}
    if not fields or not changes.keys() <= fields.keys():
        raise ValueError('任务没有调度器，或包含不可编辑的调度字段')
    task = getattr(model, key)
    scheduler = task.scheduler
    values = scheduler.model_dump(mode='json')
    for name, value in changes.items():
        try:
            values[name] = _parse_field(fields[name], value)
        except (ValueError, OverflowError, TypeError):
            raise ValueError(f'调度字段 {name} 的格式、范围或选项无效') from None
    if key in ('hunt', 'abyss_shadows') and 'delay_date' in changes:
        # Legacy versions took max(delay_date, success_interval.days).
        values['success_interval'] = timedelta(days=1)
    try:
        candidate = type(scheduler).model_validate(values)
    except ValidationError as exc:
        raise ValueError(exc.errors()[0]['msg']) from None
    if key == 'demon_encounter' and not time(17) <= candidate.server_update < time(23):
        raise ValueError('逢魔之时执行时刻应在 17:00（含）至 23:00（不含）之间')
    if key == 'wanted_quests':
        if 'server_update_am' in changes and not time(6) <= candidate.server_update_am < time(18):
            raise ValueError('上午悬赏执行时刻应在 06:00（含）至 18:00（不含）之间')
        if 'server_update_pm' in changes and candidate.server_update_pm < time(18):
            raise ValueError('下午悬赏执行时刻应在 18:00（含）至次日 00:00（不含）之间')
    return task.model_copy(update={'scheduler': candidate})


def _plan(key, task, changes, recalculate, *, preview):
    scheduler = task.scheduler
    explicit = 'next_run' in changes
    if explicit and recalculate:
        raise ValueError('不能同时指定下次执行时间和重新计算')
    if scheduler.execution_mode != TIMED:
        if explicit or recalculate:
            raise ValueError('只有定时执行才能指定时间或重新计算')
        return Plan(None, None, '手动与闲时执行不使用定时计划', False)
    plan = plan_next(key, task, datetime.now(), target=scheduler.next_run if explicit else None,
                     success=None if explicit else True, preview=preview or not recalculate)
    if recalculate and not plan.can_recalculate:
        raise ValueError(plan.reason)
    if not preview and not recalculate and not explicit:
        # Save the recurring rule without replacing the pending occurrence.
        return Plan(scheduler.next_run, scheduler.next_run, scheduler.plan_reason, plan.can_recalculate)
    return plan


def preview_schedule(model, key, changes, recalculate=False):
    return _plan(key, _draft(model, key, changes), changes, recalculate, preview=True)


def schedule_argument(model, key, name, value):
    """Validate non-time options edited through the legacy single-field route."""
    task = _draft(model, key, {name: value})
    return getattr(task.scheduler, name)


def apply_schedule(path, key, changes, recalculate=False):
    """Revalidate against the latest JSON inside the lock, including X/Y pairs."""
    plan = None
    mode_changed = False

    def edit(latest):
        nonlocal plan, mode_changed
        # Passing config_name alone to ConfigModel would re-read the locked file.
        model = ConfigModel(**{k: v for k, v in latest.items() if k != 'config_name'})
        previous = getattr(model, key).scheduler
        task = _draft(model, key, changes)
        scheduler = task.scheduler
        plan = _plan(key, task, changes, recalculate, preview=False)
        mode_changed = (previous.enable != scheduler.enable or previous.execution_mode != scheduler.execution_mode)
        names = set(changes)
        if recalculate or 'next_run' in names:
            scheduler.next_run = plan.next_run
            scheduler.plan_reason = plan.reason
            names.update(('next_run', 'plan_reason'))
        if not names:
            return latest
        # ConfigModel accepts the original shop key. Writing a partial rich_man
        # alongside it would shadow the old task, including its pending plan.
        stored_key = ('weekly_purchase' if key == 'rich_man' and key not in latest
                      and 'weekly_purchase' in latest else key)
        raw = latest.get(stored_key, {}).get('scheduler', {})
        if not raw or recalculate or names & (TIME_FIELDS - {'next_run'}):
            names.add('timing_rule')
            if 'timing_rule' not in raw:
                # Persist the fields used by legacy task-specific migrations
                # together with the now-explicit rule.
                names.update(('server_update', 'delay_date'))
        if key in ('hunt', 'abyss_shadows') and 'delay_date' in changes:
            names.add('success_interval')
        saved = scheduler.model_dump(mode='json')
        before = {name: raw[name] for name in names if name in raw}
        after = {name: saved[name] for name in names}
        return merge_config_changes(latest, {stored_key: {'scheduler': before}}, {stored_key: {'scheduler': after}})

    update_config_json(path, edit, require_existing=True)
    return plan, mode_changed
