# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
from pydantic import Field, TypeAdapter, model_validator
from tasks.Component.config_base import ConfigBase
from tasks.Component.config_scheduler import Scheduler


LEGACY_PET_OPTIONS = ('pets_happy', 'pets_feast')
_BOOL = TypeAdapter(bool)


def migrate_pet_options(data):
    if not isinstance(data, dict) or not any(key in data for key in LEGACY_PET_OPTIONS):
        return data
    result = data.copy()
    old = [result.pop(key) for key in LEGACY_PET_OPTIONS if key in result]
    if 'pets_courtyard_affairs' not in result:
        flags = [_BOOL.validate_python(value) for value in old]
        result['pets_courtyard_affairs'] = any(flags)
    return result


def migrate_pet_document(data):
    pets = data.get('pets', {})
    if 'pets_config' not in pets:
        return data
    return {**data, 'pets': {**pets, 'pets_config': migrate_pet_options(pets['pets_config'])}}


class PetsConfig(ConfigBase):
    pets_courtyard_affairs: bool = Field(default=True, title='执行庭院事务',
                                         description='pets_courtyard_affairs_help')
    # 是否执行一次御魂
    orochi_enable: bool = Field(title='是否执行一次御魂', default=True)

    @model_validator(mode='before')
    @classmethod
    def migrate_options(cls, data):
        return migrate_pet_options(data)


class Pets(ConfigBase):
    scheduler: Scheduler = Field(default_factory=Scheduler)
    pets_config: PetsConfig = Field(default_factory=PetsConfig)


