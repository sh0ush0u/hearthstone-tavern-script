"""对局统计与微信报告。运行时长按单调时钟计算，日报按本机日期划分。"""
from dataclasses import dataclass, fields, replace
from datetime import datetime
import time

from . import notify


@dataclass
class Stats:
    turns: int = 0
    purchases: int = 0
    plays: int = 0
    completed: int = 0
    unverified: int = 0
    restarts: int = 0
    errors: int = 0
    emulator_restarts: int = 0
    settled: bool = False  # 重连回到同一结算画面时，仍只计一局。

    def summary(self):
        return (f"结算 {self.completed}  回合 {self.turns}  购买 {self.purchases}  "
                f"出牌 {self.plays}  未确认 {self.unverified}  游戏重启 {self.restarts}  "
                f"模拟器重启 {self.emulator_restarts}  错误 {self.errors}")

    def message(self, status, seconds, now):
        hours, remainder = divmod(max(0, int(seconds)), 3600)
        minutes, seconds = divmod(remainder, 60)
        return "<br>".join((
            status, f"累计运行 {hours} 小时 {minutes} 分 {seconds} 秒",
            f"完成对局 {self.completed} 局，招募 {self.turns} 回合",
            f"购买随从 {self.purchases} 次，打出手牌 {self.plays} 次",
            f"游戏重启 {self.restarts} 次，模拟器重启 {self.emulator_restarts} 次",
            f"操作未确认 {self.unverified} 次，异常 {self.errors} 次",
            f"统计时间 {now:%Y-%m-%d %H:%M:%S}",
        ))


class RunReports:
    """一次开始对应一份统计，设备重连时继续共用。日报累计本次开窗内的运行。"""

    def __init__(self):
        self.stats = Stats()
        self.started = None
        self._day = datetime.now().date()
        self._day_total = Stats()
        self._day_seconds = 0.0

    def start(self):
        now, clock = datetime.now(), time.monotonic()
        self._roll_day(now, clock)
        self.stats = Stats()
        self.started = self._segment_start = clock
        self._baseline = Stats()
        self._next_hour = 1

    def _accumulate(self, clock):
        snapshot = replace(self.stats)
        for field in fields(Stats):
            name = field.name
            if name == "settled":
                continue
            delta = getattr(snapshot, name) - getattr(self._baseline, name)
            setattr(self._day_total, name, getattr(self._day_total, name) + delta)
        self._day_seconds += max(0, clock - self._segment_start)
        self._baseline = snapshot
        self._segment_start = clock

    def _roll_day(self, now, clock):
        if now.date() <= self._day:
            return
        if self.started is not None:
            self._accumulate(clock)
        if self._day_seconds > 0:
            message = self._day_total.message(f"{self._day} 运行汇总", self._day_seconds, now)
            notify.send_alert("炉石传说每日统计", message, event="daily", throttle=False)
        self._day = now.date()
        self._day_total = Stats()
        self._day_seconds = 0.0

    def tick(self, status):
        now, clock = datetime.now(), time.monotonic()
        self._roll_day(now, clock)
        if self.started is None:
            return
        elapsed = clock - self.started
        hours = int(elapsed // 3600)
        if hours >= self._next_hour:
            # 系统休眠后只发最新汇总，不补发一串过期报告。
            self._next_hour = hours + 1
            notify.send_alert("炉石传说每小时报告", self.stats.message(status, elapsed, now),
                              event="hourly", throttle=False)

    def finish(self, scheduled):
        if self.started is None:
            return
        now, clock = datetime.now(), time.monotonic()
        self._roll_day(now, clock)
        self._accumulate(clock)
        elapsed = clock - self.started
        self.started = None
        if scheduled:
            notify.send_alert("定时挂机结束", self.stats.message("定时任务已停止", elapsed, now),
                              event="scheduled_end", throttle=False)
