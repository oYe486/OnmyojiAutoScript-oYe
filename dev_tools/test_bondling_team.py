"""契灵组队及公共邀请的截图回放。只使用虚拟时钟、临时任务和本地样图。"""
from datetime import datetime, time, timedelta
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

import cv2
import numpy as np

from dev_tools.test_task_click_feedback import Replay
from module.config.schedule_planner import plan_next
from module.exception import GameStuckError, TaskEnd
from tasks.BondlingFairyland.config import BondlingFairyland, UserStatus
from tasks.BondlingFairyland.script_task import ScriptTask as Bondling
from tasks.Component.GeneralInvite.config_invite import InviteNumber
from tasks.Component.GeneralInvite.general_invite import RoomType
from tasks.GameUi.page import page_bondling_fairyland, page_main
from tasks.Orochi.script_task import ScriptTask as Orochi


ROOM = {'I_GI_IN_ROOM'}
POPUP = ROOM | {'I_ALREADY_IN_TEAM_POPUP', 'I_FIRE', 'I_I_ACCEPT', 'I_UI_SURE'}
ACCEPT = {'I_I_ACCEPT'}
BATTLE = {'I_IN_BATTLE_AUTO'}
DISBANDED = {'I_CHECK_BONDLING_FAIRYLAND'}
SUCCESS = call(task='BondlingFairyland', finish=True, success=True)
FAILURE = call(task='BondlingFairyland', finish=False, success=False)


class TeamPopupImageTest(unittest.TestCase):
    def test_real_room_is_visible_behind_popup_but_cannot_authorize_input(self):
        def read(name):
            path = Path(__file__).resolve().parents[1] / 'tests' / 'assets' / f'{name}_1280x720.png'
            frame = cv2.imdecode(np.fromfile(str(path), np.uint8), cv2.IMREAD_COLOR)
            return cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)

        popup = read('orochi_already_in_team_popup')
        other = read('chess_exit_ui')
        for cls in (Bondling, Orochi):
            with self.subTest(cls=cls):
                task = cls.__new__(cls)
                task.device = SimpleNamespace(image=popup)
                task.click = Mock()
                self.assertTrue(task.appear(task.I_GI_IN_ROOM))
                self.assertTrue(task.team_popup_visible())
                self.assertFalse(task.is_in_room(False))
                self.assertFalse(task.check_then_accept())
                self.assertFalse(task.check_and_invite())
                task.click.assert_not_called()
                task.device.image = other
                self.assertFalse(task.team_popup_visible())


