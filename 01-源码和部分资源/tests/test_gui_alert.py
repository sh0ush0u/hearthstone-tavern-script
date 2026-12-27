"""GUI/CLI 离线回归测试。仅使用模拟设备，不创建窗口或读写通知凭据。"""
import sys
import threading
import unittest
from datetime import datetime, time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cli import device_by_port
from gui import BotGUI, GAME_PACKAGE, schedule_window


class FakeGUI:
    """直接测试实际控制方法，无需 Qt 事件循环。"""
    _prepare_game = BotGUI._prepare_game
    _on_start_done = BotGUI._on_start_done
    _stop = BotGUI._stop
    _on_stop_done = BotGUI._on_stop_done
    _check_schedule = BotGUI._check_schedule
    _pause_after_failure = BotGUI._pause_after_failure
    _quest_reroll = BotGUI._quest_reroll

    def __init__(self):
        self.controller = Mock()
        self.detector = Mock()
        self.bot_action = Mock()
        self.tasker = Mock()
        self._main_job = self._checking_job = None
        self._reports = Mock()
        self._scheduled_end = self._emulator_outage = False
        self._pending_recovery = None
        self.notify_checks = {}
        self.notify_status = Mock()
        self._connecting = self._stop_pending = False
        self._auto_power_enabled = Mock(return_value=False)
        self._update_power_controls = Mock()
        self.log_signal = Mock()
        self.btn_start = Mock()
        self.btn_stop = Mock()
        self.lbl_sched = Mock()
        self.sched_enable = Mock()
        self.sched_enable.isChecked.return_value = True
        self._schedule_window = Mock(return_value=datetime(2026, 12, 25, 22))
        self._log = Mock()
        self._set_run_state = Mock()
        self._start = Mock()
        self.running = self.connected = True
        self._quitting = self._stopping = self._quest_running = False
        self._startup_cancel = threading.Event()
        self._startup_thread = self._paused_window = None


def test_startup_error_sends_offline_alert():
    gui = FakeGUI()
    gui.controller.post_screencap.side_effect = RuntimeError("截图失败")
    gui._prepare_game(gui._startup_cancel)
    with patch("bot.notify.send_alert") as send:
        gui._on_start_done(*gui.log_signal.start_done.emit.call_args.args)
        send.assert_called_once()
        assert send.call_args.args[0] == "掉线"
    assert not gui.running
    gui.tasker.post_task.assert_not_called()


def test_stop_during_startup_cancels_wait_and_queued_callback():
    gui = FakeGUI()
    gui.detector.detect.return_value = "unknown"
    cancel = gui._startup_cancel
    waiting = threading.Event()
    stopped = threading.Event()
    def mark_started(package):
        assert package == GAME_PACKAGE
        waiting.set()
        return SimpleNamespace(done=True, succeeded=True)
    gui.controller.post_start_app.side_effect = mark_started
    gui.log_signal.stop_done.emit.side_effect = lambda ok: stopped.set()
    gui._startup_thread = threading.Thread(target=gui._prepare_game, args=(cancel,), daemon=True)
    gui._startup_thread.start()
    assert waiting.wait(2)
    gui._stop()
    assert stopped.wait(2)
    assert cancel.is_set()
    gui.log_signal.start_done.emit.assert_not_called()
    gui._on_stop_done(True)
    # 模拟已经排入队列的旧回调在新一轮启动后才到达。
    gui.running = True
    gui._startup_cancel = threading.Event()
    gui._on_start_done(cancel, "")
    gui.tasker.post_task.assert_not_called()
    gui.controller.post_stop_app.assert_not_called()


def test_known_phase_skips_app_launch():
    for phase in ("combat", "loading", "main_menu", "recruit"):
        gui = FakeGUI()
        gui.detector.detect.return_value = phase
        gui._prepare_game(gui._startup_cancel)
        gui.controller.post_start_app.assert_not_called()
        gui._on_start_done(*gui.log_signal.start_done.emit.call_args.args)
        gui.bot_action.reset_session.assert_called_once()
        gui.tasker.post_task.assert_called_once_with("MainLoop")


def test_stats_are_refreshed_only_after_startup():
    gui = FakeGUI()
    gui.lbl_phase, gui.lbl_turn, gui.lbl_stats = Mock(), Mock(), Mock()
    gui.bot_action.stats.summary.return_value = "已完成 2 局"
    BotGUI._refresh_status(gui)
    gui.lbl_stats.setText.assert_not_called()
    gui._startup_cancel = None
    BotGUI._refresh_status(gui)
    gui.lbl_stats.setText.assert_called_once_with("已完成 2 局")


