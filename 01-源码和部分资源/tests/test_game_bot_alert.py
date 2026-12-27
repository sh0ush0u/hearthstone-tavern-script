"""验证重启仅由控制器确认和后续截图触发成功通知。"""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from bot.game_bot import BotAction, PACKAGE
from bot.version import VERSION


class RestartTest(unittest.TestCase):
    def setUp(self):
        log = patch("bot.game_bot._log")
        log.start()
        self.addCleanup(log.stop)
        alerts = patch("bot.notify.send_alert")
        self.alert = alerts.start()
        self.addCleanup(alerts.stop)
        self.bot = BotAction(Mock())
        self.bot._phase_since = 0
        self.ctrl = Mock()
        self.tasker = SimpleNamespace(controller=self.ctrl, stopping=False)
        self.ctx = SimpleNamespace(tasker=self.tasker)
        self.img = np.zeros((720, 1280, 3), np.uint8)

    def test_wait_for_two_known_frames(self):
        self.bot._restart_game(self.ctx, 301)
        self.ctrl.post_stop_app.assert_called_once_with(PACKAGE)
        self.ctrl.post_start_app.assert_called_once_with(PACKAGE)
        self.assertEqual(self.alert.call_args.args[0], "游戏卡住")
        self.assertEqual(self.alert.call_args.kwargs["event"], "stuck")
        self.alert.reset_mock()
        self.bot._tick(self.ctx, "unknown", self.img, 302)
        self.bot._tick(self.ctx, "main_menu", self.img, 305)
        self.alert.assert_not_called()
        self.bot._tick(self.ctx, "main_menu", self.img, 306)
        self.assertEqual(self.alert.call_args.args[0], "卡住重启")
        self.assertIn(VERSION, self.alert.call_args.args[1])
        self.assertEqual(self.alert.call_args.kwargs["event"], "recovery")
        self.assertEqual(self.bot.stats.restarts, 1)

    def test_start_rejected(self):
        self.ctrl.post_start_app.return_value.wait.return_value.succeeded = False
        self.bot._restart_game(self.ctx, 301)
        self.assertEqual(self.alert.call_args.args[0], "重启失败")
        self.assertEqual(self.bot.stats.restarts, 0)
        self.assertIsNone(self.bot._restart_deadline)

    def test_stop_rejected(self):
        self.ctrl.post_stop_app.return_value.wait.return_value.succeeded = False
        self.bot._restart_game(self.ctx, 301)
        self.ctrl.post_start_app.assert_not_called()
        self.assertEqual(self.alert.call_args.args[0], "重启失败")

    def test_no_success_on_timeout(self):
        self.bot._restart_game(self.ctx, 301)
        self.bot._tick(self.ctx, "loading", self.img, 422)
        self.assertEqual(self.alert.call_args.args[0], "重启失败")
        self.assertEqual(self.bot.stats.restarts, 0)

    def test_unknown_loading_flicker_does_not_inhibit_watchdog(self):
        for t, name in enumerate(("unknown", "unknown", "loading", "loading", "unknown")):
            self.bot._tick(self.ctx, name, self.img, 296 + t)
        self.ctrl.post_start_app.assert_called_once_with(PACKAGE)

    def test_stop_cancels_restart(self):
        self.tasker.stopping = True
        self.bot._restart_game(self.ctx, 301)
        self.ctrl.post_stop_app.assert_not_called()


if __name__ == "__main__":
    unittest.main()
