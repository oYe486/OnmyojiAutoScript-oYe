"""庭院背景识别、原始区域和旧流程隔离验证，不连接设备。"""

import unittest
from pathlib import Path
import cv2
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from module.atom.image import RuleImage
from tasks.GameUi.courtyard import COURTYARD_SKINS, CourtyardEntrances, matching_skins
from tasks.GameUi.game_ui import GameUi
from module.exception import GameStuckError
from tasks.GameUi.page import (courtyard_entrances, legacy_courtyard_entrances, page_main, page_exploration,
                               page_town, page_summon, page_guild, page_shikigami_records, page_onmyodo,
                               page_friends, page_mall, page_team, page_nawu, page_collection, page_travel)

EXP = 'I_MAIN_GOTO_EXPLORATION'
TOWN = 'I_MAIN_GOTO_TOWN'
SUMMON = 'I_MAIN_GOTO_SUMMON'


def template(kind, suffix, roi, seed):
    item = RuleImage(roi, (0, 0, 1280, 720), 'Template matching', 0.7, '')
    item.variable_name = kind + suffix
    item._image = np.random.default_rng(seed).integers(0, 255, (roi[3], roi[2], 3), dtype=np.uint8)
    return item


class InferenceTest(unittest.TestCase):
    def setUp(self):
        self.image = np.zeros((720, 1280, 3), dtype=np.uint8)
        self.target = template(EXP, '_1', (100, 100, 20, 30), 1)
        self.town = template(TOWN, '_1', (300, 300, 20, 30), 2)
        self.summon = template(SUMMON, '_1', (600, 400, 20, 30), 3)
        self.model = CourtyardEntrances({EXP: [self.target], TOWN: [self.town], SUMMON: [self.summon]})

    def paste(self, item, x=None, y=None):
        px, py, w, h = item.roi_front
        x, y = (px if x is None else x), (py if y is None else y)
        self.image[y:y+h, x:x+w] = item.image

    def test_other_entrance_locates_missing_target_without_mutating_assets(self):
        self.paste(self.town)
        self.target.roi_front[:] = [900, 600, 20, 30]
        self.assertEqual(self.model.infer(self.image, EXP), ('1', (100, 100, 20, 30)))
        self.assertEqual(self.town.roi_front, [300, 300, 20, 30])

    def test_same_icon_at_another_location_does_not_identify_skin(self):
        self.paste(self.town, 800, 300)
        self.assertIsNone(self.model.infer(self.image, EXP))

    def test_ambiguity_requires_another_independent_entrance(self):
        other = template(TOWN, '_2', (300, 300, 20, 30), 2)
        variant = template(TOWN, '_1_1', (300, 300, 20, 30), 2)
        model = CourtyardEntrances({EXP: [self.target], TOWN: [self.town, other, variant], SUMMON: [self.summon]})
        self.paste(self.town)
        self.assertIsNone(model.infer(self.image, EXP))
        self.paste(self.summon)
        self.assertEqual(model.infer(self.image, EXP)[0], '1')

    def test_no_match_wrong_resolution_and_missing_target(self):
        self.assertIsNone(self.model.infer(self.image, EXP))
        self.paste(self.town)
        self.assertIsNone(self.model.infer(self.image[:600], EXP))
        self.assertIsNone(self.model.infer(self.image, 'missing'))

    def test_default_skin_and_each_target_kind(self):
        for kind in (EXP, TOWN, SUMMON):
            with self.subTest(kind=kind):
                other = TOWN if kind != TOWN else EXP
                a = template(kind, '', (100, 100, 20, 30), 7)
                b = template(other, '', (300, 300, 20, 30), 8)
                model = CourtyardEntrances({kind: [a], other: [b]})
                self.image.fill(0)
                self.paste(b)
                self.assertEqual(model.infer(self.image, kind), ('default', (100, 100, 20, 30)))

    def test_large_original_roi_is_valid(self):
        self.paste(self.town)
        self.assertTrue(CourtyardEntrances.safe_roi((464, 160, 324, 75)))
        for entry in self.model.entries:
            if entry.kind == EXP:
                entry.template.roi_front[:] = [0, 0, 324, 75]
        # 不受内部匹配副本的可变坐标影响。
        self.assertEqual(self.model.infer(self.image, EXP)[1], (100, 100, 20, 30))

    def test_large_target_is_preserved_but_invalid_or_conflicting_coordinates_are_rejected(self):
        self.paste(self.town)
        wide = template(EXP, '_1', (100, 100, 324, 75), 9)
        self.assertEqual(CourtyardEntrances({EXP: [wide], TOWN: [self.town]}).infer(self.image, EXP),
                         ('1', (100, 100, 324, 75)))
        for roi in ((-1, 10, 20, 30), (1270, 10, 20, 30), (10, 700, 20, 30), (10, 10, 0, 30)):
            self.assertFalse(CourtyardEntrances.safe_roi(roi))
        variant = template(EXP, '_1_1', (150, 100, 20, 30), 10)
        self.assertIsNone(CourtyardEntrances({EXP: [self.target, variant], TOWN: [self.town]}).infer(self.image, EXP))

    def test_target_itself_is_not_skin_evidence(self):
        self.paste(self.target)
        self.assertIsNone(self.model.infer(self.image, EXP))

    def test_unconfirmed_remote_match_and_tied_skins_cannot_authorize_input(self):
        self.paste(self.target, 1007, 135)
        self.assertIsNone(self.model.infer(self.image, EXP))
        other = template(TOWN, '_2', (400, 300, 20, 30), 4)
        model = CourtyardEntrances({EXP: [self.target], TOWN: [self.town, other]})
        for item in (self.target, self.town, other):
            self.paste(item)
        self.assertEqual(model.leading_skins(self.image, EXP), {'1', '2'})
        self.assertIsNone(model.infer(self.image, EXP))

    def test_skin_14_town_crop_only_supports_legacy_navigation(self):
        path = Path(__file__).parent / 'fixtures' / 'courtyard' / 'town_14.png'
        crop = cv2.cvtColor(cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), 1), cv2.COLOR_BGR2RGB)
        self.image[337:367, 842:855] = crop
        self.assertIsNone(courtyard_entrances.infer(self.image, EXP))
        self.assertEqual(legacy_courtyard_entrances.infer(self.image, EXP), ('14', (464, 160, 324, 75)))

    def test_real_asset_catalog_is_complete_and_original(self):
        from tasks.GameUi.page import main_goto_exploration_list
        self.assertEqual([e.template.name for e in legacy_courtyard_entrances.entries if e.kind == EXP],
                         [item.name for item in main_goto_exploration_list])
        self.assertNotIn('15', {e.skin for e in legacy_courtyard_entrances.entries})
        self.assertEqual({e.skin for e in courtyard_entrances.entries}, {'16', '15', '13', '4', '2', '5'})
        for entry in courtyard_entrances.entries:
            self.assertEqual(len(entry.template.image.shape), 3)

    def test_real_templates_locate_exploration_when_exploration_is_absent(self):
        for skin in {e.skin for e in courtyard_entrances.entries}:
            with self.subTest(skin=skin):
                image = np.zeros((720, 1280, 3), dtype=np.uint8)
                for entry in courtyard_entrances.entries:
                    if entry.skin != skin or entry.kind == EXP or not courtyard_entrances.safe_roi(entry.roi):
                        continue
                    x, y, _, _ = entry.roi
                    mat = entry.template.image
                    h, w = mat.shape[:2]
                    image[y:y+h, x:x+w] = mat
                self.assertEqual(courtyard_entrances.infer(image, EXP)[0], skin)


