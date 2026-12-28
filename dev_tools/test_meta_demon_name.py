"""Name-region regression from the 2026-11-12 10:28:29 error; no device.

Set META_DEMON_OCR_REPLAY=1 to replay through an already running local OCR
server. The fixture contains only the name strip and skill label.
"""
import copy
import json
import os
import unittest
from pathlib import Path

import cv2
import numpy as np

from tasks.MetaDemon.script_task import ScriptTask


class MetaDemonNameTest(unittest.TestCase):
    def image(self):
        crop = cv2.imread(str(Path(__file__).parent / 'fixtures/meta_demon_name.png'))
        self.assertIsNotNone(crop)
        image = np.zeros((720, 1280, 3), dtype=np.uint8)
        image[150:410, 490:570] = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)
        return image

    def test_name_region_contains_six_characters_and_excludes_skill(self):
        rule = ScriptTask.O_MD_BOSS_NAME
        x, y, w, h = rule.roi
        # Measured bounds on the saved failure: first glyph starts at y=163,
        # last glyph ends at y=320, skill label begins at y=341.
        self.assertLessEqual(x, 518)
        self.assertGreaterEqual(x + w, 545)
        self.assertLess(y, 163)
        self.assertGreater(y + h, 320)
        self.assertLess(y + h, 341)
        self.assertEqual(rule.crop(self.image(), rule.roi).shape, (h, w, 3))

    def test_generated_asset_agrees_with_source(self):
        entries = json.loads(Path('tasks/MetaDemon/md/ocr.json').read_text(encoding='utf-8'))
        entry = next(item for item in entries if item['itemName'] == 'md_boss_name')
        self.assertEqual(tuple(map(int, entry['roiFront'].split(','))),
                         tuple(ScriptTask.O_MD_BOSS_NAME.roi))
        self.assertEqual(entry['roiFront'], entry['roiBack'])

    @unittest.skipUnless(os.environ.get('META_DEMON_OCR_REPLAY') == '1',
                         'Requires an existing local OCR server; never starts one')
    def test_saved_error_name_through_existing_ocr_server(self):
        from module.ocr.rpc import get_ocr_client
        task = ScriptTask.__new__(ScriptTask)
        rule = copy.copy(task.O_MD_BOSS_NAME)
        rule.__dict__['model'] = copy.copy(get_ocr_client('127.0.0.1:22268'))
        rule.model.save_log = False
        task.O_MD_BOSS_NAME = rule
        image = self.image()
        self.assertEqual(task._detect_boss_name(image), '鬼王酒吞童子')
        # Raising only the old ROI's upper boundary also includes the skill
        # label, which the real detector merges into the long name.
        rule.roi = (490, 150, 80, 260)
        self.assertNotEqual(task._detect_boss_name(image), '鬼王酒吞童子')
        rule.roi = (490, 170, 80, 240)
        self.assertEqual(task._detect_boss_name(image), '')


if __name__ == '__main__':
    unittest.main()
