"""Call auction radar, 9:15-9:25 tick trajectories, 9:26 briefing, and 15:00 closing anomalies."""

from __future__ import annotations

import json
from datetime import date

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.models import AuctionMarketSummary, AuctionSnapshot, AuctionTick
from app.db.session import get_db
from app.scheduler.jobs import (
    collect_and_persist_auction_ticks,
    collect_and_persist_closing_auction,
    settle_morning_auction_and_briefing,
)
from app.timezone import is_closing_auction_available, latest_trading_day

router = APIRouter(prefix="/api/auction", tags=["auction"])


@router.get("/radar")
def auction_radar(
    trade_date: date | None = None,
    force_refresh: bool = False,
    db: Session = Depends(get_db),
) -> dict:
    """Complete Auction Radar payload: market regime, 9:26 briefing, core pool sparklines & closing anomalies."""
    td = trade_date or latest_trading_day()
    allow_closing = is_closing_auction_available(td) or get_settings().data_mode == "mock"

    summary_row = db.scalar(select(AuctionMarketSummary).where(AuctionMarketSummary.trade_date == td))
    snaps_rows = db.scalars(
        select(AuctionSnapshot)
        .where(AuctionSnapshot.trade_date == td)
        .order_by(AuctionSnapshot.gap_pct.desc())
    ).all()

    if force_refresh or summary_row is None or not snaps_rows:
        settle_morning_auction_and_briefing(db, trade_date=td, force_live=force_refresh)
        if allow_closing:
            collect_and_persist_closing_auction(db, trade_date=td, force_live=force_refresh)
        summary_row = db.scalar(select(AuctionMarketSummary).where(AuctionMarketSummary.trade_date == td))
        snaps_rows = db.scalars(
            select(AuctionSnapshot)
            .where(AuctionSnapshot.trade_date == td)
            .order_by(AuctionSnapshot.gap_pct.desc())
        ).all()
    elif allow_closing and not any(s.closing_auction_dev is not None for s in snaps_rows):
        collect_and_persist_closing_auction(db, trade_date=td, force_live=force_refresh)
        snaps_rows = db.scalars(
            select(AuctionSnapshot)
            .where(AuctionSnapshot.trade_date == td)
            .order_by(AuctionSnapshot.gap_pct.desc())
        ).all()

    # Load all ticks for this trade_date in a single query and group by symbol
    all_ticks = db.scalars(
        select(AuctionTick)
        .where(AuctionTick.trade_date == td)
        .order_by(AuctionTick.symbol.asc(), AuctionTick.tick_time.asc())
    ).all()
    ticks_by_sym: dict[str, list[dict]] = {}
    for t in all_ticks:
        ticks_by_sym.setdefault(t.symbol, []).append(
            {
                "tick_time": t.tick_time,
                "price": t.price,
                "pre_close": t.pre_close,
                "pct_chg": t.pct_chg,
                "volume": t.volume,
                "amount": t.amount,
                "phase": t.phase,
            }
        )

    core_items = [
        {
            "symbol": s.symbol,
            "name": s.name,
            "pre_close": s.pre_close,
            "open_price": s.open_price,
            "gap_pct": s.gap_pct,
            "auction_volume": s.auction_volume,
            "auction_amount": s.auction_amount,
            "auction_amt_ratio": s.auction_amt_ratio,
            "peak_915_920_pct": s.peak_915_920_pct,
            "price_920": s.price_920,
            "price_925": s.price_925,
            "pre_drop_flag": s.pre_drop_flag,
            "late_surge_flag": s.late_surge_flag,
            "auction_tag": s.auction_tag,
            "auction_source": s.auction_source,
            "ticks": ticks_by_sym.get(s.symbol, []),
        }
        for s in snaps_rows
        if s.gap_pct is not None
    ]

    closing_anomalies = (
        sorted(
            [
                {
                    "symbol": s.symbol,
                    "name": s.name,
                    "price_1457": s.price_1457,
                    "close_price_1500": s.close_price_1500,
                    "closing_auction_dev": s.closing_auction_dev,
                    "closing_anomaly_type": s.closing_anomaly_type,
                }
                for s in snaps_rows
                if s.closing_auction_dev is not None
            ],
            key=lambda x: abs(x["closing_auction_dev"] or 0.0),
            reverse=True,
        )
        if allow_closing
        else []
    )

    market_summary = None
    if summary_row:
        market_summary = {
            "trade_date": summary_row.trade_date.isoformat(),
            "prev_limit_up_avg_gap": summary_row.prev_limit_up_avg_gap,
            "auction_limit_up_count": summary_row.auction_limit_up_count,
            "auction_limit_down_count": summary_row.auction_limit_down_count,
            "high_open_ratio": summary_row.high_open_ratio,
            "low_open_ratio": summary_row.low_open_ratio,
            "flat_open_ratio": summary_row.flat_open_ratio,
            "market_auction_label": summary_row.market_auction_label,
            "ai_briefing_text": summary_row.ai_briefing_text,
            "ai_briefing_json": json.loads(summary_row.ai_briefing_json or "{}"),
            "data_source": summary_row.data_source,
        }

    return {
        "trade_date": td.isoformat(),
        "market_summary": market_summary,
        "core_stocks": core_items,
        "closing_anomalies": closing_anomalies,
        "closing_available": allow_closing,
    }


