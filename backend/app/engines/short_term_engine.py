"""A-share Short-Term Intraday Radar & Auto-Sentinel Engine (盘中短线异动精灵与打板风控提醒).

Detects real-time A-share short-term trading anomalies across watchlist / core pools:
- approaching_limit_up : 冲击涨停 (距涨停价 <= 1.5% / 20cm <= 2.2%)
- limit_up_sealed      : 封死涨停 (含买一封单金额与封成比)
- seal_depleting       : 涨停封单不足/锐减预警 (< 警戒线或较峰值衰减 >= 65%)
- board_broken         : 涨停炸板预警 (当日摸板后破板回落)
- limit_down_pry       : 跌停撬板异动 (当日触及跌停后放量拉起 >= 2%)
- rocket_surge         : 火箭发射 (1~3分钟急速拉升点火)
- rapid_dive           : 高台跳水 (1~3分钟急速杀跌出货)
- vwap_breakout        : 放量突破分时均价线 (承接转强)
- vwap_breakdown       : 有效跌破分时均价线 (短线转弱)
- block_buy            : 主力百万大单主买扫货
- block_sell           : 主力百万大单主卖砸盘
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.collectors.manager import collector_manager
from app.collectors.stock_directory import (
    compute_limit_prices,
    limit_pct_for_symbol,
    price_precision_for_symbol,
)
from app.config import get_settings
from app.db.models import AlertEvent, AppSetting, Watchlist
from app.db.upsert import upsert_rows
from app.timezone import now_shanghai, today_shanghai
from app.ws.manager import ws_manager

logger = logging.getLogger("dingpan.engines.short_term")

SENTINEL_SETTING_KEY = "short_term_sentinel_config"

SHORT_TERM_SIGNAL_META: dict[str, dict[str, str]] = {
    "approaching_limit_up": {
        "label": "冲击涨停",
        "direction": "bullish",
        "tone": "attack",
        "badge": "冲板",
    },
    "limit_up_sealed": {
        "label": "涨停封板",
        "direction": "bullish",
        "tone": "attack",
        "badge": "封板",
    },
    "seal_depleting": {
        "label": "封单预警",
        "direction": "bearish",
        "tone": "danger",
        "badge": "撤单",
    },
    "board_broken": {
        "label": "涨停炸板",
        "direction": "bearish",
        "tone": "danger",
        "badge": "炸板",
    },
    "limit_down_pry": {
        "label": "跌停撬板",
        "direction": "bullish",
        "tone": "attack",
        "badge": "撬板",
    },
    "rocket_surge": {
        "label": "火箭发射",
        "direction": "bullish",
        "tone": "attack",
        "badge": "急拉",
    },
    "rapid_dive": {
        "label": "高台跳水",
        "direction": "bearish",
        "tone": "danger",
        "badge": "跳水",
    },
    "vwap_breakout": {
        "label": "上穿均线",
        "direction": "bullish",
        "tone": "attack",
        "badge": "强承接",
    },
    "vwap_breakdown": {
        "label": "跌破均线",
        "direction": "bearish",
        "tone": "danger",
        "badge": "破均线",
    },
    "block_buy": {
        "label": "大单主买",
        "direction": "bullish",
        "tone": "attack",
        "badge": "主买",
    },
    "block_sell": {
        "label": "大单主卖",
        "direction": "bearish",
        "tone": "danger",
        "badge": "主卖",
    },
}

DEFAULT_SENTINEL_CONFIG: dict[str, Any] = {
    "enabled": True,
    "scope": "watchlist",  # "watchlist" | "core"
    "enabled_types": list(SHORT_TERM_SIGNAL_META.keys()),
    "surge_threshold_pct": 2.2,
    "block_order_wan": 100.0,
    "seal_warn_wan": 1500.0,
    "cooldown_minutes": 10,
    "push_web": True,
    "push_webhook": False,
}


def _fmt_wan(amount_yuan: float) -> str:
    abs_v = abs(amount_yuan)
    if abs_v >= 1e8:
        return f"{amount_yuan / 1e8:.2f}亿"
    return f"{amount_yuan / 1e4:.0f}万"


def compute_quote_board_metrics(
    quote: dict[str, Any],
    vwap_override: float | None = None,
) -> dict[str, Any]:
    """Compute exact limit-up/down prices, seal amount, distance to limit-up, and VWAP deviation."""
    sym = str(quote.get("symbol") or "").strip()
    name = str(quote.get("name") or sym).strip()
    prec = price_precision_for_symbol(sym)
    eps = 0.0005 if prec == 3 else 0.005

    price = float(quote.get("price") or 0.0)
    pre_close = float(quote.get("pre_close") or 0.0)
    open_p = float(quote.get("open") or price)
    high_p = max(float(quote.get("high") or price), price)
    low_raw = float(quote.get("low") or 0.0)
    low_p = min(low_raw, price) if low_raw > 0 else price
    volume = float(quote.get("volume") or 0.0)
    amount = float(quote.get("amount") or 0.0)
    pct_chg = float(quote.get("pct_chg") or 0.0)

    limit_pct = limit_pct_for_symbol(sym, name)
    up_price, down_price = compute_limit_prices(sym, pre_close, name=name)

    bids = quote.get("bids") or []
    asks = quote.get("asks") or []
    bid1 = float(quote.get("bid1") or (bids[0]["price"] if bids else 0.0) or 0.0)
    bid1_vol = float(quote.get("bid1_vol") or (bids[0]["volume"] if bids else 0.0) or 0.0)
    ask1 = float(quote.get("ask1") or (asks[0]["price"] if asks else 0.0) or 0.0)
    ask1_vol = float(quote.get("ask1_vol") or (asks[0]["volume"] if asks else 0.0) or 0.0)

    is_at_lu = bool(up_price and price > 0 and price >= up_price - eps)
    is_at_ld = bool(down_price and price > 0 and price <= down_price + eps)
    touched_lu = bool(up_price and high_p > 0 and high_p >= up_price - eps)
    touched_ld = bool(down_price and low_p > 0 and low_p <= down_price + eps)
    is_broken = bool(touched_lu and not is_at_lu)

    dist_to_lu_pct: float | None = None
    dist_to_ld_pct: float | None = None
    if up_price and pre_close > 0 and price > 0:
        dist_to_lu_pct = round(max(0.0, (up_price - price) / pre_close * 100.0), 2)
    if down_price and pre_close > 0 and price > 0:
        dist_to_ld_pct = round(max(0.0, (price - down_price) / pre_close * 100.0), 2)

    seal_amount = 0.0
    if is_at_lu and ask1_vol <= 0 and bid1_vol > 0:
        ref_p = bid1 if bid1 > 0 else price
        seal_amount = round(ref_p * bid1_vol * 100.0, 2)
    elif is_at_ld and bid1_vol <= 0 and ask1_vol > 0:
        ref_p = ask1 if ask1 > 0 else price
        seal_amount = -round(ref_p * ask1_vol * 100.0, 2)

    seal_ratio = round(abs(seal_amount) / amount * 100.0, 2) if (seal_amount != 0 and amount > 0) else 0.0

    # Estimate intraday VWAP
    vwap: float | None = None
    if vwap_override and vwap_override > 0:
        vwap = round(float(vwap_override), prec)
    elif volume > 0 and amount > 0 and price > 0:
        cand = amount / (volume * 100.0)
        if price * 0.6 <= cand <= price * 1.4:
            vwap = round(cand, prec)
        else:
            cand_etf = amount / volume
            if price * 0.6 <= cand_etf <= price * 1.4:
                vwap = round(cand_etf, prec)

    vwap_dev_pct = round((price / vwap - 1.0) * 100.0, 2) if (vwap and vwap > 0 and price > 0) else 0.0

    return {
        "symbol": sym,
        "name": name,
        "price": round(price, prec),
        "pre_close": round(pre_close, prec),
        "open": round(open_p, prec),
        "high": round(high_p, prec),
        "low": round(low_p, prec),
        "pct_chg": round(pct_chg, 2),
        "limit_pct": limit_pct,
        "limit_up_price": up_price,
        "limit_down_price": down_price,
        "dist_to_limit_up_pct": dist_to_lu_pct,
        "dist_to_limit_down_pct": dist_to_ld_pct,
        "is_limit_up": is_at_lu,
        "is_limit_down": is_at_ld,
        "touched_limit_up": touched_lu,
        "touched_limit_down": touched_ld,
        "is_broken_board": is_broken,
        "seal_amount": seal_amount,
        "seal_to_amount_ratio": seal_ratio,
        "vwap": vwap,
        "vwap_dev_pct": vwap_dev_pct,
        "turnover_rate": round(float(quote.get("turnover_rate") or 0.0), 2),
        "vol_ratio": round(float(quote.get("vol_ratio") or 0.0), 2),
        "float_mv": round(float(quote.get("float_mv") or 0.0), 2),
        "total_mv": round(float(quote.get("total_mv") or 0.0), 2),
        "amount": amount,
    }


@dataclass
class _SymbolIntradayState:
    samples: deque[tuple[float, float, float]] = field(default_factory=lambda: deque(maxlen=45))
    peak_seal_amount: float = 0.0
    was_sealed: bool = False
    last_vwap_side: int = 0  # +1 above, -1 below, 0 neutral/uninitialized
    seen_big_ticks: set[str] = field(default_factory=set)


class ShortTermStateTracker:
    """Thread-safe intraday rolling state tracker for speed-of-change & transition detection."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._trade_date: str = ""
        self._states: dict[str, _SymbolIntradayState] = {}
        self._cooldowns: dict[tuple[str, str], float] = {}

    def reset(self) -> None:
        with self._lock:
            self._trade_date = ""
            self._states.clear()
            self._cooldowns.clear()

    def _ensure_day_locked(self, td_iso: str) -> None:
        if self._trade_date != td_iso:
            self._trade_date = td_iso
            self._states.clear()
            self._cooldowns.clear()

    def is_in_cooldown(self, symbol: str, sig_type: str, now_mono: float) -> bool:
        with self._lock:
            exp = self._cooldowns.get((symbol, sig_type), 0.0)
            return now_mono < exp

    def mark_triggered(self, symbol: str, sig_type: str, cooldown_minutes: float, now_mono: float) -> None:
        with self._lock:
            self._cooldowns[(symbol, sig_type)] = now_mono + max(15.0, cooldown_minutes * 60.0)

    def evaluate_quote(
        self,
        quote: dict[str, Any],
        config: dict[str, Any],
        minute_points: list[dict[str, Any]] | None = None,
        respect_cooldown: bool = True,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """Evaluate a quote against all enabled short-term patterns and return `(board_metrics, signals)`."""
        td_iso = today_shanghai().isoformat()
        now_mono = time.monotonic()
        now_dt = now_shanghai()

        vwap_override = None
        if minute_points:
            last_pt = minute_points[-1]
            vwap_override = float(last_pt.get("avg_price") or 0.0) or None

        metrics = compute_quote_board_metrics(quote, vwap_override=vwap_override)
        sym = metrics["symbol"]
        name = metrics["name"]
        price = metrics["price"]
        pre_close = metrics["pre_close"]
        pct_chg = metrics["pct_chg"]
        prec = price_precision_for_symbol(sym)

        if not sym or price <= 0 or pre_close <= 0:
            return metrics, []

        enabled_types = set(config.get("enabled_types") or SHORT_TERM_SIGNAL_META.keys())
        base_surge = float(config.get("surge_threshold_pct") or 2.2)
        is_wide_board = metrics["limit_pct"] >= 19.5
        eff_surge_th = round(base_surge * (1.35 if is_wide_board else 1.0), 2)
        approach_window = 2.2 if is_wide_board else 1.5
        seal_warn_yuan = float(config.get("seal_warn_wan") or 1500.0) * 10000.0
        block_yuan = float(config.get("block_order_wan") or 100.0) * 10000.0
        cooldown_min = float(config.get("cooldown_minutes") or 10.0)

        candidates: list[tuple[str, str]] = []

        with self._lock:
            self._ensure_day_locked(td_iso)
            st = self._states.setdefault(sym, _SymbolIntradayState())

            # Compute 1~3 min price velocity from rolling samples OR supplied 1-min chart points
            speed_pct = 0.0
            cutoff = now_mono - 190.0
            while st.samples and st.samples[0][0] < cutoff:
                st.samples.popleft()
            if st.samples:
                anchor_p = st.samples[0][1]
                if anchor_p > 0:
                    speed_pct = round((price - anchor_p) / pre_close * 100.0, 2)
            elif minute_points and len(minute_points) >= 4:
                anchor_p = float(minute_points[-4].get("price") or 0.0)
                if anchor_p > 0:
                    speed_pct = round((price - anchor_p) / pre_close * 100.0, 2)

            st.samples.append((now_mono, price, pct_chg))

            # 1. Limit-up sealed / seal depleting / broken board / approaching limit-up
            up_p = metrics["limit_up_price"]
            down_p = metrics["limit_down_price"]
            seal_amt = metrics["seal_amount"]

            if metrics["is_limit_up"] and seal_amt > 0:
                if seal_amt > st.peak_seal_amount:
                    st.peak_seal_amount = seal_amt
                if not st.was_sealed and "limit_up_sealed" in enabled_types:
                    candidates.append(
                        (
                            "limit_up_sealed",
                            f"{name}({sym}) 封死涨停 {price:.{prec}f}！买一封单 {_fmt_wan(seal_amt)}，封成比 {metrics['seal_to_amount_ratio']:.1f}%",
                        )
                    )
                st.was_sealed = True

                # Check seal depleting risk
                depleting_vs_peak = st.peak_seal_amount >= seal_warn_yuan * 1.5 and seal_amt <= st.peak_seal_amount * 0.35
                if "seal_depleting" in enabled_types and (seal_amt < seal_warn_yuan or depleting_vs_peak):
                    candidates.append(
                        (
                            "seal_depleting",
                            f"{name}({sym}) 涨停封单预警：当前买一封单仅 {_fmt_wan(seal_amt)}，谨防撤单炸板！",
                        )
                    )
            else:
                if metrics["is_broken_board"] and "board_broken" in enabled_types:
                    drop_from_lu = round(((up_p - price) / pre_close * 100.0), 2) if up_p else 0.0
                    candidates.append(
                        (
                            "board_broken",
                            f"{name}({sym}) 涨停炸板！现价 {price:.{prec}f}（{pct_chg:+.2f}%，较涨停回落 {drop_from_lu:.2f}%）",
                        )
                    )
                elif (
                    up_p
                    and metrics["dist_to_limit_up_pct"] is not None
                    and 0.0 < metrics["dist_to_limit_up_pct"] <= approach_window
                    and "approaching_limit_up" in enabled_types
                ):
                    candidates.append(
                        (
                            "approaching_limit_up",
                            f"{name}({sym}) 冲击涨停！现价 {price:.{prec}f}（{pct_chg:+.2f}%），距涨停 {up_p:.{prec}f} 仅差 {metrics['dist_to_limit_up_pct']:.2f}%",
                        )
                    )
                st.was_sealed = False

            # 2. Limit-down pry (跌停撬板)
            if (
                down_p
                and metrics["touched_limit_down"]
                and not metrics["is_limit_down"]
                and metrics["dist_to_limit_down_pct"] is not None
                and metrics["dist_to_limit_down_pct"] >= 2.0
                and "limit_down_pry" in enabled_types
            ):
                candidates.append(
                    (
                        "limit_down_pry",
                        f"{name}({sym}) 跌停撬板异动！现价 {price:.{prec}f}（较跌停价拉升 +{metrics['dist_to_limit_down_pct']:.2f}%）",
                    )
                )

            # 3. Rocket surge / rapid dive (3-min velocity)
            if speed_pct >= eff_surge_th and "rocket_surge" in enabled_types:
                candidates.append(
                    (
                        "rocket_surge",
                        f"{name}({sym}) 火箭发射！3分钟急拉 +{speed_pct:.2f}%，现价 {price:.{prec}f}（{pct_chg:+.2f}%）",
                    )
                )
            elif speed_pct <= -eff_surge_th and "rapid_dive" in enabled_types:
                candidates.append(
                    (
                        "rapid_dive",
                        f"{name}({sym}) 高台跳水！3分钟急跌 {speed_pct:.2f}%，现价 {price:.{prec}f}（{pct_chg:+.2f}%）",
                    )
                )

            # 4. VWAP intraday average price line breakout / breakdown
            vwap_val = metrics["vwap"]
            vwap_dev = metrics["vwap_dev_pct"]
            if vwap_val and vwap_val > 0:
                new_side = 1 if vwap_dev >= 0.55 else (-1 if vwap_dev <= -0.75 else st.last_vwap_side)
                if st.last_vwap_side == -1 and new_side == 1 and "vwap_breakout" in enabled_types:
                    candidates.append(
                        (
                            "vwap_breakout",
                            f"{name}({sym}) 放量上穿分时均价线 {vwap_val:.{prec}f}（现价 {price:.{prec}f}，偏离 +{vwap_dev:.2f}%）",
                        )
                    )
                elif st.last_vwap_side == 1 and new_side == -1 and "vwap_breakdown" in enabled_types:
                    candidates.append(
                        (
                            "vwap_breakdown",
                            f"{name}({sym}) 跌破分时均价线 {vwap_val:.{prec}f}（现价 {price:.{prec}f}，偏离 {vwap_dev:.2f}%）",
                        )
                    )
                if new_side != 0:
                    st.last_vwap_side = new_side

            # 5. Block active buy / sell trade ticks
            ticks = quote.get("ticks") or []
            for tk in reversed(ticks[-12:]):
                tk_amt = float(tk.get("amount") or 0.0)
                if tk_amt < block_yuan:
                    continue
                tk_side = str(tk.get("side") or "M").upper()
                tk_time = str(tk.get("time") or "")
                tk_price = float(tk.get("price") or price)
                tk_sig = f"{tk_time}:{tk_side}:{int(tk_amt)}"
                if tk_sig in st.seen_big_ticks:
                    continue
                st.seen_big_ticks.add(tk_sig)
                if len(st.seen_big_ticks) > 80:
                    st.seen_big_ticks.clear()
                    st.seen_big_ticks.add(tk_sig)
                if tk_side == "B" and "block_buy" in enabled_types:
                    candidates.append(
                        (
                            "block_buy",
                            f"{name}({sym}) 主力大单主买 {_fmt_wan(tk_amt)}（{tk_time} 成交价 {tk_price:.{prec}f}）",
                        )
                    )
                    break
                if tk_side == "S" and "block_sell" in enabled_types:
                    candidates.append(
                        (
                            "block_sell",
                            f"{name}({sym}) 主力大单主卖 {_fmt_wan(tk_amt)}（{tk_time} 成交价 {tk_price:.{prec}f}）",
                        )
                    )
                    break

        fired: list[dict[str, Any]] = []
        for sig_type, msg in candidates:
            if respect_cooldown and self.is_in_cooldown(sym, sig_type, now_mono):
                continue
            if respect_cooldown:
                self.mark_triggered(sym, sig_type, cooldown_min, now_mono)
            meta = SHORT_TERM_SIGNAL_META.get(sig_type, {})
            fired.append(
                {
                    "symbol": sym,
                    "name": name,
                    "alert_type": sig_type,
                    "label": meta.get("label", sig_type),
                    "badge": meta.get("badge", "异动"),
                    "direction": meta.get("direction", "neutral"),
                    "tone": meta.get("tone", "attack"),
                    "message": msg,
                    "trigger_price": price,
                    "trigger_pct": pct_chg,
                    "triggered_at": now_dt.isoformat(),
                }
            )
        return metrics, fired


short_term_tracker = ShortTermStateTracker()


def load_sentinel_config(db: Session) -> dict[str, Any]:
    cfg = json.loads(json.dumps(DEFAULT_SENTINEL_CONFIG))
    row = db.get(AppSetting, SENTINEL_SETTING_KEY)
    if row and row.value_json:
        try:
            saved = json.loads(row.value_json)
            if isinstance(saved, dict):
                cfg.update({k: v for k, v in saved.items() if k in DEFAULT_SENTINEL_CONFIG})
        except json.JSONDecodeError:
            pass
    return cfg


def save_sentinel_config(db: Session, updates: dict[str, Any]) -> dict[str, Any]:
    cur = load_sentinel_config(db)
    for k, v in updates.items():
        if k not in DEFAULT_SENTINEL_CONFIG or v is None:
            continue
        if k == "enabled_types" and isinstance(v, list):
            cur[k] = [str(x) for x in v if str(x) in SHORT_TERM_SIGNAL_META]
        elif k == "scope" and v in {"watchlist", "core"}:
            cur[k] = v
        else:
            cur[k] = v
    now = now_shanghai()
    upsert_rows(
        db,
        AppSetting,
        [{"key": SENTINEL_SETTING_KEY, "value_json": json.dumps(cur, ensure_ascii=False), "updated_at": now}],
        index_elements=["key"],
        update_columns=["value_json", "updated_at"],
    )
    db.commit()
    return cur


def scan_watchlist_short_term_anomalies(
    db: Session,
    quotes_override: dict[str, dict[str, Any]] | None = None,
    broadcast: bool = True,
    respect_cooldown: bool = True,
) -> dict[str, Any]:
    """Scan watchlist / core stocks for short-term intraday patterns, persist events & push alerts."""
    from app.engines.alert_engine import dispatch_webhooks

    cfg = load_sentinel_config(db)
    stmt = select(Watchlist).order_by(Watchlist.is_auction_core.desc(), Watchlist.created_at.asc())
    if cfg.get("scope") == "core":
        stmt = stmt.where(Watchlist.is_auction_core.is_(True))
    wl_rows = db.scalars(stmt.limit(60)).all()
    symbols = [w.symbol for w in wl_rows]
    names_map = {w.symbol: w.name for w in wl_rows}

    if not symbols:
        return {"scanned_count": 0, "triggered_count": 0, "events": [], "data_status": "Cached"}

    data_status = "Live"
    if quotes_override is not None:
        q_map = quotes_override
    else:
        quotes, data_status = collector_manager.get_batch_quotes(symbols, force_live=False)
        q_map = {q["symbol"]: q for q in quotes}

    is_mock_fallback = data_status == "Mock" and get_settings().data_mode != "mock"
    if is_mock_fallback:
        # Never fire false real-world intraday alerts on degraded Mock fallback outside mock mode
        return {"scanned_count": len(symbols), "triggered_count": 0, "events": [], "data_status": data_status}

    now = now_shanghai()
    persisted_events: list[dict[str, Any]] = []

    for sym in symbols:
        q = q_map.get(sym)
        if not q:
            continue
        if not q.get("name") and names_map.get(sym):
            q = {**q, "name": names_map[sym]}
        _metrics, sigs = short_term_tracker.evaluate_quote(
            q, cfg, respect_cooldown=respect_cooldown
        )
        if not cfg.get("enabled", True):
            continue

        for sig in sigs:
            notified: list[str] = []
            if cfg.get("push_web", True):
                notified.append("web")
            if cfg.get("push_webhook", False) and data_status != "Mock":
                notified.extend(
                    dispatch_webhooks(
                        title=f"短线精灵 · {sig['label']} · {sig['name']}({sym})",
                        message=sig["message"],
                        meta={"symbol": sym, "signal_type": sig["alert_type"], "price": sig["trigger_price"]},
                    )
                )

            ev = AlertEvent(
                alert_id=None,
                symbol=sym,
                name=sig["name"],
                alert_type=sig["alert_type"],
                message=sig["message"],
                trigger_price=sig["trigger_price"],
                trigger_pct=sig["trigger_pct"],
                channels_notified_json=json.dumps(notified, ensure_ascii=False),
                triggered_at=now,
            )
            db.add(ev)
            db.flush()

            payload = {
                **sig,
                "id": ev.id,
                "alert_id": None,
                "channels_notified": notified,
                "triggered_at": now.isoformat(),
            }
            persisted_events.append(payload)
            if broadcast and cfg.get("push_web", True):
                ws_manager.broadcast_threadsafe("price_alert", payload)

    if persisted_events:
        db.commit()
        if broadcast:
            ws_manager.broadcast_threadsafe(
                "short_term_anomaly",
                {"count": len(persisted_events), "items": persisted_events[:10]},
            )

    return {
        "scanned_count": len(symbols),
        "triggered_count": len(persisted_events),
        "events": persisted_events,
        "data_status": data_status,
    }
