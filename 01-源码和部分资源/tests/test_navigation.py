"""菜单导航回归测试。仅使用本地 OCR、内存截图和记录点击的假控制器。"""
from pathlib import Path
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np
from maa.resource import Resource
from maa.tasker import Tasker

from bot.game_bot import BotAction
from bot.navigation import locate, startup_page
from bot.phase_detector import PhaseDetector
from bot.quest_reroll import QuestReroll
from bot.screen_regions import reference_image
from tests.test_pipeline import OfflineController

ROOT = Path(__file__).resolve().parents[1]


def sample(name, folder="image"):
    data = (ROOT / "resource" / folder / f"{name}.png").read_bytes()
    return reference_image(cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR))


def journal(size=(1280, 720)):
    raw = (ROOT / "resource/image/journal_window.png").read_bytes()
    window = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
    return cv2.resize(window[40:1392, 75:2485], size, interpolation=cv2.INTER_AREA)


def other_modes():
    # 项目没有“其他模式”页面实图。使用该按钮文字替换大厅标题，
    # 保留易误认的边框、开始按钮及返回按钮。
    img = sample("bg_lobby")
    img[2:34, 417:567] = sample("mode_select")[352:384, 565:715]
    return img


def local_tasker():
    tasker = Tasker()
    tasker.set_log_dir("")
    tasker.set_save_draw(False)
    tasker.set_save_on_error(False)
    return tasker


class MenuTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctrl = OfflineController()
        cls.tasker = local_tasker()
        resource = Resource()
        assert resource.post_bundle(ROOT / "resource").wait().succeeded
        assert cls.ctrl.post_connection().wait().succeeded
        assert cls.tasker.bind(resource, cls.ctrl)

    def recognize(self, kind, param, img):
        job = self.tasker.post_recognition(kind, param, img).wait().get()
        return job.nodes[0].recognition

    def test_real_layouts_and_sizes(self):
        for folder in ("image", "image111"):
            for size in ((1280, 720), (1600, 900)):
                with self.subTest(folder=folder, size=size):
                    img = cv2.resize(sample("mode_select", folder), size)
                    target = locate(img, self.recognize)
                    self.assertEqual(target.page, "mode_select")
                    x, y = target.point
                    self.assertLess(abs(x - 640), 6)
                    self.assertLess(abs(y - (264 if folder == "image" else 270)), 5)
                    lobby = locate(cv2.resize(sample("bg_lobby", folder), size), self.recognize)
                    self.assertEqual(lobby.page, "bg_lobby")
                    self.assertTrue(940 < lobby.point[0] < 990 and 540 < lobby.point[1] < 590)

    def test_shifted_menu_on_startup(self):
        shifted = np.roll(sample("mode_select"), (35, 18), axis=(0, 1))
        self.assertEqual(PhaseDetector().detect(shifted), "unknown")
        self.assertEqual(startup_page(shifted, self.tasker), "mode_select")
        target = locate(shifted, self.recognize)
        self.assertTrue(650 < target.point[0] < 663 and 290 < target.point[1] < 305)

    def test_no_blind_click_for_missing_button_swapped_rows_or_dark_overlay(self):
        menu = sample("mode_select")
        obscured = menu.copy()
        obscured[243:285, 512:761] = 0
        swapped = menu.copy()
        swapped[244:284], swapped[348:388] = menu[348:388], menu[244:284]
        for img in (obscured, swapped, cv2.convertScaleAbs(menu, alpha=0.4),
                    sample("recruit_current"), sample("screen_shop"), sample("screen_stats")):
            self.assertIsNone(locate(img, self.recognize))

    def test_other_modes_requires_both_title_and_back_button(self):
        img = other_modes()
        self.assertEqual(startup_page(img, self.tasker), "other_modes")
        img[625:700, 930:1130] = 0
        self.assertIsNone(locate(img, self.recognize))

    def test_journal_uses_sidebar_and_gold_back_arrow_on_different_resolutions(self):
        detector = PhaseDetector()
        for size in ((1280, 720), (1600, 900), (1920, 1080)):
            img = journal(size)
            # 改掉书页内容和活动标题，保留左栏、金色按钮。
            img[:, size[0] // 4:] = 0
            self.assertEqual(detector.detect(img), "journal")
            target = locate(img, self.recognize)
            self.assertEqual((target.page, target.point), ("journal", (229, 623)))
        self.assertEqual(startup_page(journal(), self.tasker), "journal")
        shifted = np.roll(journal(), (-4, 6), axis=(0, 1))
        self.assertEqual(locate(shifted, self.recognize).point, (235, 619))

    def test_journal_no_click_on_obscured_arrow_or_unrelated_pages(self):
        missing_arrow, missing_sidebar = journal(), journal()
        missing_arrow[588:660, 175:282] = 0
        missing_sidebar[100:404, 162:310] = 0
        for image in (missing_arrow, missing_sidebar, cv2.convertScaleAbs(journal(), alpha=0.8),
                      sample("screen_quest"), sample("screen_quest_hub"), sample("screen_shop"),
                      sample("combat_phase"), sample("recruit_current"), sample("mode_select")):
            self.assertIsNone(locate(image, self.recognize, "journal"))
        self.assertIsNone(locate(journal(), Mock(return_value=None), "journal"))

    def test_journal_rechecks_fresh_frame_and_limits_returns(self):
        ctrl, img = Mock(), journal((1600, 900))
        ctx = SimpleNamespace(tasker=SimpleNamespace(controller=ctrl, stopping=False),
                              run_recognition_direct=self.recognize)
        shot = ctrl.post_screencap.return_value.wait.return_value
        shot.succeeded = False
        shot.get.return_value = img
        bot = BotAction()
        with patch("bot.game_bot._log"):
            bot._navigate(ctx, "journal", img, None, 1)
            shot.get.assert_not_called()
            shot.succeeded = True
            shot.get.return_value = cv2.resize(sample("mode_select"), (1600, 900))
            bot._navigate(ctx, "journal", img, None, 4)
            shot.get.return_value = np.roll(img, 9, axis=1)
            bot._navigate(ctx, "journal", img, None, 7)
            ctrl.post_click.assert_not_called()
            shot.get.return_value = img
            for t in (10, 14, 18):
                bot._navigate(ctx, "journal", img, None, t)
            self.assertEqual([c.args for c in ctrl.post_click.call_args_list], [(286, 779)] * 2)
            self.assertEqual(bot._back_attempts, 0)
            bot._enter_phase("mode_select", 22, sample("mode_select"))
            self.assertEqual(bot._journal_returns, 0)

    def test_journal_after_restart_only_clicks_after_confirmed_frames(self):
        ctrl, img = Mock(), journal()
        ctx = SimpleNamespace(tasker=SimpleNamespace(controller=ctrl, stopping=False),
                              run_recognition_direct=self.recognize)
        ctrl.post_screencap.return_value.wait.return_value.get.return_value = img
        bot = BotAction()
        bot._restart_deadline = 100
        with patch("bot.game_bot._log"), patch("bot.notify.send_alert"):
            bot._tick(ctx, "journal", img, 1)
            bot._tick(ctx, "journal", img, 2)
            self.assertIsNone(bot._restart_deadline)
            ctrl.post_click.assert_not_called()
            bot._tick(ctx, "journal", img, 3)
            ctrl.post_click.assert_called_once_with(229, 623)

    def test_journal_during_quest_check_does_not_reroll_or_click_twice(self):
        ctrl = Mock()
        ctrl.post_screencap.return_value.wait.return_value.get.return_value = journal((1600, 900))
        reroll = QuestReroll()
        self.assertFalse(reroll.do_reroll(ctrl, context=SimpleNamespace(tasker=self.tasker)))
        ctrl.post_click.assert_not_called()
        self.assertFalse(reroll.do_reroll(ctrl, tasker=self.tasker))
        ctrl.post_click.assert_called_once_with(286, 779)

    def test_cancel_stale_or_moved_click(self):
        original = sample("mode_select")
        controller = Mock()
        context = SimpleNamespace(tasker=SimpleNamespace(controller=controller, stopping=False),
                                  run_recognition_direct=self.recognize)
        for new_image in (None, sample("bg_lobby"), np.roll(original, 29, axis=0)):
            controller.post_screencap.return_value.wait.return_value.get.return_value = new_image
            with patch("bot.game_bot._log"):
                BotAction()._navigate(context, "mode_select", original, None, 1)
        controller.post_click.assert_not_called()

    def test_low_score_or_duplicate_label_not_clicked(self):
        def item(text, y, score):
            return SimpleNamespace(text=text, box=(595, y, 87, 18), score=score)
        for candidates in ([item("酒馆战棋", 254, 0.6)],
                           [item("酒馆战棋", 254, 1), item("酒馆战棋", 359, 1)]):
            rows = candidates + [item("传统对战", 202, 1), item("竞技模式", 305, 1)]
            result = SimpleNamespace(hit=True, filtered_results=rows)
            self.assertIsNone(locate(sample("mode_select"), Mock(return_value=result), "mode_select"))


class NavigationPipelineTest(unittest.TestCase):
    def test_other_modes_return_menu_then_confirm_lobby(self):
        back = self.run_navigation(other_modes())
        self.assertTrue(1000 < back[0] < 1090 and 640 < back[1] < 690, back)

    def test_journal_return_menu_then_confirm_lobby(self):
        self.assertEqual(self.run_navigation(journal()), (229, 623))

    def run_navigation(self, initial):
        class MenuController(OfflineController):
            def click(self, x, y):
                super().click(x, y)
                if len(self.moves) == 1:
                    self.image = sample("mode_select")
                elif len(self.moves) == 2:
                    self.image = sample("bg_lobby")
                return True

        ctrl = MenuController()
        ctrl.image = initial
        tasker = local_tasker()
        resource = Resource()
        self.assertTrue(resource.post_bundle(ROOT / "resource").wait().succeeded)
        self.assertTrue(ctrl.post_connection().wait().succeeded)
        detector = PhaseDetector()
        action = BotAction(detector=detector)
        self.assertTrue(resource.register_custom_recognition("PhaseDetector", detector))
        self.assertTrue(resource.register_custom_action("BotAction", action))
        self.assertTrue(tasker.bind(resource, ctrl))
        with patch("bot.game_bot._log") as log, patch("bot.notify.send_alert"):
            job = tasker.post_task("MainLoop")
            try:
                until = time.monotonic() + 16
                while not job.done and time.monotonic() < until and len(ctrl.moves) < 3:
                    time.sleep(0.1)
            finally:
                tasker.post_stop().wait()
        self.assertEqual(len(ctrl.moves), 3, log.call_args_list)
        back, mode, start = ctrl.moves
        self.assertTrue(615 < mode[0] < 665 and 250 < mode[1] < 280, ctrl.moves)
        self.assertTrue(920 < start[0] < 1000 and 515 < start[1] < 600, ctrl.moves)
        self.assertEqual(action.stats.errors, 0)
        return back


if __name__ == "__main__":
    unittest.main()
