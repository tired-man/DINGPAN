"""APScheduler jobs strictly bound to Asia/Shanghai A-share trading windows.

Windows implemented:
- 09:15–09:19: Low-freq cancelable call auction ticks (core pool <= 20)
- 09:20–09:24: High-freq locked call auction ticks + real-time WS push
- 09:25:30–09:29: Morning auction settle snapshot + 9:26 AI morning briefing
- 09:30–11:30 & 13:00–14:56: Continuous news, market sentiment & anomaly snapshots
- 14:57–15:00: Closing auction capture (14:57 vs 15:00 deviation)
- 15:30: Daily stock facts archive UPSERT -> daily_stock_metrics
- 16:00: Forward return backfill & strategy_signals settlement
"""

from __future__ import annotations

import json
import logging
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.collectors.manager import collector_manager
from app.collectors.stock_directory import ensure_stock_directory_seeded
from app.config import get_settings
from app.db.models import (
    AuctionMarketSummary,
    AuctionSnapshot,
    AuctionTick,
    DailyStockMetric,
    MarketSentimentSnapshot,
    NewsItem,
    Watchlist,
)
from app.db.session import get_session_factory
from app.db.upsert import upsert_rows
from app.engines.auction_engine import (
    analyze_stock_auction_ticks,
    classify_closing_auction,
    classify_market_auction_regime,
)
from app.engines.sentiment_engine import compute_sentiment
from app.runtime_state import runtime_state
from app.timezone import SHANGHAI_TZ, is_trading_day, latest_trading_day, now_shanghai, prev_trading_day
from app.ws.manager import ws_manager

logger = logging.getLogger("dingpan.scheduler")

DEFAULT_DEMO_AUCTION_SYMBOLS = ["300308", "688981", "300750", "002594", "600519", "300059"]

_scheduler: Any | None = None


def _allow_mock_persist() -> bool:
    """Only allow persisting Mock records when explicitly running in DATA_MODE=mock."""
    return get_settings().data_mode == "mock"


def get_core_auction_symbols(db: Session, include_prev_limit_up: bool = True) -> list[tuple[str, str]]:
    """Return up to 20 is_auction_core=True watchlist items plus yesterday's limit-up pool (deduplicated)."""
    max_core = get_settings().max_auction_core_stocks
    rows = db.scalars(
        select(Watchlist)
        .where(Watchlist.is_auction_core.is_(True))
        .order_by(Watchlist.created_at.asc())
        .limit(max_core)
    ).all()
    items: list[tuple[str, str]] = [(r.symbol, r.name) for r in rows]

    if not items:
        any_wl = db.scalars(select(Watchlist).order_by(Watchlist.created_at.asc()).limit(6)).all()
        if any_wl:
            items = [(r.symbol, r.name) for r in any_wl]
        else:
            ensure_stock_directory_seeded(db)
            for sym in DEFAULT_DEMO_AUCTION_SYMBOLS:
                info = collector_manager.resolve_stock_info(sym, db=db, allow_live=False)
                items.append((sym, info["name"] if info else sym))

    if include_prev_limit_up:
        seen = {s for s, _ in items}
        prev_td = prev_trading_day(latest_trading_day())
        prev_lu_rows = db.scalars(
            select(DailyStockMetric)
            .where(DailyStockMetric.trade_date == prev_td, DailyStockMetric.is_limit_up.is_(True))
            .order_by(DailyStockMetric.consecutive_boards.desc(), DailyStockMetric.amount.desc())
            .limit(10)
        ).all()
        for r in prev_lu_rows:
            if r.symbol not in seen:
                seen.add(r.symbol)
                items.append((r.symbol, r.name or r.symbol))
    return items


