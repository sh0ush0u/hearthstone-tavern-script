"""真实截图及可重复的状态序列。无设备、无真实点击。"""
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

from bot.game_bot import BotAction
from bot.phase_detector import PhaseDetector
from bot.playfield import Field, board_minions, upgrade_score
from bot.recruit import RecruitTurn
from bot.screen_regions import HERO_POWER, reference_image, scale_coords


def frame(name):
    path = Path(__file__).resolve().parents[1] / "resource/image" / f"{name}.png"
    return cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_COLOR)


class PlayfieldTest(unittest.TestCase):
    def test_shop_scaling_and_skill(self):
        for size in ((1280, 720), (1600, 900)):
            raw = cv2.resize(frame("recruit_current"), size)
            image = reference_image(raw)
            field = Field.read(image)
            self.assertEqual(field.gold, 5)
            self.assertEqual(len(field.shop), 4)
            self.assertTrue(all(440 <= x < 760 for x, _ in field.shop))
            self.assertFalse(field.board)
            self.assertFalse(field.hand)
            self.assertFalse(field.upgrade)  # 费用 6，只有 5 金币
            self.assertGreater(upgrade_score(image), 0.7)
            self.assertEqual(scale_coords(raw, HERO_POWER)[0],
                             (760, 550) if size[0] == 1280 else (950, 688))

    def test_upgrade_positive(self):
        img = frame("recruit_current")
        img[70:160, 470:550] = frame("tavern_upgrade_btn")
        self.assertAlmostEqual(upgrade_score(img), 1.0, places=4)
        self.assertTrue(Field.read(img).upgrade)

    def test_hand_count_is_not_playable_count(self):
        img = frame("recruit_current")
        img[550:] = frame("recruit_hand_area")
        result = Field.read(img)
        self.assertEqual((result.gold, result.hand_count, len(result.hand)), (4, 2, 2))
        inactive = Field.read(frame("combat_phase"))
        self.assertEqual(inactive.hand_count, 1)
        self.assertFalse(inactive.hand)

    def test_exclude_sidebar_and_detect_real_friendly(self):
        img = frame("recruit_current")
        img[335:475, 105:235] = frame("minion_frame")
        self.assertFalse(board_minions(img))
        img[335:475, 460:590] = frame("minion_frame")
        points = board_minions(img)
        self.assertEqual(len(points), 1)
        self.assertTrue(505 <= points[0][0] <= 555)


class RecruitTest(unittest.TestCase):
    def setUp(self):
        self.f = Field(5, ((454, 260),), (), (), False, False)
        self.turn = RecruitTurn(0)

    def test_purchase_then_play_then_stop(self):
        self.assertIsNone(self.turn.step(self.f, 0.1))
        self.assertEqual(self.turn.step(self.f, 1).name, "购买")
        after = replace(self.f, gold=2, hand=((543, 665),), hand_count=1)
        self.assertEqual(self.turn.step(after, 2).name, "出牌")
        self.assertEqual(self.turn.outcome, ("购买", True))
        played = replace(self.f, gold=2, board=((640, 388),))
        self.assertIsNone(self.turn.step(played, 3))
        self.assertEqual(self.turn.outcome, ("出牌", True))
        self.assertIsNone(self.turn.step(played, 4))
        self.assertTrue(self.turn.done)
        self.assertEqual(self.turn.steps, 2)

    def test_failed_card_does_not_block_another(self):
        cards = replace(self.f, gold=0, hand=((512, 650), (610, 650)), hand_count=2)
        self.assertEqual(self.turn.step(cards, 1).start, cards.hand[0])
        self.assertIsNone(self.turn.step(cards, 2))
        self.assertEqual(self.turn.step(cards, 4).start, cards.hand[1])
        self.assertIsNone(self.turn.step(cards, 7))

    def test_no_blind_retry(self):
        moves = [self.turn.step(self.f, t) for t in range(25)]
        self.assertEqual(sum(m is not None for m in moves), 1)
        self.assertTrue(self.turn.done)

    def test_unknown_gold_does_not_trigger_purchase_or_refresh(self):
        field = replace(self.f, gold=None, upgrade=True)
        for t in range(10):
            self.assertIsNone(self.turn.step(field, t))
        self.assertTrue(self.turn.done)

    def test_only_sell_when_both_limits_reached(self):
        full = replace(self.f, board=tuple((350+i*92, 390) for i in range(7)), hand_count=8)
        move = self.turn.step(full, 1)
        self.assertEqual((move.name, move.start), ("出售", full.board[-1]))
        self.assertIsNone(RecruitTurn(0).step(replace(full, board=full.board[:-1]), 1))

    def test_skill_once_even_when_unchanged(self):
        field = replace(self.f, gold=0, power=True)
        self.assertEqual(self.turn.step(field, 1).start, HERO_POWER)
        self.assertIsNone(self.turn.step(field, 5))


class ActionLoopTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.detector = PhaseDetector()
        cls.img = frame("recruit_current")

    def setUp(self):
        log = patch("bot.game_bot._log")
        log.start()
        self.addCleanup(log.stop)
        self.bot = BotAction(self.detector)
        self.ctrl = Mock()
        self.ctx = SimpleNamespace(tasker=SimpleNamespace(controller=self.ctrl, stopping=False))
        self.bot._phase_since = 0

    def ticks(self, phase, *times):
        for t in times:
            self.bot._tick(self.ctx, phase, self.img, t)

    def test_framework_callback_reuses_image(self):
        with patch("bot.game_bot.time.monotonic", side_effect=[0, 1, 2, 3, 5, 6]):
            for _ in range(6):
                result = self.detector.analyze(None, SimpleNamespace(image=self.img))
                args = SimpleNamespace(reco_detail=SimpleNamespace(best_result=result))
                self.bot.run(self.ctx, args)
        self.ctrl.post_screencap.assert_not_called()
        self.ctrl.post_swipe.assert_called_once()
        self.ctrl.post_click.assert_not_called()
        self.assertEqual(self.bot.stats.unverified, 1)
        self.assertEqual(self.bot.stats.errors, 0)
        self.assertTrue(self.bot._turn.done)

    def test_no_actions_on_loading_unknown_or_combat(self):
        self.ticks("unknown", 1, 2)
        self.ticks("loading", 3, 4)
        self.ticks("combat", 5, 6)
        self.ticks("recruit", 7)
        self.ctrl.post_click.assert_not_called()
        self.ctrl.post_swipe.assert_not_called()

    def test_new_lobby_resets_hero_without_end_screen(self):
        self.ticks("hero_select", 1, 2, 3.2)
        self.ticks("recruit", 4, 5)
        self.assertTrue(self.bot._hero_done)
        self.assertEqual(self.bot.turn_number, 1)
        self.ticks("bg_lobby", 6, 7)
        self.assertFalse(self.bot._hero_done)
        self.assertEqual(self.bot.turn_number, 0)
        self.ticks("hero_select", 8, 9)
        self.ctrl.post_click.assert_called_with(534, 300)

    def test_do_not_count_flicker_as_round_or_new_game(self):
        self.ticks("recruit", 0, 1, 2)
        self.ticks("loading", 3, 4)
        self.ticks("recruit", 5, 6)
        self.assertEqual(self.bot.turn_number, 1)
        self.ticks("combat", 7, 8)
        self.ticks("recruit", 9, 10)
        self.assertEqual(self.bot.turn_number, 2)
        self.ticks("game_end", 11, 12, 14)
        self.assertEqual(self.bot.stats.completed, 1)
        self.assertEqual(self.bot.turn_number, 0)

    def test_popup_requires_heading_and_later_confirmation(self):
        heading = SimpleNamespace(text="选择一个饰品", box=(442, 174, 160, 38))
        confirm = SimpleNamespace(text="确认", box=(600, 482, 80, 44))
        self.ctx.run_recognition_direct = Mock(side_effect=[
            SimpleNamespace(hit=True, filtered_results=[confirm]),
            SimpleNamespace(hit=True, filtered_results=[heading]),
            SimpleNamespace(hit=True, filtered_results=[heading, confirm]),
        ])
        self.ticks("recruit", 1, 2)
        self.ticks("unknown", 3, 4)
        self.ctrl.post_click.assert_not_called()
        self.ticks("unknown", 7, 10, 13)
        self.assertEqual(self.ctrl.post_click.call_count, 2)
        self.ctrl.post_click.assert_called_with(640, 504)
        self.ticks("recruit", 14, 15)
        self.assertIsNone(self.bot._popup)

    def test_missed_combat_requires_changed_shop_and_restored_gold(self):
        self.ticks("recruit", 0, 1, 2, 5, 6)
        self.assertTrue(self.bot._turn.done)
        self.ticks("loading", 7, 8)
        self.ticks("recruit", 24, 25)
        self.assertEqual(self.bot.turn_number, 1)
        self.ticks("loading", 26, 27)
        self.bot._last_shop = (np.zeros((12, 64, 3), np.uint8), 0)
        self.ticks("recruit", 40, 41)
        self.assertEqual(self.bot.turn_number, 2)

    def test_stop_interrupts_between_frames(self):
        self.ticks("recruit", 0, 1)
        self.ctx.tasker.stopping = True
        self.ticks("recruit", 2, 3)
        self.ctrl.post_swipe.assert_not_called()
        self.bot.reset_session()
        self.assertEqual(self.bot.stats.turns, 0)
        self.assertEqual(self.bot.last_phase, "unknown")


if __name__ == "__main__":
    unittest.main()
