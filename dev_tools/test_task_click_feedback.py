"""第三阶段。虚拟截图时钟驱动原任务方法，设备只记录输入，不连接游戏。"""
from copy import copy, deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

from module.base.ui_transition import TransitionTimeout
from module.exception import GameStuckError
from tasks.Component.GeneralBuff.general_buff import GeneralBuff
from tasks.Component.GeneralInvite.general_invite import RoomType
from tasks.Orochi.script_task import ScriptTask as Orochi
from tasks.RichMan.script_task import ScriptTask as Shop


class Replay(unittest.TestCase):
    def setUp(self):
        self.now = 100.
        self.events = []
        self.times = []
        self.pages = []
        self.actions = []
        for path in ('tasks.base_task_parent.monotonic', 'tasks.Component.GeneralInvite.general_invite.monotonic',
                     'tasks.Component.GeneralBuff.general_buff.monotonic'):
            clock = patch(path, side_effect=lambda: self.now)
            clock.start()
            self.addCleanup(clock.stop)
        self.load(Orochi)

    def load(self, cls):
        self.task = task = cls.__new__(cls)
        task.config = SimpleNamespace(script=SimpleNamespace(anti_ban=SimpleNamespace(click_timing_enable=True)))
        task.interval_timer = {}
        task.device = SimpleNamespace(click=self.tap)
        task.appear = self.seen
        task.screenshot = self.frame
        return task

    def play(self, pages, *actions):
        self.pages = list(pages)
        self.actions = list(actions)

    def seen(self, rule, **kwargs):
        if isinstance(rule, (list, tuple)):
            return any(self.seen(item) for item in rule)
        return rule.name in self.task.device.image

    def frame(self):
        self.now += 0.25
        self.assertLess(self.now, 155, '等待缺少总时限')
        self.task.device.image = self.pages[0]
        if len(self.pages) > 1:
            self.pages.pop(0)
        return self.task.device.image

    def tap(self, x, y, control_name):
        self.assertTrue(self.actions, f'意外点击 {control_name}')
        expected, *after = self.actions.pop(0)
        self.assertEqual(control_name, expected.name)
        self.events.append(control_name)
        self.times.append(self.now)
        self.pages = after

    def assert_done(self):
        self.assertFalse(self.actions, '遗漏操作')


