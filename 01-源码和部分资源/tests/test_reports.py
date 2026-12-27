"""只使用模拟时钟和内存中的对局状态，不连接设备和外网。"""
from datetime import datetime, timedelta
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

from bot.game_bot import BotAction
from bot.reports import RunReports


class ClockReportsTest(unittest.TestCase):
    def setUp(self):
        self.send = self.enterContext(patch("bot.notify.send_alert"))
        self.clock = self.enterContext(patch("bot.reports.time")).monotonic
        self.wall = self.enterContext(patch("bot.reports.datetime")).now
        self.clock.return_value = 10
        self.wall.return_value = datetime(2026, 12, 26, 13)
        self.reports = RunReports()

    def advance(self, seconds):
        self.clock.return_value += seconds
        self.wall.return_value += timedelta(seconds=seconds)

    def test_hourly_summary_and_no_catchup_burst(self):
        self.reports.start()
        self.reports.stats.purchases = 13
        self.reports.stats.emulator_restarts = 2
        self.advance(3599)
        self.reports.tick("运行中")
        self.send.assert_not_called()
        self.advance(1)
        self.reports.tick("正在恢复连接")
        self.reports.tick("运行中")
        self.send.assert_called_once()
        title, body = self.send.call_args.args
        self.assertIn("每小时", title)
        self.assertEqual(self.send.call_args.kwargs, {"event": "hourly", "throttle": False})
        for item in ("正在恢复连接", "1 小时", "购买随从 13 次", "模拟器重启 2 次"):
            self.assertIn(item, body)
        self.advance(3 * 3600)
        self.reports.tick("运行中")
        self.reports.tick("运行中")
        self.assertEqual(self.send.call_count, 2)
        self.assertIn("4 小时", self.send.call_args.args[1])

    def test_only_send_schedule_end_after_confirmed_stop(self):
        self.reports.start()
        self.advance(90)
        self.reports.finish(False)
        self.advance(4000)
        self.reports.tick("已停止")
        self.send.assert_not_called()
        self.reports.start()
        self.reports.stats.completed = 3
        self.advance(100)
        self.reports.finish(True)
        self.reports.finish(True)
        self.send.assert_called_once()
        self.assertEqual(self.send.call_args.kwargs["event"], "scheduled_end")
        self.assertIn("完成对局 3 局", self.send.call_args.args[1])
        self.assertIn("1 分 40 秒", self.send.call_args.args[1])

    def test_midnight_combines_runs_excludes_idle_and_splits_active_totals(self):
        self.wall.return_value = datetime(2026, 12, 26, 23, 45)
        self.reports.start()
        self.reports.stats.completed = 1
        self.advance(300)
        self.reports.finish(False)
        self.advance(300)
        self.reports.start()
        self.reports.stats.completed = 2
        self.advance(300)
        self.reports.tick("运行中")
        self.reports.tick("运行中")
        self.send.assert_called_once()
        self.assertEqual(self.send.call_args.kwargs["event"], "daily")
        body = self.send.call_args.args[1]
        for label in ("2026-12-26", "10 分", "完成对局 3 局"):
            self.assertIn(label, body)
        self.reports.stats.completed += 2
        self.advance(60)
        self.reports.finish(False)
        self.advance(86400)
        self.reports.tick("已停止")
        self.assertEqual(self.send.call_count, 2)
        body = self.send.call_args.args[1]
        self.assertIn("完成对局 2 局", body)
        self.assertIn("1 分 0 秒", body)
        self.advance(86400)
        self.reports.tick("已停止")
        self.assertEqual(self.send.call_count, 2)


class MatchNotificationTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("bot.game_bot._log"))
        self.send = self.enterContext(patch("bot.notify.send_alert"))
        self.img = np.zeros((720, 1280, 3), dtype=np.uint8)
        self.ctx = SimpleNamespace(tasker=Mock(stopping=False))

    def test_reconnect_on_same_settlement_does_not_notify_twice(self):
        one = BotAction(Mock())
        one.turn_number = 6
        one._enter_phase("game_end", 1, self.img)
        two = BotAction(Mock())
        two.stats = one.stats
        two._enter_phase("game_end", 2, self.img)
        self.send.assert_called_once()
        self.assertIn("6 个招募回合", self.send.call_args.args[1])
        self.assertEqual(self.send.call_args.kwargs, {"event": "match_end", "throttle": False})
        two._enter_phase("combat", 3, self.img)
        two._enter_phase("game_end", 4, self.img)
        self.assertEqual(self.send.call_count, 2)
        self.assertEqual(two.stats.completed, 2)

    def test_recovery_needs_two_matching_frames_and_only_sends_once(self):
        act = BotAction(Mock())
        act.recovery_notice = "模拟器已重新开机"
        act._phase_since = 0
        for num, phase in enumerate(("unknown", "combat", "unknown", "combat")):
            act._tick(self.ctx, phase, self.img, num)
        self.send.assert_not_called()
        act._tick(self.ctx, "combat", self.img, 5)
        act._tick(self.ctx, "combat", self.img, 6)
        self.send.assert_called_once()
        self.assertEqual(self.send.call_args.kwargs["event"], "recovery")
        self.assertIn("模拟器已重新开机", self.send.call_args.args[1])

    def test_temporary_disconnect_is_not_a_new_match_or_reboot(self):
        act = BotAction(Mock())
        act._phase_since = 0
        for i in range(4):
            act._record_connection(None)
        self.send.assert_called_once()
        self.assertEqual(self.send.call_args.kwargs["event"], "offline")
        act._record_connection(self.img)
        act._tick(self.ctx, "combat", self.img, 1)
        act._tick(self.ctx, "combat", self.img, 2)
        self.assertEqual(self.send.call_count, 2)
        self.assertEqual(act.stats.emulator_restarts, 0)
        self.assertEqual(act.stats.completed, 0)


if __name__ == "__main__":
    unittest.main()
