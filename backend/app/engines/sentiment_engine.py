"""A-share Market Sentiment Temperature & 5-Stage Cycle Classification Engine.

Computes a 0–100 sentiment score and classifies the market into:
  冰点 (Freezing) / 修复 (Repair) / 主升 (Main Uptrend) / 分歧 (Divergence) / 退潮 (Ebb)
"""

from __future__ import annotations

from typing import Any


def compute_sentiment(
    breadth: dict[str, Any],
    prev_score: float | None = None,
) -> dict[str, Any]:
    """Calculate market sentiment temperature (0–100) and cycle stage."""
    up = int(breadth.get("up_count") or 0)
    down = int(breadth.get("down_count") or 0)
    flat = int(breadth.get("flat_count") or 0)
    limit_up = int(breadth.get("limit_up_count") or 0)
    limit_down = int(breadth.get("limit_down_count") or 0)
    broken_count = int(breadth.get("broken_board_count") or 0)
    broken_rate = float(breadth.get("broken_board_rate") or 0.0)
    max_boards = int(breadth.get("max_consecutive_boards") or 0)
    prev_premium = float(breadth.get("prev_limit_up_premium") or 0.0)
    total_amount = float(breadth.get("total_market_amount") or 0.0)
    vol_ratio = float(breadth.get("vol_change_ratio") or 1.0)

    total_stocks = max(1, up + down + flat)
    up_ratio = up / total_stocks  # 0..1

    # 1. Market breadth component (0..28)
    breadth_pts = max(0.0, min(28.0, up_ratio * 34.0))

    # 2. Limit-up vs limit-down spread (0..24)
    net_limits = limit_up - limit_down * 1.5
    limit_pts = max(0.0, min(24.0, 10.0 + net_limits * 0.16))

    # 3. Broken board rate penalty (0..14, lower broken rate = healthier)
    # 0% -> 14 pts, 30% -> 7 pts, >=60% -> 0 pts
    broken_pts = max(0.0, min(14.0, 14.0 * (1.0 - broken_rate / 60.0)))

    # 4. Consecutive board height bonus (0..12)
    height_pts = max(0.0, min(12.0, max_boards * 1.6))

    # 5. Prev limit-up premium (0..12): -4% -> 0, +1% -> 6, +6% -> 12
    premium_pts = max(0.0, min(12.0, (prev_premium + 4.0) * 1.2))

    # 6. Market volume expansion ratio (0..10): 0.7 -> 2, 1.0 -> 6, 1.3 -> 10
    vol_pts = max(0.0, min(10.0, 6.0 + (vol_ratio - 1.0) * 13.3))

    score = round(
        max(0.0, min(100.0, breadth_pts + limit_pts + broken_pts + height_pts + premium_pts + vol_pts)),
        1,
    )

    # 5-stage cycle classification
    delta = (score - prev_score) if prev_score is not None else 0.0
    if score < 24.0 or (limit_down >= 35 and up_ratio < 0.22):
        cycle = "冰点"
    elif (
        score >= 68.0
        and broken_rate < 34.0
        and prev_premium >= 1.2
        and limit_up >= 55
    ):
        cycle = "主升"
    elif (
        (prev_score is not None and prev_score >= 62.0 and delta <= -10.0)
        or (prev_premium <= -1.0 and limit_down >= 15)
        or (score < 42.0 and broken_rate >= 38.0 and prev_premium < 0.0)
    ):
        cycle = "退潮"
    elif score >= 48.0 and (broken_rate >= 30.0 or limit_down >= 10 or abs(delta) >= 6.0 or prev_premium < 1.5):
        cycle = "分歧"
    elif score >= 54.0:
        cycle = "分歧" if broken_rate >= 28.0 else "修复"
    else:
        cycle = "修复" if (delta >= 0 or prev_premium >= -0.3) else "退潮"

    return {
        "trade_date": breadth.get("trade_date"),
        "up_count": up,
        "down_count": down,
        "flat_count": flat,
        "limit_up_count": limit_up,
        "limit_down_count": limit_down,
        "broken_board_count": broken_count,
        "broken_board_rate": round(broken_rate, 2),
        "max_consecutive_boards": max_boards,
        "prev_limit_up_premium": round(prev_premium, 2),
        "total_market_amount": round(total_amount, 2),
        "vol_change_ratio": round(vol_ratio, 3),
        "sentiment_score": score,
        "sentiment_cycle": cycle,
        "components": {
            "breadth": round(breadth_pts, 1),
            "limit_spread": round(limit_pts, 1),
            "board_stability": round(broken_pts, 1),
            "board_height": round(height_pts, 1),
            "prev_premium": round(premium_pts, 1),
            "volume_momentum": round(vol_pts, 1),
        },
    }