def collect_and_persist_auction_ticks(
    db: Session,
    trade_date: date | None = None,
    phase_label: str = "locked_920_925",
    force_live: bool = False,
    broadcast: bool = False,
) -> list[dict]:
    """Collect and persist 9:15-9:25 auction ticks and per-stock snapshots for core + prev-limit-up pool."""
    td = trade_date or latest_trading_day()
    core_items = get_core_auction_symbols(db, include_prev_limit_up=True)
    now = now_shanghai()
    snapshots_out: list[dict] = []
    allow_mock_db = _allow_mock_persist()

    for sym, name in core_items:
        ticks, status = collector_manager.get_pre_auction_ticks(sym, trade_date=td, db=db, force_live=force_live)
        is_mock = status == "Mock"
        if ticks and (not is_mock or allow_mock_db):
            tick_rows = [
                {
                    "trade_date": td,
                    "symbol": sym,
                    "tick_time": str(t["tick_time"])[:8],
                    "price": float(t["price"]),
                    "pre_close": float(t["pre_close"]),
                    "pct_chg": float(t["pct_chg"]),
                    "volume": float(t.get("volume") or 0.0),
                    "amount": float(t.get("amount") or 0.0),
                    "unmatched_volume": t.get("unmatched_volume"),
                    "phase": str(t.get("phase") or phase_label),
                    "data_source": str(t.get("data_source") or "mock"),
                    "recorded_at": now,
                }
                for t in ticks
            ]
            upsert_rows(
                db,
                AuctionTick,
                tick_rows,
                index_elements=["trade_date", "symbol", "tick_time"],
                update_columns=["price", "pre_close", "pct_chg", "volume", "amount", "phase", "data_source", "recorded_at"],
            )

        # Estimate previous day amount from K-line for auction_amt_ratio
        prev_day_amount: float | None = None
        try:
            bars, _ = collector_manager.get_kline(sym, period="daily", count=5)
            if bars:
                prev_bar = bars[-2] if len(bars) >= 2 and bars[-1]["trade_date"] == td.isoformat() else bars[-1]
                prev_day_amount = float(prev_bar.get("amount") or 0.0) or None
        except Exception:
            prev_day_amount = None

        snap = analyze_stock_auction_ticks(
            symbol=sym,
            name=name,
            trade_date=td,
            ticks=ticks,
            prev_day_amount=prev_day_amount,
        )
        if not is_mock or allow_mock_db:
            upsert_rows(
                db,
                AuctionSnapshot,
                [
                    {
                        "trade_date": td,
                        "symbol": sym,
                        "name": name,
                        "pre_close": snap["pre_close"],
                        "open_price": snap["open_price"],
                        "gap_pct": snap["gap_pct"],
                        "auction_volume": snap["auction_volume"],
                        "auction_amount": snap["auction_amount"],
                        "prev_day_amount": snap["prev_day_amount"],
                        "auction_amt_ratio": snap["auction_amt_ratio"],
                        "peak_915_920_pct": snap["peak_915_920_pct"],
                        "price_920": snap["price_920"],
                        "price_925": snap["price_925"],
                        "pre_drop_flag": snap["pre_drop_flag"],
                        "late_surge_flag": snap["late_surge_flag"],
                        "auction_tag": snap["auction_tag"],
                        "auction_source": snap["auction_source"],
                        "updated_at": now,
                    }
                ],
                index_elements=["trade_date", "symbol"],
                update_columns=[
                    "name",
                    "pre_close",
                    "open_price",
                    "gap_pct",
                    "auction_volume",
                    "auction_amount",
                    "prev_day_amount",
                    "auction_amt_ratio",
                    "peak_915_920_pct",
                    "price_920",
                    "price_925",
                    "pre_drop_flag",
                    "late_surge_flag",
                    "auction_tag",
                    "auction_source",
                    "updated_at",
                ],
            )
        snap["ticks"] = ticks
        snapshots_out.append(snap)

    db.commit()
    if broadcast:
        ws_manager.broadcast_threadsafe(
            "auction_tick",
            {
                "trade_date": td.isoformat(),
                "phase": phase_label,
                "count": len(snapshots_out),
                "items": [
                    {
                        "symbol": s["symbol"],
                        "name": s["name"],
                        "gap_pct": s["gap_pct"],
                        "auction_tag": s["auction_tag"],
                        "pre_drop_flag": s["pre_drop_flag"],
                        "late_surge_flag": s["late_surge_flag"],
                    }
                    for s in snapshots_out
                ],
            },
        )
    return snapshots_out


