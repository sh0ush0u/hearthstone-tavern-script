"""模拟 MuMu 管理器与时钟，不连接也不操作真实设备。"""
import json
import subprocess
import threading
import unittest
from unittest.mock import Mock, patch

from bot import mumu


def reply(body, code=0):
    return subprocess.CompletedProcess([], code, json.dumps(body))


OFF = dict(index="0", is_process_started=False, launch_err_code=42)
READY = dict(index="0", error_code=0, is_process_started=True, is_android_started=True,
             adb_host_ip="127.0.0.1", adb_port=16384)
BOOTING = dict(READY, is_android_started=False)


class MuMuTest(unittest.TestCase):
    def setUp(self):
        self.run = self.enterContext(patch("bot.mumu.subprocess.run"))
        self.exists = self.enterContext(patch("bot.mumu.Path.is_file", return_value=True))
        self.now = 0
        self.enterContext(patch("bot.mumu.time.monotonic", lambda: self.now))
        self.cancel = threading.Event()
        self.cancel.wait = self.advance
        self.log = Mock()

    def advance(self, seconds):
        self.now += seconds

    def commands(self):
        return [call.args[0][1:] for call in self.run.call_args_list]

    def test_power_on_after_abnormal_exit(self):
        self.run.side_effect = [reply(OFF), reply({}), reply(BOOTING), reply(READY)]
        mumu.ensure_ready(self.cancel, self.log)
        info = ["info", "-v", "0"]
        self.assertEqual(self.commands(), [info, ["control", "-v", "0", "launch"], info, info])
        for call in self.run.call_args_list:
            self.assertGreater(call.kwargs["timeout"], 0)
            self.assertEqual(call.kwargs["creationflags"], getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def test_running_waits_for_android_and_address(self):
        self.run.side_effect = [reply(BOOTING), reply(dict(READY, adb_port=None)), reply(READY)]
        mumu.ensure_ready(self.cancel, self.log)
        self.assertEqual(self.commands(), [["info", "-v", "0"]] * 3)

    def test_unsafe_or_unknown_state_never_launches(self):
        for body in ([], {}, dict(OFF, index=1), dict(OFF, adb_port=16416),
                     dict(OFF, adb_host_ip="192.168.1.1"), dict(OFF, error_code=1),
                     dict(OFF, is_process_started=0), dict(OFF, is_android_started=True)):
            with self.subTest(body=body):
                self.run.reset_mock()
                self.run.return_value = reply(body)
                with self.assertRaises(RuntimeError):
                    mumu.ensure_ready(self.cancel, self.log)
                self.assertEqual(self.commands(), [["info", "-v", "0"]])

    def test_command_failures(self):
        self.exists.return_value = False
        with self.assertRaises(RuntimeError):
            mumu.status()
        self.run.assert_not_called()
        self.exists.return_value = True
        self.run.side_effect = [reply(OFF, 1), subprocess.CompletedProcess([], 0, "???"),
                                OSError(), subprocess.TimeoutExpired([], 6)]
        for error in (RuntimeError, RuntimeError, RuntimeError, TimeoutError):
            with self.assertRaises(error):
                mumu.ensure_ready(self.cancel, self.log)
        self.assertEqual(self.commands(), [["info", "-v", "0"]] * 4)

    def test_recheck_during_adb_connection_uses_same_retry_limit(self):
        budget = mumu.LaunchBudget()
        self.run.side_effect = [reply(OFF), reply({}), reply(READY)]
        mumu.ensure_ready(self.cancel, self.log, budget)
        self.run.side_effect = None
        self.run.return_value = reply(OFF)
        with self.assertRaisesRegex(RuntimeError, "开机失败"):
            mumu.ensure_ready(self.cancel, self.log, budget)
        self.assertEqual(self.commands().count(["control", "-v", "0", "launch"]), 3)

    def test_transient_error_during_boot_never_relaunches(self):
        self.run.side_effect = [reply(OFF), reply({}), reply(dict(index=0, is_process_started=True)),
                                subprocess.TimeoutExpired([], 6), reply(READY)]
        mumu.ensure_ready(self.cancel, self.log)
        self.assertEqual(self.commands().count(["control", "-v", "0", "launch"]), 1)

    def test_launch_timeout_does_not_repeat_if_already_started(self):
        self.run.side_effect = [reply(OFF), subprocess.TimeoutExpired([], 6), reply(READY)]
        mumu.ensure_ready(self.cancel, self.log)
        self.assertEqual(self.run.call_count, 3)

    def test_retries_limited_and_spaced_out(self):
        launches = []

        def still_off(args, **kwargs):
            if args[-1] == "launch":
                launches.append(self.now)
            return reply(OFF)

        self.run.side_effect = still_off
        with self.assertRaisesRegex(RuntimeError, "开机失败"):
            mumu.ensure_ready(self.cancel, self.log)
        self.assertEqual(len(launches), 3)
        self.assertTrue(all(b - a >= 20 for a, b in zip(launches, launches[1:])))

    def test_boot_timeout_never_restarts_running_instance(self):
        self.run.return_value = reply(BOOTING)
        with self.assertRaises(TimeoutError):
            mumu.ensure_ready(self.cancel, self.log)
        self.assertTrue(all(cmd[0] == "info" for cmd in self.commands()))
        self.log.assert_called_once()

    def test_cancel_during_wait_prevents_next_command(self):
        self.run.return_value = reply(BOOTING)
        self.cancel.wait = lambda _: self.cancel.set()
        with self.assertRaises(InterruptedError):
            mumu.ensure_ready(self.cancel, self.log)
        self.assertEqual(self.commands(), [["info", "-v", "0"]])

    def test_cancel_before_launch(self):
        self.run.return_value = reply(OFF)
        self.log.side_effect = lambda _: self.cancel.set()
        with self.assertRaises(InterruptedError):
            mumu.ensure_ready(self.cancel, self.log)
        with self.assertRaises(InterruptedError):
            mumu.ensure_ready(self.cancel, self.log)
        self.assertEqual(self.commands(), [["info", "-v", "0"]])

    def test_cancel_during_query_ignores_ready_result(self):
        def cancel_on_query(*args, **kwargs):
            self.cancel.set()
            return reply(READY)

        self.run.side_effect = cancel_on_query
        with self.assertRaises(InterruptedError):
            mumu.ensure_ready(self.cancel, self.log)


if __name__ == "__main__":
    unittest.main()
