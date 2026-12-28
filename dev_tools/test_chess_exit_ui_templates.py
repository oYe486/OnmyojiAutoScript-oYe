"""Regression checks for Chess exit entry and confirmation dialog templates."""
import unittest
from pathlib import Path

import cv2
import numpy as np

from module.atom.image import RuleImage
from tasks.GameUi.assets import GameUiAssets


ROOT = Path(__file__).resolve().parents[1]
DIGEST_SCREENSHOT = ROOT / "tests" / "assets" / "chess_exit_ui_1280x720.png"
ROUND_EXIT_SCREENSHOT = ROOT / "tests" / "assets" / "chess_exit_round_ui_1280x720.png"

# name: (screenshot containing the template, ROI on that screenshot, PNG file)
RULES = {
    "I_CHESS_EXIT": (
        ROUND_EXIT_SCREENSHOT, (17, 13, 61, 61), "page_chess_exit.png"
    ),
    "I_CHESS_EXIT_SQUARE": (
        DIGEST_SCREENSHOT, (26, 17, 55, 48), "page_chess_exit_square.png"
    ),
    "I_CHESS_EXIT_CONFIRM": (
        DIGEST_SCREENSHOT, (663, 407, 188, 66), "page_chess_exit_confirm.png"
    ),
    "I_CHESS_EXIT_CANCEL": (
        DIGEST_SCREENSHOT, (436, 407, 184, 66), "page_chess_exit_cancel.png"
    ),
}


def imread(path):
    image = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise AssertionError(f"Cannot decode image: {path}")
    return image


class ChessExitUiTemplateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.digest_bgr = imread(DIGEST_SCREENSHOT)
        cls.digest_rgb = cv2.cvtColor(cls.digest_bgr, cv2.COLOR_BGR2RGB)
        cls.exit_bgr = imread(ROUND_EXIT_SCREENSHOT)
        cls.exit_rgb = cv2.cvtColor(cls.exit_bgr, cv2.COLOR_BGR2RGB)
        cls.screens = {
            DIGEST_SCREENSHOT: cls.digest_bgr,
            ROUND_EXIT_SCREENSHOT: cls.exit_bgr,
        }

    def fresh_rule(self, name, roi_back=None):
        asset = getattr(GameUiAssets, name)
        _, roi, filename = RULES[name]
        return RuleImage(
            roi_front=roi, roi_back=tuple(roi_back or roi), method=asset.method,
            threshold=asset.threshold, file=str(ROOT / "tasks" / "GameUi" / "page" / filename),
        )

    def test_generated_rule_geometry_and_template_dimensions_match(self):
        self.assertEqual(self.exit_bgr.shape[:2], (720, 1280))
        self.assertEqual(self.digest_bgr.shape[:2], (720, 1280))
        for name, (screenshot, roi, filename) in RULES.items():
            with self.subTest(rule=name):
                asset = getattr(GameUiAssets, name)
                x, y, w, h = roi
                template = imread(ROOT / "tasks" / "GameUi" / "page" / filename)
                self.assertEqual(template.shape[:2], (h, w))
                self.assertEqual(list(asset.roi_front), [x, y, w, h])
                self.assertEqual(list(asset.roi_back), [x, y, w, h])
                # Templates are exact crops from the corresponding real UI screenshot.
                np.testing.assert_array_equal(
                    template, self.screens[screenshot][y:y + h, x:x + w]
                )

    def test_round_exit_arrow_matches_current_gameplay_screenshot(self):
        rule = self.fresh_rule("I_CHESS_EXIT")
        self.assertTrue(rule.match(self.exit_rgb, threshold=rule.threshold))
        self.assertGreater(rule.max_val, 0.99)
        self.assertEqual(tuple(rule.front_center()), (47, 43))

    def test_both_exit_versions_and_confirm_cancel_match_their_real_screenshots(self):
        for name in RULES:
            with self.subTest(rule=name):
                screenshot, roi, _ = RULES[name]
                rule = self.fresh_rule(name)
                rgb = self.exit_rgb if screenshot == ROUND_EXIT_SCREENSHOT else self.digest_rgb
                self.assertTrue(rule.match(rgb, threshold=rule.threshold))
                self.assertGreater(rule.max_val, 0.99)
                self.assertEqual(tuple(rule.roi_front[:2]), tuple(roi[:2]))

    def test_both_exit_versions_are_independently_available(self):
        round_exit = self.fresh_rule("I_CHESS_EXIT")
        square_exit = self.fresh_rule("I_CHESS_EXIT_SQUARE")
        self.assertTrue(round_exit.match(self.exit_rgb))
        self.assertTrue(square_exit.match(self.digest_rgb))
        # 每一版只在对应的真实截图上高分，不能因兼容另一版而取代它。
        self.assertFalse(round_exit.match(self.digest_rgb))
        self.assertFalse(square_exit.match(self.exit_rgb))
        self.assertEqual(tuple(round_exit.front_center()), (47, 43))
        self.assertEqual(tuple(square_exit.front_center()), (53, 41))

    def test_round_exit_template_does_not_match_old_square_exit(self):
        # The previous PR template was cropped from a different (六道之门) back
        # arrow. It scored only ~0.22 on the actual Chess gameplay screenshot.
        rule = self.fresh_rule("I_CHESS_EXIT")
        self.assertFalse(rule.match(self.digest_rgb, threshold=rule.threshold))
        self.assertLess(rule.max_val, 0.6)

    def test_round_exit_template_survives_brightness_contrast_changes(self):
        for gain in (0.7, 1.5, 2.0):
            bright = np.clip(self.exit_rgb.astype(np.float32) * gain + 10, 0, 255).astype(np.uint8)
            rule = self.fresh_rule("I_CHESS_EXIT")
            self.assertTrue(rule.match(bright, threshold=rule.threshold))
            self.assertGreater(rule.max_val, 0.94)

    def test_confirm_and_cancel_do_not_cross_match(self):
        self.assertFalse(self.fresh_rule("I_CHESS_EXIT_CONFIRM", (436, 407, 184, 66)).match(self.digest_rgb))
        self.assertFalse(self.fresh_rule("I_CHESS_EXIT_CANCEL", (663, 407, 188, 66)).match(self.digest_rgb))


if __name__ == "__main__":
    unittest.main()
