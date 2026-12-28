"""异常重启设置及旧版重启配置的离线回归。"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from module.config.config_model import ConfigModel
from module.server.config_manager import ConfigManager, ConfigValidationError
from tasks.Restart.config import Restart


class RestartSettingsTest(unittest.TestCase):
    def test_template_and_api_only_expose_recovery_and_login(self):
        path = Path(__file__).resolve().parents[1] / 'config' / 'template.json'
        template = json.loads(path.read_text(encoding='utf-8'))['restart']
        self.assertEqual(template, {
            'restart_config': {'error_restart': True, 'error_restart_limit': 3},
            'login_character_config': {'character': ''},
        })
        self.assertEqual(Restart().model_dump(mode='json'), template)
        args = ConfigModel().script_task('Restart')
        self.assertEqual({group: {item['name']: item['value'] for item in fields}
                          for group, fields in args.items()}, template)
        switch, limit = args['restart_config']
        self.assertEqual(switch['type'], 'boolean')
        self.assertEqual(limit['minimum'], 0)
        self.assertFalse(hasattr(Restart(), 'scheduler'))

    def test_either_old_switch_can_disable_recovery_and_explicit_new_value_wins(self):
        for scheduler, task, expected in (
            (True, True, True), (False, True, False), (True, False, False),
            (False, False, False), ('false', 'true', False), (True, 'false', False),
        ):
            with self.subTest(scheduler=scheduler, task=task):
                old = {'scheduler': {'enable': scheduler}, 'task_config': {'error_restart': task},
                       'restart_config': {'error_restart_limit': 0}}
                migrated = Restart.model_validate(old)
                self.assertIs(migrated.restart_config.error_restart, expected)
                self.assertEqual(migrated.restart_config.error_restart_limit, 0)
                self.assertNotIn('error_restart', old['restart_config'])
                old['restart_config']['error_restart'] = not expected
                self.assertIs(Restart.model_validate(old).restart_config.error_restart, not expected)
        self.assertFalse(Restart(scheduler={'enable': False}).restart_config.error_restart)
        self.assertFalse(Restart(task_config={'error_restart': False}).restart_config.error_restart)
        self.assertTrue(Restart(task_config={'task_date': '2026-01-01'}).restart_config.error_restart)

    def test_save_uses_new_fields_without_overwriting_other_tasks(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch('module.config.config_model.Path.cwd', return_value=Path(directory)):
            path = ConfigManager.config_path('offline')
            path.parent.mkdir()
            original = json.dumps({'restart': {'scheduler': {'enable': False}},
                                   'pets': {'scheduler': {'next_run': '2026-02-03 09:00:00'}}})
            path.write_text(original, encoding='utf-8')
            model = ConfigModel(config_name='offline')
            self.assertFalse(model.restart.restart_config.error_restart)
            for group, field in (('scheduler', 'enable'), ('task_config', 'error_restart'),
                                 ('task_config', 'reset_task_datetime_enable'), ('harvest_config', 'enable_mail')):
                self.assertFalse(model.script_set_arg('Restart', group, field, True))
            self.assertFalse(model.script_set_arg('Restart', 'restart_config', 'error_restart_limit', -1))
            self.assertEqual(path.read_text(encoding='utf-8'), original)
            self.assertTrue(model.script_set_arg('Restart', 'restart_config', 'error_restart', True))
            self.assertTrue(model.script_set_arg('Restart', 'restart_config', 'error_restart_limit', 0))
            self.assertTrue(model.script_set_arg('Restart', 'login_character_config', 'character', '角色甲'))
            saved = json.loads(path.read_text(encoding='utf-8'))
            self.assertEqual(saved['pets'], json.loads(original)['pets'])
            self.assertEqual(ConfigModel(config_name='offline').restart.model_dump(), {
                'restart_config': {'error_restart': True, 'error_restart_limit': 0},
                'login_character_config': {'character': '角色甲'},
            })

    def test_full_and_single_task_import_of_old_restart(self):
        old = {
            'scheduler': {'enable': True, 'next_run': '2023-01-01 00:00:00', 'server_update': '09:05:00'},
            'restart_config': {'error_restart_limit': 7},
            'task_config': {'error_restart': False, 'error_restart_time': '00:00:10',
                            'enable_collective_missions': True, 'enable_big_god_sign_in': True, 'task_date': ''},
            'harvest_config': {'enable_mail': True, 'enable_courtyard_affairs': True},
            'login_character_config': {'character': '角色乙'},
        }
        expected = {'restart_config': {'error_restart': False, 'error_restart_limit': 7},
                    'login_character_config': {'character': '角色乙'}}
        with tempfile.TemporaryDirectory() as directory, \
                patch('module.config.config_model.Path.cwd', return_value=Path(directory)):
            ConfigManager.import_config('offline', {'restart': old, 'pets': {}})
            path = ConfigManager.config_path('offline')
            self.assertEqual(ConfigModel(config_name='offline').restart.model_dump(), expected)
            ConfigManager.import_task_config('offline', 'Pets', {'pets': {'pets_config': {'pets_feast': False}}})
            self.assertEqual(json.loads(path.read_text(encoding='utf-8'))['restart'], old)
            ConfigManager.import_task_config('offline', 'Restart', {'restart': old})
            saved = json.loads(path.read_text(encoding='utf-8'))
            self.assertEqual(saved['restart'], expected)
            self.assertIs(saved['pets']['pets_config']['pets_courtyard_affairs'], False)

    def test_import_rejects_unknown_and_misplaced_fields(self):
        with self.assertRaises(ConfigValidationError) as rejected:
            ConfigManager.validate_task_value('restart', {
                'scheduler': {'error_restart': False}, 'task_config': {'error_restart_limit': 2},
                'harvest_config': {'unexpected': False}, 'restart_config': {'enable_mail': True},
                'login_character_config': {'task_date': ''},
            })
        self.assertEqual({error['field'] for error in rejected.exception.fields}, {
            'restart.scheduler.error_restart', 'restart.task_config.error_restart_limit',
            'restart.harvest_config.unexpected', 'restart.restart_config.enable_mail',
            'restart.login_character_config.task_date',
        })
        for field in ({'task_config': {'error_restart': 'invalid'}}, {'harvest_config': []},
                      {'restart_config': {'error_restart_limit': -1}}):
            with self.subTest(field=field), self.assertRaises(ConfigValidationError):
                ConfigManager.validate_task_value('restart', field)

    def test_negative_limit_cannot_reset_whole_restart_group_on_import(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch('module.config.config_model.Path.cwd', return_value=Path(directory)):
            with self.assertRaises(ConfigValidationError) as rejected:
                ConfigManager.import_config('offline', {'restart': {
                    'scheduler': {'enable': False}, 'restart_config': {'error_restart_limit': -1},
                }})
            self.assertEqual(rejected.exception.fields[0]['field'], 'restart.restart_config.error_restart_limit')
            self.assertFalse(ConfigManager.config_path('offline').exists())


if __name__ == '__main__':
    unittest.main()