def collect_and_persist_sentiment(
    db: Session, force_live: bool = False, broadcast: bool = False
) -> dict:
    """Fetch breadth, compute 0-100 sentiment score & cycle, and UPSERT real snapshots."""
    breadth, status = collector_manager.get_market_breadth(db=db, force_live=force_live)
    prev_row = db.scalar(
        select(MarketSentimentSnapshot)
        .where(MarketSentimentSnapshot.data_source != "mock")
        .order_by(MarketSentimentSnapshot.snapshot_time.desc())
        .limit(1)
    )
    prev_score = prev_row.sentiment_score if prev_row else None
    result = compute_sentiment(breadth, prev_score=prev_score)
    now = now_shanghai()
    td = breadth.get("trade_date") or latest_trading_day()
    bucket = now.strftime("%H:%M")

    if status != "Mock" or _allow_mock_persist():
        upsert_rows(
            db,
            MarketSentimentSnapshot,
            [
                {
                    "trade_date": td,
                    "snapshot_bucket": bucket,
                    "snapshot_time": now,
                    "up_count": result["up_count"],
                    "down_count": result["down_count"],
                    "flat_count": result["flat_count"],
                    "limit_up_count": result["limit_up_count"],
                    "limit_down_count": result["limit_down_count"],
                    "broken_board_count": result["broken_board_count"],
                    "broken_board_rate": result["broken_board_rate"],
                    "max_consecutive_boards": result["max_consecutive_boards"],
                    "prev_limit_up_premium": result["prev_limit_up_premium"],
                    "total_market_amount": result["total_market_amount"],
                    "vol_change_ratio": result["vol_change_ratio"],
                    "sentiment_score": result["sentiment_score"],
                    "sentiment_cycle": result["sentiment_cycle"],
                    "data_source": status.lower(),
                }
            ],
            index_elements=["trade_date", "snapshot_bucket"],
        )
        db.commit()
    result["data_source"] = status
    result["snapshot_time"] = now.isoformat()
    if broadcast:
        ws_manager.broadcast_threadsafe("sentiment", result)
    return result


def collect_and_persist_news(
    db: Session, limit: int = 30, force_live: bool = False, broadcast: bool = False
) -> list[dict]:
    """Fetch CLS/Eastmoney news, deduplicate by content_hash, and run Phase 3 processor if present."""
    items, status = collector_manager.get_news(limit=limit, db=db, force_live=force_live)
    if not items:
        return []

    # Optional Phase 3 AI news cleaning/tagging hook
    try:
        from app.ai.news_processor import process_news_batch

        items = process_news_batch(items)
    except ImportError:
        pass
    except Exception as exc:
        logger.warning("AI news processor failed, storing raw news: %s", exc)

    now = now_shanghai()
    rows = [
        {
            "source": str(it.get("source") or "cls")[:32],
            "published_at": it.get("published_at") or now,
            "title": str(it.get("title") or "")[:512],
            "content": str(it.get("content") or ""),
            "content_hash": str(it["content_hash"])[:64],
            "sentiment": str(it.get("sentiment") or "neutral")[:16],
            "impact_level": int(it.get("impact_level") or 2),
            "related_sectors_json": json.dumps(it.get("related_sectors") or [], ensure_ascii=False),
            "related_stocks_json": json.dumps(it.get("related_stocks") or [], ensure_ascii=False),
            "ai_summary": str(it.get("ai_summary") or ""),
            "ai_processed": bool(it.get("ai_processed", False)),
            "created_at": now,
        }
        for it in items
    ]
    upsert_rows(
        db,
        NewsItem,
        rows,
        index_elements=["content_hash"],
        update_columns=["sentiment", "impact_level", "related_sectors_json", "related_stocks_json", "ai_summary", "ai_processed"],
    )
    db.commit()
    if broadcast:
        ws_manager.broadcast_threadsafe("news", {"count": len(rows), "data_source": status, "latest": rows[:3]})
    return items


