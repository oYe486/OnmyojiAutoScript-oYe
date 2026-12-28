"""Temporary execution-speed policy for the dedicated Windows OCR process."""
import ctypes
import sys
import threading
from contextlib import nullcontext


_PROCESS_POWER_THROTTLING = 4
_EXECUTION_SPEED = 1


class _PowerStatus(ctypes.Structure):
    _fields_ = [
        ('ac', ctypes.c_ubyte), ('battery', ctypes.c_ubyte),
        ('charge', ctypes.c_ubyte), ('saver', ctypes.c_ubyte),
        ('remaining', ctypes.c_uint32), ('full', ctypes.c_uint32),
    ]


class _ThrottlingState(ctypes.Structure):
    _fields_ = [
        ('version', ctypes.c_uint32), ('control', ctypes.c_uint32), ('state', ctypes.c_uint32),
    ]


class _WindowsInferencePower:
    """Share a process-wide policy only while one or more workers are busy."""

    def __init__(self, kernel):
        self._kernel = kernel
        self._process = kernel.GetCurrentProcess()
        self._lock = threading.Lock()
        self._active = 0
        self._changed = False

    def _policy(self):
        info = _ThrottlingState(1, 0, 0)
        if self._kernel.GetProcessInformation(
            self._process, _PROCESS_POWER_THROTTLING, ctypes.byref(info), ctypes.sizeof(info)
        ):
            return info.control, info.state
        return None

    def _set_control(self, control):
        info = _ThrottlingState(1, control, 0)
        return bool(self._kernel.SetProcessInformation(
            self._process, _PROCESS_POWER_THROTTLING, ctypes.byref(info), ctypes.sizeof(info)
        ))

    def _restore(self):
        # Keep a manual change made during inference. On a transient API
        # failure retain ownership and retry at the next request boundary.
        policy = self._policy()
        if policy is not None:
            self._changed = policy == (_EXECUTION_SPEED, 0) and not self._set_control(0)

    def __enter__(self):
        with self._lock:
            if not self._active and self._changed:
                self._restore()
            if not self._active and not self._changed:
                status = _PowerStatus()
                # Respect battery saver and any explicit process policy. Never
                # change the power plan, priority class or processor affinity.
                self._changed = (
                    self._kernel.GetSystemPowerStatus(ctypes.byref(status))
                    and status.ac == 1 and status.saver == 0
                    and self._policy() == (0, 0)
                    and self._set_control(_EXECUTION_SPEED)
                )
            self._active += 1
        return self

    def __exit__(self, exc_type, exc, tb):
        with self._lock:
            self._active -= 1
            if not self._active and self._changed:
                self._restore()


def inference_power_scope():
    """Use only inside the standalone OCR server. Unsupported APIs are optional."""
    if sys.platform == 'win32':
        try:
            kernel = ctypes.WinDLL('kernel32')
            kernel.GetCurrentProcess.restype = ctypes.c_void_p
            signature = (ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32)
            kernel.GetProcessInformation.argtypes = signature
            kernel.SetProcessInformation.argtypes = signature
            return _WindowsInferencePower(kernel)
        except (AttributeError, OSError):
            pass
    return nullcontext()
