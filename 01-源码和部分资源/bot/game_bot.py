"""游戏循环。复用识别帧，依据后续画面确认操作是否生效。"""
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import sys
import time

import cv2
from maa.custom_action import CustomAction
from maa.pipeline import JOCR

from . import screen_regions as pos
from . import navigation, notify
from .phase_detector import PhaseDetector
from .playfield import Field
from .recruit import Move, RecruitTurn
from .reports import Stats
from .version import VERSION

PACKAGE = "com.blizzard.wtcg.hearthstone"
GAME_PHASES = {"main_menu", "mode_select", "bg_lobby", "hero_select", "recruit", "combat", "game_end", "journal"}
MENU_PAGES = {"mode_select", "bg_lobby", "other_modes", "journal"}
NAVIGATION = {
    "main_menu": Move("点击开始", pos.MAIN_MENU),
    "game_end": Move("退出结算", pos.GAME_END_TAP),
}
_logger = logging.getLogger("mtb.actions")
_logger.propagate = False


def record_log(message):
    if not _logger.handlers:
        base = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1]
        try:
            path = base / ".maa" / "actions.log"
            path.parent.mkdir(parents=True, exist_ok=True)
            handler = RotatingFileHandler(path, maxBytes=2_000_000, backupCount=3, encoding="utf-8")
            handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
        except OSError:
            handler = logging.NullHandler()
        _logger.setLevel(logging.INFO)
        _logger.addHandler(handler)
    _logger.info(message)


def _log(message):
    record_log(message)
    print(message)


