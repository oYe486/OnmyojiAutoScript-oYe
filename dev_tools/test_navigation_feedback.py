"""回放公共导航的遮挡、漏点、按钮更换和慢响应，使用实际入口素材。"""
from copy import copy, deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

from tasks.GameUi.game_ui import GameUi
from tasks.GameUi.courtyard import COURTYARD_SKINS
from tasks.GameUi.page import page_kirin, page_town
from tasks.GameUi.page import page_exploration, page_guild, page_main, page_shikigami_records, page_soul_zones
from tasks.Restart.assets import RestartAssets
from tasks.KekkaiUtilize.script_task import ScriptTask as Kekkai
from tasks.MetaDemon.script_task import ScriptTask as MetaDemon
from tasks.DemonEncounter.script_task import ScriptTask as DemonEncounter


class NavigationFeedbackTest(unittest.TestCase):
    def setUp(self):
        self.now = 100
        self.calls = []
        self.ui = ui = GameUi.__new__(GameUi)
        ui.config = SimpleNamespace()
        ui.interval_timer = {}
        self.source, self.target = copy(page_main), copy(page_guild)
        self.source.additional = self.target.additional = None
        self.source.check_button = deepcopy(ui.I_PAGE_MAIN_RELAX)
        self.target.check_button = deepcopy(ui.I_CHECK_GUILD)
        self.button = deepcopy(ui.I_MAIN_GOTO_GUILD)
        self.other = deepcopy(ui.I_MAIN_GOTO_TEAM)
        self.source.links = {self.target: [[self.button], [self.other]]}
        ui.ui_current = self.source
        ui.device = SimpleNamespace(click=self.tap)
        ui.screenshot = self.screenshot
        ui.try_close_unknown_page = Mock(side_effect=AssertionError('不得从外层续点'))
        ui.build_reverse_path_dict = Mock(return_value={self.source: [self.source, self.target]})
        self.frames = {
            'origin': self.image(self.source.check_button, self.button),
            'alternate': self.image(self.source.check_button, self.other),
            'popup': self.image(self.source.check_button, self.button, ui.I_UI_SURE),
            'unknown': self.image(self.button),
            'arrived': self.image(self.target.check_button),
        }
        self.pages = ['origin']
        self.after = []
        for p in (patch('tasks.GameUi.game_ui.monotonic', side_effect=lambda: self.now),
                  patch('module.base.timer.time', SimpleNamespace(time=lambda: self.now))):
            p.start()
            self.addCleanup(p.stop)

    @staticmethod
    def image(*items):
        # 蒙版匹配在全黑背景可能出现零分母，保留低幅度的背景纹理。
        frame = np.random.default_rng(1).integers(25, 70, (720, 1280, 3), dtype=np.uint8)
        for item in items:
            x, y = item.roi_front[:2]
            h, w = item.image.shape[:2]
            frame[y:y + h, x:x + w] = item.image
        return frame

    def screenshot(self):
        self.now += .25
        self.assertLess(self.now, 120)
        self.ui.device.image = self.frames[self.pages[0]]
        if len(self.pages) > 1:
            self.pages.pop(0)
        return self.ui.device.image

    def tap(self, x, y, control_name):
        self.calls.append((control_name, self.now))
        if self.after:
            self.pages = self.after.pop(0)

    def kirin_return(self, frames, *following, success=True):
        ui = self.ui
        route = [page_kirin, page_town, page_main]
        ui.build_reverse_path_dict.return_value = {page_kirin: route}
        ui.ui_current = page_kirin
        self.frames.update(
            kirin=self.image(ui.I_CHECK_KIRIN, ui.I_BACK_YELLOW),
            guild=self.image(ui.I_CHECK_GUILD, ui.I_BACK_YELLOW),
            covered=self.image(ui.I_CHECK_GUILD, ui.I_BACK_YELLOW, ui.I_UI_REWARD),
            town=self.image(ui.I_CHECK_TOWN, ui.I_TOWN_GOTO_MAIN),
            town_reward=self.image(ui.I_CHECK_TOWN, ui.I_TOWN_GOTO_MAIN, ui.I_UI_REWARD),
            guild_town=self.image(ui.I_CHECK_GUILD, ui.I_CHECK_TOWN, ui.I_TOWN_GOTO_MAIN),
            main=self.courtyard_frame('13'),
        )
        self.pages = ['kirin']
        self.after = [frames, *following, ['main']]
        self.assertEqual(ui.ui_goto(page_main, timeout=8), success)
        if success:
            self.assertIs(ui.ui_current, page_main)
        self.assertEqual(route, [page_kirin, page_town, page_main])
        return [name for name, _ in self.calls]

    def test_kirin_returns_via_guild_after_reward(self):
        self.assertEqual(self.kirin_return(['covered'] * 4 + ['guild']), ['I_BACK_YELLOW'] * 2)

    def test_kirin_transient_guild_does_not_replace_town(self):
        self.assertEqual(self.kirin_return(['guild', 'town']), ['I_BACK_YELLOW', 'I_TOWN_GOTO_MAIN'])

    def test_kirin_guild_returns_to_town_before_courtyard(self):
        self.assertEqual(self.kirin_return(['guild'], ['town']),
                         ['I_BACK_YELLOW', 'I_BACK_YELLOW', 'I_TOWN_GOTO_MAIN'])

    def test_kirin_guild_requires_uncovered_town_without_guild_marker(self):
        frames = ['guild_town'] * 3 + ['town', 'town_reward', 'town', 'main']
        self.assertEqual(self.kirin_return(['guild'], frames), ['I_BACK_YELLOW'] * 2)

    def test_kirin_guild_town_still_requires_courtyard_confirmation(self):
        self.assertEqual(self.kirin_return(['guild'], ['town'], ['unknown'], success=False),
                         ['I_BACK_YELLOW', 'I_BACK_YELLOW', 'I_TOWN_GOTO_MAIN'])
        self.assertIs(self.ui.ui_current, page_town)
        self.assertEqual(self.now, 108)

    def test_missing_entrance_logs_retries_once_until_next_summary(self):
        self.frames['missing'] = self.image(self.source.check_button)
        self.pages = ['missing'] * 18 + ['origin']
        self.after = [['arrived']]
        with patch('tasks.GameUi.game_ui.logger') as log:
            self.assertTrue(self.ui.ui_goto(self.target))
            self.assertEqual(len(self.calls), 1)
            attrs = [call.args for call in log.attr.call_args_list]
            for name in ('路径', '页面切换'):
                self.assertEqual(sum(key == name for key, _ in attrs), 1)
            retries = [value for key, value in attrs if key == '导航重试']
            self.assertEqual(len(retries), 2)
            for count, line in zip((1, 5), retries):
                self.assertIn(f'第 {count} 次，上一轮入口未匹配', line)
            self.assertIn('导航重试 6 次', log.info.call_args.args[0])
            self.assertIn(f'[{self.now - 100:.1f}s]', log.info.call_args.args[0])

            # 同一实例下一次导航仍需完整输出。
            self.ui.ui_current = self.source
            self.pages = ['origin']
            self.after = [['arrived']]
            log.reset_mock()
            self.assertTrue(self.ui.ui_goto(self.target))
            self.assertEqual([call.args[0] for call in log.attr.call_args_list],
                             ['UI前往页面', '路径', '页面切换'])
            self.assertNotIn('导航重试', log.info.call_args.args[0])

    def test_lost_first_input_and_temporary_popup(self):
        self.after = [['origin', 'popup', 'origin'], ['unknown', 'arrived']]
        self.assertTrue(self.ui.ui_goto(self.target))
        self.assertEqual([k for k, t in self.calls], [self.button.name] * 2)
        self.assertGreaterEqual(self.calls[1][1] - self.calls[0][1], 2.75)
        self.assertIs(self.ui.ui_current, self.target)

    def test_destination_requires_confirmation_and_no_stale_click(self):
        self.after = [['origin', 'arrived', 'unknown', 'arrived']]
        self.assertTrue(self.ui.ui_goto(self.target))
        self.assertEqual(len(self.calls), 1)
        self.assertGreaterEqual(self.now - self.calls[0][1], 1.25)

    def test_return_to_courtyard_handles_its_own_overlay_then_enters_guild(self):
        records = copy(page_shikigami_records)
        back = deepcopy(self.ui.I_BACK_YELLOW)
        records.links = {self.source: [[back]]}
        self.ui.ui_current = records
        self.ui.build_reverse_path_dict.return_value = {records: [records, self.source, self.target]}
        close = deepcopy(RestartAssets.I_LOGIN_SCROOLL_CLOSE)
        self.source.additional = [close]
        self.frames['records'] = self.image(records.check_button, back)
        self.frames['scroll'] = self.image(self.source.check_button, self.button, close)
        self.pages = ['records']
        self.after = [['scroll'], ['origin'], ['arrived']]
        self.assertTrue(self.ui.ui_goto(self.target))
        self.assertEqual([k for k, t in self.calls], [back.name, close.name, self.button.name])
        self.assertIs(self.ui.ui_current, self.target)

    def courtyard_frame(self, skin, *overlays):
        frame = self.image(self.source.check_button, *overlays)
        marker = next(s for s in COURTYARD_SKINS if s.skin == skin)
        h, w = marker.template.shape[:2]
        frame[marker.y:marker.y+h, marker.x:marker.x+w] = marker.template
        return frame

    def test_courtyard_waits_for_same_skin_after_popup_and_wont_retry_on_another_skin(self):
        self.source.links = {page_exploration: page_main.links[page_exploration]}
        self.ui.build_reverse_path_dict.return_value = {self.source: [self.source, page_exploration]}
        self.frames.update(first=self.courtyard_frame('16'), second=self.courtyard_frame('13'),
                           reward=self.courtyard_frame('13', self.ui.I_UI_REWARD))
        self.pages = ['first', 'second', 'reward', 'second']
        self.after = [['first']]
        self.assertFalse(self.ui.ui_goto(page_exploration, timeout=5))
        self.assertEqual(self.calls, [('I_MAIN_GOTO_EXPLORATION_13', 101.5)])
        self.assertIs(self.ui.ui_current, self.source)

    def test_courtyard_unknown_skin_cannot_use_old_icon_or_expand(self):
        self.source.links = {page_exploration: page_main.links[page_exploration]}
        self.ui.build_reverse_path_dict.return_value = {self.source: [self.source, page_exploration]}
        self.frames['origin'] = self.image(self.source.check_button, self.ui.I_MAIN_GOTO_EXPLORATION,
                                           self.ui.I_EXPLORATION_EXPAND)
        self.assertFalse(self.ui.ui_goto(page_exploration, timeout=3))
        self.assertFalse(self.calls)

    def test_courtyard_retries_an_unchanged_skin_at_most_three_times(self):
        self.source.links = {page_town: page_main.links[page_town]}
        self.ui.build_reverse_path_dict.return_value = {self.source: [self.source, page_town]}
        self.frames['origin'] = self.courtyard_frame('15')
        self.assertFalse(self.ui.ui_goto(page_town, timeout=8))
        self.assertEqual([name for name, _ in self.calls], ['I_MAIN_GOTO_TOWN_15'] * 3)
        for previous, current in zip(self.calls, self.calls[1:]):
            self.assertGreaterEqual(current[1] - previous[1], 2)

    def test_exploration_marker_is_not_cropped_on_the_way_to_soul_zones(self):
        exploration = copy(page_exploration)
        zones = copy(page_soul_zones)
        exploration.check_button = deepcopy(self.ui.I_CHECK_EXPLORATION)
        zones.check_button = deepcopy(self.ui.I_CHECK_SOUL_ZONES)
        entrance = deepcopy(self.ui.I_MAIN_GOTO_EXPLORATION)
        soul = deepcopy(self.ui.I_EXPLORATION_GOTO_SOUL_ZONE)
        self.source.links = {exploration: [[entrance]]}
        exploration.links = {zones: [[soul]]}
        self.ui.build_reverse_path_dict.return_value = {self.source: [self.source, exploration, zones]}
        self.frames['origin'] = self.courtyard_frame('13')
        self.frames['zones'] = self.image(zones.check_button)
        # page_img.json 与 image_exploration.json 中分别记录了这两个位置。
        for xy in ((1146, 175), (1152, 148)):
            with self.subTest(xy=xy):
                self.ui.ui_current = self.source
                self.ui.interval_timer.clear()
                self.calls.clear()
                exploration.check_button.roi_front[:2] = xy
                self.frames['exploration'] = self.image(exploration.check_button, soul)
                self.pages = ['origin']
                self.after = [['exploration'], ['zones']]
                self.assertTrue(self.ui.ui_goto(zones))
                self.assertEqual([k for k, t in self.calls], ['I_MAIN_GOTO_EXPLORATION_13', soul.name])
                self.assertIs(self.ui.ui_current, zones)

    def test_store_sign_recognizes_shifted_mall_title_before_tapping_gift_room(self):
        from tasks.DailyTrifles.page import page_mall, page_store_sign

        mall, sign = copy(page_mall), copy(page_store_sign)
        mall.check_button = deepcopy(page_mall.check_button)
        sign.check_button = deepcopy(page_store_sign.check_button)
        mall.links = {sign: deepcopy(page_mall.links[page_store_sign])}
        gift = mall.links[sign][0][0]
        title = deepcopy(self.ui.I_CHECK_MALL_2)
        entrance = deepcopy(self.ui.I_MAIN_GOTO_MALL)
        self.source.links = {mall: [[entrance]]}
        self.ui.build_reverse_path_dict.return_value = {self.source: [self.source, mall, sign]}
        self.frames['origin'] = self.image(self.source.check_button, entrance)
        self.frames['sign'] = self.image(sign.check_button)
        for xy in ((160, 30), (170, 31)):
            with self.subTest(xy=xy):
                title.roi_front[:2] = xy
                self.frames['mall'] = self.image(title, gift)
                self.ui.ui_current = self.source
                self.ui.interval_timer.clear()
                self.calls.clear()
                self.pages = ['origin']
                self.after = [['mall'], ['sign']]
                self.assertTrue(self.ui.ui_goto(sign))
                self.assertEqual([key for key, _ in self.calls], [entrance.name, gift.name])

    def test_three_click_limit_survives_outer_loop(self):
        self.assertFalse(self.ui.ui_goto(self.target))
        self.assertEqual(len(self.calls), 3)
        self.assertEqual(self.now, 115)
        self.assertIs(self.ui.ui_current, self.source)

    def test_different_button_unknown_and_popup_never_get_retry(self):
        for after in ('alternate', 'popup', 'unknown'):
            with self.subTest(after=after):
                self.now = 100
                self.calls.clear()
                self.pages = ['origin']
                self.ui.interval_timer.clear()
                self.after = [[after]]
                self.assertFalse(self.ui.ui_goto(self.target, timeout=4))
                self.assertEqual(len(self.calls), 1)
                self.assertEqual(self.now, 104)
                self.assertIs(self.ui.ui_current, self.source)

    def test_no_action_when_source_page_not_confirmed(self):
        self.pages = ['unknown', 'popup', 'arrived']
        self.assertTrue(self.ui.ui_goto(self.target))
        self.assertFalse(self.calls)

    def test_reward_overlay_prevents_navigation_and_resets_retry(self):
        self.frames['reward'] = self.image(self.source.check_button, self.button, self.ui.I_UI_REWARD)
        self.pages = ['reward'] * 4 + ['origin']
        self.after = [['origin'] * 7 + ['reward', 'origin'], ['arrived']]
        self.assertTrue(self.ui.ui_goto(self.target))
        self.assertEqual(len(self.calls), 2)
        self.assertGreaterEqual(self.calls[0][1], 101.75)
        self.assertGreaterEqual(self.calls[1][1] - self.calls[0][1], 4.25)

    def test_additional_cannot_click_after_timeout_or_after_leaving_source_page(self):
        close = deepcopy(RestartAssets.I_LOGIN_SCROOLL_CLOSE)
        self.source.additional = [close]
        self.frames['stale'] = self.image(close)
        self.frames['covered'] = self.image(self.source.check_button, close)
        self.pages = ['stale']
        self.ui.run_additional(self.source, interval=.6, skip_first_screenshot=False)
        self.assertFalse(self.calls)
        self.pages = ['covered']
        self.assertFalse(self.ui.ui_goto(self.target, timeout=.2))
        self.assertFalse(self.calls)

    def test_additional_buttons_share_frames(self):
        self.source.additional = [self.ui.I_BACK_RED, self.ui.I_CANCEL]
        self.ui.run_additional(self.source, interval=.6, skip_first_screenshot=False)
        self.assertEqual(self.now, 100.75)
        self.assertFalse(self.calls)

    def test_courtyard_overlay_protects_additional_actions_and_fixed_fallback(self):
        close = deepcopy(RestartAssets.I_LOGIN_SCROOLL_CLOSE)
        self.source.additional = [close]
        self.frames['covered'] = self.image(self.source.check_button, self.ui.I_UI_REWARD, close)
        self.pages = ['covered']
        self.ui.run_additional(self.source, interval=.6, skip_first_screenshot=False)
        self.assertFalse(self.calls)
        self.ui.device.image = self.image(self.source.check_button, self.ui.I_UI_REWARD)
        self.assertTrue(self.ui._courtyard_obstructed())

    def test_isolated_activity_keeps_its_own_soul_clicks_on_a_shared_device(self):
        from module.base.click_policy import keep_original_clicks
        from tasks.Component.SwitchSoul import legacy
        task = MetaDemon.__new__(MetaDemon)
        task.device = self.ui.device
        self.assertTrue(keep_original_clicks(task))
        for name, args in (('click_preset', ()), ('switch_soul_one', (1, 2)),
                           ('switch_soul_by_name', ('A', 'B')), ('exit_shikigami_records', ())):
            with self.subTest(operation=name), patch.object(legacy, name) as original:
                getattr(task, name)(*args)
                original.assert_called_once_with(task, *args)
        self.assertFalse(keep_original_clicks(self.ui))
        self.assertTrue(self.ui._ordinary_navigation())
        self.assertFalse(self.calls)

    def test_task_specific_handlers_remain_in_control(self):
        for cls in (MetaDemon, Kekkai, DemonEncounter):
            self.assertFalse(cls.__new__(cls)._ordinary_navigation())
