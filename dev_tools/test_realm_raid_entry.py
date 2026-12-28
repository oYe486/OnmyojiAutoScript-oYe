"""Personal raid entry regression; no device or game is started."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from module.exception import TaskEnd
from tasks.GameUi.page import exit_list
from tasks.RealmRaid.config import ExitType, RealmRaid
from tasks.RealmRaid.script_task import ScriptTask


class RealmRaidEntryTest(unittest.TestCase):
    def run_one_target(self, index, exit_type):
        task = ScriptTask.__new__(ScriptTask)
        con = RealmRaid()
        con.raid_config.exit_type = exit_type
        task.config = SimpleNamespace(realm_raid=con)
        task.current_count = task.success_count = 0
        for name in ('ui_goto_page', 'screenshot', 'ensure_lock', '_check_first_priority_task',
                     'set_next_run', 'ui_click'):
            setattr(task, name, Mock())
        task.appear = Mock(side_effect=lambda asset, **kwargs: asset is exit_list)
        task.is_frog = Mock(return_value=False)
        task.check_medal_is_frog = Mock(return_value=False)
        task.check_ticket = Mock(side_effect=[True, False])
        task.find_one = Mock(return_value=(task.I_MEDAL_0, index))
        task.reward_detect_click = Mock(return_value=False)
        events = []
        task.fire = Mock(side_effect=lambda target: events.append(('fire', target)))

        def battle(config):
            # The original failure entered battle_wait while still on the target list.
            self.assertEqual(events, [('fire', index)])
            events.append(('battle', index))
            return True

        task.run_general_battle = Mock(side_effect=battle)
        with self.assertRaises(TaskEnd):
            task.run_2()
        self.assertEqual(events, [('fire', index), ('battle', index)])
        self.assertEqual(task.success_count, 1)
        return task

    def test_no_retreat_first_target_is_challenged(self):
        task = self.run_one_target(1, ExitType.NotEXIT)
        task.fire.assert_called_once_with(1)
        task.ui_click.assert_not_called()

    def test_retreat_first_target_is_not_challenged_twice(self):
        task = self.run_one_target(1, ExitType.NineExitFour)
        task.fire.assert_called_once_with(1)
        self.assertEqual(task.ui_click.call_count, 8)  # Four exits and four confirmations.

    def test_other_targets_are_challenged_in_both_modes(self):
        for mode in (ExitType.NotEXIT, ExitType.NineExitFour):
            for index in (2, 9):
                with self.subTest(mode=mode, index=index):
                    task = self.run_one_target(index, mode)
                    task.fire.assert_called_once_with(index)
                    task.ui_click.assert_not_called()


if __name__ == '__main__':
    unittest.main()
