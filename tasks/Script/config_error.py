# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
from pydantic import BaseModel, ValidationError, validator, Field
from tasks.Component.config_base import MultiLine

from module.logger import logger


class Error(BaseModel):
    handle_error: bool = Field(default=True,
                               description='handle_error_help')
    error_repeated: bool = Field(default=False,
                               description='是否多次出错关闭模拟器')
    save_error: bool = Field(default=True,
                             description='')
    screenshot_length: int = Field(
        default=10,
        description='',
        ge=1,
    )
    smart_cache: bool = True
    dedup_frames: bool = True
    action_frames: int = Field(default=3, ge=1, le=98)
    page_frames: int = Field(default=3, ge=1, le=98)
    history_seconds: int = Field(default=60, ge=1, le=600)
    record_actions: bool = True
    retention_days: int = Field(default=14, ge=1, le=365)
    mask_export: bool = True
    notify_enable: bool = Field(default=False,
                                description='')
    notify_config: MultiLine = Field(default='provider: null', description='notify_config_help')


