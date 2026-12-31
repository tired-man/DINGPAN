"""Market overview, sentiment cycle, K-line technical analysis, capital flow, news & search endpoints."""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Query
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


@router.get("/overview")
def market_overview(
    force_refresh: bool = False,
    db: Session = Depends(get_db),
) -> dict:
    """Global top bar data: major indices, market amount, sentiment temperature & cycle, data status."""
    indices, idx_status = collector_manager.get_indices(force_live=force_refresh)
    sentiment = collect_and_persist_sentiment(db, force_live=force_refresh)
    now_cst = now_shanghai()
    phase = get_trading_phase(now_cst)

    # Combine status conservatively: Live > Cached > Mock
    status_rank = {"Live": 3, "Cached": 2, "Mock": 1}
    sent_status = sentiment.get("data_source", "Mock")
    overall_status = idx_status if status_rank.get(idx_status, 0) <= status_rank.get(sent_status, 0) else sent_status

    return {
        "indices": indices,
        "sentiment": sentiment,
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


@router.get("/kline/{symbol}")
def stock_kline_with_technicals(
    symbol: str,
    period: str = Query(default="daily", pattern="^(daily|weekly|monthly)$"),
    count: int = Query(default=120, ge=20, le=300),
    force_refresh: bool = False,
    db: Session = Depends(get_db),
) -> dict:
    """Return K-line bars enriched with MA/BOLL/MACD/RSI/KDJ, pattern signals, key levels & news markers."""
    ensure_stock_directory_seeded(db)
    sym = symbol.strip()
    bars, status = collector_manager.get_kline(sym, period=period, count=count, force_live=force_refresh)

    # Persist real Chinese name embedded in live K-line (e.g. from Tencent qt / TDX) if available
    bar_name = str(bars[-1].get("name") or "").strip() if bars else ""
    if status != "Mock" and bar_name and bar_name != sym:
        info = upsert_stock_directory_entry(db, sym, bar_name)
    else:
        info = collector_manager.resolve_stock_info(sym, db=db, allow_live=True)

    tech = compute_technical_analysis(bars, price_precision=price_precision_for_symbol(sym))
    flow, _ = collector_manager.get_capital_flow(sym, force_live=force_refresh)

    # Find related news markers matching symbol or name for K-line event annotations
    news_rows = db.scalars(
        select(NewsItem).order_by(NewsItem.published_at.desc()).limit(60)
    ).all()
    event_markers: list[dict] = []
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
        "data_status": status,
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
