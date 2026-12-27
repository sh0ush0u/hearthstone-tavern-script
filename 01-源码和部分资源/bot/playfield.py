"""识别招募区。输入均为标准尺寸 BGR 图，所有检测只处理局部区域。"""
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

from .gold import read_gold
from .screen_regions import TAVERN_UPGRADE, HERO_POWER


def _hsv(img, rect):
    x, y, right, bottom = rect
    return cv2.cvtColor(img[y:bottom, x:right], cv2.COLOR_BGR2HSV)


def _boxes(mask):
    closed = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((4, 4), np.uint8))
    contours, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    return sorted(cv2.boundingRect(c) for c in contours)


@lru_cache(maxsize=1)
def _upgrade_template():
    path = Path(__file__).resolve().parents[1] / "resource/image/tavern_upgrade_btn.png"
    try:
        return cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
    except (OSError, cv2.error):
        return None


def upgrade_score(img):
    tpl = _upgrade_template()
    area = img[62:203, 450:598]
    if tpl is None or any(a < b for a, b in zip(area.shape, tpl.shape)):
        return 0.0
    scores = cv2.matchTemplate(area, tpl, cv2.TM_CCOEFF_NORMED)
    _, best, _, _ = cv2.minMaxLoc(scores)
    return best


def _green_rim(img, center, radius):
    # 按钮内的数字或图案也可能是绿色，只统计两侧边框。
    x, y = center
    area = _hsv(img, (x-radius, y-32, x+radius, y+32))
    green = cv2.inRange(area, (36, 120, 162), (85, 255, 255))
    return max(cv2.countNonZero(green[:, :16]), cv2.countNonZero(green[:, -16:])) >= 65


def shop_minions(img):
    """以酒馆星级标记定位各个货位，用右下角红色生命标记排除法术。"""
    hsv = _hsv(img, (270, 190, 1000, 320))
    badges = cv2.inRange(hsv[:45], (125, 70, 65), (166, 255, 255))
    red = cv2.inRange(hsv, (0, 162, 100), (8, 255, 255))
    slots = []
    for x, y, w, h in _boxes(badges):
        if 13 <= w <= 36 and 15 <= h <= 35:
            center = x + w // 2
            if cv2.countNonZero(red[100:126, center+13:center+40]) >= 22:
                slots.append((270 + center, 260))
    return tuple(slots[:7])


def playable_cards(img):
    """可拖动手牌上沿有一段绿色高亮，避免对空白手牌区做固定拖拽。"""
    top = _hsv(img, (295, 607, 948, 637))
    green = cv2.inRange(top, (37, 120, 168), (83, 255, 255))
    return tuple((295 + x + w // 2, 661) for x, _, w, h in _boxes(green)
                 if 27 <= w <= 102 and h >= 3)


def count_cards(img):
    """统计费用圆标的白色数字与金边，包含当前不能打出的手牌。"""
    top = _hsv(img, (295, 615, 930, 645))
    digits = cv2.inRange(top, (0, 0, 180), (179, 50, 255))
    rim = cv2.inRange(top, (10, 110, 110), (34, 255, 255))
    centers = []
    for x, y, w, h in _boxes(digits):
        if not (4 <= w <= 24 and 10 <= h <= 22 and 4 <= y <= 16):
            continue
        if cv2.countNonZero(rim[:, max(0, x-6):x+w+6]) >= 65:
            if not centers or x - centers[-1] > 23:
                centers.append(x)
    return len(centers)


def board_minions(img):
    """只看己方横排。以生命值和左侧攻击值配对，排除侧栏、商店和英雄。"""
    hsv = _hsv(img, (264, 394, 1000, 456))
    red = cv2.inRange(hsv, (0, 172, 105), (8, 255, 255))
    green = cv2.inRange(hsv, (35, 115, 145), (85, 255, 255))
    white = cv2.inRange(hsv, (0, 0, 180), (179, 45, 255))
    stats = cv2.bitwise_or(white, green)
    result = []
    for x, y, w, h in _boxes(cv2.bitwise_or(red, green)):
        if not (4 <= w <= 38 and 8 <= h <= 37):
            continue
        cx, cy = x + w // 2, y + h // 2
        if cx < 50 or not 11 <= cy <= 50:
            continue
        attack = stats[max(0, cy-14):cy+15, max(0, cx-72):cx-36]
        if cv2.countNonZero(attack) < 22:
            continue
        pos = (264 + cx - 27, 391)
        if not result or pos[0] - result[-1][0] >= 60:
            result.append(pos)
    return tuple(result[:7])


@dataclass(frozen=True)
class Field:
    gold: int | None
    shop: tuple
    hand: tuple
    board: tuple
    upgrade: bool
    power: bool
    hand_count: int = 0

    @classmethod
    def read(cls, img):
        return cls(
            read_gold(img), shop_minions(img), playable_cards(img), board_minions(img),
            _green_rim(img, TAVERN_UPGRADE, 42) and upgrade_score(img) >= 0.70,
            _green_rim(img, HERO_POWER, 58), count_cards(img),
        )
