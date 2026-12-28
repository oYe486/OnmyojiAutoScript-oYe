"""只使用合成事件、可控时钟和内存管道，不连接设备。"""
import asyncio
import io
import logging
import sys
import unittest
from collections import deque
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from rich.console import Console

from dev_tools.analyze_click_timing import ClickTiming
from module.base.runtime_log import RuntimeLog, redact
from module.logger import RichFileHandler, file_formatter, flutter_formatter
from module.server.log_service import LogBrowserService
from module.server.log_stats import LogStatsParser
from module.server.script_process import ScriptProcess, ScriptState
from module.server.worker_log import _LiveQueue
from tasks.GameUi.game_ui import _page_label


def event(t, message, module='script'):
    return f'2026-12-21 12:00:{t:02d}.000 | {module}.py:0123 | INFO | {message}'


def title(text, symbol='─'):
    return f'{symbol * 20} {text} {symbol * 20}'


def start(name):
    return [event(0, f'[调度] 开始执行 `{name}`，来源为定时'), '═' * 30, title(name.upper()), '═' * 30]


class RuntimeLogTest(unittest.TestCase):
    def setUp(self):
        self.logger = logging.getLogger('runtime_log_test')
        self.log = RuntimeLog(self.logger)

    def test_only_opted_in_status_is_folded_and_level_change_is_immediate(self):
        with self.assertLogs(self.logger, 'INFO') as captured:
            for _ in range(4):
                self.log.changed('a', '位置不变')
                self.log.once('b', '已确认')
            self.log.changed('a', '位置不变', level=logging.WARNING)
            self.log.changed('a', '下一页')
            self.log.changed('a', '位置不变')
        self.assertEqual(len(captured.records), 5)
        self.assertEqual(captured.records[2].levelno, logging.WARNING)
        self.assertIn('合并 3 条', captured.output[2])

    def test_throttle_boundary_and_recovery(self):
        with patch('module.base.runtime_log.perf_counter', side_effect=[0, 19.99, 20, 21]), \
                self.assertLogs(self.logger, 'INFO') as captured:
            for _ in range(3):
                self.log.throttle('room', '人数未确认', 20)
            self.log.summary('room', '人数已恢复')
        self.assertEqual(len(captured.records), 3)
        self.assertIn('合并 1 条', captured.output[1])
        self.assertIn('人数已恢复', captured.output[2])

    def test_scope_and_battle_summary_do_not_leak_between_runs(self):
        with self.assertLogs(self.logger, 'INFO') as captured:
            outer = self.log.begin()
            self.log.once('soul', '跳过装配')
            child = self.log.begin()
            self.log.once('soul', '跳过装配')
            self.log.battle_result(False, 0)
            self.log.end(child)
            self.log.once('soul', '跳过装配')
            self.log.battle_result(True, 0)
            self.log.end(outer)
            self.log.once('soul', '跳过装配')
        output = '\n'.join(captured.output)
        self.assertEqual(output.count('跳过装配'), 3)
        self.assertIn('胜 0 场，负 1 场', output)
        self.assertIn('胜 1 场，负 0 场', output)

    def test_file_retains_same_actions_and_errors(self):
        stream = io.StringIO()
        handler = RichFileHandler(console=Console(file=stream, width=160, no_color=True),
                                  show_time=False, show_level=False, show_path=False)
        handler.setFormatter(file_formatter)
        self.addCleanup(handler.close)
        for level in [logging.INFO, logging.INFO, logging.WARNING, logging.ERROR, logging.ERROR]:
            handler.handle(logging.LogRecord('test', level, 'control.py', 5,
                                             '[0.10s] Click (1, 2) @ I_FIRE', (), None))
        self.assertEqual(stream.getvalue().count('Click (1, 2) @ I_FIRE'), 5)
        self.assertEqual(stream.getvalue().count('ERROR'), 2)

    def test_monitor_and_file_view_share_compact_action_without_mutating_record(self):
        raw = '[0.10s] Click (1, 2) @ I_FIRE'
        record = logging.LogRecord('test', logging.INFO, 'control.py', 1, raw, (), None)
        with patch('module.base.runtime_log.os', SimpleNamespace(environ={'OAS_CLICK_TRACE': '0'})):
            self.assertIn('[点击] I_FIRE', flutter_formatter.format(record))
            self.assertIn('[点击] I_FIRE', LogBrowserService._format_client_log_text(event(1, raw)))
            self.assertIn(raw, file_formatter.format(record))
        with patch('module.base.runtime_log.os', SimpleNamespace(environ={'OAS_CLICK_TRACE': '1'})):
            self.assertIn(raw, flutter_formatter.format(record))
            self.assertIn(raw, LogBrowserService._format_client_log_text(event(1, raw)))
        self.assertEqual(_page_label('page_store_sign'), '商店签到')

    def test_redaction_in_exception_and_plaintext(self):
        value = 'private-sentinel'
        samples = ['password="a ' + value + '"', 'Authorization: Bearer ' + value,
                   'Cookie: a=b; session=' + value, '{"access_token":"' + value + '"}',
                   'https://user:' + value + '@host/', 'https://host/?api_key=' + value,
                   '账号：' + value, 'refreshToken=' + value]
        for message in samples:
            self.assertNotIn(value, redact(message))
        try:
            raise ValueError('token=' + value)
        except ValueError:
            record = logging.LogRecord('test', logging.ERROR, 'test.py', 1,
                                       'password=%s', (value,), sys.exc_info())
        for formatter in (file_formatter, flutter_formatter):
            result = formatter.format(record)
            self.assertIn('ValueError', result)
            self.assertNotIn(value, result)

    def test_pressure_preserves_errors_and_recent_messages(self):
        queue = _LiveQueue(maxsize=2)
        for text in ['ERROR first', 'INFO a', 'INFO b', 'CRITICAL last', 'INFO c']:
            queue.offer(text)
        self.assertEqual(queue.dropped, 3)
        self.assertEqual([queue.get_nowait(), queue.get_nowait()], ['ERROR first', 'CRITICAL last'])


    def test_secret_task_labels_survive_redaction_without_exposing_credentials(self):
        for body in ('[调度] 待执行 2 项，Secret → Orochi', '[计划] Secret 下次执行 2026-12-22',
                     'Secret 任务结束，返回庭院', '[手动] Secret 执行结束，正常返回'):
            self.assertEqual(redact(body), body)
        for body in ('secret=hidden', 'Secret: hidden', 'client_secret hidden', '--secret hidden'):
            self.assertNotIn('hidden', redact(body))

    def test_new_round_emits_first_state_and_keeps_skipped_count(self):
        with self.assertLogs(self.logger, 'INFO') as records:
            token = self.log.begin()
            self.log.throttle('room', '等待')
            self.log.throttle('room', '等待')
            self.log.forget('room')
            self.log.throttle('room', '等待')
            self.log.end(token)
        self.assertEqual([m.getMessage() for m in records.records[:2]], ['等待', '等待'])
        self.assertEqual(records.records[0].filename, 'test_runtime_logging.py')
        self.assertIn('合并 1 条', records.output[-1])

    def test_warning_survives_debug_pressure_and_real_errors_are_not_suppressed(self):
        queue = _LiveQueue(maxsize=2)
        for text in ['WARNING first', 'ERROR second', 'DEBUG third', 'WARNING last']:
            queue.offer(text)
        self.assertEqual([queue.get_nowait(), queue.get_nowait()], ['ERROR second', 'WARNING last'])
        with self.assertLogs(self.logger, 'ERROR') as captured:
            for _ in range(2):
                self.log.throttle('failure', '重复异常', level=logging.ERROR)
        self.assertEqual(len(captured.records), 2)

    def test_ocr_recovery_only_for_same_field(self):
        from module.ocr.sub_ocr import DigitCounter, Duration
        with patch('module.ocr.sub_ocr.runtime_log', self.log), self.assertLogs(self.logger, 'INFO') as records:
            for name in ('A', 'A', 'B'):
                self.assertEqual(DigitCounter.ocr_str_digit_counter('?', log_source=name), (0, 0, 0))
                self.assertEqual(Duration.parse_time('?', log_source=name).total_seconds(), 0)
            DigitCounter.ocr_str_digit_counter('1/2')
            Duration.parse_time('00:10:00')
            self.assertEqual(len(records.records), 4)
            self.assertEqual(DigitCounter.ocr_str_digit_counter('2/6', log_source='B'), (2, 4, 6))
            self.assertEqual(Duration.parse_time('00:10:00', log_source='A').total_seconds(), 600)
        self.assertEqual(len(records.records), 6)
        self.assertIn('B 进度已恢复', records.output[-2])
        self.assertIn('A 时间格式已恢复', records.output[-1])

    def test_missing_navigation_link_one_error_per_edge_with_final_summary(self):
        from tasks.GameUi.game_ui import _NavigationLog
        with patch('tasks.GameUi.game_ui.logger') as logger:
            view = _NavigationLog()
            for _ in range(8):
                view.begin('好友', '庭院')
                view.missing_link()
            self.assertEqual(logger.error.call_count, 1)
            view.failed('超时')
            self.assertEqual(logger.error.call_count, 2)
            self.assertIn('重试 7 次', logger.error.call_args.args[0])
            view.begin('庭院', '商店')
            view.missing_link()
            self.assertEqual(logger.error.call_count, 3)


