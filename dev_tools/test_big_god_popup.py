"""Offline checks for the NetEase update, login and sign-in dialogs."""
import unittest
from pathlib import Path

import cv2
import numpy as np

from tasks.DailyTrifles import big_god_popup
from tasks.DailyTrifles.big_god_popup import _success_title, _template, login_panel, sign_popup_close, update_panel


def update_image(extra=0):
    image = np.full((1280, 720, 3), 90, dtype=np.uint8)
    image[343 - extra:897 + extra, 120:600] = 255
    image[410 - extra:550 - extra, 176:388] = _template('update_title')[:, :, None]
    image[739 + extra:811 + extra, 180:540] = 0
    image[756 + extra:792 + extra, 304:416] = _template('update_now')[:, :, None]
    # The translucent icon in the 720px capture is centred between adjacent pixels.
    cx, cy = 719, 1895 + extra * 2
    cv2.circle(image, (cx, cy), 47, (130,) * 3, 2, cv2.LINE_AA, shift=1)
    for dy in (-14, 14):
        cv2.line(image, (cx - 14, cy - dy), (cx + 14, cy + dy), (190,) * 3, 2, cv2.LINE_AA, shift=1)
    return image


class BigGodPopupTest(unittest.TestCase):
    def test_update_close_tracks_dialog_height_and_scale(self):
        for extra in (0, 95):
            image = update_image(extra)
            self.assertIsNone(sign_popup_close(image))
            for scale in (0.5, 0.75, 1, 1.5):
                with self.subTest(extra=extra, scale=scale):
                    resized = cv2.resize(image, None, fx=scale, fy=scale)
                    self.assertEqual(update_panel(resized), (True, (round(360 * scale), round((948 + extra) * scale))))

    def test_incomplete_update_blocks_without_a_click_target(self):
        for roi in ((410, 550, 176, 388), (739, 811, 180, 540), (938, 958, 350, 370),
                    (739, 811, 180, 304), (915, 932, 330, 390), (918, 978, 330, 390)):
            with self.subTest(roi=roi):
                image = update_image()
                top, bottom, left, right = roi
                image[top:bottom, left:right] = 90
                self.assertEqual(update_panel(image), (True, None))
        self.assertEqual(update_panel(update_image() // 2), (True, None))
        self.assertEqual(update_panel(self.image), (False, None))

    def test_flat_patch_over_a_scaled_ring_is_not_a_close_icon(self):
        for left in (249, 284):
            image = cv2.resize(update_image(), (540, 960))
            image[690:729, left:left + 7] = 130
            self.assertEqual(update_panel(image), (True, None))

    def test_login_panels_require_both_labels_and_button_color(self):
        for name, left, top, x, y in (('relogin', 208, 601, 525, 711), ('login', 288, 1033, 360, 1063)):
            path = Path(big_god_popup.__file__).with_name(f'big_god_{name}.png')
            panel = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)
            image = np.full((1280, 720, 3), 255, dtype=np.uint8)
            if name == 'login':
                image[1025:1100, 60:660] = (73, 73, 239)
            image[top:top + panel.shape[0], left:left + panel.shape[1]] = panel
            for scale in (0.75, 1, 1.5):
                with self.subTest(name=name, scale=scale):
                    resized = cv2.resize(image, None, fx=scale, fy=scale)
                    self.assertEqual(login_panel(resized), (name, (round(x * scale), round(y * scale))))
            gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
            self.assertEqual(login_panel(cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)), (name, None))
            missing = image.copy()
            missing[y - 20:y + 20] = 255
            self.assertEqual(login_panel(missing), (name, None))
            anchor = top if name == 'relogin' else top + 110
            image[anchor:anchor + 50] = 255
            self.assertIsNone(login_panel(image))

    def setUp(self):
        self.image = np.full((1280, 720, 3), 90, dtype=np.uint8)
        self.image[348:880, 114:606] = 255
        title = _success_title()
        self.image[392:392 + title.shape[0], 134:134 + title.shape[1]] = title[:, :, None]
        self.x, self.y = 367, 935
        icon = self.image[self.y - 27:self.y + 28, self.x - 27:self.x + 28]
        cv2.circle(icon, (27, 27), 22, (180,) * 3, 2)
        cv2.line(icon, (20, 20), (34, 34), (220,) * 3, 1, cv2.LINE_AA)
        cv2.line(icon, (20, 34), (34, 20), (220,) * 3, 1, cv2.LINE_AA)

    def test_actual_icon_position_and_scaling(self):
        for scale in (0.75, 1, 1.5):
            with self.subTest(scale=scale):
                image = cv2.resize(self.image, None, fx=scale, fy=scale)
                self.assertEqual(sign_popup_close(image), (round(self.x * scale), round(self.y * scale)))

    def test_missing_title_cross_or_ring(self):
        for roi in ((390, 430, 130, 260), (925, 945, 357, 377), (905, 920, 340, 394)):
            with self.subTest(roi=roi):
                top, bottom, left, right = roi
                image = self.image.copy()
                image[top:bottom, left:right] = 90
                self.assertIsNone(sign_popup_close(image))

    def test_invalid_frame(self):
        for image in (None, self.image[:, :, 0], self.image[::-1], self.image.transpose(1, 0, 2)):
            self.assertIsNone(sign_popup_close(image))
            self.assertEqual(update_panel(image), (False, None))
