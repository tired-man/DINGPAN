"""Asia/Shanghai timezone enforcement and A-share trading session helpers.

All trading-window logic, scheduler triggers, log timestamps, and database
timestamps MUST use Asia/Shanghai rather than host-default UTC.
"""

from __future__ import annotations

import os
import time as _time
from datetime import date, datetime, time, timedelta
from enum import Enum
from zoneinfo import ZoneInfo

SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")


def enforce_shanghai_timezone() -> None:
    """Force process-level TZ=Asia/Shanghai so stdlib calls default to CST."""
    os.environ["TZ"] = "Asia/Shanghai"
    if hasattr(_time, "tzset"):
        _time.tzset()


enforce_shanghai_timezone()


class TradingPhase(str, Enum):
    NON_TRADING_DAY = "non_trading_day"
    PRE_MARKET = "pre_market"
    AUCTION_CANCELABLE = "auction_cancelable_915_920"
    AUCTION_LOCKED = "auction_locked_920_925"
    AUCTION_SETTLE = "auction_settle_925_930"
    MORNING_CONTINUOUS = "morning_continuous"
    LUNCH_BREAK = "lunch_break"
    AFTERNOON_CONTINUOUS = "afternoon_continuous"
    CLOSING_AUCTION = "closing_auction_1457_1500"
    POST_MARKET = "post_market"


# Major Chinese statutory market closures (extensible; weekends handled automatically)
CN_STATIC_HOLIDAYS: set[date] = {
    # 2025
    date(2025, 1, 1),
    date(2025, 1, 28), date(2025, 1, 29), date(2025, 1, 30), date(2025, 1, 31),
    date(2025, 2, 3), date(2025, 2, 4),
    date(2025, 4, 4),
    date(2025, 5, 1), date(2025, 5, 2), date(2025, 5, 5),
    date(2025, 6, 2),
    date(2025, 10, 1), date(2025, 10, 2), date(2025, 10, 3),
    date(2025, 10, 6), date(2025, 10, 7), date(2025, 10, 8),
    # 2026
    date(2026, 1, 1), date(2026, 1, 2),
    date(2026, 2, 16), date(2026, 2, 17), date(2026, 2, 18),
    date(2026, 2, 19), date(2026, 2, 20), date(2026, 2, 23),
    date(2026, 4, 6),
    date(2026, 5, 1), date(2026, 5, 4), date(2026, 5, 5),
    date(2026, 6, 19),
    date(2026, 9, 25),
    date(2026, 10, 1), date(2026, 10, 2), date(2026, 10, 5),
    date(2026, 10, 6), date(2026, 10, 7),
    # 2027 (statutory CN exchange closure baseline; overridden if exchange calendar synced)
    date(2027, 1, 1),
    date(2027, 2, 5), date(2027, 2, 8), date(2027, 2, 9),
    date(2027, 2, 10), date(2027, 2, 11), date(2027, 2, 12),
    date(2027, 4, 5),
    date(2027, 5, 3), date(2027, 5, 4), date(2027, 5, 5),
    date(2027, 6, 9),
    date(2027, 9, 15),
    date(2027, 10, 1), date(2027, 10, 4), date(2027, 10, 5),
    date(2027, 10, 6), date(2027, 10, 7),
    # 2028
    date(2028, 1, 3),
    date(2028, 1, 25), date(2028, 1, 26), date(2028, 1, 27),
    date(2028, 1, 28), date(2028, 1, 31), date(2028, 2, 1),
    date(2028, 4, 4),
    date(2028, 5, 1), date(2028, 5, 2), date(2028, 5, 3),
    date(2028, 5, 29),
    date(2028, 10, 2), date(2028, 10, 3), date(2028, 10, 4),
    date(2028, 10, 5), date(2028, 10, 6),
}

# Dynamically synced exchange open days (populated when live calendar sync succeeds)
_DYNAMIC_TRADING_DAYS: set[date] = set()
_DYNAMIC_CALENDAR_RANGE: tuple[date, date] | None = None


def register_exchange_trading_days(days: list[date] | set[date]) -> int:
    """Register authoritative exchange trading calendar dates for accurate holiday handling."""
    global _DYNAMIC_TRADING_DAYS, _DYNAMIC_CALENDAR_RANGE
    cleaned = {d for d in days if isinstance(d, date)}
    if not cleaned:
        return 0
    _DYNAMIC_TRADING_DAYS = cleaned
    _DYNAMIC_CALENDAR_RANGE = (min(cleaned), max(cleaned))
    return len(cleaned)


def now_shanghai() -> datetime:
    """Return current timezone-aware datetime in Asia/Shanghai."""
    return datetime.now(SHANGHAI_TZ)


def today_shanghai() -> date:
    """Return current date in Asia/Shanghai."""
    return now_shanghai().date()


