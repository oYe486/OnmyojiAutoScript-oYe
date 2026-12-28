"""OCR worker limits and timing diagnostics without loading models or devices."""
import os
import runpy
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
import psutil
import gevent

from module.image.wire import encode_image
from module.ocr import common, power, rpc
from module.ocr.common import BoxedResult, OcrLogger, ocr_parallelism


class OcrParallelismTest(unittest.TestCase):
    def test_auto_respects_available_processors_and_limits_model_copies(self):
        with patch.object(psutil, 'Process') as process:
            for count, expected in (
                (1, (1, 1)), (2, (1, 1)), (4, (1, 2)), (8, (1, 4)),
                (20, (1, 6)), (24, (2, 6)), (64, (2, 6)),
            ):
                with self.subTest(count=count):
                    process.return_value.cpu_affinity.return_value = list(range(count))
                    self.assertEqual(ocr_parallelism(), expected)

    def test_explicit_workers_share_the_inference_budget(self):
        with patch.object(psutil, 'Process') as process:
            process.return_value.cpu_affinity.return_value = list(range(20))
            self.assertEqual(ocr_parallelism(2), (2, 5))
            self.assertEqual(ocr_parallelism(3), (3, 3))
            self.assertEqual(ocr_parallelism(20), (20, 1))

    def test_fallback_when_affinity_or_cpu_count_is_unavailable(self):
        with patch.object(psutil, 'Process', side_effect=psutil.AccessDenied()), \
                patch.object(common.os, 'cpu_count', return_value=8) as count:
            self.assertEqual(ocr_parallelism(), (1, 4))
            count.return_value = None
            self.assertEqual(ocr_parallelism(), (1, 1))

    def test_paddle_receives_thread_count_without_changing_models(self):
        paddle = Mock()
        with patch.dict(sys.modules, {'paddleocr': SimpleNamespace(PaddleOCR=paddle)}):
            text_system = runpy.run_path(str(Path(rpc.__file__).with_name('ppocr.py')))['TextSystem']
        for size in ('medium', 'small'):
            with self.subTest(size=size):
                text_system(model_size=size, intra_op_num_threads=3)
                args = paddle.call_args.kwargs
                self.assertEqual(args['engine'], 'onnxruntime')
                expected = {'intra_op_num_threads': 3}
                if size == 'medium':
                    expected['enable_mem_pattern'] = False
                self.assertEqual(args['engine_config'], expected)
                self.assertEqual(args['text_detection_model_name'], f'PP-OCRv6_{size}_det')
                self.assertEqual(args['text_recognition_model_name'], f'PP-OCRv6_{size}_rec')

    def _server_blas_setting(self, process_name, *, env=None, run_name='__mp_main__'):
        entry = Path(__file__).resolve().parents[1] / 'server.py'
        # Keep the native Windows environment intact. Clearing and restoring
        # os.environ removes inherited variables with empty values.
        child_env = os.environ.copy()
        for key in ('OPENBLAS_NUM_THREADS', 'GOTO_NUM_THREADS', 'OMP_NUM_THREADS'):
            child_env.pop(key, None)
        child_env.update(env or {})
        with patch.object(os, 'environ', child_env), patch.object(sys, 'platform', 'win32'), \
                patch('multiprocessing.current_process', return_value=SimpleNamespace(name=process_name)):
            runpy.run_path(str(entry), run_name=run_name)
            return child_env.get('OPENBLAS_NUM_THREADS')

    def test_only_spawned_ocr_server_limits_blas(self):
        self.assertEqual(self._server_blas_setting('ocr_server'), '1')
        self.assertIsNone(self._server_blas_setting('ocr_server', run_name='server'))
        for name in ('MainProcess', 'image_server', 'script_worker'):
            with self.subTest(name=name):
                self.assertIsNone(self._server_blas_setting(name))

    def test_spawn_respects_explicit_blas_and_openmp_settings(self):
        for key in ('OPENBLAS_NUM_THREADS', 'GOTO_NUM_THREADS', 'OMP_NUM_THREADS'):
            with self.subTest(key=key):
                actual = self._server_blas_setting('ocr_server', env={key: '4'})
                self.assertEqual(actual, '4' if key == 'OPENBLAS_NUM_THREADS' else None)


