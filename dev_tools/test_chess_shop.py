"""检查公共导航和棋局商店的同名识别素材在真实继承顺序下互不干扰。"""
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

from tasks.Chess.assets import ChessAssets
from tasks.Chess.script_task import ScriptTask
from tasks.GameUi.assets import GameUiAssets
from tasks.NianTrue.script_task import ScriptTask as NianTrue


class ChessShopTest(unittest.TestCase):
    def setUp(self):
        self.task = object.__new__(ScriptTask)
        self.task.device = SimpleNamespace(image=np.zeros((720, 1280, 3), dtype=np.uint8))

    def test_real_task_resolves_shop_refresh_independently_of_navigation(self):
        self.assertIs(ScriptTask.I_REFRESH, ChessAssets.I_REFRESH)
        self.assertIs(NianTrue.I_COMMON_REFRESH, GameUiAssets.I_COMMON_REFRESH)
        self.assertNotEqual(ScriptTask.I_REFRESH.file, NianTrue.I_COMMON_REFRESH.file)
        for rule, visible in ((GameUiAssets.I_COMMON_REFRESH, False), (ChessAssets.I_REFRESH, True),
                              (ChessAssets.I_REFRESH_NOT_GOLD, True)):
            with self.subTest(rule=rule.name):
                frame = self.task.device.image
                frame.fill(0)
                x, y, w, h = rule.roi_front
                frame[y:y+h, x:x+w] = rule.image
                self.assertEqual(self.task._shop_refresh_marker_visible(), visible)
        path = Path('tasks/GameUi/common/image.json')
        refresh = next(r for r in json.loads(path.read_text(encoding='utf-8')) if r['imageName'] == 'refresh.png')
        self.assertEqual('I_' + refresh['itemName'].upper(), NianTrue.I_COMMON_REFRESH.name)

    def test_ghost_phase_does_not_open_market(self):
        self.task._read_chess_mode = Mock(return_value='鬼')
        self.task.click = Mock()
        self.assertFalse(self.task._ensure_shop_open())
        self.task.click.assert_not_called()

    def test_purchase_requires_readable_and_sufficient_gold(self):
        for gold, expected in ((None, False), (2, False), (3, True)):
            with patch.object(self.task, '_read_shop_gold', return_value=gold):
                self.assertEqual(self.task._can_afford_shop_shikigami(1, known_price=3), expected)

    def test_upstream_economy_reserves_and_terminal_level(self):
        for level, reserve in ((2, 0), (4, 35), (7, 23), (8, 0)):
            self.assertEqual(self.task._economy_reserve_for_level(level), reserve)
            floor = reserve + self.task.SHOP_REFRESH_COST
            self.assertFalse(self.task._can_execute_economy_operation(level, floor-1, 'refresh'))
            self.assertTrue(self.task._can_execute_economy_operation(level, floor, 'refresh'))
        self.assertEqual(self.task._economy_sequence_for_level(8), ('refresh',))