def settle_morning_auction_and_briefing(
    db: Session, trade_date: date | None = None, force_live: bool = False
) -> dict:
    """9:25:30-9:29 morning auction settlement + 9:26 AI briefing generation."""
    td = trade_date or latest_trading_day()
    snaps = collect_and_persist_auction_ticks(db, trade_date=td, phase_label="settle_925", force_live=force_live)
    market_stats, status = collector_manager.get_auction_market_stats(trade_date=td, force_live=force_live)
    regime = classify_market_auction_regime(market_stats)

    briefing_text = (
        f"【{td.isoformat()} 9:26 早盘竞价简报】全市场竞价定性：{regime}。"
        f"昨日涨停今日竞价平均溢价 {market_stats['prev_limit_up_avg_gap']:+.2f}%，"
        f"高开占比 {market_stats['high_open_ratio']:.1f}%，竞价涨停 {market_stats['auction_limit_up_count']} 家、"
        f"跌停 {market_stats['auction_limit_down_count']} 家。"
    )
    briefing_json: dict = {
        "regime": regime,
        "highlights": [
            f"{s['name']}({s['symbol']}): 竞价 {s['gap_pct']:+.2f}% [{s['auction_tag']}]"
            for s in snaps
            if s.get("gap_pct") is not None
        ][:6],
        "mode": "rule_fallback",
    }

    # Optional Phase 3 AI reasoning briefing hook (idempotent per trade_date to avoid wasting LLM quota)
    existing_summary = db.scalar(
        select(AuctionMarketSummary).where(AuctionMarketSummary.trade_date == td)
    )
    existing_briefing_json = (
        json.loads(existing_summary.ai_briefing_json or "{}")
        if existing_summary and existing_summary.ai_briefing_json
        else {}
    )
    if existing_summary and existing_briefing_json.get("mode") == "llm" and not force_live:
        briefing_text = existing_summary.ai_briefing_text
        briefing_json = existing_briefing_json
    else:
        try:
            from app.ai.analyzer import generate_morning_auction_briefing

            ai_out = generate_morning_auction_briefing(
                trade_date=td,
                market_stats={**market_stats, "market_auction_label": regime},
                core_snapshots=snaps,
            )
            if ai_out:
                briefing_text = ai_out.get("summary_text", briefing_text)
                briefing_json = ai_out
        except ImportError:
            pass
        except Exception as exc:
            logger.warning("Morning AI briefing fallback triggered: %s", exc)

    now = now_shanghai()
    if status != "Mock" or _allow_mock_persist():
        upsert_rows(
            db,
            AuctionMarketSummary,
            [
                {
                    "trade_date": td,
                    "prev_limit_up_avg_gap": float(market_stats["prev_limit_up_avg_gap"]),
                    "auction_limit_up_count": int(market_stats["auction_limit_up_count"]),
                    "auction_limit_down_count": int(market_stats["auction_limit_down_count"]),
                    "high_open_ratio": float(market_stats["high_open_ratio"]),
                    "low_open_ratio": float(market_stats["low_open_ratio"]),
                    "flat_open_ratio": float(market_stats["flat_open_ratio"]),
                    "market_auction_label": regime,
                    "ai_briefing_text": briefing_text,
                    "ai_briefing_json": json.dumps(briefing_json, ensure_ascii=False),
                    "data_source": status.lower(),
                    "created_at": now,
                    "updated_at": now,
                }
            ],
            index_elements=["trade_date"],
            update_columns=[
                "prev_limit_up_avg_gap",
                "auction_limit_up_count",
                "auction_limit_down_count",
                "high_open_ratio",
                "low_open_ratio",
                "flat_open_ratio",
                "market_auction_label",
                "ai_briefing_text",
                "ai_briefing_json",
                "data_source",
                "updated_at",
            ],
        )
        db.commit()
    return {
        "trade_date": td.isoformat(),
        **market_stats,
        "market_auction_label": regime,
        "ai_briefing_text": briefing_text,
        "ai_briefing_json": briefing_json,
        "data_source": status,
    }