class TaskFeedbackTest(Replay):
    def test_visible_lock_does_not_click_and_transient_target_does_not_complete(self):
        t = self.task
        self.play([{'I_LOCK'}, set(), {'I_LOCK'}])
        t.check_lock(True)
        self.assertFalse(self.events)
        self.assertGreaterEqual(self.now, 101.)

    def test_retry_requires_original_button_without_intervening_panel(self):
        t = self.task
        source = {'I_UNLOCK'}
        self.play([source], (t.I_UNLOCK, *([source] * 7), source | {'I_UI_SURE'}, source),
                  (t.I_UNLOCK, {'I_LOCK'}))
        t.check_lock(True)
        self.assert_done()
        self.assertGreaterEqual(self.times[1] - self.times[0], 4.25)

    def test_another_variant_cannot_take_over_or_renew_budget(self):
        t = self.task
        self.play([{'I_ADD_1'}], (t.I_ADD_1, {'I_ADD_2'}))
        with self.assertRaises(TransitionTimeout):
            t.ui_transition([t.I_ADD_1, t.I_ADD_2], t.I_INVITE_ENSURE, timeout=5)
        self.assertEqual(self.now, 105)
        self.assert_done()

    def test_coordinate_requires_visible_source_and_missing_source_resets_stability(self):
        t = self.task
        with self.assertRaises(ValueError):
            t.ui_transition(t.C_PRESET_TEAM_1, t.I_LOCK)
        self.play([{'I_UNLOCK'}, set(), {'I_UNLOCK'}], (t.C_PRESET_TEAM_1, {'I_LOCK'}))
        t.ui_select(t.C_PRESET_TEAM_1, t.I_LOCK, guard=lambda: t.appear(t.I_UNLOCK))
        self.assertGreaterEqual(self.times[0], 101)
        self.assert_done()

    def test_single_fire_does_not_repeat_while_delayed_or_count_blank_as_battle(self):
        t = self.task
        fire = {'I_COMMON_FIRE'}
        self.play([fire | {'I_PET_PRESENT'}, fire | {'I_UI_CONFIRM'}, fire],
                  (t.I_COMMON_FIRE, *([fire] * 17), set(), set(), {'I_IN_BATTLE_AUTO'}))
        t.start_solo_battle(t.I_COMMON_FIRE)
        self.assert_done()
        self.assertGreaterEqual(self.times[0], 101)
        self.assertGreater(self.now - self.times[0], 5)

    def test_lost_challenge_aborts_without_replaying_or_incrementing(self):
        t = self.task
        self.play([{'I_COMMON_FIRE'}], (t.I_COMMON_FIRE, set()))
        t.current_count = 0
        with self.assertRaisesRegex(TransitionTimeout, '单人挑战'):
            t.start_solo_battle(t.I_COMMON_FIRE)
        self.assertEqual(self.now, 115)
        self.assertEqual(t.current_count, 0)
        self.assert_done()

    def test_zero_ticket_and_battle_before_click_never_authorize_submission(self):
        t = self.task
        self.play([{'I_COMMON_FIRE'}, {'I_IN_BATTLE_AUTO'}])
        with self.assertRaises(GameStuckError):
            t.start_solo_battle(t.I_COMMON_FIRE, ticket=SimpleNamespace(ocr=lambda _: '0'))
        self.assertFalse(self.events)

    def test_create_room_requires_visibility_and_room_result_before_inviting(self):
        t = self.task
        confirm = {'I_CREATE_ENSURE', 'I_ENSURE_PRIVATE'}
        self.play([{'I_FORM_TEAM'}], (t.I_FORM_TEAM, {'I_CHECK_TEAM', 'I_CREATE_ROOM'}),
                  (t.I_CREATE_ROOM, {'I_CREATE_ENSURE', 'I_ENSURE_PRIVATE_FALSE'}),
                  (t.I_ENSURE_PRIVATE_FALSE, confirm, confirm, {'I_CREATE_ENSURE'}, confirm),
                  (t.I_CREATE_ENSURE, *([confirm] * 10), set(), {'I_GI_IN_ROOM'}))
        t.create_private_team(t.I_FORM_TEAM)
        self.assert_done()
        self.assertIsNone(t._room_visibility)
        self.assertGreaterEqual(self.now - self.times[-1], 3)

    def test_task_room_buttons_keep_visibility_and_submit_once_despite_a_delayed_room(self):
        from tasks.NianTrue.script_task import ScriptTask as Nian
        from tasks.TrueOrochi.script_task import ScriptTask as Snake
        from tasks.BondlingFairyland.script_task import ScriptTask as Bond
        from tasks.Exploration.solo import SoloExploration
        for cls, btn in ((Nian, 'I_CREATE_TEAM'), (Snake, 'I_ST_CREATE_ROOM'),
                         (Bond, 'I_CREATE_TEAM'), (SoloExploration, 'I_EXP_CREATE_ENSURE')):
            with self.subTest(task=cls.__module__):
                t = self.load(cls)
                button = getattr(t, btn)
                selected = 'I_ENSURE_PUBLIC' if cls is Nian else 'I_ENSURE_PRIVATE_2'
                panel = {btn, selected}
                self.play([panel], (button, *([panel] * 10), set(), {'I_GI_IN_ROOM'}))
                (t.ensure_public if cls is Nian else t.ensure_private)()
                self.assertTrue(t.create_ensure(button, confirm_prompt=cls is not Nian))
                self.assert_done()
                self.assertIsNone(t._room_visibility)

    def test_task_room_prompt_is_once_and_cannot_renew_the_deadline(self):
        from tasks.TrueOrochi.script_task import ScriptTask as Snake
        t = self.load(Snake)
        panel = {'I_ST_CREATE_ROOM', 'I_ENSURE_PRIVATE_2'}
        popup = {'I_UI_SURE'}
        self.play([panel], (t.I_ST_CREATE_ROOM, *([panel] * 12), popup), (t.I_UI_SURE, popup))
        t.ensure_private()
        start = self.now
        with self.assertRaises(TransitionTimeout):
            t.create_ensure(t.I_ST_CREATE_ROOM, confirm_prompt=True)
        self.assertEqual(self.now - start, 15)
        self.assert_done()

    def test_task_room_prompt_before_submission_is_not_authorized(self):
        t = self.task
        self.play([{'I_ENSURE_PRIVATE'}])
        t.ensure_private()
        self.play([{'I_CREATE_ENSURE', 'I_UI_SURE', 'I_ENSURE_PRIVATE'}])
        with self.assertRaises(TransitionTimeout):
            t.create_ensure(t.I_CREATE_ENSURE, confirm_prompt=True)
        self.assertFalse(self.events)

    def test_private_must_still_be_selected_at_creation(self):
        t = self.task
        self.play([{'I_ENSURE_PRIVATE'}])
        t.ensure_private()
        self.play([{'I_ENSURE_PUBLIC', 'I_CREATE_ENSURE'}])
        with self.assertRaises(TransitionTimeout):
            t.create_ensure()
        self.assertFalse(self.events)

    def test_team_fire_keeps_member_checks_and_never_resubmits(self):
        t = self.task
        t._room_animation_timer = Mock()
        t._room_member_checks = {}
        t.room_has_members = Mock(return_value=True)
        room = {'I_GI_IN_ROOM', 'I_FIRE'}
        self.play([room], (t.I_FIRE, *([room] * 20), set()))
        self.assertTrue(t.click_fire(RoomType.NORMAL_3, required=2))
        t.room_has_members.assert_called_once_with(RoomType.NORMAL_3, 2)
        self.assert_done()

    def test_team_dialog_clears_previous_occupancy_vote(self):
        t = self.task
        t._room_animation_timer = Mock()
        t._room_member_checks = {RoomType.NORMAL_3: 100.}
        t.room_has_members = Mock(side_effect=[True, False])
        room = {'I_GI_IN_ROOM', 'I_FIRE'}
        self.play([room | {'I_UI_SURE'}, room])
        self.assertFalse(t.click_fire(RoomType.NORMAL_3))
        self.assertEqual(self.now, 100.5)
        self.assertEqual(t._room_member_checks, {})
        self.assertFalse(self.events)

    def test_exit_does_not_click_back_and_confirm_on_same_frame(self):
        t = self.task
        room = {'I_GI_IN_ROOM', 'I_BACK_YELLOW'}
        confirm = room | {'I_UI_SURE'}
        self.play([room], (t.I_BACK_YELLOW, set(), set(), set(), confirm), (t.I_UI_SURE, *([confirm] * 12), set()))
        self.assertTrue(t.exit_room())
        self.assert_done()

    def test_buff_roi_is_instance_local(self):
        t = self.task
        old = tuple(GeneralBuff.I_OPEN_YELLOW.roi_back)
        t.set_switch_area((111, 222, 80, 40))
        self.assertEqual(tuple(GeneralBuff.I_OPEN_YELLOW.roi_back), old)
        self.assertIsNot(t.I_OPEN_YELLOW.roi_front, GeneralBuff.I_OPEN_YELLOW.roi_front)
        self.play([{'I_CLOUD', 'I_CLOSE_RED'}], (t.I_CLOSE_RED, {'I_CLOUD', 'I_OPEN_YELLOW'}))
        self.assertTrue(t.click_buff(True))
        self.assert_done()

    def test_prepare_rechecks_panel_between_each_selection(self):
        t = self.task
        panel = {'I_PRESET_ENSURE'}
        self.play([{'I_PRESET'}], (t.I_PRESET, panel), (t.C_PRESET_GROUP_2, panel, set(), panel),
                  (t.C_PRESET_TEAM_3, panel), (t.I_PRESET_ENSURE, *([panel] * 8), set()))
        self.assertTrue(t.switch_preset_team(True, 2, 3))
        self.assertGreaterEqual(self.times[2] - self.times[1], 1.25)
        self.assert_done()

    @staticmethod
    def image(rule):
        frame = np.random.default_rng(5).integers(5, 50, (720, 1280, 3), dtype=np.uint8)
        x, y = rule.roi_front[:2]
        h, w = rule.image.shape[:2]
        frame[y:y+h, x:x+w] = rule.image
        return frame

    def test_real_challenge_and_preparation_group(self):
        t = self.task
        del t.appear
        t.I_COMMON_FIRE = deepcopy(t.I_COMMON_FIRE)
        t.I_PREPARE_HIGHLIGHT = deepcopy(t.I_PREPARE_HIGHLIGHT)
        prepare = t.I_PREPARE_HIGHLIGHT.targets[0]
        self.play([self.image(t.I_COMMON_FIRE)], (t.I_COMMON_FIRE, self.image(prepare)),
                  (prepare, self.image(t.I_IN_BATTLE_AUTO)))
        t.start_solo_battle(t.I_COMMON_FIRE)
        from module.base.click_policy import SUBMIT
        t.ui_transition(t.I_PREPARE_HIGHLIGHT, t.I_IN_BATTLE_AUTO, policy=SUBMIT)
        self.assert_done()

    def test_real_marker_matching_and_random_coordinate_bounds(self):
        t = self.task
        del t.appear
        t.I_OROCHI = deepcopy(t.I_OROCHI)
        t.I_FORM_TEAM = deepcopy(t.I_FORM_TEAM)
        self.play([self.image(t.I_OROCHI)], (t.I_OROCHI, self.image(t.I_FORM_TEAM)))
        t.device.click = Mock(side_effect=self.tap)
        self.assertTrue(t.orochi_enter())
        self.assert_done()
        x, y, w, h = t.I_OROCHI.roi_front
        point = t.device.click.call_args.kwargs
        self.assertTrue(x <= point['x'] < x+w and y <= point['y'] < y+h)


