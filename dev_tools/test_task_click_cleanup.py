"""第四阶段。虚拟时钟回放延迟、旧画面残留和弹窗，不连接游戏或模拟器。"""
from types import SimpleNamespace
from unittest.mock import Mock, patch

from dev_tools.test_task_click_feedback import Replay
from module.base.ui_transition import TransitionTimeout
from module.exception import GameStuckError
from tasks.DailyTrifles.script_task import ScriptTask as Daily


class CleanupReplay(Replay):
    def setup_task(self, cls=Daily):
        task = self.load(cls)
        task.ui_goto_page = Mock(return_value=True)
        task.save_image = Mock()
        task.push_notify = Mock()
        task.reject_invite = Mock()
        task.device.swipe = lambda control_name, **kwargs: self.tap(0, 0, control_name)
        task.device.click_record_clear = Mock()
        task.device.detect_record = set()
        task.device.stuck_record_add = Mock(side_effect=task.device.detect_record.add)
        task.device.stuck_timer_long = SimpleNamespace(limit=300)
        return task


class DailyCleanupTest(CleanupReplay):
    def test_single_ticket_draw_does_not_loop_back_or_change_shared_swipe(self):
        t = self.setup_task()
        t.O_ONE_TICKET = Mock(ocr=Mock(return_value='12'))
        original = t.S_RANDOM_SWIPE_1.name
        draw = {'I_ONE_TICKET'}
        self.play([{'I_BLUE_TICKET'}], (t.I_BLUE_TICKET, set(), draw),
                  (SimpleNamespace(name='S_RANDOM_SWIPE'), *([draw] * 16), {'I_SM_CONFIRM_2'}),
                  (t.I_SM_CONFIRM_2, {'I_BLUE_TICKET'}))
        with patch('tasks.Component.Summon.summon.random.randint', return_value=0):
            t.summon_one()
        self.assert_done()
        t.push_notify.assert_called_once_with('抽卡出货了')
        self.assertEqual(t.S_RANDOM_SWIPE_1.name, original)

    def test_no_ticket_or_unclear_ocr_never_spends(self):
        t = self.setup_task()
        for text in ('0', '1O', '', None):
            t.O_ONE_TICKET = Mock(ocr=Mock(return_value=text))
            self.play([{'I_BLUE_TICKET'}])
            t.summon_one()
        self.assertEqual(self.events, [])

    def test_free_ticket_continue_and_confirm_are_separate_frames(self):
        t = self.setup_task()
        t.O_FREE_TICKET = Mock(ocr=Mock(return_value='1'))
        self.play([{'I_SUMMON_FREE'}], (t.I_SUMMON_FREE, {'I_SUMMON_FREE_PAGE', 'I_FREE_BLUE_TICKET'}),
                  (t.I_FREE_BLUE_TICKET, {'I_SKIP_SUMMON'}),
                  (t.I_SKIP_SUMMON, {'I_CLICK_TO_CONTINUE'}),
                  (t.I_CLICK_TO_CONTINUE, {'I_UI_SURE'}), (t.I_UI_SURE, set()))
        t.summon_free_once()
        self.assert_done()
        t.save_image.assert_called_once()

    def test_free_ticket_cannot_confirm_an_unknown_dialog(self):
        t = self.setup_task()
        t.O_FREE_TICKET = Mock(ocr=Mock(return_value='1'))
        self.play([{'I_SUMMON_FREE_PAGE', 'I_FREE_BLUE_TICKET'}], (t.I_FREE_BLUE_TICKET, {'I_UI_SURE'}))
        with self.assertRaises(TransitionTimeout):
            t.summon_free_once()
        self.assert_done()

    def sushi(self, limit=2):
        t = self.setup_task()
        t.config.daily_trifles = SimpleNamespace(trifles_config=SimpleNamespace(buy_sushi_count=limit))
        t.O_STORE_SUSHI_PRICE = SimpleNamespace(roi=[0, 0, 0, 0], detect_text=lambda frame: frame['price'])
        return t

    def test_payment_requires_new_price_and_stops_at_limit(self):
        t = self.sushi()
        item = {'I_SPECIAL_SUSHI': True, 'price': '60'}
        pay = {'I_STORE_COST_TYPE_JADE': True, 'price': '60'}
        self.play([item], (t.I_SPECIAL_SUSHI, pay),
                  (t.I_STORE_COST_TYPE_JADE, *([pay] * 13), *([item] * 12), dict(item, price='80')),
                  (t.I_SPECIAL_SUSHI, dict(pay, price='80')),
                  (t.I_STORE_COST_TYPE_JADE, {'I_UI_REWARD'}), (t.C_UI_REWARD, set()))
        t.run_buy_sushi()
        self.assert_done()
        self.assertGreater(self.times[2] - self.times[1], 6)
        self.assertEqual(t.O_STORE_SUSHI_PRICE.roi, [0] * 4)

    def test_invalid_price_and_preexisting_payment_cannot_authorize_purchase(self):
        t = self.sushi()
        self.play([{'I_SPECIAL_SUSHI': True, 'price': p} for p in ('4', '70', '??', '60')]
                  + [{'I_STORE_COST_TYPE_JADE': True, 'price': '60'}])
        with self.assertRaises(TransitionTimeout):
            t.run_buy_sushi()
        self.assertEqual(self.events, [])

    def test_confirmation_price_change_does_not_spend(self):
        t = self.sushi()
        self.play([{'I_SPECIAL_SUSHI': True, 'price': '60'}],
                  (t.I_SPECIAL_SUSHI, {'I_STORE_COST_TYPE_JADE': True, 'price': '80'}))
        with self.assertRaises(TransitionTimeout):
            t.run_buy_sushi()
        self.assert_done()

    def test_unchanged_offer_does_not_pay_twice(self):
        t = self.sushi()
        item = {'I_SPECIAL_SUSHI': True, 'price': '60'}
        self.play([item], (t.I_SPECIAL_SUSHI, {'I_STORE_COST_TYPE_JADE': True, 'price': '60'}),
                  (t.I_STORE_COST_TYPE_JADE, item))
        with self.assertRaises(TransitionTimeout):
            t.run_buy_sushi()
        self.assert_done()

    def test_lottery_waits_for_exact_decrement_after_reward(self):
        t = self.setup_task()
        t.O_LOTTERY_NUMBER = Mock(ocr=lambda frame: (frame['n'], 3 - frame['n'], 3))
        panel = {'I_LOTTERY_BOX_PAGE': True, 'n': 2}
        self.play([{'I_LOTTERY_BOX'}], (t.I_LOTTERY_BOX, panel),
                  (t.S_SWIPE_LOTTERY_BOX, {'I_UI_REWARD'}), (t.C_UI_REWARD, *([panel] * 22),
                   dict(panel, n=0), dict(panel, n=1)), (t.S_SWIPE_LOTTERY_BOX, dict(panel, n=0)))
        with patch('module.base.timer.time.time', side_effect=lambda: self.now):
            t.check_lottery_box()
        self.assert_done()
        self.assertGreater(self.times[-1] - self.times[0], 5)

    def test_lottery_unchanged_does_not_swipe_twice(self):
        t = self.setup_task()
        t.O_LOTTERY_NUMBER = Mock(ocr=Mock(return_value=(1, 0, 1)))
        self.play([{'I_LOTTERY_BOX'}], (t.I_LOTTERY_BOX, {'I_LOTTERY_BOX_PAGE'}),
                  (t.S_SWIPE_LOTTERY_BOX, {'I_LOTTERY_BOX_PAGE'}))
        with self.assertRaises(TransitionTimeout):
            t.check_lottery_box()
        self.assert_done()

    def test_broken_amulets_require_updated_balance_per_batch(self):
        t = self.setup_task()
        t.O_BA_AMOUNT_1 = Mock(ocr=Mock(return_value=80))
        t.O_BA_AMOUNT_2 = Mock(ocr=lambda frame: (frame['n'], 10 - frame['n'], 10))
        result = {'I_BM_CONFIRM': True, 'I_BM_AGAIN': True, 'n': 70}
        self.play([{'I_BM_ENTER'}], (t.I_BM_ENTER, result),
                  (t.I_BM_AGAIN, *([result] * 13), dict(result, n=60)),
                  (t.I_BM_AGAIN, dict(result, n=50)), (t.I_BM_CONFIRM, set()))
        t._broken_amulet(30)
        self.assert_done()
        self.assertEqual(t.device.click_record_clear.call_count, 2)
        self.assertGreater(self.times[2] - self.times[1], 3)

    def test_store_sign_waits_for_reward_and_rejects_invitations(self):
        t = self.setup_task()
        self.play([{'I_GIFT_RECOMMEND'}], (t.I_GIFT_RECOMMEND, {'I_GIFT_SIGN'}),
                  (t.I_GIFT_SIGN, *([{'I_GIFT_SIGN'}] * 12), {'I_UI_REWARD'}),
                  (t.C_UI_REWARD, set()))
        t.run_store_sign()
        self.assert_done()
        self.assertEqual(t.reject_invite.call_count, 2)
        t.save_image.assert_not_called()

    def test_summon_shop_skips_claimed_gifts_and_waits_for_popup_to_close(self):
        t = self.setup_task()
        over = {'I_SUMMON_STORE_FREE_OVER', 'I_FREE_1_OVER', 'I_FREE_2', 'I_FREE_3'}
        self.play([{'I_SUMMON_STORE_LUCKY'}], (t.I_SUMMON_STORE_LUCKY, {'I_SUMMON_STORE_FREE'}),
                  (t.I_SUMMON_STORE_FREE, {'I_SUMMON_STORE_FREE_1'}), (t.I_SUMMON_STORE_FREE_1, over),
                  (t.I_FREE_2, *([over] * 6), over | {'I_UI_REWARD'}),
                  (t.C_UI_REWARD, over | {'I_FREE_2_OVER'}), (t.I_FREE_3, over | {'I_FREE_3_OVER'}))
        t.run_summon_store()
        self.assert_done()
        t.save_image.assert_called_once()

    def test_no_blind_click_during_massed_transition_or_second_trial(self):
        t = self.setup_task()
        self.play([{'I_MASSED'}], (t.I_MASSED, *([set()] * 8), {'I_AFTER_ON'}),
                  (t.I_AFTER_ON, {'I_BATTLE'}), (t.I_BATTLE, {'I_BATTLE'}))
        t.massed_run()
        self.assert_done()
        t.device.stuck_record_add.assert_called_once_with('BATTLE_STATUS_S')
        self.assertNotIn('BATTLE_STATUS_S', t.device.detect_record)

    def test_luck_and_friend_rewards_are_not_reclicked_on_old_images(self):
        t = self.setup_task()
        luck = {'I_LUCK_TITLE', 'I_ONE_CLICK_BLESS'}
        self.play([luck], (t.I_ONE_CLICK_BLESS, luck | {'I_CLICK_BLESS'}),
                  (t.I_CLICK_BLESS, *([luck] * 5), luck | {'I_UI_REWARD'}), (t.C_UI_REWARD, luck))
        t.run_luck_msg()
        self.assert_done()
        love = {'I_L_LOVE', 'I_L_COLLECT'}
        self.play([love], (t.I_L_COLLECT, *([love] * 9), love | {'I_UI_REWARD'}), (t.C_UI_REWARD, love))
        t.run_friend_love()
        self.assert_done()
        t.save_image.assert_not_called()

    def test_shard_confirmation_requires_own_input(self):
        t = self.setup_task()
        self.play([{'I_UI_SURE'}])
        with self.assertRaises(GameStuckError):
            t.run_shikigami_debris()
        self.assertFalse(self.events)
        self.play([{'I_PAGE_SHIKIGAMI_DEBRIS'}], (t.I_PAGE_SHIKIGAMI_DEBRIS, {'I_UI_SURE'}),
                  (t.I_UI_SURE, *([{'I_UI_SURE'}] * 17), set()))
        t.run_shikigami_debris()
        self.assert_done()

    def test_shop_and_trial_do_not_reuse_a_page_after_navigation_failure(self):
        t = self.sushi()
        t.ui_goto_page.return_value = False
        t.massed_run()
        t.run_buy_sushi()
        self.assertFalse(self.events)


