"""Offline history and SSE log display contract."""
import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from module.server import log_service
from module.server.log_service import LiveState, LogBrowserService, LogFileInfo


def record(body):
    return f'2026-12-21 15:54:01.506 | script.py:123 |  INFO | {body}\r\n'.encode()


class LogBrowserContextTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / '2026-12-21_demo_a.txt'
        self.service = LogBrowserService()

    def window(self, count):
        size = self.path.stat().st_size
        info = LogFileInfo(date(2026, 12, 21), 'demo_a', self.path.name, self.path, size)
        return self.service._read_reverse_file(info, size, count, 262144, 4096).lines

    # 只替换日志模块的读取，Windows 上还原整个环境会删除空值的 Git 环境变量。
    @patch('module.base.runtime_log.os', SimpleNamespace(environ={'OAS_CLICK_TRACE': '0'}))
    def test_page_preserves_positions_and_redacts_both_views(self):
        start = record('[调度] 开始执行 `Orochi`，来源为定时')
        click = record('[0.12s] Click (11, 22) @ START')
        self.path.write_bytes(start + click + record('token=hiddenvalue') + b'unfinished')
        first, second = self.window(2)
        self.assertEqual([first['task'], second['task']], ['Orochi'] * 2)
        self.assertEqual((first['line_no'], first['offset'], first['byte_length']), (2, len(start), len(click)))
        self.assertIn('[点击] START', first['text'])
        self.assertEqual(first['detail'], click.decode().rstrip())
        self.assertNotIn('hiddenvalue', str(second))

    def test_live_reconnect_pause_resume_and_end(self):
        start = record('Scheduler: Start task `RyouToppa`')
        bodies = ['进行中', '[让位] 暂停 RyouToppa，当前进度 1', '选择任务', '[手动] 开始执行 Orochi',
                  '确认', '[手动] Orochi 执行结束，正常返回', '空闲', '[恢复] 已恢复 RyouToppa，当前进度 1',
                  '[调度] 结束执行 `RyouToppa`', '等待']
        self.path.write_bytes(start + b''.join(map(record, bodies)))
        state = LiveState('demo_a', self.path.name, self.path, len(start), 2)
        lines = []
        for _ in range(5):
            batch = self.service._read_live_append(state, 2, 262144, 4096)
            lines.extend(batch['lines'])
            state.offset, state.line_no = batch['next_offset'], batch['next_line_no']
        self.assertEqual(lines, self.window(len(bodies)))
        self.assertEqual([line['task'] for line in lines],
                         ['RyouToppa', 'RyouToppa', '', 'Orochi', 'Orochi', 'Orochi', '', 'RyouToppa', 'RyouToppa', ''])
        self.assertEqual(state.offset, self.path.stat().st_size)

    def test_unconfirmed_context_stays_empty_after_restart(self):
        self.path.write_bytes(record('Scheduler: Start task `Secret`') + '──── START ────\n'.encode() + record('未知'))
        self.assertEqual(self.window(1)[0]['task'], '')

    def test_stack_continuation_across_page_and_reconnect(self):
        prefix = record('[调度] 开始执行 `Secret`') + record('failure').replace(b'INFO', b'ERROR')
        self.path.write_bytes(prefix + b'Traceback:\nValueError: token=privatevalue\n' + record('ok'))
        state = LiveState('demo_a', self.path.name, self.path, len(prefix), 3)
        live = self.service._read_live_append(state, 3, 262144, 4096)['lines']
        self.assertEqual(live, self.window(3))
        self.assertEqual(live[1:], self.window(2))
        for line in live[:2]:
            self.assertEqual((line['continued_level'], line['continued_time']), ('ERROR', '15:54:01'))
            self.assertEqual(line['task'], 'Secret')
        self.assertNotIn('privatevalue', str(live))
        self.assertNotIn('continued_level', live[-1])

    def test_concurrent_append_is_not_in_history_and_live_twice(self):
        self.path.write_bytes(record('first'))
        original = self.service._build_latest_live_cursor

        def append_before_read(*args):
            result = original(*args)
            with self.path.open('ab') as stream:
                stream.write(record('new'))
            return result

        with patch.object(log_service, 'LOG_ROOT', self.path.parent), \
                patch.object(self.service, '_build_latest_live_cursor', side_effect=append_before_read):
            page = self.service.read_window('demo_a')
            cursor = self.service.decode_cursor(page['live_cursor'], 'demo_a', 'live', require_existing_file=True)
            state = LiveState('demo_a', self.path.name, self.path, cursor.offset, cursor.line_no)
            batch = self.service._read_live_append(state, 3, 262144, 4096)
            self.assertEqual([line['line_no'] for line in page['lines'] + batch['lines']], [1, 2])

    def test_secret_is_a_task_and_new_process_clears_previous_task(self):
        self.path.write_bytes(b''.join(map(record, [
            '[手动] 开始执行 Secret', '[手动] Secret 执行结束，正常返回', '等待',
            '[调度] 开始执行 `Duel`', '[调度] 启动配置 demo_a', '等待'])))
        lines = self.window(6)
        self.assertEqual([line['task'] for line in lines], ['Secret', 'Secret', '', 'Duel', '', ''])
        self.assertIn('Secret 执行结束', lines[1]['text'])
