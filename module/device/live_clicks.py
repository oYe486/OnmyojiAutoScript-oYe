"""Best-effort local, bounded click telemetry. No frames, file writes or network."""
from contextvars import ContextVar
from functools import lru_cache
import hashlib
import json
import mmap
import os
from pathlib import Path
from time import monotonic, time_ns

# The video reader uses the same Windows session, project and configuration.
# One script process writes per configuration. Readers check both sequence
# numbers and reject torn or expired slots instead of locking device input.
SLOTS, SIZE = 32, 4096
_ROOT = os.path.normcase(str(Path(__file__).resolve().parents[2]))
_pending = ContextVar("monitor_sample", default=None)
_match = ContextVar("monitor_match", default=None)


def recognized(device, target):
    """Remember the actual matched image region, never a search rectangle."""
    try:
        _match.set((monotonic(), id(device), id(device.image), target.name, tuple(target.roi_front)))
    except Exception:
        _match.set(None)


def sampled(point, area=None, polygon=None):
    """Associate only the exact objects returned by the sampler with a region."""
    _pending.set((monotonic(), point, area, polygon))
    return point


def take_sample(x, y):
    sample = _pending.get()
    if sample is not None:
        _pending.set(None)
        when, point, area, polygon = sample
        if monotonic() - when < 2 and point[0] is x and point[1] is y:
            return area, polygon
    return None


@lru_cache(maxsize=4)
def _buffer(profile):
    key = hashlib.sha256((_ROOT + '\0' + profile).encode()).hexdigest()
    return mmap.mmap(-1, SLOTS * SIZE, tagname='Local\\OASX_clicks_' + key)


def publish(device, name, x, y, sample):
    """Called after a successful backend tap. Never affect the task on failure."""
    try:
        match = _match.get()
        _match.set(None)
        profile = device.config.config_name
        if not profile or os.name != 'nt':
            return
        buf = _buffer(profile)
        stamp = time_ns()
        frame = getattr(device, 'image', None)
        height, width = frame.shape[:2] if frame is not None else (720, 1280)
        event = dict(ms=stamp // 1000000, x=int(x), y=int(y), w=int(width), h=int(height),
                     label=str(name)[:80])
        if match:
            when, owner, image, target, box = match
            if (owner == id(device) and image == id(frame) and name == target
                    and monotonic() - when < 2 and len(box) == 4):
                event['match'] = [float(n) for n in box]
        if sample:
            area, polygon = sample
            if polygon is not None and 3 <= len(polygon) <= 80:
                event['polygon'] = [[float(a), float(b)] for a, b in polygon]
            elif area is not None:
                event['rect'] = [float(n) for n in area]
        data = json.dumps(event, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()
        if len(data) > SIZE - 16:
            return
        index = getattr(device, '_monitor_slot', 0)
        offset = index * SIZE
        device._monitor_slot = (index + 1) % SLOTS
        tag = stamp.to_bytes(8, 'little')
        buf[offset:offset + SIZE] = tag + data.ljust(SIZE - 16, b'\0') + tag
    except Exception:
        # An unavailable monitor or invalid metadata is never an input failure.
        pass