class ShopFeedbackTest(Replay):
    def setUp(self):
        super().setUp()
        t = self.load(Shop)
        t.O_BUY_NUMBER = copy(t.O_BUY_NUMBER)
        t.O_BUY_NUMBER.ocr = Mock(side_effect=lambda img: next((x for x in img if type(x) is int), 0))
        self.item = {'I_ME_RED'}
        self.quantity = {'I_BUY_PLUS', 'I_BUY_ADD'}
        self.reward = {'I_UI_REWARD'}

    def test_late_number_receipt_and_reward_do_not_resubmit(self):
        t = self.task
        one, two, three = (self.quantity | {i} for i in (1, 2, 3))
        self.play([self.item], (t.I_ME_RED, one), (t.I_BUY_ADD, *([one] * 10), two),
                  (t.I_BUY_ADD, self.quantity, two, three),
                  (t.C_BUY_MORE, *([three] * 12), self.reward), (t.C_UI_REWARD, self.item))
        self.assertTrue(t.buy_more(t.I_ME_RED, 3))
        self.assertGreaterEqual(self.times[2] - self.times[1], 3)
        self.assert_done()

    def test_exact_number_never_adds_first(self):
        t = self.task
        self.play([self.item], (t.I_ME_RED, self.quantity | {1}),
                  (t.C_BUY_MORE, self.reward), (t.C_UI_REWARD, self.item))
        self.assertTrue(t.buy_more(t.I_ME_RED, 1))
        self.assert_done()

    def test_max_uses_a_single_fresh_click(self):
        t = self.task
        self.play([self.item], (t.I_ME_RED, self.quantity | {1}),
                  (t.I_BUY_PLUS, self.quantity | {1}, self.quantity | {10}),
                  (t.C_BUY_MORE, self.reward), (t.C_UI_REWARD, self.item))
        self.assertTrue(t.buy_more(t.I_ME_RED))
        self.assert_done()

    def test_no_confirmation_for_missing_unchanged_or_overshooting_quantity(self):
        t = self.task
        for value in (0, 1, 4):
            with self.subTest(value=value):
                self.now = 100.
                self.play([self.item], (t.I_ME_RED, self.quantity | {1}),
                          (t.I_BUY_ADD, self.quantity | {value}))
                with self.assertRaises(GameStuckError):
                    t.buy_more(t.I_ME_RED, 2)
                self.assert_done()
                self.assertLess(self.now, 110)

    def test_rollback_between_increments_does_not_add_again(self):
        t = self.task
        one, two = (self.quantity | {i} for i in (1, 2))
        self.play([self.item], (t.I_ME_RED, one), (t.I_BUY_ADD, two, two, one))
        with self.assertRaisesRegex(GameStuckError, '确认后的购买数量'):
            t.buy_more(t.I_ME_RED, 3)
        self.assert_done()

    def test_transient_receipt_is_not_a_purchase(self):
        t = self.task
        panel = {'I_ME_CHECK_BLUE'}
        self.play([{'I_ME_BLUE'}], (t.I_ME_BLUE, panel), (t.C_BUY_ONE, self.reward, panel))
        with self.assertRaises(TransitionTimeout):
            t.buy_one(t.I_ME_BLUE, t.I_ME_CHECK_BLUE)
        self.assert_done()

    def test_recheck_number_after_selection(self):
        t = self.task
        one = self.quantity | {1}
        self.play([self.item], (t.I_ME_RED, *([one] * 4), self.quantity | {3}))
        with self.assertRaises(TransitionTimeout):
            t.buy_more(t.I_ME_RED, 1)
        self.assert_done()

    def test_missing_reward_never_repeats_confirmation(self):
        t = self.task
        panel = {'I_ME_CHECK_BLUE'}
        self.play([{'I_ME_BLUE'}], (t.I_ME_BLUE, panel), (t.C_BUY_ONE, panel))
        with self.assertRaisesRegex(TransitionTimeout, '确认购买'):
            t.buy_one(t.I_ME_BLUE, t.I_ME_CHECK_BLUE)
        self.assert_done()

    def test_previous_dialog_does_not_authorize_purchase(self):
        t = self.task
        self.play([self.quantity | {1}])
        with self.assertRaises(GameStuckError):
            t.buy_more(t.I_ME_RED, 1)
        self.assertFalse(self.events)

    def test_rmb_is_cancelled_and_never_bought(self):
        t = self.task
        self.play([self.item], (t.I_ME_RED, self.quantity | {1, 'I_BUY_RMB'}), (t.C_BUY_CANCEL, self.item))
        self.assertFalse(t.buy_more(t.I_ME_RED, 2))
        self.assert_done()

    def test_reward_overlay_never_reopens_the_exchange(self):
        t = self.task
        self.play([{'I_S_CONFIRM_BLACK'}], (t.I_S_CONFIRM_BLACK, self.reward),
                  (t.C_UI_REWARD, self.reward, set(), self.reward, set()))
        self.assertTrue(t.ui_claim_reward(t.I_S_CONFIRM_BLACK))
        self.assert_done()

    def test_unconfirmed_first_batch_does_not_repeat_or_enter_second_batch(self):
        t = self.task
        t.buy_more = Mock(return_value=False)
        t.I_FL = copy(t.I_FL)
        t.I_FL.match = Mock(return_value=True)
        t.check_remain = Mock(return_value=2)
        self.play([{'I_FL'}])
        self.assertFalse(t._guild_item_purchase(dict(image=t.I_FL, double_buy=True)))
        t.buy_more.assert_called_once()

    def test_partial_consignment_uses_remaining_count(self):
        t = self.task
        t.mall_check_money = Mock(return_value=True)
        t.O_CON_NUMBER = copy(t.O_CON_NUMBER)
        t.O_CON_NUMBER.ocr = Mock(return_value=4)
        t.buy_more = Mock(return_value=True)
        t.save_image = Mock()
        self.play([{'I_MALL_CONSIGNMENT_CHECK', 'I_CON_ENTER_CHECK'}])
        t.execute_consignment(SimpleNamespace(enable=True, buy_sale_ticket=True))
        t.buy_more.assert_called_once_with(t.I_CON_TICKET, 4)


