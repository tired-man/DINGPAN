"""Call Auction Quantitative Engine (9:15-9:25 morning auction & 14:57-15:00 closing auction).

Outputs:
- Full-market morning auction regime: 超预期一致 / 良性分歧 / 弱势低于预期 / 核按钮恐慌
- Per-stock auction metrics: gap_pct, pre_drop_flag, late_surge_flag, auction_amt_ratio,
  closing_auction_dev, and human-readable anomaly tags.
"""

from __future__ import annotations

from datetime import date
from typing import Any


def classify_market_auction_regime(stats: dict[str, Any]) -> str:
    """Classify full-market 9:25 auction mood into 4 canonical labels."""
    prev_gap = float(stats.get("prev_limit_up_avg_gap") or 0.0)
    limit_up = int(stats.get("auction_limit_up_count") or 0)
    limit_down = int(stats.get("auction_limit_down_count") or 0)
    high_open = float(stats.get("high_open_ratio") or 50.0)

    if limit_down >= 12 or prev_gap <= -2.2 or high_open <= 24.0:
        return "核按钮恐慌"
    if prev_gap >= 2.8 and high_open >= 55.0 and limit_up >= 12 and limit_down <= 3:
        return "超预期一致"
    if prev_gap >= 0.3 and high_open >= 38.0 and limit_down <= 8:
        return "良性分歧"
    return "弱势低于预期"


def analyze_stock_auction_ticks(
    symbol: str,
    name: str,
    trade_date: date,
    ticks: list[dict[str, Any]],
    prev_day_amount: float | None = None,
    auction_source: str | None = None,
) -> dict[str, Any]:
    """Compute quantitative morning auction features from 9:15-9:25 ticks."""
    if not ticks:
        return {
            "trade_date": trade_date,
            "symbol": symbol,
            "name": name,
            "pre_close": None,
            "open_price": None,
            "gap_pct": None,
            "auction_volume": None,
            "auction_amount": None,
            "prev_day_amount": prev_day_amount,
            "auction_amt_ratio": None,
            "peak_915_920_pct": None,
            "price_920": None,
            "price_925": None,
            "pre_drop_flag": None,
            "late_surge_flag": None,
            "auction_tag": "暂无竞价数据",
            "auction_source": None,
        }

    ordered = sorted(ticks, key=lambda t: str(t.get("tick_time", "")))
    pre_close = float(ordered[0].get("pre_close") or ordered[0].get("price") or 0.0)

    cancelable = [t for t in ordered if str(t.get("tick_time", "")) < "09:20:00"]
    locked = [t for t in ordered if str(t.get("tick_time", "")) >= "09:20:00"]

    final_tick = locked[-1] if locked else ordered[-1]
    price_925 = float(final_tick["price"])
    gap_pct = round((price_925 / pre_close - 1.0) * 100.0, 2) if pre_close > 0 else float(final_tick.get("pct_chg", 0.0))

    peak_915_920_pct: float | None = None
    if cancelable:
        peak_915_920_pct = round(max(float(t.get("pct_chg", 0.0)) for t in cancelable), 2)

    price_920: float | None = None
    pct_920: float | None = None
    if locked:
        price_920 = float(locked[0]["price"])
        pct_920 = float(locked[0].get("pct_chg", 0.0))
    elif cancelable:
        price_920 = float(cancelable[-1]["price"])
        pct_920 = float(cancelable[-1].get("pct_chg", 0.0))

    # Detect 9:19:50 fake-high cancel drop (pre_drop_flag)
    pre_drop_flag = False
    if peak_915_920_pct is not None and pct_920 is not None:
        drop_at_920 = peak_915_920_pct - pct_920
        drop_to_925 = peak_915_920_pct - gap_pct
        if (peak_915_920_pct >= 3.0 and drop_at_920 >= 1.8) or (peak_915_920_pct >= 4.0 and drop_to_925 >= 2.2):
            pre_drop_flag = True

    # Detect 9:23-9:25 late surge or nuclear dump (late_surge_flag)
    late_surge_flag = False
    late_drop_flag = False
    anchor_923 = None
    for t in locked:
        if str(t.get("tick_time", "")) <= "09:23:05":
            anchor_923 = t
    if anchor_923 is not None:
        delta_late = gap_pct - float(anchor_923.get("pct_chg", 0.0))
        if delta_late >= 1.2:
            late_surge_flag = True
        elif delta_late <= -1.2:
            late_drop_flag = True

    auction_volume = float(final_tick.get("volume") or 0.0)
    auction_amount = float(final_tick.get("amount") or 0.0)
    auction_amt_ratio: float | None = None
    if prev_day_amount and prev_day_amount > 0 and auction_amount > 0:
        auction_amt_ratio = round(auction_amount / prev_day_amount * 100.0, 2)

    # Human-readable tag
    tags: list[str] = []
    if pre_drop_flag:
        tags.append("9:20撤单诱多")
    if late_surge_flag:
        tags.append("9:23后尾段抢筹")
    elif late_drop_flag or gap_pct <= -4.0:
        tags.append("竞价核按钮")
    if not tags:
        if gap_pct >= 3.0:
            tags.append("强势高开")
        elif gap_pct >= 0.8:
            tags.append("温和承接高开")
        elif gap_pct <= -1.5:
            tags.append("低开承压")
        else:
            tags.append("平开博弈")

    src = auction_source or str(final_tick.get("data_source") or "mock")
    return {
        "trade_date": trade_date,
        "symbol": symbol,
        "name": name,
        "pre_close": round(pre_close, 4) if pre_close else None,
        "open_price": round(price_925, 4),
        "gap_pct": gap_pct,
        "auction_volume": round(auction_volume, 2),
        "auction_amount": round(auction_amount, 2),
        "prev_day_amount": round(prev_day_amount, 2) if prev_day_amount else None,
        "auction_amt_ratio": auction_amt_ratio,
        "peak_915_920_pct": peak_915_920_pct,
        "price_920": round(price_920, 4) if price_920 is not None else None,
        "price_925": round(price_925, 4),
        "pre_drop_flag": pre_drop_flag,
        "late_surge_flag": late_surge_flag,
        "auction_tag": " / ".join(tags),
        "auction_source": src,
    }


