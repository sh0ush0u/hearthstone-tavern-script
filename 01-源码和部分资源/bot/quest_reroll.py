"""用本地 MaaFramework OCR 检查每日任务，只尝试更换一个零进度任务。"""

import re
import time

import cv2
import numpy as np
from maa.pipeline import JOCR, JRecognitionType

from .navigation import locate_with_tasker
from .screen_match import BACK_BUTTONS, find_journal, find_refresh_arrow, identify_screen


CHECK_HOURS = 4
# 只读每日任务的进度数字。按位置区分各列，即使某一列缺失也不会错位。
_PROGRESS_ROIS = ((382, 331, 80, 22), (553, 331, 80, 22), (723, 331, 80, 22))
_OCR_THRESHOLD = 0.80


def _read_progress(image, column, tasker, context=None):
    """回调线程直接识别，手动检查才提交独立作业，避免等待自身任务。"""
    param = JOCR(roi=_PROGRESS_ROIS[column], only_rec=True, threshold=_OCR_THRESHOLD)
    if context is not None:
        detail = context.run_recognition_direct(JRecognitionType.OCR, param, image)
    else:
        task = tasker.post_recognition(JRecognitionType.OCR, param, image).wait().get()
        detail = task.nodes[0].recognition if task and len(task.nodes) == 1 else None
    if not detail or not detail.hit or len(detail.filtered_results) != 1:
        return None
    item = detail.filtered_results[0]
    if item.score < _OCR_THRESHOLD:
        return None
    match = re.fullmatch(r"\s*(\d{1,4})\s*[/／]\s*(\d{1,4})\s*", item.text)
    if not match:
        return None
    done, total = map(int, match.groups())
    return (done, total) if 0 <= done <= total and 0 < total <= 5000 else None


class _SkipQuest(Exception):
    """界面不确定或已请求停止。"""


class _QuestSession:
    def __init__(self, ctrl, tasker, context, cancel):
        self.ctrl = ctrl
        self.tasker = tasker
        self.context = context
        self.cancel = cancel

    def _check_stop(self):
        if self.tasker.stopping or (self.cancel is not None and self.cancel.is_set()):
            raise _SkipQuest("已停止")

    def _wait(self, seconds):
        deadline = time.monotonic() + seconds
        while True:
            self._check_stop()
            left = deadline - time.monotonic()
            if left <= 0:
                return
            time.sleep(min(left, 0.1))

    def _screen(self):
        self._check_stop()
        job = self.ctrl.post_screencap().wait()
        img = job.get() if job.succeeded else None
        self._check_stop()
        if (not isinstance(img, np.ndarray) or img.ndim != 3 or img.shape[2] != 3
                or not img.size or img.dtype != np.uint8):
            raise _SkipQuest("截图失败，跳过本次检查")
        h, w = img.shape[:2]
        if w < 320 or h < 180 or abs(w / h - 16 / 9) > 0.05:
            raise _SkipQuest("截图比例不匹配，跳过本次检查")
        self.size = (w, h)
        if self.size != (1280, 720):
            img = cv2.resize(img, (1280, 720), interpolation=cv2.INTER_AREA)
        name, _ = identify_screen(img)
        return name, img

    def _click(self, point):
        self._check_stop()
        w, h = self.size
        x, y = point
        job = self.ctrl.post_click(round(x * w / 1280), round(y * h / 720)).wait()
        if not job.succeeded:
            raise _SkipQuest("点击失败，停止本次检查")

    def _leave_journal(self, image):
        # 自动对战由主循环统一返回，避免同步检查和主循环各点一次。
        if self.context is not None:
            raise _SkipQuest("进入活动日志，交给主循环返回")
        target = locate_with_tasker(image, self.tasker, self.cancel, "journal")
        if target:
            self._wait(0.25)
            name, fresh = self._screen()
            if name == "journal" and target.agrees(
                    locate_with_tasker(fresh, self.tasker, self.cancel, "journal")):
                self._click(target.point)
                raise _SkipQuest("已点击活动日志返回键，跳过本次更换")
        raise _SkipQuest("未能复核活动日志返回键，未点击")

    def _open_quests(self):
        name, img = self._screen()
        visited = set()
        while name != "quest":
            if name in visited:
                raise _SkipQuest("导航未成功，停止重复操作")
            visited.add(name)
            if name == "journal":
                self._leave_journal(img)
            if name == "mode_select":
                point = find_journal(img)
            elif name == "quest_hub":
                point = (234, 245)
            elif name == "main_menu":
                point = (640, 580)
            else:
                point = BACK_BUTTONS.get(name)
            if point is None:
                raise _SkipQuest(f"无法确认任务入口（{name}），未点击")
            self._click(point)
            for _ in range(12):
                self._wait(0.25)
                new_name, img = self._screen()
                if new_name not in (name, "unknown"):
                    name = new_name
                    break
            else:
                raise _SkipQuest("未确认页面切换，停止本次检查")
        return img

    def run(self):
        image = self._open_quests()
        attempted = False
        for column in range(len(_PROGRESS_ROIS)):
            self._check_stop()
            if not find_refresh_arrow(image, column):
                continue
            progress = _read_progress(image, column, self.tasker, self.context)
            if not progress or progress[0] != 0:
                continue

            # OCR 耗时可能跨越页面切换，点击前再核对页面、箭头与同一列的进度。
            name, current = self._screen()
            if name != "quest":
                raise _SkipQuest("已离开任务页面，取消更换")
            arrow = find_refresh_arrow(current, column)
            if not arrow or _read_progress(current, column, self.tasker, self.context) != progress:
                raise _SkipQuest("任务状态已变化，取消更换")
            self._click(arrow)
            attempted = True
            print(f"[任务] 已尝试更换第 {column + 1} 列每日任务")
            self._wait(1.0)
            break

        if not attempted:
            print("[任务] 未确认可更换的零进度日常")
        name, _ = self._screen()
        if name == "quest":
            self._click(BACK_BUTTONS["quest"])
        return attempted


class QuestReroll:
    def __init__(self):
        self._last_check = time.monotonic()

    def should_check(self):
        now = time.monotonic()
        if now - self._last_check < CHECK_HOURS * 3600:
            return False
        self._last_check = now
        return True

    def do_reroll(self, ctrl, *, tasker=None, context=None, cancel=None):
        """返回是否发出了更换点击。OCR 只使用随项目提供的本地模型。"""
        if context is not None:
            tasker = context.tasker
        if tasker is None:
            print("[任务] 缺少本地识别环境，跳过检查")
            return False
        try:
            return _QuestSession(ctrl, tasker, context, cancel).run()
        except InterruptedError:
            print("[任务] 已停止")
            return False
        except _SkipQuest as exc:
            print(f"[任务] {exc}")
            return False
