"""只根据本地截图判断游戏阶段。识别不明确时返回 unknown。"""

from pathlib import Path

import cv2
import numpy as np
from maa.custom_recognition import CustomRecognition

from .screen_regions import read_reference


_IMAGE_DIR = Path(__file__).resolve().parents[1] / "resource" / "image"
_SCALE = 4
_SIZE = (1280 // _SCALE, 720 // _SCALE)
_MARGIN = 3  # 缩小后允许偏移 3 像素，约等于原图的 12 像素

# 每个阶段同时核对两个独立区域，坐标为 1280×720 下的 (左, 上, 右, 下)。
# 避开会随对局改变的英雄、等级、分数、随从和计时数字。
# 结算只看左右旗帜和外框，选英雄只看标题和确认按钮。
_PHASES = (
    ("game_end", "game_end.png", (
        ((416, 176, 548, 488), 0.62), ((744, 176, 872, 488), 0.62))),
    ("hero_select", "hero_select.png", (
        ((540, 72, 752, 112), 0.70), ((588, 532, 700, 600), 0.60))),
    # 招募时检查刷新和冻结按钮，以及右侧计时器外框。满级时无需升级按钮。
    ("recruit", "recruit_current.png", (
        ((704, 76, 860, 192), 0.60), ((1048, 120, 1104, 540), 0.75))),
    ("combat", "combat_phase.png", (
        ((988, 312, 1080, 352), 0.78), ((1000, 168, 1096, 472), 0.70))),
    # 这个样本是选完英雄后的暗色过渡画面，尚未开放商店。
    ("loading", "recruit_phase.png", (
        ((144, 104, 240, 620), 0.75), ((572, 64, 712, 196), 0.60))),
    ("bg_lobby", "bg_lobby.png", (
        ((856, 488, 1064, 648), 0.68), ((348, 0, 644, 44), 0.55))),
    ("mode_select", "mode_select.png", (
        ((508, 232, 764, 292), 0.70), ((516, 292, 760, 388), 0.65))),
    # 旅途日志只核对侧栏和左下金色弯箭头，活动名称、进度与书页内容会变化。
    ("journal", "journal_window.png", (
        ((176, 192, 292, 384), 0.80), ((184, 596, 272, 648), 0.82))),
    ("main_menu", "main_menu.png", (
        ((432, 0, 840, 216), 0.70), ((520, 552, 760, 612), 0.55))),
)


def _small(img):
    return cv2.resize(img, _SIZE, interpolation=cv2.INTER_AREA)


def _load_templates(screens):
    """初始化时只解码一次，保留各特征区域的小图。"""
    templates = []
    for phase, name, regions in screens:
        path = _IMAGE_DIR / name
        img = read_reference(path)
        if img is None:
            print(f"[检测] 无法读取模板 {name}，跳过 {phase}")
            continue

        thumb = _small(img)
        patches = []
        for rect, threshold in regions:
            x, y, right, bottom = (v // _SCALE for v in rect)
            patch = thumb[y:bottom, x:right].copy()
            patches.append((x, y, patch, threshold, float(patch.mean())))
        templates.append((phase, patches))
    return templates


def _match_score(img, x, y, patch, threshold, brightness):
    h, w = patch.shape[:2]
    region = img[max(0, y - _MARGIN):y + h + _MARGIN,
                 max(0, x - _MARGIN):x + w + _MARGIN]
    scores = cv2.matchTemplate(region, patch, cv2.TM_CCOEFF_NORMED)
    _, score, _, (dx, dy) = cv2.minMaxLoc(scores)
    if score < threshold:
        return 0.0

    # 归一化相关系数对整体变暗不敏感。遮罩下若仍能看到按钮，不应继续点击。
    matched = region[dy:dy + h, dx:dx + w]
    return score if float(matched.mean()) >= 0.65 * brightness else 0.0


class PhaseDetector(CustomRecognition):
    """MaaFramework 识别回调和动作执行前的复查共用同一套判断。"""

    def __init__(self, extra_screens=()):
        super().__init__()
        self._templates = _load_templates(extra_screens + _PHASES)
        self.last_image = None

    def detect(self, img) -> str:
        """只分析传入的 BGR 截图，不截屏、不点击，也不覆盖回调保存的原图。"""
        return self.match(img)[0]

    def match(self, img):
        """返回阶段和通过门槛的各个特征中最低的匹配分。"""
        if (not isinstance(img, np.ndarray) or img.ndim != 3 or img.shape[2] != 3
                or img.dtype != np.uint8 or not img.size):
            return "unknown", 0.0
        h, w = img.shape[:2]
        if w < _SIZE[0] or h < _SIZE[1] or abs(w / h - 16 / 9) > 0.05:
            return "unknown", 0.0

        thumb = _small(img)
        for phase, patches in self._templates:
            confidence = 1.0
            for patch in patches:
                score = _match_score(thumb, *patch)
                if not score:
                    break
                confidence = min(confidence, score)
            else:
                return phase, confidence
        return "unknown", 0.0

    def analyze(self, context, argv):
        self.last_image = argv.image
        phase = self.detect(self.last_image)
        shape = getattr(self.last_image, "shape", ())
        h, w = shape[:2] if len(shape) >= 2 else (0, 0)
        return CustomRecognition.AnalyzeResult(
            box=(w // 2, h // 2, 1, 1),
            detail={"phase": phase},
        )