class FriendFeedbackTest(Replay):
    def setUp(self):
        super().setUp()
        self.panel = {'I_INVITE_ENSURE'}
        self.friend = SimpleNamespace(ocr_text='好友', box=np.array([[4, 18], [55, 18], [55, 40], [4, 40]]))
        self.task.I_SELECTED = copy(self.task.I_SELECTED)
        self.task.I_SELECTED.match_all = Mock(return_value=[])
        self.task.O_FRIEND_NAME_1 = copy(self.task.O_FRIEND_NAME_1)
        self.task.O_FRIEND_NAME_2 = copy(self.task.O_FRIEND_NAME_2)
        for i, rule in enumerate((self.task.O_FRIEND_NAME_1, self.task.O_FRIEND_NAME_2), 1):
            rule.detect_and_ocr = lambda img, col=i: [self.friend] if col in img else []

    def test_waits_for_matching_column_and_selection_then_submits_once(self):
        t = self.task
        name = self.panel | {2}
        selected = name | {'I_SELECTED'}
        self.play([self.panel, name], (t.O_FRIEND_NAME_2, *([name] * 9), selected),
                  (t.I_INVITE_ENSURE, *([selected] * 10), set()))
        self.assertTrue(t.detect_select('好友'))
        self.assertTrue(t._finish_friend_selection('好友', True))
        self.assert_done()
        self.assertEqual(t.O_FRIEND_NAME_2.keyword, '')

    def test_duplicate_name_across_columns_never_selects(self):
        self.play([self.panel | {1, 2}])
        with self.assertRaisesRegex(GameStuckError, '重名'):
            self.task.detect_select('好友')
        self.assertFalse(self.events)

    def test_missing_or_partial_name_not_selected(self):
        self.play([self.panel | {1}])
        self.assertFalse(self.task.detect_select('好'))
        self.assertFalse(self.events)

    def test_selection_must_be_confirmed_before_sending(self):
        t = self.task
        name = self.panel | {1}
        self.play([name], (t.O_FRIEND_NAME_1, name))
        with self.assertRaises(TransitionTimeout):
            t.detect_select('好友')
        self.assert_done()

    def test_already_selected_does_not_toggle_and_reordered_result_blocks_confirmation(self):
        t = self.task
        self.play([self.panel | {1, 'I_SELECTED'}])
        self.assertTrue(t.detect_select('好友'))
        self.play([self.panel | {2}])
        with self.assertRaises(TransitionTimeout):
            t._finish_friend_selection('好友', True)
        self.assertFalse(self.events)

    def test_unexpected_tick_prevents_inviting_another_friend(self):
        t = self.task
        t.I_SELECTED.match_all.return_value = [(0.96, 594, 350, 33, 32)]
        self.play([self.panel | {1, 'I_SELECTED'}])
        for selected in (True, False):
            with self.assertRaises(TransitionTimeout):
                t._finish_friend_selection('好友', selected)
        self.assertFalse(self.events)

    def test_check_mark_is_matched_inside_the_requested_row(self):
        t = self.task
        del t.appear
        del t.I_SELECTED
        t.device.image = np.zeros((720, 1280, 3), dtype=np.uint8)
        x, y = 594, 201
        image = t.I_SELECTED.image
        h, w = image.shape[:2]
        t.device.image[y:y+h, x:x+w] = image
        row = copy(t.O_FRIEND_NAME_1)
        row.area = 445, 202, 76, 25
        self.assertTrue(t._friend_checked(row))
        self.assertFalse(t._other_friend_checked(row))
        self.assertTrue(t._other_friend_checked(None))
        row.area = 445, 278, 76, 25
        self.assertFalse(t._friend_checked(row))
        row = copy(t.O_FRIEND_NAME_2)
        row.area = 745, 202, 76, 25
        self.assertFalse(t._friend_checked(row))