def collect_and_persist_closing_auction(
    db: Session, trade_date: date | None = None, force_live: bool = False, broadcast: bool = False
) -> list[dict]:
    """14:57-15:00 closing auction capture & anomaly classification."""
    td = trade_date or latest_trading_day()
    core_items = get_core_auction_symbols(db, include_prev_limit_up=False)
    symbols = [s for s, _ in core_items]
    name_map = dict(core_items)
    raw_items, status = collector_manager.get_closing_auction_anomalies(symbols, trade_date=td, force_live=force_live)

    now = now_shanghai()
    enriched: list[dict] = []
    allow_mock_db = _allow_mock_persist()
    for item in raw_items:
        sym = item["symbol"]
        sym_name = item.get("name") or name_map.get(sym, sym)
        cls_res = classify_closing_auction(
            price_1457=float(item["price_1457"]),
            close_price_1500=float(item["close_price_1500"]),
            pre_close=item.get("pre_close"),
            symbol=sym,
            name=sym_name,
        )
        row = {
            "trade_date": td,
            "symbol": sym,
            "name": sym_name,
            "price_1457": float(item["price_1457"]),
            "close_price_1500": float(item["close_price_1500"]),
            "closing_auction_dev": cls_res["closing_auction_dev"],
            "closing_anomaly_type": cls_res["closing_anomaly_type"],
            "auction_source": str(item.get("data_source") or status.lower()),
            "updated_at": now,
        }
        if status != "Mock" or allow_mock_db:
            upsert_rows(
                db,
                AuctionSnapshot,
                [row],
                index_elements=["trade_date", "symbol"],
                update_columns=["price_1457", "close_price_1500", "closing_auction_dev", "closing_anomaly_type", "updated_at"],
            )
        enriched.append(
            {
                "trade_date": td.isoformat(),
                "symbol": sym,
                "name": row["name"],
                "price_1457": row["price_1457"],
                "close_price_1500": row["close_price_1500"],
                "closing_auction_dev": row["closing_auction_dev"],
                "closing_anomaly_type": row["closing_anomaly_type"],
                "data_source": status,
            }
        )
    if status != "Mock" or allow_mock_db:
        db.commit()
    if broadcast:
        ws_manager.broadcast_threadsafe("anomaly", {"kind": "closing_auction", "items": enriched[:6]})
    return enriched


def _run_job_safe(job_id: str, fn) -> None:
    if not is_trading_day():
        return
    runtime_state.mark_job_run(job_id)
    session = get_session_factory()()
    try:
        fn(session)
    except Exception as exc:
        logger.exception("Scheduled job '%s' failed: %s", job_id, exc)
    finally:
        session.close()


def _job_auction_cancelable() -> None:
    _run_job_safe(
        "auction_cancelable_915_920",
        lambda db: collect_and_persist_auction_ticks(db, phase_label="cancelable_915_920", force_live=True, broadcast=True),
    )


def _job_auction_locked() -> None:
    _run_job_safe(
        "auction_locked_920_925",
        lambda db: collect_and_persist_auction_ticks(db, phase_label="locked_920_925", force_live=True, broadcast=True),
    )


def _job_auction_settle() -> None:
    _run_job_safe(
        "auction_settle_926",
        lambda db: settle_morning_auction_and_briefing(db, force_live=True),
    )


