"""Market overview, sentiment cycle, K-line technical analysis, capital flow, news & search endpoints."""

from __future__ import annotations

import json

from datetime import date

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.collectors.manager import collector_manager
from app.collectors.stock_directory import (
    ensure_stock_directory_seeded,
    is_valid_cn_security_code,
    price_precision_for_symbol,
    search_stocks,
    upsert_stock_directory_entry,
)
from app.db.models import MarketSentimentSnapshot, NewsItem, Watchlist
from app.db.session import get_db
from app.engines.technical_engine import compute_technical_analysis
from app.scheduler.jobs import collect_and_persist_news, collect_and_persist_sentiment
from app.timezone import get_trading_phase, now_shanghai, trading_phase_label

router = APIRouter(prefix="/api/market", tags=["market"])


class BatchQuotesRequest(BaseModel):
    symbols: list[str] = Field(default_factory=list, max_length=80)
    force_refresh: bool = False


@router.get("/overview")
def market_overview(
    force_refresh: bool = False,
    db: Session = Depends(get_db),
) -> dict:
    """Global top bar data: major indices, market amount, sentiment temperature & cycle, data status."""
    # Pre-fetch indices in background thread while sentiment breadth runs on main session
    fut_idx = collector_manager.executor.submit(
        collector_manager.get_indices, force_refresh
    )
    sentiment = collect_and_persist_sentiment(db, force_live=force_refresh)
    indices, idx_status = fut_idx.result()
    now_cst = now_shanghai()
    phase = get_trading_phase(now_cst)

    # Combine status conservatively: Live > Cached > Mock
    status_rank = {"Live": 3, "Cached": 2, "Mock": 1}
    sent_status = sentiment.get("data_source", "Mock")
    overall_status = idx_status if status_rank.get(idx_status, 0) <= status_rank.get(sent_status, 0) else sent_status

    return {
        "indices": indices,
        "indices_status": idx_status,
        "sentiment": sentiment,
        "sentiment_status": sent_status,
        "data_status": overall_status,
        "shanghai_time": now_cst.isoformat(),
        "shanghai_display": now_cst.strftime("%Y-%m-%d %H:%M:%S"),
        "trading_phase": phase.value,
        "trading_phase_label": trading_phase_label(phase),
    }


@router.get("/sentiment")
def market_sentiment_history(
    limit: int = Query(default=20, ge=1, le=100),
    force_refresh: bool = False,
    db: Session = Depends(get_db),
) -> dict:
    latest = collect_and_persist_sentiment(db, force_live=force_refresh)
    rows = db.scalars(
        select(MarketSentimentSnapshot)
        .order_by(MarketSentimentSnapshot.snapshot_time.desc())
        .limit(limit)
    ).all()
    history = [
        {
            "trade_date": r.trade_date.isoformat(),
            "snapshot_bucket": r.snapshot_bucket,
            "snapshot_time": r.snapshot_time.isoformat() if r.snapshot_time else None,
            "sentiment_score": r.sentiment_score,
            "sentiment_cycle": r.sentiment_cycle,
            "up_count": r.up_count,
            "down_count": r.down_count,
            "limit_up_count": r.limit_up_count,
            "limit_down_count": r.limit_down_count,
            "broken_board_rate": r.broken_board_rate,
            "max_consecutive_boards": r.max_consecutive_boards,
            "prev_limit_up_premium": r.prev_limit_up_premium,
            "total_market_amount": r.total_market_amount,
            "vol_change_ratio": r.vol_change_ratio,
        }
        for r in reversed(rows)
    ]
    return {"latest": latest, "history": history}


@router.get("/snapshot/{symbol}")
def stock_realtime_snapshot(
    symbol: str,
    force_refresh: bool = False,
    db: Session = Depends(get_db),
) -> dict:
    """Bundled low-latency intraday snapshot: 1-min chart + 5-level order book + board limit/seal metrics + short-term signals."""
    from app.engines.short_term_engine import (
        DEFAULT_SENTINEL_CONFIG,
        short_term_tracker,
    )

    ensure_stock_directory_seeded(db)
    sym = symbol.strip()
    min_payload, min_status, book, book_status = collector_manager.get_realtime_snapshot(
        sym, force_live=force_refresh
    )
    q_name = str(book.get("name") or (min_payload.get("quote") or {}).get("name") or "").strip()
    if book_status != "Mock" and q_name and q_name != sym:
        info = upsert_stock_directory_entry(db, sym, q_name, book.get("market"))
    else:
        info = collector_manager.resolve_stock_info(sym, db=db, allow_live=True)

    points = min_payload.get("points", [])
    enriched_book = {**book, "symbol": sym, "name": info["name"]}
    board_metrics, live_signals = short_term_tracker.evaluate_quote(
        enriched_book,
        DEFAULT_SENTINEL_CONFIG,
        minute_points=points,
        respect_cooldown=False,
    )
    now_str = now_shanghai().strftime("%H:%M:%S")
    td_str = min_payload.get("trade_date") or now_shanghai().date().isoformat()

    return {
        "stock": info,
        "trade_date": td_str,
        "updated_at": now_str,
        "data_status": min_status,
        "minute": {
            "stock": info,
            "trade_date": td_str,
            "pre_close": min_payload.get("pre_close", 0.0),
            "points": points,
            "quote": enriched_book,
            "data_status": min_status,
            "provider": min_payload.get("data_source", "unknown"),
            "updated_at": now_str,
        },
        "orderbook": {
            "stock": info,
            "data_status": book_status,
            "provider": book.get("data_source", "unknown"),
            "updated_at": now_str,
            "book": enriched_book,
        },
        "board_metrics": board_metrics,
        "live_signals": live_signals,
    }


