"""Internal Cloud Scheduler / external cron webhook endpoint (authenticated via X-Cron-Secret)."""

from __future__ import annotations

import hmac
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.session import get_db
from app.engines.alert_engine import evaluate_active_alerts
from app.engines.archive_engine import backfill_forward_returns, run_daily_close_archive
from app.runtime_state import runtime_state
from app.scheduler.jobs import (
    collect_and_persist_closing_auction,
    collect_and_persist_news,
    collect_and_persist_sentiment,
    settle_morning_auction_and_briefing,
)
from app.timezone import now_shanghai

router = APIRouter(prefix="/api/internal/cron", tags=["internal-cron"])

ALLOWED_JOBS = {
    "auction_settle_926",
    "closing_auction_1500",
    "daily_archive_1530",
    "forward_return_settle_1600",
    "continuous_news_sentiment",
    "evaluate_alerts",
}


def _verify_cron_secret(x_cron_secret: str | None) -> None:
    expected = get_settings().cron_secret.strip()
    if not expected:
        raise HTTPException(
            status_code=503,
            detail="CRON_SECRET 未配置，禁止调用内部定时调度接口",
        )
    provided = (x_cron_secret or "").strip()
    if not provided or not hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8")):
        raise HTTPException(status_code=401, detail="X-Cron-Secret 校验失败")


@router.post("/{job_name}")
def trigger_cron_job(
    job_name: str,
    x_cron_secret: str | None = Header(default=None, alias="X-Cron-Secret"),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Trigger a scheduled trading-window job from Cloud Scheduler or external cron."""
    _verify_cron_secret(x_cron_secret)

    if job_name not in ALLOWED_JOBS:
        raise HTTPException(
            status_code=404,
            detail=f"未知定时任务: {job_name}，允许值: {', '.join(sorted(ALLOWED_JOBS))}",
        )

    runtime_state.mark_job_run(f"cron:{job_name}")
    detail: dict[str, Any] = {}

    if job_name == "auction_settle_926":
        res = settle_morning_auction_and_briefing(db, force_live=True)
        detail = {"briefing_ready": bool(res.get("briefing") or res.get("summary"))}
    elif job_name == "closing_auction_1500":
        rows = collect_and_persist_closing_auction(db, force_live=True, broadcast=True)
        detail = {"count": len(rows)}
    elif job_name == "daily_archive_1530":
        res = run_daily_close_archive(db)
        detail = {"archived": res.get("archived", 0) if isinstance(res, dict) else 0}
    elif job_name == "forward_return_settle_1600":
        res = backfill_forward_returns(db)
        detail = res if isinstance(res, dict) else {"result": str(res)}
    elif job_name == "continuous_news_sentiment":
        from app.engines.short_term_engine import scan_watchlist_short_term_anomalies

        news = collect_and_persist_news(db, limit=30, force_live=True, broadcast=True)
        sent = collect_and_persist_sentiment(db, force_live=True, broadcast=True)
        st_res = scan_watchlist_short_term_anomalies(db, broadcast=True)
        alerts = evaluate_active_alerts(db, broadcast=True)
        detail = {
            "news_count": len(news),
            "sentiment_score": sent.get("sentiment_score"),
            "alerts_triggered": len(alerts) + st_res["triggered_count"],
        }
    elif job_name == "evaluate_alerts":
        from app.engines.short_term_engine import scan_watchlist_short_term_anomalies

        st_res = scan_watchlist_short_term_anomalies(db, broadcast=True)
        alerts = evaluate_active_alerts(db, broadcast=True)
        detail = {
            "alerts_triggered": len(alerts) + st_res["triggered_count"],
            "short_term_triggered": st_res["triggered_count"],
        }

    return {
        "ok": True,
        "job": job_name,
        "executed_at": now_shanghai().isoformat(),
        "detail": detail,
    }
