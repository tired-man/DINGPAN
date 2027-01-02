"""Strategy win-rate summary, sample explorer, manual backfill, and BOM CSV export endpoints."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.session import get_db
from app.engines.archive_engine import (
    backfill_forward_returns,
    backfill_historical_metrics,
    run_daily_close_archive,
)
from app.engines.stats_engine import (
    compute_strategy_stats_summary,
    export_samples_to_bom_csv,
    query_daily_metrics_samples,
)

router = APIRouter(prefix="/api/stats", tags=["stats"])


class StatsQueryRequest(BaseModel):
    symbol: str | None = None
    start_date: date | None = None
    end_date: date | None = None
    sentiment_cycle: str | None = None
    strategy_profile: str | None = None
    min_gap_pct: float | None = None
    max_gap_pct: float | None = None
    min_turnover: float | None = None
    max_turnover: float | None = None
    min_vol_ratio: float | None = None
    only_limit_up: bool = False
    exclude_untradeable: bool = False
    only_with_signal: bool = False
    sort_by: str = "trade_date"
    sort_dir: str = "desc"
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=25, ge=1, le=500)


class BackfillRequest(BaseModel):
    symbols: list[str] | None = None
    days: int = Field(default=45, ge=10, le=180)
    generate_rule_signals: bool = False


@router.get("/summary")
def stats_summary(
    return_horizon: str = Query(default="t1_close", pattern="^(t1_open|t1_close|t1_intraday|t3_close|t5_close)$"),
    fee_rate: float | None = Query(default=None, ge=0.0, le=0.05),
    exclude_untradeable: bool = True,
    strategy_profile: str | None = None,
    signal_source: str | None = None,
    signal_direction: str | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    db: Session = Depends(get_db),
) -> dict:
    effective_fee = fee_rate if fee_rate is not None else get_settings().default_fee_rate
    return compute_strategy_stats_summary(
        db=db,
        return_horizon=return_horizon,
        fee_rate=effective_fee,
        exclude_untradeable=exclude_untradeable,
        strategy_profile=strategy_profile,
        signal_source=signal_source,
        signal_direction=signal_direction,
        start_date=start_date,
        end_date=end_date,
    )


@router.post("/query")
def stats_query_samples(payload: StatsQueryRequest, db: Session = Depends(get_db)) -> dict:
    return query_daily_metrics_samples(
        db=db,
        symbol=payload.symbol,
        start_date=payload.start_date,
        end_date=payload.end_date,
        sentiment_cycle=payload.sentiment_cycle,
        strategy_profile=payload.strategy_profile,
        min_gap_pct=payload.min_gap_pct,
        max_gap_pct=payload.max_gap_pct,
        min_turnover=payload.min_turnover,
        max_turnover=payload.max_turnover,
        min_vol_ratio=payload.min_vol_ratio,
        only_limit_up=payload.only_limit_up,
        exclude_untradeable=payload.exclude_untradeable,
        only_with_signal=payload.only_with_signal,
        sort_by=payload.sort_by,
        sort_dir=payload.sort_dir,
        page=payload.page,
        page_size=payload.page_size,
    )


@router.post("/export/csv")
def stats_export_csv_post(payload: StatsQueryRequest, db: Session = Depends(get_db)) -> Response:
    res = query_daily_metrics_samples(
        db=db,
        symbol=payload.symbol,
        start_date=payload.start_date,
        end_date=payload.end_date,
        sentiment_cycle=payload.sentiment_cycle,
        strategy_profile=payload.strategy_profile,
        min_gap_pct=payload.min_gap_pct,
        max_gap_pct=payload.max_gap_pct,
        min_turnover=payload.min_turnover,
        max_turnover=payload.max_turnover,
        min_vol_ratio=payload.min_vol_ratio,
        only_limit_up=payload.only_limit_up,
        exclude_untradeable=payload.exclude_untradeable,
        only_with_signal=payload.only_with_signal,
        sort_by=payload.sort_by,
        sort_dir=payload.sort_dir,
        page=1,
        page_size=500,
    )
    csv_bytes = export_samples_to_bom_csv(res["items"])
    return Response(
        content=csv_bytes,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="dingpan_daily_metrics.csv"'},
    )


@router.get("/export/csv")
def stats_export_csv_get(
    symbol: str | None = None,
    strategy_profile: str | None = None,
    sentiment_cycle: str | None = None,
    exclude_untradeable: bool = False,
    db: Session = Depends(get_db),
) -> Response:
    res = query_daily_metrics_samples(
        db=db,
        symbol=symbol,
        strategy_profile=strategy_profile,
        sentiment_cycle=sentiment_cycle,
        exclude_untradeable=exclude_untradeable,
        page=1,
        page_size=500,
    )
    csv_bytes = export_samples_to_bom_csv(res["items"])
    return Response(
        content=csv_bytes,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="dingpan_daily_metrics.csv"'},
    )


@router.post("/backfill")
def stats_manual_backfill(payload: BackfillRequest, db: Session = Depends(get_db)) -> dict:
    return backfill_historical_metrics(
        db=db,
        symbols=payload.symbols,
        days=payload.days,
        generate_rule_signals=payload.generate_rule_signals,
    )


@router.post("/archive-today")
def stats_archive_and_settle(db: Session = Depends(get_db)) -> dict:
    arch = run_daily_close_archive(db)
    settle = backfill_forward_returns(db)
    return {**arch, **settle}
