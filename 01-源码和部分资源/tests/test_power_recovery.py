"""GUI 离线开机、意外关机、停止与重连。电源指令和真实 ADB 均被隔离。"""
from datetime import datetime
import json
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QSystemTrayIcon

from bot import device_session, mumu
from gui import BotGUI, GAME_PACKAGE
from tests.test_pipeline import OfflineController


ADDRESS = "127.0.0.1:16384"
real_status = mumu.status


class ConnectionTests(unittest.TestCase):
    def setUp(self):
        self.cancel = threading.Event()
        self.cancel.wait = Mock(return_value=False)
        self.search = self.enterContext(patch("maa.toolkit.Toolkit.find_adb_devices"))
        self.controller = self.enterContext(patch("maa.controller.AdbController"))
        self.ready = self.enterContext(patch.object(mumu, "ensure_ready"))

    def test_wait_for_adb_then_require_successful_new_frame(self):
        device = Mock(address=ADDRESS)
        self.search.side_effect = [[], [device], [device]]
        failed = Mock(done=True, succeeded=False)
        success = Mock(done=True, succeeded=True)
        self.controller.return_value.post_screencap.side_effect = [failed, success]
        ctrl, address = device_session._open_controller("16384", self.cancel, self.ready)
        self.assertEqual(address, ADDRESS)
        self.assertIs(ctrl, self.controller.return_value)
        self.assertEqual(self.search.call_count, 3)
        failed.get.assert_not_called()
        success.get.assert_called_once()

    def test_check_power_again_if_adb_slow(self):
        now = [0]
        self.cancel.wait.side_effect = lambda seconds: now.__setitem__(0, now[0] + seconds)
        self.search.side_effect = [[]] * 6 + [[Mock(address=ADDRESS)]]
        with patch("bot.device_session.time.monotonic", lambda: now[0]):
            device_session._open_controller("16384", self.cancel, self.ready)
        self.ready.assert_called_once()

    def test_wrong_port_and_remote_device_rejected(self):
        with self.assertRaises(ValueError):
            device_session.connect("16416", ".", self.cancel, Mock(), power=True)
        self.ready.assert_not_called()
        self.search.return_value = [Mock(address="192.0.2.1:16384")]
        with self.assertRaises(ValueError):
            device_session._open_controller("16384", self.cancel, self.ready)
        self.controller.assert_not_called()

    def test_no_second_controller_if_old_task_cannot_stop(self):
        old = Mock()
        old.post_stop.return_value = Mock(done=True, succeeded=False)
        with self.assertRaisesRegex(RuntimeError, "停止原任务"):
            device_session.connect("16384", ".", self.cancel, Mock(), power=True, old_tasker=old)
        self.search.assert_not_called()
        old.post_stop.assert_called_once()

    def test_pending_screenshot_timeout_and_cancel(self):
        job = Mock(done=False)
        with self.assertRaises(TimeoutError):
            device_session.wait_job(job, self.cancel, "截图", timeout=0)
        self.cancel.wait.return_value = True
        with self.assertRaises(InterruptedError):
            device_session.wait_job(job, self.cancel, "截图")
        job.get.assert_not_called()


class PowerGuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["test", "-platform", "offscreen"])

    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(BotGUI, "_cfg_path", return_value=folder + "/test.json"))
        for method in ("_setup_tray", "_startup_tasks", "_maa_init", "_save_port",
                       "_save_notification_settings", "_load_notification_settings"):
            self.enterContext(patch.object(BotGUI, method))
        self.enterContext(patch("bot.game_bot.record_log"))
        self.enterContext(patch("bot.game_bot._log"))
        self.alert = self.enterContext(patch("bot.notify.send_alert"))
        self.enterContext(patch.object(mumu, "available", return_value=True))
        self.command = self.enterContext(patch.object(mumu, "_command", side_effect=AssertionError))
        self.status = self.enterContext(patch.object(mumu, "status", return_value="ready"))
        self.open = self.enterContext(patch.object(device_session, "_open_controller"))
        self.saved_stdout = sys.stdout
        with patch.object(QTimer, "singleShot"), patch.object(QSystemTrayIcon, "show"):
            self.gui = BotGUI()
        self.gui.schedule_timer.stop()
        self.gui.status_timer.stop()

    def until(self, condition, timeout=6):
        end = time.monotonic() + timeout
        while not condition() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(.01)
        self.assertTrue(condition(), self.gui.log_text.toPlainText())

    def tearDown(self):
        gui = self.gui
        try:
            if gui.running or gui._connecting:
                gui._stop()
            self.until(lambda: not (gui._connecting or gui._stopping))
        finally:
            sys.stdout = self.saved_stdout
            gui.deleteLater()
            self.app.processEvents()

    def test_manual_power_then_recover_blocked_loop_with_new_session(self):
        # 实际加载两套 Maa 资源并提交任务。控制器只操作内存中的参考截图。
        first, second = OfflineController(), OfflineController()
        for ctrl in (first, second):
            self.assertTrue(ctrl.post_connection().wait().succeeded)
        self.open.side_effect = [(first, ADDRESS), (second, ADDRESS)]
        gui = self.gui
        gui.btn_power.click()
        self.until(lambda: gui.connected and not gui._connecting)
        self.assertFalse(gui.running)
        self.assertIsNone(gui._main_job)
        gui.btn_start.click()
        self.until(lambda: gui._main_job is not None)
        old = gui._main_job
        stats = gui.bot_action.stats
        # 首次检查发现关机，随后模拟 MuMu 已由用户打开，重连时无需重复开机。
        self.status.side_effect = ["off", "ready"]
        gui._next_power_check = 0
        gui.bot_action.last_frame_at = time.monotonic() - 20
        gui._refresh_status()
        self.until(lambda: gui._main_job is not None and gui._main_job is not old)
        self.assertTrue(old.done)
        self.assertTrue(gui.running)
        self.assertIs(gui.controller, second)
        self.assertIs(gui.bot_action.stats, stats)
        self.command.assert_not_called()
        self.assertEqual(self.open.call_count, 2)
        gui.btn_stop.click()
        self.until(lambda: not gui._stopping)
        self.assertFalse(gui.running)
        self.assertIs(sys.stdout, self.saved_stdout)

    def test_cold_start_powers_on_once_opens_game_and_runs_loop(self):
        class HomeScreen(OfflineController):
            def __init__(self):
                super().__init__()
                self.game = self.image
                self.image = self.game * 0
                self.starts = []

            def start_app(self, package):
                self.starts.append(package)
                self.image = self.game
                return True

        ctrl = HomeScreen()
        self.assertTrue(ctrl.post_connection().wait().succeeded)
        self.open.return_value = (ctrl, ADDRESS)
        self.status.side_effect = real_status
        self.command.side_effect = [
            json.dumps(dict(index="0", is_process_started=False, launch_err_code=900)),
            "{}",
            json.dumps(dict(index="0", is_process_started=True, is_android_started=True,
                            adb_host_ip="127.0.0.1", adb_port=16384)),
        ]
        gui = self.gui
        gui.btn_start.click()
        self.until(lambda: gui._main_job is not None, timeout=16)
        self.assertEqual(self.command.call_count, 3)
        self.assertEqual(self.command.call_args_list[1].args, ("control", "-v", "0", "launch"))
        self.assertEqual(ctrl.starts, [GAME_PACKAGE])
        self.assertTrue(gui.connected and gui.running)
        self.assertFalse(gui._main_job.done)

    def test_power_monitor_can_alert_without_auto_launch(self):
        gui = self.gui
        gui.auto_power.setChecked(False)
        gui.connected = gui.running = True
        gui._device_address = ADDRESS
        gui._main_job = job = SimpleNamespace(done=False)
        gui.tasker = gui.bot_action = Mock()
        with patch("bot.notify.enabled", return_value=True):
            for state in ("off", "off", "booting", "ready"):
                gui._checking_job = job
                gui._on_power_checked(job, state, "")
        self.alert.assert_called_once()
        self.assertEqual(self.alert.call_args.kwargs["event"], "emulator")
        self.assertIn("已重新上线", gui.bot_action.recovery_notice)
        self.command.assert_not_called()
        self.assertFalse(gui._connecting)

    def test_only_confirmed_relaunch_during_recovery_counts_as_restart(self):
        gui = self.gui
        gui._reports.start()
        gui._reports.stats.completed = 7
        with patch.object(gui, "_begin_game"):
            for powered, pending, total in ((True, None, 0), (False, "恢复连接", 0), (True, "恢复连接", 1)):
                gui._pending_recovery = pending
                gui._connecting = gui.running = True
                gui._connection_cancel = threading.Event()
                session = device_session.Session(Mock(), Mock(), Mock(), Mock(), ADDRESS, powered)
                gui._on_connection_done(gui._connection_cancel, session, "")
                self.assertEqual(gui._reports.stats.emulator_restarts, total)
                self.assertEqual(gui._reports.stats.completed, 7)
        self.assertEqual([msg.kwargs["event"] for msg in self.alert.call_args_list],
                         ["recovery", "emulator"])
        self.assertIn("已重新开机", gui._pending_recovery)

    def test_idle_gui_does_not_power_on_other_port_or_when_disabled(self):
        gui = self.gui
        with patch.object(gui, "_connect") as connect:
            gui._auto_connect()
            connect.assert_called_once_with()
            connect.reset_mock()
            gui.port_input.setText("16416")
            self.assertFalse(gui.btn_power.isEnabled())
            gui.btn_start.click()
            gui.port_input.setText("16384")
            gui.auto_power.setChecked(False)
            gui.btn_start.click()
            connect.assert_not_called()
        self.status.assert_not_called()

    def test_stop_during_boot_never_starts_game_or_retries(self):
        gui = self.gui
        self.status.return_value = "booting"
        gui.btn_start.click()
        self.until(lambda: self.status.called)
        self.assertTrue(gui._connecting)
        self.assertFalse(gui.btn_power.isEnabled())
        cancel = gui._connection_cancel
        gui.btn_stop.click()
        self.until(lambda: not gui._stopping)
        gui._on_connection_done(cancel, Mock(), "")
        self.assertFalse(gui.connected or gui.running)
        self.assertTrue(gui.btn_start.isEnabled())
        self.open.assert_not_called()
        self.command.assert_not_called()

    def test_schedule_end_cancels_boot_and_blocks_late_power_result(self):
        gui = self.gui
        self.status.return_value = "booting"
        with patch.object(gui, "_schedule_window", return_value=datetime.now()) as window:
            gui.sched_enable.setChecked(True)
            self.until(lambda: self.status.called)
            window.return_value = None
            gui._check_schedule()
            self.until(lambda: not gui._stopping)
            gui._on_power_checked(Mock(), "off", "")
        self.assertFalse(gui.running or gui._connecting)
        self.open.assert_not_called()
        self.command.assert_not_called()

    def test_power_failure_pauses_current_window(self):
        gui = self.gui
        self.status.side_effect = RuntimeError("查询错误")
        with patch.object(gui, "_schedule_window", return_value=datetime.now()):
            gui.sched_enable.setChecked(True)
            self.until(lambda: not gui._connecting)
            gui._check_schedule()
            self.assertIsNotNone(gui._paused_window)
            self.assertFalse(gui.running or gui._connecting)
            self.status.assert_called_once()
            self.alert.assert_called_once()
            self.command.assert_not_called()

    def test_stop_timeout_disables_recovery_even_when_job_later_fails(self):
        gui = self.gui
        gui.running = gui.connected = True
        gui._device_address = ADDRESS
        gui._main_job = SimpleNamespace(done=False, succeeded=False)
        gui._on_stop_done(False)
        gui._refresh_status()
        self.assertTrue(gui.btn_stop.isEnabled())
        self.assertFalse(gui.auto_power.isEnabled())
        gui._main_job.done = True
        gui._refresh_status()
        self.assertFalse(gui.running or gui._connecting or gui._stop_pending)
        self.status.assert_not_called()

    def test_rate_limit_stops_repeated_crashes(self):
        gui = self.gui
        gui.running = gui.connected = True
        gui._device_address = ADDRESS
        gui.tasker = Mock()
        gui._recoveries = [time.monotonic()] * 3
        gui._main_job = SimpleNamespace(done=True, succeeded=False)
        gui._refresh_status()
        self.until(lambda: not gui._stopping)
        self.assertFalse(gui.running)
        self.alert.assert_called_once()
        self.status.assert_not_called()


if __name__ == "__main__":
    unittest.main()