def _job_continuous_market() -> None:
    def _task(db: Session) -> None:
        collect_and_persist_news(db, limit=30, force_live=True, broadcast=True)
        collect_and_persist_sentiment(db, force_live=True, broadcast=True)
        try:
            from app.engines.alert_engine import evaluate_active_alerts
            from app.engines.short_term_engine import scan_watchlist_short_term_anomalies

            scan_watchlist_short_term_anomalies(db, broadcast=True)
            evaluate_active_alerts(db, broadcast=True)
        except Exception as exc:
            logger.warning("Intraday alert evaluation failed: %s", exc)

    _run_job_safe("continuous_news_sentiment", _task)


def _job_short_term_radar() -> None:
    def _task(db: Session) -> None:
        from app.engines.alert_engine import evaluate_active_alerts
        from app.engines.short_term_engine import scan_watchlist_short_term_anomalies

        scan_watchlist_short_term_anomalies(db, broadcast=True)
        evaluate_active_alerts(db, broadcast=True)

    _run_job_safe("short_term_intraday_radar", _task)


def _job_closing_auction() -> None:
    _run_job_safe(
        "closing_auction_1457_1500",
        lambda db: collect_and_persist_closing_auction(db, force_live=True, broadcast=True),
    )


def _job_daily_archive() -> None:
    def _task(db: Session) -> None:
        try:
            from app.engines.archive_engine import run_daily_close_archive

            run_daily_close_archive(db)
        except ImportError:
            logger.info("Archive engine not yet installed (Phase 4)")

    _run_job_safe("daily_archive_1530", _task)


def _job_forward_return_backfill() -> None:
    def _task(db: Session) -> None:
        try:
            from app.engines.archive_engine import backfill_forward_returns

            backfill_forward_returns(db)
        except ImportError:
            logger.info("Forward return backfill engine not yet installed (Phase 4)")

    _run_job_safe("forward_return_settle_1600", _task)


