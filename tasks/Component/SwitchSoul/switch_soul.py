# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
import re
from copy import copy
from functools import cached_property
from time import monotonic
from typing import NamedTuple
from weakref import ref

import cv2
import numpy as np

from module.atom.ocr import RuleOcr
from module.base.click_policy import NAVIGATION, PRESET_ENTRY, SELECT, SUBMIT, keep_original_clicks
from module.base.ui_transition import StableObservation, UITransition
from module.exception import GameStuckError
from module.logger import logger, runtime_log
from tasks.Component.Costume.config import ShikigamiType
from tasks.Component.SwitchSoul import legacy
from tasks.Component.SwitchSoul.assets import SwitchSoulAssets
from tasks.GameUi.game_ui import GameUi
from tasks.GameUi.page import page_shikigami_records


class _NumberedPreset(NamedTuple):
    target: str | tuple
    names: tuple[str, str]
    centers: tuple[int, int]
    cache_key: str | tuple | list


class _SoulNameProof:
    """一次装配内的名称复核依据。只保存成功读到唯一全名的局部原图。"""

    def __init__(self):
        self.columns = {}

    def clear(self):
        self.columns.clear()

    def remember(self, rule, image, name, area):
        x, y, w, h = rule.roi
        column = image[y:y + h, x:x + w]
        if area is None or column.shape != (h, w, 3):
            return
        left, top, width, height = area
        # 保留字框外沿，空白或缺字的画面不能作为后续观察依据。
        row = np.s_[max(0, top - y - 4):top - y + height + 4,
                    max(0, left - x - 4):left - x + width + 4]
        if not column[row].size or cv2.cvtColor(column[row], cv2.COLOR_RGB2GRAY).std() < 12:
            return
        self.columns[tuple(rule.roi), name] = (area, row, column.copy())

    def verified(self, rule, image, name):
        key = tuple(rule.roi), name
        saved = self.columns.get(key)
        if saved is None:
            return None
        area, row, original = saved
        x, y, w, h = rule.roi
        current = image[y:y + h, x:x + w]
        # 全名及边缘必须逐像素一致。其余位置只允许底纹微动，有新行、重名或滚动就重读整列。
        # 始终和 OCR 原图比较，不能逐帧漂移。
        if current.shape == original.shape and np.array_equal(original[row], current[row]):
            diff = cv2.absdiff(original, current)
            if diff.max() <= 14 and diff.mean() <= 0.5:
                return area
        del self.columns[key]
        return None


