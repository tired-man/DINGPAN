"""Daily Close Fact Archive (15:30), Forward Return Backfill (16:00), and Historical Backfill Engine.

Core invariants:
- Missing auction fields MUST stay NULL (never coerced to 0) and retain `auction_source`.
- Forward returns strictly skip suspended trading days (`is_suspended=True` or `volume<=0`).
- Forward returns are computed exclusively from adjusted (`hfq_*`) prices so ex-rights/dividends
  never distort strategy win rates or expectancy.
- All writes to `daily_stock_metrics` are strictly idempotent UPSERTs on `(trade_date, symbol)`.
"""

from __future__ import annotations

import json
import logging
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.collectors.manager import collector_manager
from app.collectors.stock_directory import (
    ensure_stock_directory_seeded,
    limit_pct_for_symbol,
    lookup_stock,
)
from app.db.models import (
    AuctionSnapshot,
    DailyStockMetric,
    MarketSentimentSnapshot,
    StrategySignal,
    Watchlist,
)
from app.db.upsert import upsert_rows
from app.engines.technical_engine import compute_technical_analysis
from app.scheduler.jobs import DEFAULT_DEMO_AUCTION_SYMBOLS
from app.timezone import latest_trading_day, now_shanghai

logger = logging.getLogger("dingpan.engines.archive")


def _hfq_price(metric: DailyStockMetric, field: str) -> float:
    val = getattr(metric, f"hfq_{field}", None)
    if val is not None and val > 0:
        return float(val)
    raw = float(getattr(metric, field, 0.0) or 0.0)
    adj = float(metric.adj_factor or 1.0)
    return raw * adj


def _is_valid_trading_bar(metric: DailyStockMetric) -> bool:
    return (not metric.is_suspended) and (metric.volume is not None and metric.volume > 0) and (metric.close > 0)


def _is_open_limit_up_untradeable(metric: DailyStockMetric) -> bool:
    """True when stock opens at limit-up (one-word board or open >= limit-up price)."""
    if metric.is_one_word_board:
        return True
    if metric.pre_close and metric.pre_close > 0:
        limit_pct = limit_pct_for_symbol(metric.symbol, metric.name)
        limit_up_price = round(metric.pre_close * (1.0 + limit_pct / 100.0 - 0.002), 2)
        if metric.open >= limit_up_price:
            return True
    return False


def _compute_consecutive_boards_for_bars(bars: list[dict[str, Any]]) -> list[int]:
    streak = 0
    out: list[int] = []
    for b in bars:
        if b.get("is_limit_up") and not b.get("is_suspended"):
            streak += 1
        else:
            streak = 0
        out.append(streak)
    return out