@router.get("/minute/{symbol}")
def stock_intraday_minute(
    symbol: str,
    force_refresh: bool = False,
    db: Session = Depends(get_db),
) -> dict:
    """Return today's 1-minute time-sharing chart (price + VWAP + volume + pre_close + live quote summary)."""
    ensure_stock_directory_seeded(db)
    sym = symbol.strip()
    payload, status = collector_manager.get_intraday_minute(sym, force_live=force_refresh)
    q = payload.get("quote") or {}
    q_name = str(q.get("name") or "").strip()
    if status != "Mock" and q_name and q_name != sym:
        info = upsert_stock_directory_entry(db, sym, q_name, q.get("market"))
    else:
        info = collector_manager.resolve_stock_info(sym, db=db, allow_live=True)

    return {
        "stock": info,
        "trade_date": payload.get("trade_date") or now_shanghai().date().isoformat(),
        "pre_close": payload.get("pre_close", 0.0),
        "points": payload.get("points", []),
        "quote": q or None,
        "data_status": status,
        "provider": payload.get("data_source", "unknown"),
        "updated_at": now_shanghai().strftime("%H:%M:%S"),
    }


@router.get("/orderbook/{symbol}")
def stock_order_book(
    symbol: str,
    force_refresh: bool = False,
    db: Session = Depends(get_db),
) -> dict:
    """Return complete 5-level bids/asks, bid-ask ratio/diff, outer/inner vol, and recent trade ticks."""
    ensure_stock_directory_seeded(db)
    sym = symbol.strip()
    book, status = collector_manager.get_order_book(sym, force_live=force_refresh)
    q_name = str(book.get("name") or "").strip()
    if status != "Mock" and q_name and q_name != sym:
        info = upsert_stock_directory_entry(db, sym, q_name, book.get("market"))
    else:
        info = collector_manager.resolve_stock_info(sym, db=db, allow_live=True)

    return {
        "stock": info,
        "data_status": status,
        "provider": book.get("data_source", "unknown"),
        "updated_at": now_shanghai().strftime("%H:%M:%S"),
        "book": book,
    }


@router.post("/quotes/batch")
def batch_realtime_quotes(
    payload: BatchQuotesRequest,
    db: Session = Depends(get_db),
) -> dict:
    """Batch real-time quotes for watchlist items (single upstream request)."""
    quotes, status = collector_manager.get_batch_quotes(
        payload.symbols, force_live=payload.force_refresh
    )
    return {
        "data_status": status,
        "updated_at": now_shanghai().strftime("%H:%M:%S"),
        "items": quotes,
    }


@router.get("/depth")
def market_depth_overview(
    trade_date: date | None = None,
    force_refresh: bool = False,
) -> dict:
    """Industry & concept sector rankings, consecutive-board limit-up ladder, broken & limit-down pools."""
    depth, status = collector_manager.get_market_depth(trade_date=trade_date, force_live=force_refresh)
    return {
        "data_status": status,
        "updated_at": now_shanghai().strftime("%H:%M:%S"),
        **depth,
    }


