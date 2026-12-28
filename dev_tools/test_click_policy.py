"""新截图决定何时提交。所有输入都交给模拟后端。"""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from module.atom.click import RuleClick
from module.base.click_policy import NAVIGATION, SUBMIT, prepared_click
from module.base.ui_transition import TransitionTimeout, UITransition
from module.device.control import Control
from tasks.base_task_parent import BaseTaskParent


class ClickPolicyTest(unittest.TestCase):
    def setUp(self):
        self.now = 100.
        self.config = SimpleNamespace(script=SimpleNamespace(
            anti_ban=SimpleNamespace(click_timing_enable=True),
            device=SimpleNamespace(control_method='minitouch')))
        self.tap = Mock()
        self.device = SimpleNamespace(
            config=self.config, click_methods={'minitouch': self.tap}, click_adb=Mock(),
            _invalidate_image_batch_cache=Mock(), handle_control_check=Mock(),
            _format_action_duration=Control._format_action_duration)
        self.button = RuleClick((1, 1, 40, 40), (1, 1, 40, 40), name='entry')
        self.task = SimpleNamespace(device=self.device, config=self.config,
                                    screenshot=lambda: self.advance(.125), click=self.click)
        delay = patch('module.device.control.time.sleep')
        self.wait = delay.start()
        self.addCleanup(delay.stop)

    def advance(self, seconds):
        self.now += seconds

    def click(self, target):
        Control.click(self.device, *target.coord(), control_name=target.name)

    def step(self, policy=NAVIGATION):
        return UITransition(self.task, '测试', policy, self.now + 15, clock=lambda: self.now)

    def test_samples_once_and_observes_during_reaction_without_stacking(self):
        with patch('module.base.ui_transition.random.uniform', return_value=.625) as draw:
            step = self.step()
            for i in range(5):
                step.frame()
                self.assertEqual(step.submit(self.button), i == 4)
            draw.assert_called_once_with(*NAVIGATION.reaction)
        self.wait.assert_not_called()
        self.assertEqual(step.last_click, 100.625)
        self.device.handle_control_check.assert_called_once_with('entry')
        self.device._invalidate_image_batch_cache.assert_called_once()
        self.tap.assert_called_once()
        self.click(self.button)
        self.wait.assert_called_once()

    def test_slow_capture_already_consumed_reaction_and_trace_is_optional(self):
        self.task.screenshot = lambda: self.advance(.6)
        # Windows 上整体恢复 os.environ 会删除空值的 Git 环境变量，限定在本模块的读取。
        env = {'OAS_CLICK_TRACE': '1'}
        with patch('module.base.click_policy.os', SimpleNamespace(environ=env)), \
                patch('module.base.ui_transition.logger.info') as log:
            step = self.step()
            step.frame()
            self.assertFalse(step.submit(self.button))
            step.frame()
            self.assertTrue(step.submit(self.button))
            self.wait.assert_not_called()
            self.advance(.75)
            step.finish()
            message = log.call_args.args[0]
            for token in ('截图=2帧/1.200s', '末次响应=0.750s', '次数=1', '总计=1.950s'):
                self.assertIn(token, message)
            log.reset_mock()
            env['OAS_CLICK_TRACE'] = '0'
            step.finish()
            log.assert_not_called()

    def test_expired_during_recognition_cannot_submit(self):
        step = self.step()
        step.frame()
        step.submit(self.button)
        self.advance(.5)
        step.frame()
        self.advance(15)
        with self.assertRaises(TransitionTimeout):
            step.submit(self.button)
        self.tap.assert_not_called()

    def test_disabling_random_wait_keeps_position_and_fresh_frame_checks(self):
        self.config.script.anti_ban.click_timing_enable = False
        step = self.step()
        for position in (0, 1, 8, 8, 9, None, 8, 8, 8):
            step.frame()
            if position is not None:
                self.assertFalse(step.submit(self.button, position=(position, 5)))
        step.frame()
        self.assertTrue(step.submit(self.button, position=(8, 5)))
        self.wait.assert_not_called()

    def test_special_timing_and_failed_device_input_do_not_leak(self):
        self.task.uses_task_click_timing = True
        step = self.step()
        for _ in range(4):
            step.frame()
            step.submit(self.button)
        self.wait.assert_called_once()
        self.wait.reset_mock()
        with self.assertRaisesRegex(RuntimeError, 'stop'):
            with prepared_click(self.device, self.button.name):
                self.click(RuleClick((1, 1, 40, 40), (1, 1, 40, 40), name='other'))
                self.tap.side_effect = RuntimeError('stop')
                self.click(self.button)
        self.tap.side_effect = None
        self.click(self.button)
        self.assertEqual(self.wait.call_count, 2)

    def test_confirmation_is_never_replayed(self):
        step = self.step(SUBMIT)
        for _ in range(40):
            step.frame()
            step.submit(self.button)
        self.tap.assert_called_once()

    def test_ui_click_timeout_cannot_be_renewed_by_sending_input(self):
        task = SimpleNamespace(screenshot=lambda: self.advance(.25), appear=lambda _: False,
                               click=Mock(return_value=True))
        with patch('tasks.base_task_parent.monotonic', side_effect=lambda: self.now):
            self.assertFalse(BaseTaskParent.ui_click(task, self.button, object(), timeout=2))
        self.assertEqual(self.now, 102)
        self.assertEqual(task.click.call_count, 7)
