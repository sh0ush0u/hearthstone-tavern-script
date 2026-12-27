"""用仓库样图离线复核阶段识别。无需连接模拟器。"""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from bot.phase_detector import PhaseDetector


def _image(name):
    path = ROOT / "resource" / "image" / f"{name}.png"
    img = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
    assert img is not None, path
    return img


def test_phase_samples():
    detector = PhaseDetector()
    expected = {
        "main_menu": "main_menu",
        "mode_select": "mode_select",
        "bg_lobby": "bg_lobby",
        "hero_select": "hero_select",
        "hero_select_current": "hero_select",
        "recruit_phase": "loading",
        "recruit_current": "recruit",
        "combat_phase": "combat",
        "trinket_screen": "combat",  # 样图为实际战斗，没有饰品弹窗
        "game_end": "game_end",
        "screen_shop": "unknown",
        "screen_stats": "unknown",
        "screen_quest": "unknown",
        "screen_quest_hub": "unknown",
        "screen_current": "unknown",
        "screen_collection": "unknown",
    }
    for name, phase in expected.items():
        img = _image(name)
        for size in ((1280, 720), (1600, 900)):
            actual = detector.detect(cv2.resize(img, size))
            assert actual == phase, (name, size, phase, actual)


def test_game_end_ignores_portrait_score_and_background():
    detector = PhaseDetector()
    # 保留结算两侧的旗帜，更换背景、英雄和分数，并模拟位置轻微变化。
    end = _image("game_end")
    changed = _image("combat_phase")
    changed[136:568, 400:888] = end[136:568, 400:888]
    changed[156:568, 552:740] = 0
    changed = np.roll(changed, (8, -4), axis=(0, 1))
    assert detector.detect(changed) == "game_end"


def test_recruit_requires_visible_shop_controls():
    detector = PhaseDetector()
    img = _image("recruit_current")
    img[64:192, 480:572] = 0  # 没有升级按钮仍可能在招募
    assert detector.detect(img) == "recruit"
    img[64:200, 700:864] = 0  # 仅凭右侧边框不允许买牌
    assert detector.detect(img) == "unknown"


def test_invalid_or_obscured_frames_do_not_trigger_actions():
    detector = PhaseDetector()
    black = np.zeros((720, 1280, 3), dtype=np.uint8)
    for img in (None, black, black[:0], black[:, :, 0], np.rot90(black),
                cv2.convertScaleAbs(_image("recruit_current"), alpha=0.4),
                cv2.convertScaleAbs(_image("bg_lobby"), alpha=0.4)):
        assert detector.detect(img) == "unknown"


def test_callback_reuses_frame_and_cached_templates():
    detector = PhaseDetector()
    img = _image("hero_select_current")
    second = _image("recruit_current")
    with patch("bot.phase_detector.cv2.imdecode", side_effect=AssertionError("重复解码")):
        result = detector.analyze(None, SimpleNamespace(image=img))
        assert result.detail == {"phase": "hero_select"}
        assert result.box == (640, 360, 1, 1)
        assert detector.detect(second) == "recruit"
        assert detector.last_image is img
        result = detector.analyze(None, SimpleNamespace(image=None))
        assert result.detail == {"phase": "unknown"}
        assert detector.last_image is None


def load_tests(loader, tests, pattern):
    import unittest
    return unittest.TestSuite(unittest.FunctionTestCase(fn) for name, fn in globals().items()
                              if name.startswith("test_") and callable(fn))


if __name__ == "__main__":
    unittest.main()