class OtherTasksTest(Replay):
    def test_quick_loadout_must_relocate_deploy_button(self):
        from tasks.Component.QuickLoadout.quick_loadout import QuickLoadout
        anchor = self.task.I_COMMON_FIRE
        t = self.load(QuickLoadout)
        panel = {anchor.name}
        self.play([panel], (SimpleNamespace(name='QUICK_LOADOUT_PRESET'), panel | {'I_UI_SURE'}, panel),
                  (anchor, *([panel] * 9), set()))
        self.assertTrue(t._deploy_quick_loadout(SimpleNamespace(panel=(200, 150, 640, 450)),
                                                anchor, t.C_UI_REWARD, 220))
        self.assertGreaterEqual(self.times[1] - self.times[0], 0.75)
        self.assert_done()

    def test_daily_donation_reward_does_not_click_underlying_confirmation(self):
        from tasks.DailyTrifles.script_task import ScriptTask
        t = self.load(ScriptTask)
        t.ui_click = Mock()
        t.ui_click_until_disappear = Mock()
        self.play([{'I_DT_GW_DONATE_RECORD_RED'}, {'I_BACK_RED'}, {'I_UI_REWARD', 'I_UI_SURE'}],
                  (t.I_UI_REWARD, {'I_BACK_RED'}))
        with patch('tasks.DailyTrifles.script_task.Timer') as timer:
            timer.return_value.start.return_value.reached.side_effect = [False, False, False, True]
            t.guild_donate_get_reward()
        self.assert_done()

    def test_same_result_must_be_stable_across_frames(self):
        t = self.task
        self.play([{'I_CREATE_ENSURE'}, {'I_CREATE_ENSURE_2'}, {'I_CREATE_ENSURE'}])
        t.ui_transition(t.I_CREATE_ROOM, (t.I_CREATE_ENSURE, t.I_CREATE_ENSURE_2))
        self.assertEqual(self.now, 101)
        self.assertFalse(self.events)

    def test_single_bondling_challenge_survives_prompt_and_old_button_without_resubmitting(self):
        from tasks.BondlingFairyland.script_task import ScriptTask as Bond
        t = self.load(Bond)
        fire = {'I_BALL_FIRE'}
        prompt = fire | {'I_UI_SURE'}
        self.play([fire], (t.I_BALL_FIRE, *([fire] * 10), prompt),
                  (t.I_UI_SURE, *([prompt] * 5), fire, set(), {'I_IN_BATTLE_AUTO'}))
        t.run_alone()
        self.assert_done()
        self.assertEqual(self.events, ['I_BALL_FIRE', 'I_UI_SURE'])
        self.assertGreater(self.now - self.times[-1], 2)

    def test_bondling_stalled_challenge_still_reaches_the_task_capacity_handler(self):
        from tasks.BondlingFairyland.script_task import ScriptTask as Bond, BondlingNumberMax
        t = self.load(Bond)
        fire = {'I_BALL_FIRE'}
        self.play([fire], (t.I_BALL_FIRE, fire))
        with self.assertRaises(BondlingNumberMax):
            t.run_alone()
        self.assert_done()
        self.assertGreaterEqual(self.now - self.times[0], 6)

    def test_wanted_secret_preserves_chat_and_waits_for_a_real_battle(self):
        from tasks.WantedQuests.script_task import ScriptTask as Wanted
        t = self.load(Wanted)
        t.current_count, t.limit_count = 0, 1
        t._enter_wanted_route = Mock(return_value=True)
        t.run_general_battle = Mock(side_effect=lambda: self.play([{'I_CHECK_SECRET_ZONES'}]))
        fire = {'I_WQSE_FIRE'}
        self.play([fire], (t.I_WQSE_FIRE, *([fire] * 10), {'I_BACK_RED'}),
                  (t.C_SECRET_CHAT, set(), set(), {'I_IN_BATTLE_AUTO'}))
        t.secret(t.I_GOTO_1, 1)
        self.assert_done()
        t.run_general_battle.assert_called_once()
        self.assertGreaterEqual(self.now - self.times[-1], 1)

    def test_single_bondling_blank_does_not_start_a_battle(self):
        from tasks.BondlingFairyland.script_task import ScriptTask as Bond
        t = self.load(Bond)
        self.play([{'I_BALL_FIRE'}], (t.I_BALL_FIRE, set()))
        with self.assertRaises(TransitionTimeout):
            t.run_alone()
        self.assert_done()

    def test_solo_secret_and_wanted_routes_wait_for_battle_after_a_single_submission(self):
        from tasks.Secret.script_task import ScriptTask as Secret
        from tasks.WantedQuests.script_task import ScriptTask as Wanted
        for cls, btn in ((Secret, 'I_SE_FIRE'), (Wanted, 'I_WQC_FIRE')):
            with self.subTest(task=cls.__module__):
                t = self.load(cls)
                fire = {btn}
                self.play([fire], (getattr(t, btn), *([fire] * 12), set(), {'I_IN_BATTLE_AUTO'}))
                if cls is Secret:
                    t.click_battle()
                else:
                    t._enter_wanted_route = Mock(return_value=True)
                    t.run_general_battle = Mock()
                    t.challenge(t.I_GOTO_1, 1)
                    t.run_general_battle.assert_called_once()
                self.assert_done()
                self.assertGreater(self.now - self.times[-1], 3)

    def test_bondling_ball_stops_as_soon_as_summon_panel_is_identified(self):
        from tasks.BondlingFairyland.script_task import ScriptTask
        t = self.load(ScriptTask)
        self.play([{'I_BF_STORE'}], (t.C_STONE_1, {'I_STONE_SURE'}))
        self.assertFalse(t.ball_click(1))
        self.assert_done()

    def test_bondling_waits_for_landing_after_a_single_confirm(self):
        from tasks.BondlingFairyland.script_task import ScriptTask
        t = self.load(ScriptTask)
        t.O_B_STONE_NUMBER = Mock()
        t.O_B_STONE_NUMBER.ocr.return_value = (6, 4, 10)
        t.O_B_SUMMON_BALL_NUMBER = Mock()
        t.O_B_SUMMON_BALL_NUMBER.ocr.side_effect = lambda img: '5' if 5 in img else ''
        panel = {'I_STONE_SURE', 'I_BUY_PLUS'}
        dialog = {'I_UI_SURE'}
        self.play([panel], (t.I_BUY_PLUS, panel, panel, panel | {5}),
                  (t.I_STONE_SURE, dialog), (t.I_UI_SURE, *([dialog] * 8), {'I_BF_STORE'}))
        self.assertTrue(t.run_stone())
        self.assertGreaterEqual(self.now - self.times[-1], 5)
        self.assert_done()

    def test_kitty_farming_stops_waiting_when_selection_is_stable(self):
        from tasks.KittyShop.script_task import ScriptTask
        t = self.load(ScriptTask)
        self.play([{'I_START_FARMING'}], (t.I_START_FARMING, {'I_START_ENSURE'}),
                  (t.I_START_ENSURE, {'I_MAIN_FLAG', 'I_MAIN_SHARE', 'I_START_FARMING'}))
        t._run()
        self.assertLess(self.times[1] - self.times[0], 5)
        self.assert_done()

    def test_area_boss_preserves_difficulty_and_custom_battle(self):
        from tasks.AreaBoss.script_task import ScriptTask
        t = self.load(ScriptTask)
        t.config.area_boss = SimpleNamespace(general_battle=object())
        t.save_image = Mock()
        t.run_general_battle = Mock(return_value=True)
        fight = {'I_FIRE', 'I_BACK_RED', 'I_AB_DIFFICULTY_JI'}
        self.play([{'I_AB_DIFFICULTY_NORMAL'}], (t.I_AB_DIFFICULTY_NORMAL, fight),
                  (t.I_FIRE, *([fight] * 9), {'I_IN_BATTLE_AUTO'}))
        t.switch_difficulty()
        self.assertTrue(t.start_fight())
        t.run_general_battle.assert_called_once_with(t.config.area_boss.general_battle)
        self.assert_done()

    def test_random_wanted_invites_only_on_fresh_panel_frames(self):
        from tasks.WantedQuests.script_task import ScriptTask
        t = self.load(ScriptTask)
        panel = {'I_WQ_INVITE_ENSURE'}
        marked = panel | {'I_WQ_INVITE_SELECTED'}
        self.play([panel], (t.I_WQ_FRIEND_1, panel, *([set()] * 4), marked),
                  (t.I_WQ_FRIEND_2, marked), (t.I_WQ_FRIEND_3, marked),
                  (t.I_WQ_FRIEND_4, marked), (t.I_WQ_FRIEND_5, marked),
                  (t.I_WQ_INVITE_ENSURE, *([marked] * 10), {'I_WQ_PANEL'}))
        self.assertTrue(t._invite_random_rows())
        self.assertGreaterEqual(self.times[1] - self.times[0], 2)
        self.assert_done()

    def test_wanted_invite_must_stop_if_form_disappears(self):
        from tasks.WantedQuests.script_task import ScriptTask
        t = self.load(ScriptTask)
        self.play([{'I_WQ_INVITE_ENSURE'}], (t.I_WQ_FRIEND_1, {'I_WQ_PANEL'}))
        with self.assertRaises(TransitionTimeout):
            t._invite_random_rows()
        self.assert_done()

    def test_wanted_invite_does_not_click_both_columns(self):
        from tasks.WantedQuests.script_task import ScriptTask
        t = self.load(ScriptTask)
        t._open_cooperation_invite = Mock(return_value=True)
        person = SimpleNamespace(ocr_text='好友', box=np.array([[20, 10], [95, 36]]))
        t.O_WQ_INVITE_COLUMN_1 = copy(t.O_WQ_INVITE_COLUMN_1)
        t.O_WQ_INVITE_COLUMN_2 = copy(t.O_WQ_INVITE_COLUMN_2)
        t.O_WQ_INVITE_COLUMN_1.detect_and_ocr = Mock(return_value=[person])
        t.O_WQ_INVITE_COLUMN_2.detect_and_ocr = Mock(return_value=[])
        t.I_WQ_INVITE_SELECTED = copy(t.I_WQ_INVITE_SELECTED)
        t.I_WQ_INVITE_SELECTED.match_all = Mock(return_value=[])
        panel = {'I_WQ_INVITE_ENSURE'}
        self.play([panel], (t.O_WQ_INVITE_COLUMN_1, panel, panel | {'I_WQ_INVITE_SELECTED'}),
                  (t.I_WQ_INVITE_ENSURE, {'I_WQ_PANEL'}))
        self.assertTrue(t.cooperation_invite(t.I_WQ_INVITE_1, '好友'))
        self.assertEqual(t.O_WQ_INVITE_COLUMN_1.keyword, '')
        self.assert_done()

    def test_mystery_shop_empty_name_does_not_advance_or_click_twice(self):
        from tasks.MysteryShop.script_task import ScriptTask
        t = self.load(ScriptTask)
        t.O_MS_FRIEND = Mock()
        t.O_MS_FRIEND.ocr.side_effect = lambda img: next((s for s in ('甲', '乙') if s in img), '')
        old = {'I_MS_NEXT', '甲'}
        self.play([old], (t.I_MS_NEXT, *([old] * 11), set(), {'乙'}, set(), {'乙'}))
        self.assertTrue(t.next_one())
        self.assertGreater(self.now - self.times[0], 4)
        self.assertFalse(t.next_one())
        self.assert_done()

    def test_sharing_dialog_prevents_second_coordinate_click(self):
        t = self.load(Shop)
        self.play([{'I_TT_SHARE2'}], (t.C_C_SHARE2, {'I_UI_SURE'}),
                  (t.I_UI_SURE, {'I_TT_SHARE2'}))
        t._confirm_sharing()
        self.assert_done()

    def test_cannot_submit_unrelated_confirmation_before_sharing(self):
        t = self.load(Shop)
        self.play([{'I_TT_SHARE2', 'I_UI_SURE'}])
        with self.assertRaises(TransitionTimeout):
            t._confirm_sharing()
        self.assertFalse(self.events)

    def test_retreat_reward_can_load_after_the_ranking_title(self):
        from tasks.DemonRetreat.script_task import ScriptTask
        t = self.load(ScriptTask)
        t.save_image = Mock()
        ranking = {'I_RANK_LSIT'}
        self.play([{'I_PRAY'}], (t.I_PRAY, {'I_HUNT'}), (t.I_HUNT, *([ranking] * 7), ranking | {'I_REWARD_ALL'}),
                  (t.I_REWARD_ALL, {'I_UI_REWARD'}), (t.C_UI_REWARD, ranking))
        t._collect_retreat_reward()
        self.assert_done()

    def test_retreat_entry_checks_navigation_and_waits_for_the_hunt_page(self):
        from tasks.DemonRetreat.script_task import ScriptTask
        t = self.load(ScriptTask)
        t.ui_goto_page = Mock(return_value=False)
        self.assertFalse(t.goto_demon_retreat())
        t.ui_goto_page.return_value = True
        self.play([{'I_SHRINE'}], (t.I_SHRINE, {'I_HUNT'}),
                  (t.I_HUNT, {'I_HUNT_CHECK', 'I_QUIT_BACK', 'I_UI_CONFIRM'}),
                  (t.I_QUIT_BACK, {'I_HUNT_CHECK'}))
        self.assertTrue(t.goto_demon_retreat())
        self.assert_done()

    def test_retreat_open_and_confirm_are_separate_single_clicks(self):
        from tasks.DemonRetreat.script_task import ScriptTask
        t = self.load(ScriptTask)
        dialog = {'I_UI_CONFIRM', 'I_QUIT_BACK'}
        panel = {'I_HUNT_CHECK', 'I_OPEN_RETREAT'}
        self.play([panel], (t.I_OPEN_RETREAT, *([panel] * 10), dialog),
                  (t.I_UI_CONFIRM, *([dialog] * 10), {'I_HUNT_CHECK'}))
        self.assertTrue(t._retreat_ready())
        self.assert_done()

    def test_retreat_does_not_accept_an_unexpected_exit_message(self):
        from tasks.DemonRetreat.script_task import ScriptTask
        t = self.load(ScriptTask)
        self.play([{'I_UI_CONFIRM', 'I_QUIT_BACK'}], (t.I_QUIT_BACK, {'I_HUNT_CHECK'}))
        self.assertTrue(t._retreat_ready())
        self.assert_done()


class AuditTest(unittest.TestCase):
    def test_report_source_locations_only_for_reviewable_calls(self):
        from dev_tools.audit_clicks import scan_source
        items = list(scan_source("""
def run(self):
    while True:
        self.click(first)
        sleep(1)
        if self.appear_then_click(second, interval=0.4):
            continue
        self.click(third)
        self.screenshot()
        self.ui_select(other, result)
self.click(ignore)
"""))
        self.assertEqual([r[0] for r in items], [4, 5, 6, 8, 10])
        self.assertIn('循环裸点', items[0][-1])
        self.assertIn('相邻输入', items[0][-1])
        self.assertEqual(items[1][-1], ['固定等待'])
        self.assertIn('短间隔', items[2][-1])
        self.assertNotIn('相邻输入', items[2][-1])
        self.assertNotIn('相邻输入', items[3][-1])
        self.assertEqual(items[4][-1], ['公共策略'])