class BondlingTeamTest(Replay):
    def setUp(self):
        super().setUp()
        self.t = t = self.load(Bondling)
        self.cfg = t.config.bondling_fairyland = BondlingFairyland()
        self.cfg.bondling_config.user_status = UserStatus.MEMBER
        self.cfg.invite_config.wait_time = time(second=10)
        t.current_count, t.limit_count = 0, 1
        t.start_time = datetime.now()
        t.device.detect_record = {'existing'}
        t.device.stuck_record_add = Mock(side_effect=lambda marker: t.device.detect_record.add(marker))
        t.device.stuck_record_clear = Mock(side_effect=AssertionError('不允许清空设备保护'))
        t.device.click_record_clear = Mock()
        t.ui_goto_page = Mock()
        t.set_next_run = Mock()
        t.push_notify = Mock()
        t.exit_room = Mock()
        t.run_general_battle = Mock()
        t.check_take_over_battle = Mock()

    def finish(self, method, expected):
        with self.assertRaises(TaskEnd):
            method()
        self.assertEqual(self.t.set_next_run.call_args_list, [expected])
        self.assertEqual(self.t.device.detect_record, {'existing'})
        self.assert_done()

    def test_one_accept_timeout_does_not_claim_entry_or_end_task(self):
        self.play([ACCEPT], (self.t.I_I_ACCEPT, set()))
        self.frame()
        start = self.now
        self.assertFalse(self.t.check_then_accept())
        self.assertEqual(self.now - start, 5)
        self.assert_done()
        self.t.push_notify.assert_not_called()
        self.t.set_next_run.assert_not_called()

    def test_persistent_acceptance_does_not_resubmit_after_attempt_expires(self):
        self.cfg.invite_config.wait_time = time(second=16)
        self.play([ACCEPT], (self.t.I_I_ACCEPT, ACCEPT))
        self.finish(self.t.run_member, FAILURE)
        self.assertEqual(self.events, ['I_I_ACCEPT'])
        self.assertEqual(self.now, 116)
        self.t.push_notify.assert_called_once()

    def test_new_invitation_after_previous_one_disappears_can_be_accepted(self):
        self.play([ACCEPT], (self.t.I_I_ACCEPT, *([ACCEPT] * 20), set(), ACCEPT),
                  (self.t.I_I_ACCEPT, ROOM, DISBANDED))
        self.finish(self.t.run_member, SUCCESS)
        self.assertEqual(self.events, ['I_I_ACCEPT', 'I_I_ACCEPT'])
        self.t.push_notify.assert_not_called()

    def test_unconfirmed_accept_can_recover_then_battle_and_finish(self):
        self.play([ACCEPT], (self.t.I_I_ACCEPT, *([set()] * 19), ROOM, BATTLE, ROOM, DISBANDED))
        self.finish(self.t.run_member, SUCCESS)
        self.t.push_notify.assert_not_called()
        self.t.run_general_battle.assert_called_once()
        self.t.ui_goto_page.assert_called_once_with(page_main)

    def test_popup_and_invitation_share_member_deadline_without_role_switch(self):
        self.cfg.bondling_config.user_status = UserStatus.handoff2
        self.cfg.invite_config.wait_time = time(second=3)
        self.play([ACCEPT], (self.t.I_I_ACCEPT, POPUP))
        self.finish(self.t.run_member, FAILURE)
        self.assertEqual(self.now, 103)
        self.t.push_notify.assert_called_once()
        self.t.run_general_battle.assert_not_called()
        self.t.exit_room.assert_not_called()
        self.t.ui_goto_page.assert_not_called()

    def test_room_wait_does_not_restart_after_slow_invitation_or_click_popup(self):
        self.cfg.invite_config.wait_time = time(second=4)
        self.play([set()] * 8 + [ROOM, POPUP | DISBANDED | BATTLE])
        self.finish(self.t.run_member, FAILURE)
        self.assertEqual(self.now, 104)
        self.t.push_notify.assert_called_once()
        self.t.exit_room.assert_not_called()
        self.t.run_general_battle.assert_not_called()

    def test_late_popup_clears_only_then_allows_battle(self):
        self.play([ROOM, POPUP | BATTLE, POPUP | DISBANDED, BATTLE])
        self.assertTrue(self.t.wait_battle(time(second=4)))
        self.assertEqual(self.now, 101)
        self.assertFalse(self.events)

    def test_repeated_false_battle_signals_do_not_refresh_deadline(self):
        self.t.check_take_over_battle.return_value = None
        self.play([BATTLE])
        self.finish(self.t.run_member, FAILURE)
        self.assertEqual(self.now, 110)
        self.t.push_notify.assert_called_once()

    def test_instant_start_during_accept_takes_over_even_after_loss(self):
        self.t.check_take_over_battle.return_value = False
        self.play([ACCEPT, BATTLE] + [set()] * 37 + [ROOM, DISBANDED])
        self.finish(self.t.run_member, SUCCESS)
        self.t.check_take_over_battle.assert_called_once_with(False, config=None)
        self.t.run_general_battle.assert_not_called()

    def test_stuck_detection_exception_propagates_without_schedule(self):
        self.t.screenshot = Mock(side_effect=GameStuckError('设备无进展'))
        with self.assertRaises(GameStuckError):
            self.t.run_member()
        self.t.set_next_run.assert_not_called()
        self.assertEqual(self.t.device.detect_record, {'existing'})

    def test_failed_capture_text_is_passive_and_abandon_still_works(self):
        status = {'I_BATTLE_FAIL'}
        self.t.random_click_swipt = Mock()
        self.t.get_random_reward_action = Mock(return_value=self.t.C_CAP_SUCCESS)
        self.play([status] * 30 + [status | {'I_BATTLE_FAIL_ABANDON'}],
                  (self.t.I_BATTLE_FAIL_ABANDON, status, {'I_REWARD'}),
                  (self.t.I_REWARD, status, set()))
        self.assertFalse(self.t.battle_wait(True))
        self.t.random_click_swipt.assert_not_called()
        self.assert_done()

    def test_private_selection_creation_and_late_room_confirm_once(self):
        t = self.t
        panel = {'I_CREATE_TEAM', 'I_ENSURE_PRIVATE_FALSE'}
        private = {'I_CREATE_TEAM', 'I_ENSURE_PRIVATE'}
        t.O_B_BALL_NUMBER = Mock()
        t.O_B_BALL_NUMBER.ocr.return_value = (5, 94, 99)
        self.play([{'I_BALL_HELP'}],
                  (t.I_BALL_HELP, POPUP, panel),
                  (t.I_ENSURE_PRIVATE_FALSE, private),
                  (t.I_CREATE_TEAM, *([private] * 10), POPUP, ROOM, ROOM))
        self.assertTrue(t._prepare_team_room(True))
        self.assert_done()
        self.assertIsNone(t._room_visibility)

    def test_unconfirmed_creation_never_retries_or_invites(self):
        t = self.t
        t.run_invite = Mock()
        private = {'I_CREATE_TEAM', 'I_ENSURE_PRIVATE'}
        self.play([private], (t.I_CREATE_TEAM, private))
        self.finish(t.run_leader, FAILURE)
        self.assertLessEqual(self.now, 115.25)
        t.run_invite.assert_not_called()
        t.push_notify.assert_called_once()

    def test_failed_private_selection_cannot_create(self):
        self.t.ensure_private = Mock(return_value=False)
        self.t.create_ensure = Mock()
        self.play([{'I_CREATE_TEAM', 'I_UI_SURE', 'I_BALL_HELP'}])
        self.finish(self.t.run_leader, FAILURE)
        self.t.create_ensure.assert_not_called()

    def test_initial_repeated_and_final_invite_failure_prevent_handoff(self):
        self.cfg.bondling_config.user_status = UserStatus.handoff1
        t = self.t
        t._prepare_team_room = Mock(return_value=True)
        t.run_member = Mock()
        t.run_invite = Mock(return_value=False)
        self.finish(t.run_leader, FAILURE)
        t.run_general_battle.assert_not_called()
        for final in (False, True):
            t.set_next_run.reset_mock()
            t.current_count = 0
            t.run_invite.side_effect = [True, False]

            def play_once():
                t.current_count += int(final)
                return False

            t.run_general_battle.side_effect = play_once
            self.finish(t.run_leader, FAILURE)
            self.assertEqual(t.run_invite.call_args.kwargs, dict(is_first=False, is_over=not final))
        t.run_member.assert_not_called()
        t.ui_goto_page.assert_not_called()

    def test_successful_handoff_after_last_capture_loss_never_fires_again(self):
        self.cfg.bondling_config.user_status = UserStatus.handoff1
        t = self.t
        t._prepare_team_room = Mock(return_value=True)
        t.run_invite = Mock(return_value=True)
        t.run_member = Mock()

        def lose():
            t.current_count += 1
            return False

        t.run_general_battle.side_effect = lose
        with patch('tasks.BondlingFairyland.script_task.sleep') as pause:
            self.finish(t.run_leader, SUCCESS)
        pause.assert_called_once_with(3)
        t.run_member.assert_called_once()
        self.assertEqual(t.current_count, 0)
        t.run_general_battle.assert_called_once()
        self.assertEqual(t.run_invite.call_args.kwargs, dict(is_first=False, is_over=False))
        self.assertEqual(t.ui_goto_page.call_args_list, [call(page_bondling_fairyland), call(page_main)])

    def test_leader_time_limit_after_capture_loss_is_normal_completion(self):
        self.cfg.bondling_config.user_status = UserStatus.LEADER
        t = self.t
        t._prepare_team_room = Mock(return_value=True)
        t.run_invite = Mock(return_value=True)

        def lose():
            t.start_time -= timedelta(hours=1)
            return False

        t.run_general_battle.side_effect = lose
        self.finish(t.run_leader, SUCCESS)
        t.run_invite.assert_called_once()
        t.run_general_battle.assert_called_once()
        t.push_notify.assert_not_called()

    def test_confirmed_disband_returns_control_to_second_leader_without_rescheduling(self):
        self.cfg.bondling_config.user_status = UserStatus.handoff2
        self.play([ROOM, POPUP | DISBANDED, set(), DISBANDED])
        self.t.run_member()
        self.assertEqual(self.now, 101)
        self.t.set_next_run.assert_not_called()
        self.t.push_notify.assert_not_called()
        self.t.run_general_battle.assert_not_called()

    def test_leader_room_entry_obeys_wait_limit_even_with_popup(self):
        t = self.t
        t.invite_friends = Mock()
        self.play([POPUP])
        self.assertFalse(t.run_invite(self.cfg.invite_config, is_first=True))
        self.assertEqual(self.now, 110)
        t.invite_friends.assert_not_called()
        t.push_notify.assert_called_once()

    def test_handoff_requires_fresh_occupancy_after_popup_and_never_fires(self):
        t = self.t
        t.__dict__['room_type'] = RoomType.NORMAL_2
        t._room_animation_timer = Mock()
        t._room_member_checks = {}
        full = ROOM | {'I_FIRE'}
        self.play([full, full, POPUP, full, full, full])
        self.assertTrue(t.run_invite(self.cfg.invite_config, is_over=False))
        self.assertEqual(self.now, 101.5)
        self.assertFalse(self.events)

    def test_leader_does_not_spend_new_budget_on_first_friend_or_retries(self):
        t = self.t
        t.__dict__['room_type'] = RoomType.NORMAL_2
        t.invite_friend = Mock(side_effect=lambda *a, **k: setattr(self, 'now', self.now + 11))
        self.cfg.invite_config.invite_number = InviteNumber.TWO
        self.play([ROOM])
        self.assertFalse(t.run_invite(self.cfg.invite_config, is_first=True))
        t.invite_friend.assert_not_called()
        t.__dict__['room_type'] = RoomType.NORMAL_3
        self.assertFalse(t.run_invite(self.cfg.invite_config, is_first=True))
        t.invite_friend.assert_called_once()
        self.assertFalse(self.events)

    def test_leader_retry_interval_and_total_budget_include_initial_invitation(self):
        t = self.t
        t.__dict__['room_type'] = RoomType.NORMAL_2
        self.cfg.invite_config.wait_time = time(second=42)
        for first, expected in ((True, [0.25, 20.25, 40.25]), (False, [30.25])):
            with self.subTest(first=first):
                self.now = 100.
                calls = []
                self.play([ROOM | {'I_ADD_1', 'I_FIRE'}])
                t.invite_friends = Mock(side_effect=lambda *a, **kw: calls.append(self.now - 100))
                t.push_notify.reset_mock()
                self.assertFalse(t.run_invite(self.cfg.invite_config, is_first=first))
                self.assertEqual(calls, expected)
                self.assertEqual(self.now, 142.)
                t.push_notify.assert_called_once()

    def test_real_invite_timeout_sets_one_failure_interval_and_no_handoff(self):
        t = self.t
        self.cfg.bondling_config.user_status = UserStatus.handoff1
        self.cfg.scheduler.failure_interval = timedelta(minutes=8)
        t.__dict__['room_type'] = RoomType.NORMAL_2
        t._prepare_team_room = Mock(return_value=True)
        t.run_member = Mock()
        t.invite_friends = Mock()
        self.play([ROOM | {'I_ADD_1', 'I_FIRE'}])
        t.set_next_run = Bondling.set_next_run.__get__(t)
        t.config.task_delay = Mock()
        with self.assertRaises(TaskEnd):
            t.run_leader()
        t.config.task_delay.assert_called_once()
        request = t.config.task_delay.call_args
        self.assertEqual(request.args, ('BondlingFairyland',))
        now = request.kwargs['start_time']
        plan = plan_next('bondling_fairyland', self.cfg, now, success=request.kwargs['success'])
        self.assertEqual(plan.next_run, now + timedelta(minutes=8))
        t.push_notify.assert_called_once()
        t.run_member.assert_not_called()
        t.run_general_battle.assert_not_called()

    def test_accept_click_preserves_long_wait_without_disabling_device_protection(self):
        t = self.t
        t.device.detect_record.add('BATTLE_STATUS_S')
        def click(_):
            t.device.detect_record.clear()

        def start(_):
            self.assertIn('BATTLE_STATUS_S', t.device.detect_record)
            return False

        self.play([ACCEPT, ACCEPT, ROOM])
        t.click = click
        t._wait_for_team_start = start
        with self.assertRaises(TaskEnd):
            t.run_member()
        self.assertEqual(t.device.detect_record, {'BATTLE_STATUS_S'})
        self.assertEqual(t.set_next_run.call_args_list, [SUCCESS])

    def test_party_popup_during_challenge_cannot_confirm_departure(self):
        t = self.t
        t._room_animation_timer = Mock()
        t.room_has_members = Mock(return_value=True)
        self.play([ROOM | {'I_FIRE'}], (t.I_FIRE, {'I_ALREADY_IN_TEAM_POPUP'}))
        with self.assertRaisesRegex(GameStuckError, '未确认离开房间'):
            t.click_fire(RoomType.NORMAL_2)
        self.assertEqual(self.events, ['I_FIRE'])

    def load_orochi(self):
        t = self.load(Orochi)
        t.config.orochi = SimpleNamespace(invite_config=self.cfg.invite_config, general_battle_config=object())
        t.device.detect_record = set()
        t.device.stuck_record_add = t.device.detect_record.add
        t.push_notify = Mock()
        t.run_general_battle = Mock()
        t.check_pet_reward = Mock(return_value=False)
        t.current_count, t.limit_count = 0, 1
        t.start_time, t.limit_time = datetime.now(), timedelta(minutes=5)
        return t

    def test_orochi_popup_over_room_never_authorizes_reward_or_battle(self):
        t = self.load_orochi()
        self.play([POPUP])
        self.assertFalse(t.run_member())
        self.assertEqual(self.now, 110)
        t.push_notify.assert_called_once()
        t.check_pet_reward.assert_not_called()
        t.run_general_battle.assert_not_called()
        self.assertEqual(t.device.detect_record, set())

    def test_orochi_late_room_shares_deadline_and_returns_failure(self):
        t = self.load_orochi()
        self.play([set()] * 20 + [ROOM, POPUP])
        self.assertFalse(t.run_member())
        self.assertEqual(self.now, 110)
        t.push_notify.assert_called_once()
        t.run_general_battle.assert_not_called()

    def test_orochi_transient_blank_waits_for_real_battle_and_respects_limit(self):
        t = self.load_orochi()
        t.run_general_battle.side_effect = lambda **kwargs: setattr(t, 'current_count', 1)
        self.play([ROOM, POPUP, set(), set(), BATTLE, ROOM])
        self.assertTrue(t.run_member())
        self.assertEqual(self.now, 101.5)
        t.run_general_battle.assert_called_once_with(config=t.config.orochi.general_battle_config)
        t.push_notify.assert_not_called()