class BotAction(CustomAction):
    def __init__(self, detector=None):
        super().__init__()
        self.detector = detector if detector is not None else PhaseDetector()
        self.reset_session()

    def reset_session(self):
        """用户再次点击开始时，清空前一次任务的计时、操作与恢复状态。"""
        self.stats = Stats()
        self.detector.last_image = None
        self.last_phase = "unknown"
        self._candidate = None
        self._frames = 0
        self._last_known = None
        self._offline_count = 0
        self.recovery_notice = None
        self._last_ok_time = time.time()
        self.last_frame_at = time.monotonic()
        self._phase_since = time.monotonic()
        self._warned = False
        self._restart_deadline = None
        self._next_action = self._next_popup_scan = 0.0
        self._nav_attempts = 0
        self._back_attempts = 0
        self._journal_returns = 0
        self._next_menu_scan = 0.0
        self._quest = None
        self._quest_due = False
        self._reset_match()

    def _reset_match(self):
        self.turn_number = 0
        self._turn = None
        self._last_shop = None
        self._left_shop_at = None
        self._hero_step = 0
        self._hero_done = False
        self._popup = None
        self._popup_attempts = 0

    def _record_connection(self, img, now=None):
        if img is None or not img.size:
            self._offline_count += 1
            if self._offline_count == 3:
                self.stats.errors += 1
                last = time.strftime("%H:%M:%S", time.localtime(self._last_ok_time))
                _log(f"[掉线] 连续三次截图失败，上次正常时间 {last}")
                self.recovery_notice = "截图连接已恢复"
                self._candidate = None
                notify.send_alert("掉线", f"Bot 与模拟器断开，最后活跃 {last}", event="offline")
            return False
        self._offline_count = 0
        self._last_ok_time = time.time()
        self.last_frame_at = time.monotonic() if now is None else now
        return True

    def _capture(self, ctrl):
        try:
            job = ctrl.post_screencap().wait()
            return job.get() if job.succeeded else None
        except Exception:
            return None

    def _check_adb_alive(self, ctrl):
        return self._record_connection(self._capture(ctrl))

    def run(self, context, argv):
        if context.tasker.stopping:
            return True
        now = time.monotonic()
        try:
            # 共享 detector 在本轮 analyze 中保存了控制器传来的 BGR 帧。
            # 消费后立即清空，不能把旧图用于下一次操作。
            img, self.detector.last_image = self.detector.last_image, None
            if img is None:
                img = self._capture(context.tasker.controller)
                phase = self.detector.detect(img)
            else:
                detail = argv.reco_detail.best_result if argv.reco_detail else None
                data = getattr(detail, "detail", None)
                phase = data.get("phase", "unknown") if isinstance(data, dict) else self.detector.detect(img)
            if not self._record_connection(img, now):
                if self._restart_deadline is not None and now >= self._restart_deadline:
                    self._restart_failed("等待启动画面时截图失败", now)
                return True
            self._tick(context, phase, img, now)
        except Exception as exc:
            if self._restart_deadline is not None:
                self._restart_failed(type(exc).__name__, now)
            else:
                self.stats.errors += 1
                if self.stats.errors <= 3 or self.stats.errors % 30 == 0:
                    _log(f"[异常] {type(exc).__name__} {str(exc)[:160]}")
                self._next_action = now + 2.0
        return True

    def _tick(self, context, phase, img, now):
        target = None
        # 换肤菜单、误入的其他模式可能没有整页模板。只在启动和导航阶段探测。
        if (phase == "unknown" and self._last_known in
                (None, "main_menu", "mode_select", "other_modes", "bg_lobby", "game_end", "journal")
                and now >= self._next_menu_scan and not context.tasker.stopping
                and hasattr(context, "run_recognition_direct")):
            target = navigation.locate(img, context.run_recognition_direct)
            if target:
                phase = target.page
            else:
                self._next_menu_scan = now + 3.0
        if phase != self._candidate:
            self._candidate = phase
            self._frames = 1
        else:
            self._frames += 1

        # 重启命令返回后还需要两帧已知游戏画面，才算真正恢复。
        if self._restart_deadline is not None:
            if self._frames >= 2 and phase in GAME_PHASES:
                self._restart_deadline = None
                self.stats.restarts += 1
                self._phase_since = now
                _log(f"[重启] 已确认游戏画面 {phase}")
                self.recovery_notice = None
                if not context.tasker.stopping:
                    notify.send_alert("卡住重启", f"游戏画面已恢复，阶段 {phase}，v{VERSION}",
                                      event="recovery")
            elif now >= self._restart_deadline:
                self._restart_failed("等待游戏画面超时", now)
            return
        h, w = img.shape[:2]
        if h < 180 or abs(w / h - 16 / 9) > 0.05 or context.tasker.stopping:
            return
        if self.recovery_notice and self._frames >= 2 and phase in GAME_PHASES:
            notice, self.recovery_notice = self.recovery_notice, None
            notify.send_alert("自动恢复成功", f"{notice}，已确认游戏画面，v{VERSION}", event="recovery")
        if self._frames >= 2 and phase != self.last_phase:
            self._enter_phase(phase, now, img)

        # 加载画面和未知画面反复交替，不代表游戏有进展。
        elapsed = now - self._phase_since
        if elapsed >= 300:
            self._restart_game(context, now)
            return
        if self._frames < 2 or now < self._next_action:
            return
        if elapsed >= 120 and not self._warned:
            self._warned = True
            _log(f"[卡住] {phase} 已持续 120 秒，复查画面")
            self._nav_attempts = 0
            if phase == "hero_select":
                self._hero_step = 0

        if phase == "unknown":
            if self._last_known in ("recruit", "hero_select", "combat"):
                self._check_choice(context, img, now)
            return
        if phase in ("combat", "loading"):
            return
        if phase in MENU_PAGES or phase in NAVIGATION:
            if phase in MENU_PAGES:
                self._navigate(context, phase, img, target, now)
            elif self._nav_attempts < 3:
                self._nav_attempts += 1
                self._next_action = now + 2.0
                self._execute(context, img, NAVIGATION[phase])
            return
        if phase == "hero_select" and not self._hero_done and self._hero_step < 4:
            selecting = self._hero_step % 2 == 0
            move = (Move("选择第二个英雄", pos.HERO_SELECT_SECOND) if selecting
                    else Move("确认英雄", pos.HERO_CONFIRM_BTN))
            self._next_action = now + (1.0 if selecting else 3.0)
            if self._execute(context, img, move):
                self._hero_step += 1
            else:
                self._hero_step = 4
        elif phase == "recruit":
            self._recruit(context, img, now)

    def _navigate(self, context, phase, img, target, now):
        """截图可能早于开门动画结束。发送点击前，再从设备取一帧复查。"""
        if self._nav_attempts >= 3 or (phase == "journal" and self._journal_returns >= 2):
            return
        self._next_action = now + 2.0
        recognize = getattr(context, "run_recognition_direct", None)
        if recognize is None:
            _log("[导航] 本地 OCR 不可用，已暂停菜单点击")
            return
        first = target or navigation.locate(img, recognize, phase)
        # 其他模式与大厅可能共用按钮和边框，只允许明确的标题触发返回。
        if first and first.page == "other_modes":
            phase = first.page
            if self._back_attempts >= 2:
                return
        if not first or first.page != phase:
            _log(f"[导航] {phase} 文字或位置未确认，跳过点击")
            return
        if context.tasker.stopping:
            return
        fresh = self._capture(context.tasker.controller)
        if fresh is None or fresh.shape != img.shape or context.tasker.stopping:
            return
        second = navigation.locate(fresh, recognize, phase)
        if not first.agrees(second):
            _log("[导航] 画面发生变化，取消本次点击")
            return
        if context.tasker.stopping:
            return
        if self._quest_due and phase in ("bg_lobby", "mode_select"):
            self._quest_due = False
            self._quest.do_reroll(context.tasker.controller, context=context)
            self._candidate = None
            return
        self._nav_attempts += 1
        if phase == "journal":
            self._journal_returns += 1
        elif phase == "other_modes":
            self._back_attempts += 1
        elif phase == "bg_lobby":
            self._back_attempts = 0
        self._next_action = now + (6.0 if phase == "bg_lobby" else 3.0)
        self._execute(context, fresh, Move(second.label, second.point))

    def _enter_phase(self, phase, now, img):
        previous = self._last_known
        _log(f"[阶段] {self.last_phase} → {phase}")
        if self.last_phase == "recruit" and phase != "recruit":
            self._left_shop_at = now
        self.last_phase = phase
        if phase not in GAME_PHASES and phase != "other_modes":
            return

        self._popup = None
        self._popup_attempts = 0
        if phase != previous:
            self._phase_since = now
            self._warned = False
            self._nav_attempts = 0
            self._next_action = now
        if phase in ("hero_select", "recruit", "combat"):
            self.stats.settled = False
        if phase in ("bg_lobby", "mode_select", "main_menu") and phase != previous:
            self._journal_returns = 0
            # 对局结算偶尔被动画遮挡。回到大厅也标记为一局结束。
            self._reset_match()
        elif phase == "hero_select" and previous != "hero_select":
            self._reset_match()
        elif phase in ("combat", "recruit"):
            if previous == "hero_select" and self._hero_step >= 2:
                self._hero_done = True
                _log("[英雄] 已确认进入对局")
            if phase == "combat":
                self._turn = None
            elif self._turn is None or self._new_shop_after_gap(img, now):
                self._phase_since = now
                self._warned = False
                self._last_shop = None
                self.turn_number += 1
                self.stats.turns += 1
                self._turn = RecruitTurn(now)
                self._popup_attempts = 0
                _log(f"[回合 {self.turn_number}] 招募开始")
        elif phase == "game_end" and not self.stats.settled:
            self.stats.settled = True
            self.stats.completed += 1
            _log(f"[结算] {self.stats.summary()}")
            notify.send_alert("酒馆战棋对局结束",
                              f"本次运行完成第 {self.stats.completed} 局<br>"
                              f"本局识别到 {self.turn_number} 个招募回合<br>"
                              f"累计购买 {self.stats.purchases} 次，出牌 {self.stats.plays} 次<br>"
                              f"结算时间 {time.strftime('%Y-%m-%d %H:%M:%S')}",
                              event="match_end", throttle=False)
            self._reset_match()
            if self._quest is None:
                from .quest_reroll import QuestReroll
                self._quest = QuestReroll()
            self._quest_due = self._quest.should_check()
        self._last_known = phase

    def _new_shop_after_gap(self, img, now):
        """漏掉战斗时，用离开时长、商店变化、金币恢复三项共同确认下一回合。"""
        if (self._left_shop_at is None or now - self._left_shop_at < 12
                or self._last_shop is None or not self._turn.done):
            return False
        frame = pos.reference_image(img)
        old, gold = self._last_shop
        new_gold = Field.read(frame).gold
        if gold is None or new_gold is None or new_gold <= gold:
            return False
        new = cv2.resize(frame[210:312, 326:960], (64, 12))
        return cv2.absdiff(new, old).mean() > 14

    def _execute(self, context, img, move):
        if context.tasker.stopping:
            return False
        ctrl = context.tasker.controller
        if move.end is None:
            start, = pos.scale_coords(img, move.start)
            job = ctrl.post_click(*start)
        else:
            start, end = pos.scale_coords(img, move.start, move.end)
            job = ctrl.post_swipe(*start, *end, 500)
        ok = job.wait().succeeded
        if not ok:
            self.stats.errors += 1
        _log(f"[{move.name}] {start} " + ("已发送" if ok else "控制器执行失败"))
        return ok

    def _recruit(self, context, img, now):
        turn = self._turn
        if not turn or turn.done or now < turn.ready_at:
            return
        frame = pos.reference_image(img)
        field = Field.read(frame)
        move = turn.step(field, now)
        if turn.outcome:
            name, ok = turn.outcome
            if ok:
                self._phase_since = now
                self._warned = False
            if not ok:
                self.stats.unverified += 1
                _log(f"[{name}] 未看到预期变化，跳过本次操作")
            elif name == "购买":
                self.stats.purchases += 1
            elif name == "出牌":
                self.stats.plays += 1
        if move:
            _log(f"[回合 {self.turn_number}] 金币 {field.gold if field.gold is not None else '未知'}"
                 f" 手牌 {field.hand_count} 可出 {len(field.hand)} 场上 {len(field.board)}")
            if not self._execute(context, img, move):
                turn.pending = None
                turn.done = True
        if turn.done:
            self._last_shop = (cv2.resize(frame[210:312, 326:960], (64, 12)), field.gold)
            _log(f"[回合 {self.turn_number}] 招募结束，操作 {turn.steps} 次，"
                 f"耗时 {now-turn.started:.1f} 秒，金币 {field.gold if field.gold is not None else '未知'}")

    def _check_choice(self, context, img, now):
        """空白、加载或未识别画面均不盲点。只处理能读出明确标题的游戏选择框。"""
        if now < self._next_popup_scan or self._popup_attempts >= 3:
            return
        self._next_popup_scan = now + 3.0
        frame = pos.reference_image(img)
        if cv2.meanStdDev(frame[50:270:4, 300:980:4])[1].max() < 15:
            return
        result = context.run_recognition_direct("OCR", JOCR(
            expected=["选择.*饰品", "选择.*宝藏", "发现一", "选择一张", "^确认$"],
            threshold=0.78, roi=(265, 40, 750, 555)), frame)
        if not result or not result.hit:
            return
        heading, confirm = None, None
        for match in result.filtered_results:
            x, y, w, h = match.box
            if y < 255 and any(word in match.text for word in ("饰品", "宝藏", "发现", "选择一张")):
                heading = match.text
            if match.text == "确认" and 450 <= y <= 590 and 520 <= x <= 720:
                confirm = (x + w // 2, y + h // 2)
        if not heading:
            return
        if self._popup == heading:
            if confirm is None:
                return
            move = Move("确认选择", confirm)
            self._popup_attempts = 3
        else:
            move = Move("选择饰品" if "饰品" in heading else "发现", (552, 360))
            self._popup = heading
            self._popup_attempts += 1
        self._execute(context, img, move)

    def _restart_failed(self, reason, now):
        self._restart_deadline = None
        self._phase_since = now
        self._warned = False
        self.stats.errors += 1
        _log(f"[重启] 失败，{reason}")
        notify.send_alert("重启失败", f"游戏未确认恢复，{reason}，v{VERSION}", event="stuck")

    def _restart_game(self, context, now):
        """不依赖 adb.exe 路径和 Activity 名。成功通知由后续识别帧触发。"""
        ctrl = context.tasker.controller
        self._phase_since = now
        self._warned = False
        if context.tasker.stopping:
            return
        _log("[重启] 阶段已持续 300 秒，请求重启")
        notify.send_alert("游戏卡住", "已持续 5 分钟没有有效进展，正在尝试重启游戏。", event="stuck")
        try:
            if not ctrl.post_stop_app(PACKAGE).wait().succeeded:
                self._restart_failed("关闭游戏失败", now)
                return
            if context.tasker.stopping:
                return
            if not ctrl.post_start_app(PACKAGE).wait().succeeded:
                self._restart_failed("启动命令失败", now)
                return
        except Exception as exc:
            self._restart_failed(type(exc).__name__, now)
            return
        self._restart_deadline = now + 120
        self._reset_match()
        self._candidate = self._last_known = None
        self.last_phase = "unknown"
        self._nav_attempts = self._back_attempts = self._journal_returns = 0
        self._next_menu_scan = 0.0
        _log("[重启] 等待识别游戏画面")
