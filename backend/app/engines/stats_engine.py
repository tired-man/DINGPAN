"""Strategy Win-Rate, Risk-Adjusted Performance & Multi-Dimensional Attribution Engine.

Never reports only a single gross win rate. Computes:
- sample_count, pending_count, excluded_untradeable_count, low_sample_warning (<30)
- gross_win_rate, net_win_rate (net of configurable bilateral fee_rate, default 0.0012 = 0.12%)
- avg_win_pct, avg_loss_pct, profit_loss_ratio, expectancy_pct, profit_factor
- max_losing_streak, equal-weight equity_curve & max_drawdown_pct
- Multi-dimensional drilldowns: strategy_profile, sentiment_cycle, gap_pct bucket,
  turnover_rate bucket, vol_ratio bucket
- Custom sample explorer & UTF-8-with-BOM (utf-8-sig) CSV export for Excel/WPS
"""

from __future__ import annotations

import csv
import io
from datetime import date
from typing import Any

from sqlalchemy import asc, desc, select
from sqlalchemy.orm import Session

from app.db.models import DailyStockMetric, StrategySignal

HORIZON_COLUMN_MAP: dict[str, str] = {
    "t1_open": "ret_t1_open",
    "t1_close": "ret_t1_close",
    "t1_intraday": "ret_t1_intraday",
    "t3_close": "ret_t3_close",
    "t5_close": "ret_t5_close",
}

STRATEGY_LABELS = {
    "short_term": "短线情绪/题材",
    "swing_trend": "中线波段/趋势",
    "event_driven": "事件驱动/潜伏",
    "custom": "自定义权重",
}


def _gap_bucket(gap: float | None) -> str:
    if gap is None:
        return "无竞价数据"
    if gap < 0.0:
        return "低开(<0%)"
    if gap < 3.0:
        return "微高开(0~3%)"
    if gap < 7.0:
        return "中高开(3~7%)"
    return "高开(≥7%)"


def _turnover_bucket(turnover: float | None) -> str:
    if turnover is None:
        return "未知"
    if turnover < 3.0:
        return "低换手(<3%)"
    if turnover < 8.0:
        return "活跃(3~8%)"
    if turnover < 15.0:
        return "高换手(8~15%)"
    return "爆量(≥15%)"


def _vol_ratio_bucket(vr: float | None) -> str:
    if vr is None:
        return "未知"
    if vr < 0.8:
        return "缩量(<0.8)"
    if vr < 1.5:
        return "平稳(0.8~1.5)"
    if vr < 2.5:
        return "温和放量(1.5~2.5)"
    return "倍量爆发(≥2.5)"


