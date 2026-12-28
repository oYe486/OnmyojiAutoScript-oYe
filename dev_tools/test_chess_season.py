"""YYS 棋局配置、阵容和实际加载的商店及手牌素材。"""
from pathlib import Path
import unittest

from tasks.Chess.config import ChessConfig
from tasks.Chess.script_task import ScriptTask
from tasks.Chess.strategy.lineup import LineupBond, LINEUP_REGISTRY
from tasks.Chess.strategy.shikigami_catalog import SHIKIGAMI_ENTRIES, resolve_shikigami


class ChessSeasonTest(unittest.TestCase):
    def test_registered_lineups_load_their_own_cards_after_switching(self):
        task = object.__new__(ScriptTask)
        self.assertEqual(ChessConfig().lineup_bond, LineupBond.QIJIAOSHAN)
        self.assertEqual([item.value for item in LineupBond],
                         ['七角山', '海国', '大江山', '狐妖', '冥府', '流火', '荒川'])
        for lineup in LineupBond:
            with self.subTest(lineup=lineup):
                strategy = task.select_lineup_strategy(lineup)
                self.assertIs(strategy, LINEUP_REGISTRY[lineup.name.lower()]['strategy'])
                for rules in (task.lineup_shikigami_hand_rules, task.shikigami_shop_rules):
                    self.assertEqual({name for name, _ in rules}, set(strategy['shikigami']))
                    for name, rule in rules:
                        self.assertTrue(Path(rule.file).is_file(), name)
                        self.assertGreater(rule.image.size, 0)

    def test_upstream_numeric_identifiers_and_catalog(self):
        self.assertEqual(len(SHIKIGAMI_ENTRIES), 57)
        self.assertEqual(resolve_shikigami('3-10').romaji, 'kujira')
        self.assertEqual(resolve_shikigami('3-14').romaji, 'miketsu')
        for entry in SHIKIGAMI_ENTRIES:
            self.assertIs(resolve_shikigami(entry.key), entry)
            self.assertIs(resolve_shikigami(entry.chinese_name), entry)
            self.assertIs(resolve_shikigami(entry.romaji), entry)
