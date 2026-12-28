"""大神签到游戏内部分的离线回放，不连接设备。"""
import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from module.exception import GameStuckError
from tasks.DailyTrifles import big_god_welfare as welfare
from tasks.DailyTrifles.assets import DailyTriflesAssets as A
from tasks.DailyTrifles.script_task import ScriptTask
from tasks.GameUi.courtyard import COURTYARD_SKINS, panel_button
from tasks.GameUi.page import courtyard_entrances, page_main


def frame(*rules):
    image = np.zeros((720, 1280, 3), dtype=np.uint8)
    for rule in rules:
        paste(image, rule)
    return image


def paste(image, rule, x=None, y=None):
    h, w = rule.image.shape[:2]
    x = rule.roi_front[0] if x is None else x
    y = rule.roi_front[1] if y is None else y
    image[y:y + h, x:x + w] = rule.image


def courtyard(*skins):
    image = frame()
    for marker in COURTYARD_SKINS:
        if marker.skin in skins:
            h, w = marker.template.shape[:2]
            image[marker.y:marker.y+h, marker.x:marker.x+w] = marker.template
    return image


def tabs(selected, banner=False):
    image = frame(A.I_YAO_CLOSE)
    for name, on, off in welfare._TABS:
        paste(image, on if selected == name else off)
    if banner:
        paste(image, A.I_YAO_WELFARE)
    return image


def center(*buttons, daily=True):
    image = frame(A.I_BIG_GOD_CENTER, A.I_BIG_GOD_CENTER_CLOSE)
    if daily:
        paste(image, A.I_BIG_GOD_DAILY)
    for y in (297, 399, 502):
        paste(image, A.I_BIG_GOD_WEEKLY, y=y)
    for x, y in buttons:
        paste(image, A.I_BIG_GOD_CLAIM, x, y)
    return image


