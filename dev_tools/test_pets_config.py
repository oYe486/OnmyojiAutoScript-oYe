"""宠物开关兼容、配置隔离和庭院事务一小时去重。"""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from module.config.config_model import ConfigModel
from module.config.idle import IdleStore
from module.exception import TaskEnd
from module.server.config_manager import ConfigManager, ConfigValidationError
from tasks.Pets.config import PetsConfig
from tasks.Pets.script_task import ScriptTask
from tasks.Restart.login import LoginHandler, courtyard_affairs_recent


class PetsConfigTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        cwd = patch('module.config.config_model.Path.cwd', return_value=self.root)
        cwd.start()
        self.addCleanup(cwd.stop)

    def test_options_and_legacy_priority(self):
        for old, expected in [
            ({}, True), ({'pets_feast': False}, False),
            ({'pets_happy': 'false', 'pets_feast': 'false'}, False),
            ({'pets_happy': False, 'pets_feast': True}, True),
            ({'pets_happy': True, 'pets_feast': False}, True),
            ({'pets_happy': True, 'pets_courtyard_affairs': False}, False),
        ]:
            with self.subTest(old=old):
                model = ConfigModel(pets={'pets_config': {**old, 'orochi_enable': False}})
                fields = model.script_task('Pets')['pets_config']
                self.assertEqual([(item['name'], item['value']) for item in fields],
                                 [('pets_courtyard_affairs', expected), ('orochi_enable', False)])
        for invalid in ({'pets_happy': 'invalid'}, {'pets_feast_typo': True}):
            with self.assertRaises(ConfigValidationError):
                ConfigManager.validate_task_value('pets', {'pets_config': invalid})

    def test_import_and_explicit_edit(self):
        old = {'pets': {'pets_config': {'pets_feast': False, 'pets_happy': False, 'orochi_enable': True}}}
        ConfigManager.import_config('offline', old)
        path = ConfigManager.config_path('offline')
        def saved():
            return json.loads(path.read_text(encoding='utf-8'))['pets']['pets_config']

        self.assertEqual(saved(), {'pets_courtyard_affairs': False, 'orochi_enable': True})
        path.write_text(json.dumps(old), encoding='utf-8')
        before = path.read_bytes()
        model = ConfigModel(config_name='offline')
        self.assertFalse(model.pets.pets_config.pets_courtyard_affairs)
        self.assertEqual(path.read_bytes(), before)
        self.assertTrue(model.script_set_arg('Pets', 'pets_config', 'pets_courtyard_affairs', True))
        self.assertEqual(saved(), {'pets_courtyard_affairs': True, 'orochi_enable': True})
        ConfigManager.import_task_config('offline', 'Pets', old)
        self.assertEqual(saved(), {'pets_courtyard_affairs': False, 'orochi_enable': True})

    def test_migrate_latest_legacy_flags_while_editing_battle(self):
        path = ConfigManager.config_path('offline')
        path.parent.mkdir(exist_ok=True)
        path.write_text('{"pets":{"pets_config":{"pets_happy":true}}}', encoding='utf-8')
        model = ConfigModel(config_name='offline')
        path.write_text('{"pets":{"pets_config":{"pets_happy":false,"pets_feast":false}}}', encoding='utf-8')
        self.assertTrue(model.script_set_arg('Pets', 'pets_config', 'orochi_enable', False))
        self.assertEqual(ConfigModel(config_name='offline').pets.pets_config.model_dump(),
                         {'pets_courtyard_affairs': False, 'orochi_enable': False})

    def config(self, name='daily_one'):
        return SimpleNamespace(idle_store=IdleStore(name, self.root / 'state.sqlite3'),
                               pets=SimpleNamespace(pets_config=PetsConfig()))

    def test_recent_completion_across_instances_and_expiry(self):
        handler = LoginHandler.__new__(LoginHandler)
        handler.config = self.config()
        handler._run_courtyard_affairs = Mock(side_effect=[False, True])
        with patch('tasks.Restart.login.time', return_value=10000) as clock:
            self.assertFalse(handler.courtyard_affairs())
            self.assertFalse(courtyard_affairs_recent(self.config()))
            self.assertTrue(handler.courtyard_affairs())
            self.assertTrue(courtyard_affairs_recent(self.config()))
            self.assertFalse(courtyard_affairs_recent(self.config('daily_two')))
            clock.return_value = 13599.9
            for battle in (True, False):
                task = ScriptTask.__new__(ScriptTask)
                task.config = self.config()
                task.config.pets.pets_config.orochi_enable = battle
                task.ui_goto_page = Mock()
                task.orochi_ten = Mock()
                task.set_next_run = Mock()
                with self.assertRaises(TaskEnd):
                    task.run()
                task.ui_goto_page.assert_not_called()
                self.assertEqual(task.orochi_ten.call_count, int(battle))
            clock.return_value = 13600
            self.assertFalse(courtyard_affairs_recent(self.config()))
            clock.return_value = 9999
            self.assertFalse(courtyard_affairs_recent(self.config()))