class OcrPowerTest(unittest.TestCase):
    def setUp(self):
        self.kernel = Mock()
        self.scope = power._WindowsInferencePower(self.kernel)
        self.ac, self.saver = 1, 0
        self.policy = (0, 0)
        self.controls = []

        def status(ptr):
            ptr._obj.ac, ptr._obj.saver = self.ac, self.saver
            return True

        def read(handle, kind, ptr, size):
            ptr._obj.control, ptr._obj.state = self.policy
            return True

        def write(handle, kind, ptr, size):
            self.policy = ptr._obj.control, ptr._obj.state
            self.controls.append(self.policy)
            return True

        self.kernel.GetSystemPowerStatus.side_effect = status
        self.kernel.GetProcessInformation.side_effect = read
        self.kernel.SetProcessInformation.side_effect = write

    def test_overlapping_calls_restore_only_after_last_exit_even_on_failure(self):
        with self.assertRaisesRegex(ValueError, 'inference'):
            with self.scope:
                with self.scope:
                    self.assertEqual(self.policy, (1, 0))
                self.assertEqual(self.controls, [(1, 0)])
                raise ValueError('inference')
        self.assertEqual(self.controls, [(1, 0), (0, 0)])

    def test_battery_saver_unknown_power_or_explicit_policy_leave_settings_alone(self):
        for ac, saver, policy in (
            (0, 0, (0, 0)), (255, 0, (0, 0)), (1, 1, (0, 0)),
            (1, 0, (1, 1)), (1, 0, (1, 0)), (1, 0, (4, 4)),
        ):
            self.ac, self.saver, self.policy = ac, saver, policy
            with self.scope:
                self.assertFalse(self.controls)
        self.kernel.SetProcessInformation.assert_not_called()

    def test_manual_policy_change_during_inference_is_preserved(self):
        with self.scope:
            self.policy = (1, 1)
        self.assertEqual(self.controls, [(1, 0)])
        self.assertEqual(self.policy, (1, 1))

    def test_failed_restore_is_retried_before_the_next_request(self):
        with self.scope:
            write = self.kernel.SetProcessInformation.side_effect
            self.kernel.SetProcessInformation.side_effect = None
            self.kernel.SetProcessInformation.return_value = False
        self.kernel.SetProcessInformation.side_effect = write
        self.ac = 0
        with self.scope:
            self.assertEqual(self.policy, (0, 0))

    def test_unsupported_platform_and_api_failure_do_not_block_inference(self):
        with patch.object(power.sys, 'platform', 'linux'):
            with power.inference_power_scope():
                pass
        with patch.object(power.sys, 'platform', 'win32'), \
                patch.object(power.ctypes, 'WinDLL', side_effect=OSError(), create=True):
            with power.inference_power_scope():
                pass
        self.kernel.GetProcessInformation.side_effect = None
        self.kernel.GetProcessInformation.return_value = False
        with self.scope:
            self.assertFalse(self.controls)


