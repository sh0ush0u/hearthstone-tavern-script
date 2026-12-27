"""招募回合按截图推进。每帧最多发出一个操作，不根据按钮相似度推断金币。"""
from dataclasses import dataclass

from .playfield import Field
from .screen_regions import BUY_TO, PLAY_TO, SELL_TO, TAVERN_UPGRADE, TAVERN_REFRESH, HERO_POWER


@dataclass(frozen=True)
class Move:
    name: str
    start: tuple[int, int]
    end: tuple[int, int] | None = None


def _confirmed(move, before, after):
    gold_changed = (before.gold is not None and after.gold is not None
                    and before.gold != after.gold)
    if move.name == "购买":
        return (gold_changed and after.gold < before.gold) or after.hand_count > before.hand_count
    if move.name == "出牌":
        return after.hand_count < before.hand_count or len(after.board) > len(before.board)
    if move.name == "出售":
        return gold_changed and after.gold > before.gold and len(after.board) < len(before.board)
    if move.name == "升级":
        return gold_changed or not after.upgrade
    if move.name == "技能":
        return gold_changed or not after.power
    return gold_changed  # 刷新


class RecruitTurn:
    """对同一回合的失败动作不再盲重试。给入场、购买和出牌动画预留时间。"""
    MAX_MOVES = 14
    MAX_SECONDS = 40

    def __init__(self, now):
        self.started = now
        self.ready_at = now + 1.0
        self.pending = None
        self.previous = None
        self.last_sent = now
        self.once = set()
        self.blocked = set()
        self.failed_cards = set()
        self.steps = self.idle = 0
        self.done = False
        self.outcome = None

    def _choose(self, field: Field):
        if field.hand and len(field.board) < 7:
            for card in field.hand:
                # 当前手牌不变时，同一张失败的牌不再拖拽。允许尝试其他牌。
                key = (field.hand_count, card[0] // 20)
                if key not in self.failed_cards:
                    target = field.board[-1] if field.board else PLAY_TO
                    return Move("出牌", card, target)
        if field.upgrade and "升级" not in self.once and field.gold is not None:
            return Move("升级", TAVERN_UPGRADE)
        if field.hand_count >= 8 and len(field.board) == 7 and "出售" not in self.once:
            return Move("出售", field.board[-1], SELL_TO)
        if (field.gold is not None and field.gold >= 3 and field.shop
                and max(field.hand_count, len(field.hand)) < 8 and "购买" not in self.blocked):
            return Move("购买", field.shop[0], BUY_TO)
        if field.power and "技能" not in self.once:
            return Move("技能", HERO_POWER)
        if (field.gold is not None and field.gold >= 4 and not field.shop
                and "刷新" not in self.once and not self.blocked):
            return Move("刷新", TAVERN_REFRESH)
        return None

    def step(self, field, now):
        self.outcome = None
        if self.done or now < self.ready_at:
            return None
        if self.pending:
            confirmed = _confirmed(self.pending, self.previous, field)
            if not confirmed and now - self.last_sent < 2.4:
                return None
            self.outcome = (self.pending.name, confirmed)
            if not confirmed:
                if self.pending.name == "出牌":
                    self.failed_cards.add((self.previous.hand_count, self.pending.start[0] // 20))
                else:
                    self.blocked.add(self.pending.name)
            elif self.pending.name in ("购买", "出牌", "出售"):
                self.failed_cards.clear()
            self.pending = None
        if self.steps >= self.MAX_MOVES or now - self.started >= self.MAX_SECONDS:
            self.done = True
            return None
        move = self._choose(field)
        if move is None:
            self.idle += 1
            self.done = self.idle >= (4 if field.gold is None else 2)
            return None
        self.idle = 0
        self.steps += 1
        self.once.add(move.name)
        self.pending, self.previous = move, field
        self.last_sent = now
        self.ready_at = now + 0.9
        return move