class NavigationTest(unittest.TestCase):
    def setUp(self):
        self.ui = GameUi.__new__(GameUi)
        self.ui.__dict__['device'] = SimpleNamespace(image=np.zeros((720, 1280, 3), dtype=np.uint8),
                                                    screenshot=Mock(), click=Mock())
        self.ui.ui_page_appear = Mock(return_value=True)
        self.ui.appear = Mock(return_value=False)
        self.ui.ui_wait_until_appear = Mock(return_value=True)
        self.timer = Mock(reached=Mock(return_value=False))

    def show_skin(self, marker, dx=0, dy=0):
        h, w = marker.template.shape[:2]
        x, y = marker.x + dx, marker.y + dy
        self.ui.device.image[y:y+h, x:x+w] = marker.template

    def test_six_skins_against_each_other_and_all_original_areas(self):
        self.assertEqual({s.skin for s in COURTYARD_SKINS}, {'16', '15', '13', '4', '2', '5'})
        for marker in COURTYARD_SKINS:
            self.ui.device.image.fill(0)
            self.show_skin(marker)
            with self.subTest(skin=marker.name), patch.object(RuleImage, 'match', side_effect=AssertionError):
                self.assertEqual(matching_skins(self.ui.device.image), {marker.skin})
                for page, kind in ((page_exploration, EXP), (page_town, TOWN), (page_summon, SUMMON)):
                    button, skins = self.ui._navigation_button(page_main, page, page_main.links[page])
                    self.assertEqual(skins, {marker.skin})
                    original = next(e for e in courtyard_entrances.entries
                                    if e.template.name == f'{kind}_{marker.skin}')
                    self.assertEqual(tuple(button.roi_front), original.roi)
                    self.assertIsNot(button, original.template)
                    for _ in range(10):
                        x, y = button.coord()
                        left, top, w, h = original.roi
                        self.assertTrue(left <= x < left + w and top <= y < top + h)

    def test_marker_motion_blur_dim_overlay_and_wrong_size(self):
        image = self.ui.device.image
        for marker in COURTYARD_SKINS:
            with self.subTest(skin=marker.skin):
                # 用背景均色填充相邻区域，避免合成图的纯黑边框在模糊时侵入模板。
                image[:] = marker.template.mean(axis=(0, 1))
                self.show_skin(marker, 3, -2)
                self.assertEqual(matching_skins(cv2.GaussianBlur(image, (5, 5), 1.2)), {marker.skin})
                self.assertFalse(matching_skins(image // 3))
                self.assertFalse(matching_skins(image[:, :-1]))
                image.fill(0)
                self.show_skin(marker, 30)
                self.assertFalse(matching_skins(image))

    def test_old_entrances_and_expand_alone_never_authorize_navigation(self):
        image = self.ui.device.image
        for skin in {e.skin for e in courtyard_entrances.entries}:
            image.fill(0)
            for e in courtyard_entrances.entries:
                if e.skin == skin:
                    x, y = e.roi[:2]
                    h, w = e.template.image.shape[:2]
                    image[y:y+h, x:x+w] = e.template.image
            expand = self.ui.I_EXPLORATION_EXPAND
            x, y, w, h = expand.roi_front
            image[y:y+h, x:x+w] = expand.image
            for page in (page_exploration, page_town, page_summon):
                with self.subTest(skin=skin, page=page):
                    self.assertIsNone(self.ui._navigation_button(page_main, page, page_main.links[page])[0])
                    self.assertFalse(self.ui._try_courtyard_fallback(page_main, page, self.timer, {}))
            self.ui.device.click.assert_not_called()

    def test_conflicting_markers_and_changed_skin_on_retry(self):
        first, second = COURTYARD_SKINS[:2]
        self.show_skin(first)
        groups = page_main.links[page_exploration]
        button, skins = self.ui._navigation_button(page_main, page_exploration, groups)
        self.show_skin(second)
        self.assertEqual(self.ui._navigation_button(page_main, page_exploration, groups),
                         (None, {first.skin, second.skin}))
        self.ui.device.image.fill(0)
        self.show_skin(second)
        self.assertIsNone(self.ui._navigation_button(page_main, page_exploration, groups, (button.name, skins))[0])

    def test_bottom_menu_matches_only_its_icon_even_on_retry(self):
        with patch('tasks.GameUi.game_ui.matching_skins') as vote:
            for page in (page_guild, page_shikigami_records, page_onmyodo, page_friends, page_mall,
                         page_team, page_nawu, page_collection, page_travel):
                (button,), = page_main.links[page]
                with self.subTest(page=page), patch.object(button, 'match', side_effect=[True, True, False]):
                    match = self.ui._navigation_button
                    self.assertEqual(match(page_main, page, [[button]]), (button, ()))
                    key = (button.name, ())
                    self.assertEqual(match(page_main, page, [[button]], key), (button, ()))
                    self.assertIsNone(match(page_main, page, [[button]], key)[0])
                    self.assertIsNone(match(page_main, page, [[button]], ('other', ()))[0])
            vote.assert_not_called()

    def test_secret_aborts_before_enter_when_navigation_fails(self):
        from tasks.Secret.script_task import ScriptTask
        task = ScriptTask.__new__(ScriptTask)
        task.config = SimpleNamespace(secret=SimpleNamespace(secret_config=Mock(), switch_soul=SimpleNamespace(
            enable=False, enable_switch_by_name=False)))
        task.ui_goto_page = Mock(return_value=False)
        task.ui_transition = Mock()
        with self.assertRaisesRegex(GameStuckError, '秘闻副本导航失败'):
            task.run()
        task.ui_transition.assert_not_called()


class LegacyNavigationTest(unittest.TestCase):
    def setUp(self):
        from tasks.MetaDemon.script_task import ScriptTask
        self.ui = ScriptTask.__new__(ScriptTask)
        self.ui.__dict__['device'] = SimpleNamespace(image=np.zeros((720, 1280, 3), dtype=np.uint8),
                                                    screenshot=Mock(), click=Mock())
        self.ui.ui_page_appear = Mock(return_value=True)
        self.ui.appear = Mock(return_value=False)
        self.ui.ui_wait_until_appear = Mock(return_value=True)
        self.timer = Mock(reached=Mock(return_value=False))
        self.selection = ('1', (100, 100, 20, 30))

    def run_fallback(self, attempts=None):
        return self.ui._try_courtyard_fallback(page_main, page_exploration, self.timer,
                                               {} if attempts is None else attempts)

    def test_two_fresh_frames_click_target_then_verify(self):
        with patch.object(legacy_courtyard_entrances, 'infer', return_value=self.selection), \
                patch('tasks.GameUi.game_ui.sleep') as wait:
            self.assertTrue(self.run_fallback())
        wait.assert_called_once_with(0.35)
        self.assertEqual(self.ui.device.screenshot.call_count, 2)
        self.ui.device.click.assert_called_once()
        x, y = self.ui.device.click.call_args.args
        self.assertTrue(100 <= x < 120 and 100 <= y < 130)
        self.assertEqual(self.ui.device.click.call_args.kwargs, {'control_name': 'Courtyard_' + EXP})
        self.ui.ui_wait_until_appear.assert_called_once_with(page_exploration, timeout=6,
                                                           skip_first_screenshot=False)

    def test_random_click_uses_original_large_target_area(self):
        for skin, roi in (('14', (464, 160, 324, 75)), ('14', (654, 303, 382, 86))):
            with self.subTest(skin=skin):
                points = set()
                for _ in range(20):
                    with patch.object(legacy_courtyard_entrances, 'infer', return_value=(skin, roi)), \
                            patch('tasks.GameUi.game_ui.sleep'):
                        destination = page_town if roi[0] == 654 else page_exploration
                        self.assertTrue(self.ui._try_courtyard_fallback(
                            page_main, destination, self.timer, {}))
                    x, y = self.ui.device.click.call_args.args
                    self.assertTrue(roi[0] <= x < roi[0] + roi[2])
                    self.assertTrue(roi[1] <= y < roi[1] + roi[3])
                    points.add((x, y))
                self.assertGreater(len(points), 1)

    def test_changed_skin_page_or_popup_prevents_click(self):
        for case in ('skin', 'page', 'popup'):
            with self.subTest(case=case):
                self.setUp()
                if case == 'page':
                    self.ui.ui_page_appear.side_effect = [True, False]
                if case == 'popup':
                    self.ui.appear.return_value = True
                with patch.object(legacy_courtyard_entrances, 'infer', side_effect=[self.selection, None]), \
                        patch('tasks.GameUi.game_ui.sleep'):
                    self.assertFalse(self.run_fallback())
                self.ui.device.click.assert_not_called()

    def test_failure_keeps_state_and_three_attempt_budget(self):
        self.ui.ui_current = page_main
        self.ui.ui_wait_until_appear.return_value = False
        attempts = {}
        with patch.object(legacy_courtyard_entrances, 'infer', return_value=self.selection), \
                patch('tasks.GameUi.game_ui.sleep'):
            for _ in range(4):
                self.assertFalse(self.run_fallback(attempts))
        self.assertEqual(self.ui.device.click.call_count, 3)
        self.assertEqual(attempts[EXP], 3)
        self.assertIs(self.ui.ui_current, page_main)

    def test_other_pages_and_timeout_never_click(self):
        self.assertFalse(self.ui._try_courtyard_fallback(page_town, page_exploration, self.timer, {}))
        self.timer.reached.return_value = True
        self.assertFalse(self.run_fallback())
        self.ui.device.click.assert_not_called()

    def test_timeout_after_confirmation_prevents_click(self):
        self.timer.reached.side_effect = [False, False, True]
        with patch.object(legacy_courtyard_entrances, 'infer', return_value=self.selection), \
                patch('tasks.GameUi.game_ui.sleep'):
            self.assertFalse(self.run_fallback())
        self.ui.device.click.assert_not_called()

    def test_path_uses_fallback_only_after_all_direct_actions_fail(self):
        self.ui.ui_current = page_main
        self.ui.run_additional = Mock()
        self.ui.appear_then_operate = Mock(return_value=False)
        self.ui._try_courtyard_fallback = Mock(return_value=True)
        self.assertTrue(self.ui._execute_path([page_main, page_exploration], self.timer, {}))
        self.assertIs(self.ui.ui_current, page_exploration)
        self.assertEqual(self.ui.appear_then_operate.call_count, len(page_main.links[page_exploration]))
        self.ui.ui_current = page_main
        self.ui.appear_then_operate.return_value = True
        self.ui._try_courtyard_fallback.reset_mock()
        self.assertTrue(self.ui._execute_path([page_main, page_exploration], self.timer, {}))
        self.ui._try_courtyard_fallback.assert_not_called()

    def test_path_does_not_report_arrival_on_failed_fallback(self):
        self.ui.ui_current = page_main
        self.ui.run_additional = Mock()
        self.ui.appear_then_operate = Mock(return_value=False)
        self.ui._try_courtyard_fallback = Mock(return_value=False)
        self.assertFalse(self.ui._execute_path([page_main, page_exploration], self.timer, {}))
        self.assertIs(self.ui.ui_current, page_main)


if __name__ == '__main__':
    unittest.main()
