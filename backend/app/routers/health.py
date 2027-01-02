"""Health check endpoint: GET /api/health."""

from __future__ import annotations

from fastapi import APIRouter

from app.config import get_settings
from app.db.session import check_db_connection
from app.engines.alert_engine import configured_webhook_channels
from app.runtime_state import runtime_state
from app.timezone import get_trading_phase, now_shanghai, trading_phase_label

router = APIRouter(prefix="/api", tags=["health"])


@router.get("/health")
def health_check() -> dict:
    """Return DB connectivity, data source status, Asia/Shanghai time, and scheduler status."""
    settings = get_settings()
    db_ok, db_msg = check_db_connection()
    now_cst = now_shanghai()
    phase = get_trading_phase(now_cst)
    persistence_warning = settings.app_env == "production" and settings.is_ephemeral_db

    return {
        "status": "ok" if db_ok else "degraded",
        "database": {
            "connected": db_ok,
            "dialect": settings.db_dialect,
            "detail": db_msg,
            "is_ephemeral_db": settings.is_ephemeral_db,
            "persistence_warning": persistence_warning,
        },
        "data_source": {
            "status": runtime_state.data_status,
            "provider": runtime_state.active_provider,
            "configured_provider": settings.data_provider,
            "mode": settings.data_mode,
            "tdx_mode": settings.tdx_mode,
            "tdx_configured": settings.tdx_configured,
            "tdx_direct_enabled": settings.tdx_direct_enabled,
            "tushare_configured": bool(settings.tushare_token.strip()),
            "data_proxy_configured": bool(settings.data_proxy_url.strip()),
            "last_update": (
                runtime_state.last_data_update.isoformat()
                if runtime_state.last_data_update
                else None
            ),
            "last_error": runtime_state.last_error,
            "endpoint_statuses": runtime_state.endpoint_statuses,
        },
        "time": {
            "timezone": "Asia/Shanghai",
            "shanghai_time": now_cst.isoformat(),
            "shanghai_display": now_cst.strftime("%Y-%m-%d %H:%M:%S CST"),
            "trading_phase": phase.value,
            "trading_phase_label": trading_phase_label(phase),
        },
        "scheduler": {
            "enabled": settings.enable_scheduler,
            "running": runtime_state.scheduler_running,
            "job_count": len(runtime_state.scheduler_jobs),
            "jobs": runtime_state.scheduler_jobs,
            "last_runs": runtime_state.last_job_runs,
            "cron_secret_configured": bool(settings.cron_secret.strip()),
        },
        "ai": {
            "llm_configured": settings.llm_configured,
            "mode": "llm" if settings.llm_configured else "rule_fallback",
            "fast_model": settings.llm_fast_model,
            "reasoning_model": settings.llm_reasoning_model,
            "llm_proxy_configured": bool(settings.llm_proxy_url.strip()),
        },
        "alerts": {
            "webhooks_configured": configured_webhook_channels(),
        },
        "auth": {
            "password_gate_enabled": settings.auth_enabled,
        },
    }