def test_manual_stop_pauses_current_window_only():
    gui = FakeGUI()
    gui._startup_cancel = None
    stopped = threading.Event()
    gui.log_signal.stop_done.emit.side_effect = lambda ok: stopped.set()
    gui._stop()
    assert stopped.wait(2)
    gui._on_stop_done(True)
    gui._reports.finish.assert_called_once_with(False)
    gui._check_schedule()
    gui._start.assert_not_called()
    gui.controller.post_stop_app.assert_not_called()
    gui._schedule_window.return_value = datetime(2026, 12, 26, 22)
    gui._check_schedule()
    gui._start.assert_called_once()


def test_schedule_stop_closes_game_on_connected_controller():
    gui = FakeGUI()
    gui._schedule_window.return_value = None
    stopped = threading.Event()
    gui.log_signal.stop_done.emit.side_effect = lambda ok: stopped.set()
    gui._check_schedule()
    assert stopped.wait(2)
    gui.tasker.post_stop.assert_called_once()
    gui.controller.post_stop_app.assert_called_once_with(GAME_PACKAGE)
    gui._reports.finish.assert_not_called()
    gui._on_stop_done(True)
    gui._reports.finish.assert_called_once_with(True)


def test_schedule_handles_midnight_and_exclusive_end():
    start, end = time(22), time(6)
    window = datetime(2026, 12, 25, 22)
    assert schedule_window(window, start, end) == window
    assert schedule_window(datetime(2026, 12, 26, 1), start, end) == window
    assert schedule_window(datetime(2026, 12, 26, 6), start, end) is None
    assert schedule_window(datetime(2026, 12, 26, 12), start, end) is None
    assert schedule_window(datetime(2026, 12, 26, 8), time(8), time(9)) == datetime(2026, 12, 26, 8)


def test_quest_blocked_during_play_and_vice_versa():
    gui = FakeGUI()
    with patch("gui.threading.Thread") as thread:
        gui._quest_reroll()
        gui.running = False
        gui._quest_running = True
        gui._check_schedule()
        gui._start.assert_not_called()
        BotGUI._start(gui)
        thread.assert_not_called()


def test_quest_uses_local_tasker():
    gui = FakeGUI()
    gui.running = False
    done = threading.Event()
    gui.log_signal.quest_done.emit.side_effect = done.set
    reroll = Mock()
    with patch.dict(sys.modules, {"bot.quest_reroll": SimpleNamespace(QuestReroll=reroll)}):
        gui._quest_reroll()
        assert done.wait(2)
    reroll.return_value.do_reroll.assert_called_once_with(
        gui.controller, tasker=gui.tasker, cancel=gui._quest_cancel)


def test_stop_cancels_manual_quest():
    gui = FakeGUI()
    gui.running = False
    gui._quest_running = True
    gui._quest_cancel = threading.Event()
    gui._stop()
    assert gui._quest_cancel.is_set()
    gui.tasker.post_stop.assert_not_called()


def test_job_failure_resets_running_state():
    gui = FakeGUI()
    gui._startup_cancel = None
    gui._main_job = SimpleNamespace(done=True, succeeded=False)
    with patch("bot.notify.send_alert") as send:
        BotGUI._refresh_status(gui)
        send.assert_called_once()
    assert not gui.running and gui._main_job is None


def test_unreadable_token_is_not_erased_by_empty_input():
    gui = FakeGUI()
    gui._cfg_path = Mock(return_value="unused")
    gui.token_input = Mock()
    gui.token_input.text.return_value = ""
    creds = Mock()
    creds.load_token.side_effect = OSError("private-error-detail")
    with patch.dict(sys.modules, {"bot.credentials": creds}), patch("bot.notify.set_token"):
        BotGUI._load_notification_settings(gui)
        BotGUI._save_notification_settings(gui)
        creds.save_token.assert_not_called()
        gui.token_input.text.return_value = "replacement"
        BotGUI._save_notification_settings(gui)
        creds.save_token.assert_called_once_with("unused", "replacement", events={})
        assert not gui._credential_load_failed
        assert "private-error-detail" not in repr(gui._log.call_args_list)
        assert "replacement" not in repr(gui._log.call_args_list)


def test_device_by_port_matches_only_full_port():
    devices = [SimpleNamespace(address=f"127.0.0.1:{port}") for port in (17555, 7555)]
    assert device_by_port(devices, "7555") is devices[1]
    assert device_by_port(devices, "555") is None
    assert device_by_port(devices, "127") is None
    for bad in ("", "0", "99999", "abc", "-1"):
        with unittest.TestCase().assertRaises(ValueError):
            device_by_port(devices, bad)
    with unittest.TestCase().assertRaises(ValueError):
        device_by_port(devices + [SimpleNamespace(address="192.0.2.1:7555")], "7555")


def load_tests(loader, tests, pattern):
    return unittest.TestSuite(unittest.FunctionTestCase(fn) for name, fn in globals().items()
                              if name.startswith("test_") and callable(fn))


if __name__ == "__main__":
    unittest.main()
