"""通过本机 MuMu 管理器检查并启动设备 #0。仅在工作线程中查询和等待。"""
from dataclasses import dataclass
import json
from pathlib import Path
import subprocess
import time

DEFAULT_PORT = "16384"
_MANAGER = Path(r"D:\MuMuPlayer\nx_main\MuMuManager.exe")
_MAX_LAUNCHES = 3
_RETRY_SECONDS = 20
_BOOT_TIMEOUT = 120


def available() -> bool:
    try:
        return _MANAGER.is_file()
    except OSError:
        return False


def _command(*args) -> str:
    if not available():
        raise RuntimeError(f"未找到 MuMu 管理器，请检查安装位置 {_MANAGER}")
    try:
        result = subprocess.run(
            [str(_MANAGER), *args], stdin=subprocess.DEVNULL, capture_output=True,
            encoding="utf-8-sig", errors="replace", timeout=6,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError("MuMu 管理器响应超时") from exc
    except OSError as exc:
        raise RuntimeError(f"无法运行 MuMu 管理器，{exc}") from exc
    if result.returncode:
        raise RuntimeError(f"MuMu 管理器执行失败，退出码 {result.returncode}")
    return result.stdout


def status() -> str:
    """只读查询。设备信息不可信时禁止猜测设备已关机。"""
    try:
        info = json.loads(_command("info", "-v", "0"))
    except ValueError as exc:
        raise RuntimeError("无法解析 MuMu 设备状态") from exc
    if not isinstance(info, dict) or str(info.get("index")) != "0":
        raise RuntimeError("无法确认 MuMu 设备 #0")
    if str(info.get("error_code", 0)) != "0":
        raise RuntimeError(f"查询 MuMu 设备 #0 失败，错误码 {info['error_code']}")

    host, port = info.get("adb_host_ip"), info.get("adb_port")
    if (host not in (None, "", "127.0.0.1", "localhost")
            or (port not in (None, "") and str(port) != DEFAULT_PORT)):
        raise RuntimeError(f"MuMu 设备 #0 的 ADB 地址与 127.0.0.1:{DEFAULT_PORT} 不符")
    running, android = info.get("is_process_started"), info.get("is_android_started")
    # 运行终止后可能保留上次的 launch_err_code，也可能尚无 ADB 地址。
    if running is False and (android is False or android is None):
        return "off"
    if running is not True or (android is not None and not isinstance(android, bool)):
        raise RuntimeError("无法确认 MuMu 设备 #0 的开机状态")
    return "ready" if android and host and port else "booting"


def _check_cancel(cancel):
    if cancel.is_set():
        raise InterruptedError("已取消等待 MuMu 设备")


@dataclass
class LaunchBudget:
    """同一次连接中，Android 启动和等待 ADB 的阶段共用次数与冷却时间。"""
    count: int = 0
    retry_at: float = 0


def ensure_ready(cancel, log, budget=None) -> None:
    """等待 Android 就绪。每次尝试开机前重新确认设备已关机。"""
    deadline = time.monotonic() + _BOOT_TIMEOUT
    budget = budget or LaunchBudget()
    waiting_logged = False
    failures = 0
    while time.monotonic() < deadline:
        _check_cancel(cancel)
        try:
            state = status()
            failures = 0
        except (RuntimeError, TimeoutError) as exc:
            # 启动中管理器可能暂时没有响应，查询异常期间不发开机命令。
            failures += 1
            if (not budget.count and not waiting_logged) or failures >= 3:
                raise
            log(f"{exc}，稍后再检查")
            cancel.wait(2)
            continue
        finally:
            _check_cancel(cancel)
        now = time.monotonic()
        if now >= deadline:
            break
        if state == "ready":
            return
        if state == "booting" and not waiting_logged:
            log("MuMu 设备 #0 已在启动，等待 Android 就绪")
            waiting_logged = True
        if state == "off" and now >= budget.retry_at:
            if budget.count >= _MAX_LAUNCHES:
                raise RuntimeError("MuMu 设备 #0 多次开机失败，请在模拟器中查看「错误原因」")
            budget.count += 1
            log(f"MuMu 设备 #0 未开机，正在启动（{budget.count}/{_MAX_LAUNCHES}）")
            _check_cancel(cancel)
            try:
                _command("control", "-v", "0", "launch")
            except (RuntimeError, TimeoutError) as exc:
                # 命令超时也可能已送达，先复查状态，避免连续发出开机指令。
                _check_cancel(cancel)
                log(f"{exc}，将重新检查 MuMu 状态")
            _check_cancel(cancel)
            budget.retry_at = time.monotonic() + _RETRY_SECONDS
        cancel.wait(min(2, deadline - time.monotonic()))
    _check_cancel(cancel)
    raise TimeoutError("等待 MuMu 设备 #0 的 Android 系统启动超时")
