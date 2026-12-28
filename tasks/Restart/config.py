# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey

from pydantic import BaseModel, Field, TypeAdapter, field_validator, model_validator


_LEGACY_BOOL = TypeAdapter(bool)


class RestartConfig(BaseModel):
    error_restart: bool = Field(default=True, description='error_restart_help')
    error_restart_limit: int = Field(default=3, json_schema_extra={'minimum': 0}, description='error_restart_limit_help')

    @field_validator('error_restart_limit')
    @classmethod
    def validate_limit(cls, value: int) -> int:
        # ge 校验失败会触发上层 ConfigBase 整组回退，可能把用户关闭的异常重启重新打开。
        if value < 0:
            raise ValueError('异常重启次数上限不能为负数')
        return value


class LoginCharacterConfig(BaseModel):
    character: str = Field(default='', description='login_character_help')


class Restart(BaseModel):
    restart_config: RestartConfig = Field(default_factory=RestartConfig)
    login_character_config: LoginCharacterConfig = Field(default_factory=LoginCharacterConfig)

    @model_validator(mode='before')
    @classmethod
    def migrate_error_restart(cls, values):
        if not isinstance(values, dict) or not ('scheduler' in values or 'task_config' in values):
            return values
        settings = values.get('restart_config', {})
        if not isinstance(settings, dict) or 'error_restart' in settings:
            return values
        # 两个旧开关任一关闭均保持禁用。仅迁移开关，不恢复旧定时计划或登录附加事务。
        scheduler = values.get('scheduler', {})
        task = values.get('task_config', {})
        if not isinstance(scheduler, dict) or not isinstance(task, dict):
            raise ValueError('旧重启配置组必须是对象')
        enabled = _LEGACY_BOOL.validate_python(scheduler.get('enable', True))
        recover = _LEGACY_BOOL.validate_python(task.get('error_restart', True))
        return {**values, 'restart_config': {**settings, 'error_restart': enabled and recover}}
