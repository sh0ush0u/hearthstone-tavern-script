"""菜单导航只认实际文字。所有坐标都相对于 1280×720 参考画面。"""
from dataclasses import dataclass

import numpy as np
from maa.pipeline import JOCR, JRecognitionType

from .screen_regions import reference_image
from .screen_match import find_journal_back


@dataclass(frozen=True)
class Target:
    page: str
    label: str
    point: tuple[int, int]

    def agrees(self, other):
        return (other is not None and other.page == self.page
                and all(abs(a - b) <= 5 for a, b in zip(self.point, other.point)))


def _labels(frame, roi, recognize):
    """仅保留置信度足够、位置有效、内容唯一的标签。"""
    detail = recognize(JRecognitionType.OCR, JOCR(roi=roi, threshold=0.90), frame)
    labels = {}
    if not detail or not detail.hit:
        return labels
    left, top, width, height = roi
    for result in detail.filtered_results:
        x, y, w, h = result.box
        center = x + w // 2, y + h // 2
        if not (result.score >= 0.90 and w > 0 and h > 0
                and left <= center[0] < left + width and top <= center[1] < top + height):
            continue
        text = "".join(result.text.split()).translate(str.maketrans("館戰競傳統", "馆战竞传统"))
        labels[text] = None if text in labels else center
    return labels


def _mode_target(frame, recognize):
    rows = _labels(frame, (460, 148, 360, 290), recognize)
    target = rows.get("酒馆战棋")
    if target is None:
        return None
    x, y = target
    # 只有第二排允许进入。相邻行也要对上，避免把弹窗或介绍文字当成入口。
    if not (555 <= x <= 725 and 208 <= y <= 312):
        return None
    if frame[y-8:y+9, x-45:x+46].mean() < 115:
        return None
    anchors = 0
    for name, low, high in (("传统对战", -75, -32), ("竞技模式", 32, 75),
                            ("其他模式", 76, 136)):
        if name not in rows:
            continue
        neighbor = rows[name]
        if not neighbor or abs(neighbor[0] - x) > 24 or not low <= neighbor[1] - y <= high:
            return None
        anchors += 1
    return Target("mode_select", "酒馆战棋", target) if anchors >= 2 else None


def _journal_target(frame, recognize):
    point = find_journal_back(frame)
    if point is None:
        return None
    labels = _labels(frame, (160, 112, 150, 292), recognize)
    sidebar = (("旅途", 155), ("任务", 211), ("奖励", 260), ("事迹", 310), ("概况", 360))
    matches = 0
    for name, row in sidebar:
        pos = labels.get(name)
        if pos and abs(pos[0] - 230) <= 16 and abs(pos[1] - row) <= 13:
            matches += 1
    if matches >= 3:
        return Target("journal", "退出活动日志", point)
    return None


def locate(image, recognize, hint="unknown"):
    """识别入口、大厅和误入的其他模式。没有可靠目标就返回 None。"""
    if (not isinstance(image, np.ndarray) or image.ndim != 3 or image.shape[2] != 3
            or image.shape[0] < 180 or abs(image.shape[1] / image.shape[0] - 16/9) > 0.05):
        return None
    frame = reference_image(image)
    if hint in ("journal", "unknown"):
        journal = _journal_target(frame, recognize)
        if journal or hint == "journal":
            return journal
    if hint in ("mode_select", "unknown"):
        mode = _mode_target(frame, recognize)
        if mode or hint == "mode_select":
            return mode
    titles = _labels(frame, (220, 0, 830, 125), recognize)
    lobby = titles.get("酒馆战棋")
    other = titles.get("其他模式") or titles.get("其它模式")
    if bool(lobby) == bool(other):
        return None
    buttons = _labels(frame, (870, 473, 295, 231), recognize)
    if other:
        back = buttons.get("返回")
        if back and back[1] >= 590:
            return Target("other_modes", "退出其他模式", back)
    elif lobby and lobby[1] < 75:
        start = buttons.get("开始")
        if start and 890 <= start[0] <= 1035 and 490 <= start[1] <= 625:
            return Target("bg_lobby", "开始匹配", start)
    return None


def locate_with_tasker(image, tasker, cancel=None, hint="unknown"):
    """在主循环之外使用独立的本地 OCR 作业定位菜单按钮。"""
    from threading import Event
    from .device_session import wait_job

    cancel = cancel or Event()

    def recognize(kind, params, frame):
        if cancel.is_set():
            raise InterruptedError
        pending = tasker.post_recognition(kind, params, frame)
        job = wait_job(pending, cancel, "识别启动画面").get()
        return job.nodes[0].recognition if job and len(job.nodes) == 1 else None

    return locate(image, recognize, hint)


def startup_page(image, tasker, cancel=None):
    target = locate_with_tasker(image, tasker, cancel)
    return target.page if target else "unknown"
