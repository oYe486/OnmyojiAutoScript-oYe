"""五阶段交叉回放，覆盖跨步骤时间、残留画面、读数回退和面板遮挡。"""
from unittest.mock import Mock, patch

from dev_tools.test_task_click_cleanup import CleanupReplay
from module.base.ui_transition import TransitionTimeout
from module.exception import GameStuckError
from tasks.Component.GeneralInvite.general_invite import RoomType
from tasks.Component.SwitchSoul.switch_soul import SwitchSoul
from tasks.RichMan.script_task import ScriptTask as Shop


class ClickReviewTest(CleanupReplay):
    def test_reward_dismissal_cannot_borrow_another_ten_seconds(self):
        t = self.setup_task(Shop)
        self.play([{'I_S_CONFIRM_BLACK'}], (t.I_S_CONFIRM_BLACK, set(), set(), set(), {'I_UI_REWARD'}))
        with self.assertRaises(TransitionTimeout):
            t.ui_claim_reward(t.I_S_CONFIRM_BLACK, timeout=2)
        self.assertAlmostEqual(self.now, 102)
        self.assert_done()

    def test_purchase_does_not_open_under_an_old_reward(self):
        t = self.setup_task(Shop)
        self.play([{'I_ME_BLUE', 'I_UI_REWARD'}])
        with self.assertRaises(GameStuckError):
            t.buy_one(t.I_ME_BLUE, t.I_ME_CHECK_BLUE)
        self.assertFalse(self.events)

    def test_late_cancel_does_not_restart_checkout_deadline(self):
        t = self.setup_task(Shop)
        self.play([{'I_ME_CHECK_BLUE'}],
                  (t.C_BUY_ONE, *([set()] * 55), {'I_CANCEL'}))
        with self.assertRaises(TransitionTimeout):
            t._checkout(t.C_BUY_ONE, lambda: t.appear(t.I_ME_CHECK_BLUE))
        self.assertAlmostEqual(self.now, 115)
        self.assert_done()

    def test_late_paid_prompt_does_not_restart_opening_deadline(self):
        t = self.setup_task(Shop)
        self.play([{'I_ME_BLUE'}], (t.I_ME_BLUE, *([set()] * 35), {'I_BUY_RMB'}))
        with patch('tasks.Component.Buy.buy.monotonic', side_effect=lambda: self.now):
            with self.assertRaises(TransitionTimeout):
                t.buy_one(t.I_ME_BLUE, t.I_ME_CHECK_BLUE)
        self.assertAlmostEqual(self.now, 110)
        self.assert_done()

    def test_lottery_stale_count_cannot_authorize_another_draw(self):
        t = self.setup_task()
        t.O_LOTTERY_NUMBER = Mock(ocr=lambda frame: (frame['n'], 3 - frame['n'], 3))
        two = {'I_LOTTERY_BOX_PAGE': True, 'n': 2}
        one = dict(two, n=1)
        self.play([{'I_LOTTERY_BOX'}], (t.I_LOTTERY_BOX, two), (t.S_SWIPE_LOTTERY_BOX, one, one, two))
        with patch('module.base.timer.time.time', side_effect=lambda: self.now), self.assertRaises(TransitionTimeout):
            t.check_lottery_box()
        self.assert_done()

    def test_lottery_cannot_finish_on_an_unrelated_zero_total_pair(self):
        t = self.setup_task()
        t.O_LOTTERY_NUMBER = Mock(ocr=lambda frame: frame['read'])
        panel = {'I_LOTTERY_BOX_PAGE': True, 'read': (2, 1, 3)}
        one = dict(panel, read=(1, 2, 3))
        self.play([{'I_LOTTERY_BOX'}], (t.I_LOTTERY_BOX, panel),
                  (t.S_SWIPE_LOTTERY_BOX, one, one, dict(panel, read=(0, 4, 4))))
        with self.assertRaises(TransitionTimeout):
            t.check_lottery_box()
        self.assert_done()

    def amulets(self):
        t = self.setup_task()
        t.O_BA_AMOUNT_1 = Mock(ocr=Mock(return_value=80))
        t.O_BA_AMOUNT_2 = Mock(ocr=lambda frame: (frame['n'], 10 - frame['n'], 10))
        return t, {'I_BM_CONFIRM': True, 'I_BM_AGAIN': True, 'n': 70}

    def test_amulets_initial_charge_must_be_reflected_before_again(self):
        t, panel = self.amulets()
        self.play([{'I_BM_ENTER'}], (t.I_BM_ENTER, dict(panel, n=80)))
        with self.assertRaises(GameStuckError):
            t._broken_amulet(30)
        self.assert_done()

    def test_amulets_confirmed_balance_cannot_roll_back(self):
        t, panel = self.amulets()
        sixty = dict(panel, n=60)
        self.play([{'I_BM_ENTER'}], (t.I_BM_ENTER, panel), (t.I_BM_AGAIN, sixty, sixty, panel))
        with self.assertRaises(GameStuckError):
            t._broken_amulet(30)
        self.assert_done()

    def test_amulets_reuse_verified_batch_and_recheck_fresh_balance(self):
        t, panel = self.amulets()
        self.play([{'I_BM_ENTER'}], (t.I_BM_ENTER, panel), (t.I_BM_AGAIN, dict(panel, n=60)),
                  (t.I_BM_AGAIN, dict(panel, n=50)), (t.I_BM_CONFIRM, set()))
        t._broken_amulet(30)
        self.assert_done()
        self.assertAlmostEqual(self.times[2] - self.times[1], 1)

    def test_team_start_needs_stable_exit_without_room_button_or_dialog(self):
        t = self.task
        t._room_animation_timer = Mock()
        t._room_member_checks = {}
        t.room_has_members = Mock(return_value=True)
        room = {'I_GI_IN_ROOM', 'I_FIRE'}
        self.play([room], (t.I_FIRE, set(), room, {'I_FIRE'}, {'I_FIRE'}, {'I_UI_SURE'}, {'I_UI_REWARD'}, set()))
        self.assertTrue(t.click_fire(RoomType.NORMAL_3, required=2))
        self.assertAlmostEqual(self.now - self.times[0], 2)
        t.room_has_members.assert_called_once_with(RoomType.NORMAL_3, 2)
        self.assert_done()

    def test_room_creation_and_its_prompt_wait_for_overlays(self):
        t = self.task
        self.play([{'I_ENSURE_PRIVATE'}])
        t.ensure_private()
        create = {'I_ENSURE_PRIVATE', 'I_CREATE_ENSURE'}
        prompt = {'I_UI_SURE'}
        start = self.now
        self.play([create, create | {'I_UI_REWARD'}, create],
                  (t.I_CREATE_ENSURE, prompt, prompt, prompt | {'I_UI_REWARD'}, prompt),
                  (t.I_UI_SURE, {'I_GI_IN_ROOM'}))
        self.assertTrue(t.create_ensure(confirm_prompt=True))
        self.assertEqual(self.times, [start + 1, start + 2.25])
        self.assert_done()

    def test_missing_room_marker_with_fire_still_present_cannot_start_or_retry(self):
        t = self.task
        t._room_animation_timer = Mock()
        t._room_member_checks = {}
        t.room_has_members = Mock(return_value=True)
        self.play([{'I_GI_IN_ROOM', 'I_FIRE'}], (t.I_FIRE, {'I_FIRE'}))
        with self.assertRaises(GameStuckError):
            t.click_fire(RoomType.NORMAL_5)
        self.assertAlmostEqual(self.now, 115)
        self.assert_done()

    def test_soul_warning_takes_priority_over_confirm(self):
        t = self.load(SwitchSoul)
        t._group_selected = Mock(return_value=True)
        group = {'I_SOU_TEAM_PRESENT', 'I_SOU_SWITCH_1'}
        self.play([group], (t.I_SOU_SWITCH_1, {'I_UI_SURE', 'I_CHECK_BLOCK'}))
        with patch('tasks.Component.SwitchSoul.switch_soul.monotonic', side_effect=lambda: self.now):
            with self.assertRaises(GameStuckError):
                t._equip_soul((1, None, None), number=1)
        self.assert_done()

    def test_soul_entry_resets_under_rewards_and_preserves_timing_switch(self):
        t = self.load(SwitchSoul)
        t.config.script.anti_ban.click_timing_enable = False
        records = {'I_CHECK_RECORDS', 'I_SOUL_PRESET'}
        self.play([records, records | {'I_UI_REWARD'}, records],
                  (t.I_SOUL_PRESET, {'I_SOU_TEAM_PRESENT'}))
        with patch('tasks.Component.SwitchSoul.switch_soul.monotonic', side_effect=lambda: self.now):
            t.click_preset()
        self.assertEqual(self.times, [101])
        self.assert_done()
