"""金币栏离线回放测试。无需启动 MaaFramework、模拟器或游戏。"""

from pathlib import Path
import sys
import unittest

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from bot.gold import read_gold


def screenshot(name):
    data = (ROOT / "resource" / "image" / f"{name}.png").read_bytes()
    return cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)


class GoldTest(unittest.TestCase):
    def test_existing_screenshots(self):
        for name, value in (("recruit_current", 5), ("trinket_screen", 8),
                            ("recruit_phase", 0), ("combat_phase", 0)):
            with self.subTest(name=name):
                self.assertEqual(read_gold(screenshot(name)), value)

    def test_partial_spend(self):
        # 用样本中的 3 字和暗金币组合出 3/5，验证读取的是当前值。
        img = screenshot("recruit_current")
        spent = screenshot("combat_phase")
        img[659:676, 828:838] = spent[659:676, 844:854]
        img[659:677, 937:977] = spent[659:677, 877:917]
        self.assertEqual(read_gold(img), 3)

    def test_ten_slots(self):
        # 缺少两位数实图。构造 10/10 和图标数量不支持的 20/20。
        spent = screenshot("combat_phase")
        for leading, expected in (("1", 10), ("2", None)):
            with self.subTest(leading=leading):
                img = screenshot("trinket_screen")
                img[659:677, 1037:1077] = img[659:677, 877:917]
                img[659:676, 815:867] = 0
                for x in (818, 844):
                    cv2.putText(img, leading, (x, 673), cv2.FONT_HERSHEY_SIMPLEX,
                                0.5, (250, 250, 250), 2, cv2.LINE_AA)
                img[659:676, 828:844] = spent[659:676, 828:844]
                img[659:676, 852:862] = spent[659:676, 828:838]
                self.assertEqual(read_gold(img), expected)

    def test_one_pixel_offset(self):
        for name, value in (("recruit_current", 5), ("trinket_screen", 8)):
            img = screenshot(name)
            for dx in (-1, 1):
                with self.subTest(name=name, dx=dx):
                    self.assertEqual(read_gold(np.roll(img, dx, axis=1)), value)

    def test_bad_frame(self):
        for img in (None, np.zeros((720, 1280, 3), np.uint8),
                    np.zeros((900, 1600, 3), np.uint8), np.zeros((720, 1280), np.uint8)):
            self.assertIsNone(read_gold(img))
        for name in ("main_menu", "game_end", "screen_shop"):
            with self.subTest(name=name):
                self.assertIsNone(read_gold(screenshot(name)))

    def test_text_or_icons_missing(self):
        for start, end in ((815, 867), (838, 844), (877, 1077), (917, 937)):
            with self.subTest(start=start):
                img = screenshot("recruit_current")
                img[659:678, start:end] = 0
                self.assertIsNone(read_gold(img))

    def test_digit_conflicts_with_icons(self):
        img = screenshot("recruit_current")
        img[659:676, 828:838] = screenshot("combat_phase")[659:676, 828:838]
        self.assertIsNone(read_gold(img))

    def test_upgrade_button_irrelevant(self):
        img = screenshot("recruit_current")
        img[:640] = 0
        self.assertEqual(read_gold(img), 5)


if __name__ == "__main__":
    unittest.main()
