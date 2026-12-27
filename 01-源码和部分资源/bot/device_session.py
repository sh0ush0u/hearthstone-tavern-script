"""GUI 设备连接。阻塞的发现和初始化仅在工作线程中运行。"""
import os
import time
from dataclasses import dataclass
from functools import partial
from threading import Event

from . import mumu


@dataclass
class Session:
    controller: object
    tasker: object
    detector: object
    action: object
    address: str
    powered_on: bool = False


def wait_job(job, cancel, operation, timeout=15):
    """单独判断成功状态。失败的截图作业也可能返回控制器中缓存的旧图。"""
    deadline = time.monotonic() + timeout
    while not job.done:
        if time.monotonic() >= deadline:
            raise TimeoutError(f"{operation}超时")
        if cancel.wait(0.1):
            raise InterruptedError
    if cancel.is_set():
        raise InterruptedError
    if not job.succeeded:
        raise RuntimeError(f"{operation}失败")
    return job


def capture(controller, cancel):
    image = wait_job(controller.post_screencap(), cancel, "获取截图").get()
    if image is None or not image.size:
        raise RuntimeError("未能获取设备截图")
    return image


def is_local_mumu(address):
    return address in (f"127.0.0.1:{mumu.DEFAULT_PORT}", f"localhost:{mumu.DEFAULT_PORT}")


def _open_controller(port, cancel, check_power):
    from maa.controller import AdbController
    from maa.toolkit import Toolkit
    from cli import device_by_port

    # Android 上报就绪到 ADB 可发现、能截图之间还有一段时间。
    deadline = time.monotonic() + 50
    recheck_at = time.monotonic() + 10
    while not cancel.is_set():
        if check_power and time.monotonic() >= recheck_at:
            check_power()
            recheck_at = time.monotonic() + 10
        try:
            device = device_by_port(Toolkit.find_adb_devices(), port)
            if device and check_power and not is_local_mumu(device.address):
                raise ValueError(f"ADB 地址 {device.address} 与本机 MuMu #0 不符，已停止连接")
            if cancel.is_set():
                break
            if not device:
                raise RuntimeError(f"未找到端口 {port}")
            controller = AdbController(
                adb_path=device.adb_path, address=device.address,
                screencap_methods=device.screencap_methods,
                input_methods=device.input_methods, config=device.config,
            )
            wait_job(controller.post_connection(), cancel, "连接 ADB")
            if not controller.connected:
                raise RuntimeError("ADB 未连接")
            if check_power:
                capture(controller, cancel)
            return controller, device.address
        except (RuntimeError, TimeoutError) as exc:
            if not check_power:
                raise
            if time.monotonic() >= deadline:
                raise TimeoutError(f"等待 MuMu 的 ADB 和截图超时，请检查 ADB 调试。{exc}") from exc
            cancel.wait(2)
    raise InterruptedError


def connect(port, app_dir, cancel, log, *, power=False, old_tasker=None):
    """先对旧循环请求停止，利用开机时间等它退出，确认停稳后才能绑定新任务。"""
    if power and port != mumu.DEFAULT_PORT:
        raise ValueError("电源控制只支持本机 MuMu #0 的端口 16384")
    budget = mumu.LaunchBudget()
    check_power = partial(mumu.ensure_ready, cancel, log, budget) if power else None
    stop = old_tasker.post_stop() if old_tasker is not None else None
    try:
        if cancel.is_set():
            raise InterruptedError
        if check_power:
            check_power()
            log("Android 已就绪，等待 ADB 连接和新截图")
    finally:
        if stop is not None:
            wait_job(stop, Event(), "停止原任务", timeout=15)

    controller, address = _open_controller(port, cancel, check_power)
    from maa.resource import Resource
    from maa.tasker import Tasker
    from bot.phase_detector import PhaseDetector
    from bot.game_bot import BotAction

    resource = Resource()
    wait_job(resource.post_bundle(os.path.join(app_dir, "resource")), cancel, "加载资源", timeout=45)
    detector = PhaseDetector()
    action = BotAction(detector=detector)
    resource.register_custom_recognition("PhaseDetector", detector)
    resource.register_custom_action("BotAction", action)
    tasker = Tasker()
    tasker.bind(resource, controller)
    if not tasker.inited:
        raise RuntimeError("任务初始化失败")
    return Session(controller, tasker, detector, action, address, powered_on=budget.count > 0)
