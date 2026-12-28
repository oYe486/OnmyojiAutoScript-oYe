"""公共导航用背景识别皮肤。入口目录保存原始坐标，旧识别仅供独立流程使用。"""

from copy import copy
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

import cv2
import numpy as np

from module.atom.click import RuleClick


@dataclass(frozen=True)
class CourtyardSkin:
    skin: str
    name: str
    x: int
    y: int
    affairs: tuple
    wanted: tuple
    yao: tuple

    @cached_property
    def template(self):
        path = Path(__file__).with_name('courtyard_skins') / f'main{self.skin}.png'
        image = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
        return cv2.cvtColor(image, cv2.COLOR_BGR2RGB)

    def match(self, image):
        # 仅允许背景在原位小幅变化。相关系数对整体变暗不敏感，另查颜色差以拒绝遮罩。
        h, w = self.template.shape[:2]
        patch = image[self.y-6:self.y+h+6, self.x-6:self.x+w+6]
        scores = cv2.matchTemplate(patch, self.template, cv2.TM_CCOEFF_NORMED)
        _, score, _, (x, y) = cv2.minMaxLoc(scores)
        return score > 0.85 and cv2.absdiff(patch[y:y+h, x:x+w], self.template).mean() <= 25


# 背景原点只用于识别。事务便签和悬赏没有分皮肤的旧坐标，取六张原图中图标的内圈。
COURTYARD_SKINS = (
    CourtyardSkin('16', '狐栖归处', 853, 148, (482, 459, 18, 18), (224, 304, 22, 24), (70, 409, 26, 40)),
    CourtyardSkin('15', '茨心乐园', 636, 102, (743, 432, 18, 18), (191, 284, 22, 24), (88, 397, 20, 57)),
    CourtyardSkin('13', '云景阆苑', 819, 283, (994, 379, 18, 18), (179, 219, 18, 20), (67, 317, 25, 66)),
    CourtyardSkin('4', '笔墨山河', 1025, 113, (1000, 379, 18, 18), (279, 280, 22, 24), (23, 376, 29, 108)),
    CourtyardSkin('2', '琼夜淬光', 43, 432, (1092, 481, 18, 18), (272, 300, 22, 24), (53, 446, 22, 51)),
    CourtyardSkin('5', '枫色秋庭', 963, 268, (914, 451, 18, 18), (204, 253, 22, 24), (8, 432, 43, 52)),
)
SUPPORTED_SKINS = frozenset(item.skin for item in COURTYARD_SKINS)


def matching_skins(image):
    if getattr(image, 'shape', None) != (720, 1280, 3):
        return frozenset()
    return frozenset(item.skin for item in COURTYARD_SKINS if item.match(image))


def courtyard_page_visible(image):
    # 曜标注图右端缺 4 像素。只补齐页面判定，普通入口仍要求完整分辨率。
    if getattr(image, 'shape', None) == (720, 1276, 3):
        image = cv2.copyMakeBorder(image, 0, 0, 0, 4, cv2.BORDER_CONSTANT)
    return len(matching_skins(image)) == 1


def panel_button(image, kind):
    skins = matching_skins(image)
    if len(skins) != 1:
        return None
    skin = next(item for item in COURTYARD_SKINS if item.skin in skins)
    roi = {'affairs': skin.affairs, 'wanted': skin.wanted, 'yao': skin.yao}[kind]
    if CourtyardEntrances.safe_roi(roi):
        return RuleClick(roi, roi, name=f'C_COURTYARD_{kind.upper()}_{skin.skin}')


@dataclass(frozen=True)
class Entrance:
    skin: str
    kind: str
    template: object
    roi: tuple


class CourtyardEntrances:
    def __init__(self, groups):
        self.entries = []
        self.supplemental = set()
        self.detail_names = set()
        for kind, templates in groups.items():
            for template in templates:
                # 动画变体（如 _14_1）属于同一皮肤，不重复计票。
                skin = self.skin_of(template.name, kind)
                frozen = copy(template)
                frozen.roi_front = list(template.roi_front)
                self.entries.append(Entrance(skin, kind, frozen, tuple(template.roi_front)))

    @staticmethod
    def skin_of(name, kind):
        suffix = name.removeprefix(kind).strip('_')
        return suffix.split('_')[0] if suffix else 'default'

    def extended(self, groups):
        """扩展普通导航目录，不修改旧入口列表。已有入口的补充局部仅供识别。"""
        result = CourtyardEntrances(groups)
        known = {(entry.skin, entry.kind) for entry in self.entries}
        result.supplemental = self.supplemental | {e.template.name for e in result.entries}
        result.detail_names = self.detail_names | {
            e.template.name for e in result.entries if (e.skin, e.kind) in known}
        result.entries.extend(self.entries)
        return result

    @staticmethod
    def safe_roi(roi):
        x, y, w, h = roi
        # 原始 roi_front 是有效点击区域，只校验屏幕边界，不限制区域大小。
        return (0 <= x < 1280 and 0 <= y < 720 and
                w > 0 and h > 0 and
                x + w <= 1280 and y + h <= 720)

    @staticmethod
    def _matcher(entry, *, margin=None):
        # 像素缓存在目录副本上，点击范围按实际素材大小重建，不改写原始区域。
        height, width = entry.template.image.shape[:2]
        matcher = copy(entry.template)
        x, y, w, h = entry.roi
        matcher.roi_front = [x, y, width, height]
        if margin is not None:
            left, top = max(0, x - margin), max(0, y - margin)
            matcher.roi_back = (left, top, min(1280, x + w + margin) - left,
                                min(720, y + h + margin) - top)
        return matcher

    def leading_skins(self, image, target_kind=None, *, margin=32):
        """仅用于旧流程，按入口种类投票，目标自身不投票。"""
        if image.shape[:2] != (720, 1280):
            return frozenset()
        evidence = {}
        for entry in self.entries:
            if entry.kind == target_kind:
                continue
            matcher = self._matcher(entry, margin=margin)
            if matcher.match(image, threshold=max(0.85, matcher.threshold)):
                evidence.setdefault(entry.skin, set()).add(entry.kind)
        votes = max(map(len, evidence.values()), default=0)
        return frozenset(skin for skin, kinds in evidence.items() if len(kinds) == votes)

    def infer(self, image, target_kind):
        # 固定点击仍只看原位附近；偏移后的强证据可以否决，不能授权固定点击。
        leaders = self.leading_skins(image, target_kind, margin=16)
        if len(leaders) != 1:
            return None
        if self.supplemental and self.leading_skins(image, target_kind) != leaders:
            return None
        skin, = leaders
        button = self.original_button(skin, target_kind)
        return (skin, tuple(button.roi_front)) if button else None

    def original_button(self, skin, target_kind):
        """只取目录初始化时的原始区域，不加载入口图，也不使用补充局部的坐标。"""
        targets = [entry for entry in self.entries
                   if entry.skin == skin and entry.kind == target_kind
                   and entry.template.name not in self.detail_names]
        if len({entry.roi for entry in targets}) != 1 or not self.safe_roi(targets[0].roi):
            return None
        primary = next((e for e in targets if e.template.name == f'{target_kind}_{skin}'), targets[0])
        button = copy(primary.template)
        button.roi_front = list(primary.roi)
        return button