def run_daily_close_archive(
    db: Session,
    trade_date: date | None = None,
    extra_symbols: list[str] | None = None,
) -> dict[str, Any]:
    """15:30 daily close archive: UPSERT objective metrics for watchlist + core + today's signal stocks."""
    td = trade_date or latest_trading_day()
    ensure_stock_directory_seeded(db)

    symbols: set[str] = set()
    for w in db.scalars(select(Watchlist)).all():
        symbols.add(w.symbol)
    for sig in db.scalars(select(StrategySignal).where(StrategySignal.trade_date == td)).all():
        symbols.add(sig.symbol)
    for snap in db.scalars(select(AuctionSnapshot).where(AuctionSnapshot.trade_date == td)).all():
        symbols.add(snap.symbol)
    if extra_symbols:
        symbols.update(s.strip() for s in extra_symbols if s.strip())
    if not symbols:
        symbols.update(DEFAULT_DEMO_AUCTION_SYMBOLS)

    # Latest market sentiment snapshot for `td`
    sent_row = db.scalar(
        select(MarketSentimentSnapshot)
        .where(MarketSentimentSnapshot.trade_date == td)
        .order_by(MarketSentimentSnapshot.snapshot_time.desc())
        .limit(1)
    )

    now = now_shanghai()
    archived_rows: list[dict[str, Any]] = []

    for sym in sorted(symbols):
        bars, _ = collector_manager.get_kline(sym, period="daily", count=30)
        if not bars:
            continue
        target_bar = next((b for b in bars if str(b["trade_date"]) == td.isoformat()), bars[-1])
        bar_date = date.fromisoformat(str(target_bar["trade_date"])[:10])
        tech = compute_technical_analysis(bars)
        vol_ratio_map = {x["trade_date"]: x.get("vol_ratio", 1.0) for x in tech["indicators"]}
        boards = _compute_consecutive_boards_for_bars(bars)
        board_map = {str(b["trade_date"]): boards[i] for i, b in enumerate(bars)}

        info = lookup_stock(db, sym)
        stock_name = target_bar.get("name") or (info["name"] if info else sym)

        # Merge auction snapshot ONLY if genuinely recorded — otherwise strictly NULL!
        auc = db.scalar(
            select(AuctionSnapshot).where(
                AuctionSnapshot.trade_date == bar_date,
                AuctionSnapshot.symbol == sym,
            )
        )

        archived_rows.append(
            {
                "trade_date": bar_date,
                "symbol": sym,
                "name": stock_name,
                "open": float(target_bar["open"]),
                "high": float(target_bar["high"]),
                "low": float(target_bar["low"]),
                "close": float(target_bar["close"]),
                "pre_close": float(target_bar["pre_close"]),
                "pct_chg": float(target_bar.get("pct_chg") or 0.0),
                "volume": float(target_bar.get("volume") or 0.0),
                "amount": float(target_bar.get("amount") or 0.0),
                "turnover_rate": float(target_bar.get("turnover_rate") or 0.0),
                "vol_ratio": float(vol_ratio_map.get(str(target_bar["trade_date"])) or 1.0),
                "amplitude": float(target_bar.get("amplitude") or 0.0),
                "adj_factor": float(target_bar.get("adj_factor") or 1.0),
                "hfq_open": target_bar.get("hfq_open"),
                "hfq_high": target_bar.get("hfq_high"),
                "hfq_low": target_bar.get("hfq_low"),
                "hfq_close": target_bar.get("hfq_close"),
                "is_limit_up": bool(target_bar.get("is_limit_up", False)),
                "is_limit_down": bool(target_bar.get("is_limit_down", False)),
                "is_broken_board": bool(target_bar.get("is_broken_board", False)),
                "is_one_word_board": bool(target_bar.get("is_one_word_board", False)),
                "consecutive_boards": int(board_map.get(str(target_bar["trade_date"]), 0)),
                "is_suspended": bool(target_bar.get("is_suspended", False)),
                # Auction fields: NULL if absent (NEVER coerced to 0)
                "gap_pct": auc.gap_pct if auc else None,
                "auction_volume": auc.auction_volume if auc else None,
                "auction_amount": auc.auction_amount if auc else None,
                "auction_amt_ratio": auc.auction_amt_ratio if auc else None,
                "pre_drop_flag": auc.pre_drop_flag if auc else None,
                "late_surge_flag": auc.late_surge_flag if auc else None,
                "closing_auction_dev": auc.closing_auction_dev if auc else None,
                "auction_source": auc.auction_source if auc else None,
                # Macro sentiment snapshot
                "market_sentiment_score": sent_row.sentiment_score if sent_row else None,
                "sentiment_cycle": sent_row.sentiment_cycle if sent_row else None,
                "market_vol_change_ratio": sent_row.vol_change_ratio if sent_row else None,
                "created_at": now,
                "updated_at": now,
            }
        )

    if archived_rows:
        upsert_rows(
            db,
            DailyStockMetric,
            archived_rows,
            index_elements=["trade_date", "symbol"],
            update_columns=[
                "name", "open", "high", "low", "close", "pre_close", "pct_chg",
                "volume", "amount", "turnover_rate", "vol_ratio", "amplitude",
                "adj_factor", "hfq_open", "hfq_high", "hfq_low", "hfq_close",
                "is_limit_up", "is_limit_down", "is_broken_board", "is_one_word_board",
                "consecutive_boards", "is_suspended",
                "gap_pct", "auction_volume", "auction_amount", "auction_amt_ratio",
                "pre_drop_flag", "late_surge_flag", "closing_auction_dev", "auction_source",
                "market_sentiment_score", "sentiment_cycle", "market_vol_change_ratio",
                "updated_at",
            ],
        )
        db.commit()

    return {"trade_date": td.isoformat(), "archived_count": len(archived_rows)}