class OcrRuntimeTest(unittest.TestCase):
    def setUp(self):
        with patch.object(psutil, 'Process') as process:
            process.return_value.cpu_affinity.return_value = list(range(20))
            self.runtime = rpc.OcrRuntime()
        self.addCleanup(self.runtime.shutdown)
        self.image = np.zeros((16, 32, 3), dtype=np.uint8)
        self.payload = encode_image(self.image)
        self.model = Mock(text_recognizer=None)
        self.model.ocr_single_line.return_value = ('private text', 0.98)
        self.model.detect_and_ocr.return_value = [
            BoxedResult(np.zeros((4, 2)), None, 'private text', 0.99)
        ]
        self.factory = Mock(return_value=self.model)
        models = patch.dict(sys.modules, {
            'module.ocr.ppocr': SimpleNamespace(TextSystem=self.factory),
        })
        models.start()
        self.addCleanup(models.stop)

    def test_warmup_and_both_apis_share_worker_and_reuse_models_by_size(self):
        self.assertTrue(self.runtime.warmup())
        self.assertEqual(self.runtime.ocr_single_line(self.payload), ('private text', 0.98))
        result = self.runtime.detect_and_ocr(self.payload, drop_score=0.65, box_thresh=0.74)
        self.assertEqual(result[0]['ocr_text'], 'private text')
        self.assertEqual(self.model.detect_and_ocr.call_args.kwargs, {
            'drop_score': 0.65, 'box_thresh': 0.74, 'unclip_ratio': None,
        })
        self.factory.assert_called_once_with(model_size='medium', intra_op_num_threads=6)
        self.runtime.ocr_single_line(self.payload, model_size='small')
        self.factory.assert_called_with(model_size='small', intra_op_num_threads=6)
        self.assertEqual(self.factory.call_count, 2)
        info = self.runtime.get_server_info()
        self.assertEqual(info['scheduler']['worker_count'], 1)
        self.assertEqual(info['scheduler']['intra_op_num_threads'], 6)
        self.assertEqual(info['loaded_worker_count'], 2)
        self.assertEqual(info['request_stats']['requests_succeeded'], 3)

    def test_power_scope_only_covers_inference_and_always_releases(self):
        events = []

        @contextmanager
        def scope():
            events.append('start')
            try:
                yield
            finally:
                events.append('end')

        self.runtime._inference_power = scope()
        self.runtime.warmup()
        self.assertFalse(events)

        def fail(_image):
            events.append('predict')
            raise ValueError('inference failed')

        self.model.ocr_single_line.side_effect = fail
        with self.assertRaisesRegex(ValueError, 'inference failed'):
            self.runtime.ocr_single_line(self.payload)
        self.assertEqual(events, ['start', 'predict', 'end'])

    def test_idle_monitor_releases_all_models_and_keeps_statistics(self):
        self.assertEqual(rpc._OCR_IDLE_SECONDS, 600)
        collected = threading.Event()
        with patch.object(rpc.gc, 'collect', side_effect=collected.set):
            self.runtime._start_idle_monitor()
            self.assertTrue(self.runtime.ping())
            self.assertEqual(self.runtime.get_server_info()['loaded_worker_count'], 0)
            self.runtime.warmup()
            before = self.runtime.ocr_single_line(self.payload, model_size='small')
            with self.runtime._idle:
                self.runtime._last_use -= 599
                self.runtime._idle.notify()
            self.assertFalse(collected.wait(0.05))
            self.runtime.warmup()
            self.factory.assert_any_call(model_size='medium', intra_op_num_threads=6)
            self.assertEqual(self.factory.call_count, 2)
            with self.runtime._idle:
                self.assertLess(rpc.time.monotonic() - self.runtime._last_use, 1)
                self.runtime._last_use -= 601
                self.runtime._idle.notify()
            self.assertTrue(collected.wait(3))
            info = self.runtime.get_server_info()
            self.assertEqual(info['loaded_worker_count'], 0)
            self.assertEqual(info['request_stats']['requests_succeeded'], 1)
            self.assertEqual(self.runtime.ocr_single_line(self.payload, model_size='small'), before)
            self.assertEqual(self.factory.call_count, 3)
            self.runtime.shutdown()
            self.assertFalse(self.runtime._reaper.is_alive())

    def test_active_and_queued_requests_prevent_expiration(self):
        entered, finish = threading.Event(), threading.Event()

        def infer(image):
            entered.set()
            self.assertTrue(finish.wait(4))
            return 'text', 1

        self.model.ocr_single_line.side_effect = infer
        self.runtime._start_idle_monitor()
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(self.runtime.ocr_single_line, self.payload)
            try:
                self.assertTrue(entered.wait(2))
                queued = pool.submit(self.runtime.ocr_single_line, self.payload)
                with self.runtime._idle:
                    self.runtime._last_use -= 601
                    self.runtime._idle.notify()
                self.assertTrue(self.runtime.warmup())
                self.assertEqual(self.runtime.get_server_info()['loaded_worker_count'], 1)
            finally:
                finish.set()
            self.assertEqual(first.result(), queued.result())
        self.assertEqual(self.factory.call_count, 1)
        self.assertLess(rpc.time.monotonic() - self.runtime._last_use, 1)

    def test_concurrent_cold_clients_share_one_load_without_blocking_the_rpc_hub(self):
        runtime = rpc.OcrRuntime({'worker_count': 3})
        self.addCleanup(runtime.shutdown)
        release = threading.Event()

        def load(**kwargs):
            if not release.wait(3):
                raise TimeoutError('RPC hub did not run while loading')
            return self.model

        self.factory.side_effect = load
        clients = [gevent.spawn(runtime.warmup) for _ in range(4)]
        clients.append(gevent.spawn(runtime.ocr_single_line, self.payload))
        try:
            gevent.sleep(0)
            self.assertTrue(runtime.ping())
            info = runtime.get_server_info()
            self.assertEqual(info['scheduler']['pending'], 1)
            self.assertEqual(info['loaded_worker_count'], 0)
            self.assertTrue(all(not client.ready() for client in clients))
        finally:
            release.set()
        self.assertEqual([client.get(timeout=3) for client in clients],
                         [True] * 4 + [('private text', 0.98)])
        self.factory.assert_called_once()
        self.assertFalse(runtime._warming)

    def test_failed_load_does_not_poison_other_clients_or_later_requests(self):
        self.factory.side_effect = [ValueError('load failed'), self.model]
        with self.assertRaisesRegex(ValueError, 'load failed'):
            self.runtime.warmup()
        self.assertTrue(self.runtime.warmup())
        self.assertEqual(self.runtime.ocr_single_line(self.payload), ('private text', 0.98))
        self.assertEqual(self.factory.call_count, 2)

    def test_new_request_can_enter_while_retired_workers_are_joining(self):
        self.runtime.warmup()
        retired = self.runtime._scheduler
        shutdown = retired.shutdown
        joining, finish = threading.Event(), threading.Event()

        def delayed_shutdown(**kwargs):
            joining.set()
            finish.wait(3)
            shutdown(**kwargs)

        with patch.object(retired, 'shutdown', side_effect=delayed_shutdown):
            self.runtime._last_use -= 601
            self.runtime._start_idle_monitor()
            try:
                self.assertTrue(joining.wait(2))
                with ThreadPoolExecutor(max_workers=1) as pool:
                    result = pool.submit(self.runtime.ocr_single_line, self.payload)
                    self.assertEqual(result.result(1), ('private text', 0.98))
            finally:
                finish.set()
        self.runtime.shutdown()
        self.assertEqual(self.factory.call_count, 2)
        self.assertEqual(self.runtime.get_server_info()['loaded_worker_count'], 1)

    def test_server_defers_complete_models_and_keeps_missing_model_fallback(self):
        for cache in (Path('models'), None):
            with self.subTest(cache=cache), patch.object(rpc, '_configure_bundled_paddlex_cache',
                                                        return_value=cache), \
                    patch.dict(sys.modules, {'onnxruntime': Mock()}), \
                    patch.object(rpc, 'OcrRuntime') as factory, \
                    patch.object(rpc.zerorpc, 'Server'):
                rpc.run_ocr_server('127.0.0.1', 12345)
                runtime = factory.return_value
                self.assertEqual(runtime.warmup.call_count, int(cache is None))
                runtime._start_idle_monitor.assert_called_once()
                runtime.shutdown.assert_called_once()

    def test_slow_requests_separate_stages_and_suppress_repeated_or_private_logs(self):
        clock = Mock()
        clock.perf_counter.side_effect = [
            0.0, 0.1, 0.2, 0.4,  # fast
            1.0, 1.1, 1.3, 2.6,  # slow
            3.0, 3.0, 3.0, 4.1,  # rate limited
            35.0, 35.0, 35.0, 36.0,  # threshold
        ]
        clock.process_time.return_value = 1.0
        with patch.object(rpc, 'time', clock), patch.object(rpc.logger, 'warning') as warn, \
                patch.object(OcrLogger, 'save_seconds', side_effect=[0, 0.1, 0, 0]):
            self.runtime.ocr_single_line(self.payload)
            warn.assert_not_called()
            self.runtime.ocr_single_line(self.payload, save_log=True)
            message = warn.call_args.args[0]
            for part in ('32x16', '排队=0.100s', '加载=0.200s', '识别=1.200s', '写日志=0.100s'):
                self.assertIn(part, message)
            self.assertNotIn('private text', message)
            self.runtime.detect_and_ocr(self.payload)
            warn.assert_called_once()
            self.runtime.detect_and_ocr(self.payload)
            self.assertEqual(warn.call_count, 2)
        self.assertEqual(self.runtime.get_server_info()['request_stats']['requests_succeeded'], 4)

    def test_timing_counts_all_writes_and_resets_between_requests(self):
        clock = Mock()
        clock.perf_counter.side_effect = [0, 0.02, 1, 1.04]
        with tempfile.TemporaryDirectory() as folder, patch.object(common, 'time', clock), \
                patch.object(OcrLogger, 'IMG_DIR', Path(folder) / 'images'), \
                patch.object(OcrLogger, 'TXT_DIR', Path(folder) / 'text'):
            OcrLogger.set_enabled(True)
            try:
                for _ in range(2):
                    OcrLogger.save(self.image, 'test', 'text', 0.9)
                self.assertAlmostEqual(OcrLogger.save_seconds(), 0.06)
            finally:
                OcrLogger.set_enabled(False)
            OcrLogger.save(self.image, 'test', 'text', 0.9)
            self.assertEqual(OcrLogger.save_seconds(), 0)
            self.assertEqual(clock.perf_counter.call_count, 4)

    def test_failed_vertical_request_restores_recognizer_and_logging(self):
        def fail(*args, **kwargs):
            self.assertTrue(OcrLogger.is_enabled())
            self.assertTrue(callable(self.model.text_recognizer))
            raise ValueError('inference failed')

        self.model.detect_and_ocr.side_effect = fail
        with self.assertRaisesRegex(ValueError, 'inference failed'):
            self.runtime.detect_and_ocr(self.payload, save_log=True, vertical=True)
        self.assertIsNone(self.model.text_recognizer)
        self.assertFalse(self.runtime._scheduler.submit(OcrLogger.is_enabled).result())
        self.assertEqual(self.runtime.get_server_info()['request_stats']['requests_failed'], 1)


if __name__ == '__main__':
    unittest.main()
