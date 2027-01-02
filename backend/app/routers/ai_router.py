"""AI strategy presets, multi-dimensional stock analysis, signal history, and morning briefing endpoints."""

from __future__ import annotations

import json
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.analyzer import analyze_stock_multidimensional
from app.ai.strategies import list_strategy_presets_payload
from app.db.models import StrategySignal
from app.db.session import get_db
from app.routers.settings import _load_preferences
from app.scheduler.jobs import settle_morning_auction_and_briefing
from app.timezone import latest_trading_day

router = APIRouter(prefix="/api/ai", tags=["ai"])


class AnalyzeRequest(BaseModel):
    symbol: str = Field(..., min_length=6, max_length=12)
    strategy_profile: str | None = None
    custom_weights: dict[str, float] | None = None
    entry_basis: str = Field(default="t_close", pattern="^(t_close|t1_open)$")
    persist_signal: bool = True
    allow_llm: bool = True


@router.get("/strategies")
def get_strategies(db: Session = Depends(get_db)) -> dict:
    prefs = _load_preferences(db)
    return list_strategy_presets_payload(
        active_profile=prefs.get("active_strategy_profile", "short_term"),
        custom_weights=prefs.get("custom_weights"),
    )


@router.post("/analyze")
def analyze_stock(payload: AnalyzeRequest, db: Session = Depends(get_db)) -> dict:
    prefs = _load_preferences(db)
    profile = payload.strategy_profile or prefs.get("active_strategy_profile", "short_term")
    if profile not in {"short_term", "swing_trend", "event_driven", "custom"}:
        raise HTTPException(status_code=400, detail="无效策略标识")

    weights = payload.custom_weights or prefs.get("custom_weights")
    return analyze_stock_multidimensional(
        db=db,
        symbol=payload.symbol.strip(),
        strategy_profile=profile,
        custom_weights=weights,
        entry_basis=payload.entry_basis,
        persist_signal=payload.persist_signal,
        allow_llm=payload.allow_llm,
    )


@router.get("/signals/latest")
def get_latest_signal_or_baseline(
    symbol: str = Query(..., min_length=6, max_length=12),
    strategy_profile: str | None = None,
    db: Session = Depends(get_db),
) -> dict:
    """Zero-LLM-cost endpoint for switching stocks: return latest cached signal or rule-only baseline."""
    sym = symbol.strip()
    prefs = _load_preferences(db)
    profile = strategy_profile or prefs.get("active_strategy_profile", "short_term")
    if profile not in {"short_term", "swing_trend", "event_driven", "custom"}:
        profile = "short_term"

    row = db.scalar(
        select(StrategySignal)
        .where(StrategySignal.symbol == sym, StrategySignal.strategy_profile == profile)
        .order_by(StrategySignal.created_at.desc())
        .limit(1)
    )
    if row and row.ai_result_json:
        try:
            saved = json.loads(row.ai_result_json)
            if isinstance(saved, dict) and "trend_scenarios" in saved and "dimension_scores" in saved:
                from app.ai.strategies import STRATEGY_PRESETS
                from app.collectors.manager import collector_manager

                stock = collector_manager.resolve_stock_info(sym, db=db, allow_live=False)
                preset = STRATEGY_PRESETS.get(profile)
                return {
                    "signal_id": row.id,
                    "trade_date": row.trade_date.isoformat(),
                    "stock": stock,
                    "strategy_profile": row.strategy_profile,
                    "strategy_label": preset.label if preset else row.strategy_profile,
                    "data_status": "Cached",
                    "metrics_snapshot": json.loads(row.metrics_snapshot_json or "{}"),
                    **saved,
                }
        except Exception:
            pass

    # Fallback: zero-cost quantitative baseline without invoking LLM API
    return analyze_stock_multidimensional(
        db=db,
        symbol=sym,
        strategy_profile=profile,
        custom_weights=prefs.get("custom_weights"),
        persist_signal=False,
        allow_llm=False,
    )


@router.get("/signals")
def list_strategy_signals(
    symbol: str | None = None,
    strategy_profile: str | None = None,
    status: str | None = None,
    limit: int = Query(default=40, ge=1, le=200),
    db: Session = Depends(get_db),
) -> dict:
    stmt = select(StrategySignal).order_by(StrategySignal.created_at.desc()).limit(limit)
    if symbol:
        stmt = stmt.where(StrategySignal.symbol == symbol.strip())
    if strategy_profile:
        stmt = stmt.where(StrategySignal.strategy_profile == strategy_profile.strip())
    if status:
        stmt = stmt.where(StrategySignal.status == status.strip())
    rows = db.scalars(stmt).all()
    return {
        "items": [
            {
                "id": r.id,
                "trade_date": r.trade_date.isoformat(),
                "created_at": r.created_at.isoformat() if r.created_at else None,
                "symbol": r.symbol,
                "name": r.name,
                "strategy_profile": r.strategy_profile,
                "signal_source": r.signal_source,
                "signal_direction": r.signal_direction,
                "overall_score": r.overall_score,
                "dimension_scores": json.loads(r.dimension_scores_json or "{}"),
                "weights_snapshot": json.loads(r.weights_snapshot_json or "{}"),
                "entry_basis": r.entry_basis,
                "status": r.status,
                "ai_summary": r.ai_summary,
                "ai_result": json.loads(r.ai_result_json or "{}"),
                "metrics_snapshot": json.loads(r.metrics_snapshot_json or "{}"),
            }
            for r in rows
        ]
    }


@router.post("/briefing/morning")
def trigger_morning_briefing(
    trade_date: date | None = None,
    db: Session = Depends(get_db),
) -> dict:
    td = trade_date or latest_trading_day()
    return settle_morning_auction_and_briefing(db, trade_date=td, force_live=False)