def to_shanghai(dt: datetime | None) -> datetime | None:
    """Normalize a datetime to timezone-aware Asia/Shanghai."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=SHANGHAI_TZ)
    return dt.astimezone(SHANGHAI_TZ)


def is_trading_day(d: date | None = None) -> bool:
    """Return True if d is a trading day (dynamic exchange calendar first, else weekday & static holidays)."""
    target = d or today_shanghai()
    if _DYNAMIC_CALENDAR_RANGE is not None:
        lo, hi = _DYNAMIC_CALENDAR_RANGE
        if lo <= target <= hi:
            return target in _DYNAMIC_TRADING_DAYS
    if target.weekday() >= 5:
        return False
    if target in CN_STATIC_HOLIDAYS:
        return False
    return True


def is_closing_auction_available(trade_date: date, dt: datetime | None = None) -> bool:
    """Return True only if closing auction (14:57-15:00) data can legitimately exist for `trade_date`."""
    cur = to_shanghai(dt) if dt is not None else now_shanghai()
    assert cur is not None
    if trade_date < cur.date():
        return True
    if trade_date > cur.date():
        return False
    return cur.time() >= time(14, 57)


def prev_trading_day(d: date | None = None) -> date:
    """Return the most recent trading day strictly before d."""
    cur = (d or today_shanghai()) - timedelta(days=1)
    while not is_trading_day(cur):
        cur -= timedelta(days=1)
    return cur


def latest_trading_day(d: date | None = None) -> date:
    """Return d if it is a trading day, otherwise the previous trading day."""
    cur = d or today_shanghai()
    while not is_trading_day(cur):
        cur -= timedelta(days=1)
    return cur


def next_trading_day(d: date | None = None) -> date:
    """Return the next trading day strictly after d."""
    cur = (d or today_shanghai()) + timedelta(days=1)
    while not is_trading_day(cur):
        cur += timedelta(days=1)
    return cur


def recent_trading_days(count: int, end_date: date | None = None) -> list[date]:
    """Return the last `count` trading days up to and including `end_date` in ascending order."""
    days: list[date] = []
    cur = latest_trading_day(end_date)
    while len(days) < count:
        if is_trading_day(cur):
            days.append(cur)
        cur -= timedelta(days=1)
    days.reverse()
    return days


def get_trading_phase(dt: datetime | None = None) -> TradingPhase:
    """Classify an Asia/Shanghai timestamp into A-share trading session phase."""
    cur = to_shanghai(dt) if dt is not None else now_shanghai()
    assert cur is not None
    if not is_trading_day(cur.date()):
        return TradingPhase.NON_TRADING_DAY

    t = cur.time()
    if t < time(9, 15):
        return TradingPhase.PRE_MARKET
    if time(9, 15) <= t < time(9, 20):
        return TradingPhase.AUCTION_CANCELABLE
    if time(9, 20) <= t < time(9, 25):
        return TradingPhase.AUCTION_LOCKED
    if time(9, 25) <= t < time(9, 30):
        return TradingPhase.AUCTION_SETTLE
    if time(9, 30) <= t <= time(11, 30):
        return TradingPhase.MORNING_CONTINUOUS
    if time(11, 30) < t < time(13, 0):
        return TradingPhase.LUNCH_BREAK
    if time(13, 0) <= t < time(14, 57):
        return TradingPhase.AFTERNOON_CONTINUOUS
    if time(14, 57) <= t <= time(15, 0):
        return TradingPhase.CLOSING_AUCTION
    return TradingPhase.POST_MARKET


def is_active_market_window(dt: datetime | None = None) -> bool:
    """True during active auction or continuous trading windows (9:15–11:30, 13:00–15:00)."""
    phase = get_trading_phase(dt)
    return phase in {
        TradingPhase.AUCTION_CANCELABLE,
        TradingPhase.AUCTION_LOCKED,
        TradingPhase.AUCTION_SETTLE,
        TradingPhase.MORNING_CONTINUOUS,
        TradingPhase.AFTERNOON_CONTINUOUS,
        TradingPhase.CLOSING_AUCTION,
    }


def trading_phase_label(phase: TradingPhase) -> str:
    """Human-readable Chinese label for trading session phase."""
    return {
        TradingPhase.NON_TRADING_DAY: "休市（非交易日）",
        TradingPhase.PRE_MARKET: "盘前准备",
        TradingPhase.AUCTION_CANCELABLE: "早盘竞价·可撤单(9:15-9:20)",
        TradingPhase.AUCTION_LOCKED: "早盘竞价·不可撤单(9:20-9:25)",
        TradingPhase.AUCTION_SETTLE: "早盘竞价定盘(9:25-9:30)",
        TradingPhase.MORNING_CONTINUOUS: "早盘连续竞价",
        TradingPhase.LUNCH_BREAK: "午间休市",
        TradingPhase.AFTERNOON_CONTINUOUS: "午盘连续竞价",
        TradingPhase.CLOSING_AUCTION: "尾盘集合竞价(14:57-15:00)",
        TradingPhase.POST_MARKET: "已收盘",
    }[phase]
