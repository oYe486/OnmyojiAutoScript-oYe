"""Offline OCR scheduling tests. Never connect to a running OCR service."""
import threading
import unittest
from datetime import datetime, timedelta
from unittest.mock import Mock, patch

from module.exception import ScriptError
from module.ocr import preparation
from script import Script


class OcrPreparationTest(unittest.TestCase):
    def setUp(self):
        self.pre = preparation.OcrPreparation()
        self.pre._warmup = Mock()
        self.addCleanup(self.stop)

    def stop(self):
        self.pre.close()
        if self.pre._thread is not None:
            self.pre._thread.join(2)
            self.assertFalse(self.pre._thread.is_alive())

    def test_prefetch_and_dispatch_share_one_call_and_active_tasks_refresh(self):
        entered, finish, refreshed = threading.Event(), threading.Event(), threading.Event()

        def load():
            if entered.is_set():
                refreshed.set()
            entered.set()
            finish.wait(2)

        self.pre._warmup.side_effect = load
        future = self.pre.prepare()
        self.assertTrue(entered.wait(1))
        self.assertIs(self.pre.prepare(active=True), future)
        self.assertFalse(future.done())
        finish.set()
        self.assertTrue(future.result(2))
        self.pre._warmup.assert_called_once()
        with self.pre._condition:
            self.pre._refresh_at = 0
            self.pre._condition.notify()
        self.assertTrue(refreshed.wait(2))
        self.pre.pause()
        with self.pre._condition:
            self.pre._refresh_at = 0
            refreshed.clear()
            self.pre._condition.notify()
        self.assertFalse(refreshed.wait(0.05))
        self.assertEqual(self.pre._warmup.call_count, 2)

    def test_preload_failure_can_retry_at_dispatch(self):
        self.pre._warmup.side_effect = [ValueError('load'), None]
        with self.assertRaises(ScriptError):
            self.pre.prepare().result(2)
        self.assertTrue(self.pre.prepare(active=True).result(2))

    def test_stalled_preparation_cannot_block_dispatch_or_shutdown_forever(self):
        entered, finish = threading.Event(), threading.Event()
        def stalled():
            entered.set()
            finish.wait(2)
        self.pre._warmup.side_effect = stalled
        pending = self.pre.prepare()
        try:
            self.assertTrue(entered.wait(1))
            with patch.object(preparation, '_OCR_STARTUP_TIMEOUT_SECONDS', 0.01), \
                    self.assertRaisesRegex(ScriptError, '超时'):
                self.pre.wait_ready()
            self.pre.close()
            with self.assertRaisesRegex(ScriptError, '关闭'):
                pending.result(1)
            with self.assertRaisesRegex(ScriptError, '关闭'):
                self.pre.prepare()
        finally:
            finish.set()

    def test_immediate_handoff_does_not_pause_the_parent_keepalive(self):
        runner = Script.__new__(Script)
        runner._ocr = Mock()
        runner.__dict__['config'] = Mock()
        runner.immediate_execution.servicing = True
        runner.wait_until(datetime.now() - timedelta(seconds=5))
        runner._ocr.pause.assert_not_called()
        runner.immediate_execution.servicing = False
        runner.wait_until(datetime.now() - timedelta(seconds=5))
        runner._ocr.pause.assert_called_once()

    def test_only_real_upcoming_task_triggers_prefetch(self):
        now = datetime.now()
        for seconds, maintenance, expected in (
                (None, False, 0), (60, False, 0), (14, True, 0), (14, False, 1)):
            with self.subTest(seconds=seconds, maintenance=maintenance):
                runner = Script.__new__(Script)
                runner._ocr = Mock()
                runner._ocr_due = now + timedelta(seconds=seconds) if seconds else None
                runner.runtime = Mock()
                runner.runtime.has_wakeup_request.return_value = False
                runner.runtime.poll_idle_invitation.return_value = False
                runner.runtime._is_server_update_wait_active.return_value = maintenance
                runner.__dict__['config'] = Mock()
                runner.config.should_reload.return_value = False
                with patch('script.datetime') as clock, patch('script.time.sleep'):
                    clock.now.side_effect = [now, now, now + timedelta(seconds=32)]
                    self.assertTrue(runner.wait_until(now + timedelta(seconds=30)))
                self.assertEqual(runner._ocr.prepare.call_count, expected)
                self.assertNotIn('device', runner.__dict__)

    def test_warmup_failure_leaves_manual_request_unconsumed(self):
        from dev_tools.test_restart_compatibility import RestartCompatibilityTest

        runner, config = RestartCompatibilityTest().make_runner()
        config.task = Mock(manual_request='pending')
        config.manual_store = Mock()
        pre = runner._ocr
        pre.wait_ready.side_effect = ScriptError('cold')
        runner._handle_task_exception = Mock(side_effect=SystemExit)
        runner.run = Mock()
        with patch('script.logger'), self.assertRaises(SystemExit):
            runner.loop()
        config.manual_store.consume.assert_not_called()
        pre.wait_ready.assert_called_once()
        runner.run.assert_not_called()
        pre.close.assert_called_once()


if __name__ == '__main__':
    unittest.main()