def backfill_forward_returns(
    db: Session,
    symbols: list[str] | None = None,
) -> dict[str, Any]:
    """16:00 forward return settlement across daily_stock_metrics and strategy_signals.

    - Strictly skips suspended trading days (`is_suspended=True` or `volume <= 0`).
    - Computes exact adjusted (`hfq`) returns:
        ret_t1_open, ret_t1_close, ret_t1_intraday (T+1 close / T+1 open - 1),
        ret_t1_high, ret_t1_low, ret_t3_close, ret_t5_close,
        max_gain_3d, max_dd_3d, t1_open_untradeable.
    - Updates `strategy_signals.status` -> `pending` | `settled_t1` | `settled_all`.
    """
    stmt = select(DailyStockMetric).order_by(DailyStockMetric.symbol.asc(), DailyStockMetric.trade_date.asc())
    if symbols:
        stmt = stmt.where(DailyStockMetric.symbol.in_([s.strip() for s in symbols]))
    all_rows = db.scalars(stmt).all()

    by_sym: dict[str, list[DailyStockMetric]] = {}
    for row in all_rows:
        by_sym.setdefault(row.symbol, []).append(row)

    now = now_shanghai()
    metrics_updated = 0

    for sym, series in by_sym.items():
        # Filter indices of active (non-suspended) trading bars
        valid_bars = [m for m in series if _is_valid_trading_bar(m)]
        # Map trade_date -> index in valid_bars
        for idx, cur in enumerate(valid_bars):
            base_close = _hfq_price(cur, "close")
            if base_close <= 0:
                continue

            future = valid_bars[idx + 1 :]
            if not future:
                continue

            t1 = future[0]
            t1_open = _hfq_price(t1, "open")
            t1_high = _hfq_price(t1, "high")
            t1_low = _hfq_price(t1, "low")
            t1_close = _hfq_price(t1, "close")

            cur.ret_t1_open = round((t1_open / base_close - 1.0) * 100.0, 4)
            cur.ret_t1_close = round((t1_close / base_close - 1.0) * 100.0, 4)
            cur.ret_t1_intraday = (
                round((t1_close / t1_open - 1.0) * 100.0, 4) if t1_open > 0 else None
            )
            cur.ret_t1_high = round((t1_high / base_close - 1.0) * 100.0, 4)
            cur.ret_t1_low = round((t1_low / base_close - 1.0) * 100.0, 4)
            cur.t1_open_untradeable = _is_open_limit_up_untradeable(t1)

            if len(future) >= 3:
                t3 = future[2]
                t3_close = _hfq_price(t3, "close")
                cur.ret_t3_close = round((t3_close / base_close - 1.0) * 100.0, 4)
                win3 = future[:3]
                max_h3 = max(_hfq_price(b, "high") for b in win3)
                min_l3 = min(_hfq_price(b, "low") for b in win3)
                cur.max_gain_3d = round((max_h3 / base_close - 1.0) * 100.0, 4)
                cur.max_dd_3d = round((min_l3 / base_close - 1.0) * 100.0, 4)
            else:
                cur.ret_t3_close = None
                cur.max_gain_3d = None
                cur.max_dd_3d = None

            if len(future) >= 5:
                t5 = future[4]
                t5_close = _hfq_price(t5, "close")
                cur.ret_t5_close = round((t5_close / base_close - 1.0) * 100.0, 4)
            else:
                cur.ret_t5_close = None

            cur.returns_settled_at = now
            cur.updated_at = now
            metrics_updated += 1

    db.flush()

    # Sync strategy_signals settlement status
    sig_stmt = select(StrategySignal)
    if symbols:
        sig_stmt = sig_stmt.where(StrategySignal.symbol.in_([s.strip() for s in symbols]))
    sig_rows = db.scalars(sig_stmt).all()

    metric_lookup: dict[tuple[date, str], DailyStockMetric] = {
        (m.trade_date, m.symbol): m for m in all_rows
    }
    signals_settled = 0
    for sig in sig_rows:
        m = metric_lookup.get((sig.trade_date, sig.symbol))
        if m is None:
            continue
        if m.ret_t5_close is not None:
            new_status = "settled_all"
        elif m.ret_t1_close is not None:
            new_status = "settled_t1"
        else:
            new_status = "pending"
        if sig.status != new_status:
            sig.status = new_status
            signals_settled += 1

    db.commit()
    return {"metrics_updated": metrics_updated, "signals_updated": signals_settled}


