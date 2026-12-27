"""真实 MaaFramework 的离线回放。输入只写入内存，不调用 ADB。"""
from pathlib import Path
import time
import unittest
from unittest.mock import patch

import cv2
import numpy as np
from maa.controller import CustomController
from maa.resource import Resource
from maa.tasker import Tasker

from bot.game_bot import BotAction
from bot.phase_detector import PhaseDetector

ROOT = Path(__file__).resolve().parents[1]


class OfflineController(CustomController):
    def __init__(self):
        super().__init__()
        image = (ROOT / "resource/image/recruit_current.png").read_bytes()
        self.image = cv2.imdecode(np.frombuffer(image, np.uint8), cv2.IMREAD_COLOR)
        self.moves = []

    def request_uuid(self):
        return "offline-recruit-test"

    def connect(self):
        return True

    def get_features(self):
        return 0

    def screencap(self):
        return self.image

    def swipe(self, *args):
        self.moves.append(args)
        return True

    def click(self, *args):
        self.moves.append(args)
        return True

    def deny(self, *args):
        return False

    start_app = stop_app = touch_down = touch_move = touch_up = deny
    click_key = input_text = key_down = key_up = deny


class PipelineTest(unittest.TestCase):
    def test_static_recruit_frame_is_not_replayed(self):
        resource = Resource()
        tasker = Tasker()
        tasker.set_log_dir("")
        tasker.set_save_draw(False)
        tasker.set_save_on_error(False)
        ctrl = OfflineController()
        self.assertTrue(resource.post_bundle(ROOT / "resource").wait().succeeded)
        self.assertTrue(ctrl.post_connection().wait().succeeded)
        detector = PhaseDetector()
        bot = BotAction(detector=detector)
        self.assertTrue(resource.register_custom_recognition("PhaseDetector", detector))
        self.assertTrue(resource.register_custom_action("BotAction", bot))
        self.assertTrue(tasker.bind(resource, ctrl))
        self.assertTrue(tasker.inited)
        with patch("bot.game_bot._log"), patch("bot.notify.send_alert"):
            job = tasker.post_task("MainLoop")
            try:
                until = time.monotonic() + 15
                while not job.done and time.monotonic() < until:
                    if bot._turn and bot._turn.done:
                        break
                    time.sleep(0.1)
            finally:
                tasker.post_stop().wait()
        self.assertEqual(bot.stats.turns, 1)
        self.assertTrue(bot._turn.done)
        self.assertEqual(len(ctrl.moves), 1)
        self.assertEqual(len(ctrl.moves[0]), 5)
        self.assertEqual(bot.stats.unverified, 1)
        self.assertEqual(bot.stats.purchases, 0)
        self.assertEqual(bot.stats.errors, 0)