def _compute_metrics_from_samples(
    samples: list[dict[str, Any]],
    fee_rate: float,
) -> dict[str, Any]:
    """Core quantitative performance metrics over settled trade samples.

    Equal-weight portfolio NAV aggregates multiple signals triggered on the same `trade_date`
    into a single equal-weighted daily return (never compounding same-day signals serially).
    """
    fee_pct = float(fee_rate) * 100.0  # e.g. 0.0012 -> 0.12 (%)
    n = len(samples)
    if n == 0:
        return {
            "sample_count": 0,
            "low_sample_warning": True,
            "gross_win_rate": 0.0,
            "net_win_rate": 0.0,
            "avg_win_pct": 0.0,
            "avg_loss_pct": 0.0,
            "profit_loss_ratio": None,
            "expectancy_pct": 0.0,
            "profit_factor": None,
            "max_losing_streak": 0,
            "max_drawdown_pct": 0.0,
            "total_return_pct": 0.0,
            "equity_curve": [],
        }

    gross_rets: list[float] = []
    net_rets: list[float] = []
    wins: list[float] = []
    losses: list[float] = []

    max_lose_streak = 0
    cur_lose_streak = 0

    # Group net returns by trade_date for true equal-weight daily portfolio NAV
    by_day: dict[str, list[dict[str, Any]]] = {}
    day_order: list[str] = []

    for s in samples:
        g_ret = float(s["gross_ret_pct"])
        n_ret = g_ret - fee_pct
        gross_rets.append(g_ret)
        net_rets.append(n_ret)

        if n_ret > 0.0:
            wins.append(n_ret)
            cur_lose_streak = 0
        else:
            if n_ret < 0.0:
                losses.append(n_ret)
            cur_lose_streak += 1
            if cur_lose_streak > max_lose_streak:
                max_lose_streak = cur_lose_streak

        td_key = str(s["trade_date"])
        if td_key not in by_day:
            by_day[td_key] = []
            day_order.append(td_key)
        by_day[td_key].append({**s, "_g_ret": g_ret, "_n_ret": n_ret})

    day_order.sort()
    nav = 1.0
    peak_nav = 1.0
    max_dd = 0.0
    equity_curve: list[dict[str, Any]] = []

    for td_key in day_order:
        day_items = by_day[td_key]
        k = len(day_items)
        avg_g = sum(x["_g_ret"] for x in day_items) / k
        avg_n = sum(x["_n_ret"] for x in day_items) / k

        nav = max(0.0001, nav * (1.0 + avg_n / 100.0))
        if nav > peak_nav:
            peak_nav = nav
        dd_pct = (nav / peak_nav - 1.0) * 100.0  # <= 0.0
        if abs(dd_pct) > max_dd:
            max_dd = abs(dd_pct)

        rep = day_items[0]
        equity_curve.append(
            {
                "trade_date": td_key,
                "symbol": rep["symbol"] if k == 1 else f"{k}只等权",
                "name": rep["name"] if k == 1 else f"当日等权组合({k}笔)",
                "signal_count": k,
                "strategy_profile": rep["strategy_profile"] if k == 1 else "multi",
                "gross_ret_pct": round(avg_g, 3),
                "net_ret_pct": round(avg_n, 3),
                "nav": round(nav, 4),
                "cum_return_pct": round((nav - 1.0) * 100.0, 2),
                "drawdown_pct": round(dd_pct, 2),
            }
        )

    gross_win_rate = round(sum(1 for r in gross_rets if r > 0.0) / n * 100.0, 2)
    net_win_rate = round(len(wins) / n * 100.0, 2)
    avg_win = round(sum(wins) / len(wins), 3) if wins else 0.0
    avg_loss = round(sum(losses) / len(losses), 3) if losses else 0.0  # negative or 0

    if losses and avg_loss < 0:
        pl_ratio: float | None = round(avg_win / abs(avg_loss), 3)
    else:
        pl_ratio = None

    total_pos = sum(wins)
    total_neg = abs(sum(losses))
    if total_neg > 0:
        profit_factor: float | None = round(total_pos / total_neg, 3)
    elif total_pos > 0:
        profit_factor = None
    else:
        profit_factor = 0.0

    expectancy = round(sum(net_rets) / n, 3)

    return {
        "sample_count": n,
        "trading_days": len(day_order),
        "low_sample_warning": n < 30,
        "gross_win_rate": gross_win_rate,
        "net_win_rate": net_win_rate,
        "avg_win_pct": avg_win,
        "avg_loss_pct": avg_loss,
        "profit_loss_ratio": pl_ratio,
        "expectancy_pct": expectancy,
        "profit_factor": profit_factor,
        "max_losing_streak": max_lose_streak,
        "max_drawdown_pct": round(max_dd, 2),
        "total_return_pct": round((nav - 1.0) * 100.0, 2),
        "equity_curve": equity_curve,
    }