def classify_closing_auction(
    price_1457: float,
    close_price_1500: float,
    pre_close: float | None = None,
    limit_pct: float = 10.0,
    symbol: str | None = None,
    name: str = "",
) -> dict[str, Any]:
    """Compute 14:57-15:00 closing auction deviation and anomaly type."""
    if price_1457 <= 0 or close_price_1500 <= 0:
        return {"closing_auction_dev": None, "closing_anomaly_type": "正常"}

    dev = round((close_price_1500 / price_1457 - 1.0) * 100.0, 2)
    anomaly = "平稳收盘"

    if pre_close and pre_close > 0:
        from app.collectors.stock_directory import compute_limit_prices, price_precision_for_symbol

        if symbol:
            limit_up_p, _ = compute_limit_prices(symbol, pre_close, name=name)
            prec = price_precision_for_symbol(symbol)
        else:
            prec = 2
            limit_up_p = round(pre_close * (1.0 + limit_pct / 100.0), prec)
        eps = 0.0005 if prec == 3 else 0.005
        if limit_up_p is not None:
            if price_1457 < limit_up_p - eps and close_price_1500 >= limit_up_p - eps:
                anomaly = "尾盘偷袭封板"
            elif price_1457 >= limit_up_p - eps and close_price_1500 < limit_up_p - eps:
                anomaly = "尾盘炸板砸盘"

    if anomaly == "平稳收盘":
        if dev >= 0.8:
            anomaly = "尾盘抢筹偷袭"
        elif dev <= -0.8:
            anomaly = "尾盘竞价砸盘"
        elif dev >= 0.35:
            anomaly = "尾盘小幅拉升"
        elif dev <= -0.35:
            anomaly = "尾盘小幅回落"

    return {"closing_auction_dev": dev, "closing_anomaly_type": anomaly}
