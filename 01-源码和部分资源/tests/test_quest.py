"""任务导航、进度判定和取消操作的离线测试。"""

import sys
import unittest
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from bot.quest_reroll import QuestReroll, _QuestSession, _read_progress
from bot.screen_match import find_journal, find_refresh_arrow, get_back_button, identify_screen


def _image(name, folder="image"):
    path = ROOT / "resource" / folder / f"{name}.png"
    return cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_COLOR)


def _controller(*frames):
    ctrl = Mock()
    ctrl.post_screencap.return_value.wait.return_value.get.side_effect = frames
    ctrl.post_click.return_value.wait.return_value.succeeded = True
    return ctrl


def _detail(text, score=0.95):
    return SimpleNamespace(
        hit=True, filtered_results=[SimpleNamespace(text=text, score=score)]
    )


def test_local_ocr_on_sample_only():
    """真实调用本地 OCR，控制器只返回仓库样图，禁止输入操作。"""
    from maa.controller import CustomController
    from maa.resource import Resource
    from maa.tasker import Tasker

    img = _image("screen_quest")

    class FixtureController(CustomController):
        def connect(self):
            return True

        def request_uuid(self):
            return "offline-test"

        def screencap(self):
            return img

        def disabled(self, *args):
            return False

        start_app = stop_app = click = swipe = touch_down = touch_move = disabled
        touch_up = click_key = input_text = key_down = key_up = disabled

    controller = FixtureController()
    resource = Resource()
    tasker = Tasker()
    tasker.set_log_dir("")
    tasker.set_save_draw(False)
    tasker.set_save_on_error(False)
    assert resource.post_ocr_model(ROOT / "resource/model/ocr").wait().succeeded
    assert controller.post_connection().wait().succeeded
    assert tasker.bind(resource, controller)
    assert [_read_progress(img, i, tasker) for i in range(3)] == [(0, 30), (1, 5), (0, 3)]


def test_journal_requires_matching_icon_for_each_layout():
    for folder, point in (("image", (640, 608)), ("image111", (342, 630))):
        menu = cv2.resize(_image("mode_select", folder), (1280, 720), interpolation=cv2.INTER_AREA)
        assert identify_screen(menu)[0] == "mode_select"
        assert find_journal(menu) == point
        menu[568:] = 0
        assert find_journal(menu) is None


def test_navigation_rechecks_single_zero_progress_column():
    menu, hub, quest = (_image(name) for name in ("mode_select", "screen_quest_hub", "screen_quest"))
    ctrl = _controller(_image("bg_lobby"), menu, hub, quest, quest, quest)
    tasker = Mock(stopping=False)
    context = Mock(tasker=tasker)
    context.run_recognition_direct.side_effect = [
        _detail("0/30", 0.3), _detail("1/5"), _detail("0 / 3"), _detail("0 / 3")
    ]
    with patch.object(_QuestSession, "_wait"):
        assert QuestReroll().do_reroll(ctrl, context=context)
    tasker.post_recognition.assert_not_called()
    assert ctrl.post_click.call_args_list == [
        call(round(1044 * 1608 / 1280), round(671 * 909 / 720)),
        call(round(640 * 1602 / 1280), round(608 * 895 / 720)), call(234, 245),
        call(*find_refresh_arrow(quest, 2)), call(50, 50)
    ]


def test_unknown_screen_and_game_do_not_trigger_navigation():
    ctrl_task = Mock(stopping=False)
    for img in (np.zeros((720, 1280, 3), dtype=np.uint8), _image("combat_phase"),
                _image("recruit_current"), None):
        ctrl = _controller(img)
        assert get_back_button(img) is None
        assert not QuestReroll().do_reroll(ctrl, tasker=ctrl_task)
        ctrl.post_click.assert_not_called()
    ctrl_task.post_recognition.assert_not_called()


def test_no_arrow_no_reroll_and_no_weekly_or_event_fallback():
    quest = _image("screen_quest")
    quest[172:208, 452:845] = 0
    ctrl = _controller(quest, quest)
    tasker = Mock(stopping=False)
    assert not QuestReroll().do_reroll(ctrl, tasker=tasker)
    tasker.post_recognition.assert_not_called()
    ctrl.post_click.assert_called_once_with(50, 50)


def test_progress_or_screen_changed_before_click():
    quest = _image("screen_quest")
    for later in (quest, _image("screen_quest_hub")):
        ctrl = _controller(quest, later)
        context = Mock(tasker=Mock(stopping=False))
        context.run_recognition_direct.side_effect = [_detail("0/30"), _detail("1/30")]
        assert not QuestReroll().do_reroll(ctrl, context=context)
        ctrl.post_click.assert_not_called()


def test_stop_during_ocr_prevents_clicks():
    ctrl = _controller(_image("screen_quest"))
    tasker = Mock(stopping=False)
    cancel = Event()

    def cancel_during_read(*args):
        cancel.set()
        return _detail("0/30")

    context = Mock(tasker=tasker)
    context.run_recognition_direct.side_effect = cancel_during_read
    assert not QuestReroll().do_reroll(ctrl, context=context, cancel=cancel)
    ctrl.post_click.assert_not_called()
    tasker.stopping = True
    assert not QuestReroll().do_reroll(ctrl, tasker=tasker)
    assert ctrl.post_screencap.call_count == 1


def test_check_interval_uses_monotonic_time():
    with patch("bot.quest_reroll.time.monotonic", side_effect=[0, 14399, 14400, 14401]):
        qr = QuestReroll()
        assert not qr.should_check()
        assert qr.should_check()
        assert not qr.should_check()


def load_tests(loader, tests, pattern):
    return unittest.TestSuite(unittest.FunctionTestCase(fn) for name, fn in globals().items()
                              if name.startswith("test_") and callable(fn))


if __name__ == "__main__":
    unittest.main()