class BigGodWelfareTest(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.actions = []
        self.task = ScriptTask.__new__(ScriptTask)
        self.task.ui_goto_page = Mock(return_value=True)
        self.task.ui_page_appear = Mock(side_effect=lambda page: self.task.device.image is self.home)
        self.task.appear = Mock(return_value=False)
        self.task.device = SimpleNamespace(click=self.click, swipe=self.swipe)
        self.task.screenshot = self.screenshot
        self.home = courtyard('16')
        self.flow = welfare.BigGodWelfare(self.task)
        self.flow.deadline = 90
        self.reward = frame()
        paste(self.reward, self.flow.reward, 537, 249)
        clock = patch.object(welfare, 'time', monotonic=lambda: self.now, sleep=self.advance)
        clock.start()
        self.addCleanup(clock.stop)

    def advance(self, duration):
        self.now += duration

    def screenshot(self):
        self.advance(0.24)
        current = self.scenes[min(len(self.actions), len(self.scenes) - 1)]
        if isinstance(current, list):
            current = current.pop(0) if len(current) > 1 else current[0]
        self.task.device.image = current
        return current

    def click(self, x, y, control_name):
        self.actions.append((control_name, x, y))

    def swipe(self, p1, p2, control_name, **kwargs):
        for x, y in (p1, p2):
            self.assertTrue(265 <= x < 1024 and 171 <= y < 572)
        self.assertGreater(p1[1], p2[1])
        self.actions.append((control_name, *p1))

    def assert_click(self, index, rule, roi=None):
        name, x, y = self.actions[index]
        self.assertEqual(name, rule.name)
        left, top, width, height = roi or rule.roi_front
        self.assertTrue(left <= x < left + width and top <= y < top + height)

    def test_assets_match_definitions_and_exclude_annotation(self):
        root = Path('tasks/DailyTrifles/yao')
        for item in json.loads((root / 'image.json').read_text(encoding='utf-8')):
            rule = getattr(A, 'I_' + item['itemName'].upper())
            with self.subTest(asset=rule.name):
                self.assertEqual(Path(rule.file), root / item['imageName'])
                self.assertEqual(rule.roi_back, tuple(map(int, item['roiBack'].split(','))))
                self.assertEqual(rule.threshold, item['threshold'])
                x, y, w, h = map(int, item['roiFront'].split(','))
                self.assertEqual(rule.roi_front, [x, y, w, h])
                self.assertEqual(rule.image.shape, (h, w, 3))
                self.assertFalse(np.any(np.all(rule.image == (250, 81, 81), axis=2)))

    def test_tab_brightness_red_dots_conflicts_and_overlays(self):
        for selected in ('日常', '活动', '通知'):
            image = tabs(selected)
            for y in (156, 309, 464):
                image[y - 9:y + 9, 1126:1144] = (255, 0, 0)
            self.assertEqual(welfare._tabs(image)[0], selected)
            self.assertIsNone(welfare._tabs(image // 3))
        self.assertIsNone(welfare._tabs(tabs(None)))
        image = tabs('活动')
        paste(image, A.I_YAO_NOTICE_SELECTED)
        self.assertIsNone(welfare._tabs(image))

    def test_daily_then_second_row_weekly_after_3_5_or_7_days(self):
        first, second = (646, 207), (646, 309)
        both = center(first, second)
        weekly = center(second)
        notice = tabs('通知', banner=True)
        # 领奖后先停留在弹窗，再短暂露出尚未刷新的旧列表。
        self.scenes = [self.home, tabs('日常'), tabs('通知'), notice, both,
                       [both, self.reward], [self.reward, both, both, weekly],
                       self.reward, [self.reward, weekly, center()], notice, self.home]
        self.flow.run()
        self.task.ui_goto_page.assert_called_once_with(page_main, skip_first_screenshot=False)
        self.assertEqual(len(self.actions), 10)
        self.assert_click(0, panel_button(courtyard('16'), 'yao'))
        self.assert_click(1, A.I_YAO_NOTICE_UNSELECTED)
        self.assertEqual(self.actions[2][0], A.S_YAO_NOTICES.name)
        self.assert_click(3, A.I_YAO_WELFARE)
        self.assert_click(4, A.I_BIG_GOD_CLAIM)
        self.assert_click(5, A.C_BIG_GOD_REWARD_DISMISS)
        self.assert_click(6, A.I_BIG_GOD_CLAIM, (*second, 109, 53))
        self.assert_click(7, A.C_BIG_GOD_REWARD_DISMISS)
        self.assert_click(8, A.I_BIG_GOD_CENTER_CLOSE)
        self.assert_click(9, A.I_YAO_CLOSE)
        self.assertIs(self.task.ui_current, page_main)

    def test_only_daily_with_notice_already_selected_and_card_at_new_location(self):
        notice = tabs('通知')
        paste(notice, A.I_YAO_WELFARE, 667, 218)
        self.scenes = [self.home, notice, center((646, 207)), self.reward, center(), notice, self.home]
        self.flow.run()
        self.assertEqual(len(self.actions), 6)
        self.assert_click(1, A.I_YAO_WELFARE, (667, 218, 341, 137))
        self.assert_click(2, A.I_BIG_GOD_CLAIM)
        self.assert_click(3, A.C_BIG_GOD_REWARD_DISMISS)

    def test_weekly_without_daily_and_unavailable_rows(self):
        weekly = center((646, 309), daily=False)
        self.assertEqual(len(welfare._matches(weekly, A.I_BIG_GOD_WEEKLY)), 3)
        self.scenes = [weekly, self.reward, center(daily=False)]
        self.flow._claim_all()
        self.assertEqual(len(self.actions), 3)
        self.assert_click(0, A.I_BIG_GOD_CLAIM, (646, 309, 109, 53))
        self.assert_click(1, A.C_BIG_GOD_REWARD_DISMISS)
        self.assert_click(2, A.I_BIG_GOD_CENTER_CLOSE)

    def test_second_column_is_relocated_after_dismissal(self):
        first, right = (646, 207), (865, 207)
        self.scenes = [center(first, right), self.reward, center((857, 207)), self.reward, center()]
        self.flow._claim_all()
        self.assertEqual(len(self.actions), 5)
        self.assert_click(0, A.I_BIG_GOD_CLAIM)
        self.assert_click(2, A.I_BIG_GOD_CLAIM, (857, 207, 109, 53))
        self.assert_click(4, A.I_BIG_GOD_CENTER_CLOSE)

    def test_weekly_row_can_move_up_after_daily_claim(self):
        first = (646, 207)
        self.scenes = [center(first, (646, 309)), self.reward, center(first, daily=False),
                       self.reward, center(daily=False)]
        self.flow._claim_all()
        self.assertEqual(len(self.actions), 5)
        self.assert_click(2, A.I_BIG_GOD_CLAIM)

    def test_background_uses_original_roi_and_does_not_change_shared_navigation(self):
        self.home = courtyard('15')
        notice = tabs('通知', banner=True)
        self.scenes = [self.home, tabs('活动'), notice, center(), notice, self.home]
        self.flow.run()
        self.assertEqual(len(self.actions), 5)
        name, x, y = self.actions[0]
        self.assertEqual(name, 'C_COURTYARD_YAO_15')
        self.assertTrue(88 <= x < 108 and 397 <= y < 454)
        self.assert_click(1, A.I_YAO_NOTICE_UNSELECTED)
        self.assertFalse(any(e.kind == 'C_COURTYARD_YAO' for e in courtyard_entrances.entries))

    def test_six_backgrounds_without_any_entrance_icons(self):
        for marker in COURTYARD_SKINS:
            rule = panel_button(courtyard(marker.skin), 'yao')
            for width in (1280, 1276):
                with self.subTest(skin=marker.name, width=width):
                    self.actions.clear()
                    self.home = courtyard(marker.skin)[:, :width]
                    self.scenes = [self.home, tabs('通知')]
                    with patch.object(welfare, '_matches', wraps=welfare._matches) as matches:
                        self.assertEqual(self.flow._open_yao()[0], '通知')
                        self.assertFalse(any('MAIN_GOTO' in call.args[1].name for call in matches.call_args_list))
                    self.assertEqual(len(self.actions), 1)
                    self.assert_click(0, rule)

    def test_old_icons_cannot_authorize_or_override_skin(self):
        self.home = frame(A.I_MAIN_GOTO_SUMMON_15,
                          A.I_MAIN_GOTO_TOWN_15, A.I_MAIN_GOTO_EXPLORATION_15)
        self.task.device.image = self.home
        self.assertIsNone(self.flow._entrance(self.home))
        self.home = courtyard('15')
        self.home[409:449, 70:96] = 255
        self.task.device.image = self.home
        self.assertEqual(self.flow._entrance(self.home), ('C_COURTYARD_YAO_15', (88, 397, 20, 57)))

    def test_skin_change_restarts_stability_and_cannot_redirect_retry(self):
        self.task.ui_page_appear.side_effect = None
        self.task.ui_page_appear.return_value = True
        other = courtyard('13')
        self.scenes = [[self.home, other, other], self.home]
        with self.assertRaisesRegex(GameStuckError, '原庭院曜入口'):
            self.flow._open_yao()
        self.assertEqual(len(self.actions), 1)
        self.assert_click(0, panel_button(other, 'yao'))

    def test_ambiguous_or_blocked_entrance_never_clicked(self):
        self.home = courtyard('15', '16')
        self.task.device.image = self.home
        self.assertIsNone(self.flow._entrance(self.home))
        self.home = courtyard('16')
        self.task.appear.return_value = True
        self.scenes = [self.home]
        with self.assertRaisesRegex(GameStuckError, '庭院曜入口'):
            self.flow.run()
        self.assertEqual(self.actions, [])

    def test_failed_navigation_and_lost_notice_do_not_swipe(self):
        self.task.ui_goto_page.return_value = False
        with self.assertRaisesRegex(GameStuckError, '返回庭院'):
            self.flow.run()
        self.assertEqual(self.actions, [])
        self.task.ui_goto_page.return_value = True
        self.scenes = [self.home, tabs('日常'), tabs('活动', banner=True)]
        with self.assertRaisesRegex(GameStuckError, '通知页'):
            self.flow.run()
        self.assertEqual(len(self.actions), 2)

    def test_missing_entrance_and_missing_banner_are_bounded(self):
        self.scenes = [self.home]
        with self.assertRaisesRegex(GameStuckError, '曜三次'):
            self.flow.run()
        self.assertEqual(len(self.actions), 3)
        self.actions.clear()
        self.scenes = [tabs('通知')]
        with self.assertRaisesRegex(GameStuckError, '福利中心入口'):
            self.flow._open_center(welfare._tabs(self.scenes[0]))
        self.assertEqual([name for name, *_ in self.actions], [A.S_YAO_NOTICES.name] * 6)

    def test_waits_for_list_and_late_weekly_button_before_closing(self):
        loading = frame(A.I_BIG_GOD_CENTER, A.I_BIG_GOD_CENTER_CLOSE)
        ready = center((646, 309))
        self.scenes = [[loading, loading, center(), center(), ready], self.reward, center()]
        self.flow._claim_all()
        self.assertEqual(len(self.actions), 3)
        self.assert_click(0, A.I_BIG_GOD_CLAIM, (646, 309, 109, 53))

    def test_darkened_center_cannot_authorize_clicks(self):
        image = center((646, 207))
        self.assertIsNone(self.flow._center(image // 4))
        paste(image, self.flow.reward, 537, 249)
        self.assertIsNone(self.flow._center(image))

    def test_no_popup_no_second_submission_or_close(self):
        self.scenes = [center((646, 207))]
        with self.assertRaisesRegex(GameStuckError, '获得奖励'):
            self.flow._claim_all()
        self.assertEqual(len(self.actions), 1)

    def test_popup_or_stale_list_never_clicked_twice(self):
        same = center((646, 207))
        for stuck in (self.reward, same):
            self.actions.clear()
            self.scenes = [same, self.reward, stuck]
            with self.assertRaisesRegex(GameStuckError, '列表刷新'):
                self.flow._claim_all()
            self.assertEqual(len(self.actions), 2)
            self.assert_click(1, A.C_BIG_GOD_REWARD_DISMISS)

    def test_skin_15_refresh_at_7_24_seconds_leaves_time_for_fresh_frames(self):
        self.home = courtyard('15')
        self.scenes = [[frame(), self.home], tabs('日常')]

        def recover(task, timeout):
            self.assertEqual(timeout, 15)
            self.now = 7.24
            return True

        with patch.object(welfare, 'refresh_unknown_courtyard', recover):
            self.assertEqual(self.flow._open_yao()[0], '日常')
        self.assertEqual(len(self.actions), 1)
        self.assert_click(0, panel_button(self.home, 'yao'))

    def test_refresh_after_closing_yao_can_outlast_local_wait(self):
        self.scenes = [tabs('通知'), [frame(), self.home]]
        with patch.object(welfare, 'refresh_unknown_courtyard',
                          side_effect=lambda *_: self.advance(12) or True):
            self.flow._return_to_main()
        self.assertIs(self.task.ui_current, page_main)
        self.assertEqual(len(self.actions), 1)

    def test_refresh_cannot_renew_twice_or_exceed_welfare_deadline(self):
        self.scenes = [frame()]
        with patch.object(welfare, 'refresh_unknown_courtyard', return_value=True) as refresh:
            with self.assertRaisesRegex(GameStuckError, '庭院曜入口'):
                self.flow._open_yao()
            refresh.assert_called_once()
        self.now = 89.2
        self.scenes = [[frame(), self.home]]
        with patch.object(welfare, 'refresh_unknown_courtyard', return_value=True) as refresh:
            with self.assertRaisesRegex(GameStuckError, '庭院曜入口'):
                self.flow._open_yao()
            self.assertAlmostEqual(refresh.call_args.args[1], .56)
        self.assertFalse(self.actions)

    def test_close_requires_both_page_transitions(self):
        self.scenes = [center()]
        with self.assertRaisesRegex(GameStuckError, '返回通知页'):
            self.flow._return_to_main()
        self.assertEqual(self.actions, [])
        self.scenes = [tabs('通知')]
        with self.assertRaisesRegex(GameStuckError, '返回庭院'):
            self.flow._return_to_main()
        self.assertEqual(len(self.actions), 1)
        self.assertIsNone(self.task.ui_current)