def backfill_historical_metrics(
    db: Session,
    symbols: list[str] | None = None,
    days: int = 45,
    generate_rule_signals: bool = False,
) -> dict[str, Any]:
    """Manual historical backfill (`POST /api/stats/backfill`): fetch N trading days & settle returns."""
    ensure_stock_directory_seeded(db)

    target_symbols = [s.strip() for s in (symbols or []) if s and len(s.strip()) == 6 and s.strip().isdigit()]
    if not target_symbols:
        wl = db.scalars(select(Watchlist)).all()
        target_symbols = [w.symbol for w in wl] or list(DEFAULT_DEMO_AUCTION_SYMBOLS)

    target_symbols = list(dict.fromkeys(target_symbols))[:30]
    days = max(10, min(180, int(days)))
    now = now_shanghai()
    total_bars_upserted = 0
    signals_created = 0

    for sym in target_symbols:
        bars, status = collector_manager.get_kline(sym, period="daily", count=days)
        if not bars:
            continue
        tech = compute_technical_analysis(bars)
        vol_ratio_map = {x["trade_date"]: x.get("vol_ratio", 1.0) for x in tech["indicators"]}
        boards = _compute_consecutive_boards_for_bars(bars)
        info = lookup_stock(db, sym)
        stock_name = info["name"] if info else sym

        rows_to_upsert: list[dict[str, Any]] = []
        for idx, b in enumerate(bars):
            td = date.fromisoformat(str(b["trade_date"])[:10])
            # Historical daily bars do NOT fabricate auction volume/amount — leave NULL unless Tushare fills it!
            # Only gap_pct can be omitted as NULL when auction source is absent to respect strict NULL invariant.
            # When Tushare Pro is configured, try optional historical open/close auction enrichment cleanly.
            gap_pct = None
            auc_vol = None
            auc_amt = None
            auc_ratio = None
            auc_src = None
            closing_dev = None

            # Estimate macro cycle bucket deterministically only if sentiment snapshot exists for `td`
            sent_snap = db.scalar(
                select(MarketSentimentSnapshot)
                .where(MarketSentimentSnapshot.trade_date == td)
                .order_by(MarketSentimentSnapshot.snapshot_time.desc())
                .limit(1)
            )

            rows_to_upsert.append(
                {
                    "trade_date": td,
                    "symbol": sym,
                    "name": b.get("name") or stock_name,
                    "open": float(b["open"]),
                    "high": float(b["high"]),
                    "low": float(b["low"]),
                    "close": float(b["close"]),
                    "pre_close": float(b["pre_close"]),
                    "pct_chg": float(b.get("pct_chg") or 0.0),
                    "volume": float(b.get("volume") or 0.0),
                    "amount": float(b.get("amount") or 0.0),
                    "turnover_rate": float(b.get("turnover_rate") or 0.0),
                    "vol_ratio": float(vol_ratio_map.get(str(b["trade_date"])) or 1.0),
                    "amplitude": float(b.get("amplitude") or 0.0),
                    "adj_factor": float(b.get("adj_factor") or 1.0),
                    "hfq_open": b.get("hfq_open"),
                    "hfq_high": b.get("hfq_high"),
                    "hfq_low": b.get("hfq_low"),
                    "hfq_close": b.get("hfq_close"),
                    "is_limit_up": bool(b.get("is_limit_up", False)),
                    "is_limit_down": bool(b.get("is_limit_down", False)),
                    "is_broken_board": bool(b.get("is_broken_board", False)),
                    "is_one_word_board": bool(b.get("is_one_word_board", False)),
                    "consecutive_boards": int(boards[idx]),
                    "is_suspended": bool(b.get("is_suspended", False)),
                    "gap_pct": gap_pct,
                    "auction_volume": auc_vol,
                    "auction_amount": auc_amt,
                    "auction_amt_ratio": auc_ratio,
                    "pre_drop_flag": None,
                    "late_surge_flag": None,
                    "closing_auction_dev": closing_dev,
                    "auction_source": auc_src,
                    "market_sentiment_score": sent_snap.sentiment_score if sent_snap else None,
                    "sentiment_cycle": sent_snap.sentiment_cycle if sent_snap else None,
                    "market_vol_change_ratio": sent_snap.vol_change_ratio if sent_snap else None,
                    "created_at": now,
                    "updated_at": now,
                }
            )

        upsert_rows(
            db,
            DailyStockMetric,
            rows_to_upsert,
            index_elements=["trade_date", "symbol"],
            update_columns=[
                "name", "open", "high", "low", "close", "pre_close", "pct_chg",
                "volume", "amount", "turnover_rate", "vol_ratio", "amplitude",
                "adj_factor", "hfq_open", "hfq_high", "hfq_low", "hfq_close",
                "is_limit_up", "is_limit_down", "is_broken_board", "is_one_word_board",
                "consecutive_boards", "is_suspended", "updated_at",
            ],
        )
        total_bars_upserted += len(rows_to_upsert)

        # Optional deterministic rule-scan historical signals for strategy attribution exploration
        if generate_rule_signals and len(bars) >= 22:
            ind_list = tech["indicators"]
            signal_rows: list[dict[str, Any]] = []
            profiles = ("short_term", "swing_trend", "event_driven")
            for idx in range(20, len(bars) - 1):
                cur_ind = ind_list[idx]
                prev_ind = ind_list[idx - 1]
                td = date.fromisoformat(str(bars[idx]["trade_date"])[:10])
                vr = float(cur_ind.get("vol_ratio") or 1.0)
                ma5 = float(cur_ind.get("ma5") or 0)
                ma20 = float(cur_ind.get("ma20") or 0)
                dif = float(cur_ind.get("macd_dif") or 0)
                dea = float(cur_ind.get("macd_dea") or 0)
                prev_dif = float(prev_ind.get("macd_dif") or 0)
                prev_dea = float(prev_ind.get("macd_dea") or 0)

                triggered_profile = None
                score = 62.0
                summary = ""
                if vr >= 1.35 and cur_ind["pct_chg"] >= 1.5:
                    triggered_profile = "short_term"
                    score = min(92.0, 65.0 + cur_ind["pct_chg"] * 2.5 + vr * 4.0)
                    summary = f"放量启动扫描（涨幅 {cur_ind['pct_chg']:+.2f}%，量比 {vr:.2f}）"
                elif prev_dif <= prev_dea and dif > dea and cur_ind["close"] >= ma20:
                    triggered_profile = "swing_trend"
                    score = min(90.0, 66.0 + (ma5 / max(0.01, ma20) - 1) * 100.0)
                    summary = f"MACD金叉站稳MA20波段触发（收盘 {cur_ind['close']:.2f}）"
                elif cur_ind["close"] > ma20 and 0.6 <= vr <= 0.95 and cur_ind["pct_chg"] > 0:
                    triggered_profile = "event_driven"
                    score = 68.0
                    summary = f"缩量回踩承接潜伏信号（换手 {cur_ind['turnover_rate']:.2f}%）"

                if triggered_profile:
                    dedup_key = f"rule_scan:{td.isoformat()}:{sym}:{triggered_profile}"
                    signal_rows.append(
                        {
                            "trade_date": td,
                            "created_at": now,
                            "symbol": sym,
                            "name": stock_name,
                            "strategy_profile": triggered_profile,
                            "signal_source": "rule_scan",
                            "signal_direction": "bullish",
                            "overall_score": round(score, 1),
                            "dimension_scores_json": json.dumps(
                                {"news": 60.0, "sentiment": 62.0, "capital": 64.0, "technical": round(score, 1)}
                            ),
                            "weights_snapshot_json": json.dumps(
                                {"news": 25.0, "sentiment": 25.0, "capital": 25.0, "technical": 25.0}
                            ),
                            "entry_basis": "t_close",
                            "status": "pending",
                            "ai_summary": summary,
                            "ai_result_json": json.dumps({"summary": summary, "source": "historical_rule_scan"}, ensure_ascii=False),
                            "metrics_snapshot_json": json.dumps(
                                {"close": cur_ind["close"], "vol_ratio": vr, "turnover_rate": cur_ind["turnover_rate"]}
                            ),
                            "dedup_key": dedup_key,
                        }
                    )
            if signal_rows:
                upsert_rows(
                    db,
                    StrategySignal,
                    signal_rows,
                    index_elements=["dedup_key"],
                    do_nothing=True,
                )
                signals_created += len(signal_rows)

    db.commit()
    settle_res = backfill_forward_returns(db, symbols=target_symbols)
    return {
        "symbols": target_symbols,
        "days": days,
        "bars_upserted": total_bars_upserted,
        "signals_created": signals_created,
        **settle_res,
    }
