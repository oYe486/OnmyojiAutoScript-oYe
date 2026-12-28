"""御魂新版结算的本地截图、虚拟时钟及任务交接回放，不连接设备。"""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

import cv2
import numpy as np

from dev_tools.test_task_click_feedback import Replay
from module.exception import GameStuckError, TaskEnd
from tasks.Orochi.config import Layer, Orochi, Plan, UserStatus
from tasks.Orochi.script_task import ScriptTask
from tasks.Pets.script_task import ScriptTask as Pets
from tasks.TrueOrochi.script_task import ScriptTask as TrueOrochi


TAP = {'I_TAP_CONTINUE'}
BUFF = {'I_SETTLEMENT_SOUL_BUFF'}
GHOST = {'I_GREED_GHOST'}
BAG = {'I_REWARD'}
FULL = {'I_SOUL_FULL_ENSURE'}
CLOSE = {'I_BACK_RED'}
BATTLE = {'I_IN_BATTLE_AUTO'}
BLANK = set()
MARKER = 'BATTLE_STATUS_S'


class OrochiSettlementTest(Replay):
    def setUp(self):
        super().setUp()
        for clock in (patch('tasks.Orochi.script_task.monotonic', lambda: self.now),
                      patch('module.base.timer.time', SimpleNamespace(time=lambda: self.now))):
            clock.start()
            self.addCleanup(clock.stop)

    def battle(self, cls=ScriptTask):
        t = self.load(cls)
        t.current_count = 1
        t.device.detect_record = {'other'}
        t.device.stuck_record_add = Mock(side_effect=t.device.detect_record.add)
        t.device.click_record_clear = Mock()
        t.get_random_reward_action = Mock(return_value=t.C_REWARD_LEFT)
        t.random_click_swipt = Mock()
        t.push_notify = Mock()
        t.set_next_run = Mock()
        return t

    def test_real_new_settlement_prefers_matched_text_even_when_old_icons_match(self):
        t = self.battle()
        del t.appear  # 使用项目实际的模板匹配和随机落点。
        path = Path(__file__).resolve().parents[1] / 'tests/assets/orochi_settlement_new_fallback_1280x720.png'
        frame = cv2.cvtColor(cv2.imdecode(np.fromfile(str(path), np.uint8), cv2.IMREAD_COLOR), cv2.COLOR_BGR2RGB)
        t.device.image = frame
        for image in (t.I_GREED_GHOST, t.I_SETTLEMENT_SOUL_BUFF, t.I_TAP_CONTINUE,
                      t.I_REWARD_GOLD, t.I_REWARD_STATISTICS):
            self.assertTrue(t.appear(image), image.name)
        frames = iter([frame] + [np.zeros_like(frame)] * 6)
        t.screenshot = Mock(side_effect=lambda: setattr(t.device, 'image', next(frames)))
        t.device.click = Mock()
        self.assertTrue(t._battle_wait(True))
        self.assertEqual(t.screenshot.call_count, 7)
        t.device.click.assert_called_once()
        coords = t.device.click.call_args.kwargs
        self.assertEqual(coords['control_name'], 'I_TAP_CONTINUE')
        x, y, w, h = t.I_TAP_CONTINUE.roi_front
        self.assertTrue(x <= coords['x'] < x + w and y <= coords['y'] < y + h <= 720)
        t.get_random_reward_action.assert_not_called()
        t.random_click_swipt.assert_not_called()

    def test_buff_and_ghost_never_replace_missing_text_even_after_five_blank_frames(self):
        t = self.battle()
        partial = BUFF | GHOST | {'I_REWARD_GOLD', 'I_REWARD_STATISTICS'}
        self.play([partial] * 9 + [TAP | partial],
                  (t.I_TAP_CONTINUE, *([BLANK] * 5), *([partial] * 9), TAP),
                  (t.I_TAP_CONTINUE, BLANK))
        self.assertTrue(t._battle_wait(True))
        self.assert_done()
        self.assertEqual(self.times, [102.5, 106.25])
        self.assertEqual(self.now, 107.75)
        t.get_random_reward_action.assert_not_called()
        t.random_click_swipt.assert_not_called()
        t.device.stuck_record_add.assert_called_once_with(MARKER)
        t.device.click_record_clear.assert_called_once()
        self.assertEqual(t.device.detect_record, {'other'})

    def test_tap_throttle_rechecks_every_frame_and_does_not_count_visible_text_as_clear(self):
        t = self.battle()
        self.play([TAP], (t.I_TAP_CONTINUE, BUFF, TAP), (t.I_TAP_CONTINUE, BLANK))
        self.assertTrue(t.battle_wait(False))
        self.assert_done()
        self.assertGreaterEqual(self.times[1] - self.times[0], 1.5)
        self.assertEqual(self.now - self.times[-1], 1.5)

    def test_old_icons_during_text_dropout_need_fresh_confirmation(self):
        for icon in ('I_GREED_GHOST', 'I_REWARD_GOLD', 'I_REWARD_STATISTICS'):
            with self.subTest(icon=icon):
                t = self.battle()
                self.play([TAP], (t.I_TAP_CONTINUE, *([{icon}] * 5), TAP), (t.I_TAP_CONTINUE, BLANK))
                self.assertTrue(t.battle_wait(False))
                self.assert_done()
                t.get_random_reward_action.assert_not_called()

    def test_followup_gold_or_statistics_can_persist_after_the_continue_screen(self):
        for icon in ('I_REWARD_GOLD', 'I_REWARD_STATISTICS'):
            with self.subTest(icon=icon):
                t = self.battle()
                self.play([TAP], (t.I_TAP_CONTINUE, {icon}), (getattr(t, icon), BLANK))
                self.assertTrue(t.battle_wait(False))
                self.assert_done()
                self.assertGreaterEqual(self.times[-1] - self.times[-2], 1.5)

    def test_followup_ghost_and_bag_share_legacy_reward_interval(self):
        t = self.battle()
        self.play([TAP], (t.I_TAP_CONTINUE, *([BLANK] * 5), GHOST),
                  (t.C_REWARD_LEFT, BAG, {'I_REWARD_GOLD'}, {'I_REWARD_STATISTICS'}, BAG),
                  (t.I_REWARD, BLANK))
        self.assertTrue(t._battle_wait(False))
        self.assert_done()
        self.assertEqual(self.times[1] - self.times[0], 3.)
        self.assertGreaterEqual(self.times[2] - self.times[1], 1.5)
        self.assertEqual(self.now - self.times[-1], 1.5)

    def test_ghost_must_be_rechecked_and_pets_keeps_longer_wait(self):
        for cls, wait in ((ScriptTask, 1.5), (TrueOrochi, 1.5), (Pets, 2.)):
            with self.subTest(cls=cls):
                t = self.battle(cls)
                self.play([GHOST, BLANK, GHOST], (t.C_REWARD_LEFT, BLANK))
                start = self.now
                self.assertTrue(t._battle_wait(False))
                self.assert_done()
                self.assertEqual(self.times[-1] - start, 0.75 + wait)
                self.assertEqual(self.now - self.times[-1], 1.5)

    def test_ghost_animation_can_be_taken_over_by_text_or_ordinary_reward(self):
        t = self.battle()
        self.play([GHOST, GHOST, GHOST | TAP], (t.I_TAP_CONTINUE, BAG), (t.I_REWARD, BLANK))
        self.assertTrue(t.battle_wait(False))
        self.assert_done()
        self.assertEqual(self.times, [100.75, 101.])

    def test_late_popup_blocks_reward_and_first_choice_decrements_once(self):
        t = self.battle()
        self.play([CLOSE, FULL, GHOST, CLOSE], (t.I_BACK_RED, *([TAP | CLOSE] * 8), TAP),
                  (t.I_TAP_CONTINUE, *([BLANK] * 5), FULL),
                  (t.I_SOUL_FULL_ENSURE, BAG | FULL, BAG),
                  (t.I_REWARD, BLANK))
        self.assertTrue(t.battle_wait(False))
        self.assert_done()
        self.assertEqual(self.times[:2], [101., 103.25])
        self.assertEqual(t.current_count, 0)
        t.push_notify.assert_called_once_with('御魂溢出')
        t.set_next_run.assert_called_once()
        self.assertEqual(t.set_next_run.call_args.kwargs['task'], 'SoulsTidy')
        self.assertEqual(self.now - self.times[-1], 1.5)

    def test_overflow_is_handled_during_legacy_reward_without_repeated_notification(self):
        t = self.battle()
        t.current_count = 2
        self.play([BAG | CLOSE, BAG], (t.I_REWARD, FULL | GHOST),
                  (t.I_SOUL_FULL_ENSURE, *([BLANK] * 5), FULL | TAP),
                  (t.I_SOUL_FULL_ENSURE, TAP), (t.I_TAP_CONTINUE, BLANK))
        self.assertTrue(t.battle_wait(False))
        self.assert_done()
        self.assertEqual(t.current_count, 2)
        t.push_notify.assert_called_once_with('御魂溢出')
        t.set_next_run.assert_called_once()

    def test_only_confirmed_battle_can_dispatch_random_action_and_win_alone_cannot_finish(self):
        t = self.battle()
        self.play([BLANK, BATTLE, BATTLE | {'I_UI_SURE'}, {'I_WIN'}],
                  (t.I_WIN, *([BLANK] * 8), TAP | {'I_UI_SURE'}, TAP | {'I_ALREADY_IN_TEAM_POPUP'}, TAP),
                  (t.I_TAP_CONTINUE, *([BLANK] * 5), BATTLE, BLANK))
        self.assertTrue(t.battle_wait(True))
        self.assert_done()
        self.assertEqual(self.times, [101., 103.75])
        self.assertEqual(self.now - self.times[-1], 3.)
        t.random_click_swipt.assert_called_once_with()

    def test_handoff_does_not_click_next_invitation_treasure_or_room_close(self):
        for page in ('I_UI_SURE', 'I_I_ACCEPT', 'I_PET_PRESENT', 'I_GI_IN_ROOM', 'I_COMMON_FIRE'):
            with self.subTest(page=page):
                t = self.battle()
                self.play([TAP], (t.I_TAP_CONTINUE, CLOSE | {page, 'I_REWARD_GOLD'}))
                self.assertTrue(t.battle_wait(False))
                self.assert_done()
                self.assertEqual(self.now - self.times[-1], 1.5)
                self.assertEqual(t.current_count, 1)

    def test_unrelated_dialog_cannot_authorize_selection_or_overflow_through_it(self):
        t = self.battle()
        self.play([TAP | CLOSE | {'I_UI_SURE'}, GHOST | FULL | {'I_ALREADY_IN_TEAM_POPUP'}, TAP],
                  (t.I_TAP_CONTINUE, BLANK))
        self.assertTrue(t.battle_wait(False))
        self.assert_done()
        self.assertEqual(self.times, [100.75])
        self.assertEqual(t.current_count, 1)
        t.push_notify.assert_not_called()
        t.set_next_run.assert_not_called()

    def test_defeat_has_priority_even_after_five_clear_frames_and_pets_stays_silent(self):
        for cls in (ScriptTask, Pets):
            with self.subTest(cls=cls):
                t = self.battle(cls)
                t.ui_click_until_disappear = Mock()
                self.play([BAG], (t.I_REWARD, *([BLANK] * 5), TAP | {'I_FALSE'}))
                self.assertFalse(t.battle_wait(False))
                self.assert_done()
                t.ui_click_until_disappear.assert_called_once_with(t.I_FALSE)
                self.assertEqual(t.push_notify.call_count, int(cls is ScriptTask))
                t.set_next_run.assert_not_called()

    def test_timeout_never_clicks_or_reports_success_without_a_reward(self):
        for frame in (BLANK, BUFF, GHOST | BUFF):
            with self.subTest(frame=frame):
                t = self.battle()
                t.device.detect_record.add(MARKER)
                self.now = 100.
                self.play([GHOST, BLANK, frame])

                def screenshot():
                    if self.now >= 145:
                        t.device.detect_record.discard(MARKER)
                        raise GameStuckError('设备卡死检测')
                    self.frame()

                t.screenshot = screenshot
                with patch('tasks.Orochi.script_task.logger.warning') as warning, \
                        patch('tasks.Orochi.script_task.random.uniform', return_value=37) as draw, \
                        self.assertRaisesRegex(GameStuckError, '设备卡死检测'):
                    t._battle_wait(True)
                draw.assert_called_once_with(35, 40)
                warning.assert_called_once()
                self.assertIn('未知', warning.call_args.args[0])
                self.assertEqual(t.device.detect_record, {'other', MARKER})
                t.get_random_reward_action.assert_not_called()
                t.random_click_swipt.assert_not_called()
                t.set_next_run.assert_not_called()

    def test_each_battle_draws_once_and_late_reward_still_uses_text(self):
        t = self.battle()
        t.config.orochi = Orochi(next_day_orochi_config={'layer': Layer.ELEVEN})
        self.play([BLANK] * 88 + [TAP], (t.I_TAP_CONTINUE, BLANK))
        with patch('tasks.Orochi.script_task.random.uniform', side_effect=[20, 38]) as draw, \
                patch('tasks.Orochi.script_task.logger.warning') as warning:
            self.assertTrue(t._battle_wait(True))
            self.assert_done()
            t.config.orochi.next_day_orochi_config.layer = Layer.TWELVE
            self.play([TAP], (t.I_TAP_CONTINUE, BLANK))
            self.assertTrue(t._battle_wait(True))
            self.assert_done()
        self.assertEqual(draw.call_args_list, [call(18, 22), call(35, 40)])
        warning.assert_called_once()
        self.assertIn('悲鸣', warning.call_args.args[0])
        self.assertEqual(self.times[0], 122.25)
        t.random_click_swipt.assert_not_called()

    def test_layer_boundaries_and_fixed_ten_do_not_use_unrelated_config(self):
        t = self.battle()
        with patch('tasks.Orochi.script_task.random.uniform') as draw:
            for index, layer in enumerate(Layer, 1):
                t._orochi_active_layer = layer.value
                t._settlement_diagnostic()
                bounds = (18, 22) if index <= 11 else (35, 40)
                draw.assert_called_with(*bounds)
            t._orochi_active_layer = '未识别'
            t._settlement_diagnostic()
            draw.assert_called_with(35, 40)
            for cls in (Pets, TrueOrochi):
                t = self.battle(cls)
                t.config.orochi = Orochi(next_day_orochi_config={'layer': Layer.THIRTEEN})
                self.assertEqual(t._settlement_diagnostic()[0], Layer.TEN.value)
                draw.assert_called_with(18, 22)

    def test_all_roles_keep_active_preset_layer_and_unified_schedule_on_reload(self):
        for role in UserStatus:
            with self.subTest(role=role):
                t = self.battle()
                t.config.orochi = Orochi(next_day_orochi_config={'plan': Plan.TWELVE50},
                                         orochi_config={'user_status': role, 'soul_buff_enable': False})
                t.config.true_orochi = SimpleNamespace(true_orochi_config=SimpleNamespace(current_success=0))
                t.is_in_battle = Mock(return_value=True)

                def run_one(*args):
                    t.config.orochi = Orochi(next_day_orochi_config={'layer': Layer.ONE})
                    self.play([TAP], (t.I_TAP_CONTINUE, BLANK))
                    return t._battle_wait(False)

                setattr(t, 'run_' + role.value, run_one)
                with patch('tasks.Orochi.script_task.random.uniform', return_value=37) as draw, \
                        self.assertRaises(TaskEnd):
                    t.run()
                self.assert_done()
                draw.assert_called_once_with(35, 40)
                t.set_next_run.assert_any_call('Orochi', finish=True, success=True)
