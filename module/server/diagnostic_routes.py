"""Small JSON endpoints shared with the desktop workbench."""
from copy import deepcopy
from tempfile import SpooledTemporaryFile
from typing import Literal

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from module.config.utils import read_file, update_config_json
from module.server.api_logger import ApiLoggingRoute
from module.server.error_evidence import MARK, write_zip
from module.server.log_service import LogServiceError, log_browser_service

router = APIRouter(route_class=ApiLoggingRoute)


class CacheOptions(BaseModel):
    save_error: bool = True
    screenshot_length: int = Field(10, ge=1, le=100)
    smart_cache: bool = True
    dedup_frames: bool = True
    action_frames: int = Field(3, ge=1, le=98)
    page_frames: int = Field(3, ge=1, le=98)
    record_actions: bool = True
    history_seconds: int = Field(60, ge=1, le=600)
    retention_days: int = Field(14, ge=1, le=365)
    mask_export: bool = True


def config_path(name):
    from module.server.config_manager import ConfigManager
    try:
        path = ConfigManager.config_path(ConfigManager.validate_config_name(name, allow_template=False))
    except ValueError as exc:
        raise HTTPException(400, '配置名称无效') from exc
    if not path.is_file() or path.is_symlink():
        raise HTTPException(404, '未找到配置')
    return path


@router.get('/diagnostics/settings/{name}')
def read_options(name: str):
    from module.device.diagnostic_cache import quotas
    values = read_file(str(config_path(name))).get('script', {}).get('error', {})
    options = CacheOptions(**{**values, 'screenshot_length': min(100, int(values.get('screenshot_length', 10)))})
    if options.screenshot_length < 4:
        options.smart_cache = False
    else:
        options.action_frames, options.page_frames, _ = quotas(
            options.screenshot_length, options.action_frames, options.page_frames)
    return options


@router.post('/diagnostics/settings/{name}')
def change_options(name: str, options: CacheOptions):
    if options.smart_cache and options.action_frames + options.page_frames + 2 > options.screenshot_length:
        raise HTTPException(422, '请为最近现场和报错现场各保留至少一张截图')

    def merge(latest):
        data = deepcopy(latest)
        data.setdefault('script', {}).setdefault('error', {}).update(options.model_dump())
        return data

    update_config_json(config_path(name), merge, require_existing=True)
    return options


class Review(BaseModel):
    status: Literal['待处理', '已修复', '已忽略']
    favorite: bool


@router.post('/errors/{error_id}/review')
def review(error_id: str, value: Review):
    try:
        path = log_browser_service._get_error_info(error_id).path / MARK
        if path.is_symlink():
            raise HTTPException(400, '无效路径')
        update_config_json(path, lambda _: value.model_dump())
        return value
    except LogServiceError as exc:
        raise HTTPException(exc.status_code, exc.message) from exc


class Export(BaseModel):
    images: list[str] = Field(max_length=100)
    mask: bool = True


@router.post('/errors/{error_id}/archive')
def archive(error_id: str, selection: Export):
    output = SpooledTemporaryFile(max_size=4 * 1024 * 1024)
    try:
        write_zip(log_browser_service, error_id, selection.images, output, selection.mask)
        output.seek(0)
    except LogServiceError as exc:
        output.close()
        raise HTTPException(exc.status_code, exc.message) from exc
    except (ValueError, OSError) as exc:
        output.close()
        raise HTTPException(400, '打包失败，请检查文件或减少所选截图') from exc
    return StreamingResponse(iter(lambda: output.read(128 * 1024), b''),
                             media_type='application/zip', background=BackgroundTask(output.close),
                             headers={'Cache-Control': 'no-store'})