class SwitchSoul(GameUi, SwitchSoulAssets):
    _current_switch_soul: str | tuple | list = '-'

    @staticmethod
    def _named_soul_key(group, team):
        # 名称允许纯数字或含逗号，不能和编号配置、其他分割方式共用同一个字符串键。
        return 'name', group, team

    def _numbered_soul_cached(self, target):
        cached = SwitchSoul._current_switch_soul
        if keep_original_clicks(self):
            return cached == target
        if cached == '-':
            return False
        if cached == target:
            return True
        # 只比较合法的单个编号，名称键和批量配置不参与转换。
        def numbers(value):
            if isinstance(value, str):
                if not re.fullmatch(r'\s*[1-8]\s*[,，]\s*[1-4]\s*', value):
                    return None
                return self.switch_parser(value)
            if isinstance(value, tuple) and len(value) == 2:
                return value
            return None

        key = numbers(target)
        return key is not None and key == numbers(cached)

    def run_switch_soul(self, target):
        self.__dict__.pop('_numbered_soul_frame', None)
        if self._numbered_soul_cached(target):
            runtime_log.changed('soul', f'[换魂] 已装备 {target}，跳过重复装配')
            return
        parsed = self.switch_parser(target) if isinstance(target, str) else target
        if not parsed:
            raise ValueError('御魂预设不能为空')
        if not self.ui_goto_page(page_shikigami_records):
            raise GameStuckError('切换御魂未到达式神录，停止换魂及后续任务操作')
        SwitchSoul._current_switch_soul = '-'
        self.click_preset()
        self.switch_souls(parsed)
        SwitchSoul._current_switch_soul = target
        if not keep_original_clicks(self) and isinstance(parsed, tuple):
            # 只允许本实例紧接着的按名请求复核，既不保留大图，也不为纯编号任务额外做 OCR。
            image = getattr(self.device, 'image', None)
            if isinstance(image, np.ndarray):
                self._numbered_soul_frame = (target, ref(image))

    def _take_numbered_soul(self):
        previous = self.__dict__.pop('_numbered_soul_frame', None)
        if previous is None or previous[0] != SwitchSoul._current_switch_soul:
            return None
        image = previous[1]()
        if image is not None and image is self.device.image:
            return self._numbered_soul_identity(previous[0])
        return None

    def _numbered_soul_identity(self, target: str | tuple) -> _NumberedPreset | None:
        """只读当前帧，不能用列表顺序推断编号，也不向公共缓存写入名称别名。"""
        if not self._preset_ready():
            return None
        row, team = self.switch_parser(target) if isinstance(target, str) else map(int, target)
        group_button = getattr(self, f'C_SOU_GROUP_{row}')
        team_button = getattr(self, f'I_SOU_SWITCH_{team}')
        if not self._group_selected(row) or not self.appear(team_button):
            return None

        def read_row(rule, button):
            center = button.coord_center()[1]
            rows = self._soul_rows(rule, self.device.image)
            hits = [(text, area) for text, area in rows if abs(area[1] + area[3] // 2 - center) <= 16]
            if len(hits) != 1:
                return None, None
            name, area = hits[0]
            if sum(text == name for text, _ in rows) != 1:
                return None, None
            return name, area

        group_name, group_area = read_row(self.O_SS_GROUP_NAME, group_button)
        if not group_name or not self._group_selected(row, group_area):
            return None
        team_name, team_area = read_row(self.O_SS_TEAM_NAME, team_button)
        if not team_name:
            return None
        centers = (group_area[1] + group_area[3] // 2, team_area[1] + team_area[3] // 2)
        return _NumberedPreset(target, (group_name, team_name), centers, SwitchSoul._current_switch_soul)

    def _same_numbered_soul(self, confirmed, group, team):
        if confirmed is None or confirmed.names != (group, team):
            return False
        # 狭间暗域在返回域内后才写缓存，也需要独立的新帧复核。
        self.screenshot()
        if SwitchSoul._current_switch_soul != confirmed.cache_key:
            return False
        current = self._numbered_soul_identity(confirmed.target)
        if current and current.names == confirmed.names and all(
                abs(a - b) <= 4 for a, b in zip(current.centers, confirmed.centers)):
            runtime_log.changed('soul', f'[换魂] 已确认 {confirmed.target} 对应 [{group},{team}]，跳过重复装配')
            return True
        return False

    def run_switch_soul_by_name(self, groupName, teamName):
        confirmed = self._take_numbered_soul()
        group_team = self._named_soul_key(groupName, teamName)
        if SwitchSoul._current_switch_soul == group_team:
            runtime_log.changed('soul', f'[换魂] 已装备 [{groupName},{teamName}]，跳过重复装配')
            return
        if not self.ui_goto_page(page_shikigami_records):
            raise GameStuckError('按名称切换御魂未到达式神录，停止换魂及后续任务操作')
        if self._same_numbered_soul(confirmed, groupName, teamName):
            return
        SwitchSoul._current_switch_soul = '-'
        self.click_preset()
        self.switch_soul_by_name(groupName, teamName)
        SwitchSoul._current_switch_soul = group_team

    def _preset_visible(self):
        return self.appear(self.I_SOU_TEAM_PRESENT) or any(
            self.appear(getattr(self, f'I_SOU_SWITCH_{i}')) for i in range(1, 5))

    def _soul_dialog(self):
        for button in (self.I_SOU_SWITCH_SURE, self.I_UI_SURE):
            if self.appear(button):
                return button
        return None

    def _soul_step(self, stage, policy, deadline=None):
        end = monotonic() + 15
        if deadline is not None:
            end = min(deadline, end)
        return UITransition(self, '换魂' + stage, policy, end, clock=monotonic)

    def click_preset(self) -> None:
        if keep_original_clicks(self):
            return legacy.click_preset(self)
        step = self._soul_step('打开预设', PRESET_ENTRY)
        cancelled = False
        while True:
            step.frame()
            if self.appear(self.I_UI_REWARD):
                continue
            if self.appear(self.I_CANCEL):
                if not cancelled and not step.attempts:
                    step.check()
                    step.end_processing()
                    cancelled = self.appear_then_click(self.I_CANCEL)
                continue
            if self._soul_dialog() or self.appear(self.I_CHECK_BLOCK) or self.appear(self.I_UI_CONFIRM):
                continue
            if self._preset_visible():
                step.check()
                step.finish()
                return
            if self.appear(self.I_CHECK_RECORDS) and self.appear(self.I_SOUL_PRESET):
                step.submit(self.I_SOUL_PRESET)

    @staticmethod
    def _soul_rows(rule, image):
        """OCR 返回的是搜索区域内的相对坐标，当前帧只识别一次。"""
        x, y, w, h = rule.roi
        rows = []
        for result in rule.detect_and_ocr(image):
            box = result.box
            left, top = box.min(axis=0).astype(int)
            right, bottom = box.max(axis=0).astype(int)
            left, top = max(0, int(left)), max(0, int(top))
            right, bottom = min(w, int(right)), min(h, int(bottom))
            if left < right and top < bottom and result.ocr_text:
                rows.append((result.ocr_text, (x + left, y + top, right - left, bottom - top)))
        return sorted(rows, key=lambda row: row[1][1])

    @staticmethod
    def _unique_row(rows, name):
        hits = [area for text, area in rows if text == name]
        if len(hits) > 1:
            raise GameStuckError('换魂预设同屏存在重名项，停止选择')
        return hits[0] if hits else None

    def _preset_ready(self):
        return not (self.appear(self.I_UI_REWARD) or self._soul_dialog() or self.appear(self.I_CHECK_BLOCK)
                    or self.appear(self.I_CANCEL) or self.appear(self.I_UI_CONFIRM)) and self._preset_visible()

    def _locate_soul_row(self, rule, *, name=None, selected_group=None, proof=None):
        """编号按原规则回顶。按名先查当前屏，缺失时回顶再逐页查找。"""
        finding_group = selected_group is None
        up, down = ((self.S_SS_GROUP_SWIPE_UP, self.S_SS_GROUP_SWIPE_DOWN) if finding_group
                    else (self.S_SS_TEAM_SWIPE_DOWN, self.S_SS_TEAM_SWIPE_UP))
        scan = UITransition(self, '换魂定位' + ('分组' if finding_group else '队伍'), SELECT,
                            monotonic() + 30, clock=monotonic)
        stable = StableObservation()
        previous = None
        to_top = True
        while True:
            now = scan.frame()
            # 逐页定位仍逐帧完整识别，只向选择步骤交接命中帧的分组和队名。
            if proof is not None:
                proof.clear()
            if not self._preset_ready() or (
                    not finding_group and not self._group_selected(*selected_group, proof=proof)):
                stable.reset()
                continue
            scan.check()
            rows = self._soul_rows(rule, self.device.image)
            scan.check()
            if not rows:
                stable.reset()
                continue
            names = tuple(text for text, area in rows)
            centers = tuple(y + h // 2 for _, (_, y, _, h) in rows)
            if not stable.matches(now, 0.50 if previous else 0.25, names, centers):
                continue
            if name is not None:
                area = self._unique_row(rows, name)
                if area:
                    if proof is not None:
                        proof.remember(rule, self.device.image, name, area)
                    scan.finish()
                    return area
            if previous and previous[0] == names and all(
                    abs(a - b) <= 4 for a, b in zip(previous[1], centers)):
                if not to_top:
                    target = f'分组 [{name}]' if finding_group else f'队伍 [{selected_group[2]},{name}]'
                    raise GameStuckError(f'换魂列表已到底，未找到{target}')
                if name is None:
                    scan.finish()
                    return
                to_top = False
            scan.check()
            scan.end_processing()
            self.swipe(up if to_top else down)
            previous = names, centers
            stable.reset()

    def _hanafuda_group_selected(self, center_y: int, tolerance: int = 16) -> bool:
        """花札幕台的旧模板是各行共有的底纹。选中行两侧有向内渐淡的金光。"""
        x, y, w, h = self.O_SS_GROUP_NAME.roi
        column = self.device.image[y:y + h, x:x + w]
        if column.shape != (h, w, 3):
            return False
        # 金边的绿色分量比同行无字底色更亮。右边框在 OCR 范围内只露出较暗的内沿。
        left = column[:, 1:4].mean(axis=1)
        right = column[:, -3:].mean(axis=1)
        warm = (left[:, 0] - left[:, 2] >= 60) & (right[:, 0] - right[:, 2] >= 60)
        left_glow = left[:, 1] - column[:, 15:22, 1].mean(axis=1)
        right_glow = right[:, 1] - column[:, -22:-15, 1].mean(axis=1)
        lit = np.flatnonzero(warm & (left_glow >= 28) & (right_glow >= 18))
        # 一行约 70 像素，金边约 54 像素，首行顶部可能被裁掉。零星亮点或多行高亮不放行。
        if len(lit) < 36 or lit[-1] - lit[0] >= 62:
            return False
        return abs(y + int(np.median(lit)) - center_y) <= tolerance

    def _checked_soul_name(self, rule, name, proof):
        image = self.device.image
        if proof is not None:
            area = proof.verified(rule, image, name)
            if area is not None:
                return area
        area = self._unique_row(self._soul_rows(rule, image), name)
        if proof is not None:
            proof.remember(rule, image, name, area)
        return area

    def _group_selected(self, row, area=None, name=None, *, proof=None):
        if name is not None:
            # 队伍列表加载或翻页期间分组也可能移动。不能仅凭旧行仍有选中条就装配。
            current = self._checked_soul_name(self.O_SS_GROUP_NAME, name, proof)
            if current is None or abs((current[1] + current[3] // 2) - (area[1] + area[3] // 2)) > 4:
                return False
            area = current
        if self.config.global_game.costume_config.costume_shikigami_type == ShikigamiType.COSTUME_SHIKIGAMI_11:
            if area is None:
                # 编号点击区偏下，列表滚动到底后第三行金边中心约为 239，点击中心为 256。
                center = getattr(self, f'C_SOU_GROUP_{row}').coord_center()[1]
                return self._hanafuda_group_selected(center, tolerance=20)
            return self._hanafuda_group_selected(area[1] + area[3] // 2)
        marker = getattr(self, f'I_SOU_CHECK_GROUP_{row}')
        if area is None and self.appear(marker):
            return True
        if area is None and row != 8:
            return False
        # 名称搜索可停在非整行位置。第八组也可能只有同皮肤第七组的选中条素材。
        if area is None:
            area = self.C_SOU_GROUP_8.roi_front
        check = copy(getattr(self, f'I_SOU_CHECK_GROUP_{min(row, 7)}'))
        check.roi_front = list(check.roi_front)
        x, _, w, _ = check.roi_back
        cy = area[1] + area[3] // 2
        check.roi_back = (x, cy - 36, w, 72)
        return self.appear(check)

    def _select_soul_group(self, number=None, name=None):
        rule = copy(self.O_SS_GROUP_NAME)
        self._locate_soul_row(rule, name=name)
        select = self._soul_step('选择分组', SELECT)
        selected = StableObservation()
        while True:
            now = select.frame()
            if not self._preset_ready():
                selected.reset()
                continue
            if name is None:
                row = number
                button = getattr(self, f'C_SOU_GROUP_{row}')
                area = button.roi_front
                active = self._group_selected(row)
            else:
                area = self._unique_row(self._soul_rows(rule, self.device.image), name)
                if not area:
                    selected.reset()
                    continue
                row = min(range(1, 9), key=lambda i: abs(
                    getattr(self, f'C_SOU_GROUP_{i}').coord_center()[1] - (area[1] + area[3] // 2)))
                rule.area = area
                button = rule
                active = self._group_selected(row, area)
            center = (area[0] + area[2] // 2, area[1] + area[3] // 2)
            if active:
                if selected.matches(now, 0.25, row, center):
                    select.check()
                    select.finish()
                    return row, area if name is not None else None, name
                continue
            selected.reset()
            select.submit(button, position=center)

    def _named_soul_button(self, rule, name, proof=None):
        area = self._checked_soul_name(rule, name, proof)
        if not area:
            return None
        # 在目标名称同行重新匹配换魂图标，不点击名称或按旧 OCR 纵坐标盲点。
        cy = area[1] + area[3] // 2
        for source in (self.I_SOU_CLICK_PRESENT, self.I_SOU_SWITCH_1, self.I_SOU_SWITCH_2,
                       self.I_SOU_SWITCH_3, self.I_SOU_SWITCH_4):
            button = copy(source)
            button.roi_front = list(button.roi_front)
            x, _, w, _ = button.roi_back
            button.roi_back = (x, cy - 40, w, 80)
            if self.appear(button):
                return button
        return None

    @cached_property
    def _soul_notice_ocr(self):
        # 两条提示会向上滚动，使用覆盖两行及滚动位置的区域。
        area = (400, 105, 480, 255)
        return RuleOcr(name='ss_soul_notice', mode='Full', method='Default', roi=area, area=area, keyword='')

    @staticmethod
    def _soul_notice_bar(image) -> bool:
        # 1280×720 的滚动提示居中，单行高约 36～40 像素。找横跨头像的暗条
        # 上下沿及中间的白字，避免把队名、等级或单个深色头像当成提示。
        strip = image[105:290, 510:770]
        gray = cv2.cvtColor(strip, cv2.COLOR_RGB2GRAY)
        edge = gray[2:].astype(np.int16) - gray[:-2]
        tops = np.flatnonzero((edge < -35).mean(axis=1) > 0.55) + 1
        bottoms = np.flatnonzero((edge > 35).mean(axis=1) > 0.55) + 1
        for top in tops:
            for bottom in bottoms[(bottoms - top >= 34) & (bottoms - top <= 44)]:
                if (gray[top + 3:bottom - 3] < 115).mean() < 0.60:
                    continue
                white = strip[top + 5:bottom - 5].min(axis=2) >= 160
                if white.any(axis=0).sum() >= 45 and white.any(axis=1).sum() >= 12:
                    return True
        return False

    def _soul_equipped_notice(self, image) -> bool:
        if self._soul_notice_bar(image):
            return True
        # 淡入淡出或滚动时边沿可能不完整，仍可用已知文字兜底。
        rows = self._soul_rows(self._soul_notice_ocr, image)
        # 列表名称和提示可能同高。仅合并中心对齐且相邻的文字框，避免跨列拼接。
        parts = sorted((y + h // 2, x, w, text) for text, (x, y, w, h) in rows)
        lines = []
        while parts:
            center = parts[0][0]
            row = sorted((x, w, text) for cy, x, w, text in parts if cy - center <= 10)
            parts = [part for part in parts if part[0] - center > 10]
            right = None
            for x, width, text in row:
                if right is None or x - right > 36:
                    lines.append('')
                lines[-1] += re.sub(r'[\s，,。.!！、·]', '', text)
                right = x + width
        return any(line in ('装备御魂成功', '替换阴阳师契灵成功') or
                   re.fullmatch(r'全队(?:正在|正|在|已在|已)使用预设御魂(?:和|和阴|和阴阳|和阴阳术)?', line)
                   for line in lines)

    @staticmethod
    def _soul_dialog_changed(first, current):
        # 御魂与契灵弹窗按钮完全相同，正文可直接替换。容忍淡入淡出和小幅位移。
        body = first[8:-8, 8:-8]
        if body.std() < 15 or current.std() < 15:
            return False
        return cv2.matchTemplate(current, body, cv2.TM_CCOEFF_NORMED).max() < 0.65

    def _soul_team_button(self, rule, number, name, proof=None):
        if name is not None:
            return self._named_soul_button(rule, name, proof)
        button = getattr(self, f'I_SOU_SWITCH_{number}')
        return button if self.appear(button) else None

    def _equip_soul(self, group, *, number=None, name=None):
        rule = copy(self.O_SS_TEAM_NAME)
        proof = _SoulNameProof()
        if name is not None:
            self._locate_soul_row(rule, name=name, selected_group=group, proof=proof)
        select = self._soul_step('选择队伍', SUBMIT)
        before = None
        while True:
            select.frame()
            previous, before = before, self.device.image
            if not self._preset_ready() or not self._group_selected(*group, proof=proof):
                proof.clear()
                continue
            select.check()
            button = self._soul_team_button(rule, number, name, proof)
            if button is None:
                proof.clear()
                continue
            submitted_y = button.coord_center()[1]
            if select.submit(button):
                break

        # 两次切换共用截止时间，每次都独立处理御魂、契灵弹窗和回执。
        notice = self._soul_equipped_notice
        for attempt in range(2):
            step = self._soul_step('确认装配', SUBMIT, select.deadline)
            returned = StableObservation()
            dialogs = []
            equipped = False
            stale = None
            submitted = select.last_click
            proof.clear()
            while True:
                prior_frame = self.device.image
                now = step.frame()
                if self.appear(self.I_UI_REWARD):
                    proof.clear()
                    returned.reset()
                    continue
                if self.appear(self.I_CHECK_BLOCK):
                    raise GameStuckError('换魂出现额外提示，无法确认装配')
                dialog = self._soul_dialog()
                if dialog is not None:
                    # 确认优先。弹窗出现前的提示作废，弹窗同帧不读提示。
                    equipped = False
                    proof.clear()
                    returned.reset()
                    if len(dialogs) >= 2:
                        continue
                    body = cv2.cvtColor(self.device.image[267:363, 412:868], cv2.COLOR_RGB2GRAY)
                    if dialogs and not self._soul_dialog_changed(dialogs[0], body):
                        continue
                    if step.submit(dialog):
                        dialogs.append(body)
                        submitted = step.last_click
                        step.finish('已提交确认')
                        step = self._soul_step('确认装配', SUBMIT, select.deadline)
                    continue
                if self.appear(self.I_CANCEL) or self.appear(self.I_UI_CONFIRM) or not self._preset_visible():
                    proof.clear()
                    returned.reset()
                    continue
                # 按名提交后首个稳定期内先捕捉短提示，原入口残影不能启动复核或补点计时。
                early = name is not None and now - submitted <= SUBMIT.stable
                if early:
                    visible = notice(self.device.image)
                    step.check()
                    if not visible:
                        continue
                if not self._group_selected(*group, proof=proof):
                    proof.clear()
                    returned.reset()
                    continue
                step.check()
                if not early:
                    visible = notice(self.device.image)
                    step.check()
                if visible:
                    proof.clear()
                    returned.reset()
                    # 同次提交的两张历史图不变。后续弹窗仍须有新提示，换队或补点重新查两帧。
                    if stale is None:
                        stale = notice(before)
                        step.check()
                        if not stale and previous is not None:
                            stale = notice(previous)
                            step.check()
                    equipped = not stale
                    continue
                current = self._soul_team_button(rule, number, name, proof)
                step.check()
                if current is None or abs(current.coord_center()[1] - submitted_y) > 4:
                    proof.clear()
                    returned.reset()
                    continue
                if equipped:
                    if returned.matches(now, 1.0 if len(dialogs) < 2 else 0.25, group):
                        step.check()
                        select.finish('已装配提示')
                        step.finish()
                        logger.info('换魂检测到新提示，已复核目标预设')
                        return
                    continue
                if attempt == 0:
                    # 不依赖首次成功提示的文案。只在同一入口连续稳定后复核一次。
                    if returned.matches(now, 2, group) and step.submit(current):
                        select.finish('未识别到提示')
                        logger.info('换魂未识别到提示，已再次切换同队复核')
                        select = step
                        previous, before = prior_frame, self.device.image
                        break

    def switch_soul_one(self, group: int, team: int) -> None:
        if keep_original_clicks(self):
            return legacy.switch_soul_one(self, group, team)
        if not 1 <= group <= 8:
            raise ValueError('御魂分组配置错误，只支持 [1-8]')
        if not 1 <= team <= 4:
            raise ValueError('御魂队伍配置错误，只支持 [1-4]')
        self._equip_soul(self._select_soul_group(number=group), number=team)
        runtime_log.summary('soul', '[换魂] 上次跳过装配记录汇总')
        logger.info(f'[换魂] 已切换御魂 [{group},{team}]')

    def switch_souls(self, target: tuple | list[tuple]) -> None:
        """
        切换御魂
        :param target: [(1, 1), (2, 2), (3, 3), (4, 4)]  或者是单独的一个元组(4, 4) 第一个是组, 第二个是队伍
        :return:
        """
        if isinstance(target, tuple):
            target = [target]
        previous = None
        for group, team in target:
            group = int(group)
            team = int(team)
            if previous == (group, team) and not keep_original_clicks(self):
                continue
            self.switch_soul_one(group, team)
            previous = group, team

    def exit_shikigami_records(self) -> None:
        if keep_original_clicks(self):
            return legacy.exit_shikigami_records(self)
        step = self._soul_step('退出式神录', NAVIGATION)
        gone = StableObservation()
        while True:
            now = step.frame()
            if (self.appear(self.I_UI_REWARD) or self._soul_dialog() or self.appear(self.I_CANCEL)
                    or self.appear(self.I_UI_CONFIRM) or self.appear(self.I_CHECK_BLOCK)):
                gone.reset()
                continue
            if not self.appear(self.I_SOU_CHECK_IN):
                if gone.matches(now, 0.35, '已离开'):
                    step.check()
                    step.finish()
                    logger.info('退出式神录')
                    return
                continue
            gone.reset()
            if self.appear(self.I_RECORD_SOUL_BACK):
                step.submit(self.I_RECORD_SOUL_BACK)

    def switch_soul_by_name(self, groupName, teamName):
        if keep_original_clicks(self):
            return legacy.switch_soul_by_name(self, groupName, teamName)
        if not all(isinstance(item, str) and item.strip() for item in (groupName, teamName)):
            raise ValueError('御魂分组和队伍名称不能为空')
        self._equip_soul(self._select_soul_group(name=groupName), name=teamName)
        runtime_log.summary('soul', '[换魂] 上次跳过装配记录汇总')
        logger.info(f'[换魂] 已切换御魂 [{groupName},{teamName}]')


if __name__ == '__main__':
    from module.config.config import Config

    c = Config('百鬼-16480')
    s = SwitchSoul(c)

    # s.click_preset()
    s.run_switch_soul(' 1， 1')
    s.run_switch_soul('4, 1')

    # s.switch_soul_by_name('契灵', '茨球')
    # s.run_switch_soul_by_name('寮活动', '阴界之门')
    # s.run_switch_soul_by_name('寮活动', '阴界之门')
