"""脚本空闲关模拟器开关的离线配置回归。"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from module.config.config_model import ConfigModel
from module.server.config_manager import ConfigManager, ConfigValidationError
from tasks.Script.config_optimization import Optimization


class ScriptIdleSettingsTest(unittest.TestCase):
    def test_template_and_api_expose_only_the_idle_switch(self):
        path = Path(__file__).resolve().parents[1] / 'config' / 'template.json'
        template = json.loads(path.read_text(encoding='utf-8'))['script']['optimization']
        self.assertEqual(template, Optimization().model_dump(mode='json'))
        self.assertIs(template['idle_close_emulator_enable'], False)
        fields = {item['name']: item for item in ConfigModel().script_task('Script')['optimization']}
        switch = fields['idle_close_emulator_enable']
        self.assertEqual(switch['type'], 'boolean')
        self.assertIs(switch['default'], False)
        self.assertIs(switch['value'], False)
        for name in ('when_task_queue_empty', 'close_game_limit_time', 'close_emulator_limit_time',
                     'emulator_startup_lead_time'):
            self.assertNotIn(name, fields)
            self.assertNotIn(name, template)

    def test_legacy_strategies_keep_only_active_emulator_shutdown(self):
        for strategy, expected in (
            ('goto_main', False),
            ('close_game', False),
            ('stay_there', False),
            ('close_emulator_or_goto_main', True),
            ('close_emulator_or_close_game', True),
        ):
            with self.subTest(strategy=strategy):
                source = {'when_task_queue_empty': strategy}
                self.assertIs(Optimization.model_validate(source).idle_close_emulator_enable, expected)
                self.assertNotIn('idle_close_emulator_enable', source)
                custom = {**source, 'close_emulator_limit_time': '01:20:00',
                          'close_game_limit_time': '00:10:00', 'emulator_startup_lead_time': '00:05:00'}
                migrated = Optimization.model_validate(custom)
                self.assertEqual(migrated, Optimization(idle_close_emulator_enable=expected))
                custom['close_emulator_limit_time'] = '00:00:00'
                self.assertIs(Optimization.model_validate(custom).idle_close_emulator_enable, False)

    def test_explicit_switch_takes_precedence_over_old_settings(self):
        for enabled in (True, False):
            with self.subTest(enabled=enabled):
                settings = Optimization(idle_close_emulator_enable=enabled,
                                        when_task_queue_empty='close_emulator_or_goto_main',
                                        close_emulator_limit_time='00:00:00' if enabled else '00:30:00')
                self.assertIs(settings.idle_close_emulator_enable, enabled)

    def test_read_only_migration_and_explicit_save_on_legacy_file(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch('module.config.config_model.Path.cwd', return_value=Path(directory)):
            path = Path(directory) / 'config' / 'offline.json'
            path.parent.mkdir()
            original = json.dumps({'script': {'optimization': {
                'when_task_queue_empty': 'close_emulator_or_close_game', 'other_setting': 123,
            }}})
            path.write_text(original, encoding='utf-8')
            with patch.object(ConfigModel, 'write_json') as write:
                model = ConfigModel(config_name='offline')
                fields = {item['name']: item['value'] for item in model.script_task('Script')['optimization']}
                self.assertIs(fields['idle_close_emulator_enable'], True)
                self.assertNotIn('when_task_queue_empty', fields)
                write.assert_not_called()
            self.assertEqual(path.read_text(encoding='utf-8'), original)
            self.assertTrue(model.script_set_arg('Script', 'optimization', 'idle_close_emulator_enable', False))
            saved = json.loads(path.read_text(encoding='utf-8'))['script']['optimization']
            self.assertIs(saved['idle_close_emulator_enable'], False)
            self.assertEqual(saved['other_setting'], 123)
            self.assertIs(ConfigModel(config_name='offline').script.optimization.idle_close_emulator_enable, False)

    def test_legacy_config_import_and_individual_task_replacement(self):
        old_script = {'optimization': {
            'when_task_queue_empty': 'close_emulator_or_goto_main',
            'close_game_limit_time': '00:05:00',
            'close_emulator_limit_time': '01:00:00',
            'emulator_startup_lead_time': '00:03:00',
        }}
        with tempfile.TemporaryDirectory() as directory, \
                patch('module.config.config_model.Path.cwd', return_value=Path(directory)):
            ConfigManager.import_config('offline', {'script': old_script, 'pets': {}})
            path = ConfigManager.config_path('offline')
            self.assertTrue(ConfigModel(config_name='offline').script.optimization.idle_close_emulator_enable)

            ConfigManager.import_task_config('offline', 'Pets', {'pets': {'pets_config': {'pets_feast': False}}})
            saved = json.loads(path.read_text(encoding='utf-8'))
            self.assertEqual(saved['script'], old_script)
            self.assertIs(saved['pets']['pets_config']['pets_courtyard_affairs'], False)

            ConfigManager.import_task_config('offline', 'Script', {'script': old_script})
            settings = json.loads(path.read_text(encoding='utf-8'))['script']['optimization']
            self.assertIs(settings['idle_close_emulator_enable'], True)
            self.assertTrue(settings.keys().isdisjoint(old_script['optimization']))

    def test_import_rejects_other_unknown_fields_and_misplaced_legacy_keys(self):
        with self.assertRaises(ConfigValidationError) as rejected:
            ConfigManager.validate_task_value('script', {
                'optimization': {'when_task_queue_empty': 'close_game', 'unexpected': True},
                'device': {'close_game_limit_time': '00:00:00'},
            })
        self.assertEqual({error['field'] for error in rejected.exception.fields},
                         {'script.optimization.unexpected', 'script.device.close_game_limit_time'})


if __name__ == '__main__':
    unittest.main()
