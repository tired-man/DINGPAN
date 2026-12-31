"""Pure pandas/numpy Technical Indicator, Pattern Detection & Support/Resistance Engine.

Strictly avoids C-compiled TA-Lib dependencies. Computes:
- MA5, MA10, MA20, MA60
- MACD (12, 26, 9)
- RSI(14)
- KDJ(9, 3, 3)
- BOLL(20, 2)
- Volume Ratio (vs 5-day average)
- Automated pattern signals (MA alignment, MACD divergence, 20D breakout, MA20 pullback)
- Key Support / Resistance / Invalidation levels
"""

from __future__ import annotations

import math
from typing import Any


def _clean_float(val: Any) -> float | None:
    if val is None:
        return None
    try:
        f = float(val)
        if math.isnan(f) or math.isinf(f):
            return None
        return round(f, 4)
    except (TypeError, ValueError):
        return None


def compute_technical_analysis(
    bars: list[dict[str, Any]],
    price_precision: int | None = None,
) -> dict[str, Any]:
    """Compute indicators, pattern signals, and key levels on OHLCV bar dicts."""
    if not bars:
        return {
            "indicators": [],
            "latest": {},
            "signals": [],
            "key_levels": {
                "support_levels": [],
                "resistance_levels": [],
                "invalidation_level": None,
            },
            "technical_score": 50.0,
        }

    import numpy as np
    import pandas as pd

    df = pd.DataFrame(bars).copy()
    for col in ("open", "high", "low", "close", "volume", "amount"):
        df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0.0)

    close = df["close"]
    high = df["high"]
    low = df["low"]
    vol = df["volume"]

    # Moving averages
    df["ma5"] = close.rolling(5, min_periods=1).mean()
    df["ma10"] = close.rolling(10, min_periods=1).mean()
    df["ma20"] = close.rolling(20, min_periods=1).mean()
    df["ma60"] = close.rolling(60, min_periods=1).mean()

    # MACD (12, 26, 9)
    ema12 = close.ewm(span=12, adjust=False).mean()
    ema26 = close.ewm(span=26, adjust=False).mean()
    df["macd_dif"] = ema12 - ema26
    df["macd_dea"] = df["macd_dif"].ewm(span=9, adjust=False).mean()
    df["macd_hist"] = (df["macd_dif"] - df["macd_dea"]) * 2.0

    # RSI(14) Wilder smoothing
    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)
    avg_gain = gain.ewm(alpha=1.0 / 14.0, min_periods=14, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1.0 / 14.0, min_periods=14, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0.0, np.nan)
    df["rsi14"] = (100.0 - (100.0 / (1.0 + rs))).fillna(50.0)

    # KDJ(9, 3, 3)
    low_9 = low.rolling(9, min_periods=1).min()
    high_9 = high.rolling(9, min_periods=1).max()
    rsv = ((close - low_9) / (high_9 - low_9).replace(0.0, np.nan) * 100.0).fillna(50.0)
    k_vals = np.zeros(len(df), dtype=float)
    d_vals = np.zeros(len(df), dtype=float)
    k_prev, d_prev = 50.0, 50.0
    for i, r in enumerate(rsv.to_numpy()):
        k_cur = (2.0 / 3.0) * k_prev + (1.0 / 3.0) * r
        d_cur = (2.0 / 3.0) * d_prev + (1.0 / 3.0) * k_cur
        k_vals[i] = k_cur
        d_vals[i] = d_cur
        k_prev, d_prev = k_cur, d_cur
    df["kdj_k"] = k_vals
    df["kdj_d"] = d_vals
    df["kdj_j"] = 3.0 * df["kdj_k"] - 2.0 * df["kdj_d"]

    # Bollinger Bands (20, 2)
    std20 = close.rolling(20, min_periods=2).std().fillna(0.0)
    df["boll_mid"] = df["ma20"]
    df["boll_upper"] = df["boll_mid"] + 2.0 * std20
    df["boll_lower"] = df["boll_mid"] - 2.0 * std20

    # Volume ratio (today volume vs prior 5-day average)
    vol_ma5_prev = vol.shift(1).rolling(5, min_periods=1).mean()
    df["vol_ratio"] = (vol / vol_ma5_prev.replace(0.0, np.nan)).fillna(1.0)

    # Pattern detection
    signals: list[dict[str, Any]] = []
    score = 50.0
    n = len(df)
    last = df.iloc[-1]
    prev = df.iloc[-2] if n >= 2 else last

    # Determine price precision (3 decimals for ETFs / sub-5 RMB tickers, else 2)
    cur_close = float(last["close"])
    prec = price_precision if price_precision in (2, 3) else (3 if cur_close > 0 and cur_close < 5.0 else 2)

    # 1. MA alignment
    if last["ma5"] > last["ma10"] > last["ma20"] > last["ma60"]:
        signals.append(
            {
                "code": "MA_BULL_ALIGNMENT",
                "name": "均线多头排列",
                "direction": "bullish",
                "strength": "strong",
                "detail": f"MA5({last['ma5']:.{prec}f}) > MA10({last['ma10']:.{prec}f}) > MA20({last['ma20']:.{prec}f}) > MA60({last['ma60']:.{prec}f})",
            }
        )
        score += 14.0
    elif last["ma5"] < last["ma10"] < last["ma20"] < last["ma60"]:
        signals.append(
            {
                "code": "MA_BEAR_ALIGNMENT",
                "name": "均线空头排列",
                "direction": "bearish",
                "strength": "strong",
                "detail": f"MA5({last['ma5']:.{prec}f}) < MA10({last['ma10']:.{prec}f}) < MA20({last['ma20']:.{prec}f}) < MA60({last['ma60']:.{prec}f})",
            }
        )
        score -= 14.0
    elif last["close"] > last["ma20"]:
        signals.append(
            {
                "code": "ABOVE_MA20",
                "name": "站稳20日均线",
                "direction": "bullish",
                "strength": "medium",
                "detail": f"收盘价 {last['close']:.{prec}f} 位于 MA20({last['ma20']:.{prec}f}) 上方",
            }
        )
        score += 6.0
    else:
        signals.append(
            {
                "code": "BELOW_MA20",
                "name": "受压20日均线",
                "direction": "bearish",
                "strength": "medium",
                "detail": f"收盘价 {last['close']:.{prec}f} 低于 MA20({last['ma20']:.{prec}f})",
            }
        )
        score -= 6.0

    # 2. MACD Golden / Death Cross & Divergence
    if prev["macd_dif"] <= prev["macd_dea"] and last["macd_dif"] > last["macd_dea"]:
        signals.append(
            {
                "code": "MACD_GOLDEN_CROSS",
                "name": "MACD金叉",
                "direction": "bullish",
                "strength": "strong" if last["macd_dif"] > 0 else "medium",
                "detail": f"DIF({last['macd_dif']:.3f}) 上穿 DEA({last['macd_dea']:.3f})",
            }
        )
        score += 10.0
    elif prev["macd_dif"] >= prev["macd_dea"] and last["macd_dif"] < last["macd_dea"]:
        signals.append(
            {
                "code": "MACD_DEATH_CROSS",
                "name": "MACD死叉",
                "direction": "bearish",
                "strength": "medium",
                "detail": f"DIF({last['macd_dif']:.3f}) 下穿 DEA({last['macd_dea']:.3f})",
            }
        )
        score -= 10.0

    if n >= 25:
        recent_win = df.iloc[-10:]
        prior_win = df.iloc[-25:-10]
        # Top divergence: higher price high, lower DIF peak
        if (
            recent_win["high"].max() > prior_win["high"].max() * 1.01
            and recent_win["macd_dif"].max() < prior_win["macd_dif"].max() * 0.95
            and prior_win["macd_dif"].max() > 0
        ):
            signals.append(
                {
                    "code": "MACD_TOP_DIVERGENCE",
                    "name": "MACD顶背离警示",
                    "direction": "bearish",
                    "strength": "strong",
                    "detail": "价格创阶段新高但MACD DIF高点下移，动能背离需防冲高回落",
                }
            )
            score -= 11.0
        # Bottom divergence: lower price low, higher DIF trough
        if (
            recent_win["low"].min() < prior_win["low"].min() * 0.99
            and recent_win["macd_dif"].min() > prior_win["macd_dif"].min() * 0.95
            and prior_win["macd_dif"].min() < 0
        ):
            signals.append(
                {
                    "code": "MACD_BOTTOM_DIVERGENCE",
                    "name": "MACD底背离信号",
                    "direction": "bullish",
                    "strength": "strong",
                    "detail": "价格创阶段新低但MACD DIF低点抬升，空头衰竭存在反弹动能",
                }
            )
            score += 11.0

    # 3. High-volume 20-day breakout
    if n >= 21:
        prev_20_high = float(df["high"].iloc[-21:-1].max())
        if last["close"] > prev_20_high and last["vol_ratio"] >= 1.25:
            signals.append(
                {
                    "code": "BREAKOUT_20D_HIGH",
                    "name": "放量突破近20日新高",
                    "direction": "bullish",
                    "strength": "strong",
                    "detail": f"收盘 {last['close']:.{prec}f} 突破近20日高点 {prev_20_high:.{prec}f}，量比 {last['vol_ratio']:.2f}",
                }
            )
            score += 13.0

    # 4. Low-volume pullback to MA20
    if (
        n >= 20
        and last["ma20"] >= last["ma60"] * 0.98
        and last["low"] <= last["ma20"] * 1.018
        and last["close"] >= last["ma20"] * 0.988
        and last["vol_ratio"] <= 0.88
    ):
        signals.append(
            {
                "code": "PULLBACK_MA20_LOW_VOL",
                "name": "缩量回踩MA20",
                "direction": "bullish",
                "strength": "medium",
                "detail": f"盘中回踩 MA20({last['ma20']:.{prec}f}) 获支撑且量比缩至 {last['vol_ratio']:.2f}",
            }
        )
        score += 8.0

    # 5. RSI & BOLL extremes
    if last["rsi14"] >= 75:
        signals.append(
            {
                "code": "RSI_OVERBOUGHT",
                "name": "RSI超买区",
                "direction": "bearish",
                "strength": "weak",
                "detail": f"RSI(14) = {last['rsi14']:.1f}，短线乖离偏大注意追高风险",
            }
        )
        score -= 4.0
    elif last["rsi14"] <= 28:
        signals.append(
            {
                "code": "RSI_OVERSOLD",
                "name": "RSI超卖区",
                "direction": "bullish",
                "strength": "weak",
                "detail": f"RSI(14) = {last['rsi14']:.1f}，短线超跌关注修复机会",
            }
        )
        score += 5.0

    if last["close"] > last["boll_upper"]:
        signals.append(
            {
                "code": "BOLL_UPPER_BREAK",
                "name": "突破布林上轨",
                "direction": "bullish",
                "strength": "medium",
                "detail": f"收盘突破 BOLL 上轨({last['boll_upper']:.{prec}f})，主升加速或短线亢奋",
            }
        )
        score += 4.0

    # Support & Resistance levels
    window20 = df.tail(20)
    window60 = df.tail(60)
    candidates_support = [
        float(last["ma5"]),
        float(last["ma10"]),
        float(last["ma20"]),
        float(last["ma60"]),
        float(last["boll_lower"]),
        float(window20["low"].min()),
        float(window60["low"].min()),
    ]
    candidates_resist = [
        float(last["boll_upper"]),
        float(window20["high"].max()),
        float(window60["high"].max()),
        float(last["ma20"]),
        float(last["ma60"]),
    ]

    supports = sorted(
        {round(x, prec) for x in candidates_support if 0 < x < cur_close * 0.995},
        reverse=True,
    )[:3]
    if not supports:
        supports = [round(cur_close * 0.96, prec), round(cur_close * 0.92, prec)]

    resistances = sorted(
        {round(x, prec) for x in candidates_resist if x > cur_close * 1.005}
    )[:3]
    if not resistances:
        resistances = [round(cur_close * 1.05, prec), round(cur_close * 1.10, prec)]

    invalidation = round(supports[-1] * 0.985, prec) if supports else round(cur_close * 0.93, prec)

    # Build enriched series for frontend lightweight-charts
    enriched: list[dict[str, Any]] = []
    for idx, row in df.iterrows():
        enriched.append(
            {
                "trade_date": str(row["trade_date"]),
                "open": round(float(row["open"]), 4),
                "high": round(float(row["high"]), 4),
                "low": round(float(row["low"]), 4),
                "close": round(float(row["close"]), 4),
                "pre_close": round(float(row.get("pre_close", row["close"])), 4),
                "pct_chg": round(float(row.get("pct_chg", 0.0)), 2),
                "volume": round(float(row["volume"]), 2),
                "amount": round(float(row["amount"]), 2),
                "turnover_rate": round(float(row.get("turnover_rate", 0.0)), 2),
                "ma5": _clean_float(row["ma5"]),
                "ma10": _clean_float(row["ma10"]),
                "ma20": _clean_float(row["ma20"]),
                "ma60": _clean_float(row["ma60"]),
                "boll_upper": _clean_float(row["boll_upper"]),
                "boll_mid": _clean_float(row["boll_mid"]),
                "boll_lower": _clean_float(row["boll_lower"]),
                "macd_dif": _clean_float(row["macd_dif"]),
                "macd_dea": _clean_float(row["macd_dea"]),
                "macd_hist": _clean_float(row["macd_hist"]),
                "rsi14": _clean_float(row["rsi14"]),
                "kdj_k": _clean_float(row["kdj_k"]),
                "kdj_d": _clean_float(row["kdj_d"]),
                "kdj_j": _clean_float(row["kdj_j"]),
                "vol_ratio": _clean_float(row["vol_ratio"]),
            }
        )

    latest_snapshot = enriched[-1] if enriched else {}
    return {
        "indicators": enriched,
        "latest": latest_snapshot,
        "signals": signals,
        "key_levels": {
            "support_levels": supports,
            "resistance_levels": resistances,
            "invalidation_level": invalidation,
        },
        "technical_score": round(max(5.0, min(95.0, score)), 1),
    }