def start_scheduler() -> Any | None:
    global _scheduler
    settings = get_settings()
    if not settings.enable_scheduler:
        runtime_state.scheduler_running = False
        runtime_state.scheduler_jobs = []
        logger.info("Scheduler disabled via ENABLE_SCHEDULER=false")
        return None

    if _scheduler is not None and _scheduler.running:
        return _scheduler

    from apscheduler.schedulers.background import BackgroundScheduler
    from apscheduler.triggers.cron import CronTrigger

    sched = BackgroundScheduler(timezone=SHANGHAI_TZ)

    # 9:15–9:19 cancelable call auction (every 30s)
    sched.add_job(
        _job_auction_cancelable,
        CronTrigger(day_of_week="mon-fri", hour=9, minute="15-19", second="0,30", timezone=SHANGHAI_TZ),
        id="auction_cancelable_915_920",
        replace_existing=True,
        max_instances=1,
    )
    # 9:20–9:24 locked call auction (every 15s)
    sched.add_job(
        _job_auction_locked,
        CronTrigger(day_of_week="mon-fri", hour=9, minute="20-24", second="0,15,30,45", timezone=SHANGHAI_TZ),
        id="auction_locked_920_925",
        replace_existing=True,
        max_instances=1,
    )
    # 9:26 morning auction settle & AI briefing
    sched.add_job(
        _job_auction_settle,
        CronTrigger(day_of_week="mon-fri", hour=9, minute=26, second=0, timezone=SHANGHAI_TZ),
        id="auction_settle_926",
        replace_existing=True,
        max_instances=1,
    )
    # 9:30–11:30 morning continuous session (strictly stops at 11:30 — never runs during 11:31-12:59 lunch)
    sched.add_job(
        _job_continuous_market,
        CronTrigger(day_of_week="mon-fri", hour=9, minute="30-59/2", timezone=SHANGHAI_TZ),
        id="continuous_morning_9",
        replace_existing=True,
        max_instances=1,
    )
    sched.add_job(
        _job_continuous_market,
        CronTrigger(day_of_week="mon-fri", hour=10, minute="*/2", timezone=SHANGHAI_TZ),
        id="continuous_morning_10",
        replace_existing=True,
        max_instances=1,
    )
    sched.add_job(
        _job_continuous_market,
        CronTrigger(day_of_week="mon-fri", hour=11, minute="0-30/2", timezone=SHANGHAI_TZ),
        id="continuous_morning_11",
        replace_existing=True,
        max_instances=1,
    )
    # 13:00–14:56 afternoon continuous session (strictly stops before 14:57 closing auction)
    sched.add_job(
        _job_continuous_market,
        CronTrigger(day_of_week="mon-fri", hour=13, minute="*/2", timezone=SHANGHAI_TZ),
        id="continuous_afternoon_13",
        replace_existing=True,
        max_instances=1,
    )
    sched.add_job(
        _job_continuous_market,
        CronTrigger(day_of_week="mon-fri", hour=14, minute="0-56/2", timezone=SHANGHAI_TZ),
        id="continuous_afternoon_14",
        replace_existing=True,
        max_instances=1,
    )
    # 9:30–11:30 & 13:00–14:56 high-frequency 30s short-term watchlist anomaly radar
    sched.add_job(
        _job_short_term_radar,
        CronTrigger(day_of_week="mon-fri", hour=9, minute="30-59", second="15,45", timezone=SHANGHAI_TZ),
        id="short_term_radar_9",
        replace_existing=True,
        max_instances=1,
    )
    sched.add_job(
        _job_short_term_radar,
        CronTrigger(day_of_week="mon-fri", hour=10, minute="*", second="15,45", timezone=SHANGHAI_TZ),
        id="short_term_radar_10",
        replace_existing=True,
        max_instances=1,
    )
    sched.add_job(
        _job_short_term_radar,
        CronTrigger(day_of_week="mon-fri", hour=11, minute="0-30", second="15,45", timezone=SHANGHAI_TZ),
        id="short_term_radar_11",
        replace_existing=True,
        max_instances=1,
    )
    sched.add_job(
        _job_short_term_radar,
        CronTrigger(day_of_week="mon-fri", hour=13, minute="*", second="15,45", timezone=SHANGHAI_TZ),
        id="short_term_radar_13",
        replace_existing=True,
        max_instances=1,
    )
    sched.add_job(
        _job_short_term_radar,
        CronTrigger(day_of_week="mon-fri", hour=14, minute="0-56", second="15,45", timezone=SHANGHAI_TZ),
        id="short_term_radar_14",
        replace_existing=True,
        max_instances=1,
    )
    # 14:58 & 15:00 closing call auction
    sched.add_job(
        _job_closing_auction,
        CronTrigger(day_of_week="mon-fri", hour=14, minute=58, second=30, timezone=SHANGHAI_TZ),
        id="closing_auction_1458",
        replace_existing=True,
        max_instances=1,
    )
    sched.add_job(
        _job_closing_auction,
        CronTrigger(day_of_week="mon-fri", hour=15, minute=0, second=20, timezone=SHANGHAI_TZ),
        id="closing_auction_1500",
        replace_existing=True,
        max_instances=1,
    )
    # 15:30 daily stock fact archive
    sched.add_job(
        _job_daily_archive,
        CronTrigger(day_of_week="mon-fri", hour=15, minute=30, second=0, timezone=SHANGHAI_TZ),
        id="daily_archive_1530",
        replace_existing=True,
        max_instances=1,
    )
    # 16:00 forward return backfill & strategy settlement
    sched.add_job(
        _job_forward_return_backfill,
        CronTrigger(day_of_week="mon-fri", hour=16, minute=0, second=0, timezone=SHANGHAI_TZ),
        id="forward_return_settle_1600",
        replace_existing=True,
        max_instances=1,
    )

    sched.start()
    _scheduler = sched
    runtime_state.scheduler_running = True
    runtime_state.scheduler_jobs = [j.id for j in sched.get_jobs()]
    logger.info("APScheduler started in Asia/Shanghai with %d jobs", len(runtime_state.scheduler_jobs))
    return sched


def stop_scheduler() -> None:
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None
    runtime_state.scheduler_running = False
