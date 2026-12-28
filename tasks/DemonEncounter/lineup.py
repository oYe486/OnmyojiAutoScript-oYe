"""逢魔集结解锁和首领准备页的阵容预设，与式神录装配、灯笼战斗相互独立。"""
import numpy as np

from module.atom.click import RuleClick
from module.atom.image import RuleImage
from module.atom.ocr import RuleOcr
from module.atom.swipe import RuleSwipe
from module.base.click_policy import SELECT, SUBMIT
from module.base.ui_transition import StableObservation


def _icon(name, roi, search=None):
    return RuleImage(roi, search or roi, 'Template matching', 0.84,
                     f'./tasks/DemonEncounter/boss/lineup_{name}.png')


def _names(name, roi):
    return RuleOcr(roi=roi, area=roi, mode='Full', method='Default', keyword='', name=name)


class BossLineup:
    boss_preset = None
    I_LINEUP_LOCKED = _icon('locked', (803, 547, 30, 34))
    I_LINEUP_UNLOCKED = _icon('unlocked', (803, 547, 30, 34))
    I_LINEUP_PRESET = _icon('preset', (29, 635, 34, 50))
    I_LINEUP_PANEL = _icon('panel', (157, 636, 44, 71))
    O_LINEUP_GROUP = _names('lineup_group', (32, 233, 133, 463))
    O_LINEUP_TEAM = _names('lineup_team', (257, 232, 350, 399))
    # 用菱形编号定位标题行。第四排只露出标题，不能按头像位置点击。
    LINEUP_NUMBERS = tuple(_icon(f'row{i+1}', (226, 243 + 120*i, 23, 26),
                                 (210, 232, 47, 399)) for i in range(4))

    def _clear_lineup(self):
        return not (self.ui_dialog_visible() or self.appear(self.I_UI_REWARD, threshold=0.6))

    def _lock_state(self):
        if not self._clear_lineup() or not self.appear(self.I_BOSS_GATHER):
            return None
        locked = self.appear(self.I_LINEUP_LOCKED)
        unlocked = self.appear(self.I_LINEUP_UNLOCKED)
        return locked if locked != unlocked else None

    def unlock_boss_lineup(self):
        self.ui_transition(self.I_LINEUP_LOCKED, lambda: self._lock_state() is False,
                           stage='逢魔确认阵容已解锁', guard=lambda: self._lock_state() is True,
                           policy=SUBMIT)

    def _panel_visible(self):
        # 默认队伍人数可能不符，不能要求已经有出战按钮。
        return self.appear((self.I_LINEUP_PANEL, self.I_PRESET_ENSURE, self.I_PRESENT_LESS_THAN_5))

    def _boss_ready(self):
        return (self._clear_lineup() and self.appear(self.I_PREPARE_HIGHLIGHT)
                and not self._panel_visible() and not self.appear(self.I_BOSS_GATHER))

    def _lineup_panel(self):
        return (self._clear_lineup() and self._panel_visible() and not self.appear(self.I_BOSS_GATHER)
                and bool(self._group_rows()))

    def _lineup_row(self, target, rows, rule):
        if isinstance(target, int):
            return rows.get(target)
        area = self._unique_row(self._soul_rows(rule, self.device.image), target)
        if area:
            center = area[1] + area[3] // 2
            return next((y for y in rows.values() if abs(y - center) <= 12), None)

    def _group_rows(self):
        # 共八组，窗口上下端可能各只露出部分行。只给完整且对齐的行编号。
        strip = self.device.image[234:697, 38:157, 0]
        bright = np.median(strip, axis=1) > 185
        edges = np.flatnonzero(np.diff(np.r_[False, bright, False])).reshape(-1, 2)
        if len(edges) != 8:
            return {}
        rows = {i: 234 + int(a + b) // 2 for i, (a, b) in enumerate(edges, 1) if 50 <= b - a <= 61}
        if len(rows) < 6 or np.any(np.abs(np.diff(list(rows.values())) - 63) > 3):
            return {}
        return rows

    def _group_active(self, y):
        band = self.device.image[y-14:y+14, 36:161]
        return np.mean((band[:, :, 0] > 237) & (band[:, :, 2] < 174)) > 0.45

    def _team_rows(self):
        return {i: icon.roi_front[1] + 13 for i, icon in enumerate(self.LINEUP_NUMBERS, 1)
                if self.appear(icon)}

    def _team_active(self, y):
        # 上一行底边紧挨下一行顶边，只认标题两侧的紫边。
        for x in (181, 660):
            band = self.device.image[y-12:y+12, x:x+16]
            purple = (band[:, :, 2] > 190) & (band[:, :, 1] < 135)
            if np.mean(purple.any(axis=1)) < 0.75:
                return False
        return True

    def _confirmed_group(self, group, expected):
        if not self._lineup_panel():
            return False
        rows = self._group_rows()
        y = self._lineup_row(group, rows, self.O_LINEUP_GROUP)
        return (y is not None and abs(expected-y) <= 4
                and [v for v in rows.values() if self._group_active(v)] == [y])

    def _select_lineup_row(self, group_y=None):
        group, team = self.boss_preset
        choosing_group = group_y is None
        target = group if choosing_group else team
        rule = self.O_LINEUP_GROUP if choosing_group else self.O_LINEUP_TEAM
        label = '分组' if choosing_group else '队伍'
        step = self.ui_step(f'逢魔选择{label} {target}', SELECT, timeout=10)
        selected = StableObservation()
        page = StableObservation()
        searched = set()
        while True:
            now = step.frame()
            valid = self._lineup_panel() if choosing_group else self._confirmed_group(group, group_y)
            if not valid:
                selected.reset()
                page.reset()
                continue
            rows = self._group_rows() if choosing_group else self._team_rows()
            y = self._lineup_row(target, rows, rule)
            if y is None:
                selected.reset()
                if (not rows or step.attempts
                        or not page.matches(now, 0.5, tuple(rows), tuple(rows.values()))):
                    continue
                # 每端最多查找一次，滑动后重新定位，不能按旧行号盲点。
                end = 8 if choosing_group else 4
                searched.update(rows)
                missing = [i for i in (1, end) if i not in searched]
                if not missing:
                    continue
                destination = target if target in missing else missing[0]
                searched.add(destination)
                up = destination == end
                x = 78 if choosing_group else 400
                start, stop = (510, 365) if up else (365, 510)
                step.check()
                self.swipe(RuleSwipe((x, start, 32, 15), (x, stop, 32, 15), 'default', rule.name),
                           duration=0.35)
                continue
            page.reset()
            if choosing_group:
                ready = [v for v in rows.values() if self._group_active(v)] == [y]
                roi = (55, y-14, 85, 28)
            else:
                # 六人和七人战的可用队伍不同。紫框已命中时等出战，不能重复点或改用其他队伍。
                active = [v for v in rows.values() if self._team_active(v)]
                if len(active) > 1 or (active == [y] and not self.appear(self.I_PRESET_ENSURE)):
                    selected.reset()
                    continue
                ready = active == [y]
                roi = (275, y-8, 270, 16)
            if ready:
                if selected.matches(now, 0.25, target, (y,)):
                    step.check()
                    step.finish()
                    return y
                continue
            selected.reset()
            step.submit(RuleClick(roi, roi, name=rule.name))

    def _can_deploy(self, group_y, team_y):
        group, team = self.boss_preset
        if not self._confirmed_group(group, group_y):
            return False
        rows = self._team_rows()
        y = self._lineup_row(team, rows, self.O_LINEUP_TEAM)
        return (y is not None and abs(y - team_y) <= 4
                and [v for v in rows.values() if self._team_active(v)] == [y])

    def prepare_boss_lineup(self):
        if not self.boss_preset:
            return
        # 先等首领准备页，避免在集结倒计时或加载画面调用预设 OCR。
        self.ui_wait_value(lambda: True if self._boss_ready() else None, stage='等待逢魔首领准备页')
        self.ui_transition((self.I_PRESET, self.I_PRESET_WIT_NUMBER, self.I_LINEUP_PRESET,
                            self.O_PRESET, self.O_PRESET_FULL), self._lineup_panel,
                           stage='逢魔打开战斗预设', guard=self._boss_ready, require_input=True)
        group_y = self._select_lineup_row()
        team_y = self._select_lineup_row(group_y)
        self.ui_transition(self.I_PRESET_ENSURE, self._boss_ready, stage='逢魔预设出战',
                           guard=lambda: self._can_deploy(group_y, team_y), policy=SUBMIT, require_input=True)

    def ready_boss(self):
        """在首领长等待保护内点击准备，面板未关闭时不点穿。"""
        step = self.ui_step('逢魔首领准备', SELECT)
        gone = StableObservation()
        while True:
            if 'BATTLE_STATUS_S' not in self.device.detect_record:
                self.device.stuck_record_add('BATTLE_STATUS_S')
            now = step.frame()
            if not self._clear_lineup() or self._panel_visible() or self.appear(self.I_BOSS_GATHER):
                gone.reset()
                continue
            if self.appear(self.I_PREPARE_HIGHLIGHT):
                gone.reset()
                step.submit(self.I_PREPARE_HIGHLIGHT.appear_target)
            elif step.attempts and gone.matches(now, 0.25, '准备结束'):
                step.check()
                step.finish()
                return
