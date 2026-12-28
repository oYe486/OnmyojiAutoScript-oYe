"""对弈竞猜弹窗与单次提交。使用虚拟截图和时钟，不发起网络请求。"""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from dev_tools.test_task_click_feedback import Replay
from module.base.ui_transition import TransitionTimeout
from tasks.FrogBoss.script_task import ScriptTask


class BettingFlowTests(Replay):
    def setUp(self):
        super().setUp()
        t = self.load(ScriptTask)
        t.click = Mock(wraps=t.click)
        self.select = SimpleNamespace(name='FB_GOLD_30_SELECT')
        self.panel = {'I_GOLD_30', 'I_BET_SURE'}
        self.mall = {'I_FROG_MALL', 'I_FORG_MALL_CLOSE'}

    def test_finish_requires_same_marker_in_second_frame(self):
        t = self.task
        self.play([{'I_BETTED'}, set(), {'I_FROG_BOSS_REST'}, {'I_BETTED'}])
        self.assertIs(t.confirm_bet(), t.I_BETTED)
        self.assertGreaterEqual(self.now, 101.25)
        self.assertFalse(self.events)

    def test_mall_has_priority_over_betting_and_resumes_after_close(self):
        t = self.task
        self.play([self.panel | self.mall | {'I_BETTED'}], (t.I_FORG_MALL_CLOSE, self.panel),
                  (self.select, self.panel), (t.I_BET_SURE, {'I_BETTED'}))
        self.assertIs(t.confirm_bet(), t.I_BETTED)
        self.assert_done()

    def test_mall_returning_to_bet_entries_hands_back_to_main_loop(self):
        t = self.task
        self.play([self.mall], (t.I_FORG_MALL_CLOSE, {'I_BET_LEFT', 'I_BET_RIGHT'}))
        self.assertIsNone(t.confirm_bet())
        self.assert_done()

    def test_reward_overlay_and_confirmation_hide_clickable_background(self):
        t = self.task
        self.play([self.panel | {'I_GOLD_30_CHECK'}], (t.C_BET_REWARD_CLOSE, self.panel),
                  (self.select, self.panel), (t.I_BET_SURE, *([self.panel] * 16), self.panel | {'I_UI_CONFIRM'}),
                  (t.I_UI_CONFIRM, {'I_BETTED'}))
        self.assertIs(t.confirm_bet(), t.I_BETTED)
        self.assert_done()
        self.assertEqual(t.C_BET_REWARD_CLOSE.coord(), (1075, 452))
        selection = t.click.call_args_list[1].args[0]
        x, y, width, height = t.I_GOLD_30.roi_front
        sx, sy, sw, sh = selection.roi_front
        self.assertEqual(selection.profile, 'High')
        self.assertGreaterEqual(sx, x)
        self.assertLessEqual(sx + sw, x + width)
        self.assertGreaterEqual(sy, y)
        self.assertLess(sy + sh, y + height // 2)

    def test_cannot_submit_before_selecting_amount(self):
        self.play([{'I_BET_SURE'}])
        with self.assertRaises(TransitionTimeout):
            self.task.confirm_bet()
        self.assertFalse(self.events)

    def test_no_response_cannot_resubmit_or_reselect_amount(self):
        t = self.task
        self.play([self.panel], (self.select, self.panel), (t.I_BET_SURE, self.panel))
        with self.assertRaises(TransitionTimeout):
            t.confirm_bet()
        self.assert_done()
        self.assertEqual(self.now, 120)

    def test_already_betted_and_rest_end_without_clicking(self):
        for marker in (self.task.I_BETTED, self.task.I_FROG_BOSS_REST):
            with self.subTest(marker=marker.name):
                self.play([{marker.name}])
                self.assertIs(self.task.confirm_bet(), marker)
                self.assertFalse(self.events)

    def test_mall_after_submission_cannot_reset_budget(self):
        t = self.task
        self.play([self.panel], (self.select, self.panel), (t.I_BET_SURE, self.mall),
                  (t.I_FORG_MALL_CLOSE, self.panel))
        with self.assertRaises(TransitionTimeout):
            t.confirm_bet()
        self.assert_done()
        self.assertEqual(self.now, 120)

    def test_unrelated_confirmation_never_authorizes_a_bet(self):
        self.play([self.panel | {'I_UI_SURE'}])
        with self.assertRaises(TransitionTimeout):
            self.task.confirm_bet()
        self.assertFalse(self.events)


if __name__ == '__main__':
    unittest.main()
