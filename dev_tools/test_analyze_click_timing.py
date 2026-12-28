"""运行统计仅使用合成日志，防止把回放、其他任务或未命名输入混入样本。"""
import unittest
from datetime import datetime

from dev_tools.analyze_click_timing import ClickTiming, summary


def line(seconds, message, source='script'):
    return f'2026-12-19 08:10:{seconds:06.3f} |   {source}.py:0123 | INFO | {message}   \n'


def click(seconds, button='I_REWARD'):
    return line(seconds, f'[0.13s] Click (1195,  662) @ {button}', 'control')


SETUP = line(0, 'Screenshot interval set to 0.3s', 'screenshot')
START = line(1, 'Scheduler: Start task `AreaBoss`')
TRACE = ('[点击耗时] 提交/战斗准备 超时 次数=1 截图=50帧/13.000s 识别判断=1.870s '
         '稳定观察=0.300s 反应目标=0.490s 后端=0.130s 末次响应=14.270s 总计=15.000s')


class TimingLogTest(unittest.TestCase):
    def test_manual_and_resumed_clicks_have_separate_boundaries(self):
        stats = ClickTiming()
        stats.read([SETUP, line(1, '[调度] 开始执行 `RyouToppa`'), click(2),
                    line(3, '[让位] 暂停 RyouToppa，当前进度 1', 'immediate'), click(4),
                    line(5, '[手动] 开始执行 Secret', 'immediate'), click(6),
                    line(7, '[手动] Secret 执行结束，正常返回', 'immediate'), click(8),
                    line(9, '[恢复] 已恢复 RyouToppa，当前进度 1', 'immediate'), click(10)])
        self.assertEqual(stats.runs, {'RyouToppa': 1, 'Secret': 1})
        self.assertEqual(len(stats.backend), 3)
        self.assertFalse(stats.pairs)

    def test_only_runtime_task_segments_and_authoritative_sources(self):
        stats = ClickTiming()
        stats.read([START, click(2), line(3, TRACE, 'ui_transition')])
        stats.read([SETUP, click(1), START, click(2), line(2.1, '[0.1s] Click (1, 1) @ I_MAIL', 'api'),
                    click(2.306, 'I_REWARD_GOLD'), line(3, 'Scheduler: End task `AreaBoss`'), click(4),
                    line(5, 'Scheduler: Start task `MetaDemon`'), click(6), line(7, TRACE, 'ui_transition')])
        self.assertEqual(stats.runs, {'AreaBoss': 1})
        self.assertEqual(stats.intervals, {.3: 2})
        self.assertEqual(stats.backend, [.13, .13])
        self.assertEqual(stats.pairs, {('AreaBoss', 'I_REWARD', 'I_REWARD_GOLD'): [.306]})
        self.assertFalse(stats.steps)

    def test_do_not_join_across_files_gestures_unknown_input_or_time_reversal(self):
        stats = ClickTiming()
        stats.read([SETUP, START, click(2)])
        stats.read([SETUP, START, click(3), line(4, '[0.22s] Swipe (1, 1) -> (1, 5)', 'control'),
                    click(5), click(6, 'private_name'), click(7), click(6), click(8),
                    SETUP, click(9), START, click(10), line(11, '[Task] another', 'logger'), click(12)])
        self.assertFalse(stats.pairs)
        self.assertEqual(sum(stats.runs.values()), 3)
        self.assertNotIn('private_name', '\n'.join(stats.report(1)))

    def test_date_filter_keeps_context_and_does_not_pair_outside_window(self):
        stats = ClickTiming()
        stats.read([SETUP, START, click(2), click(3), click(4), click(5)],
                   since=datetime(2026, 12, 19, 8, 10, 3), until=datetime(2026, 12, 19, 8, 10, 5))
        self.assertEqual(stats.backend, [.13, .13])
        self.assertEqual(stats.pairs, {('AreaBoss', 'I_REWARD', 'I_REWARD'): [1]})
        self.assertNotIn('I_REWARD', '\n'.join(stats.report(2)))
        self.assertIn('P90=0.390s', summary([.220, .306, .390]))

    def test_keep_trace_separate_and_hide_arbitrary_stage_text_and_coordinates(self):
        stats = ClickTiming()
        unknown = TRACE.replace('战斗准备', 'private_name').replace('次数=1', '次数=0')
        stats.read([SETUP, START, click(2), line(2.1, '[点击耗时] I_TEST 通用等待=0.100s 后端=0.100s', 'control'),
                    click(2.4), line(3, TRACE, 'ui_transition'), line(4, unknown, 'ui_transition')])
        key = 'AreaBoss', '战斗准备'
        self.assertEqual(stats.responses, {key: [14.27]})
        self.assertEqual(stats.timeouts[key], 1)
        self.assertEqual(stats.steps[key], [15])
        output = '\n'.join(stats.report(1))
        self.assertIn('小于0.5s=1', output)
        self.assertNotIn('1195', output)
        self.assertNotIn('private_name', output)