class ActivityCleanupTest(CleanupReplay):
    def challenge(self):
        from tasks.ActivityCommon.challenge import Challenge
        t = self.setup_task(Challenge)
        t.fire = t.I_PREPARE_DARK
        t.temp_challenge_templates = [t.I_BACK_RED, t.I_BACK_YELLOW]
        t.is_in_battle = lambda _: t.appear(t.I_IN_BATTLE_AUTO)
        t.is_in_prepare = lambda _: t.appear(t.I_PREPARE_HIGHLIGHT)
        return t

    def test_activity_path_prefers_best_destination_even_when_entry_stays_visible(self):
        from copy import copy
        t = self.challenge()
        low, high = copy(t.I_PREPARE_DARK), copy(t.I_PREPARE_HIGHLIGHT)
        low.max_val, high.max_val = 0.81, 0.96
        self.play([{'I_BACK_YELLOW'}], (t.I_BACK_YELLOW, set(), {'I_BACK_RED'}),
                  (t.I_BACK_RED, {'I_BACK_RED', low.name, high.name}))
        t.goto_challenge(None, [t.I_BACK_YELLOW, t.I_BACK_RED], [low, high])
        self.assertIs(t.fire, high)
        self.assert_done()

    def test_activity_stale_entry_has_one_retry_budget(self):
        t = self.challenge()
        entry = {'I_BACK_RED'}
        self.play([entry], *((t.I_BACK_RED, entry) for _ in range(3)))
        with self.assertRaises(TransitionTimeout):
            t._activity_page([t.I_BACK_RED], [t.fire], timeout=10)
        self.assert_done()
        self.assertEqual(self.now, 110)
        self.assertGreaterEqual(self.times[2] - self.times[1], 2)

    def test_one_action_per_frame_and_single_challenge_despite_dialog(self):
        t = self.challenge()
        fire = {t.fire.name}
        self.play([fire | {'I_BACK_RED', 'I_BACK_YELLOW'}], (t.I_BACK_RED, fire),
                  (t.fire, *([fire] * 13), fire | {'I_BACK_YELLOW'}),
                  (t.I_BACK_YELLOW, *([fire] * 8), set(), {'I_IN_BATTLE_AUTO'}))
        self.assertTrue(t.enter_battle())
        self.assert_done()
        self.assertEqual(len(set(self.times)), 3)

    def test_activity_timeout_does_not_clear_stuck_timer_or_spam_fire(self):
        t = self.challenge()
        t.device.stuck_record_clear = Mock()
        self.play([{t.fire.name}], (t.fire, {t.fire.name}))
        self.assertFalse(t.enter_battle())
        self.assert_done()
        t.device.stuck_record_clear.assert_not_called()

    def test_simple_activity_loads_dynamic_templates_once_per_task(self):
        from tasks.ActivitySimple.script_task import ScriptTask
        t = self.setup_task(ScriptTask)
        t._load_image_template = Mock(return_value=[t.I_PREPARE_DARK])
        self.play([set(), {'I_PREPARE_DARK'}])
        self.assertFalse(t.get_best_fire())
        self.assertTrue(t.get_best_fire())
        self.assertIs(t.fire, t.I_PREPARE_DARK)
        t._load_image_template.assert_called_once()

    def test_delegate_rechecks_panel_for_each_position(self):
        from tasks.ActivityCommon.delegate import ScriptTask
        t = self.setup_task(ScriptTask)
        t.delegate_panel = t.I_BACK_RED
        panel = {t.delegate_panel.name}
        self.play([panel], (SimpleNamespace(name='click0'), set()))
        with self.assertRaises(TransitionTimeout):
            t.start_delegate()
        self.assert_done()

    def test_hero_reset_confirmation_cannot_click_through_a_payment_prompt(self):
        from tasks.HeroTest.script_task import ScriptTask
        t = self.setup_task(ScriptTask)
        t.success = True
        self.play([{'I_HERO_FIRE'}], (t.I_HERO_FIRE, {'I_START_CHALLENGE', 'I_BCMJ_RESET_CONFIRM',
                                                       'I_REAL_MONEY'}))
        self.assertFalse(t.enter_battle())
        self.assertTrue(t.success)
        self.assert_done()

    def test_hero_prompts_are_acknowledged_once_before_real_battle(self):
        from tasks.HeroTest.script_task import ScriptTask
        t = self.setup_task(ScriptTask)
        self.play([{'I_HERO_FIRE'}], (t.I_HERO_FIRE, {'I_BCMJ_RESET_CONFIRM'}),
                  (t.I_BCMJ_RESET_CONFIRM, {'I_START_CHALLENGE'}),
                  (t.I_START_CHALLENGE, *([{'I_HERO_FIRE'}] * 11), {'I_IN_BATTLE_AUTO'}))
        self.assertTrue(t.enter_battle())
        self.assert_done()

    def test_lbs_creation_and_fire_have_separate_receipts(self):
        from datetime import datetime, time
        from module.exception import TaskEnd
        from tasks.LBS.script_task import ScriptTask
        t = self.setup_task(ScriptTask)
        t.config.lbs = SimpleNamespace(lbs_config=SimpleNamespace(limit_count=1, limit_time=time(0, 10)))
        t.start_time = datetime.now()
        t.run_general_battle = Mock(side_effect=lambda: setattr(t, 'success_count', 1))
        t.set_next_run = Mock()
        self.play([{'I_FLUSH'}], (t.I_FLUSH, {'I_1'}), (t.I_1, {'I_3'}), (t.I_3, {'I_4'}),
                  (t.I_4, *([{'I_4'}] * 16), {'I_5'}), (t.I_5, *([{'I_5'}] * 14), {'I_6'}))
        with self.assertRaises(TaskEnd):
            t.run()
        self.assert_done()
        t.run_general_battle.assert_called_once()

    def test_gather_checks_selection_and_only_confirms_once(self):
        from contextlib import nullcontext
        from tasks.DemonEncounter.script_task import ScriptTask
        t = self.setup_task(ScriptTask)
        t.O_DE_BOSS_PEOPLE = Mock(ocr=Mock(return_value=(10, 290, 300)))
        t._long_battle_wait = nullcontext
        t.wait_until_disappear = Mock()
        t.device.stuck_record_clear = Mock()
        t.run_general_battle = Mock()
        selected = {'I_BOSS_CONFIRM', 'I_BOSS_SELECTED'}
        self.play([{'I_BOSS_FIRE'}, {'I_BOSS_CONFIRM', 'I_BOSS_NO_SELECT'}],
                  (t.I_BOSS_NO_SELECT, selected),
                  (t.I_BOSS_CONFIRM, *([selected] * 18), {'I_BOSS_GATHER', 'I_LINEUP_UNLOCKED'}))
        t.execute_boss()
        self.assert_done()
        t.wait_until_disappear.assert_called_once_with(t.I_BOSS_GATHER)
        t.run_general_battle.assert_called_once()

    def test_retreat_gather_ignores_empty_transition_frames(self):
        from tasks.DemonRetreat.script_task import ScriptTask
        t = self.setup_task(ScriptTask)
        t.config.demon_retreat = SimpleNamespace(general_battle=object())
        t.O_LATER_ENTER_CHECK = Mock(ocr=Mock(return_value='集结'))
        t.device.image = set()
        t.device.stuck_record_clear = Mock()
        t.run_demon_battle = Mock(return_value=True)
        self.play([set(), set(), {'I_DEMON_GATHER'}, set(), set(), {'I_IN_BATTLE_AUTO'}])
        self.assertTrue(t.demon_retreat())
        self.assertEqual(t.device.image, {'I_IN_BATTLE_AUTO'})
        t.device.stuck_record_clear.assert_called_once()
        t.run_demon_battle.assert_called_once()


