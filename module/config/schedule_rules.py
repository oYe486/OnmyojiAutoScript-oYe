"""定时任务能力表。只决定如何排期，不参与任务启用、筛选或排序。"""
from dataclasses import dataclass

from tasks.Component.config_scheduler import TimingRule as Rule


COMMON = (Rule.INTERVAL, Rule.DAILY, Rule.CROSS_DAY)
WEEKLY = {'rich_man', 'weekly_trifles', 'secret', 'six_realms'}
# 这些任务平时可以按间隔执行，周目标或跳过周末时还会用到执行时刻。
WEEKLY_OVERRIDE = {'bondling_fairyland', 'duel', 'true_orochi', 'dokan'}


@dataclass(frozen=True)
class Profile:
    default: Rule
    hint: str = ''
    rules: tuple[Rule, ...] = COMMON
    # 专用规则只列真正可用的通用时间字段，独立任务字段由各自的 schema 提供。
    fields: tuple[str, ...] = ()


def dedicated(hint, *fields):
    return Profile(Rule.TASK, hint, (Rule.TASK,), fields)


# 显式列出各任务，避免新增任务只接入菜单却漏掉排期。新模板的默认值与旧配置迁移分开。
PROFILES = {
    'area_boss': Profile(Rule.DAILY, '每天 06:00 开放，过早的计划顺延至 06:00。'),
    'experience_youkai': Profile(Rule.DAILY),
    'gold_youkai': Profile(Rule.DAILY),
    'nian': Profile(Rule.DAILY, '识别到冷却时间时，按冷却结束时刻安排。'),
    'realm_raid': Profile(Rule.INTERVAL),
    'ryou_toppa': Profile(Rule.INTERVAL),
    'kekkai_utilize': Profile(Rule.CROSS_DAY, '两次未能寄养时，5 分钟后重试。'),
    'kekkai_activation': dedicated('读取游戏内的结界卡剩余时间。找不到卡时按换卡设置或失败间隔重试。',
                                   'failure_interval'),
    'demon_encounter': dedicated('每天 17:00 至 23:00 开放，23:00 关闭。', 'server_update'),
    'daily_trifles': Profile(Rule.DAILY),
    'talisman_pass': Profile(Rule.INTERVAL),
    'pets': Profile(Rule.INTERVAL),
    'souls_tidy': Profile(Rule.INTERVAL),
    'delegation': Profile(Rule.DAILY),
    'exploration': Profile(Rule.INTERVAL),
    'wanted_quests': dedicated('每天 06:00 和 18:00 刷新，完成后安排下一轮。'),
    'tako': Profile(Rule.INTERVAL),
    'orochi': Profile(Rule.INTERVAL),
    'sougenbi': Profile(Rule.INTERVAL),
    'fallen_sun': Profile(Rule.INTERVAL),
    'eternity_sea': Profile(Rule.INTERVAL),
    'six_realms': dedicated('定时模式完成本周目标后，安排到下周一。', 'server_update'),
    'activity_simple': Profile(Rule.INTERVAL),
    'activity_common': Profile(Rule.INTERVAL),
    'activity_common_2': Profile(Rule.INTERVAL),
    'auto_cake': Profile(Rule.DAILY),
    'meta_demon': Profile(Rule.INTERVAL, '普通任务按此规则排期。疲劳等待与驻守开关独立生效。'),
    'frog_boss': dedicated('按竞猜轮次和「提前多久竞猜」安排下一次。'),
    'float_parade': Profile(Rule.DAILY),
    'quiz': Profile(Rule.DAILY),
    'kitty_shop': Profile(Rule.DAILY),
    'nian_true': Profile(Rule.DAILY),
    'main_story': Profile(Rule.INTERVAL),
    'lbs': Profile(Rule.DAILY),
    'bondling_fairyland': Profile(Rule.INTERVAL, '达到契忆上限后，安排在下周二。'),
    'evo_zone': Profile(Rule.INTERVAL),
    'goryou_realm': Profile(Rule.INTERVAL),
    'chess': Profile(Rule.INTERVAL),
    'hero_test': Profile(Rule.INTERVAL),
    'memory_scrolls': Profile(Rule.INTERVAL, '小绘卷满额时优先使用任务内指定的时间。'),
    'true_orochi': Profile(Rule.INTERVAL, '本周打满两次后安排到下周一。'),
    'rich_man': dedicated('按每周指定的星期和时刻执行。', 'server_update'),
    'secret': dedicated('按每周指定的星期和时刻执行。', 'server_update'),
    'weekly_trifles': dedicated('按每周指定的星期和时刻执行。', 'server_update'),
    'mystery_shop': Profile(Rule.TASK, '仅每周三、周六开放。任务专用规则按下一个开放日排期。',
                            COMMON + (Rule.TASK,), ('server_update',)),
    'duel': Profile(Rule.INTERVAL, '开放时段为 12:00 至 23:00。完成本周目标后按指定星期排期。'),
    'netherworld': Profile(Rule.INTERVAL),
    'collective_missions': Profile(Rule.DAILY),
    'hunt': dedicated('周一至周四打麒麟，周五至周日打阴界，按下次日期选用对应的时刻。',
                      'delay_date', 'failure_interval'),
    'dokan': Profile(Rule.DAILY, '启用周末跳过时，周五至周日的计划顺延到周一。'),
    'abyss_shadows': dedicated('仅周五至周日开放，关闭日顺延到周五。', 'server_update', 'delay_date',
                               'failure_interval'),
    'demon_retreat': dedicated('周六 11:00 至 23:00 开放，23:00 关闭。', 'failure_interval'),
    'guild_banquet': dedicated('按「寮宴会时间」中的两组星期和时刻排期。未检测到宴会时等待下一场。'),
}


def recalculation_blocker(key):
    if key == 'kekkai_activation':
        return '需在游戏中读取结界卡剩余时间，或直接指定下次执行时间'
    return None


def scheduler_fields(key, scheduler, fields):
    """通用规则允许前端切换草稿，专用任务不下发无效参数。"""
    profile = PROFILES.get(key)
    if not profile:
        return [item for item in fields if item['name'] != 'plan_reason']
    allowed = {
        'success_interval': (Rule.INTERVAL, Rule.CROSS_DAY),
        'server_update': (Rule.DAILY, Rule.CROSS_DAY),
        'delay_date': (Rule.DAILY,),
        'failure_interval': COMMON,
        'float_time': COMMON,
    }
    if key in WEEKLY_OVERRIDE:
        allowed['server_update'] = COMMON
    visible = []
    for item in fields:
        name = item['name']
        if name == 'plan_reason':
            continue
        if name == 'next_run':
            item['plan_reason'] = scheduler.plan_reason
        if name == 'enable':
            item['description'] = 'scheduler_enable_help'
        if name == 'server_update' and key in WEEKLY_OVERRIDE:
            item['description'] = 'weekly_override_time_help'
        if name == 'timing_rule':
            item['enumEnum'] = [rule.value for rule in profile.rules]
            item['default'] = profile.default.value
            item['rule_hint'] = profile.hint
            item['can_recalculate'] = recalculation_blocker(key) is None
        if name in allowed:
            rules = [r.value for r in profile.rules if r in allowed[name] or (
                r == Rule.TASK and (name in profile.fields or (name == 'float_time' and key != 'kekkai_activation')))]
            if not rules:
                continue
            item['timing_rules'] = rules
        visible.append(item)
    return visible
