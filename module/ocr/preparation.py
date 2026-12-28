"""Preload before dispatch and keep the shared model warm during long tasks."""
import threading
import time
from concurrent.futures import Future, TimeoutError

from module.exception import ScriptError
from module.logger import logger
from module.ocr.rpc import ModelProxy, _OCR_IDLE_SECONDS, _OCR_STARTUP_TIMEOUT_SECONDS


class OcrPreparation:
    """One lazy background worker per script. Never share a ZeroRPC socket across threads."""

    def __init__(self):
        self._condition = threading.Condition()
        self._thread = None
        self._closed = False
        self._active = False
        self._ready = None
        self._refresh_at = 0.0

    def prepare(self, *, active=False) -> Future:
        """Coalesce scheduled prefetch, task preparation and keepalive calls."""
        with self._condition:
            if self._closed:
                raise ScriptError('OCR 预热线程已关闭')
            starting = active and not self._active
            self._active = active
            if self._ready is None or (self._ready.done() and (
                    time.monotonic() >= self._refresh_at or (starting and self._ready.exception()))):
                self._ready = Future()
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name='ocr_prepare', daemon=True)
                self._thread.start()
            self._condition.notify()
            return self._ready

    def wait_ready(self, *, active=True):
        """Bound scheduler waits even if the RPC thread or its connection stalls."""
        ready = self.prepare(active=active)
        try:
            ready.result(timeout=_OCR_STARTUP_TIMEOUT_SECONDS)
        except TimeoutError as exc:
            raise ScriptError('等待 OCR 模型就绪超时') from exc

    def pause(self):
        with self._condition:
            self._active = False
            self._condition.notify()

    def close(self):
        with self._condition:
            self._closed = True
            if self._ready is not None and not self._ready.done():
                self._ready.set_exception(ScriptError('OCR 预热线程已关闭'))
            self._condition.notify()

    @staticmethod
    def _warmup():
        from module.server.setting import State

        proxy = ModelProxy(State.deploy_config.OcrClientAddress or '127.0.0.1:22268')
        try:
            if not proxy.warmup():
                raise ScriptError('OCR 服务未确认模型就绪')
        finally:
            proxy.client.close()

    def _run(self):
        while True:
            with self._condition:
                if self._closed:
                    return
                if self._ready.done():
                    if not self._active:
                        self._condition.wait()
                        continue
                    remaining = self._refresh_at - time.monotonic()
                    if remaining > 0:
                        self._condition.wait(remaining)
                        continue
                    self._ready = Future()
                ready = self._ready
            error = None
            try:
                self._warmup()
            except Exception as exc:
                error = ScriptError(f'OCR 预热失败，{exc}')
                logger.warning('OCR 预热失败，%s', type(exc).__name__)
            with self._condition:
                if self._closed:
                    return
                if error is not None:
                    self._refresh_at = time.monotonic() + 30
                    ready.set_exception(error)
                else:
                    self._refresh_at = time.monotonic() + _OCR_IDLE_SECONDS / 3
                    ready.set_result(True)