class TaskPageCleanupTest(CleanupReplay):
    def test_talisman_all_claimed_once_even_if_button_remains_under_reward(self):
        from tasks.TalismanPass.script_task import ScriptTask
        t = self.setup_task(ScriptTask)
        button = {'I_TP_GET_ALL'}
        self.play([button], (t.I_TP_GET_ALL, *([button] * 15), button | {'I_UI_REWARD'}),
                  (t.C_UI_REWARD, set()))
        t.get_all()
        self.assert_done()

    def test_level_reward_uses_configured_option_then_a_fresh_confirmation(self):
        from tasks.TalismanPass.config import LevelReward
        from tasks.TalismanPass.script_task import ScriptTask
        t = self.setup_task(ScriptTask)
        choices = {'I_TP_LEVEL_1', 'I_TP_LEVEL_2', 'I_TP_LEVEL_3'}
        self.play([{'I_RED_POINT_LEVEL'}], (t.I_RED_POINT_LEVEL, {'I_TP_GET_ALL'}),
                  (t.I_TP_GET_ALL, choices), (t.I_TP_LEVEL_3, *([choices] * 10), choices | {'I_UI_CONFIRM'}),
                  (t.I_UI_CONFIRM, {'I_UI_REWARD'}), (t.C_UI_REWARD, set()))
        t.get_flower(LevelReward.THREE)
        self.assert_done()
        self.assertGreater(self.times[3] - self.times[2], 2)

    def test_accomplishment_claim_requires_panel_and_new_receipt(self):
        from tasks.TalismanPass.script_task import ScriptTask
        t = self.setup_task(ScriptTask)
        panel = {'I_ACCOMPLISHMENTS_2'}
        self.play([set(), set(), panel], (t.C_ACCOMPLISHMENTS_3_CLICK, panel))
        t.get_accomplishment_reward()
        self.assert_done()
        self.assertEqual(self.now, 103)
        self.assertGreaterEqual(self.times[0], 101)

    def test_weekly_share_uses_fixed_position_only_on_map(self):
        from tasks.WeeklyTrifles.script_task import ScriptTask
        t = self.setup_task(ScriptTask)
        t.click_share = Mock()
        self.play([set(), set(), {'I_CHECK_AREA_BOSS'}],
                  (t.C_WT_AB_CLICK, {'I_WT_DAY_BATTLE'}), (t.I_WT_DAY_BATTLE, {'I_WT_SHARE_AB'}),
                  (t.I_WT_SHARE_AB, *([{'I_WT_AB_WECHAT'}] * 4), {'I_WT_AB_WECHAT', 'I_WT_AB_JADE'}))
        t._share_area_boss()
        t.click_share.assert_called_once_with(t.I_WT_AB_WECHAT)
        self.assert_done()

    def test_weekly_no_day_or_no_jade_does_not_share(self):
        from tasks.WeeklyTrifles.script_task import ScriptTask
        t = self.setup_task(ScriptTask)
        t.click_share = Mock()
        for done in ('I_WT_NO_DAY', 'I_WT_AB_WECHAT'):
            self.play([{done}])
            t._share_area_boss()
        t.click_share.assert_not_called()
        self.assertFalse(self.events)

    def test_unchanged_mission_cannot_trigger_five_ocr_retries_in_one_second(self):
        from module.exception import TaskEnd
        from tasks.CollectiveMissions.script_task import ScriptTask, MC
        t = self.setup_task(ScriptTask)
        t.next_run_task = Mock(side_effect=TaskEnd)
        t.O_CM_2 = Mock(ocr=Mock(return_value=MC.AW3.value))
        panel = {'I_CM_FLUSH'}
        self.play([panel], *((t.I_CM_FLUSH, panel) for _ in range(3)))
        with self.assertRaises(TaskEnd):
            t.select_gr(MC.GR3)
        self.assert_done()
        self.assertGreaterEqual(self.times[1] - self.times[0], 2)
        self.assertGreaterEqual(self.now - self.times[-1], 2)

    def test_mission_refresh_waits_for_changed_text_and_can_stop_early(self):
        from tasks.CollectiveMissions.script_task import ScriptTask, MC
        t = self.setup_task(ScriptTask)
        t.O_CM_2 = Mock(ocr=lambda frame: frame['text'])
        panel = {'I_CM_FLUSH': True, 'text': MC.FEED.value}
        other = dict(panel, text=MC.AW3.value)
        wanted = dict(panel, text=MC.GR3.value)
        self.play([panel], (t.I_CM_FLUSH, wanted, panel, other), (t.I_CM_FLUSH, wanted))
        t.select_gr(MC.GR3)
        self.assert_done()
        self.assertLess(self.now - self.times[-1], 1)

    def test_donation_handles_two_rewards_without_second_submission(self):
        from tasks.CollectiveMissions.script_task import ScriptTask
        t = self.setup_task(ScriptTask)
        t.config.script.device = SimpleNamespace(control_method='adb')
        panel = {'I_CM_PRESENT'}
        selected = panel | {'I_CM_MATTER'}
        self.play([panel], (t.S_CM_MATTER_3, selected),
                  (t.I_CM_PRESENT, *([selected] * 6), {'I_UI_REWARD'}),
                  (t.C_UI_REWARD, set(), set(), {'I_UI_REWARD'}), (t.C_UI_REWARD, set()))
        t._swipe_cm(2)
        self.assert_done()

    def test_special_shop_rechecks_after_purchase_and_does_not_swipe_past_new_target(self):
        from tasks.RichMan.script_task import ScriptTask
        t = self.setup_task(ScriptTask)
        t._enter_special = Mock()
        panel = {'I_SIDE_CHECK_SPECIAL'}
        calls = []
        def buy(value):
            calls.append(value)
            self.pages = [set(), panel | {'I_SP_SWIPE_CHECK_JADE'}]
        t._special_totom = buy
        t._special_low = Mock()
        self.play([set(), set(), panel], (t.S_SP_DOWN, panel | {'I_SP_BUY_TOTEM', 'I_SP_BUY_LOW'}))
        t.execute_special(SimpleNamespace(enable=True, totem_pass=True, medium_bondling_discs=1,
                                          low_bondling_discs=2))
        self.assert_done()
        self.assertEqual(calls, [True])
        t._special_low.assert_not_called()
        t.save_image.assert_called_once()

    def test_guild_secret_follows_original_layer_and_three_battle_limit(self):
        from tasks.GuildBanquet.script_task import ScriptTask
        t = self.setup_task(ScriptTask)
        t.config.guild_banquet = SimpleNamespace(switch_soul=SimpleNamespace(enable=False, enable_switch_by_name=False))
        lobby = {'I_SE_FIRE', 'I_SECRET_9_LAYER_FLAG'}
        t.current_count = 0
        def battle():
            t.current_count += 1
            self.pages = [lobby]
        t.run_general_battle = battle
        self.play([{'I_CHECK_SECRET_ZONES'}], (t.S_U_UP, {'I_CHECK_SECRET_ZONES', 'I_SECRET_HC'}),
                  (t.I_SECRET_HC, {'I_SECRET_HC_FLAG', 'I_SE_ENTER'}),
                  (t.I_SE_ENTER, {'I_SE_FIRE', 'I_SECRET_9_LAYER'}), (t.I_SECRET_9_LAYER, lobby),
                  *((t.I_SE_FIRE, *([lobby] * 10), {'I_PREPARE_HIGHLIGHT'}) for _ in range(3)))
        t.goto_sercet_hc()
        self.assert_done()
        self.assertEqual(t.current_count, 3)

    def test_secret_row_requires_actual_list_without_dialog(self):
        from tasks.Secret.script_task import ScriptTask
        t = self.setup_task(ScriptTask)
        t.O_SE_NO_PASS = Mock(ocr=Mock(return_value=(0, 0, 0, 0)))
        t.O_SE_NO_PASS_LAST = Mock(ocr=Mock(return_value=(430, 502, 70, 20)))
        self.play([set(), {'I_SE_FIRE', 'I_UI_SURE'}, {'I_SE_FIRE'}])
        self.assertEqual(t.ui_wait_value(t._visible_secret_row, stage='秘闻', stable=0.5), ((430, 502, 70, 20), True))
        self.assertEqual(self.now, 101.25)
        self.assertEqual(t.O_SE_NO_PASS_LAST.ocr.call_count, 3)

    def test_dokan_creation_waits_for_enabled_state_instead_of_clicking_twice(self):
        from tasks.Dokan.script_task import ScriptTask
        t = self.setup_task(ScriptTask)
        t.config.dokan = SimpleNamespace(welfare_config=SimpleNamespace(welfare_enable=False), dokan_config=object())
        t.find_dokan = Mock(return_value=False)
        t.finish_task = Mock()
        t.appear_rgb = lambda rule: t.appear(rule)
        popup = {'I_CREATE_DAOGUAN_SURE'}
        self.play([{'I_CREATE_DAOGUAN'}], (t.I_CREATE_DAOGUAN, popup),
                  (t.I_CREATE_DAOGUAN_SURE, *([popup] * 18), {'I_CREATE_DAOGUAN_OK'}))
        t.open_dokan()
        self.assert_done()
        t.find_dokan.assert_called_once()
        t.finish_task.assert_called_once()

    def test_raid_failure_templates_only_match_upper_right(self):
        from copy import deepcopy
        import numpy as np
        from tasks.RyouToppa.assets import RyouToppaAssets

        for i in range(8):
            x, y = 673 + 338 * (i % 2), 146 + 136 * (i // 2)
            for suffix in ('', '_NEW'):
                rule = deepcopy(getattr(RyouToppaAssets, f'I_AREA_{i + 1}_IS_FAILURE{suffix}'))
                with self.subTest(name=rule.name):
                    self.assertEqual(rule.threshold, 0.8)
                    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
                    h, w = rule.image.shape[:2]
                    frame[y:y+h, x-200:x-200+w] = rule.image
                    frame[y+75:y+75+h, x:x+w] = rule.image
                    self.assertFalse(rule.match(frame))
                    frame[y:y+h, x:x+w] = rule.image
                    self.assertTrue(rule.match(frame))

    def test_raid_failure_on_list_still_skips_area(self):
        from tasks.RyouToppa.script_task import ScriptTask
        t = self.setup_task(ScriptTask)
        self.play([{'I_TOPPA_RECORD', 'I_AREA_1_IS_FAILURE_NEW'}])
        self.assertFalse(t.attack_area(0))
        self.assertFalse(self.events)

    def test_raid_reward_covering_selected_area_blocks_attack(self):
        from tasks.RyouToppa.script_task import ScriptTask
        t = self.setup_task(ScriptTask)
        t.config.ryou_toppa = SimpleNamespace(raid_config=SimpleNamespace(random_delay=False))
        selected = {'I_TOPPA_RECORD', 'I_FIRE'}
        self.play([{'I_TOPPA_RECORD'}], (t.C_AREA_1, selected, selected, selected | {'I_UI_REWARD'}))
        with self.assertRaises(TransitionTimeout):
            t.attack_area(0)
        self.assert_done()

    def test_raid_one_attack_waits_for_positive_battle_frame(self):
        from tasks.RyouToppa.script_task import ScriptTask, RealmRaidAssets
        t = self.setup_task(ScriptTask)
        t.config.ryou_toppa = SimpleNamespace(raid_config=SimpleNamespace(random_delay=False),
                                             general_battle_config=object())
        t.run_general_battle = Mock()
        t.wait_until_appear = Mock(return_value=True)

        def appear(rule, **kwargs):
            rules = rule if isinstance(rule, (tuple, list)) else (rule,)
            for item in rules:
                if 'IS_FAILURE' in item.name:
                    self.assertEqual(kwargs.get('threshold', item.threshold), 0.8)
            return self.seen(rule, **kwargs)

        t.appear = appear
        # 弹窗覆盖原列表，截图中两个失败模板都误命中式神栏上沿。
        selected = {'I_TOPPA_RECORD', 'I_FIRE', 'I_AREA_1_IS_FAILURE_NEW', 'I_AREA_1_IS_FAILURE'}
        self.play([{'I_TOPPA_RECORD'}], (t.C_AREA_1, selected),
                  (RealmRaidAssets.I_FIRE, *([selected] * 18), set(), set(), {'I_IN_BATTLE_AUTO'}))
        self.assertTrue(t.attack_area(0))
        self.assert_done()
        t.run_general_battle.assert_called_once()
        self.assertEqual(t.device.image, {'I_IN_BATTLE_AUTO'})

    def test_raid_blank_after_attack_is_not_counted_as_combat(self):
        from tasks.RyouToppa.script_task import ScriptTask, RealmRaidAssets
        t = self.setup_task(ScriptTask)
        t.config.ryou_toppa = SimpleNamespace(raid_config=SimpleNamespace(random_delay=False))
        t.run_general_battle = Mock()
        self.play([{'I_TOPPA_RECORD'}], (t.C_AREA_1, {'I_TOPPA_RECORD', 'I_FIRE'}),
                  (RealmRaidAssets.I_FIRE, set()))
        with self.assertRaises(TransitionTimeout):
            t.attack_area(0)
        self.assert_done()
        t.run_general_battle.assert_not_called()


    def test_secret_tenth_layer_keeps_fallback_and_does_not_write_shared_coordinates(self):
        from tasks.Secret.script_task import ScriptTask
        t = self.setup_task(ScriptTask)
        t.O_SE_NO_PASS = Mock(ocr=Mock(return_value=(0, 0, 0, 0)))
        t.O_SE_NO_PASS_LAST = Mock(ocr=Mock(return_value=(435, 540, 70, 20)))
        t.O_SE_JADE = SimpleNamespace(roi=[327, 230, 25, 24], ocr=lambda _: 0)
        t.O_SE_GOLD = Mock(ocr=Mock(return_value=0))
        origin = tuple(t.C_SE_CLICK_LAYER.roi_front)
        self.play([{'I_SE_FIRE'}], (t.C_SE_CLICK_LAYER, {'I_SE_FIRE'}))
        self.assertEqual(t.find_battle(screenshot=True), 10)
        self.assertEqual(t.O_SE_JADE.roi, [327, 230, 25, 24])
        self.assertEqual(tuple(t.C_SE_CLICK_LAYER.roi_front), origin)
        self.assert_done()

    def test_raid_stale_fire_cannot_authorize_the_next_area(self):
        from tasks.RyouToppa.script_task import ScriptTask
        t = self.setup_task(ScriptTask)
        t.config.ryou_toppa = SimpleNamespace(raid_config=SimpleNamespace(random_delay=False))
        self.play([{'I_TOPPA_RECORD', 'I_FIRE'}])
        with self.assertRaises(GameStuckError):
            t.attack_area(0)
        self.assertFalse(self.events)

    def test_guild_rewards_wait_for_confirmation_without_repeated_claims(self):
        from tasks.KekkaiUtilize.script_task import ScriptTask
        t = self.setup_task(ScriptTask)
        assets = {'I_GUILD_ASSETS'}
        receive = {'I_GUILD_ASSETS_RECEIVE'}
        self.play([assets], (t.I_GUILD_ASSETS, assets, receive),
                  (t.I_GUILD_ASSETS_RECEIVE, *([receive] * 9), {'I_UI_REWARD'}),
                  (t.C_UI_REWARD, {'I_GUILD_AP'}),
                  (t.I_GUILD_AP, *([{'I_GUILD_AP'}] * 6), {'I_UI_REWARD'}),
                  (t.C_UI_REWARD, set()))
        self.assertTrue(t.check_guild_ap_or_assets())
        self.assert_done()

    def test_guild_ap_missing_receipt_is_not_success(self):
        from tasks.KekkaiUtilize.script_task import ScriptTask
        t = self.setup_task(ScriptTask)
        self.play([{'I_GUILD_AP'}], (t.I_GUILD_AP, {'I_GUILD_AP'}))
        self.assertFalse(t.check_guild_ap_or_assets())
        self.assert_done()

    def test_demon_letter_timeout_cannot_start_another_search(self):
        from tasks.DemonEncounter.script_task import ScriptTask
        t = self.setup_task(ScriptTask)
        self.play([{'I_DE_FIND'}])
        t._close_letter_reward()
        self.assertFalse(self.events)
        reward = {'I_UI_REWARD', 'I_DE_FIND'}
        self.play([reward], (t.I_DE_FIND, *([reward] * 16), {'I_DE_FIND'}))
        t._close_letter_reward()
        self.assert_done()

    def test_audit_finds_conditional_double_taps_and_same_target_old_helper(self):
        from dev_tools.audit_clicks import scan_source
        calls = list(scan_source("""
def run(self):
    if self.appear_then_click(choice):
        logger.info('selected')
        self.appear_then_click(confirm)
        continue_processing()
    if not self.wait_until_appear_then_click(claim):
        return
    self.ui_click_until_disappear(claim)
    if self.appear_then_click(a):
        self.ui_reward_appear_click(True)
        return
    if self.appear_then_click(b):
        self.wait_until_appear_then_click(c)
        return
    if self.appear_then_click(d):
        self.screenshot()
        self.click(e)
"""))
        self.assertEqual([line for line, _, _, labels in calls if '相邻输入' in labels], [3, 7])


    def test_friend_overlay_has_priority_over_friend_button_behind_it(self):
        t = self.setup_task()
        panel = {'I_L_FRIENDS'}
        self.play([panel | {'I_FRIENDSHIP_UP'}], (t.I_FRIENDSHIP_UP, panel),
                  (t.I_L_FRIENDS, panel | {'I_L_FRIENDS_SELECT'}),
                  (t.I_L_FRIENDS_SELECT, {'I_L_LOVE', 'I_L_COLLECT'}),
                  (t.I_L_COLLECT, {'I_UI_REWARD'}), (t.C_UI_REWARD, set()))
        t.run_friend_love()
        self.assert_done()

    def test_scroll_rechecks_dialog_and_panel_before_each_gesture(self):
        from tasks.RichMan.script_task import ScriptTask
        t = self.setup_task(ScriptTask)
        panel = {'I_SIDE_CHECK_SPECIAL'}
        blocked = panel | {'I_UI_CONFIRM'}
        target = panel | {'I_SP_SWIPE_CHECK_JADE'}
        self.play([blocked, set(), panel], (t.S_SP_DOWN, *([panel] * 6), blocked, panel),
                  (t.S_SP_DOWN, target))
        with patch('module.base.timer.time.time', side_effect=lambda: self.now):
            result = t.ui_scroll_find(t.S_SP_DOWN, [t.I_SP_SWIPE_CHECK_JADE],
                                      guard=lambda: t.appear(t.I_SIDE_CHECK_SPECIAL))
        self.assertIs(result, t.I_SP_SWIPE_CHECK_JADE)
        self.assert_done()
        self.assertGreaterEqual(self.times[1] - self.times[0], 3.75)

    def test_reading_zero_needs_two_consistent_frames_and_respects_deadline(self):
        t = self.setup_task()
        self.play([{'n': 0}, {'n': None}, {'n': 0}, {'n': 1}, {'n': 0}])
        self.assertEqual(t.ui_wait_value(lambda: t.device.image['n'], stage='计数'), 0)
        self.assertEqual(self.now, 101.5)
        with self.assertRaises(TransitionTimeout):
            t.ui_wait_value(lambda: None, stage='计数', timeout=2)
        self.assertEqual(self.now, 103.5)

    def test_task_timing_disabled_still_requires_result_and_stable_source(self):
        t = self.setup_task()
        t.config.script.anti_ban.click_timing_enable = False
        panel = {'I_GIFT_SIGN'}
        self.play([panel, set(), panel], (t.I_GIFT_SIGN, *([panel] * 11), {'I_UI_REWARD'}),
                  (t.C_UI_REWARD, set()))
        t.run_store_sign()
        self.assert_done()
        self.assertGreaterEqual(self.times[0], 101)
        self.assertGreaterEqual(self.times[1] - self.times[0], 2.75)
