"""只使用临时目录、模拟 Token 和离线的 PushPlus 响应。"""
import io
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QLineEdit

from bot import credentials, notify
from gui import BotGUI


class NotificationGuiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["test", "-platform", "offscreen"])

    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(folder) / "config.json"
        self.enterContext(patch.object(BotGUI, "_cfg_path", return_value=str(self.path)))
        self.enterContext(patch.object(BotGUI, "_setup_tray"))
        self.enterContext(patch.object(BotGUI, "_startup_tasks"))
        self.network = self.enterContext(patch("bot.notify.urllib.request.urlopen"))
        self.addCleanup(notify.set_token, "")
        self.addCleanup(notify.set_events, {})
        with patch.object(QTimer, "singleShot"):
            self.gui = BotGUI()
        self.gui.schedule_timer.stop()
        self.gui.status_timer.stop()
        self.addCleanup(self.gui.deleteLater)

    def test_empty_token_cannot_send(self):
        gui = self.gui
        self.assertEqual(gui.token_input.echoMode(), QLineEdit.EchoMode.Password)
        self.assertEqual({name: box.isChecked() for name, box in gui.notify_checks.items()},
                         notify.DEFAULT_EVENTS)
        gui.btn_test_notify.click()
        self.assertIn("填写", gui.notify_status.text())
        self.network.assert_not_called()
        self.assertFalse(self.path.exists())

    def test_test_button_uses_draft_token_without_saving_or_connecting(self):
        gui = self.gui
        release = threading.Event()
        def send(request, timeout):
            release.wait(2)
            return io.BytesIO(b'{"code":200,"data":"private-detail"}')
        self.network.side_effect = send
        notify.set_token("saved-test-token")
        gui.token_input.setText("draft-test-token")
        gui.btn_test_notify.click()
        gui.btn_test_notify.click()
        self.assertFalse(gui.btn_test_notify.isEnabled())
        release.set()
        deadline = time.monotonic() + 3
        while not gui.btn_test_notify.isEnabled() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.01)
        self.assertTrue(gui.btn_test_notify.isEnabled())
        self.network.assert_called_once()
        self.assertEqual(json.loads(self.network.call_args.args[0].data)["token"], "draft-test-token")
        self.assertEqual(notify.TOKEN, "saved-test-token")
        self.assertIn("已受理", gui.notify_status.text())
        self.assertNotIn("private-detail", gui.notify_status.text())
        self.assertNotIn("draft-test-token", gui.log_text.toPlainText())
        self.assertFalse(self.path.exists())
        self.assertFalse(gui.connected or gui.running)

    @unittest.skipUnless(os.name == "nt", "Windows DPAPI")
    def test_save_reload_and_clear_while_disconnected(self):
        gui = self.gui
        gui.token_input.setText("test-token-only")
        gui.notify_checks["match_end"].setChecked(True)
        gui.notify_checks["hourly"].setChecked(False)
        gui.btn_save_notify.click()
        self.assertTrue(notify.enabled("match_end"))
        self.assertFalse(notify.enabled("hourly"))
        self.assertEqual(credentials.load_token(self.path), "test-token-only")
        self.assertNotIn("test-token-only", self.path.read_text())
        gui.token_input.clear()
        gui.notify_checks["hourly"].setChecked(True)
        gui._load_notification_settings()
        self.assertEqual(gui.token_input.text(), "test-token-only")
        self.assertFalse(gui.notify_checks["hourly"].isChecked())
        gui.token_input.clear()
        gui.btn_save_notify.click()
        self.assertFalse(notify.enabled("match_end"))
        self.assertEqual(credentials.load_token(self.path), "")
        self.assertIn("关闭", gui.notify_status.text())
        self.network.assert_not_called()

    def test_unreadable_token_not_wiped_by_save(self):
        raw = b'{"pushplus_dpapi":"invalid-blob","other":1}'
        self.path.write_bytes(raw)
        self.gui._load_notification_settings()
        self.gui.btn_save_notify.click()
        self.assertEqual(self.path.read_bytes(), raw)
        self.assertFalse(notify.enabled("hourly"))
        self.network.assert_not_called()


if __name__ == "__main__":
    unittest.main()
