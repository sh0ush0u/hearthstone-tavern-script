"""任务导航。按画面特征和按钮图标定位，无法确认时不提供点击坐标。"""

from functools import lru_cache
from pathlib import Path

import cv2

from .phase_detector import PhaseDetector
from .screen_regions import read_reference


# 任务页和个人概况共用外框，要同时检查侧栏选中项和正文标题。
_QUEST_SCREENS = (
    ("quest", "screen_quest.png", (
        ((188, 204, 276, 288), 0.80), ((432, 136, 752, 172), 0.75))),
    ("quest_hub", "screen_quest_hub.png", (
        ((188, 448, 280, 540), 0.80), ((372, 244, 644, 288), 0.72))),
    ("stats", "screen_stats.png", (
        ((500, 4, 740, 56), 0.75), ((976, 636, 1096, 692), 0.80))),
    ("shop", "screen_shop.png", (
        ((192, 68, 288, 444), 0.72), ((992, 604, 1084, 668), 0.80))),
    ("collection", "screen_collection.png", (
        ((160, 632, 556, 684), 0.75), ((1004, 644, 1112, 692), 0.80))),
)

BACK_BUTTONS = {
    "quest": (50, 50),
    "quest_hub": (50, 50),
    "stats": (1037, 663),
    "bg_lobby": (1044, 671),
    "shop": (1040, 636),
    "collection": (1060, 666),
}


@lru_cache(maxsize=1)
def _detector():
    return PhaseDetector(extra_screens=_QUEST_SCREENS)


def identify_screen(img):
    return _detector().match(img)


def get_back_button(img):
    name, _ = identify_screen(img)
    return BACK_BUTTONS.get(name)


@lru_cache(maxsize=4)
def _icon(filename, x, y, radius):
    path = Path(__file__).resolve().parents[1] / "resource" / filename
    image = read_reference(path)
    if image is None:
        return None
    image = cv2.resize(image, (1280, 720), interpolation=cv2.INTER_AREA)
    return image[y-radius:y+radius, x-radius:x+radius].copy()


def _find_icon(img, template, x, y, *, min_brightness=0.75):
    if template is None:
        return None
    h, w = template.shape[:2]
    left, top = x - w // 2 - 8, y - h // 2 - 8
    area = img[top:top+h+16, left:left+w+16]
    scores = cv2.matchTemplate(area, template, cv2.TM_CCOEFF_NORMED)
    _, score, _, (dx, dy) = cv2.minMaxLoc(scores)
    if score < 0.80:
        return None
    matched = area[dy:dy+h, dx:dx+w]
    if matched.mean() < min_brightness * template.mean():
        return None
    return (left + dx + w // 2, top + dy + h // 2)


def find_journal_back(img):
    """仅在 1280×720 参考画面的左下查找金色弯箭头，避开书页中的直箭头。"""
    x, y = 229, 623
    return _find_icon(img, _icon("image/journal_window.png", x, y, 24), x, y,
                      min_brightness=0.85)


def find_journal(img):
    """两套菜单的日志图标位置不同，必须看到对应图标才点击。"""
    for filename, x, y in (("image/mode_select.png", 640, 608),
                           ("image111/mode_select.png", 342, 630)):
        location = _find_icon(img, _icon(filename, x, y, 34), x, y)
        if location:
            return location
    return None


def find_refresh_arrow(img, column):
    """只查找每日任务一行的刷新箭头，排除右侧活动和下方周任务。"""
    template = _icon("image/screen_quest.png", 478, 186, 14)
    return _find_icon(img, template, (478, 649, 821)[column], 186)
