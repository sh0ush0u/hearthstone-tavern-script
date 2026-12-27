"""通知与旧配置迁移。只读写临时模拟凭据，没有联网请求。"""
import io
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from bot import credentials, notify


class NotifyTest(unittest.TestCase):
    def setUp(self):
        self.thread = self.enterContext(patch("bot.notify.threading.Thread"))
        self.url = self.enterContext(patch("bot.notify.urllib.request.urlopen"))
        notify.set_events({})
        self.addCleanup(notify.set_events, {})
        notify.set_token("fake-for-test")
        notify._last_sent.clear()
        self.addCleanup(notify.set_token, "")
        self.addCleanup(notify._last_sent.clear)

    def test_empty_token(self):
        notify.set_token("")
        self.assertFalse(notify.enabled("emulator"))
        self.assertFalse(notify.send_alert("测试", "内容"))
        self.thread.assert_not_called()
        self.assertFalse(notify._last_sent)

    def test_debounce_https_and_expiry(self):
        self.url.return_value = io.BytesIO(b'{"code":200}')
        self.assertTrue(notify.send_alert("标题", "初次"))
        self.url.assert_not_called()
        self.thread.return_value.start.assert_called_once()
        self.thread.call_args.kwargs["target"]()
        self.assertEqual(self.url.call_args.args[0].full_url, "https://www.pushplus.plus/send")
        self.assertGreater(self.url.call_args.kwargs["timeout"], 0)
        self.assertFalse(notify.send_alert("标题", "重复"))
        self.thread.assert_called_once()
        notify._last_sent["标题"] = time.time() - 1900
        self.assertTrue(notify.send_alert("标题", "新内容"))
        self.assertEqual(self.thread.call_count, 2)

    def test_retry_after_failure(self):
        self.url.side_effect = OSError("fake-for-test")
        with patch("builtins.print") as output:
            self.assertTrue(notify.send_alert("掉线", "测试"))
            self.thread.call_args.kwargs["target"]()
            self.assertNotIn("fake-for-test", str(output.call_args_list))
        self.assertFalse(notify._last_sent)
        self.assertTrue(notify.send_alert("掉线", "重试"))

    def test_event_switches(self):
        for key in ("offline", "stuck", "emulator", "recovery", "scheduled_end", "hourly"):
            self.assertTrue(notify.enabled(key))
        for key in ("match_end", "daily", "unknown"):
            self.assertFalse(notify.enabled(key))
            self.assertFalse(notify.send_alert("统计", "测试", event=key, throttle=False))
        notify.set_events({"emulator": False, "match_end": True, "unknown": True})
        self.assertTrue(notify.enabled("offline"))
        self.assertFalse(notify.enabled("emulator"))
        self.assertFalse(notify.enabled("unknown"))
        self.assertFalse(notify.send_alert("模拟器", "测试", event="emulator"))
        self.thread.assert_not_called()
        self.assertTrue(notify.send_alert("结算", "测试", event="match_end", throttle=False))
        self.assertFalse(notify._last_sent)

    def test_unthrottled_does_not_read_or_release_other_reservations(self):
        self.assertTrue(notify.send_alert("标题", "一次"))
        for _ in range(2):
            self.assertTrue(notify.send_alert("标题", "独立", event="hourly", throttle=False))
        self.url.return_value = io.BytesIO(b'{"code":400, "msg":"private-detail"}')
        with patch("builtins.print") as output:
            self.thread.call_args.kwargs["target"]()
            self.assertNotIn("private-detail", str(output.call_args_list))
        self.assertFalse(notify.send_alert("标题", "重复"))

    def test_token_change_isolates_failed_request_even_at_same_time(self):
        with patch("bot.notify.time.time", return_value=5000):
            self.assertTrue(notify.send_alert("掉线", "旧令牌"))
            old_post = self.thread.call_args.kwargs["target"]
            notify.set_token(" fake-for-test ")
            self.assertFalse(notify.send_alert("掉线", "保存相同令牌"))
            notify.set_token("new-for-test")
            self.assertTrue(notify.send_alert("掉线", "新令牌"))
            self.url.side_effect = OSError()
            old_post()
            self.assertFalse(notify.send_alert("掉线", "新令牌重复"))

    def test_test_message_uses_input_and_preserves_settings(self):
        self.assertTrue(notify.send_alert("测试", "占用限频"))
        previous = notify._last_sent.copy()
        notify.set_events({"offline": False})
        self.url.return_value = io.BytesIO(b'{"code":200,"data":"private-detail"}')
        callback = Mock()
        self.assertIsNone(notify.send_test(" unsaved-for-test ", callback))
        callback.assert_not_called()
        self.thread.call_args.kwargs["target"]()
        callback.assert_called_once()
        ok, message = callback.call_args.args
        self.assertTrue(ok)
        self.assertIn("已受理", message)
        self.assertIn("微信", message)
        self.assertNotIn("private-detail", message)
        self.assertNotIn("unsaved-for-test", message)
        self.assertEqual(json.loads(self.url.call_args.args[0].data)["token"], "unsaved-for-test")
        self.assertEqual(notify.TOKEN, "fake-for-test")
        self.assertFalse(notify.enabled("offline"))
        self.assertEqual(notify._last_sent, previous)

    def test_test_message_failures_use_safe_local_text(self):
        callback = Mock()
        notify.send_test("  ", callback)
        self.thread.assert_not_called()
        self.assertFalse(callback.call_args.args[0])
        self.url.side_effect = [TimeoutError("private"), OSError("private"), io.BytesIO(b"private"),
                                io.BytesIO(b'{"code":400,"msg":"private"}')]
        for _ in range(4):
            callback.reset_mock()
            notify.send_test("private", callback)
            self.thread.call_args.kwargs["target"]()
            callback.assert_called_once()
            ok, message = callback.call_args.args
            self.assertFalse(ok)
            self.assertTrue(message)
            self.assertNotIn("private", message)
        self.assertFalse(notify._last_sent)

    def test_thread_start_failure_releases_title_and_finishes_test(self):
        self.thread.return_value.start.side_effect = RuntimeError("private")
        with patch("builtins.print") as output:
            self.assertFalse(notify.send_alert("标题", "测试"))
            self.assertNotIn("private", str(output.call_args_list))
        self.assertFalse(notify._last_sent)
        callback = Mock()
        notify.send_test("fake", callback)
        callback.assert_called_once()
        self.assertFalse(callback.call_args.args[0])

    @unittest.skipUnless(os.name == "nt", "Windows DPAPI")
    def test_migrate_save_and_clear(self):
        with tempfile.TemporaryDirectory() as work:
            p = Path(work) / "config.json"
            p.write_text('{"pushplus_token":"test-only-secret","other":1}', encoding="utf-8")
            credentials.save_token(p, credentials.load_token(p))
            self.assertEqual(credentials.load_token(p), "test-only-secret")
            self.assertNotIn("test-only-secret", p.read_text(encoding="utf-8"))
            credentials.save_token(p, "")
            self.assertEqual(json.loads(p.read_bytes()), {"other": 1})
            self.assertEqual(credentials.load_token(p), "")

    def test_bad_json_not_overwritten(self):
        with tempfile.TemporaryDirectory() as work:
            p = Path(work) / "config.json"
            p.write_bytes(b"{")
            with self.assertRaises(ValueError):
                credentials.save_token(p, "")
            self.assertEqual(p.read_bytes(), b"{")


if __name__ == "__main__":
    unittest.main()
