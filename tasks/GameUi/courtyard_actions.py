"""庭院入口操作和未知皮肤的阴阳寮往返。"""
from copy import copy
from dataclasses import replace

import cv2

from module.base.click_policy import NAVIGATION, keep_original_clicks
from module.base.ui_transition import StableObservation, TransitionTimeout
from module.logger import logger
from tasks.Component.GeneralBuff.assets import GeneralBuffAssets
from tasks.GameUi.assets import GameUiAssets as G
from tasks.GameUi.courtyard import matching_skins, panel_button
from tasks.Restart.assets import RestartAssets


_ENTER = replace(NAVIGATION, stable=1.0)
_MAX_TRIPS = 3


class CourtyardRefreshTimeout(TransitionTimeout):
    """换肤已经尝试过，调用方不能当作普通路径未命中继续操作。"""


def _header_visible(image):
    # 町中也有底栏。只用顶部加成和邮件共同确认来源，排除弹窗后方变暗的图标。
    if getattr(image, 'shape', None) != (720, 1280, 3):
        return False
    for template in (GeneralBuffAssets.I_BUFF_1, RestartAssets.I_HARVEST_MAIL_TOP_RIGHT):
        template.load_image()
        rule = copy(template)
        rule.roi_front = list(template.roi_front)
        if not rule.match(image):
            return False
        x, y, w, h = rule.roi_front
        if cv2.absdiff(image[y:y+h, x:x+w], rule.image).mean() > 25:
            return False
    return True


def _blocked(task):
    return task.ui_dialog_visible() or task.appear([
        task.I_UI_REWARD, G.I_BACK_RED, G.I_CHECK_TOWN, G.I_TOWN_GOTO_MAIN, G.I_CHECK_GUILD_CLOSE,
    ])


def refresh_unknown_courtyard(task, timeout=15):
    """返回 True 时已用新图确认支持的皮肤。开始操作后失败必须中止，不能沿旧路径续点。"""
    if (timeout <= 0 or keep_original_clicks(task) or not _header_visible(getattr(task.device, 'image', None))
            or matching_skins(task.device.image) or _blocked(task)
            or task.appear([G.I_BACK_YELLOW, G.I_CHECK_GUILD])
            or not task.appear([RestartAssets.I_LOGIN_SCROOLL_CLOSE, G.I_MAIN_GOTO_GUILD])):
        return False

    try:
        return _refresh_via_guild(task, min(15, timeout))
    except TransitionTimeout as error:
        raise CourtyardRefreshTimeout(str(error)) from error


def _refresh_via_guild(task, timeout):
    step = task.ui_step('刷新庭院·进入阴阳寮', _ENTER, timeout)
    arrived = StableObservation()
    unknown = StableObservation()
    trips = 0
    returning = False
    while True:
        now = step.frame()
        if _blocked(task):
            arrived.reset()
            unknown.reset()
            continue
        guild = task.appear(G.I_CHECK_GUILD)
        back = task.appear(G.I_BACK_YELLOW)
        if guild or back:
            arrived.reset()
            unknown.reset()
            if not (guild and back):
                continue
            if not returning:
                if not step.attempts or step.submitted_key != G.I_MAIN_GOTO_GUILD.name:
                    continue
                step.finish()
                step = task.ui_step('刷新庭院·退出阴阳寮', NAVIGATION, step.remaining())
                returning = True
                trips += 1
                continue
            if step.submit(G.I_BACK_YELLOW):
                task.ui_current = None
            continue

        # 只有实际点过返回，才把下一张庭院截图当作一次往返的结果。
        if returning and not step.attempts:
            continue
        image = task.device.image
        skins = matching_skins(image)
        if len(skins) == 1:
            unknown.reset()
            if not returning and step.attempts and step.submitted_key == G.I_MAIN_GOTO_GUILD.name:
                continue
            if arrived.matches(now, 0.35, skins):
                step.check()
                step.finish()
                logger.info(f'已确认庭院皮肤 {next(iter(skins))}，阴阳寮往返 {trips} 次')
                return True
            continue
        arrived.reset()
        if skins or not _header_visible(image):
            unknown.reset()
            continue
        if returning:
            step.finish()
            step = task.ui_step('刷新庭院·进入阴阳寮', _ENTER, step.remaining())
            returning = False
            continue
        if trips >= _MAX_TRIPS:
            # 最后一次返回也要给背景留出加载时间。
            if unknown.matches(now, 1.0, '未知庭院'):
                raise TransitionTimeout(f'阴阳寮往返 {_MAX_TRIPS} 次后仍未识别到已适配的庭院皮肤')
            continue
        if task.appear(RestartAssets.I_LOGIN_SCROOLL_CLOSE):
            button = RestartAssets.I_LOGIN_SCROOLL_CLOSE
        elif task.appear(G.I_MAIN_GOTO_GUILD):
            if step.attempts and step.submitted_key == RestartAssets.I_LOGIN_SCROOLL_CLOSE.name:
                step.finish()
                step = task.ui_step('刷新庭院·进入阴阳寮', _ENTER, step.remaining())
                continue
            button = G.I_MAIN_GOTO_GUILD
        else:
            continue
        if step.submit(button):
            task.ui_current = None
            if button is G.I_MAIN_GOTO_GUILD:
                logger.info(f'未识别到庭院皮肤，进入阴阳寮后重新识别（{trips + 1}/{_MAX_TRIPS}）')


class CourtyardRecovery:
    """每个入口只在成功换肤后重新计时一次，保留原点击记录和上层总时限。"""

    def __init__(self, step, outer=None):
        self.step = step
        self.outer = outer
        self.recovered = False
        self.search_started = step.started

    def refresh(self):
        if self.recovered:
            return False
        step = self.step
        step.check()
        timeout = min(15, self.outer.remain()) if self.outer is not None else 15
        if not refresh_unknown_courtyard(step.task, timeout):
            return False
        self.recovered = True
        self.search_started = step.clock()
        remaining = min(15, self.outer.remain()) if self.outer is not None else 15
        step.deadline = self.search_started + remaining
        step.source.reset()
        return True


def submit_panel_entry(task, recovery, kind):
    """调用方已在本帧排除目标面板。补点必须仍是同一皮肤的同一区域。"""
    step = recovery.step
    if (step.attempts >= step.policy.attempts or task.ui_dialog_visible()
            or task.appear([task.I_UI_REWARD, G.I_BACK_RED, G.I_BACK_YELLOW])):
        return False
    button = panel_button(task.device.image, kind)
    if not button:
        if not step.attempts:
            recovery.refresh()
        return False
    if task.appear(RestartAssets.I_LOGIN_SCROOLL_CLOSE):
        return False
    if step.submit(button, key=(button.name, button.roi_front)):
        task.ui_current = None
        return True
    return False