@router.get("/kline/{symbol}")
def stock_kline_with_technicals(
    symbol: str,
    period: str = Query(default="daily", pattern="^(5m|15m|30m|60m|daily|weekly|monthly)$"),
    adjust: str = Query(default="qfq", pattern="^(qfq|hfq|none)$"),
    count: int = Query(default=120, ge=20, le=300),
    include_flow: bool = True,
    force_refresh: bool = False,
    db: Session = Depends(get_db),
) -> dict:
    """Return K-line bars enriched with MA/BOLL/MACD/RSI/KDJ, pattern signals, key levels & news markers."""
    ensure_stock_directory_seeded(db)
    sym = symbol.strip()
    is_min_period = period in {"5m", "15m", "30m", "60m"}

    # Run capital flow fetch concurrently only when requested (skip slow flow calls on minute K-lines unless cached)
    fut_flow = None
    cached_flow = collector_manager.cache.get(f"flow:{sym}", allow_stale=True)
    if include_flow and (not is_min_period or cached_flow is not None):
        fut_flow = collector_manager.executor.submit(
            collector_manager.get_capital_flow, sym, force_refresh
        )

    bars, status = collector_manager.get_kline(
        sym, period=period, count=count, adjust=adjust, force_live=force_refresh
    )

    # Persist real Chinese name embedded in live K-line (e.g. from Tencent qt / TDX) if available
    bar_name = str(bars[-1].get("name") or "").strip() if bars else ""
    if status != "Mock" and bar_name and bar_name != sym:
        info = upsert_stock_directory_entry(db, sym, bar_name)
    else:
        info = collector_manager.resolve_stock_info(sym, db=db, allow_live=True)

    tech = compute_technical_analysis(bars, price_precision=price_precision_for_symbol(sym))
    if fut_flow is not None:
        flow, flow_status = fut_flow.result()
    elif cached_flow is not None:
        flow, flow_status = cached_flow
    else:
        flow = {"main_net_inflow": 0.0, "main_net_ratio": 0.0, "five_day_net_inflow": 0.0}
        flow_status = "Cached"

    # Find related news markers matching symbol or name for K-line event annotations
    event_markers: list[dict] = []
    if period in {"daily", "weekly", "monthly"}:
        news_rows = db.scalars(
            select(NewsItem).order_by(NewsItem.published_at.desc()).limit(60)
        ).all()
        for n in news_rows:
            if sym in (n.related_stocks_json or "") or (info["name"] != sym and info["name"] in (n.title + n.content)):
                event_markers.append(
                    {
                        "id": n.id,
                        "trade_date": n.published_at.date().isoformat() if n.published_at else None,
                        "title": n.title,
                        "sentiment": n.sentiment,
                        "impact_level": n.impact_level,
                        "summary": n.ai_summary or n.title,
                    }
                )
                if len(event_markers) >= 12:
                    break

    return {
        "stock": info,
        "period": period,
        "adjust": adjust,
        "data_status": status,
        "flow_data_status": flow_status,
        "bars": tech["indicators"],
        "latest": tech["latest"],
        "signals": tech["signals"],
        "key_levels": tech["key_levels"],
        "technical_score": tech["technical_score"],
        "capital_flow": flow,
        "event_markers": event_markers,
    }


@router.get("/capital-flow/{symbol}")
def stock_capital_flow(symbol: str, force_refresh: bool = False) -> dict:
    flow, status = collector_manager.get_capital_flow(symbol.strip(), force_live=force_refresh)
    return {"data_status": status, "capital_flow": flow}


@router.get("/news")
def market_news(
    limit: int = Query(default=30, ge=1, le=100),
    min_impact: int = Query(default=1, ge=1, le=5),
    watchlist_only: bool = False,
    symbol: str | None = None,
    force_refresh: bool = False,
    db: Session = Depends(get_db),
) -> dict:
    """Real-time news waterfall with impact-level, symbol, and watchlist filtering."""
    existing_count = len(db.scalars(select(NewsItem.id).limit(1)).all())
    if force_refresh or existing_count == 0:
        collect_and_persist_news(db, limit=max(limit, 25), force_live=force_refresh)

    stmt = (
        select(NewsItem)
        .where(NewsItem.impact_level >= min_impact)
        .order_by(NewsItem.published_at.desc())
        .limit(min(limit * 3, 150))
    )
    rows = db.scalars(stmt).all()

    wl_symbols: set[str] = set()
    wl_names: set[str] = set()
    if watchlist_only:
        wl_rows = db.scalars(select(Watchlist)).all()
        wl_symbols = {w.symbol for w in wl_rows}
        wl_names = {w.name for w in wl_rows}

    items: list[dict] = []
    for r in rows:
        related_stocks = json.loads(r.related_stocks_json or "[]")
        related_sectors = json.loads(r.related_sectors_json or "[]")
        if symbol:
            s = symbol.strip()
            stock_syms = {
                st.get("symbol") if isinstance(st, dict) else str(st) for st in related_stocks
            }
            if s not in stock_syms and s not in r.content and s not in r.title:
                continue
        if watchlist_only and wl_symbols:
            stock_syms = {
                st.get("symbol") if isinstance(st, dict) else str(st) for st in related_stocks
            }
            matched = bool(stock_syms & wl_symbols) or any(nm in (r.title + r.content) for nm in wl_names)
            if not matched:
                continue
        items.append(
            {
                "id": r.id,
                "source": r.source,
                "published_at": r.published_at.isoformat() if r.published_at else None,
                "title": r.title,
                "content": r.content,
                "sentiment": r.sentiment,
                "impact_level": r.impact_level,
                "related_sectors": related_sectors,
                "related_stocks": related_stocks,
                "ai_summary": r.ai_summary or r.title,
                "ai_processed": r.ai_processed,
            }
        )
        if len(items) >= limit:
            break

    return {"items": items, "total": len(items)}


@router.get("/search")
def search_stock_directory(
    q: str = Query(default=""),
    limit: int = Query(default=15, ge=1, le=50),
    db: Session = Depends(get_db),
) -> dict:
    items = search_stocks(db, q, limit=limit)
    cleaned = q.strip()
    if is_valid_cn_security_code(cleaned) and not any(it["symbol"] == cleaned for it in items):
        resolved = collector_manager.resolve_stock_info(cleaned, db=db, allow_live=True)
        items = [resolved, *items][:limit]
    return {"items": items}
