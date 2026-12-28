"""Offline HTTP contract and atomic schedule edits using a temporary configuration."""
import json
import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI, HTTPException

from dev_tools.test_schedule_api import load_script_router
from module.config.config import Config
from module.config.config_menu import ConfigMenu
from module.config.config_model import ConfigModel
from module.config.idle import IdleStore
from module.config.manual import CooperationStore, ManualStore
from module.config.schedule_edit import apply_schedule, preview_schedule
from module.config.schedule_rules import PROFILES
from module.config.utils import convert_to_underscore


class ScheduleEditApiTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / 'config' / 'offline.json'
        self.path.parent.mkdir()
        self.manual = ManualStore('offline', self.root / 'requests.db')
        self.process = SimpleNamespace(broadcast_state=AsyncMock())
        manager = SimpleNamespace(config_cache=self.cache, script_process={'offline': self.process})
        self.router = load_script_router(manager)
        self.app = FastAPI()
        self.app.include_router(self.router.script_app)
        for mock in (patch.object(Path, 'cwd', return_value=self.root),
                     patch.object(self.router, 'ManualStore', return_value=self.manual)):
            mock.start()
            self.addCleanup(mock.stop)
        self.write({'pets': {'scheduler': {
            'next_run': '2030-01-02 03:04:05', 'plan_reason': '已有安排',
            'enable': True, 'legacy_key': 'keep'}}, 'legacy_task': {'untouched': True}})

    def cache(self, name):
        config = Config(name)
        config.manual_store = self.manual
        config.idle_store = IdleStore(name, self.root / 'idle.db')
        config.cooperation_store = CooperationStore(name, self.root / 'cooperation.db')
        return config

    def write(self, data):
        self.path.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')

    def read(self):
        return json.loads(self.path.read_text(encoding='utf-8'))

    async def request(self, action, changes, *, task='Pets', recalculate=False):
        # Exercise JSON parsing, route registration, response serialization and
        # HTTP error details without binding a socket or starting a manager.
        scope = {'type': 'http', 'http_version': '1.1', 'method': 'POST', 'scheme': 'http',
                 'path': f'/offline/{task}/schedule/{action}', 'query_string': b'',
                 'headers': [(b'content-type', b'application/json')]}
        payload = json.dumps({'changes': changes, 'recalculate': recalculate}).encode()
        receive = AsyncMock(return_value={'type': 'http.request', 'body': payload})
        send = AsyncMock()
        with patch('module.server.api_logger.log_http_access'):
            await self.app(scope, receive, send)
        return send.await_args_list[0].args[0]['status'], json.loads(send.await_args_list[-1].args[0]['body'])

    async def test_preview_then_save_preserves_existing_plan_and_only_recalculate_draws(self):
        draft = {'timing_rule': '按天定时执行', 'server_update': '09:00:00',
                 'delay_date': '2', 'float_time': '00:03:00'}
        before = self.path.read_bytes()
        with patch('module.config.schedule_edit.datetime', wraps=datetime) as clock, \
                patch('module.config.schedule_planner.random.randint', return_value=61) as draw:
            clock.now.return_value = datetime(2026, 12, 31, 10)
            status, preview = await self.request('preview', draft)
            self.assertEqual(status, 200)
            self.assertEqual(preview['next_run'], '2027-01-02 09:00:00')
            self.assertEqual(preview['latest'], '2027-01-02 09:03:00')
            self.assertTrue(preview['can_recalculate'])
            self.assertEqual(self.path.read_bytes(), before)
            self.process.broadcast_state.assert_not_awaited()
            status, saved = await self.request('apply', draft)
            self.assertTrue(saved['saved'])
            self.assertEqual(saved['next_run'], '2030-01-02 03:04:05')
            self.assertEqual(saved['reason'], '已有安排')
            self.assertEqual(self.read()['pets']['scheduler']['delay_date'], 2)
            self.assertEqual(self.read()['pets']['scheduler']['legacy_key'], 'keep')
            self.assertTrue(self.read()['legacy_task']['untouched'])
            self.process.broadcast_state.assert_awaited_once()
            draw.assert_not_called()
            status, recalculated = await self.request('apply', {}, recalculate=True)
            self.assertEqual(recalculated['next_run'], '2027-01-02 09:01:01')
            saved = self.read()['pets']['scheduler']
            self.assertEqual(saved['next_run'], recalculated['next_run'])
            self.assertEqual(saved['plan_reason'], recalculated['reason'])
            self.assertTrue(saved['enable'])
            draw.assert_called_once_with(0, 180)

    async def test_one_off_target_is_not_shortened_or_randomized(self):
        draft = {'next_run': '2032-01-20 14:00:00', 'success_interval': '00 00:01:00',
                 'float_time': '01:00:00', 'server_update': '12:30:00'}
        with patch('module.config.schedule_planner.random.randint') as draw:
            for action in ('preview', 'apply'):
                status, body = await self.request(action, draft)
                self.assertEqual(status, 200)
                self.assertEqual(body['next_run'], draft['next_run'])
                self.assertEqual(body['latest'], draft['next_run'])
            self.assertTrue(await self.router.sync_next_run('offline', 'Pets', '2033-06-01 11:00:00'))
            draw.assert_not_called()
        self.assertEqual(self.read()['pets']['scheduler']['next_run'], '2033-06-01 11:00:00')

    async def test_invalid_group_rejected_without_partial_save_or_push(self):
        before = self.path.read_bytes()
        for task, settings in (
            ('Pets', {'timing_rule': '任务专用规则'}), ('Pets', {'plan_reason': 'forged'}),
            ('Pets', {'delay_date': 32}), ('Pets', {'idle_start_minutes': 1, 'idle_stop_minutes': 2}),
            ('Pets', {'success_interval': '00 00:00:00'}), ('Pets', {'failure_interval': '10 24:00:00'}),
            ('Pets', {'execution_mode': '手动执行', 'next_run': '2030-12-12 12:00:00'}),
            ('Pets', {'priority': True}), ('WantedQuests', {'success_interval': '01 00:00:00'}),
            ('Hunt', {'kirin_time': '00:00:00'}), ('DemonEncounter', {'server_update': '23:00:00'}),
            ('DemonRetreat', {'saturday_time': '10:59:59'}), ('Restart', {}),
        ):
            with self.subTest(task=task, settings=settings):
                status, err = await self.request('apply', {'enable': False, **settings}, task=task)
                self.assertEqual(status, 400, err)
                self.assertIn('detail', err)
        self.assertEqual((await self.request('apply', {'next_run': '2031-03-03 12:00:00'},
                                             recalculate=True))[0], 400)
        self.assertEqual(before, self.path.read_bytes())
        self.process.broadcast_state.assert_not_awaited()

    async def test_manual_requests_survive_preview_unrelated_saves_and_token_replacement(self):
        self.write({'pets': {'scheduler': {'enable': True, 'execution_mode': '手动执行'}}})
        self.manual.request('pets')
        self.manual.request('orochi')
        before = self.manual.pending()
        status, body = await self.request('preview', {'execution_mode': '定时执行'})
        self.assertEqual(status, 200)
        self.assertTrue(body['can_recalculate'])
        status, body = await self.request('apply', {'enable': True, 'priority': 2})
        self.assertEqual(status, 200)
        self.assertIsNone(body['next_run'])
        self.assertFalse(body['can_recalculate'])
        self.assertEqual(before, self.manual.pending())

        def concurrent_change(*args):
            self.manual.clear('pets')
            self.manual.request('pets')
            return apply_schedule(*args)

        with patch.object(self.router, 'apply_schedule', side_effect=concurrent_change):
            status, _ = await self.request('apply', {'enable': 'false'})
        self.assertEqual(status, 200)
        self.assertFalse(self.read()['pets']['scheduler']['enable'])
        self.assertNotEqual(before['pets'], self.manual.pending()['pets'])
        self.assertEqual(before['orochi'], self.manual.pending()['orochi'])

    async def test_idle_window_is_validated_together_and_task_switch_is_independent(self):
        # Both values are valid as a pair even though 25 > the old start (15).
        draft = {'execution_mode': '闲时执行', 'idle_stop_minutes': 25, 'idle_start_minutes': 26}
        status, body = await self.request('apply', draft)
        self.assertEqual(status, 200)
        self.assertFalse(body['can_recalculate'])
        self.assertTrue(self.read()['pets']['scheduler']['enable'])
        self.assertEqual((await self.request('apply', {}, recalculate=True))[0], 400)
        self.assertEqual(self.read()['pets']['scheduler']['next_run'], '2030-01-02 03:04:05')

    async def test_countdown_requires_explicit_time(self):
        status, body = await self.request('preview', {}, task='KekkaiActivation')
        self.assertEqual(status, 200)
        self.assertFalse(body['can_recalculate'])
        self.assertIsNone(body['next_run'])
        self.assertEqual((await self.request('apply', {}, task='KekkaiActivation', recalculate=True))[0], 400)
        with self.assertRaises(HTTPException):
            await self.router.sync_next_run('offline', 'KekkaiActivation')
        self.process.broadcast_state.assert_not_awaited()
        status, body = await self.request('apply', {'next_run': '2030-08-08 08:00:00'}, task='KekkaiActivation')
        self.assertEqual(status, 200)
        self.assertEqual(body['next_run'], '2030-08-08 08:00:00')

    async def test_all_menu_task_names_reach_preview_and_apply(self):
        before = self.path.read_bytes()
        tested = set()
        for names in ConfigMenu().menu.values():
            for name in names:
                key = convert_to_underscore(name)
                if key not in PROFILES:
                    continue
                for action in ('preview', 'apply'):
                    with self.subTest(task=name, action=action):
                        status, body = await self.request(action, {}, task=name)
                        self.assertEqual(status, 200, body)
                tested.add(key)
        self.assertEqual(tested, set(PROFILES))
        self.assertEqual(before, self.path.read_bytes())

    async def test_old_shop_key_keeps_the_whole_task_and_pending_plan(self):
        shop = {'scheduler': {'enable': False, 'priority': 2, 'next_run': '2035-01-01 10:00:00'},
                'guild_store': {'enable': True}, 'legacy_field': 'keep'}
        self.write({'weekly_purchase': shop})
        status, body = await self.request('apply', {'enable': True}, task='RichMan')
        self.assertEqual(status, 200, body)
        shop['scheduler']['enable'] = True
        self.assertEqual(self.read(), {'weekly_purchase': shop})
        loaded = self.cache('offline').model.rich_man
        self.assertTrue(loaded.scheduler.enable and loaded.guild_store.enable)
        self.assertEqual(str(loaded.scheduler.next_run), body['next_run'])
        self.assertEqual(loaded.scheduler.priority, 2)

    async def test_legacy_put_persists_the_inferred_rule_with_the_new_time(self):
        self.write({'pets': {'scheduler': {'server_update': '18:00:00'}},
                    'mystery_shop': {'scheduler': {'server_update': '09:00:00'},
                                     'shop_config': {'time_of_mystery': '19:00:00'}}})
        for name, clock, rule in (('Pets', '09:00:00', '按天定时执行'),
                                  ('MysteryShop', '15:00:00', '任务专用规则')):
            with self.subTest(task=name):
                self.assertTrue(await self.router.script_task(
                    'offline', name, 'scheduler', 'server_update', 'time', clock))
                scheduler = getattr(self.cache('offline').model, convert_to_underscore(name)).scheduler
                self.assertEqual(str(scheduler.server_update), clock)
                self.assertEqual(scheduler.timing_rule, rule)

    async def test_wanted_times_are_validated_only_when_edited(self):
        self.write({'wanted_quests': {'scheduler': {'server_update_am': '02:00:00',
                                                    'server_update_pm': '17:00:00'}}})
        status, body = await self.request('apply', {'enable': True}, task='WantedQuests')
        self.assertEqual(status, 200, body)
        before = self.path.read_bytes()
        for field, value in (('server_update_am', '05:59:59'), ('server_update_am', '18:00:00'),
                             ('server_update_pm', '17:59:59')):
            for action in ('preview', 'apply'):
                with self.subTest(field=field, value=value, action=action):
                    status, _ = await self.request(action, {field: value}, task='WantedQuests')
                    self.assertEqual(status, 400)
        self.assertEqual(before, self.path.read_bytes())
        for field, value in (('server_update_am', '06:00:00'), ('server_update_pm', '18:00:00'),
                             ('server_update_am', '17:59:59'), ('server_update_pm', '23:59:59')):
            status, body = await self.request('apply', {field: value}, task='WantedQuests')
            self.assertEqual(status, 200, body)
            self.assertEqual(self.read()['wanted_quests']['scheduler'][field], value)

    def test_every_registered_task_supports_side_effect_free_preview(self):
        model = ConfigModel()
        before = model.model_dump(mode='json')
        with patch('module.config.schedule_planner.random.randint') as draw:
            for key in PROFILES:
                with self.subTest(task=key):
                    self.assertTrue(preview_schedule(model, key, {}).reason)
            draw.assert_not_called()
        self.assertEqual(model.model_dump(mode='json'), before)

    def test_migrations_survive_atomic_edit_and_multi_digit_intervals_roundtrip(self):
        self.write({'hunt': {'scheduler': {'success_interval': '08 00:00:00', 'delay_date': 1}},
                    'mystery_shop': {'scheduler': {'server_update': '09:00:00'},
                                     'shop_config': {'time_of_mystery': '19:00:00'}}})
        apply_schedule(self.path, 'hunt', {'delay_date': 2})
        apply_schedule(self.path, 'mystery_shop', {'float_time': '00:02:00'})
        apply_schedule(self.path, 'pets', {'success_interval': '100 01:02:03'})
        data = self.read()
        self.assertEqual(data['hunt']['scheduler']['delay_date'], 2)
        self.assertEqual(data['hunt']['scheduler']['success_interval'], '01 00:00:00')
        self.assertEqual(data['mystery_shop']['scheduler']['server_update'], '19:00:00')
        self.assertEqual(data['pets']['scheduler']['success_interval'], '100 01:02:03')

    def test_no_change_does_not_rewrite_and_legacy_rule_remains_implicit(self):
        with patch('module.config.utils.atomic_write') as write:
            apply_schedule(self.path, 'pets', {'enable': True})
            write.assert_not_called()
        config = self.cache('offline')
        config.pets.scheduler.priority = 4
        config.save()
        self.assertNotIn('timing_rule', self.read()['pets']['scheduler'])
