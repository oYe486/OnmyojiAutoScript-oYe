"""定时策略、任务覆盖及旧配置检查。使用固定本地时间，不启动游戏。"""
import json
import tempfile
import unittest
from datetime import datetime, time, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from module.config.config import Config
from module.config.config_menu import ConfigMenu
from module.config.config_model import ConfigModel
from module.config.schedule_planner import plan_next
from module.config.schedule_rules import PROFILES
from module.config.utils import convert_to_underscore
from module.server.config_manager import ConfigManager, ConfigValidationError
from tasks.Component.config_scheduler import TimingRule as Rule
from tasks.base_task_parent import BaseTaskParent


MONDAY = datetime(2026, 12, 14, 10)


class SchedulePlannerTests(unittest.TestCase):
    def test_every_visible_scheduler_has_an_explicit_profile_and_working_template(self):
        template = Path(__file__).resolve().parents[1] / 'config' / 'template.json'
        data = json.loads(template.read_text(encoding='utf-8'))
        model = ConfigModel(**data)
        keys = {convert_to_underscore(name) for names in ConfigMenu().menu.values()
                for name in names if not name.endswith(' Rule')}
        keys = {k for k in keys if hasattr(getattr(model, k, None), 'scheduler')}
        self.assertEqual(set(PROFILES), keys)
        self.assertEqual(model.demon_retreat.scheduler.failure_interval, timedelta(minutes=10))
        self.assertTrue({'restart', 'hyakkiyakou'}.isdisjoint(keys))
        for key in sorted(keys):
            with self.subTest(task=key):
                task = getattr(model, key)
                fields = {x['name']: x for x in model.script_task(key)['scheduler']}
                self.assertNotIn('execution_modes', fields['enable'])
                self.assertNotIn('timing_rules', fields['enable'])
                self.assertNotIn('plan_reason', fields)
                self.assertEqual(fields['enable']['value'], data[key]['scheduler']['enable'])
                self.assertEqual(PROFILES[key].default, data[key]['scheduler']['timing_rule'])
                self.assertEqual(fields['timing_rule']['value'], PROFILES[key].default)
                self.assertEqual(fields['timing_rule']['enumEnum'], list(PROFILES[key].rules))
                for rule in PROFILES[key].rules:
                    task.scheduler.timing_rule = rule
                    visible = {name for name, f in fields.items() if rule in f.get('timing_rules', [rule])}
                    if rule != Rule.TASK:
                        self.assertEqual('delay_date' in visible, rule == Rule.DAILY)
                        uses_weekly_clock = key in {'bondling_fairyland', 'true_orochi', 'duel', 'dokan'}
                        self.assertEqual('server_update' in visible, rule != Rule.INTERVAL or uses_weekly_clock)
                        self.assertEqual('success_interval' in visible, rule != Rule.DAILY)
                    for success in (True, False):
                        preview = plan_next(key, task, MONDAY, success=success, preview=True)
                        actual = plan_next(key, task, MONDAY, success=success)
                        if preview.can_recalculate:
                            self.assertGreater(actual.next_run, MONDAY)
                            self.assertLessEqual(preview.next_run, actual.next_run)
                            self.assertLessEqual(actual.next_run, preview.latest)
                        else:
                            self.assertEqual((key, success), ('kekkai_activation', True))

    def test_old_configuration_infers_only_when_missing_and_preserves_next_run(self):
        old = {'next_run': '2030-08-01 20:15:00', 'success_interval': '00 06:00:00', 'delay_date': 2}
        for clock, expected in [('09:00:00', MONDAY + timedelta(hours=6)),
                                ('09:01:00', datetime(2026, 12, 16, 9, 1))]:
            model = ConfigModel(pets={'scheduler': {**old, 'server_update': clock}})
            self.assertEqual(plan_next('pets', model.pets, MONDAY).next_run, expected)
            self.assertEqual(model.pets.scheduler.next_run, datetime.fromisoformat(old['next_run']))
            restored = ConfigModel(**model.model_dump(mode='json'))
            self.assertEqual(plan_next('pets', restored.pets, MONDAY).next_run, expected)
        explicit = ConfigModel(pets={'scheduler': {**old, 'timing_rule': Rule.DAILY, 'server_update': '09:00:00'}})
        self.assertEqual(plan_next('pets', explicit.pets, MONDAY).next_run, datetime(2026, 12, 16, 9))
        explicit.pets.scheduler.timing_rule = Rule.INTERVAL
        explicit.pets.scheduler.server_update = time(9, 1)
        self.assertEqual(plan_next('pets', explicit.pets, MONDAY).next_run, MONDAY + timedelta(hours=6))

    def test_single_task_import_and_full_import_agree_for_legacy_schedules(self):
        for key, raw in (
            ('pets', {'scheduler': {'server_update': '17:15:00'}}),
            ('kekkai_utilize', {'scheduler': {'server_update': '06:00:00'}}),
            ('mystery_shop', {'shop_config': {'time_of_mystery': '19:30:00'}}),
            ('hunt', {'scheduler': {'success_interval': '04 00:00:00'}}),
            ('rich_man', {'scheduler': {'enable': True}}),
        ):
            with self.subTest(task=key):
                imported = ConfigManager.validate_task_value(key, raw)
                whole = getattr(ConfigModel(**{key: raw}), key)
                self.assertEqual(imported['scheduler'], whole.scheduler.model_dump())
        with self.assertRaises(ConfigValidationError):
            ConfigManager.validate_task_value('pets', {'scheduler': {'timing_rule': Rule.TASK}})

    def test_bad_legacy_times_cannot_cause_immediate_repeats(self):
        model = ConfigModel(kekkai_utilize={'scheduler': {
            'success_interval': '00 00:00:00', 'failure_interval': '00 00:00:00'}},
            wanted_quests={'scheduler': {'server_update_am': '04:00:00', 'server_update_pm': '12:00:00'}})
        for success in (True, False):
            self.assertEqual(plan_next('kekkai_utilize', model.kekkai_utilize, MONDAY, success=success).next_run,
                             MONDAY.replace(hour=16))
        for hour, expected in ((5, 9), (14, 18)):
            self.assertEqual(plan_next('wanted_quests', model.wanted_quests, MONDAY.replace(hour=hour)).next_run,
                             MONDAY.replace(hour=expected))

    def test_worker_updates_progress_without_reverting_a_schedule_edited_during_battle(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(Path, 'cwd', return_value=Path(folder)):
            path = Path(folder) / 'config' / 'offline.json'
            path.parent.mkdir()
            path.write_text('{}', encoding='utf-8')
            worker = Config('offline')
            raw = {'true_orochi': {'scheduler': {'enable': True, 'server_update': '20:30:00'},
                                   'true_orochi_config': {'current_success': 1}}}
            path.write_text(json.dumps(raw), encoding='utf-8')

            def update():
                worker.true_orochi.true_orochi_config.current_success += 1

            worker.safe_save(update)
            worker.task_delay('TrueOrochi', start_time=MONDAY, success=True)
            saved = json.loads(path.read_text(encoding='utf-8'))['true_orochi']
            self.assertTrue(saved['scheduler']['enable'])
            self.assertEqual(saved['true_orochi_config']['current_success'], 2)
            self.assertEqual(saved['scheduler']['next_run'], '2026-12-15 20:30:00')
            self.assertIn('20:30:00', saved['scheduler']['plan_reason'])

    def test_legacy_start_flag_cannot_shorten_a_retry_or_a_success(self):
        task = BaseTaskParent.__new__(BaseTaskParent)
        task.config = Mock()
        task.start_time = MONDAY - timedelta(hours=5)
        with patch('tasks.base_task_parent.datetime') as clock:
            clock.now.return_value = MONDAY
            for result in (True, False):
                task.set_next_run('Pets', finish=False, success=result)
                self.assertEqual(task.config.task_delay.call_args.kwargs['start_time'], MONDAY)

    def test_retry_and_one_off_never_compete_with_a_recurring_rule(self):
        task = ConfigModel().pets
        s = task.scheduler
        s.server_update, s.delay_date = time(9, 1), 3
        s.success_interval, s.failure_interval = timedelta(minutes=1), timedelta(minutes=10)
        s.float_time = time(2)
        with patch('module.config.schedule_planner.random.randint') as draw:
            for rule in PROFILES['pets'].rules:
                s.timing_rule = rule
                self.assertEqual(plan_next('pets', task, MONDAY, success=False).next_run,
                                 MONDAY + timedelta(minutes=10))
                for target in (MONDAY, MONDAY + timedelta(days=5)):
                    self.assertEqual(plan_next('pets', task, MONDAY, target=target).next_run, target)
            draw.assert_not_called()

    def test_same_day_and_exact_midnight_are_distinct_even_at_year_end(self):
        task = ConfigModel().pets
        s = task.scheduler
        s.timing_rule = Rule.CROSS_DAY
        s.delay_date = 12
        s.success_interval = timedelta(hours=6)
        s.server_update = time(1)
        s.float_time = time(0, 5)
        end = datetime(2026, 12, 31, 18)
        with patch('module.config.schedule_planner.random.randint', side_effect=lambda a, b: b) as draw:
            before = plan_next('pets', task, end - timedelta(seconds=1), preview=True)
            self.assertEqual(before.next_run, datetime(2026, 12, 31, 23, 59, 59))
            self.assertEqual(before.latest, before.next_run)
            after = plan_next('pets', task, end, preview=True)
            self.assertEqual(after.next_run, datetime(2027, 1, 1, 1))
            draw.assert_not_called()
            self.assertEqual(plan_next('pets', task, end).next_run, after.latest)
            draw.assert_called_once_with(0, 300)

    def test_weekly_call_uses_requested_weekday_instead_of_default_daily_interval(self):
        settings = {'rich_man': {'scheduler': {'weekly_day': '周一', 'server_update': '09:00:00'}}}
        with patch.object(ConfigModel, 'read_json', return_value=settings), \
                patch.object(ConfigModel, 'write_json') as write, patch('tasks.base_task_parent.datetime') as clock:
            clock.now.return_value = MONDAY
            task = BaseTaskParent.__new__(BaseTaskParent)
            task.config = Config('offline')
            task.config.task = SimpleNamespace(command='RichMan')
            task.next_run_week(1, push_notify=False)
            write.assert_called_once()
            self.assertEqual(task.config.rich_man.scheduler.next_run, datetime(2026, 12, 21, 9))
            settings['rich_man']['scheduler']['weekly_day'] = '周六'
            task.next_run_week(1, push_notify=False)
            self.assertEqual(task.config.rich_man.scheduler.next_run, datetime(2026, 12, 19, 9))

    def test_special_dates_and_windows(self):
        model = ConfigModel(mystery_shop={'shop_config': {'time_of_mystery': '19:05:00'}})
        cases = [
            ('mystery_shop', MONDAY, True, datetime(2026, 12, 16, 19, 5)),
            ('mystery_shop', MONDAY, False, datetime(2026, 12, 16, 19, 5)),
            ('guild_banquet', MONDAY, True, datetime(2026, 12, 16, 19)),
            ('guild_banquet', datetime(2026, 12, 16, 20), True, datetime(2026, 12, 19, 19)),
            ('frog_boss', MONDAY, True, datetime(2026, 12, 14, 13, 45)),
            ('frog_boss', MONDAY.replace(hour=22), True, datetime(2026, 12, 15, 11, 45)),
            ('demon_encounter', MONDAY, False, MONDAY.replace(hour=17)),
            ('demon_encounter', MONDAY.replace(hour=23), False, datetime(2026, 12, 15, 17)),
            ('demon_encounter', MONDAY.replace(hour=20), True, datetime(2026, 12, 15, 17)),
        ]
        for key, now, success, expected in cases:
            with self.subTest(key=key, now=now, success=success):
                self.assertEqual(plan_next(key, getattr(model, key), now, success=success).next_run, expected)
        for key, clock in (('area_boss', 6), ('duel', 12), ('demon_encounter', 17)):
            scheduled = plan_next(key, getattr(model, key), MONDAY, target=MONDAY.replace(hour=2))
            self.assertEqual(scheduled.next_run, MONDAY.replace(hour=clock))

    def test_bet_advance_and_maximum_delay_stay_in_the_next_round(self):
        task = ConfigModel().frog_boss
        task.scheduler.float_time = time(5)
        for advance, earliest in ((time.min, time(23, 59, 59)), (time(3), time(22, 0, 1))):
            task.frog_boss_config.before_end_frog = advance
            plan = plan_next('frog_boss', task, MONDAY.replace(hour=21), preview=True)
            self.assertEqual(plan.next_run, datetime.combine(MONDAY.date(), earliest))
            self.assertEqual(plan.latest, MONDAY.replace(hour=23, minute=59, second=59))

    def test_dormant_schedules_and_queries_never_write_or_draw(self):
        for mode in ('手动执行', '闲时执行'):
            data = {'pets': {'scheduler': {'execution_mode': mode, 'float_time': '00:30:00'}}}
            with patch.object(ConfigModel, 'read_json', return_value=data), \
                    patch.object(ConfigModel, 'write_json') as write, \
                    patch('module.config.schedule_planner.random.randint') as draw:
                config = Config('offline')
                config.task_delay('Pets', success=True)
                config.task_delay('Pets', target=MONDAY)
                self.assertFalse(plan_next('pets', config.pets, MONDAY, preview=True).can_recalculate)
                config.model.script_task('Pets')
                write.assert_not_called()
                draw.assert_not_called()
