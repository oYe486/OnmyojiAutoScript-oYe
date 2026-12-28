import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from fastapi import HTTPException

from module.device.diagnostic_cache import capture, record, quotas
from module.server import log_service
from module.server.error_evidence import persist, expire, write_zip
from module.server.diagnostic_routes import CacheOptions, Review, change_options, read_options, review
from module.server.config_manager import ConfigManager
from tasks.Script.config_error import Error


class Diagnostics(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for p in [patch.object(log_service, 'ERROR_LOG_ROOT', self.root),
                  patch.object(ConfigManager, 'config_dir', return_value=self.root)]:
            p.start()
            self.addCleanup(p.stop)
        self.service = log_service.log_browser_service
        self.error = Error()
        self.device = SimpleNamespace(config=SimpleNamespace(script=SimpleNamespace(error=self.error)))

    def frame(self, color):
        self.device.image = np.full((96, 128, 3), color, dtype=np.uint8)
        capture(self.device)
        return self.device._diagnostic_cache

    def test_quota_and_reuse(self):
        for n in range(4, 101):
            self.assertEqual(sum(quotas(n)), n-1)
        for i in range(100):
            cache = self.frame(i * 19 % 255)
            if i % 3 == 0:
                record(self.device, 'click', 'challenge', (31, 16))
            self.assertLessEqual(len(cache.frames()), 10)
        self.assertGreater(len(cache.frames()), 4)
        for i in range(60):
            cache = self.frame(99)
        self.assertIn('action', [r['kind'] for r in cache.frames()])
        self.assertIs(cache.frames()[-1]['image'], self.device.image)
        self.assertFalse(list(self.root.iterdir()))
        self.error.smart_cache = False
        self.error.screenshot_length = 2
        self.frame(0)
        self.frame(5)
        self.assertEqual(len(self.frame(8).frames()), 2)
        self.error.save_error = False
        capture(self.device)
        self.assertFalse(hasattr(self.device, '_diagnostic_cache'))

    def test_report_review_archive_and_cleanup(self):
        cache = self.frame(12)
        record(self.device, 'match', 'ok', (1, 2, 3, 4), 0.968)
        record(self.device, 'click', 'ok', (4, 5))
        self.frame(127)
        self.device.screenshot_deque = cache.frames()
        log = self.root / 'offline.txt'
        log.write_text('token=abc123\nlast line', encoding='utf8')
        folder = persist(self.root, 'test', 'AreaBoss', RuntimeError('timeout'), self.device, log, self.error)
        self.assertEqual(self.service.list_error_logs()['items'][0]['diagnosis']['task'], 'AreaBoss')
        detail = self.service.get_error_detail(folder.name)
        self.assertEqual(len(detail['images']), 2)
        self.assertEqual(detail['diagnosis']['frames'][0]['action']['coords'], [4, 5])
        self.assertEqual(detail['diagnosis']['frames'][0]['match']['score'], 0.968)
        file = detail['images'][0]['name']
        data = io.BytesIO()
        write_zip(self.service, folder.name, [file], data)
        with zipfile.ZipFile(data) as z:
            self.assertEqual(z.namelist(), ['log.txt', 'screenshots/'+file])
            self.assertNotIn(b'abc123', z.read('log.txt'))
        with self.assertRaises(ValueError):
            write_zip(self.service, folder.name, ['../hi.png'], data)
        for pin in [True, False]:
            review(folder.name, Review(favorite=pin, status='已修复'))
            expire(self.root, 'test', 9999999999999)
            self.assertEqual(folder.exists(), pin)
        old = self.root / 'test_1555555555555'
        old.mkdir()
        (old / 'log.txt').write_text('0123456789')
        expire(self.root, 'test', 9999999999999)
        self.assertEqual(log_service.log_browser_service.get_error_detail(old.name, 4)['log']['content'], '6789')

    def test_legacy_length_and_log_only(self):
        file = self.root / 'old.json'
        file.write_text('{"script":{"error":{"screenshot_length":1}}}')
        self.assertFalse(read_options('old').smart_cache)
        folder = persist(self.root, 'old', 'Device', IOError('offline'), None, None, self.error)
        output = io.BytesIO()
        write_zip(self.service, folder.name, [], output)
        with zipfile.ZipFile(output) as z:
            self.assertEqual(z.namelist(), ['log.txt'])
            self.assertIn(b'offline', z.read('log.txt'))

    def test_config_scope(self):
        file = self.root / 'test.json'
        file.write_text('{"script":{"error":{"notify_enable":true,"notify_config":"private"}}}')
        data = read_options('test').model_dump()
        self.assertNotIn('notify_config', data)
        self.assertEqual(data['screenshot_length'], 10)
        with self.assertRaises(HTTPException):
            change_options('test', CacheOptions(screenshot_length=4))
        change_options('test', CacheOptions(save_error=False))
        saved = json.loads(file.read_text())['script']['error']
        self.assertFalse(saved['save_error'])
        self.assertTrue(saved['notify_enable'])