class StatsTest(unittest.TestCase):
    def test_no_heading_and_immediate_pause(self):
        lines = [start('RyouToppa')[0], event(2, '[让位] 暂停 RyouToppa，当前进度 1'),
                 event(3, '[手动] 开始执行 Secret'), event(8, '[手动] Secret 执行结束，正常返回'),
                 event(9, '[恢复] 已恢复 RyouToppa'), event(10, '[调度] 结束执行 `RyouToppa`')]
        stats = LogStatsParser.parse_lines(lines)
        self.assertEqual(stats['tasks']['Secret']['total_duration_seconds'], 5)
        self.assertEqual(stats['tasks']['RyouToppa']['total_duration_seconds'], 3)

    def test_old_titles_and_scheduler_end_are_respected(self):
        for label in ['通用战斗开始', 'GENERAL BATTLE START', '中途接入战斗']:
            lines = start('Orochi')
            lines[0] = event(0, 'Scheduler: Start task `Orochi`')
            lines += [event(1, '进入'), title(label), event(2, '准备'), event(5, '结束'),
                      event(10, 'Scheduler: End task `Orochi`'), event(50, '空闲')]
            stats = LogStatsParser.parse_lines(lines)
            self.assertEqual(stats['total_battle_count'], 1)
            self.assertEqual(stats['tasks']['Orochi']['total_duration_seconds'], 10)

    def test_new_boundaries_and_incremental_snapshots(self):
        log = LogStatsParser()
        log.consume_lines(start('Orochi') + [event(1, '[战斗开始] 第一场')])
        log.snapshot()
        log.consume_lines([event(6, '[战斗结束] 胜利'), event(16, '[战斗开始] 第二场'),
                           event(19, '[战斗结束] 失败'), event(26, '[调度] 结束执行 `Orochi`'),
                           event(55, '空闲')])
        task = log.snapshot()['tasks']['Orochi']
        self.assertEqual(task['total_duration_seconds'], 26)
        self.assertEqual(task['battle'], {'count': 2, 'avg_duration_seconds': 4})

    def test_pause_excludes_manual_time_and_battles(self):
        parser = LogStatsParser()
        parser.consume_lines(start('RyouToppa') + [event(1, '[战斗开始]'), event(3, '[战斗结束]'),
                             event(4, '[让位] 暂停 RyouToppa'), event(5, '[手动] 开始执行 Orochi'),
                             event(6, '[战斗开始]'), event(8, '[战斗结束]')])
        self.assertEqual(parser.snapshot()['total_task_run_count'], 2)
        parser.consume_lines([event(9, '[手动] Orochi 执行结束，正常返回'), event(14, '[恢复] 已恢复 RyouToppa'),
                              event(18, '[调度] 结束执行 `RyouToppa`')])
        tasks = parser.snapshot()['tasks']
        self.assertEqual(tasks['RyouToppa']['total_duration_seconds'], 8)
        self.assertEqual(tasks['Orochi']['total_duration_seconds'], 4)
        for task in tasks.values():
            self.assertEqual(task['run_count'], 1)
            self.assertEqual(task['battle']['count'], 1)

    def test_six_realms_inner_battles_are_not_extra_rounds(self):
        lines = start('SixRealms') + [title('MOON SEA', '═'), event(1, '开始'),
                                      event(2, '[战斗开始]'), event(4, '[战斗结束]'),
                                      event(6, 'Moon Sea task ended'), event(7, '[调度] 结束执行 `SixRealms`')]
        self.assertEqual(LogStatsParser.parse_lines(lines)['total_battle_count'], 1)

    def test_click_analysis_preserves_new_boundaries_and_exclusions(self):
        timing = ClickTiming()
        action = event(2, '[0.10s] Click (1, 2) @ I_FIRE', 'control')
        timing.read([event(0, 'Screenshot interval set to 0.3s', 'screenshot'), start('AreaBoss')[0],
                     action, event(3, '[调度] 结束执行 `AreaBoss`'), action, start('MetaDemon')[0], action])
        self.assertEqual(timing.backend, [.1])


class MonitorTest(unittest.IsolatedAsyncioTestCase):
    async def test_live_same_message_level_change_and_duplicate_actions(self):
        messages = ['INFO | 12:00 | 操作', 'INFO | 12:01 | 操作', 'ERROR | 12:02 | 操作']
        queue = deque(messages)
        pipe = SimpleNamespace(poll=lambda: bool(queue), recv=queue.popleft)
        process = SimpleNamespace(state=ScriptState.RUNNING, log_pipe_out=pipe,
                                  config_name='offline', broadcast_log=AsyncMock())
        with patch('module.server.script_process.sleep', side_effect=[None, asyncio.CancelledError()]):
            await ScriptProcess.coroutine_broadcast_log(process)
        self.assertEqual([c.args[0] for c in process.broadcast_log.await_args_list], messages)
