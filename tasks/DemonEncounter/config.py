# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
from pydantic import BaseModel, Field, model_validator
from tasks.Component.config_base import ConfigBase, Time
from tasks.Component.config_scheduler import Scheduler


class BestDemonBossSelect(BaseModel):
    best_demon_shinkirou_select: bool = Field(default=False, description='极蜃气楼是否开启')
    best_demon_tsuchigumo_select: bool = Field(default=False, description='极土蜘蛛是否开启')
    best_demon_gashadokuro_select: bool = Field(default=False, description='极荒骷髅是否开启')
    best_demon_namazu_select: bool = Field(default=False, description='极地震鲇是否开启')


# 普通和极逢魔首领共用的御魂配置
class DemonConfig(BaseModel):
    enable: bool = Field(
        default=False,
        description="普通和极逢魔共用当天的御魂和阵容预设。填写分组名,队伍名，例如 逢魔之时,歌。-1,-1 表示不切换。",
    )
    # 周一
    demon_kiryou_utahime: str = Field(default="-1,-1", description="鬼灵歌姬御魂")
    # 周二
    demon_shinkirou: str = Field(default="-1,-1", description="蜃气楼御魂")
    # 周三 土蜘蛛
    demon_tsuchigumo: str = Field(default="-1,-1", description="土蜘蛛御魂")
    # 周四 荒骷髅
    demon_gashadokuro: str = Field(default="-1,-1", description="荒骷髅御魂")
    # 周五 地震鲇
    demon_namazu: str = Field(default="-1,-1", description="地震鲇御魂")
    # 周六 胧车
    demon_oboroguruma: str = Field(default="-1,-1", description="胧车御魂")
    # 周日 夜荒魂
    demon_nightly_aramitama: str = Field(default="-1,-1", description="夜荒魂御魂")


class UtilizeScheduler(Scheduler):
    priority: int = Field(default=2, description='priority_help')
    server_update: Time = Field(default=Time(17), description='demon_encounter_time_help')


class EncounterConfig(BaseModel):
    # 是否勾玉换取100体力
    enable_100ap: bool = Field(default=False)
    # 是否进行战斗（小鬼王、打怪）
    enable_four: bool = Field(default=True)
    # 是否进行BOSS战斗
    enable_boss: bool = Field(default=True)


class DemonEncounter(ConfigBase):
    scheduler: UtilizeScheduler = Field(default_factory=UtilizeScheduler)
    encounter_config: EncounterConfig = Field(default_factory=EncounterConfig)
    best_demon_boss_config: BestDemonBossSelect = Field(default_factory=BestDemonBossSelect)
    demon_soul_config: DemonConfig = Field(default_factory=DemonConfig)

    @model_validator(mode='before')
    @classmethod
    def migrate_encounter_options(cls, values):
        # 旧版将体力和战斗开关放在编号换魂栏，逐项保留已有选择。
        if isinstance(values, dict) and isinstance(values.get('switch_soul'), dict):
            options = values.get('encounter_config', {})
            if isinstance(options, dict):
                old = values['switch_soul']
                inherited = {key: old[key] for key in EncounterConfig.model_fields if key in old}
                return {**values, 'encounter_config': {**inherited, **options}}
        return values
