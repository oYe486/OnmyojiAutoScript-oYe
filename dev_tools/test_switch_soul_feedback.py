"""公共换魂。只用本地素材合成画面、虚拟时钟和模拟 OCR 结果。"""
from copy import copy, deepcopy
from types import SimpleNamespace
from unittest.mock import Mock, patch
import unittest

import numpy as np

from module.exception import GameStuckError, TaskEnd
from tasks.AbyssShadows.script_task import EmemyType, ScriptTask as AbyssTask
from tasks.Component.Costume.config import CostumeConfig, ShikigamiType
from tasks.Component.CostumeShikigami.assets import CostumeShikigamiAssets
from tasks.Component.SwitchSoul.switch_soul import SwitchSoul
from tasks.DemonEncounter.config import DemonEncounter
from tasks.DemonEncounter.script_task import ScriptTask as DemonEncounterTask
from tasks.Orochi.script_task import ScriptTask as OrochiTask


def word(text, y):
    return SimpleNamespace(ocr_text=text, box=np.array([[15, y], [82, y], [82, y + 28], [15, y + 28]]))


class SoulReplay(unittest.TestCase):
    task_type = SwitchSoul

    def setUp(self):
        self.task = task = self.task_type.__new__(self.task_type)
        self.clock = 100.
        self.clicks = []
        self.points = []
        self.pages = ['records']
        self.transitions = []
        for p in (patch('tasks.Component.SwitchSoul.switch_soul.monotonic', side_effect=lambda: self.clock),
                  patch.object(SwitchSoul, '_current_switch_soul', '3,3')):
            p.start()
            self.addCleanup(p.stop)
        task.interval_timer = {}
        self.costume = CostumeConfig(costume_shikigami_type=ShikigamiType.COSTUME_SHIKIGAMI_11)
        task.config = SimpleNamespace(global_game=SimpleNamespace(costume_config=self.costume))
        task.ui_goto_page = Mock(return_value=True)
        task.screenshot = self.screenshot
        task.device = SimpleNamespace(click=self.tap, swipe=Mock())
        task.O_SS_GROUP_NAME = copy(SwitchSoul.O_SS_GROUP_NAME)
        task.O_SS_TEAM_NAME = copy(SwitchSoul.O_SS_TEAM_NAME)
        task.O_SS_GROUP_NAME.detect_and_ocr = Mock(return_value=[word('分组', 145)])
        task.O_SS_TEAM_NAME.detect_and_ocr = Mock(return_value=[word('目标', 150)])
        for name in ('I_SOUL_PRESET', 'I_SOU_TEAM_PRESENT', 'I_SOU_SWITCH_1', 'I_SOU_SWITCH_4',
                     'I_SOU_SWITCH_SURE', 'I_SOU_CLICK_PRESENT',
                     *(f'I_SOU_CHECK_GROUP_{i}' for i in range(1, 8))):
            rule = deepcopy(getattr(CostumeShikigamiAssets, name + '_11'))
            rule.variable_name = name
            rule.__dict__.pop('name', None)
            setattr(task, name, rule)
        task.I_SOU_CLICK_PRESENT.roi_front[:2] = [975, 290]
        self.frames = {
            'records': self.frame(task.I_SOUL_PRESET, task.I_CHECK_RECORDS),
            'panel': self.frame(task.I_SOU_TEAM_PRESENT, task.I_SOU_SWITCH_4),
            'group': self.hanafuda_frame((245,), task.I_SOU_SWITCH_4),
            'named': self.hanafuda_frame((245,), task.I_SOU_CLICK_PRESENT),
            'confirm': self.frame(task.I_SOU_SWITCH_SURE),
            'normal': self.frame(task.I_UI_SURE),
            'unknown': self.frame(),
        }
        self.frames['equipped'] = self.frames['group'].copy()
        task._soul_notice_ocr.detect_and_ocr = Mock(side_effect=lambda image: (
            [word('全队正在使用预设御魂和阴阳术', 70), word('替换阴阳师契灵成功', 118)]
            if image is self.frames['equipped'] else []))

    @staticmethod
    def frame(*items):
        frame = np.zeros((720, 1280, 3), np.uint8)
        for item in items:
            x, y = item.roi_front[:2]
            h, w = item.image.shape[:2]
            frame[y:y + h, x:x + w] = item.image
        return frame

    def hanafuda_frame(self, centers, *items):
        """花札幕台各行都有旧模板的底纹，只有选中的行带双侧金边。"""
        task = self.task
        frame = self.frame(task.I_SOU_TEAM_PRESENT, *items)
        frame[75:635, 1087:1242] = (196, 106, 66)
        for i in range(1, 8):
            mark = getattr(CostumeShikigamiAssets, f'I_SOU_CHECK_GROUP_{i}_11')
            x, y, w, h = mark.roi_front
            frame[y:y + h, x:x + w] = mark.image
        for cy in centers:
            tab = frame[cy - 26:cy + 27]
            tab[:, 1087:1089] = (247, 217, 155)
            tab[:, 1089:1093] = (218, 149, 76)
            tab[:, 1238:1242] = (216, 145, 74)
        return frame

    def screenshot(self):
        self.clock += .25
        self.assertLess(self.clock, 180)
        self.task.device.image = self.frames[self.pages[0]]
        if len(self.pages) > 1:
            self.pages.pop(0)
        return self.task.device.image

    def tap(self, x, y, control_name):
        self.assertEqual(SwitchSoul._current_switch_soul, '-')
        self.assertTrue(self.transitions, f'额外点击 {control_name}')
        expected, *pages = self.transitions.pop(0)
        self.assertEqual(control_name, expected)
        self.clicks.append((control_name, self.clock))
        self.points.append((x, y))
        self.pages = pages


