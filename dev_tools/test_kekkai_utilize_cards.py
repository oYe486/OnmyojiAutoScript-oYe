"""用仓库素材验证寄养列表的卡面、星标和候选去重。"""
import unittest

import cv2
import numpy as np

from tasks.KekkaiUtilize.assets import KekkaiUtilizeAssets as Cards
from tasks.KekkaiUtilize.card_recognition import find_cards
from tasks.KekkaiUtilize.friend_list import list_unchanged, rows_changed


TARGETS = (Cards.I_U_TAIKO_5, Cards.I_U_TAIKO_6, Cards.I_U_FISH_6)


def background():
    return np.full((720, 1280, 3), (213, 201, 187), dtype=np.uint8)


def paste(image, card, x, y):
    h, w = card.image.shape[:2]
    image[y:y+h, x:x+w] = card.image


class KekkaiUtilizeCardsTest(unittest.TestCase):
    def test_rank_and_type_from_assets(self):
        for kind in ('TAIKO', 'FISH', 'MOON'):
            for rank in range(3, 7):
                card = getattr(Cards, f'I_U_{kind}_{rank}')
                with self.subTest(card=card):
                    image = background()
                    paste(image, card, *card.roi_front[:2])
                    self.assertEqual([c for c, _ in find_cards(image, TARGETS)],
                                     [card] if card in TARGETS else [])

    def test_shifted_rows_near_viewport_edges_and_blurred_icons(self):
        for card in TARGETS:
            with self.subTest(card=card):
                image = background()
                for x, y in ((540, 167), (545, 280), (542, 387), (544, 552)):
                    paste(image, card, x, y)
                image[604:] = 0
                image = cv2.GaussianBlur(image, (5, 5), 0.9)
                result = find_cards(image, TARGETS)
                self.assertEqual([c for c, _ in result], [card] * 4)
                for (_, (x, y, w, h)), center in zip(result, (194, 307, 414, 579)):
                    self.assertTrue(x <= 572 <= x + w and y <= center <= y + h)

    def test_only_qualified_rows_are_returned_in_screen_order(self):
        image = background()
        for row, card in enumerate([Cards.I_U_TAIKO_6, Cards.I_U_TAIKO_4,
                                    Cards.I_U_FISH_6, Cards.I_U_TAIKO_5]):
            paste(image, card, 543, 191 + row * 107)
        self.assertEqual([c for c, _ in find_cards(image, TARGETS)],
                         [Cards.I_U_TAIKO_6, Cards.I_U_FISH_6, Cards.I_U_TAIKO_5])
        self.assertEqual([c for c, _ in find_cards(image, (Cards.I_U_FISH_6,))], [Cards.I_U_FISH_6])

    def test_high_rank_artwork_recovers_four_star_and_missing_markers(self):
        for card, top in zip(TARGETS, (38, 39, 42)):
            with self.subTest(card=card):
                image = background()
                paste(image, card, card.roi_front[0], 239 - top)
                expected = find_cards(image, TARGETS)
                self.assertEqual([c for c, _ in expected], [card])
                image[239:249, 583:599] = Cards.I_U_TAIKO_4.image[30:40, 40:56]
                self.assertEqual(find_cards(image, TARGETS), expected)
                image[239:249, 546:604] = (213, 201, 187)
                self.assertEqual(find_cards(image, TARGETS), expected)

    def test_partly_obscured_artwork_and_missing_stars_on_different_rows(self):
        image = background()
        paste(image, Cards.I_U_TAIKO_5, 543, 201)
        image[201:213, 543:605] = 0
        paste(image, Cards.I_U_FISH_6, 542, 304)
        image[346:356, 546:604] = (213, 201, 187)
        paste(image, Cards.I_U_TAIKO_6, 543, 414)
        self.assertEqual([c for c, _ in find_cards(image, TARGETS)],
                         [Cards.I_U_TAIKO_5, Cards.I_U_FISH_6, Cards.I_U_TAIKO_6])

    def test_five_star_fish_artwork_does_not_match_even_with_six_lit_stars(self):
        image = background()
        paste(image, Cards.I_U_FISH_5, 543, 198)
        image[239:249, 551:599] = Cards.I_U_FISH_6.image[42:52, 9:57]
        self.assertEqual(find_cards(image, TARGETS), [])

    def test_last_slot_alone_restarts_stability_but_does_not_confirm_a_swipe(self):
        for y in (239, 594):
            with self.subTest(y=y):
                before = background()
                paste(before, Cards.I_U_FISH_5, 543, y - 41)
                after = before.copy()
                after[y:y+10, 591:599] = Cards.I_U_FISH_6.image[42:52, 49:57]
                self.assertFalse(rows_changed(before, after))
                self.assertFalse(list_unchanged(before, after))
                self.assertFalse(list_unchanged(after, before))
                self.assertTrue(list_unchanged(after, after.copy()))

    def test_minor_vertical_bounce_and_highlight_do_not_confirm_a_swipe(self):
        image = background()
        for row in range(4):
            cv2.putText(image, f'Friend {row}', (335, 230 + row * 107),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.8, (55, 43, 32), 2)
        for offset in (-2, -1, 0, 1, 2):
            after = np.roll(image, offset, axis=0)
            after[269:274, 215:623] = (110, 20, 240)
            self.assertFalse(rows_changed(image, after))
        self.assertTrue(rows_changed(image, np.roll(image, 107, axis=0)))
