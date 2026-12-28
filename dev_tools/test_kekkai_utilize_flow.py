"""使用仓库卡片素材回放好友列表，离线验证完整扫描和回选。"""
import unittest
from contextlib import contextmanager
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock, patch

import cv2
import numpy as np

from module.exception import GameStuckError, TaskEnd
from tasks.KekkaiUtilize.assets import KekkaiUtilizeAssets as Cards
from tasks.KekkaiUtilize.card_recognition import find_cards
from tasks.KekkaiUtilize.config import KekkaiUtilize, SelectFriendList, UtilizeRule
from tasks.KekkaiUtilize.friend_list import card_column_empty, nickname_outline, scrollbar_y
from tasks.KekkaiUtilize.script_task import ScriptTask


FRIENDS = Cards.I_UTILIZE_FRIEND_GROUP
ZONES = Cards.I_UTILIZE_ZONES_GROUP


class FriendList:
    def __init__(self, rule, pages, zones=None, **settings):
        self.local = pages
        self.zones = zones or [[]]
        self.tab = FRIENDS
        self.actions = []
        # 圆钮与名单页码独立，正常翻页和切换页签不会带动它。
        self.knob_y = 192
        self.knob_after_drag = 524
        self.drag_times = []
        self.page_swipe_times = []
        self.deferred_drags = 0
        self.dragged = False
        self.sorted = False
        self.ignore_row_click = False
        self.page = 0
        self.selected = None
        self.reads = []
        self.entered = []
        self.click_record_clear = Mock()
        self.config = SimpleNamespace(
            kekkai_utilize=KekkaiUtilize(utilize_config={'utilize_rule': rule, **settings}),
            script=SimpleNamespace(device=SimpleNamespace(control_method='minitouch')),
        )
        task = self.task = ScriptTask.__new__(ScriptTask)
        task.config = self.config
        task.device = self
        task.interval_timer = {}
        task.screenshot = self.screenshot
        self.swipe_path = Mock(side_effect=self._replay_swipe)
        self.nicknames = {}
        self.name_reads = []
        self.row_clicks = []
        task.O_FRIEND_NAMES = SimpleNamespace(detect_and_ocr=self.names)
        task.O_CARD_NUM = SimpleNamespace(ocr=self.ocr)
        task.save_image = Mock()
        self.screenshot()

    @property
    def pages(self):
        if self.tab == FRIENDS:
            return self.local
        if self.sorted:
            return self.zones
        # 首次切跨区时尚未刷新，这两张满收益卡都不应参与扫描。
        return [[(Cards.I_U_TAIKO_6, '勾玉+76'), (Cards.I_U_FISH_6, '体力+151')], []]

    def screenshot(self):
        image = np.zeros((720, 1280, 3), dtype=np.uint8)
        if self.entered:
            x, y, w, h = Cards.I_U_ADD_1.roi_back
            image[y:y+h, x:x+w] = Cards.I_U_ADD_1.image
            self.image = image
            return image
        x, y, w, h = self.tab.roi_back
        image[y:y+h, x:x+w] = self.tab.image
        cv2.circle(image, (189, self.knob_y), 14, (175, 131, 68), -1)
        # 即使连续多页卡种相同，好友头像和昵称也不同。
        seed = self.page + 100 * (self.tab == ZONES) + 200 * self.sorted
        image[180:590, 220:525] = np.random.default_rng(seed).integers(
            0, 256, (410, 305, 3), dtype=np.uint8)
        image[531:598, 792:970] = Cards.I_U_ENTER_REALM.image
        for row, (card, _) in enumerate(self.pages[self.page]):
            y = 197 + 107 * row
            h, w = card.image.shape[:2]
            image[y:y+h, 543:543+w] = card.image
            if self.selected == (self.page, row):
                marker = getattr(Cards, f'I_SELECT_REALM_ON_{row + 1}')
                x, top, w, h = marker.roi_back
                image[top:top+h, x:x+w] = marker.image
        self.image = image
        return image

    def click(self, x, y, control_name):
        for tab in (FRIENDS, ZONES):
            if control_name == tab.name:
                if tab == FRIENDS and self.tab == ZONES and self.dragged:
                    self.sorted = True
                self.actions.append(tab.name)
                self.tab, self.page, self.selected = tab, 0, None
                return
        if control_name == Cards.I_U_ENTER_REALM.name:
            self.entered.append(self.selected)
            return
        if self.tab == ZONES and not self.sorted:
            raise AssertionError('跨区未刷新就开始点选结界卡')
        if not self.ignore_row_click:
            self.selected = (self.page, round((y - 224) / 107))
            self.row_clicks.append((self.tab, *self.selected))

    def names(self, image):
        self.name_reads.append((self.tab, self.page, len(self.row_clicks)))
        results = []
        for row in range(len(self.pages[self.page])):
            key = self.tab, self.page, row
            name = self.nicknames.get(key, f'好友{self.page}-{row}')
            y = 224 + 107 * row - 165
            box = np.array([[3, y-12], [120, y-12], [120, y+12], [3, y+12]])
            results.append(SimpleNamespace(ocr_text=name, box=box))
        return results

    def ocr(self, image):
        if self.tab == ZONES and not self.sorted:
            raise AssertionError('跨区未刷新就开始识别收益')
        self.reads.append(self.selected)
        page, row = self.selected
        return self.pages[page][row][1]

    def _replay_swipe(self, path, *, control_name):
        if self.swipe_path.call_count > 40:
            raise AssertionError('好友列表翻页未停止')
        x, y, _ = path[0]
        end_x, end_y, _ = path[-1]
        if x < 210:
            if self.tab != ZONES or self.sorted:
                raise AssertionError('仅首次刷新跨区列表时可拖动圆钮')
            if (x - 189) ** 2 + (y - self.knob_y) ** 2 > 14 ** 2:
                raise AssertionError('拖动未从左侧滑块开始')
            if not (abs(end_x - 189) <= 45 and 510 <= end_y <= 567 and end_y > y):
                raise AssertionError('未向下拖动到圆钮底部附近')
            self.actions.append('drag')
            self.drag_times.append(self.now)
            if self.deferred_drags:
                self.deferred_drags -= 1
                return
            self.dragged = True
            self.knob_y = self.knob_after_drag
            self.page = len(self.pages) - 1
            return
        if not (x <= 622 and 210 <= end_x <= 622 and 165 <= y <= 600 and 165 <= end_y <= 600):
            raise AssertionError('翻页手势超出好友列表')
        if abs(y - end_y) < 107:
            raise AssertionError('翻页距离不足一行')
        self.page_swipe_times.append(self.now)
        direction = 1 if y > end_y else -1
        self.page = min(max(self.page + direction, 0), len(self.pages) - 1)

    @contextmanager
    def clock(self):
        self.now = 0

        def advance(seconds):
            self.now += seconds

        with patch('tasks.KekkaiUtilize.script_task.time') as clock:
            clock.monotonic.side_effect = lambda: self.now
            clock.sleep.side_effect = advance
            yield clock

    def select(self):
        with self.clock():
            return self.task._select_optimal_resource_card()


