"""离线统计运行日志。只接收指定的文本文件，不导入任务或读取配置。"""
import argparse
import re
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from statistics import median

from module.base.click_policy import EXCLUDED_TASKS


TASKS = {p.name for p in (Path(__file__).resolve().parents[1] / 'tasks').iterdir()
         if p.name not in EXCLUDED_TASKS and (p / 'script_task.py').is_file()}
LINE = re.compile(r'(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3}) \|\s*(\w+\.py):\d+\s*\|\s*INFO\s*\|\s*(.*?)\s*$')
START = re.compile(r'(?:Scheduler: Start task|\[调度\] 开始执行) \x60(\w+)\x60(?:，.*)?')
INTERVAL = re.compile(r'Screenshot interval set to (\d+(?:\.\d+)?)s')
CLICK = re.compile(r'\[(\d+(?:\.\d+)?)s\] Click \(\s*\d+,\s*\d+\) @ (.+)')
# 自定义坐标、OCR 文本和普通无名点击计入设备样本，不把内容写到报告里或跨过它配对。
BUTTON = re.compile(r'I_[A-Z][A-Z_0-9]*|sou_group_\d+|area_\d+|ab_ji_floor_selected')
SCENES = {'战斗准备', '单人挑战', '地域鬼王奖励截图', '地域鬼王详情截图', '地域鬼王确认奖励',
          '进入庭院事务', '庭院事务', '换魂打开预设'}
TRACE = re.compile(
    r'\[点击耗时\] (导航|关闭面板后|预设入口|选择|提交)/(.+?) (\S+) 次数=(\d+) '
    r'截图=\d+帧/[\d.]+s 识别判断=[\d.]+s 稳定观察=[\d.]+s 反应目标=[\d.]+s '
    r'后端=[\d.]+s 末次响应=(\d+\.\d+)s 总计=(\d+\.\d+)s')


def summary(values):
    if not values:
        return '无样本'
    ordered = sorted(values)
    p90 = ordered[(9 * len(ordered) - 1) // 10]
    return f'n={len(ordered)} 中位={median(ordered):.3f}s P90={p90:.3f}s'


class ClickTiming:
    def __init__(self):
        self.runs = Counter()
        self.intervals = Counter()
        self.backend = []
        self.pairs = defaultdict(list)
        self.steps = defaultdict(list)
        self.responses = defaultdict(list)
        self.timeouts = Counter()

    def read(self, lines, *, since=None, until=None):
        """每个文件独立划分任务段。时间筛选仅作用于样本，保留起点之前的任务上下文。"""
        interval = task = previous = None
        counted = False
        suspended = None
        for line in lines:
            match = LINE.fullmatch(line.rstrip('\r\n'))
            if not match:
                continue
            stamp, source, message = match.groups()
            if source == 'screenshot.py' and (setting := INTERVAL.fullmatch(message)):
                interval = float(setting[1])
                task = previous = suspended = None
                continue
            if source == 'immediate.py' and message.startswith(('[让位] 暂停 ', '[手动] ', '[恢复] 已恢复 ')):
                previous = None
                if message.startswith('[让位] 暂停 '):
                    suspended = (task, counted)
                    task = None
                elif message.startswith('[手动] 开始执行 '):
                    name = message.split()[-1]
                    task = name if interval is not None and name in TASKS else None
                    counted = False
                elif message.startswith('[恢复] 已恢复 '):
                    name = message.split()[2].split('，')[0]
                    task, counted = suspended if suspended and suspended[0] == name else (None, False)
                    suspended = None
                elif ' 执行结束' in message:
                    task = None
                continue
            if message.startswith(('Run script ', '[Task]', 'Scheduler: End task', 'Scheduler: Start task',
                                   '[调度] 开始执行', '[调度] 结束执行', '[让位] 暂停', '[调度] 启动配置 ')):
                task = previous = suspended = None
                if message.startswith(('Run script ', '[调度] 启动配置 ')):
                    interval = None
                start = START.fullmatch(message)
                if source == 'script.py' and interval is not None and start and start[1] in TASKS:
                    task = start[1]
                    counted = False
                continue
            if not task or source not in ('control.py', 'ui_transition.py'):
                continue
            try:
                now = datetime.fromisoformat(stamp)
            except ValueError:
                previous = None
                continue
            if (since and now < since) or (until and now >= until):
                previous = None
                continue

            if source == 'ui_transition.py':
                if trace := TRACE.fullmatch(message):
                    kind, stage, outcome, attempts, response, total = trace.groups()
                    key = (task, stage if stage in SCENES else kind)
                    self.steps[key].append(float(total))
                    if int(attempts):
                        self.responses[key].append(float(response))
                    if outcome == '超时':
                        self.timeouts[key] += 1
                continue
            if message.startswith('[点击耗时]'):
                continue
            click = CLICK.fullmatch(message)
            if not click:
                previous = None
                continue
            if not counted:
                self.runs[task] += 1
                counted = True
            self.backend.append(float(click[1]))
            self.intervals[interval] += 1
            name = click[2]
            if not BUTTON.fullmatch(name):
                previous = None
                continue
            if previous and now <= previous[0]:
                previous = None
                continue
            if previous:
                self.pairs[task, previous[1], name].append((now - previous[0]).total_seconds())
            previous = now, name

    def report(self, minimum=5):
        yield f'有点击的任务段 {sum(self.runs.values())}，任务种类 {len(self.runs)}，点击后端 {summary(self.backend)}'
        for interval, count in sorted(self.intervals.items()):
            yield f'截图间隔设置 {interval:g}s，点击 {count}'
        yield '同任务相邻点击完成时间差，包含识别、等待、动画和战斗时间'
        for (task, first, second), values in sorted(self.pairs.items()):
            if len(values) >= minimum:
                fast = sum(v < 0.5 for v in values)
                yield f'{task} {first} → {second} {summary(values)} 小于0.5s={fast}'
        yield f'任务内详细耗时 {sum(map(len, self.steps.values()))} 条'
        for key, values in sorted(self.steps.items()):
            yield (f'{key[0]} {key[1]} 总计 {summary(values)} 超时={self.timeouts[key]} '
                   f'有输入的末次响应 {summary(self.responses.get(key))}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('files', nargs='+', type=Path, help='含截图间隔和任务开始记录的运行日志')
    parser.add_argument('--since', type=datetime.fromisoformat, help='起始本地时间，含')
    parser.add_argument('--until', type=datetime.fromisoformat, help='结束本地时间，不含')
    parser.add_argument('--min-count', default=5, type=int, help='列出至少出现这么多次的相邻按钮')
    args = parser.parse_args()
    if any(t and t.tzinfo for t in (args.since, args.until)):
        parser.error('请使用不带时区的本地时间')
    if args.min_count < 1 or (args.since and args.until and args.since >= args.until):
        parser.error('请检查最少样本数和时间范围')
    stats = ClickTiming()
    for path in dict.fromkeys(args.files):
        with path.open(encoding='utf-8-sig', errors='replace') as lines:
            stats.read(lines, since=args.since, until=args.until)
    for row in stats.report(args.min_count):
        print(row)


if __name__ == '__main__':
    main()
