"""任务点击时序静态清单。只解析源文件，不导入任务或读取运行配置。"""
import argparse
import ast
from collections import Counter, defaultdict
from pathlib import Path

from module.base.click_policy import EXCLUDED_TASKS

ROOT = Path(__file__).resolve().parents[1] / 'tasks'
LOW_LEVEL = {'click', 'appear_then_click', 'ocr_appear_click', 'list_appear_click',
             'ui_reward_appear_click', 'appear_then_click_and_wait', 'wait_until_appear_then_click'}
LOOPS = {'ui_click', 'ui_click_until_disappear', 'ui_click_until_smt_disappear', 'ui_get_reward'}
FEEDBACK = {'ui_step', 'ui_tap_once', 'ui_transition', 'ui_select', 'ui_claim_reward', 'ui_scroll_find',
            'start_solo_battle', 'submit'}
METHODS = LOW_LEVEL | LOOPS | FEEDBACK | {'click_fire', 'sleep'}
LABELS = ('点击', '公共策略', '直接设备', '短间隔', '循环裸点', '相邻输入', '固定等待', '旧等待循环')


def method(node):
    if not isinstance(node, ast.Call):
        return ''
    return getattr(node.func, 'attr', getattr(node.func, 'id', ''))


def number(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    return None


def next_input(call, parent, following):
    """找同一语句块内可连续触发的两次输入，容许中间有 sleep 或日志。"""
    def is_input(stmt):
        if not isinstance(stmt, (ast.If, ast.Expr)):
            return False
        expr = stmt.test if isinstance(stmt, ast.If) else stmt.value
        name = method(expr)
        if name not in LOW_LEVEL or name == 'wait_until_appear_then_click':
            return False
        if name == 'ui_reward_appear_click':
            fresh = next((kw.value for kw in expr.keywords if kw.arg == 'screenshot'),
                         expr.args[0] if expr.args else None)
            if isinstance(fresh, ast.Constant) and fresh.value is True:
                return False
        return True

    stmt = parent[call]
    if isinstance(stmt, ast.If) and stmt.test is call:
        # 条件本身已发出输入。即便分支以 continue 结束，分支内也可能又点一次。
        for inner in stmt.body:
            if isinstance(inner, ast.Expr) and method(inner.value) in {'sleep', 'info', 'debug', 'warning'}:
                continue
            if is_input(inner):
                return True
            break
        if any(isinstance(s, (ast.Return, ast.Continue, ast.Break, ast.Raise)) for s in stmt.body):
            return False
    elif isinstance(stmt, ast.UnaryOp) and isinstance(stmt.op, ast.Not):
        stmt = parent[stmt]
        if not isinstance(stmt, ast.If) or stmt.orelse:
            return False
    elif not isinstance(stmt, ast.Expr):
        return False
    other = following.get(stmt)
    while isinstance(other, ast.Expr) and method(other.value) in {'sleep', 'info', 'debug', 'warning'}:
        other = following.get(other)
    if isinstance(other, ast.Expr) and method(other.value) in LOOPS:
        # 先点再调用一个会重复点同一目标的旧助手。
        args = other.value.args
        return bool(call.args and args and ast.dump(call.args[0]) == ast.dump(args[0]))
    return is_input(other)


def scan_source(source):
    """返回行号、调用名和待人工复核的特征。注释、字符串和测试入口不计入。"""
    tree = ast.parse(source)
    parent = {}
    following = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parent[child] = node
        for _, block in ast.iter_fields(node):
            if isinstance(block, list):
                for before, after in zip(block, block[1:]):
                    following[before] = after

    for node in sorted((n for n in parent if isinstance(n, ast.Call)), key=lambda n: n.lineno):
        name = method(node)
        if name not in METHODS:
            continue
        inside_loop = False
        outer = parent[node]
        while outer in parent and not isinstance(outer, (ast.FunctionDef, ast.AsyncFunctionDef)):
            inside_loop |= isinstance(outer, (ast.While, ast.For))
            outer = parent[outer]
        if not isinstance(outer, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        labels = []
        kwargs = {k.arg: k.value for k in node.keywords}
        if name == 'sleep':
            seconds = number(node.args[0]) if node.args else None
            if seconds is None or seconds < 0.8:
                continue
            labels.append('固定等待')
        elif name in FEEDBACK:
            labels.append('公共策略')
        else:
            labels.append('点击')
            if name in LOOPS and 'timeout' not in kwargs:
                labels.append('旧等待循环')
            if name == 'click' and '.device.' in ast.unparse(node.func):
                labels.append('直接设备')
            interval = kwargs.get('interval')
            if interval is None and name == 'click' and len(node.args) == 2 and '直接设备' not in labels:
                interval = node.args[1]
            if number(interval) is not None and number(interval) < 0.65:
                labels.append('短间隔')
            if inside_loop and name in ('click', 'ocr_appear_click') and interval is None:
                labels.append('循环裸点')
            if name in LOW_LEVEL and next_input(node, parent, following):
                labels.append('相邻输入')
        yield node.lineno, outer.name, name, labels


def inventory(root):
    for path in sorted(root.rglob('*.py')):
        if path.name == 'assets.py' or path.stem.startswith('test_') or path.stem.endswith('_test'):
            continue
        relative = path.relative_to(root)
        if relative.parts[0] in EXCLUDED_TASKS or relative.as_posix() == 'Component/SwitchSoul/legacy.py':
            continue
        group = '/'.join(relative.parts[:2]) if relative.parts[0] == 'Component' else relative.parts[0]
        yield group, relative, list(scan_source(path.read_text(encoding='utf-8-sig')))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--details', action='store_true', help='列出待复核的文件、行号和方法')
    args = parser.parse_args()
    counts = defaultdict(Counter)
    files = hits = 0
    for group, path, rows in inventory(ROOT):
        files += 1
        hits += bool(rows)
        for line, function, call, labels in rows:
            counts[group].update(labels)
            if args.details and labels not in (['点击'], ['公共策略']):
                print(f'{path.as_posix()}:{line} {function} {call} {" ".join(labels)}')
    print('按任务隔离设置跳过', '、'.join(sorted(EXCLUDED_TASKS)), '及保留的换魂流程。')
    print(f'共扫描 {files} 个文件，{hits} 个含相关调用。下列均为静态调用点，特征可重叠。')
    print('位置', *LABELS, sep='\t')
    for group in sorted(counts):
        print(group, *(counts[group][key] for key in LABELS), sep='\t')
    print('合计', *(sum(c[key] for c in counts.values()) for key in LABELS), sep='\t')


if __name__ == '__main__':
    main()
