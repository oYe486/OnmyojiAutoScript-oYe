"""按运行日志中的 0.3 秒截图设置回放，各场景共用虚拟时钟，不需要设备和个人日志。"""
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock, patch

from dev_tools.test_task_click_feedback import Replay
from module.base.ui_transition import TransitionTimeout
from tasks.AreaBoss.script_task import ScriptTask as AreaBoss
from tasks.Component.GeneralBattle.general_battle import GeneralBattle
from tasks.Component.SwitchSoul.switch_soul import SwitchSoul
from tasks.GameUi.courtyard import panel_button
from tasks.RealmRaid.script_task import ScriptTask as RealmRaid
from tasks.Restart.login import LoginHandler


class SceneTimingTest(Replay):
    def setUp(self):
        super().setUp()
        for path in ('tasks.Component.GeneralBattle.general_battle.monotonic',
                     'tasks.Component.SwitchSoul.switch_soul.monotonic'):
            clock = patch(path, side_effect=lambda: self.now)
            clock.start()
            self.addCleanup(clock.stop)

    def frame(self):
        self.now = round(self.now + 0.05, 3)
        return super().frame()

    def battle(self, cls=RealmRaid):
        task = self.load(cls)
        task.device.stuck_record_add = Mock()
        task.device.click_record_clear = Mock()
        task.save_image = Mock()
        task._poll_boss_num = Mock()
        task._poll_boss_num_for = Mock()
        return task

    def test_reward_aliases_do_not_click_again_when_panel_is_leaving(self):
        t = self.battle()
        reward = {'I_REWARD'}
        self.play([reward], (t.I_REWARD, {'I_REWARD_GOLD'}, {'I_REWARD_STATISTICS'}, set()))
        self.assertTrue(t.battle_wait(False))
        self.assert_done()
        t.device.stuck_record_add.assert_called_once_with('BATTLE_STATUS_S')
        t._poll_boss_num_for.assert_called_once()

    def test_dialog_over_a_visible_reward_blocks_all_reward_aliases(self):
        t = self.battle()
        self.play([{'I_REWARD', 'I_UI_SURE'}] * 4 + [{'I_REWARD_GOLD'}], (t.I_REWARD_GOLD, set()))
        self.assertTrue(t.battle_wait(False))
        self.assert_done()
        self.assertAlmostEqual(self.times[0], 101.5)

    def test_persistent_reward_uses_current_marker_and_fresh_random_action(self):
        t = self.battle()
        t.get_random_reward_action = Mock(side_effect=[t.C_REWARD_LEFT, t.C_REWARD_BOTTOM, t.C_REWARD_RIGHT])
        self.play([{'I_REWARD'}], (t.I_REWARD, {'I_REWARD_GOLD'}, {'I_REWARD_STATISTICS'}),
                  (t.I_REWARD_STATISTICS, set()))
        self.assertTrue(t.battle_wait(False))
        self.assert_done()
        self.assertAlmostEqual(self.times[1] - self.times[0], 1.2)

    def test_soul_overflow_is_still_handled_during_reward_interval(self):
        t = self.battle()
        t.push_notify = Mock()
        t.set_next_run = Mock()
        self.play([{'I_REWARD'}], (t.I_REWARD, {'I_REWARD_GOLD', 'I_SOUL_FULL_ENSURE'}),
                  (t.I_SOUL_FULL_ENSURE, set()))
        self.assertTrue(t.battle_wait(False))
        self.assert_done()
        t.push_notify.assert_called_once()
        self.assertEqual(t.set_next_run.call_args.kwargs['task'], 'SoulsTidy')

    def test_area_boss_waits_longer_for_a_persistent_reward(self):
        t = self.battle(AreaBoss)
        self.play([{'I_WIN'}], (t.I_WIN, set(), {'I_REWARD'}), (t.I_REWARD, {'I_REWARD_GOLD'}),
                  (t.I_REWARD_GOLD, set()))
        self.assertTrue(t.battle_wait(False))
        self.assert_done()
        self.assertGreaterEqual(self.times[2] - self.times[1], 1.5)
        self.assertLess(self.times[1] - self.times[0], 2)
        t.save_image.assert_called_once_with(wait_time=0)

    def test_area_boss_gold_alone_does_not_require_the_bag(self):
        t = self.battle(AreaBoss)
        self.play([{'I_REWARD_GOLD'}], (t.I_REWARD_GOLD, set()))
        self.assertTrue(t.battle_wait(False))
        self.assert_done()
        t.save_image.assert_called_once_with(wait_time=0)

    def test_area_boss_transient_blank_does_not_skip_special_victory_click(self):
        t = self.battle(AreaBoss)
        self.play([{'I_WIN'}, set(), {'I_WIN'}], (t.I_WIN, {'I_REWARD'}), (t.I_REWARD, set()))
        self.assertTrue(t.battle_wait(False))
        self.assert_done()

    def test_area_boss_no_reward_needs_confirmed_detail(self):
        t = self.battle(AreaBoss)
        self.play([{'I_WIN'}], (t.I_WIN, set(), {'I_FIRE'}, {'I_FIRE', 'I_BACK_RED'}))
        self.assertTrue(t.battle_wait(False))
        self.assert_done()

    def test_area_boss_unknown_transition_cannot_complete_the_fight(self):
        t = self.battle(AreaBoss)
        self.play([{'I_WIN'}], (t.I_WIN, set()))
        with self.assertRaises(TransitionTimeout):
            t.battle_wait(False)
        self.assert_done()
        self.assertLess(self.now, 119)

    def test_area_boss_waits_for_clear_detail_then_rechecks_after_saving(self):
        t = self.battle(AreaBoss)
        t.config.area_boss = SimpleNamespace(general_battle=object())
        t.run_general_battle = Mock(return_value=True)
        detail = {'I_FIRE', 'I_BACK_RED'}
        saved = []

        def save(**kwargs):
            saved.append(self.now)
            self.assertEqual(t.device.image, detail)
            self.assertEqual(kwargs, {'wait_time': 0})
            self.pages = [{'I_FIRE'}, detail | {'I_UI_SURE'}, detail]

        t.save_image.side_effect = save
        self.play([detail, detail | {'I_UI_SURE'}, detail], (t.I_FIRE, {'I_IN_BATTLE_AUTO'}))
        self.assertTrue(t.start_fight())
        self.assert_done()
        self.assertAlmostEqual(saved[0], 101.2)
        self.assertAlmostEqual(self.times[0] - saved[0], 1.2)
        t.run_general_battle.assert_called_once_with(t.config.area_boss.general_battle)

    def test_screenshot_timeout_does_not_authorize_blind_challenge(self):
        t = self.battle(AreaBoss)
        t.run_general_battle = Mock()
        self.play([{'I_FIRE'}])
        with self.assertRaises(TransitionTimeout):
            t.start_fight()
        t.save_image.assert_called_once_with(wait_time=0)
        t.run_general_battle.assert_not_called()
        self.assertFalse(self.events)
        self.assertLess(self.now, 118)

    def test_prepare_retries_after_two_stable_seconds_then_waits_for_disappearance(self):
        t = self.battle()
        ready = {t.I_PREPARE_HIGHLIGHT.name}
        button = t.I_PREPARE_HIGHLIGHT.appear_target
        self.play([ready], (button, ready), (button, set(), ready, set()))
        t._prepare_battle()
        self.assert_done()
        self.assertEqual(self.times, [100.6, 103.0])
        self.assertAlmostEqual(self.now, 104.2)

    def test_stuck_prepare_stops_at_three_clicks_without_renewing_deadline(self):
        t = self.battle()
        ready = {t.I_PREPARE_HIGHLIGHT.name}
        button = t.I_PREPARE_HIGHLIGHT.appear_target
        self.play([ready], (button, ready), (button, ready), (button, ready))
        with self.assertRaises(TransitionTimeout):
            t._prepare_battle()
        self.assert_done()
        self.assertEqual(self.times, [100.6, 103.0, 105.4])
        self.assertAlmostEqual(self.now, 115)

    def test_prepare_retry_restarts_observation_after_obstruction_or_missing_frame(self):
        t = self.battle()
        ready = {t.I_PREPARE_HIGHLIGHT.name}
        button = t.I_PREPARE_HIGHLIGHT.appear_target
        almost = [ready] * 7
        self.play([ready], (button, *almost, ready | {'I_UI_CONFIRM'}, *almost,
                             ready | {'I_UI_REWARD'}, *almost, set(), ready), (button, set()))
        t._prepare_battle()
        self.assert_done()
        self.assertEqual(self.times, [100.6, 110.2])

    def test_battle_or_settlement_blocks_retry_even_with_lingering_prepare(self):
        for marker in ('I_IN_BATTLE_AUTO', 'I_IN_BATTLE_FIRE', 'I_WIN', 'I_REWARD'):
            with self.subTest(marker=marker):
                t = self.battle()
                ready = {t.I_PREPARE_HIGHLIGHT.name}
                self.play([ready], (t.I_PREPARE_HIGHLIGHT.appear_target, *([ready] * 7), ready | {marker}))
                t._prepare_battle()
                self.assert_done()

    def test_prepare_with_intervening_dialog_needs_two_new_observations(self):
        t = self.battle()
        ready = {t.I_PREPARE_HIGHLIGHT.name}
        self.play([ready, ready | {'I_UI_CONFIRM'}, ready], (t.I_PREPARE_HIGHLIGHT.appear_target, set()))
        t._prepare_battle()
        self.assert_done()
        self.assertAlmostEqual(self.times[0], 101.2)

    def test_automatic_battle_without_prepare_keeps_five_second_search(self):
        t = self.battle()
        self.play([{'I_IN_BATTLE_AUTO'}])
        t._prepare_battle()
        self.assertFalse(self.events)
        self.assertAlmostEqual(self.now, 105.1)

    def test_prepare_obscured_at_five_seconds_is_not_treated_as_auto_battle(self):
        t = self.battle()
        ready = {t.I_PREPARE_HIGHLIGHT.name}
        self.play([ready | {'I_UI_SURE'}] * 18 + [ready], (t.I_PREPARE_HIGHLIGHT.appear_target, set()))
        t._prepare_battle()
        self.assert_done()
        self.assertAlmostEqual(self.times[0], 106.)

    def test_isolated_task_keeps_legacy_prepare_and_per_image_intervals(self):
        cls = type('Isolated', (GeneralBattle,), {'__module__': 'tasks.MetaDemon.script_task'})
        t = self.battle(cls)
        t.config.task = None
        t.start_time, t.limit_time = datetime.now(), timedelta(minutes=1)
        t.current_count, t.limit_count = 0, 2
        t.switch_preset_team = t.check_buff = t.green_mark = Mock()
        t.wait_until_appear_then_click = Mock(return_value=True)
        t.ui_click_until_disappear = Mock()
        t._prepare_battle = Mock(side_effect=AssertionError('隔离任务不能接入公共准备流程'))
        self.play([{'I_REWARD'}], (t.I_REWARD, {'I_REWARD_GOLD'}), (t.I_REWARD_GOLD, set()))
        self.assertTrue(t.run_general_battle())
        self.assert_done()
        t.ui_click_until_disappear.assert_called_once_with(t.I_PREPARE_HIGHLIGHT, interval=1)
        self.assertAlmostEqual(self.times[1] - self.times[0], 0.3)

    def test_preset_requires_records_and_button_after_obstruction(self):
        t = self.load(SwitchSoul)
        records = {'I_CHECK_RECORDS', 'I_SOUL_PRESET'}
        self.play([{'I_SOUL_PRESET'}, records, records | {'I_CHECK_BLOCK'}, records],
                  (t.I_SOUL_PRESET, {'I_SOU_TEAM_PRESENT'}))
        with patch('module.base.ui_transition.random.uniform', return_value=.45):
            t.click_preset()
        self.assert_done()
        self.assertAlmostEqual(self.times[0], 101.5)

    def test_high_reaction_target_still_needs_another_fresh_frame(self):
        t = self.load(SwitchSoul)
        self.play([{'I_CHECK_RECORDS', 'I_SOUL_PRESET'}], (t.I_SOUL_PRESET, {'I_SOU_TEAM_PRESENT'}))
        with patch('module.base.ui_transition.random.uniform', return_value=.64):
            t.click_preset()
        self.assert_done()
        self.assertAlmostEqual(self.times[0], 100.9)

    def test_disabled_random_timing_still_needs_two_fresh_record_frames(self):
        t = self.load(SwitchSoul)
        t.config.script.anti_ban.click_timing_enable = False
        self.play([{'I_CHECK_RECORDS', 'I_SOUL_PRESET'}, set(), {'I_CHECK_RECORDS', 'I_SOUL_PRESET'}],
                  (t.I_SOUL_PRESET, {'I_SOU_TEAM_PRESENT'}))
        t.click_preset()
        self.assert_done()
        self.assertAlmostEqual(self.times[0], 101.2)

    def affairs(self):
        task = self.load(LoginHandler)
        task.config.idle_store = Mock()
        skins = patch('tasks.GameUi.courtyard.matching_skins',
                      side_effect=lambda frame: {tag[4:] for tag in frame if tag.startswith('skin')})
        skins.start()
        self.addCleanup(skins.stop)
        self.affairs_button = panel_button({'skin16'}, 'affairs')
        return task

    def test_affairs_does_not_tap_daily_over_a_delayed_receipt(self):
        t = self.affairs()
        panel = {'I_COURTYARD_AFFAIRS_PAGE', 'I_COMPLETE_WITH_ONE_CLICK', 'I_DAILY'}
        self.play([{'skin16'}],
                  (self.affairs_button, {'skin16'}, panel),
                  (t.I_COMPLETE_WITH_ONE_CLICK, panel, panel, panel, {'I_SUCCESS_CLAIMED'}))
        self.assertTrue(t.courtyard_affairs())
        t.config.idle_store.update_task_state.assert_called_once()
        self.assert_done()
        self.assertGreaterEqual(self.times[0] - 100.3, 3)

    def test_affairs_paper_doll_wait_restarts_after_skin_change_and_overlay(self):
        t = self.affairs()
        t.config.script.anti_ban.click_timing_enable = False
        panel = {'I_COURTYARD_AFFAIRS_PAGE', 'I_NO_TASKS_COMPLETE'}
        self.play([{'skin15'}] * 8 + [{'skin16'}] * 8 + [{'skin16', 'I_UI_REWARD'}, {'skin16'}],
                  (self.affairs_button, panel))
        self.assertTrue(t.courtyard_affairs())
        self.assert_done()
        self.assertAlmostEqual(self.times[0], 105.4 + 3)

    def test_affairs_daily_change_and_confirmation_are_each_observed_once(self):
        t = self.affairs()
        panel = {'I_COURTYARD_AFFAIRS_PAGE', 'I_COMPLETE_WITH_ONE_CLICK'}
        initial = panel | {'I_DAILY'}
        self.play([initial], (t.I_COMPLETE_WITH_ONE_CLICK, initial),
                  (t.I_DAILY, initial, initial, panel),
                  (t.I_COMPLETE_WITH_ONE_CLICK, {'I_UI_CONFIRM'}),
                  (t.I_UI_CONFIRM, {'I_UI_CONFIRM'}, initial, {'I_SUCCESS_CLAIMED'}))
        self.assertTrue(t.courtyard_affairs())
        t.config.idle_store.update_task_state.assert_called_once()
        self.assert_done()
        self.assertGreater(self.times[1] - self.times[0], 1)
        self.assertGreater(self.times[2] - self.times[1], 1)

    def test_unchanged_affairs_tab_cannot_reopen_submission_budget(self):
        t = self.affairs()
        panel = {'I_COURTYARD_AFFAIRS_PAGE', 'I_COMPLETE_WITH_ONE_CLICK', 'I_DAILY'}
        self.play([panel], (t.I_COMPLETE_WITH_ONE_CLICK, panel), (t.I_DAILY, panel))
        with self.assertRaises(TransitionTimeout):
            t.courtyard_affairs()
        self.assert_done()
        self.assertLess(self.now, 116)

    def test_affairs_can_select_daily_before_a_first_claim(self):
        t = self.affairs()
        panel = {'I_COURTYARD_AFFAIRS_PAGE', 'I_DAILY'}
        self.play([panel], (t.I_DAILY, panel | {'I_COMPLETE_WITH_ONE_CLICK'}),
                  (t.I_COMPLETE_WITH_ONE_CLICK, {'I_NO_TASKS_COMPLETE'}))
        self.assertTrue(t.courtyard_affairs())
        t.config.idle_store.update_task_state.assert_called_once()
        self.assert_done()

    def test_delayed_confirmation_after_selecting_daily_is_not_ignored(self):
        t = self.affairs()
        panel = {'I_COURTYARD_AFFAIRS_PAGE', 'I_COMPLETE_WITH_ONE_CLICK', 'I_DAILY'}
        self.play([panel], (t.I_COMPLETE_WITH_ONE_CLICK, panel), (t.I_DAILY, {'I_UI_CONFIRM'}),
                  (t.I_UI_CONFIRM, {'I_SUCCESS_CLAIMED'}))
        self.assertTrue(t.courtyard_affairs())
        t.config.idle_store.update_task_state.assert_called_once()
        self.assert_done()

    def test_affairs_timeout_keeps_two_seconds_after_click_across_skin_changes(self):
        t = self.affairs()
        self.play([{'skin16'}], (self.affairs_button, {'skin15'}))
        self.assertFalse(t.courtyard_affairs())
        t.config.idle_store.update_task_state.assert_not_called()
        self.assert_done()
        self.assertAlmostEqual(self.now - self.times[0], 2.1)