@router.get("/ticks/{symbol}")
def stock_auction_ticks(
    symbol: str,
    trade_date: date | None = None,
    db: Session = Depends(get_db),
) -> dict:
    td = trade_date or latest_trading_day()
    sym = symbol.strip()
    rows = db.scalars(
        select(AuctionTick)
        .where(AuctionTick.trade_date == td, AuctionTick.symbol == sym)
        .order_by(AuctionTick.tick_time.asc())
    ).all()
    if not rows:
        from app.collectors.manager import collector_manager
        from app.engines.auction_engine import analyze_stock_auction_ticks

        ticks, status = collector_manager.get_pre_auction_ticks(sym, trade_date=td, db=db)
        info = collector_manager.resolve_stock_info(sym, db=db, allow_live=True)
        snap = analyze_stock_auction_ticks(sym, info["name"] if info else sym, td, ticks)
        return {"trade_date": td.isoformat(), "symbol": sym, "data_status": status, "snapshot": snap, "ticks": ticks}

    snap_row = db.scalar(
        select(AuctionSnapshot).where(AuctionSnapshot.trade_date == td, AuctionSnapshot.symbol == sym)
    )
    return {
        "trade_date": td.isoformat(),
        "symbol": sym,
        "data_status": "Cached",
        "snapshot": (
            {
                "symbol": snap_row.symbol,
                "name": snap_row.name,
                "gap_pct": snap_row.gap_pct,
                "auction_amt_ratio": snap_row.auction_amt_ratio,
                "pre_drop_flag": snap_row.pre_drop_flag,
                "late_surge_flag": snap_row.late_surge_flag,
                "auction_tag": snap_row.auction_tag,
                "closing_auction_dev": snap_row.closing_auction_dev,
                "auction_source": snap_row.auction_source,
            }
            if snap_row
            else None
        ),
        "ticks": [
            {
                "tick_time": r.tick_time,
                "price": r.price,
                "pre_close": r.pre_close,
                "pct_chg": r.pct_chg,
                "volume": r.volume,
                "amount": r.amount,
                "phase": r.phase,
            }
            for r in rows
        ],
    }


@router.get("/closing-anomalies")
def closing_anomalies_list(
    trade_date: date | None = None,
    force_refresh: bool = False,
    db: Session = Depends(get_db),
) -> dict:
    td = trade_date or latest_trading_day()
    items = collect_and_persist_closing_auction(db, trade_date=td, force_live=force_refresh)
    return {"trade_date": td.isoformat(), "items": items}


@router.post("/refresh")
def trigger_auction_refresh(
    trade_date: date | None = None,
    db: Session = Depends(get_db),
) -> dict:
    td = trade_date or latest_trading_day()
    snaps = collect_and_persist_auction_ticks(db, trade_date=td, phase_label="manual_refresh", force_live=True)
    summary = settle_morning_auction_and_briefing(db, trade_date=td, force_live=True)
    closing = collect_and_persist_closing_auction(db, trade_date=td, force_live=True)
    return {
        "trade_date": td.isoformat(),
        "core_count": len(snaps),
        "market_auction_label": summary["market_auction_label"],
        "closing_count": len(closing),
    }