def _aggregate_breakdown(
    samples: list[dict[str, Any]],
    key_fn,
    fee_rate: float,
    order: list[str] | None = None,
) -> list[dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = {}
    for s in samples:
        k = key_fn(s)
        groups.setdefault(k, []).append(s)

    keys = list(groups.keys())
    if order:
        order_idx = {k: i for i, k in enumerate(order)}
        keys.sort(key=lambda x: (order_idx.get(x, 999), x))
    else:
        keys.sort()

    out: list[dict[str, Any]] = []
    for k in keys:
        m = _compute_metrics_from_samples(groups[k], fee_rate=fee_rate)
        out.append(
            {
                "bucket": k,
                "sample_count": m["sample_count"],
                "gross_win_rate": m["gross_win_rate"],
                "net_win_rate": m["net_win_rate"],
                "expectancy_pct": m["expectancy_pct"],
                "profit_loss_ratio": m["profit_loss_ratio"],
                "profit_factor": m["profit_factor"],
            }
        )
    return out


def _resolve_basis_return(metric: DailyStockMetric, effective_horizon: str, entry_basis: str) -> float | None:
    """Compute exact gross percentage return honoring both `return_horizon` and `entry_basis`."""
    if entry_basis == "t1_open":
        if effective_horizon in ("t1_open", "t1_close", "t1_intraday"):
            return metric.ret_t1_intraday
        if effective_horizon == "t3_close":
            if metric.ret_t3_close is None or metric.ret_t1_open is None:
                return None
            denom = 1.0 + metric.ret_t1_open / 100.0
            if denom <= 0:
                return None
            return round(((1.0 + metric.ret_t3_close / 100.0) / denom - 1.0) * 100.0, 4)
        if effective_horizon == "t5_close":
            if metric.ret_t5_close is None or metric.ret_t1_open is None:
                return None
            denom = 1.0 + metric.ret_t1_open / 100.0
            if denom <= 0:
                return None
            return round(((1.0 + metric.ret_t5_close / 100.0) / denom - 1.0) * 100.0, 4)
    col_name = HORIZON_COLUMN_MAP.get(effective_horizon, "ret_t1_close")
    return getattr(metric, col_name, None)


def _is_mock_signal(sig: StrategySignal) -> bool:
    try:
        import json

        snap = json.loads(sig.metrics_snapshot_json or "{}")
        return str(snap.get("data_status", "")).lower() == "mock"
    except Exception:
        return False


def compute_strategy_stats_summary(
    db: Session,
    return_horizon: str = "t1_close",
    fee_rate: float = 0.0012,
    exclude_untradeable: bool = True,
    strategy_profile: str | None = None,
    signal_source: str | None = None,
    signal_direction: str | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    include_neutral: bool = False,
) -> dict[str, Any]:
    """Compute complete KPI summary, daily equal-weight equity/drawdown curve, and multi-dimensional breakdowns.

    Directional rigor:
    - `bullish` signals evaluate `+ret` (long gain).
    - `bearish` signals evaluate `-ret` (avoidance / short direction accuracy).
    - `neutral` signals are excluded from directional win-rate unless explicitly filtered or `include_neutral=True`.
    """
    from app.config import get_settings

    effective_horizon = return_horizon if return_horizon in HORIZON_COLUMN_MAP else "t1_close"
    allow_mock = get_settings().data_mode == "mock"

    stmt = (
        select(StrategySignal, DailyStockMetric)
        .outerjoin(
            DailyStockMetric,
            (StrategySignal.trade_date == DailyStockMetric.trade_date)
            & (StrategySignal.symbol == DailyStockMetric.symbol),
        )
        .order_by(StrategySignal.trade_date.asc(), StrategySignal.created_at.asc())
    )
    if strategy_profile and strategy_profile != "all":
        stmt = stmt.where(StrategySignal.strategy_profile == strategy_profile)
    if signal_source and signal_source != "all":
        stmt = stmt.where(StrategySignal.signal_source == signal_source)
    if signal_direction and signal_direction != "all":
        stmt = stmt.where(StrategySignal.signal_direction == signal_direction)
    if start_date:
        stmt = stmt.where(StrategySignal.trade_date >= start_date)
    if end_date:
        stmt = stmt.where(StrategySignal.trade_date <= end_date)

    joined_rows = db.execute(stmt).all()

    settled_samples: list[dict[str, Any]] = []
    pending_count = 0
    excluded_untradeable_count = 0
    excluded_neutral_count = 0
    excluded_mock_count = 0

    for sig, metric in joined_rows:
        if not allow_mock and _is_mock_signal(sig):
            excluded_mock_count += 1
            continue

        if sig.signal_direction == "neutral" and signal_direction != "neutral" and not include_neutral:
            excluded_neutral_count += 1
            continue

        if metric is None:
            pending_count += 1
            continue
        raw_ret = _resolve_basis_return(metric, effective_horizon, sig.entry_basis or "t_close")
        if raw_ret is None:
            pending_count += 1
            continue

        # Untradeable check: T day one-word board or T+1 open limit-up
        is_untradeable = bool(metric.is_one_word_board) or bool(metric.t1_open_untradeable)
        if exclude_untradeable and is_untradeable:
            excluded_untradeable_count += 1
            continue

        # Directional return: bearish signal succeeds when price drops (-raw_ret)
        dir_ret = -float(raw_ret) if sig.signal_direction == "bearish" else float(raw_ret)

        settled_samples.append(
            {
                "signal_id": sig.id,
                "trade_date": sig.trade_date.isoformat(),
                "symbol": sig.symbol,
                "name": sig.name or metric.name,
                "strategy_profile": sig.strategy_profile,
                "signal_source": sig.signal_source,
                "signal_direction": sig.signal_direction,
                "entry_basis": sig.entry_basis or "t_close",
                "overall_score": sig.overall_score,
                "gross_ret_pct": dir_ret,
                "raw_ret_pct": float(raw_ret),
                "sentiment_cycle": metric.sentiment_cycle or "未知",
                "gap_pct": metric.gap_pct,
                "turnover_rate": metric.turnover_rate,
                "vol_ratio": metric.vol_ratio,
                "is_one_word_board": metric.is_one_word_board,
                "t1_open_untradeable": metric.t1_open_untradeable,
            }
        )

    kpi = _compute_metrics_from_samples(settled_samples, fee_rate=fee_rate)
    kpi["pending_count"] = pending_count
    kpi["excluded_untradeable_count"] = excluded_untradeable_count
    kpi["excluded_neutral_count"] = excluded_neutral_count
    kpi["excluded_mock_count"] = excluded_mock_count
    kpi["return_horizon"] = effective_horizon
    kpi["fee_rate"] = fee_rate
    kpi["exclude_untradeable"] = exclude_untradeable

    dir_labels = {"bullish": "看多信号", "bearish": "看空避险", "neutral": "中性观望"}
    breakdowns = {
        "by_strategy": _aggregate_breakdown(
            settled_samples,
            key_fn=lambda s: STRATEGY_LABELS.get(s["strategy_profile"], s["strategy_profile"]),
            fee_rate=fee_rate,
            order=["短线情绪/题材", "中线波段/趋势", "事件驱动/潜伏", "自定义权重"],
        ),
        "by_direction": _aggregate_breakdown(
            settled_samples,
            key_fn=lambda s: dir_labels.get(s["signal_direction"], s["signal_direction"]),
            fee_rate=fee_rate,
            order=["看多信号", "看空避险", "中性观望"],
        ),
        "by_sentiment_cycle": _aggregate_breakdown(
            settled_samples,
            key_fn=lambda s: s["sentiment_cycle"],
            fee_rate=fee_rate,
            order=["冰点", "修复", "主升", "分歧", "退潮", "未知"],
        ),
        "by_gap_bucket": _aggregate_breakdown(
            settled_samples,
            key_fn=lambda s: _gap_bucket(s["gap_pct"]),
            fee_rate=fee_rate,
            order=["低开(<0%)", "微高开(0~3%)", "中高开(3~7%)", "高开(≥7%)", "无竞价数据"],
        ),
        "by_turnover_bucket": _aggregate_breakdown(
            settled_samples,
            key_fn=lambda s: _turnover_bucket(s["turnover_rate"]),
            fee_rate=fee_rate,
            order=["低换手(<3%)", "活跃(3~8%)", "高换手(8~15%)", "爆量(≥15%)", "未知"],
        ),
        "by_vol_ratio_bucket": _aggregate_breakdown(
            settled_samples,
            key_fn=lambda s: _vol_ratio_bucket(s["vol_ratio"]),
            fee_rate=fee_rate,
            order=["缩量(<0.8)", "平稳(0.8~1.5)", "温和放量(1.5~2.5)", "倍量爆发(≥2.5)", "未知"],
        ),
    }

    return {"kpi": kpi, "breakdowns": breakdowns}


def query_daily_metrics_samples(
    db: Session,
    symbol: str | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    sentiment_cycle: str | None = None,
    strategy_profile: str | None = None,
    min_gap_pct: float | None = None,
    max_gap_pct: float | None = None,
    min_turnover: float | None = None,
    max_turnover: float | None = None,
    min_vol_ratio: float | None = None,
    only_limit_up: bool = False,
    exclude_untradeable: bool = False,
    only_with_signal: bool = False,
    sort_by: str = "trade_date",
    sort_dir: str = "desc",
    page: int = 1,
    page_size: int = 25,
) -> dict[str, Any]:
    """Query daily_stock_metrics enriched with matching strategy_signals for exploration & CSV export."""
    stmt = select(DailyStockMetric)
    if symbol:
        stmt = stmt.where(DailyStockMetric.symbol == symbol.strip())
    if start_date:
        stmt = stmt.where(DailyStockMetric.trade_date >= start_date)
    if end_date:
        stmt = stmt.where(DailyStockMetric.trade_date <= end_date)
    if sentiment_cycle and sentiment_cycle != "all":
        stmt = stmt.where(DailyStockMetric.sentiment_cycle == sentiment_cycle)
    if min_gap_pct is not None:
        stmt = stmt.where(DailyStockMetric.gap_pct >= min_gap_pct)
    if max_gap_pct is not None:
        stmt = stmt.where(DailyStockMetric.gap_pct <= max_gap_pct)
    if min_turnover is not None:
        stmt = stmt.where(DailyStockMetric.turnover_rate >= min_turnover)
    if max_turnover is not None:
        stmt = stmt.where(DailyStockMetric.turnover_rate <= max_turnover)
    if min_vol_ratio is not None:
        stmt = stmt.where(DailyStockMetric.vol_ratio >= min_vol_ratio)
    if only_limit_up:
        stmt = stmt.where(DailyStockMetric.is_limit_up.is_(True))
    if exclude_untradeable:
        stmt = stmt.where(
            DailyStockMetric.is_one_word_board.is_(False),
            (DailyStockMetric.t1_open_untradeable.is_(False) | DailyStockMetric.t1_open_untradeable.is_(None)),
        )

    allowed_sort = {
        "trade_date": DailyStockMetric.trade_date,
        "symbol": DailyStockMetric.symbol,
        "pct_chg": DailyStockMetric.pct_chg,
        "gap_pct": DailyStockMetric.gap_pct,
        "auction_amt_ratio": DailyStockMetric.auction_amt_ratio,
        "amount": DailyStockMetric.amount,
        "turnover_rate": DailyStockMetric.turnover_rate,
        "vol_ratio": DailyStockMetric.vol_ratio,
        "ret_t1_open": DailyStockMetric.ret_t1_open,
        "ret_t1_close": DailyStockMetric.ret_t1_close,
        "ret_t3_close": DailyStockMetric.ret_t3_close,
        "ret_t5_close": DailyStockMetric.ret_t5_close,
    }
    sort_col = allowed_sort.get(sort_by, DailyStockMetric.trade_date)
    order_clause = desc(sort_col) if sort_dir.lower() == "desc" else asc(sort_col)
    stmt = stmt.order_by(order_clause, desc(DailyStockMetric.trade_date))

    metrics_rows = db.scalars(stmt).all()

    # Load matching signals indexed by (trade_date, symbol)
    sig_stmt = select(StrategySignal).order_by(StrategySignal.created_at.desc())
    if strategy_profile and strategy_profile != "all":
        sig_stmt = sig_stmt.where(StrategySignal.strategy_profile == strategy_profile)
    sig_map: dict[tuple[date, str], StrategySignal] = {}
    for sig in db.scalars(sig_stmt).all():
        sig_map.setdefault((sig.trade_date, sig.symbol), sig)

    combined: list[dict[str, Any]] = []
    for m in metrics_rows:
        sig = sig_map.get((m.trade_date, m.symbol))
        if (only_with_signal or (strategy_profile and strategy_profile != "all")) and sig is None:
            continue
        combined.append(
            {
                "trade_date": m.trade_date.isoformat(),
                "symbol": m.symbol,
                "name": m.name,
                "open": m.open,
                "close": m.close,
                "pct_chg": m.pct_chg,
                "gap_pct": m.gap_pct,
                "auction_amt_ratio": m.auction_amt_ratio,
                "auction_source": m.auction_source,
                "closing_auction_dev": m.closing_auction_dev,
                "volume": m.volume,
                "amount": m.amount,
                "turnover_rate": m.turnover_rate,
                "vol_ratio": m.vol_ratio,
                "is_limit_up": m.is_limit_up,
                "is_one_word_board": m.is_one_word_board,
                "consecutive_boards": m.consecutive_boards,
                "sentiment_cycle": m.sentiment_cycle,
                "market_sentiment_score": m.market_sentiment_score,
                "strategy_profile": sig.strategy_profile if sig else None,
                "overall_score": sig.overall_score if sig else None,
                "signal_direction": sig.signal_direction if sig else None,
                "ret_t1_open": m.ret_t1_open,
                "ret_t1_close": m.ret_t1_close,
                "ret_t1_intraday": m.ret_t1_intraday,
                "ret_t1_high": m.ret_t1_high,
                "ret_t1_low": m.ret_t1_low,
                "ret_t3_close": m.ret_t3_close,
                "ret_t5_close": m.ret_t5_close,
                "max_gain_3d": m.max_gain_3d,
                "max_dd_3d": m.max_dd_3d,
                "t1_open_untradeable": m.t1_open_untradeable,
            }
        )

    total = len(combined)
    p = max(1, page)
    ps = max(1, min(500, page_size))
    start_idx = (p - 1) * ps
    return {
        "total": total,
        "page": p,
        "page_size": ps,
        "items": combined[start_idx : start_idx + ps],
    }


def export_samples_to_bom_csv(rows: list[dict[str, Any]]) -> bytes:
    """Serialize sample rows to UTF-8 with BOM (`utf-8-sig`) CSV for Excel/WPS."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "交易日期",
            "股票代码",
            "股票名称",
            "收盘价",
            "当日涨跌幅(%)",
            "竞价涨幅(%)",
            "竞价占昨额比(%)",
            "竞价数据源",
            "尾盘偏离(%)",
            "成交额(万元)",
            "换手率(%)",
            "量比",
            "情绪周期",
            "策略预设",
            "综合评分",
            "次日开盘(%)",
            "次日收盘(%)",
            "次日日内(%)",
            "次日最高(%)",
            "次日最低(%)",
            "3日收盘(%)",
            "5日收盘(%)",
            "3日最大冲高(%)",
            "3日最大回撤(%)",
            "T日一字板",
            "T+1开盘不可买",
        ]
    )

    def _fmt(v: Any) -> str:
        if v is None:
            return ""
        if isinstance(v, bool):
            return "是" if v else "否"
        return str(v)

    for r in rows:
        amt_wan = round(float(r["amount"]) / 1e4, 2) if r.get("amount") is not None else ""
        writer.writerow(
            [
                r.get("trade_date", ""),
                r.get("symbol", ""),
                r.get("name", ""),
                _fmt(r.get("close")),
                _fmt(r.get("pct_chg")),
                _fmt(r.get("gap_pct")),
                _fmt(r.get("auction_amt_ratio")),
                _fmt(r.get("auction_source")),
                _fmt(r.get("closing_auction_dev")),
                amt_wan,
                _fmt(r.get("turnover_rate")),
                _fmt(r.get("vol_ratio")),
                _fmt(r.get("sentiment_cycle")),
                _fmt(r.get("strategy_profile")),
                _fmt(r.get("overall_score")),
                _fmt(r.get("ret_t1_open")),
                _fmt(r.get("ret_t1_close")),
                _fmt(r.get("ret_t1_intraday")),
                _fmt(r.get("ret_t1_high")),
                _fmt(r.get("ret_t1_low")),
                _fmt(r.get("ret_t3_close")),
                _fmt(r.get("ret_t5_close")),
                _fmt(r.get("max_gain_3d")),
                _fmt(r.get("max_dd_3d")),
                _fmt(r.get("is_one_word_board")),
                _fmt(r.get("t1_open_untradeable")),
            ]
        )

    return buf.getvalue().encode("utf-8-sig")
