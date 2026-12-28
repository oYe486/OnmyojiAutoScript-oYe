"""离线检查结界蹭卡选项、旧配置读取和前端保存。"""
import json
import unittest
from pathlib import Path
from unittest.mock import patch

from module.config.config_model import ConfigModel
from tasks.KekkaiUtilize.config import UtilizeConfig, UtilizeRule


class KekkaiUtilizeConfigTest(unittest.TestCase):
    def test_foster_defaults_to_cross_day_with_dormant_day_count(self):
        model = ConfigModel(kekkai_utilize={'scheduler': {'delay_date': 3}})
        fields = {item['name']: item for item in model.script_task('KekkaiUtilize')['scheduler']}
        self.assertEqual(fields['timing_rule']['value'], '按间隔执行，跨日定时')
        self.assertEqual(fields['delay_date']['timing_rules'], ['按天定时执行'])
        self.assertEqual(model.model_dump()['kekkai_utilize']['scheduler']['delay_date'], 3)
        self.assertEqual(fields['server_update']['description'], 'kekkai_utilize_time_help')
        self.assertEqual(fields['success_interval']['value'], '00 06:00:00')
        other = {item['name']: item for item in model.script_task('KekkaiActivation')['scheduler']}
        self.assertNotIn('delay_date', other)
        self.assertNotIn('server_update', other)
        self.assertEqual(other['timing_rule']['enumEnum'], ['任务专用规则'])

    def test_menu_and_template_have_only_two_priorities(self):
        args = ConfigModel().script_task('KekkaiUtilize')['utilize_config']
        fields = {item['name']: item for item in args}
        self.assertNotIn('tai_ko_percentage', fields)
        self.assertNotIn('select_friend_list', fields)
        self.assertEqual(fields['utilize_rule']['enumEnum'], ['勾玉优先', '体力优先'])
        self.assertEqual(fields['utilize_rule']['default'], '勾玉优先')
        self.assertEqual(fields['utilize_rule']['description'], 'utilize_rule_help')
        template = Path(__file__).resolve().parents[1] / 'config' / 'template.json'
        settings = json.loads(template.read_text(encoding='utf-8'))['kekkai_utilize']['utilize_config']
        self.assertEqual(settings['utilize_rule'], '勾玉优先')
        self.assertNotIn('tai_ko_percentage', settings)
        self.assertNotIn('select_friend_list', settings)

    def test_legacy_rules_preserve_other_fields_and_ignore_coefficient(self):
        for old, expected in (('default', UtilizeRule.TAIKO), ('kaiko', UtilizeRule.TAIKO),
                              ('fish', UtilizeRule.FISH)):
            with self.subTest(old=old):
                config = UtilizeConfig(utilize_rule=old, tai_ko_percentage=99,
                                       shikigami_order=2, is_utilize_harvest=False)
                self.assertIs(config.utilize_rule, expected)
                self.assertEqual(config.shikigami_order, 2)
                self.assertFalse(config.is_utilize_harvest)
                self.assertNotIn('tai_ko_percentage', config.model_dump())

    def test_legacy_friend_list_neither_limits_selection_nor_rewrites_config(self):
        for tab in ('same_server', 'different_server'):
            old = {'select_friend_list': tab, 'utilize_rule': 'fish', 'shikigami_order': 2}
            with self.subTest(tab=tab), patch.object(ConfigModel, 'write_json') as write:
                model = ConfigModel(kekkai_utilize={'utilize_config': old})
                self.assertEqual(model.kekkai_utilize.utilize_config.model_dump(),
                                 UtilizeConfig(utilize_rule=UtilizeRule.FISH, shikigami_order=2).model_dump())
                self.assertFalse(model.script_set_arg('KekkaiUtilize', 'utilize_config', 'select_friend_list', tab))
                write.assert_not_called()

    def test_save_and_reload_each_priority(self):
        model = ConfigModel()
        with patch.object(ConfigModel, 'write_json') as write:
            for rule in (UtilizeRule.FISH, UtilizeRule.TAIKO):
                self.assertTrue(model.script_set_arg('KekkaiUtilize', 'utilize_config', 'utilize_rule', rule.value))
                stored = write.call_args.args[1]['kekkai_utilize']['utilize_config']
                self.assertEqual(stored['utilize_rule'], rule.value)
                self.assertIs(UtilizeConfig.model_validate(stored).utilize_rule, rule)