class SwitchSoulFeedbackTest(SoulReplay):
    def test_scrolling_notice_accepts_partial_tail_and_same_line_ocr_fragments(self):
        detect = self.task._soul_notice_ocr.detect_and_ocr
        detect.side_effect = None
        head, tail = word('全队正在使用', 115), word('预设御魂', 112)
        head.box[[1, 2], 0] = 163
        tail.box[:, 0] += 170
        full = word('全队正在使用预设御魂和阴阳术', 70)
        full.box[:, 0] += 140
        for words in ([word('全队正在使用预设御魂', 3)],
                      [word('全队正使用 预设御魂和阴阳术', 215)],
                      [word('未命名', 71), full],
                      [tail, head, word('替换阴阳师契灵成功', 165)]):
            detect.return_value = words
            self.assertTrue(self.task._soul_equipped_notice(self.frames['group']))

    def test_unrelated_negative_or_cross_line_text_is_not_a_receipt(self):
        detect = self.task._soul_notice_ocr.detect_and_ocr
        detect.side_effect = None
        distant = word('预设御魂', 70)
        distant.box[:, 0] += 285
        for words in ([word('全队未使用预设御魂', 70)],
                      [word('全队正在使用预设御魂失败', 70)],
                      [word('是否全队正在使用预设御魂？', 70)],
                      [word('全队正在使用预设御魂已失效', 70)],
                      [word('全队正在使用', 70), distant],
                      [word('部分式神正在使用预设御魂和阴阳术', 70)],
                      [word('全队正在使用', 70), word('预设御魂和阴阳术', 118)]):
            detect.return_value = words
            self.assertFalse(self.task._soul_equipped_notice(self.frames['group']))

    def test_numbered_notice_must_be_new_for_each_team_in_batch(self):
        self.frames['group'] = self.hanafuda_frame((245,), self.task.I_SOU_SWITCH_1, self.task.I_SOU_SWITCH_4)
        self.pages = ['group']
        self.transitions = [('I_SOU_SWITCH_4', 'equipped', 'group'),
                            ('I_SOU_SWITCH_1', 'group'), ('I_SOU_SWITCH_1', 'group')]
        with self.assertRaisesRegex(GameStuckError, '确认装配'):
            self.task.run_switch_soul([(3, 4), (3, 1)])
        self.assertEqual(len(self.clicks), 3)
        self.assertEqual(SwitchSoul._current_switch_soul, '-')

    def test_stale_notice_missing_on_submit_frame_does_not_count_as_new(self):
        SwitchSoul._current_switch_soul = '-'
        self.pages = ['equipped', 'group']
        self.transitions = [('I_SOU_SWITCH_4', 'equipped', 'group'), ('I_SOU_SWITCH_4', 'group')]
        with self.assertRaisesRegex(GameStuckError, '确认装配'):
            self.task._equip_soul((3, None, None), number=4)
        self.assertEqual(len(self.clicks), 2)
        self.assertEqual(SwitchSoul._current_switch_soul, '-')
        self.assertLessEqual(self.clock, 115.25)

    def test_equivalent_number_formats_do_not_submit_twice_or_match_names(self):
        for target in (' 3， 3 ', (3, 3)):
            self.task.run_switch_soul(target)
        self.task.ui_goto_page.assert_not_called()
        SwitchSoul._current_switch_soul = ('name', '3', '3')
        self.assertFalse(self.task._numbered_soul_cached('3，3'))
        SwitchSoul._current_switch_soul = '-'
        self.assertFalse(self.task._numbered_soul_cached('-'))

    def test_batch_skips_only_consecutive_identical_presets(self):
        self.frames['group'] = self.hanafuda_frame((245,), self.task.I_SOU_SWITCH_1, self.task.I_SOU_SWITCH_4)
        self.pages = ['group']
        self.transitions = [('I_SOU_SWITCH_4', 'equipped', 'group'),
                            ('I_SOU_SWITCH_1', 'normal'), ('I_UI_SURE', 'equipped', 'group'),
                            ('I_SOU_SWITCH_4', 'equipped', 'group')]
        self.task.run_switch_soul([(3, 4), (3, 4), (3, 1), (3, 4)])
        self.assertFalse(self.transitions)
        self.assertEqual(len(self.clicks), 4)

    def test_immediate_number_then_same_name_verifies_fresh_frame_without_reclick(self):
        self.task.O_SS_TEAM_NAME.detect_and_ocr.return_value = [word('目标', 455)]
        self.pages = ['group']
        self.transitions = [('I_SOU_SWITCH_4', 'equipped', 'group')]
        self.task.run_switch_soul('3,4')
        after = self.clock
        self.task.run_switch_soul_by_name('分组', '目标')
        self.assertGreater(self.clock, after)
        self.assertEqual(len(self.clicks), 1)
        self.assertEqual(SwitchSoul._current_switch_soul, '3,4')
        self.assertIsNone(self.task._take_numbered_soul())

    def test_replaced_frame_or_invalidated_cache_cannot_authorize_skipping_named_target(self):
        self.task.O_SS_TEAM_NAME.detect_and_ocr.return_value = [word('目标', 455)]
        self.pages = ['group']
        for invalidate in (False, True):
            with self.subTest(invalidate=invalidate):
                SwitchSoul._current_switch_soul = '-'
                self.transitions = [('I_SOU_SWITCH_4', 'normal'), ('I_UI_SURE', 'equipped', 'group')]
                self.task.run_switch_soul('3,4')
                if invalidate:
                    SwitchSoul._current_switch_soul = '-'
                else:
                    self.task.device.image = self.frames['group'].copy()
                self.assertIsNone(self.task._take_numbered_soul())

    def test_notice_with_reward_or_unselected_group_cannot_confirm(self):
        for frame in (self.hanafuda_frame((245,), self.task.I_SOU_SWITCH_4, self.task.I_UI_REWARD),
                      self.hanafuda_frame((455,), self.task.I_SOU_SWITCH_4)):
            self.clock = 100
            self.frames['equipped'] = frame
            self.pages = ['group']
            self.transitions = [('I_SOU_SWITCH_4', 'equipped', 'group'), ('I_SOU_SWITCH_4', 'group')]
            with self.assertRaisesRegex(GameStuckError, '确认装配'):
                self.task.run_switch_soul('3,4')
            self.assertEqual(SwitchSoul._current_switch_soul, '-')

    def test_numbered_preset_selects_once_and_confirmed_cache_skips_next(self):
        self.transitions = [
            ('I_SOUL_PRESET', 'unknown', 'panel'),
            ('sou_group_3', 'panel', 'group'),
            ('I_SOU_SWITCH_4', 'group', 'unknown', 'confirm'),
            ('I_SOU_SWITCH_SURE', 'confirm', 'unknown', 'equipped', 'group'),
        ]
        self.task.run_switch_soul('3,4')
        self.assertEqual(len(self.clicks), 4)
        self.assertLess(self.clicks[2][1] - self.clicks[1][1], 2)
        self.task.device.swipe.assert_called_once()
        self.assertEqual(SwitchSoul._current_switch_soul, '3,4')
        self.task.run_switch_soul('3,4')
        self.task.ui_goto_page.assert_called_once()

    def test_selected_group_is_not_clicked_again_and_generic_confirmation_works(self):
        self.pages = ['group']
        self.transitions = [('I_SOU_SWITCH_4', 'normal'), ('I_UI_SURE', 'equipped', 'group')]
        self.task.run_switch_soul('3,4')
        self.assertEqual(len(self.clicks), 2)

    def test_two_dialogs_with_identical_button_and_delayed_return(self):
        for key, y in [('soul', 290), ('bondling', 320)]:
            frame = self.frames[key] = self.frames['normal'].copy()
            frame[267:363, 412:868] = 210
            frame[y:y + 20, 450:810:2] = 32
        for first, second, gap in [('soul', 'bondling', []), ('bondling', 'soul', ['group'] * 3)]:
            with self.subTest(first=first):
                SwitchSoul._current_switch_soul = '-'
                self.pages = ['group']
                self.transitions = [('I_SOU_SWITCH_4', first),
                                    ('I_UI_SURE', first, first, *gap, second),
                                    ('I_UI_SURE', second, second, 'group'),
                                    ('I_SOU_SWITCH_4', 'equipped', 'group')]
                self.task.run_switch_soul('3,4')
                self.assertFalse(self.transitions)
                self.assertEqual(SwitchSoul._current_switch_soul, '3,4')

    def test_notice_over_dialog_is_ignored_until_last_confirmation_closes(self):
        for key, y in [('soul', 290), ('bondling', 320)]:
            frame = self.frames[key] = self.frames['normal'].copy()
            frame[267:363, 412:868] = 210
            frame[y:y + 20, 450:810:2] = 32
        self.pages = ['group']
        self.transitions = [('I_SOU_SWITCH_4', 'soul'),
                            ('I_UI_SURE', 'equipped', 'group', 'group', 'bondling'),
                            ('I_UI_SURE', 'bondling', 'equipped', 'group')]
        with patch.object(self.task, '_soul_equipped_notice',
                          wraps=self.task._soul_equipped_notice) as detect:
            self.task.run_switch_soul('3,4')
        self.assertFalse(self.transitions)
        self.assertEqual(len(self.clicks), 3)
        for call in detect.call_args_list:
            self.assertIsNot(call.args[0], self.frames['soul'])
            self.assertIsNot(call.args[0], self.frames['bondling'])

    def test_notice_before_late_dialog_cannot_replace_post_confirm_receipt(self):
        self.pages = ['group']
        self.transitions = [('I_SOU_SWITCH_4', 'equipped', 'group', 'group', 'normal'),
                            ('I_UI_SURE', 'group'),
                            ('I_SOU_SWITCH_4', 'equipped', 'group')]
        self.task.run_switch_soul('3,4')
        self.assertFalse(self.transitions)
        self.assertGreaterEqual(self.clicks[2][1] - self.clicks[1][1], 2)

    def test_unrelated_ocr_without_notice_bar_rechecks_after_stable_named_entry(self):
        self.frames['other'] = self.frames['named'].copy()
        self.frames['equipped'] = self.frames['named'].copy()
        self.task._soul_notice_ocr.detect_and_ocr.side_effect = lambda image: (
            [word('已成功切换其他配置', 118)] if image is self.frames['other'] else
            [word('全队正在使用预设御魂和阴阳术', 118)] if image is self.frames['equipped'] else [])
        for initial in ('named', 'other', 'normal'):
            with self.subTest(initial=initial):
                SwitchSoul._current_switch_soul = '-'
                self.pages = ['named']
                self.transitions = [('I_SOU_CLICK_PRESENT', initial)]
                if initial == 'normal':
                    self.transitions.append(('I_UI_SURE', 'other', 'named'))
                self.transitions.append(('I_SOU_CLICK_PRESENT', 'equipped', 'named'))
                self.task.run_switch_soul_by_name('分组', '目标')
                self.assertFalse(self.transitions)
                self.assertGreaterEqual(self.clicks[-1][1] - self.clicks[-2][1], 2)
                self.assertEqual(SwitchSoul._current_switch_soul, ('name', '分组', '目标'))

    def test_new_notice_bar_accepts_any_text_without_ocr(self):
        for top, height in ((220, 40), (171, 36), (150, 38)):
            with self.subTest(top=top):
                bar = self.frames['group'].copy()
                bar[top - 5:top + height + 5, 500:780] = 210
                bar[top:top + height, 500:780] = 60
                self.assertFalse(self.task._soul_notice_bar(bar))
                bar[top + 8:top + 28, 560:720:3] = 225
                self.frames['toast'] = bar
                self.assertTrue(self.task._soul_equipped_notice(bar))
                SwitchSoul._current_switch_soul = '-'
                self.pages = ['group']
                self.transitions = [('I_SOU_SWITCH_4', 'toast', 'group')]
                self.task.run_switch_soul('3,4')
                self.assertEqual(SwitchSoul._current_switch_soul, '3,4')

    def test_single_or_stacked_short_notices_do_not_resubmit(self):
        soul = word('装备御魂成功', 118)
        bondling = word('替换阴阳师契灵成功', 70)
        for words in ([soul], [bondling], [bondling, soul]):
            with self.subTest(words=words):
                SwitchSoul._current_switch_soul = '-'
                self.task._soul_notice_ocr.detect_and_ocr.side_effect = lambda image: (
                    words if image is self.frames['equipped'] else [])
                self.pages = ['group']
                self.transitions = [('I_SOU_SWITCH_4', 'equipped', 'group')]
                self.task.run_switch_soul('3,4')
                self.assertEqual(SwitchSoul._current_switch_soul, '3,4')

    def test_late_notice_before_recheck_avoids_second_click(self):
        self.pages = ['group']
        self.transitions = [('I_SOU_SWITCH_4', *(['group'] * 9), 'equipped', 'group')]
        self.task.run_switch_soul('3,4')
        self.assertEqual(len(self.clicks), 1)
        self.assertEqual(SwitchSoul._current_switch_soul, '3,4')

    def test_number_and_name_group_checks_on_all_twelve_themes(self):
        for skin in range(1, 13):
            self.costume.costume_shikigami_type = ShikigamiType(f'costume_shikigami_{skin}')
            for row in range(1, 8):
                with self.subTest(skin=skin, row=row):
                    name = f'I_SOU_CHECK_GROUP_{row}'
                    mark = deepcopy(getattr(CostumeShikigamiAssets, f'{name}_{skin}'))
                    setattr(self.task, name, mark)
                    _, y, _, h = mark.roi_front
                    self.task.device.image = (self.hanafuda_frame((y + h // 2,)) if skin == 11
                                              else self.frame(mark))
                    self.assertTrue(self.task._group_selected(row))
                    self.assertTrue(self.task._group_selected(row, (1120, y + h // 2 - 14, 70, 28)))
                    self.assertFalse(self.task._group_selected(row, (1120, y + 70, 70, 28)))

    def test_missing_eighth_skin_asset_uses_same_skin_strip_on_eighth_row_only(self):
        task = self.task
        self.costume.costume_shikigami_type = ShikigamiType.COSTUME_SHIKIGAMI_12
        task.I_SOU_CHECK_GROUP_7 = deepcopy(CostumeShikigamiAssets.I_SOU_CHECK_GROUP_7_12)
        task.device.image = self.frame(task.I_SOU_CHECK_GROUP_7)
        self.assertFalse(task._group_selected(8))
        strip = deepcopy(task.I_SOU_CHECK_GROUP_7)
        strip.roi_front[1] += 70
        task.device.image = self.frame(strip)
        self.assertTrue(task._group_selected(8))

    def test_hanafuda_only_highlighted_row_is_selected_even_if_all_old_markers_match(self):
        task = self.task
        for selected in range(1, 9):
            with self.subTest(selected=selected):
                task.device.image = self.hanafuda_frame((105 + 70 * (selected - 1),))
                self.assertTrue(task.appear(task.I_SOU_CHECK_GROUP_6))
                self.assertEqual([i for i in range(1, 9) if task._group_selected(i)], [selected])
                self.assertEqual(task._group_selected(6, (1135, 434, 62, 41)), selected == 6)
        # 名称模式使用滚动后的实际位置，不能退回编号行。
        task.device.image = self.hanafuda_frame((423,))
        self.assertTrue(task._group_selected(5, (1135, 403, 62, 41)))
        self.assertFalse(task._group_selected(6))

    def test_hanafuda_numbered_and_named_switch_from_another_group(self):
        task = self.task
        self.frames['third'] = self.hanafuda_frame((245,), task.I_SOU_SWITCH_1, task.I_SOU_CLICK_PRESENT)
        self.frames['sixth'] = self.hanafuda_frame((455,), task.I_SOU_SWITCH_1, task.I_SOU_CLICK_PRESENT)
        task.O_SS_GROUP_NAME.detect_and_ocr.return_value = [word('寮活动', 140), word('逢魔', 350)]
        self.frames['equipped'] = self.frames['sixth'].copy()
        for named in (False, True):
            with self.subTest(named=named):
                self.pages = ['third']
                self.transitions = [
                    ('SS_GROUP_NAME' if named else 'sou_group_6', 'third', 'sixth'),
                    ('I_SOU_CLICK_PRESENT' if named else 'I_SOU_SWITCH_1', 'normal'),
                    ('I_UI_SURE', 'equipped', 'sixth'),
                ]
                if named:
                    task.O_SS_TEAM_NAME.detect_and_ocr.side_effect = lambda image: (
                        [word('通用', 150)] if image is self.frames['sixth'] else [word('其他队', 150)])
                    task.run_switch_soul_by_name('逢魔', '通用')
                    self.assertEqual(SwitchSoul._current_switch_soul, ('name', '逢魔', '通用'))
                else:
                    task.run_switch_soul('6,1')
                    self.assertEqual(SwitchSoul._current_switch_soul, '6,1')
                self.assertFalse(self.transitions)

    def test_hanafuda_scrolled_numbered_receipt_still_matches_only_third_row(self):
        self.frames['equipped'] = self.hanafuda_frame((239,), self.task.I_SOU_SWITCH_4)
        self.task.device.image = self.frames['equipped']
        self.assertEqual([i for i in range(1, 9) if self.task._group_selected(i)], [3])
        self.assertFalse(self.task._group_selected(3, (1100, 246, 75, 20)))
        self.pages = ['group']
        self.transitions = [('I_SOU_SWITCH_4', 'equipped', 'group')]
        self.task.run_switch_soul('3,4')
        self.assertEqual(len(self.clicks), 1)

    def test_hanafuda_missing_conflicting_or_partial_highlight_never_authorizes_equipping(self):
        task = self.task
        one_side = self.hanafuda_frame((245,))
        one_side[:, 1238:1242] = 0
        gray = self.hanafuda_frame((245,))[:, :, 1:2].repeat(3, axis=2)
        for frame in (self.hanafuda_frame(()), self.hanafuda_frame((245, 455)), one_side, gray):
            task.device.image = frame
            self.assertFalse(task._group_selected(3))

    def test_hanafuda_losing_group_during_named_search_does_not_scroll_other_teams(self):
        task = self.task
        self.pages = ['named'] * 5 + ['other']
        self.frames['other'] = self.hanafuda_frame((455,), task.I_SOU_CLICK_PRESENT)
        task.O_SS_TEAM_NAME.detect_and_ocr.return_value = [word('其他队', 150)]
        with self.assertRaisesRegex(GameStuckError, '定位队伍'):
            task.run_switch_soul_by_name('分组', '目标')
        task.device.swipe.assert_not_called()
        self.assertFalse(self.clicks)
        self.assertEqual(SwitchSoul._current_switch_soul, '-')

    def test_missing_team_reports_the_selected_group_and_target(self):
        self.pages = ['named']
        with self.assertRaisesRegex(GameStuckError, r'未找到队伍 \[分组,缺失\]'):
            self.task.run_switch_soul_by_name('分组', '缺失')
        self.assertFalse(self.clicks)
        self.assertEqual(SwitchSoul._current_switch_soul, '-')

    def test_single_slow_back_does_not_loop_on_missing_records_marker(self):
        self.pages = ['back']
        self.frames['back'] = self.frame(self.task.I_SOU_CHECK_IN, self.task.I_RECORD_SOUL_BACK)
        self.transitions = [('I_RECORD_SOUL_BACK', 'back', 'unknown', 'back', 'unknown')]
        SwitchSoul._current_switch_soul = '-'
        self.task.exit_shikigami_records()
        self.assertEqual(len(self.clicks), 1)

    def test_missing_group_selection_never_reaches_team(self):
        self.pages = ['panel']
        self.transitions = [('sou_group_3', 'panel')] * 3
        with self.assertRaisesRegex(GameStuckError, '选择分组'):
            self.task.run_switch_soul('3,4')
        self.assertEqual(len(self.clicks), 3)
        self.assertTrue(all(b[1] - a[1] >= 2 for a, b in zip(self.clicks, self.clicks[1:])))
        self.assertEqual(SwitchSoul._current_switch_soul, '-')

    def test_missing_receipt_or_unconfirmed_dialog_never_caches(self):
        unexpected = deepcopy(self.task.I_UI_CONFIRM)
        unexpected.roi_front[:2] = [700, 320]
        self.frames['blocked'] = self.hanafuda_frame((245,), self.task.I_SOU_SWITCH_4, unexpected)
        self.frames['wrong_group'] = self.hanafuda_frame((455,), self.task.I_SOU_SWITCH_4)
        for start, steps in (
                ('normal', []),
                ('blocked', []),
                ('group', [('I_SOU_SWITCH_4', 'group')] * 2),
                ('group', [('I_SOU_SWITCH_4', 'confirm'), ('I_SOU_SWITCH_SURE', 'confirm')]),
                ('group', [('I_SOU_SWITCH_4', 'confirm'), ('I_SOU_SWITCH_SURE', 'blocked')]),
                ('group', [('I_SOU_SWITCH_4', 'normal'), ('I_UI_SURE', 'wrong_group')]),
                ('group', [('I_SOU_SWITCH_4', 'normal'), ('I_UI_SURE', 'unknown')]),
                ('group', [('I_SOU_SWITCH_4', 'normal'), ('I_UI_SURE', 'panel')])):
            with self.subTest(steps=steps):
                self.clock = 100
                self.pages = [start]
                self.transitions = list(steps)
                self.clicks.clear()
                with self.assertRaises(GameStuckError):
                    self.task.run_switch_soul('3,4')
                self.assertEqual(len(self.clicks), len(steps))
                self.assertLess(self.clock, 120)
                self.assertEqual(SwitchSoul._current_switch_soul, '-')

    def test_named_preset_matches_button_in_ocr_row_only(self):
        task = self.task
        original = (task.O_SS_GROUP_NAME.keyword, task.O_SS_TEAM_NAME.keyword,
                    task.I_SOU_CLICK_PRESENT.roi_back)
        self.pages = ['panel']
        self.frames['equipped'] = self.frames['named'].copy()
        self.transitions = [('SS_GROUP_NAME', 'named'), ('I_SOU_CLICK_PRESENT', 'normal'),
                            ('I_UI_SURE', 'equipped', 'named')]
        task.run_switch_soul_by_name('分组', '目标')
        self.assertEqual(len(self.clicks), 3)
        self.assertTrue(975 <= self.points[1][0] <= 1009 and 290 <= self.points[1][1] <= 324)
        self.assertEqual(SwitchSoul._current_switch_soul, ('name', '分组', '目标'))
        task.run_switch_soul_by_name('分组', '目标')
        task.ui_goto_page.assert_called_once()
        self.assertEqual(original, (task.O_SS_GROUP_NAME.keyword, task.O_SS_TEAM_NAME.keyword,
                                    task.I_SOU_CLICK_PRESENT.roi_back))
        task.device.swipe.assert_not_called()

    def test_name_and_number_cache_do_not_collide(self):
        task = self.task
        task.click_preset = Mock()
        task.switch_soul_by_name = Mock()
        task.switch_souls = Mock()
        task.run_switch_soul_by_name('3', '3')
        task.run_switch_soul_by_name('3', '3')
        task.switch_soul_by_name.assert_called_once_with('3', '3')
        task.run_switch_soul('3,3')
        task.switch_souls.assert_called_once_with((3, 3))

    def test_changed_group_name_at_the_same_position_cannot_equip(self):
        task = self.task
        self.pages = ['named']
        task.O_SS_GROUP_NAME.detect_and_ocr.side_effect = lambda img: [
            word('分组' if not task.O_SS_TEAM_NAME.detect_and_ocr.called else '另一组', 145)]
        with self.assertRaises(GameStuckError):
            task.run_switch_soul_by_name('分组', '目标')
        self.assertFalse(self.clicks)
        self.assertEqual(SwitchSoul._current_switch_soul, '-')

    def test_confirmed_dialog_cannot_cache_changed_team_or_missing_button(self):
        self.frames['changed'] = self.frames['named'].copy()
        self.frames['empty'] = self.hanafuda_frame((245,))
        self.task.O_SS_TEAM_NAME.detect_and_ocr.side_effect = lambda image: [
            word('其他队' if image is self.frames['changed'] else '目标', 150)]
        for page in ('changed', 'empty'):
            with self.subTest(page=page):
                self.clock = 100
                self.pages = ['named']
                self.clicks.clear()
                self.transitions = [('I_SOU_CLICK_PRESENT', 'normal'), ('I_UI_SURE', page)]
                with self.assertRaisesRegex(GameStuckError, '确认装配'):
                    self.task.run_switch_soul_by_name('分组', '目标')
                self.assertEqual(len(self.clicks), 2)
                self.assertEqual(SwitchSoul._current_switch_soul, '-')

    def test_wrong_row_icon_does_not_authorize_click(self):
        self.pages = ['named']
        self.task.O_SS_TEAM_NAME.detect_and_ocr.return_value = [word('目标', 0)]
        with self.assertRaisesRegex(GameStuckError, '选择队伍'):
            self.task.run_switch_soul_by_name('分组', '目标')
        self.assertFalse(self.clicks)

    def test_unknown_or_duplicate_group_is_not_guessed(self):
        self.pages = ['panel']
        for rows in ([], [word('分组', 10), word('分组', 80)], [word('其他', 100)]):
            with self.subTest(rows=rows):
                self.task.O_SS_GROUP_NAME.detect_and_ocr.return_value = rows
                self.clock = 100
                with self.assertRaises(GameStuckError):
                    self.task.run_switch_soul_by_name('分组', '目标')
                self.assertFalse(self.clicks)
                self.assertEqual(SwitchSoul._current_switch_soul, '-')

    def test_lost_preset_entry_is_retried_but_stable_panel_ends_wait(self):
        self.transitions = [('I_SOUL_PRESET', 'records'), ('I_SOUL_PRESET', 'group'),
                            ('I_SOU_SWITCH_4', 'normal'), ('I_UI_SURE', 'equipped', 'group')]
        self.task.run_switch_soul('3,4')
        self.assertEqual(len(self.clicks), 4)
        self.assertGreaterEqual(self.clicks[1][1] - self.clicks[0][1], 2)


class OrochiSoulNoticeTest(SoulReplay):
    task_type = OrochiTask

    def test_numbered_preset_accepts_one_frame_notice_and_caches_after_return(self):
        self.pages = ['group']
        self.transitions = [('I_SOU_SWITCH_4', 'equipped', 'group')]
        self.task.run_switch_soul('3,4')
        self.assertEqual(SwitchSoul._current_switch_soul, '3,4')
        self.task.run_switch_soul('3,4')
        self.assertEqual(len(self.clicks), 1)
        self.task.ui_goto_page.assert_called_once()


class AbyssSoulNoticeTest(SoulReplay):
    task_type = AbyssTask

    def test_same_number_and_name_only_submits_once_inside_abyss(self):
        task = self.task
        task.config.abyss_shadows = SimpleNamespace(general_switch_soul_config=SimpleNamespace(
            enable=True, switch_group_team='3,4', enable_switch_by_name=True, group_name='分组', team_name='目标'))
        task.O_SS_TEAM_NAME.detect_and_ocr.return_value = [word('目标', 455)]
        task._open_abyss_records = Mock()
        task._leave_abyss_records = Mock()
        self.pages = ['group']
        self.transitions = [('I_SOU_SWITCH_4', 'normal'), ('I_UI_SURE', 'equipped', 'group')]
        task.switch_enemy_soul(EmemyType.GENERAL)
        self.assertEqual(len(self.clicks), 2)
        self.assertEqual(SwitchSoul._current_switch_soul, '3,4')
        task._leave_abyss_records.assert_called_once()
        task.ui_goto_page.assert_not_called()

    def test_direct_named_switch_accepts_notice_and_returns_to_abyss(self):
        task = self.task
        task.config.abyss_shadows = SimpleNamespace(general_switch_soul_config=SimpleNamespace(
            enable=False, enable_switch_by_name=True, group_name='分组', team_name='目标'))
        task._open_abyss_records = Mock()
        task._leave_abyss_records = Mock()
        self.frames['equipped'] = self.frames['named'].copy()
        self.pages = ['named']
        self.transitions = [('I_SOU_CLICK_PRESENT', 'equipped', 'named')]
        task.switch_enemy_soul(EmemyType.GENERAL)
        self.assertEqual(SwitchSoul._current_switch_soul, ('name', '分组', '目标'))
        task._open_abyss_records.assert_called_once()
        task._leave_abyss_records.assert_called_once()
        task.ui_goto_page.assert_not_called()
        self.assertEqual(len(self.clicks), 1)


class DemonEncounterSoulTest(SoulReplay):
    task_type = DemonEncounterTask

    def setUp(self):
        super().setUp()
        task = self.task
        self.config = task.config.demon_encounter = DemonEncounter()
        self.config.demon_soul_config.enable = True
        self.config.demon_soul_config.demon_oboroguruma = '逢魔,胧车'
        for name in ('check_time', 'execute_lantern', 'execute_boss', 'set_next_run'):
            setattr(task, name, Mock(return_value=True))
        clock = patch('tasks.DemonEncounter.script_task.datetime')
        self.weekday = clock.start().now.return_value.weekday
        self.addCleanup(clock.stop)
        self.weekday.return_value = 5
        task.ui_goto_page.side_effect = lambda page: self.screenshot() is not None
        task.O_SS_GROUP_NAME.detect_and_ocr.return_value = [word('逢魔', 350)]
        task.O_SS_TEAM_NAME.detect_and_ocr.return_value = [word('通用', 0), word('胧车', 150)]
        self.frames['sixth'] = self.hanafuda_frame((455,), task.I_SOU_SWITCH_1, task.I_SOU_CLICK_PRESENT)
        self.frames['equipped'] = self.frames['sixth'].copy()
        self.pages = ['sixth']
        self.transitions = [('I_SOU_CLICK_PRESENT', 'normal'), ('I_UI_SURE', 'equipped', 'sixth')]

    def run_task(self):
        with self.assertRaises(TaskEnd):
            self.task.run()
        self.assertFalse(self.transitions)
        self.task.execute_lantern.assert_called_once()

    def test_saturday_same_preset_equips_and_confirms_only_once(self):
        self.run_task()
        self.assertEqual([item for item, _ in self.clicks], ['I_SOU_CLICK_PRESENT', 'I_UI_SURE'])
        self.assertEqual(SwitchSoul._current_switch_soul, ('name', '逢魔', '胧车'))
        self.task._soul_notice_ocr.detect_and_ocr.assert_called()

    def test_equipped_before_task_fresh_notice_replaces_dialog_only_for_this_click(self):
        self.transitions = [('I_SOU_CLICK_PRESENT', 'sixth', 'equipped', 'equipped', 'sixth')]
        self.run_task()
        self.assertEqual([item for item, _ in self.clicks], ['I_SOU_CLICK_PRESENT'])
        self.assertEqual(SwitchSoul._current_switch_soul, ('name', '逢魔', '胧车'))

    def test_named_only_pre_equipped_team_rechecks_name_after_notice(self):
        self.config.demon_soul_config.demon_oboroguruma = '逢魔,胧车'
        self.transitions = [('I_SOU_CLICK_PRESENT', 'equipped', 'sixth')]
        self.run_task()
        self.assertEqual(SwitchSoul._current_switch_soul, ('name', '逢魔', '胧车'))

    def test_preexisting_persistent_or_unverified_notice_never_counts(self):
        self.frames['missing'] = self.hanafuda_frame((455,), self.task.I_SOU_SWITCH_1)
        for start, pages in (
                ('equipped', ['equipped', 'sixth']),
                ('sixth', ['equipped']),
                ('sixth', ['equipped', 'panel']),
                ('sixth', ['equipped', 'missing'])):
            with self.subTest(start=start, pages=pages):
                self.clock = 100
                self.pages = [start]
                self.transitions = [('I_SOU_CLICK_PRESENT', *pages)]
                if pages[-1] == 'sixth':
                    self.transitions.append(('I_SOU_CLICK_PRESENT', 'sixth'))
                with self.assertRaisesRegex(GameStuckError, '确认装配'):
                    self.task.run()
                self.assertEqual(SwitchSoul._current_switch_soul, '-')
                self.task.execute_lantern.assert_not_called()
                self.assertLess(self.clock, 120)

    def test_late_dialog_still_requires_confirmation_after_notice(self):
        self.transitions = [('I_SOU_CLICK_PRESENT', 'equipped', 'normal'), ('I_UI_SURE', 'equipped', 'sixth')]
        self.run_task()
        self.assertEqual([item for item, _ in self.clicks], ['I_SOU_CLICK_PRESENT', 'I_UI_SURE'])

    def test_named_target_moving_after_notice_cannot_be_cached(self):
        self.config.demon_soul_config.demon_oboroguruma = '逢魔,胧车'
        self.frames['moved'] = self.frames['sixth'].copy()
        self.task.O_SS_TEAM_NAME.detect_and_ocr.side_effect = lambda image: [
            word('胧车', 0 if image is self.frames['moved'] else 150)]
        self.transitions = [('I_SOU_CLICK_PRESENT', 'equipped', 'moved')]
        with self.assertRaisesRegex(GameStuckError, '确认装配'):
            self.task.run()
        self.assertEqual(SwitchSoul._current_switch_soul, '-')
        self.task.execute_lantern.assert_not_called()

    def test_extreme_boss_uses_the_same_named_preset(self):
        self.weekday.return_value = 1
        self.config.best_demon_boss_config.best_demon_shinkirou_select = True
        self.config.demon_soul_config.demon_shinkirou = '逢魔，胧车'
        self.run_task()
        self.assertEqual(SwitchSoul._current_switch_soul, ('name', '逢魔', '胧车'))

    def test_numbered_cache_alone_cannot_skip_named_switch(self):
        SwitchSoul._current_switch_soul = '6,1'
        self.transitions.clear()
        self.task.run_switch_soul_by_name = Mock()
        self.run_task()
        self.task.run_switch_soul_by_name.assert_called_once_with('逢魔', '胧车')

    def test_same_team_name_in_another_group_still_switches(self):
        self.transitions.clear()
        self.config.demon_soul_config.demon_oboroguruma = '日常,通用'
        self.task.run_switch_soul_by_name = Mock()
        self.run_task()
        self.task.run_switch_soul_by_name.assert_called_once_with('日常', '通用')

    def test_named_switch_stops_on_second_navigation_failure(self):
        self.transitions.clear()
        self.task.ui_goto_page.side_effect = [True, False]
        with self.assertRaisesRegex(GameStuckError, '未到达式神录'):
            self.task.run()
        self.assertFalse(self.transitions)
        self.task.execute_lantern.assert_not_called()

    def test_named_switch_without_dialog_aborts(self):
        self.config.demon_soul_config.demon_oboroguruma = '逢魔,胧车'
        self.transitions = [('I_SOU_CLICK_PRESENT', 'sixth')] * 2
        with self.assertRaisesRegex(GameStuckError, '确认装配'):
            self.task.run()
        self.assertFalse(self.transitions)
        self.task.execute_lantern.assert_not_called()
        self.assertEqual(SwitchSoul._current_switch_soul, '-')

    def test_ambiguous_or_changed_rows_cannot_skip_named_switch(self):
        task = self.task
        SwitchSoul._current_switch_soul = '6,1'
        self.screenshot()
        confirmed = task._numbered_soul_identity('6,1')
        self.assertIsNotNone(confirmed)
        for groups, teams in (
                ([word('逢魔', 350)], []),
                ([word('逢魔', 350)], [word('通用', 0), word('通用', 150)]),
                ([word('逢魔', 350)], [word('通用', 150)]),
                ([word('逢魔', 350)], [word('通用', 10)]),
                ([word('逢魔', 350), word('逢魔', 140)], [word('通用', 0)]),
                ([word('逢魔之时', 350)], [word('通用', 0)])):
            with self.subTest(groups=groups, teams=teams):
                task.O_SS_GROUP_NAME.detect_and_ocr.return_value = groups
                task.O_SS_TEAM_NAME.detect_and_ocr.return_value = teams
                self.assertFalse(task._same_numbered_soul(confirmed, '逢魔', '通用'))
