"""Bounded snapshots of existing frames. No device calls or disk I/O."""
from collections import deque
from datetime import datetime
from time import monotonic

import cv2
import numpy as np


def quotas(n, actions=3, pages=3):
    if actions > 0 and pages > 0 and actions + pages <= n - 2:
        return actions, pages, n - 1 - actions - pages
    return n // 3, (n - 1) // 3, (n + 1) // 3


def policy(error):
    n = min(100, max(1, int(error.screenshot_length)))
    return (n, getattr(error, 'smart_cache', True) and n >= 4,
            getattr(error, 'dedup_frames', True),
            *quotas(n, getattr(error, 'action_frames', 3), getattr(error, 'page_frames', 3)),
            getattr(error, 'history_seconds', 60), getattr(error, 'record_actions', True))


class FrameCache:
    def __init__(self, options):
        self.options = options
        self.limit, self.smart, self.dedup, a, p, r, self.seconds, self.record = options
        self.buckets = {key: deque(maxlen=size) for key, size in
                        [('action', a), ('page', p), ('recent', r if self.smart else self.limit - 1)]}
        self.events = deque(maxlen=2048)
        self.current = self.signature = None

    def capture(self, image):
        # Compare a sparse colour sample. Do not encode or copy full frames.
        sample = image[::12, ::12].copy()
        delta = (255 if self.signature is None or self.signature.shape != sample.shape
                 else float(np.mean(cv2.absdiff(sample, self.signature))))
        changed = delta >= 10
        duplicate = self.dedup and delta < 2
        if self.current and self.current['kind'] == 'recent' and not duplicate:
            self.buckets['recent'].append(self.current)
        self.current = dict(time=datetime.now(), image=image, kind='recent')
        if not duplicate:
            self.signature = sample
        if self.smart and changed:
            self._keep('page')

    def _keep(self, kind):
        frame = self.current
        old = frame['kind']
        if old == kind:
            return
        if old in ('page', 'action'):
            self.buckets[old].pop()
        frame['kind'] = kind
        self.buckets[kind].append(frame)

    def note(self, kind, name, coords=(), score=None):
        if self.current is None:
            return
        if self.smart and kind != 'match':
            self._keep('action')
        if not self.record:
            return
        point = [int(v) for v in coords[:4]]
        entry = dict(kind=kind, name=str(name)[:100], coords=point)
        if isinstance(score, (int, float, np.floating)) and np.isfinite(score):
            entry['score'] = round(float(score), 4)
        if kind == 'match' and self.current.get('match') == entry:
            return
        self.current['match' if kind == 'match' else 'action'] = entry
        self.events.append((monotonic(), dict(**entry, time=datetime.now().isoformat(timespec='milliseconds'),
                                             frame=self.current['time'].isoformat())))

    def history(self):
        start = monotonic() - self.seconds
        return [event for t, event in list(self.events) if t >= start]

    def frames(self):
        if self.current is None:
            return []
        items = [row for bucket in self.buckets.values() for row in bucket if row is not self.current]
        return sorted(items, key=lambda row: row['time']) + [dict(self.current, kind='last')]


def capture(device):
    error = device.config.script.error
    if not error.save_error:
        device.__dict__.pop('_diagnostic_cache', None)
        return
    options = policy(error)
    cache = device.__dict__.get('_diagnostic_cache')
    if not cache or cache.options != options:
        cache = device._diagnostic_cache = FrameCache(options)
    cache.capture(device.image)


def record(device, kind, name, coords=(), score=None):
    cache = getattr(device, '__dict__', {}).get('_diagnostic_cache')
    if cache is not None:
        try:
            cache.note(kind, name, coords, score)
        except (TypeError, ValueError, IndexError, OverflowError):
            # Optional recognition metadata must never interrupt an input.
            return
