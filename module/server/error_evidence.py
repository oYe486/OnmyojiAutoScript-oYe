"""Local error reports. Only named files from a single incident may be exported."""
from __future__ import annotations

import json
import os
import platform
import re
import time
import traceback
import zipfile
from datetime import datetime
from pathlib import Path

from module.base.runtime_log import redact

REPORT = 'diagnosis.json'
MARK = 'review.json'


def load(path):
    try:
        if path.is_symlink() or path.stat().st_size > 3_000_000:
            return {}
        value = json.loads(path.read_text(encoding='utf8'))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError, RecursionError):
        return {}


def metadata(folder, full=False):
    report = load(folder / REPORT)
    if not full:
        report = {k: report[k] for k in ('task', 'type', 'location') if k in report}
    mark = load(folder / MARK)
    return {**report, 'favorite': bool(mark.get('favorite')), 'status': mark.get('status', '待处理')}


def mask(text, extra=True):
    text = redact(text)
    if extra:
        text = re.sub(r'(?i)(?:[a-z]:[\\/]|/home/|/Users/)[^\r\n"<>]*[\\/]', '<path>/', text)
        text = re.sub(r'(?i)\b(?:serial|device_id|uid|imei)\s*[:=]\s*\S+', '<device>', text)
        text = re.sub(r'\b(?:\d{1,3}\.){3}\d{1,3}(:\d+)?\b', '<ip>', text)
    return text


def recent_log(path):
    try:
        with Path(path).open('rb') as f:
            size = f.seek(0, os.SEEK_END)
            f.seek(max(0, size - 1024 * 1024))
            text = f.read().decode('utf8', 'ignore')
        lines = text.splitlines(keepends=True)
        for i in range(len(lines)-1, -1, -1):
            if lines[i].lstrip().startswith('═' * 15):
                return ''.join(lines[max(i-2, 0):])
        return ('[仅保留末尾 1 MiB]\n' if size > 1024 * 1024 else '') + text
    except (OSError, TypeError):
        return '[无法读取运行日志]\n'


def persist(root, script, command, exc, device, log_path, options):
    from module.server.log_service import build_error_log_dir_name
    from module.base.utils import save_image
    from module.handler.sensitive_info import handle_sensitive_image, handle_sensitive_logs

    now = int(time.time() * 1000)
    root.mkdir(parents=True, exist_ok=True)
    for stamp in range(now, now+100):
        folder = root / build_error_log_dir_name(script, stamp)
        try:
            folder.mkdir()
            break
        except FileExistsError:
            continue
    else:
        raise FileExistsError("No free error directory")
    stack = traceback.extract_tb(exc.__traceback__) if exc else []
    site = stack[-1] if stack else None
    trace = ''.join(traceback.format_exception(type(exc), exc, exc.__traceback__)) if exc else ''
    log = recent_log(log_path) + '\n' + command + '\n' + trace
    (folder / 'log.txt').write_text(redact(''.join(handle_sensitive_logs(log.splitlines(True)))), encoding='utf8')
    cache = getattr(device, '__dict__', {}).get('_diagnostic_cache')
    rows = getattr(device, 'screenshot_deque', ()) if device is not None else ()
    report = dict(schema=1, task=command, type=type(exc).__name__ if exc else 'Error',
                  location=f'{Path(site.filename).name}:{site.lineno}' if site else '',
                  message=mask(str(exc))[:500] if exc else '', stack=mask(trace)[-32768:],
                  frames=[], events=cache.history() if cache else [],
                  environment={'系统': platform.system(), 'Python': platform.python_version()})
    device_opts = getattr(getattr(getattr(device, 'config', None), 'script', None), 'device', None)
    report['environment']['截图方式'] = str(getattr(device_opts, 'screenshot_method', '-'))
    report['environment']['控制方式'] = str(getattr(device_opts, 'control_method', '-'))
    for i, row in enumerate(rows):
        name = row['time'].strftime('%Y-%m-%d_%H-%M-%S-%f') + f'_{i:02d}.png'
        try:
            save_image(handle_sensitive_image(row['image']), str(folder / name))
        except Exception:
            report['image_failure'] = True
            continue
        report['frames'].append(dict(name=name, time=row['time'].isoformat(), kind=row.get('kind', 'recent'),
                                     action=row.get('action'), match=row.get('match')))
    if rows:
        report['environment']['画面'] = ' × '.join(map(str, rows[-1]['image'].shape[1::-1]))
    for event in report['events']:
        event['name'] = mask(event['name'])
    for frame in report['frames']:
        for key in ('action', 'match'):
            if frame[key]:
                frame[key]['name'] = mask(frame[key]['name'])
    (folder / REPORT).write_text(json.dumps(report, ensure_ascii=False), encoding='utf8')
    expire(root, folder.name.rsplit('_', 1)[0], now - getattr(options, 'retention_days', 14) * 86400000)
    return folder


def expire(root, prefix, cutoff):
    """Retire only reports created here. Never recursively remove foreign files."""
    for folder in root.glob('*'):
        name, _, stamp = folder.name.rpartition('_')
        if name != prefix or not re.fullmatch(r'\d{13}', stamp) or int(stamp) >= cutoff:
            continue
        if not folder.is_dir() or folder.resolve().parent != root.resolve() or folder.is_symlink():
            continue
        report = load(folder / REPORT)
        if report.get('schema') != 1 or ((folder / MARK).exists() and load(folder / MARK).get('favorite') is not False):
            continue
        if not isinstance(report.get('frames'), list) or not all(
            isinstance(row, dict) and isinstance(row.get('name'), str) and row['name'].endswith('.png')
            for row in report['frames']
        ):
            continue
        owned = {REPORT, MARK, MARK + '.lock', 'log.txt'} | {row['name'] for row in report['frames']}
        files = list(folder.iterdir())
        if all(p.is_file() and not p.is_symlink() and p.name in owned for p in files):
            for path in files:
                path.unlink(missing_ok=True)
            folder.rmdir()


def write_zip(service, error_id, selected, output, extra=True):
    info = service._get_error_info(error_id)
    folder = info.path
    path = folder / 'log.txt'
    if path.is_symlink() or (path.exists() and path.stat().st_size > 32 * 1024 * 1024):
        raise ValueError('日志文件异常或超过 32 MiB')
    log = path.read_text(encoding='utf8', errors='replace') if path.is_file() else '[本次未保存日志]'
    meta = metadata(folder, True)
    chosen = set(selected)
    files = []
    for name in chosen:
        if not re.fullmatch(r'[^/\\:\x00-\x1f]+\.png', name, re.I) or (folder / name).is_symlink():
            raise ValueError('截图名称无效')
        files.append(service.get_error_image_path(error_id, name))
    if sum(p.stat().st_size for p in files) > 256 * 1024 * 1024:
        raise ValueError('所选截图超过 256 MiB')
    with zipfile.ZipFile(output, 'w') as archive:
        extra_lines = [json.dumps(e, ensure_ascii=False) for e in meta.get('events', [])]
        archive.writestr('log.txt', mask(log + '\n' + '\n'.join(extra_lines), extra), zipfile.ZIP_DEFLATED)
        for path in sorted(files):
            archive.write(path, 'screenshots/' + path.name)
