"""庭院错误截图与超鬼王跨任务隔离回归；不连接设备。"""
import copy
import unittest
from unittest.mock import Mock, patch

from dev_tools import test_meta_demon as base
from module.exception import TaskEnd
from tasks.Component.SwitchSoul import legacy
from tasks.Component.SwitchSoul.switch_soul import SwitchSoul
from tasks.GameUi.game_ui import GameUi
from tasks.GameUi.page import PageRegistry, page_main, page_shikigami_records
from tasks.MetaDemon.inner_page import page_meta_demon_boss


class CrossTaskIsolationTest(unittest.TestCase):
    def test_numbered_and_named_presets_never_enter_common_notice_recognition(self):
        task = base.MetaDemonTest().task()
        with patch.object(legacy, 'switch_soul_one') as numbered, \
                patch.object(legacy, 'switch_soul_by_name') as named, \
                patch.object(SwitchSoul, '_soul_equipped_notice') as notice:
            task.switch_souls((3, 4))
            task.switch_soul_by_name('分组', '队伍')
        numbered.assert_called_once_with(task, 3, 4)
        named.assert_called_once_with(task, '分组', '队伍')
        notice.assert_not_called()
        self.assertNotIn('_soul_notice_ocr', task.__dict__)

    def snapshot(self):
        return {p: {dest: copy.copy(buttons) for dest, buttons in p.links.items()}
                for p in PageRegistry.all()}

    def test_active_meta_demon_never_changes_public_navigation(self):
        task = base.MetaDemonTest().task()
        before = self.snapshot()
        try:
            task.before_run()
            self.assertEqual(self.snapshot(), before)
            local = {p.name: p for p in task.ui_pages}
            records = local[page_shikigami_records.name]
            boss = local[page_meta_demon_boss.name]
            self.assertIsNot(records, page_shikigami_records)
            self.assertEqual(list(records.links), [boss])
            self.assertNotIn(records, local[page_main.name].links)
            # Public tasks keep the direct courtyard -> records path while
            # MetaDemon retains its event-specific return route.
            other = GameUi.__new__(GameUi)
            self.assertEqual(other.build_reverse_path_dict(page_shikigami_records)[page_main],
                             [page_main, page_shikigami_records])
            self.assertEqual(task.build_reverse_path_dict(page_meta_demon_boss)[records],
                             [records, page_meta_demon_boss])
            for name in ('O_SS_GROUP_NAME', 'O_SS_TEAM_NAME'):
                shared = getattr(SwitchSoul, name)
                old_keyword = shared.keyword
                getattr(task, name).keyword = '仅本次超鬼王使用'
                self.assertEqual(shared.keyword, old_keyword)
        finally:
            task._restore_navigation()
        self.assertEqual(self.snapshot(), before)
        self.assertNotIn('_task_ui_pages', task.__dict__)

    def test_normal_and_resident_errors_release_local_state_and_soul_cache(self):
        old_cache = SwitchSoul._current_switch_soul
        self.addCleanup(setattr, SwitchSoul, '_current_switch_soul', old_cache)
        for resident in (False, True):
            for error in (TaskEnd(), RuntimeError('offline failure')):
                with self.subTest(resident=resident, error=type(error).__name__):
                    task = base.MetaDemonTest().task()
                    before = self.snapshot()
                    original_close = task.ui_close
                    def stop():
                        self.assertEqual(self.snapshot(), before)
                        SwitchSoul._current_switch_soul = '超鬼王旧缓存'
                        raise error
                    task._enter_boss_page = Mock(side_effect=stop)
                    task._resident_loop = Mock(side_effect=stop)
                    with self.assertRaises(type(error)):
                        (task.run_resident if resident else task.run)()
                    self.assertEqual(self.snapshot(), before)
                    self.assertIs(task.ui_close, original_close)
                    self.assertNotIn('_task_ui_pages', task.__dict__)
                    self.assertEqual(SwitchSoul._current_switch_soul, '-')


if __name__ == '__main__':
    unittest.main()