class KekkaiUtilizeFlowTest(unittest.TestCase):
    def test_cross_server_ocr_and_outline_ignore_blue_server_name_only(self):
        friends = FriendList(UtilizeRule.TAIKO, [[]])
        image = friends.image
        image[165:604, 330:527] = (211, 198, 182)
        cv2.putText(image, 'Deer', (335, 229), cv2.FONT_HERSHEY_SIMPLEX, .7, (39, 36, 32), 2)
        cv2.putText(image, 'Zone', (335, 259), cv2.FONT_HERSHEY_SIMPLEX, .6, (171, 63, 23), 2)
        original = image.copy()
        area = (540, 210, 62, 49)

        def detect(frame):
            for text, center in [('Deer', 222), ('Zone', 252)]:
                if frame[center-10:center+10, 330:425].min() < 80:
                    box = np.array([[5, center-175], [85, center-155]])
                    yield SimpleNamespace(ocr_text=text, box=box)

        task = friends.task
        task.O_FRIEND_NAMES.detect_and_ocr = detect
        names = task._friend_names(SelectFriendList.DIFFERENT_SERVER)
        self.assertEqual(names, [(222, 'Deer')])
        self.assertEqual(task._row_name(names, area), 'Deer')
        np.testing.assert_array_equal(image, original)
        task._page_names = None
        self.assertEqual(len(task._friend_names(SelectFriendList.SAME_SERVER)), 2)
        outline = nickname_outline(image, area, cross_server=True)
        self.assertIsNotNone(outline)
        image[240:270, 330:527] = (211, 198, 182)
        np.testing.assert_array_equal(outline, nickname_outline(image, area, cross_server=True))

    def test_one_name_read_per_page_even_with_reward_retry_and_multiple_clicks(self):
        fish = Cards.I_U_FISH_6
        friends = FriendList(UtilizeRule.FISH, [
            [(fish, ''), (fish, '体力+143'), (fish, '体力+134')],
            [(fish, '体力+134'), (fish, '体力+126'), (fish, '体力+151')],
        ])
        friends.nicknames[FRIENDS, 1, 0] = '好友0-2'
        self.assertTrue(friends.select())
        self.assertEqual(friends.name_reads, [(FRIENDS, 0, 0), (FRIENDS, 1, 3)])
        self.assertEqual(friends.reads, [(0, 0), (0, 0), (0, 1), (0, 2), (1, 1), (1, 2)])

    def test_overlapping_rows_are_skipped_but_best_friend_is_rechecked(self):
        fish = Cards.I_U_FISH_6
        friends = FriendList(UtilizeRule.FISH, [
            [(fish, '体力+126'), (fish, '体力+143'), (fish, '体力+134')],
            [(fish, '体力+143'), (fish, '体力+134'), (fish, '体力+126')],
        ])
        friends.nicknames = {(FRIENDS, 1, 0): '好友0-1', (FRIENDS, 1, 1): '好友0-2',
                             (FRIENDS, 1, 2): '好友0-21'}
        self.assertTrue(friends.select())
        self.assertEqual(friends.row_clicks, [
            (FRIENDS, 0, 0), (FRIENDS, 0, 1), (FRIENDS, 0, 2),
            (FRIENDS, 1, 2), (FRIENDS, 0, 1),
        ])
        self.assertEqual(friends.reads, [(0, 0), (0, 1), (0, 2), (1, 2), (0, 1)])

    def test_overlap_is_local_to_tab_and_does_not_hide_changed_card(self):
        fish = Cards.I_U_FISH_6
        friends = FriendList(UtilizeRule.TAIKO, [
            [(fish, '体力+134')], [(Cards.I_U_TAIKO_6, '勾玉+59')],
        ], [[(fish, '体力+143')], [(fish, '体力+143'), (Cards.I_U_TAIKO_6, '勾玉+76')]])
        friends.nicknames = {(tab, page, 0): '小鹿' for tab in (FRIENDS, ZONES) for page in (0, 1)}
        self.assertTrue(friends.select())
        self.assertEqual(friends.row_clicks, [
            (FRIENDS, 0, 0), (FRIENDS, 1, 0), (ZONES, 0, 0), (ZONES, 1, 1),
        ])

    def test_unconfirmed_overlap_is_still_clickable(self):
        fish = Cards.I_U_FISH_6
        for name, reward in (('', '体力+134'), ('小鹿', '')):
            with self.subTest(name=name):
                friends = FriendList(UtilizeRule.FISH, [[(fish, reward)], [(fish, '体力+151')]])
                friends.nicknames = {(FRIENDS, 0, 0): name, (FRIENDS, 1, 0): name}
                self.assertTrue(friends.select())
                self.assertEqual(friends.row_clicks, [(FRIENDS, 0, 0), (FRIENDS, 1, 0)])

    def test_67_filters_remaining_rows_and_cross_server_but_keeps_six_star_taiko(self):
        friends = FriendList(UtilizeRule.TAIKO, [[
            (Cards.I_U_TAIKO_5, '勾玉+67'), (Cards.I_U_FISH_6, '体力+151'),
            (Cards.I_U_TAIKO_5, '勾玉+59'), (Cards.I_U_TAIKO_6, '勾玉+67'),
        ]], [[
            (Cards.I_U_FISH_6, '体力+151'), (Cards.I_U_TAIKO_5, '勾玉+59'),
            (Cards.I_U_TAIKO_6, '勾玉+76'),
        ]])
        self.assertTrue(friends.select())
        self.assertEqual(friends.row_clicks, [(FRIENDS, 0, 0), (FRIENDS, 0, 3), (ZONES, 0, 2)])

    def test_return_follows_full_nickname_after_reorder_without_clicking_other_friends(self):
        friends = FriendList(UtilizeRule.FISH, [[
            (Cards.I_U_FISH_6, '体力+143'), (Cards.I_U_FISH_6, '体力+134'),
        ]])
        friends.nicknames = {(FRIENDS, 0, 0): '小鹿', (FRIENDS, 0, 1): '小鹿丸'}

        def screenshot():
            if friends.sorted and friends.tab == FRIENDS:
                friends.local[0] = [(Cards.I_U_FISH_6, '体力+143')] * 2
                friends.nicknames = {(FRIENDS, 0, 0): '小鹿丸', (FRIENDS, 0, 1): '小鹿'}
            return friends.screenshot()

        friends.task.screenshot = screenshot
        self.assertTrue(friends.select())
        self.assertEqual(friends.reads, [(0, 0), (0, 1), (0, 1)])
        self.assertEqual(friends.name_reads, [(FRIENDS, 0, 0), (FRIENDS, 0, 2)])

    def test_reverse_search_skips_nonmatching_pages_and_checks_only_target(self):
        friends = FriendList(UtilizeRule.FISH, [[]], [
            [(Cards.I_U_FISH_6, '体力+143')], [(Cards.I_U_FISH_6, '体力+134')],
            [(Cards.I_U_FISH_6, '体力+126')],
        ])
        self.assertTrue(friends.select())
        self.assertEqual(friends.reads, [(0, 0), (1, 0), (2, 0), (0, 0)])
        self.assertEqual(friends.name_reads, [
            (ZONES, 0, 0), (ZONES, 1, 1), (ZONES, 2, 2), (ZONES, 1, 3), (ZONES, 0, 3),
        ])

    def test_cross_server_missing_ocr_uses_whole_outline_and_rechecks_reward(self):
        for change in ('same', 'ocr_drift', 'suffix', 'reward', 'after_click'):
            with self.subTest(change=change):
                friends = FriendList(UtilizeRule.FISH, [[]], [[(Cards.I_U_FISH_6, '体力+143')], []])
                friends.nicknames[ZONES, 0, 0] = 'Deer' if change == 'ocr_drift' else ''

                def screenshot():
                    image = friends.screenshot()
                    if friends.tab == ZONES and friends.sorted and friends.page == 0:
                        image[180:290, 330:527] = 190
                        back = friends.swipe_path.call_args.kwargs['control_name'] == 'utilize_reverse'
                        if back and change == 'ocr_drift':
                            friends.nicknames[ZONES, 0, 0] = 'Decr'
                        suffix = (back and change == 'suffix') or (
                            len(friends.row_clicks) == 2 and change == 'after_click')
                        cv2.putText(image, 'Deer' + ('ABC' if suffix else ''), (337, 230),
                                    cv2.FONT_HERSHEY_SIMPLEX, .7, (55, 55, 55), 2)
                        if back and change == 'reward':
                            friends.zones[0][0] = (Cards.I_U_FISH_6, '体力+126')
                    return image

                friends.task.screenshot = screenshot
                self.assertEqual(friends.select(), change in ('same', 'ocr_drift'))
                self.assertEqual(len(friends.row_clicks), 1 if change == 'suffix' else 2)

    def test_return_stops_at_blank_column_or_scan_budget(self):
        for empty in (True, False):
            with self.subTest(empty=empty):
                friends = FriendList(UtilizeRule.FISH, [[(Cards.I_U_FISH_6, '体力+143')]])

                def screenshot():
                    if friends.sorted and friends.tab == FRIENDS:
                        friends.local = [[] for _ in range(20)]
                        image = friends.screenshot()
                        if empty:
                            image[170:596, 545:599] = 190
                        return image
                    return friends.screenshot()

                friends.task.screenshot = screenshot
                self.assertFalse(friends.select())
                self.assertEqual(friends.page, 0 if empty else 2)

    def test_unnamed_cross_server_taiko_returns_in_reverse_and_checks_live_reward(self):
        taiko = Cards.I_U_TAIKO_6
        friends = FriendList(UtilizeRule.TAIKO, [[(Cards.I_U_FISH_6, '体力+143')]], [
            [(taiko, '勾玉+67')], [(taiko, '勾玉+67')], [],
        ])
        friends.nicknames = {(ZONES, 0, 0): '', (ZONES, 1, 0): ''}
        friends.task.O_CARD_NUM.ocr = Mock(side_effect=[
            '体力+143', '勾玉+67', '勾玉+67', '勾玉+59', '勾玉+67',
        ])
        self.assertTrue(friends.select())
        self.assertEqual(friends.row_clicks, [
            (FRIENDS, 0, 0), (ZONES, 0, 0), (ZONES, 1, 0), (ZONES, 1, 0), (ZONES, 0, 0),
        ])
        self.assertEqual(friends.actions, [ZONES.name, 'drag', FRIENDS.name, ZONES.name])
        friends.task.save_image.assert_called_once()

    def test_missing_name_does_not_bypass_reward_or_selection_checks(self):
        for change in ('reward', 'renamed', 'card'):
            with self.subTest(change=change):
                friends = FriendList(UtilizeRule.FISH, [[(Cards.I_U_FISH_6, '体力+143')]])
                friends.nicknames[FRIENDS, 0, 0] = ''
                if change == 'reward':
                    friends.task.O_CARD_NUM.ocr = Mock(side_effect=['体力+143', '体力+134'])

                def screenshot():
                    if len(friends.row_clicks) == 2:
                        if change == 'renamed':
                            friends.nicknames[FRIENDS, 0, 0] = '另一个好友'
                            image = friends.screenshot()
                            # 更名也改变截图里的文字轮廓，点选后无需再次 OCR。
                            image[210:238, 335:450] = 255
                            return image
                        if change == 'card':
                            friends.local[0][0] = (Cards.I_U_FISH_5, '体力+143')
                    return friends.screenshot()

                friends.task.screenshot = screenshot
                self.assertFalse(friends.select())
                self.assertEqual(len(friends.row_clicks), 2)
                friends.task.save_image.assert_not_called()

    def test_scan_past_151_and_three_pages_without_targets_then_return_to_67(self):
        friends = FriendList(UtilizeRule.TAIKO, [
            [(Cards.I_U_FISH_6, '体力+151')],
            [(Cards.I_U_FISH_5, '体力+134')],
            [(Cards.I_U_FISH_5, '体力+134')],
            [(Cards.I_U_FISH_5, '体力+134')],
            [(Cards.I_U_TAIKO_5, '勾玉+59'), (Cards.I_U_TAIKO_6, '勾玉+67')],
            [(Cards.I_U_TAIKO_5, '勾玉+59')],
            [(Cards.I_U_FISH_6, '体力+143')],
        ])
        self.assertTrue(friends.select())
        self.assertEqual(friends.reads, [(0, 0), (4, 0), (4, 1), (4, 1)])
        self.assertEqual(friends.selected, (4, 1))
        self.assertEqual(friends.page, 4)

    def test_stamina_reads_only_six_star_fish_and_reselects_the_maximum(self):
        friends = FriendList(UtilizeRule.FISH, [
            [(Cards.I_U_TAIKO_6, '勾玉+76'), (Cards.I_U_FISH_5, '体力+134'),
             (Cards.I_U_FISH_6, '体力+134'), (Cards.I_U_FISH_6, '体力+143')],
            [(Cards.I_U_FISH_6, '体力+134')],
        ])
        self.assertTrue(friends.select())
        self.assertEqual(set(friends.reads), {(0, 2), (0, 3), (1, 0)})
        self.assertEqual(friends.selected, (0, 3))
        self.assertEqual(friends.page, 0)

    def test_take_preferred_perfect_card_without_scanning_further(self):
        for rule, card, reward in (
            (UtilizeRule.TAIKO, Cards.I_U_TAIKO_6, '勾玉+76'),
            (UtilizeRule.FISH, Cards.I_U_FISH_6, '体力+151'),
        ):
            with self.subTest(rule=rule):
                friends = FriendList(rule, [
                    [(card, reward), (Cards.I_U_FISH_6, '体力+143')],
                    [(Cards.I_U_FISH_6, '体力+134')],
                ])
                self.assertTrue(friends.select())
                self.assertEqual(friends.reads, [(0, 0)])
                self.assertEqual(friends.selected, (0, 0))
                self.assertEqual(friends.actions, [])
                friends.swipe_path.assert_not_called()

    def test_finish_all_friend_pages_then_refresh_cross_server_and_take_76(self):
        friends = FriendList(UtilizeRule.TAIKO,
                             [[(Cards.I_U_TAIKO_5, '勾玉+67')],
                              [(Cards.I_U_FISH_6, '体力+151')],
                              [(Cards.I_U_TAIKO_5, '勾玉+59')]],
                             [[(Cards.I_U_FISH_5, '体力+134'), (Cards.I_U_TAIKO_6, '勾玉+76')]],
                             select_friend_list='same_server')
        friends.knob_y = 357

        def record_read(image):
            reward = friends.ocr(image)
            friends.actions.append((friends.tab.name, friends.page, reward))
            return reward

        friends.task.O_CARD_NUM.ocr = record_read
        self.assertTrue(friends.select())
        self.assertEqual(friends.actions, [
            (FRIENDS.name, 0, '勾玉+67'),
            ZONES.name, 'drag', FRIENDS.name, ZONES.name,
            (ZONES.name, 0, '勾玉+76'),
        ])
        self.assertEqual((friends.tab, friends.selected), (ZONES, (0, 1)))
        self.assertEqual(scrollbar_y(friends.image), 524)

    def test_best_fish_across_both_tabs_ignores_legacy_tab_setting(self):
        for local, zones, best, old in ((134, 143, ZONES, 'same_server'),
                                        (143, 134, FRIENDS, 'different_server')):
            with self.subTest(old=old):
                friends = FriendList(UtilizeRule.FISH,
                                     [[(Cards.I_U_FISH_6, f'体力+{local}')]],
                                     [[(Cards.I_U_FISH_6, f'体力+{zones}')], [(Cards.I_U_FISH_6, '体力+126')]],
                                     select_friend_list=old)
                self.assertTrue(friends.select())
                self.assertTrue(friends.sorted)
                self.assertIn((1, 0), friends.reads)
                self.assertEqual((friends.tab, friends.selected), (best, (0, 0)))
                self.assertEqual(scrollbar_y(friends.image), 524)

    def test_local_67_beats_cross_server_151_after_refresh(self):
        friends = FriendList(UtilizeRule.TAIKO,
                             [[(Cards.I_U_TAIKO_6, '勾玉+67')]],
                             [[(Cards.I_U_FISH_6, '体力+151')]])
        self.assertTrue(friends.select())
        self.assertEqual(friends.actions, [ZONES.name, 'drag', FRIENDS.name, ZONES.name, FRIENDS.name])
        self.assertEqual((friends.tab, friends.selected), (FRIENDS, (0, 0)))

    def test_refresh_drags_once_even_if_already_at_bottom_or_landing_near_bottom(self):
        for start, landed in ((524, 524), (192, 505)):
            with self.subTest(start=start, landed=landed):
                friends = FriendList(UtilizeRule.FISH, [[]], [[(Cards.I_U_FISH_6, '体力+151')]])
                friends.knob_y = start
                friends.knob_after_drag = landed
                self.assertTrue(friends.select())
                self.assertEqual(friends.actions, [ZONES.name, 'drag', FRIENDS.name, ZONES.name])
                self.assertEqual(scrollbar_y(friends.image), landed)
                self.assertEqual((friends.tab, friends.selected), (ZONES, (0, 0)))

    def test_delayed_knob_must_settle_before_switching_tabs_with_unchanged_rows(self):
        friends = FriendList(UtilizeRule.FISH, [[]])
        # 首次拖动后圆钮随截图逐步移动，名单和卡片不动。
        friends.deferred_drags = 1
        settled_frames = []

        def screenshot():
            if friends.drag_times and friends.tab == ZONES and not friends.sorted:
                elapsed = friends.now - friends.drag_times[0]
                if elapsed >= 2.25:
                    friends.knob_y = 524
                    friends.dragged = True
                    settled_frames.append(friends.now)
                elif elapsed >= 2:
                    friends.knob_y = 503  # 已接近底部，但还在移动。
                elif elapsed >= 1.75:
                    image = friends.screenshot()
                    image[165:577, 168:210] = 0
                    return image
                elif elapsed > 1.25:
                    friends.knob_y = 358
            return friends.screenshot()

        friends.task.screenshot = screenshot
        with friends.clock():
            friends.task._open_friend_list(SelectFriendList.DIFFERENT_SERVER)
        self.assertEqual(friends.actions, [ZONES.name, 'drag', FRIENDS.name, ZONES.name])
        self.assertTrue(friends.sorted)
        self.assertGreaterEqual(len(settled_frames), 2)
        self.assertGreaterEqual(settled_frames[-1], settled_frames[0] + 0.5)

    def test_knob_already_at_bottom_waits_for_delayed_rows_before_switching_tabs(self):
        friends = FriendList(UtilizeRule.FISH, [[]])
        friends.knob_y = 524
        friends.deferred_drags = 1
        updated_frames = []

        def screenshot():
            if (friends.tab == ZONES and not friends.sorted and friends.drag_times
                    and friends.now > friends.drag_times[0] + 1.25):
                # 圆钮始终在底部，只有名单和卡片会在下拖后延迟刷新。
                friends.page = 1
                friends.dragged = True
                updated_frames.append(friends.now)
            return friends.screenshot()

        friends.task.screenshot = screenshot
        with friends.clock():
            friends.task._open_friend_list(SelectFriendList.DIFFERENT_SERVER)
        self.assertEqual(friends.actions, [ZONES.name, 'drag', FRIENDS.name, ZONES.name])
        self.assertTrue(friends.sorted)
        self.assertGreaterEqual(len(updated_frames), 2)
        self.assertGreaterEqual(updated_frames[-1], updated_frames[0] + 0.5)

    def test_cross_server_refresh_waits_then_retries_from_latest_knob_center(self):
        friends = FriendList(UtilizeRule.FISH, [[]], [[(Cards.I_U_FISH_6, '体力+151')]])
        friends.deferred_drags = 1

        def screenshot():
            if len(friends.drag_times) == 1 and friends.now - friends.drag_times[0] > 1.25:
                # 只滑到半路。补拖时由 _replay_swipe 检查按下位置是否在当前圆钮内。
                friends.knob_y = 358
            return friends.screenshot()

        friends.task.screenshot = screenshot
        self.assertTrue(friends.select())
        self.assertEqual(friends.actions, [ZONES.name, 'drag', 'drag', FRIENDS.name, ZONES.name])
        first, second = friends.drag_times
        self.assertGreaterEqual(second, first + 3)
        self.assertEqual((friends.tab, friends.selected), (ZONES, (0, 0)))

    def test_failed_drag_does_not_authorize_partial_selection(self):
        friends = FriendList(UtilizeRule.FISH, [[(Cards.I_U_FISH_6, '体力+143')]])
        friends.deferred_drags = 2
        with friends.clock(), self.assertRaises(GameStuckError):
            friends.task.run_utilize()
        self.assertEqual(friends.actions, [ZONES.name, 'drag', 'drag'])
        first, second = friends.drag_times
        self.assertGreaterEqual(second, first + 3)
        self.assertGreaterEqual(friends.now, second + 3)
        self.assertEqual(friends.entered, [])
        friends.task.save_image.assert_not_called()

    def test_half_second_of_stable_frames_after_switch_swipe_or_drag(self):
        for action in ('switch', 'swipe', 'drag'):
            with self.subTest(action=action):
                friends = FriendList(UtilizeRule.FISH, [[], []])
                frames = []

                def screenshot():
                    if friends.tab == ZONES or friends.page == 1:
                        frames.append(clock.monotonic())
                    return friends.screenshot()

                friends.task.screenshot = screenshot
                with friends.clock() as clock:
                    if action == 'switch':
                        friends.task._wait_friend_list_stable(SelectFriendList.DIFFERENT_SERVER, switch=True)
                    elif action == 'swipe':
                        self.assertTrue(friends.task._move_friend_list(SelectFriendList.SAME_SERVER, reverse=False))
                        self.assertEqual(scrollbar_y(friends.image), 192)
                    else:
                        friends.tab = ZONES
                        friends.screenshot()
                        friends.task._refresh_cross_server_list()
                    elapsed = clock.monotonic()
                self.assertGreaterEqual(len(set(frames)), 3)
                self.assertGreaterEqual(frames[-1] - frames[0], 0.5)
                self.assertLess(frames[-1] - frames[0], 0.75)
                if action != 'switch':
                    # 手势返回后立即开始取样，不额外等待 0.35 秒。
                    self.assertLess(elapsed, 0.75)

    def test_page_in_either_direction_waits_for_new_rows_then_delayed_cards(self):
        for reverse in (False, True):
            with self.subTest(reverse=reverse):
                pages = [[(Cards.I_U_FISH_5, '体力+134')], [(Cards.I_U_FISH_5, '体力+134')]]
                friends = FriendList(UtilizeRule.FISH, pages, pages)
                group = SelectFriendList.SAME_SERVER
                if reverse:
                    friends.tab, friends.sorted, friends.page = ZONES, True, 1
                    group = SelectFriendList.DIFFERENT_SERVER
                old_frame = friends.screenshot().copy()
                moved_at = updated_at = None

                def screenshot():
                    nonlocal moved_at, updated_at
                    # 手势结束后仍显示完整旧帧，随后名单先变，卡片再从五星刷新为六星。
                    if not friends.page_swipe_times or friends.now <= friends.page_swipe_times[0] + 1.5:
                        friends.image = old_frame.copy()
                        return friends.image
                    if moved_at is None:
                        moved_at = friends.now
                    elif updated_at is None and friends.now >= moved_at + 0.2:
                        friends.pages[friends.page] = [(Cards.I_U_FISH_6, '体力+151')]
                        updated_at = friends.now
                    return friends.screenshot()

                friends.task.screenshot = screenshot
                with friends.clock():
                    self.assertTrue(friends.task._move_friend_list(group, reverse=reverse))
                friends.swipe_path.assert_called_once()
                self.assertEqual(friends.page, 0 if reverse else 1)
                self.assertIsNotNone(updated_at)
                self.assertGreaterEqual(friends.now, updated_at + 0.5)
                self.assertLess(friends.now, updated_at + 0.75)

    def test_wait_for_delayed_card_update_even_when_names_have_stopped_moving(self):
        friends = FriendList(UtilizeRule.TAIKO, [
            [(Cards.I_U_TAIKO_5, '勾玉+67')],
            [(Cards.I_U_TAIKO_6, '勾玉+76')],
        ])
        task = friends.task
        first_frame_at = None
        updated_at = None

        def screenshot():
            nonlocal first_frame_at, updated_at
            if friends.tab == FRIENDS and friends.page == 1:
                if first_frame_at is None:
                    first_frame_at = clock.monotonic()
                elif updated_at is None and clock.monotonic() - first_frame_at >= 0.2:
                    # 名单先停下，卡片列稍后才从旧的 76 太鼓刷新成斗鱼。
                    friends.local[1] = [(Cards.I_U_FISH_6, '体力+151')]
                    updated_at = clock.monotonic()
            return friends.screenshot()

        def checked_find(image, targets):
            if friends.tab == FRIENDS and friends.page == 1:
                self.assertIsNotNone(updated_at)
                self.assertGreaterEqual(clock.monotonic(), updated_at + 0.5)
            return find_cards(image, targets)

        task.screenshot = screenshot
        with friends.clock() as clock, patch('tasks.KekkaiUtilize.script_task.find_cards', side_effect=checked_find):
            self.assertTrue(task._select_optimal_resource_card())
        self.assertNotIn((1, 0), friends.reads)
        self.assertEqual((friends.tab, friends.selected), (FRIENDS, (0, 0)))

    def test_transient_movement_rebound_and_icon_only_update_cannot_finish_swipe(self):
        friends = FriendList(UtilizeRule.FISH, [[], [(Cards.I_U_FISH_6, '体力+151')]])
        old = friends.image.copy()

        def screenshot():
            image = friends.screenshot()
            # 第一帧在移动，随后回弹到原名单，只更新卡片，2 秒后才出现新名单。
            if 0 < friends.now < 2:
                image[:, 220:525] = np.roll(old[:, 220:525], 1, axis=0)
            return image

        friends.task.screenshot = screenshot
        with friends.clock():
            self.assertTrue(friends.task._move_friend_list(SelectFriendList.SAME_SERVER, reverse=False))
        friends.swipe_path.assert_called_once()
        self.assertEqual(friends.now, 2.5)

    def test_last_star_changes_after_names_and_delays_recognition(self):
        friends = FriendList(UtilizeRule.FISH, [[], [(Cards.I_U_FISH_6, '体力+151')]])

        def screenshot():
            image = friends.screenshot()
            if friends.page == 1 and friends.now < 0.25:
                image[239:249, 592:600] = Cards.I_U_FISH_5.image[41:51, 48:56]
            return image

        friends.task.screenshot = screenshot
        with friends.clock():
            self.assertTrue(friends.task._move_friend_list(SelectFriendList.SAME_SERVER, reverse=False))
        friends.swipe_path.assert_called_once()
        self.assertEqual(friends.now, 0.75)

    def test_changing_cards_timeout_without_click_or_ocr(self):
        friends = FriendList(UtilizeRule.FISH, [[(Cards.I_U_FISH_6, '体力+151')]])
        images = [Cards.I_U_FISH_6, Cards.I_U_FISH_5]

        def screenshot():
            images.reverse()
            friends.local[0] = [(images[0], '体力+151')]
            return friends.screenshot()

        friends.task.screenshot = screenshot
        with friends.clock(), self.assertRaises(GameStuckError):
            friends.task.run_utilize()
        self.assertIsNone(friends.selected)
        self.assertFalse(friends.reads)
        self.assertFalse(friends.entered)

    def test_missing_active_tab_or_scrollbar_cannot_bypass_refresh(self):
        for missing in ('tab', 'knob'):
            with self.subTest(missing=missing):
                friends = FriendList(UtilizeRule.FISH, [[]])

                def screenshot():
                    image = friends.screenshot()
                    if friends.tab == ZONES:
                        if missing == 'tab':
                            image[90:165, 210:455] = 0
                        else:
                            image[165:577, 168:210] = 0
                    return image

                friends.task.screenshot = screenshot
                with self.assertRaises(GameStuckError):
                    friends.select()
                self.assertEqual(friends.actions, [ZONES.name])
                self.assertFalse(friends.reads)

    def test_only_cross_server_refresh_uses_knob_even_when_reselecting_friend(self):
        friends = FriendList(UtilizeRule.FISH,
                             [[(Cards.I_U_FISH_6, '体力+143')], [(Cards.I_U_FISH_6, '体力+134')]],
                             [[(Cards.I_U_FISH_6, '体力+134')], [(Cards.I_U_FISH_6, '体力+126')]])

        def screenshot():
            image = friends.screenshot()
            if friends.tab == FRIENDS or friends.sorted:
                image[165:577, 168:210] = 0
            return image

        def locate_knob(image):
            self.assertEqual(friends.tab, ZONES)
            self.assertFalse(friends.sorted)
            return scrollbar_y(image)

        friends.task.screenshot = screenshot
        with patch('tasks.KekkaiUtilize.script_task.scrollbar_y', side_effect=locate_knob):
            self.assertTrue(friends.select())
        self.assertEqual(friends.actions, [ZONES.name, 'drag', FRIENDS.name, ZONES.name, FRIENDS.name])
        self.assertEqual((friends.tab, friends.selected), (FRIENDS, (0, 0)))

    def test_short_list_without_scrollbar_still_switches_tabs(self):
        friends = FriendList(UtilizeRule.FISH, [[(Cards.I_U_FISH_6, '体力+143')]])
        friends.sorted = True

        def screenshot():
            image = friends.screenshot()
            if friends.tab == ZONES:
                image[165:577, 168:210] = (203, 181, 156)
                image[170:596, 545:599] = (213, 201, 187)
            return image

        friends.task.screenshot = screenshot
        self.assertTrue(friends.select())
        self.assertEqual(friends.actions, [ZONES.name, FRIENDS.name, ZONES.name, FRIENDS.name])
        self.assertEqual((friends.tab, friends.selected), (FRIENDS, (0, 0)))

    def test_unchanged_rows_need_two_full_attempts_despite_knob_and_avatar_motion(self):
        for reverse in (False, True):
            with self.subTest(reverse=reverse):
                friends = FriendList(UtilizeRule.FISH, [[]])
                frame = 0

                def screenshot():
                    nonlocal frame
                    frame += 1
                    friends.knob_y = 192 + 100 * friends.swipe_path.call_count
                    image = friends.screenshot()
                    image[200:250, 220:300] = 255 * (frame % 2)
                    return image

                friends.task.screenshot = screenshot
                with friends.clock():
                    self.assertFalse(friends.task._move_friend_list(SelectFriendList.SAME_SERVER, reverse=reverse))
                self.assertEqual(friends.swipe_path.call_count, 2)
                first, second = friends.page_swipe_times
                self.assertGreaterEqual(second, first + 3)
                self.assertGreaterEqual(friends.now, second + 3)
                self.assertEqual(scrollbar_y(friends.image), 392)

    def test_second_page_swipe_can_succeed_after_first_did_not_move(self):
        friends = FriendList(UtilizeRule.FISH, [[], []])

        def screenshot():
            if friends.swipe_path.call_count == 1:
                friends.page = 0
            return friends.screenshot()

        friends.task.screenshot = screenshot
        with friends.clock():
            self.assertTrue(friends.task._move_friend_list(SelectFriendList.SAME_SERVER, reverse=False))
        self.assertEqual(friends.swipe_path.call_count, 2)
        first, second = friends.page_swipe_times
        self.assertGreaterEqual(second, first + 3)
        self.assertGreaterEqual(friends.now, second + 0.5)
        self.assertEqual(friends.page, 1)

    def test_reverse_swipe_confirms_new_rows_with_fixed_knob_and_animated_avatar(self):
        friends = FriendList(UtilizeRule.FISH, [[]], [[], []])
        friends.tab = ZONES
        friends.sorted = True
        friends.knob_y = 524
        friends.page = 1
        friends.screenshot()
        count = 0

        def screenshot():
            nonlocal count
            count += 1
            image = friends.screenshot()
            image[200:250, 220:300] = 255 * (count % 2)
            return image

        friends.task.screenshot = screenshot
        with friends.clock():
            self.assertTrue(friends.task._move_friend_list(SelectFriendList.DIFFERENT_SERVER, reverse=True))
        self.assertGreaterEqual(count, 3)
        self.assertEqual(friends.page, 0)
        self.assertEqual(scrollbar_y(friends.image), 524)

    def test_blank_card_column_is_different_from_low_star_cards(self):
        friends = FriendList(UtilizeRule.FISH, [[(Cards.I_U_TAIKO_3, '勾玉+42')]])
        image = friends.screenshot()
        image[170:596, 545:599] = (213, 201, 187)
        image[270:280, 545:599] = (192, 172, 154)
        self.assertTrue(card_column_empty(image))
        self.assertFalse(card_column_empty(friends.screenshot()))

    def test_lower_taiko_yield_falls_back_to_best_fish(self):
        friends = FriendList(UtilizeRule.TAIKO, [
            [(Cards.I_U_FISH_6, '体力+143'), (Cards.I_U_TAIKO_5, '勾玉+59')],
            [(Cards.I_U_FISH_6, '体力+134')],
        ])
        self.assertTrue(friends.select())
        self.assertEqual(set(friends.reads), {(0, 0), (0, 1), (1, 0)})
        self.assertEqual(friends.selected, (0, 0))

    def test_no_trigger_and_only_five_star_fish(self):
        friends = FriendList(UtilizeRule.TAIKO, [
            [(Cards.I_U_TAIKO_5, '勾玉+59'), (Cards.I_U_FISH_5, '体力+134')],
        ])
        self.assertFalse(friends.select())
        self.assertEqual(set(friends.reads), {(0, 0)})

    def test_four_star_taiko_on_light_background_cannot_count_as_five(self):
        friends = FriendList(UtilizeRule.TAIKO, [[
            (Cards.I_U_TAIKO_4, '勾玉+76'), (Cards.I_U_TAIKO_5, '勾玉+67'),
        ]])

        def screenshot():
            image = friends.screenshot()
            # 四星能同时命中五星模板，不能仅按五星模板是否达到 0.8 决定。
            if friends.tab == FRIENDS:
                image[176:278, 530:615] = (213, 201, 187)
                image[205:248, 543:603] = Cards.I_U_TAIKO_4.image
            return image

        friends.task.screenshot = screenshot
        self.assertTrue(any(y < 250 for _, _, y, _, _ in Cards.I_U_TAIKO_5.match_all_any(screenshot())))
        self.assertTrue(friends.select())
        self.assertEqual(set(friends.reads), {(0, 1)})

    def test_ambiguous_low_taiko_extra_click_is_filtered_by_reward(self):
        friends = FriendList(UtilizeRule.TAIKO, [[
            (Cards.I_U_TAIKO_4, '勾玉+50'), (Cards.I_U_FISH_6, '体力+134'),
        ]])

        def screenshot():
            image = friends.screenshot()
            if friends.tab == FRIENDS:
                image[175:260, 535:605] = (213, 201, 187)
                image[205:248, 543:603] = Cards.I_U_TAIKO_4.image
                image[235:245, 551:599] = (213, 201, 187)
            return image

        friends.task.screenshot = screenshot
        self.assertTrue(friends.select())
        self.assertEqual(friends.reads, [(0, 0), (0, 1), (0, 1)])
        self.assertEqual(friends.selected, (0, 1))

    def test_low_looking_left_stars_and_stale_detail_do_not_block_single_reward_read(self):
        for rule, card, reward, top in (
            (UtilizeRule.TAIKO, Cards.I_U_TAIKO_5, '勾玉+76', 38),
            (UtilizeRule.TAIKO, Cards.I_U_TAIKO_6, '勾玉+76', 39),
            (UtilizeRule.FISH, Cards.I_U_FISH_6, '体力+151', 42),
        ):
            with self.subTest(card=card):
                friends = FriendList(rule, [[(card, reward)]])
                selected_frames = 0

                def screenshot():
                    nonlocal selected_frames
                    image = friends.screenshot()
                    y = 197 + top
                    x = 552 if card == Cards.I_U_FISH_6 else 551
                    image[y:y+10, x:x+48] = Cards.I_U_TAIKO_4.image[30:40, 8:56]
                    if friends.selected is not None:
                        selected_frames += 1
                        stars = Cards.I_U_BIG_4
                        x, y, w, h = stars.roi_front
                        image[y:y+h, x:x+w] = stars.image
                    return image

                friends.task.screenshot = screenshot
                self.assertTrue(friends.select())
                self.assertEqual(selected_frames, 1)
                friends.swipe_path.assert_not_called()
                self.assertEqual(friends.reads, [(0, 0)])

    def test_ocr_above_the_maximum_cannot_win(self):
        for rule in UtilizeRule:
            with self.subTest(rule=rule):
                friends = FriendList(rule, [
                    [(Cards.I_U_TAIKO_6, '勾玉+77'), (Cards.I_U_FISH_6, '体力+152')],
                    [(Cards.I_U_TAIKO_5, '勾玉+67'), (Cards.I_U_FISH_6, '体力+143')],
                ])
                self.assertTrue(friends.select())
                self.assertEqual(friends.selected, (1, 0 if rule == UtilizeRule.TAIKO else 1))

    def test_invalid_jade_between_67_and_76_is_rechecked_and_ignored(self):
        for value in range(68, 76):
            with self.subTest(value=value):
                friends = FriendList(UtilizeRule.TAIKO, [
                    [(Cards.I_U_TAIKO_6, f'勾玉+{value}'), (Cards.I_U_FISH_6, '体力+143')],
                ])
                self.assertTrue(friends.select())
                self.assertEqual(friends.reads.count((0, 0)), 2)
                self.assertEqual(friends.selected, (0, 1))

    def test_corrected_ocr_76_is_taken_immediately(self):
        friends = FriendList(UtilizeRule.TAIKO, [[(Cards.I_U_TAIKO_6, '勾玉+76')]])
        friends.task.O_CARD_NUM.ocr = Mock(side_effect=['勾玉+75', '勾玉+76'])
        self.assertTrue(friends.select())
        self.assertEqual(friends.task.O_CARD_NUM.ocr.call_count, 2)
        friends.swipe_path.assert_not_called()

    def test_67_alone_is_enough_but_does_not_stop_the_scan(self):
        friends = FriendList(UtilizeRule.TAIKO, [
            [(Cards.I_U_TAIKO_5, '勾玉+67')],
            [(Cards.I_U_FISH_6, '体力+151')],
        ])
        self.assertTrue(friends.select())
        self.assertEqual(friends.reads, [(0, 0), (0, 0)])
        self.assertEqual(friends.selected, (0, 0))

    def test_only_matching_unambiguous_rewards_count(self):
        friends = FriendList(UtilizeRule.TAIKO, [
            [(Cards.I_U_TAIKO_6, '体力+151'), (Cards.I_U_FISH_6, '勾玉+76'),
             (Cards.I_U_TAIKO_5, '勾玉6/7'), (Cards.I_U_TAIKO_6, '勾玉体力+76')],
            [(Cards.I_U_FISH_6, ''), (Cards.I_U_FISH_6, '体力+143')],
        ])
        self.assertTrue(friends.select())
        self.assertEqual(friends.selected, (1, 1))

    def test_no_entry_if_click_missed_or_best_reward_changed_on_return(self):
        friends = FriendList(UtilizeRule.FISH, [[(Cards.I_U_FISH_6, '体力+151')]])
        with patch.object(friends, 'ignore_row_click', True):
            self.assertFalse(friends.select())
            self.assertEqual(friends.reads, [])
        friends = FriendList(UtilizeRule.FISH, [[(Cards.I_U_FISH_6, '体力+143')]])
        friends.task.O_CARD_NUM.ocr = Mock(side_effect=['体力+143', '体力+134'])
        self.assertFalse(friends.select())
        friends.task.save_image.assert_not_called()

    def test_scan_timeout_does_not_select_from_incomplete_records(self):
        friends = FriendList(UtilizeRule.TAIKO, [
            [(Cards.I_U_FISH_6, '体力+151')],
            [(Cards.I_U_TAIKO_6, '勾玉+76')],
        ])
        with patch('tasks.KekkaiUtilize.script_task.Timer') as timer:
            timer.return_value.start.return_value.reached.side_effect = lambda: friends.page == 1
            with self.assertRaises(GameStuckError):
                friends.select()
        friends.task.save_image.assert_not_called()

    def test_run_enters_on_first_valid_maximum_read_and_places_shikigami_once(self):
        friends = FriendList(UtilizeRule.TAIKO, [
            [(Cards.I_U_TAIKO_5, '勾玉+67'), (Cards.I_U_TAIKO_6, '勾玉+76')],
            [(Cards.I_U_FISH_6, '体力+151')],
        ])
        friends.knob_y = 524
        task = friends.task
        task.switch_shikigami_class = Mock()
        task.set_shikigami = Mock()
        with friends.clock():
            self.assertTrue(task.run_utilize(shikigami_order=3))
        friends.swipe_path.assert_not_called()
        self.assertEqual(friends.reads, [(0, 0), (0, 1)])
        self.assertEqual(friends.entered, [(0, 1)])
        task.set_shikigami.assert_called_once_with(3, Cards.I_U_ADD_1)

    def test_two_attempts_then_use_success_interval_or_retry_in_five_minutes(self):
        now = datetime(2026, 1, 1, 9)
        for still_free in (True, False):
            with self.subTest(still_free=still_free):
                task = FriendList(UtilizeRule.FISH, [[]]).task
                task.ui_goto_page = Mock()
                task.realm_goto_grown = Mock()
                task.grown_goto_utilize = Mock(return_value=True)
                task.appear = Mock(side_effect=[True, True, still_free])
                task.run_utilize = Mock()
                task.push_notify = Mock()
                task.set_next_run = Mock()
                task.check_max_lv = Mock()
                task.check_utilize_harvest = Mock()
                task.check_box_ap_or_exp = Mock()
                task.check_guild_ap_or_assets = Mock()
                task.O_UTILIZE_RES_TIME = Mock()
                task.O_UTILIZE_RES_TIME.ocr.return_value = timedelta(hours=2)
                with patch('tasks.KekkaiUtilize.script_task.datetime') as clock:
                    clock.now.return_value = now
                    with self.assertRaises(TaskEnd):
                        task.run()
                self.assertEqual(task.run_utilize.call_count, 2)
                if still_free:
                    task.set_next_run.assert_called_once_with(task='KekkaiUtilize', success=False, server=False,
                                                              target=now + timedelta(minutes=5))
                else:
                    task.set_next_run.assert_called_once_with(task='KekkaiUtilize', finish=True)
