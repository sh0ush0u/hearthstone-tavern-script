"""从 1280×720 截图的金币栏读取可用金币，识别不确定时返回 None。"""

from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np


def _counter(img):
    # 白字在三个通道都较亮，取最小值可压低金色背景。
    return img[659:676, 815:867].min(axis=2)


@lru_cache(maxsize=1)
def _templates():
    """仅缓存数字和斜杠小图，不保留整张截图。"""
    directory = Path(__file__).resolve().parents[1] / "resource" / "image"
    digits = {}
    try:
        for name, pair in (("combat_phase", (0, 3)), ("recruit_current", (5, 5)),
                           ("trinket_screen", (8, 8)), ("recruit_phase", (0, 0))):
            data = (directory / f"{name}.png").read_bytes()
            img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
            if img is None or img.shape != (720, 1280, 3):
                return None
            roi = _counter(img)
            if name == "combat_phase":
                slash = roi[2:15, 23:29]
            for digit, x in zip(pair, (13, 29)):
                digits.setdefault(digit, []).append(roi[2:15, x:x + 10])
    except (OSError, cv2.error):
        return None
    return slash, digits


def _count_icons(img):
    # 十格由左至右依次为亮金（可用）、暗金（已用）、空位。
    # 用中心小块均值减弱边缘光效，留出颜色间隔以排除过渡动画。
    centers = np.arange(887, 1087, 20)
    patches = img[663:674, centers[:, None] + np.arange(-4, 5)]
    b, g, r = patches.mean(axis=(0, 2)).T
    yellow = (r - b > 54) & (g - b > 32)
    lit = yellow & (r > 155) & (g > 110)
    spent = yellow & (r >= 65) & (r <= 110)
    empty = (r - b < 48) & (g - b < 24)
    states = np.select([lit, spent, empty], [2, 1, 0], default=-1)
    if np.any(states < 0) or np.any(np.diff(states) > 0):
        return None
    return int(lit.sum()), int((lit | spent).sum())


def _matches_number(roi, number, digits, peak):
    # 10 格以外的布局无法靠图标完整计数。两位数必须形如“10”。
    ink = roi > peak * 0.65
    cols = np.flatnonzero(ink.sum(axis=0) >= 3)
    if not len(cols):
        return False
    width = cols[-1] - cols[0] + 1
    if number == 10:
        if not 12 <= width <= 20:
            return False
        # 确认十位的窄竖笔画，避免把 20 等上限也读成 10。
        leading = ink[:, cols[0]:cols[-1] - 8]
        if leading.sum(axis=0).max() < 9 or leading[6:11].sum() > 19:
            return False
        roi = roi[:, max(0, cols[-1] - 10):]
        number = 0
    elif not (4 <= width <= 11 and 20 <= ink.sum() <= 105):
        return False

    # 已有截图只含 0、3、5、8。其他数字靠金币计数，拒绝与已知字形冲突的结果。
    scores = {
        n: max(cv2.matchTemplate(roi, tpl, cv2.TM_CCOEFF_NORMED).max() for tpl in variants)
        for n, variants in digits.items()
    }
    best = max(scores, key=scores.get)
    if number in scores:
        return best == number and scores[best] >= 0.82
    return scores[best] < 0.82


def read_gold(img: np.ndarray) -> int | None:
    """校验当前/上限的数字与金币亮暗排列。None 表示未知，不能当作零金币。"""
    if not isinstance(img, np.ndarray) or img.shape != (720, 1280, 3) or img.dtype != np.uint8:
        return None
    counts = _count_icons(img)
    if counts is None:
        return None
    current, total = counts
    roi = _counter(img)
    peak = int(roi.max())
    if peak < 30 or (total and peak < 160):
        return None

    templates = _templates()
    if templates is None:
        return None
    slash, digits = templates
    match = cv2.matchTemplate(roi, slash, cv2.TM_CCOEFF_NORMED)
    _, score, _, (x, _) = cv2.minMaxLoc(match)
    if score < 0.82 or not 17 <= x <= 26:
        return None
    left = roi[:, :x]
    right = roi[:, x + slash.shape[1]:]
    if total == 0:
        # 0/0 的遮罩压暗了字形，右侧金边仍亮，裁掉外缘后再核对零。
        right = right[:, :11]
    if not _matches_number(left, current, digits, peak):
        return None
    if not _matches_number(right, total, digits, peak):
        return None
    return current
