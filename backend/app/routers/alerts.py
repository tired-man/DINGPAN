"""Intraday price & short-term anomaly alerts CRUD, auto-sentinel config, scan & test endpoints."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.collectors.manager import collector_manager
from app.db.models import AlertEvent, PriceAlert
from app.db.session import get_db
from app.engines.alert_engine import (
    ALERT_TYPE_LABELS,
    configured_webhook_channels,
    dispatch_webhooks,
    evaluate_active_alerts,
)
from app.engines.short_term_engine import (
    SHORT_TERM_SIGNAL_META,
    load_sentinel_config,
    save_sentinel_config,
    scan_watchlist_short_term_anomalies,
)
from app.timezone import now_shanghai
from app.ws.manager import ws_manager

router = APIRouter(prefix="/api/alerts", tags=["alerts"])

_ALLOWED_ALERT_TYPES_REGEX = (
    "^(price_above|price_below|pct_above|pct_below|vol_ratio_above|"
    "approaching_limit_up|limit_up_sealed|seal_depleting|board_broken|"
    "rocket_surge|rapid_dive|block_buy)$"
)


class AlertCreate(BaseModel):
    symbol: str = Field(..., min_length=6, max_length=12)
    name: str | None = None
    alert_type: str = Field(..., pattern=_ALLOWED_ALERT_TYPES_REGEX)
    threshold: float = 0.0
    cooldown_minutes: int = Field(default=15, ge=1, le=1440)
    channels: list[str] = Field(default_factory=lambda: ["web", "webhook"])
    note: str = Field(default="", max_length=200)


class AlertUpdate(BaseModel):
    enabled: bool | None = None
    threshold: float | None = None
    cooldown_minutes: int | None = Field(default=None, ge=1, le=1440)
    channels: list[str] | None = None
    note: str | None = Field(default=None, max_length=200)


class SentinelConfigUpdate(BaseModel):
    enabled: bool | None = None
    scope: str | None = Field(default=None, pattern="^(watchlist|core)$")
    enabled_types: list[str] | None = None
    surge_threshold_pct: float | None = Field(default=None, ge=0.8, le=9.5)
    block_order_wan: float | None = Field(default=None, ge=20.0, le=50000.0)
    seal_warn_wan: float | None = Field(default=None, ge=100.0, le=50000.0)
    cooldown_minutes: int | None = Field(default=None, ge=1, le=240)
    push_web: bool | None = None
    push_webhook: bool | None = None


def _serialize_rule(r: PriceAlert) -> dict:
    return {
        "id": r.id,
        "symbol": r.symbol,
        "name": r.name,
        "alert_type": r.alert_type,
        "alert_type_label": ALERT_TYPE_LABELS.get(r.alert_type, r.alert_type),
        "threshold": r.threshold,
        "enabled": r.enabled,
        "cooldown_minutes": r.cooldown_minutes,
        "channels": json.loads(r.channels_json or '["web","webhook"]'),
        "note": r.note,
        "last_triggered_at": r.last_triggered_at.isoformat() if r.last_triggered_at else None,
        "created_at": r.created_at.isoformat() if r.created_at else None,
    }


def _serialize_event(ev: AlertEvent) -> dict:
    meta = SHORT_TERM_SIGNAL_META.get(ev.alert_type, {})
    return {
        "id": ev.id,
        "alert_id": ev.alert_id,
        "symbol": ev.symbol,
        "name": ev.name,
        "alert_type": ev.alert_type,
        "label": meta.get("label") or ALERT_TYPE_LABELS.get(ev.alert_type, ev.alert_type),
        "badge": meta.get("badge", "告警"),
        "direction": meta.get("direction", "neutral"),
        "tone": meta.get("tone", "attack"),
        "message": ev.message,
        "trigger_price": ev.trigger_price,
        "trigger_pct": ev.trigger_pct,
        "channels_notified": json.loads(ev.channels_notified_json or "[]"),
        "triggered_at": ev.triggered_at.isoformat() if ev.triggered_at else None,
    }


@router.get("")
def list_alerts(db: Session = Depends(get_db)) -> dict:
    rules = db.scalars(select(PriceAlert).order_by(PriceAlert.enabled.desc(), PriceAlert.created_at.desc())).all()
    events = db.scalars(select(AlertEvent).order_by(AlertEvent.triggered_at.desc()).limit(40)).all()
    return {
        "rules": [_serialize_rule(r) for r in rules],
        "events": [_serialize_event(e) for e in events],
        "webhooks": configured_webhook_channels(),
        "sentinel": load_sentinel_config(db),
        "signal_catalog": [
            {"key": k, **v} for k, v in SHORT_TERM_SIGNAL_META.items()
        ],
    }


@router.get("/short-term/feed")
def short_term_anomaly_feed(
    limit: int = Query(default=30, ge=1, le=100),
    auto_scan: bool = False,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Return latest short-term intraday radar events + current sentinel config."""
    scan_result = None
    if auto_scan:
        scan_result = scan_watchlist_short_term_anomalies(db, broadcast=False)
    events = db.scalars(
        select(AlertEvent)
        .where(AlertEvent.alert_type != "test")
        .order_by(AlertEvent.triggered_at.desc())
        .limit(limit)
    ).all()
    return {
        "sentinel": load_sentinel_config(db),
        "items": [_serialize_event(e) for e in events],
        "scan": scan_result,
        "signal_catalog": [{"key": k, **v} for k, v in SHORT_TERM_SIGNAL_META.items()],
    }


@router.put("/short-term/config")
def update_short_term_sentinel(
    payload: SentinelConfigUpdate,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    saved = save_sentinel_config(db, payload.model_dump(exclude_none=True))
    return {"sentinel": saved}


@router.post("/short-term/scan")
def manual_scan_short_term(
    ignore_cooldown: bool = False,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Immediately scan watchlist / core pool for short-term intraday signals & custom rules."""
    st_res = scan_watchlist_short_term_anomalies(
        db, broadcast=True, respect_cooldown=not ignore_cooldown
    )
    rule_events = evaluate_active_alerts(db, broadcast=True)
    events = db.scalars(
        select(AlertEvent)
        .where(AlertEvent.alert_type != "test")
        .order_by(AlertEvent.triggered_at.desc())
        .limit(30)
    ).all()
    return {
        "scanned_count": st_res["scanned_count"],
        "short_term_triggered": st_res["triggered_count"],
        "rule_triggered": len(rule_events),
        "data_status": st_res["data_status"],
        "items": [_serialize_event(e) for e in events],
    }


@router.post("")
def create_alert(payload: AlertCreate, db: Session = Depends(get_db)) -> dict:
    sym = payload.symbol.strip()
    if len(sym) != 6 or not sym.isdigit():
        raise HTTPException(status_code=400, detail="股票代码必须为6位数字")
    info = collector_manager.resolve_stock_info(sym, db=db, allow_live=True)
    now = now_shanghai()
    rule = PriceAlert(
        symbol=sym,
        name=(payload.name or info["name"] or sym)[:64],
        alert_type=payload.alert_type,
        threshold=float(payload.threshold),
        enabled=True,
        cooldown_minutes=payload.cooldown_minutes,
        channels_json=json.dumps(payload.channels or ["web", "webhook"], ensure_ascii=False),
        note=payload.note.strip(),
        created_at=now,
        updated_at=now,
    )
    db.add(rule)
    db.commit()
    db.refresh(rule)
    return _serialize_rule(rule)


@router.patch("/{alert_id}")
def update_alert(alert_id: int, payload: AlertUpdate, db: Session = Depends(get_db)) -> dict:
    rule = db.get(PriceAlert, alert_id)
    if not rule:
        raise HTTPException(status_code=404, detail="告警规则不存在")
    if payload.enabled is not None:
        rule.enabled = payload.enabled
    if payload.threshold is not None:
        rule.threshold = float(payload.threshold)
    if payload.cooldown_minutes is not None:
        rule.cooldown_minutes = payload.cooldown_minutes
    if payload.channels is not None:
        rule.channels_json = json.dumps(payload.channels, ensure_ascii=False)
    if payload.note is not None:
        rule.note = payload.note.strip()
    rule.updated_at = now_shanghai()
    db.commit()
    db.refresh(rule)
    return _serialize_rule(rule)


@router.delete("/{alert_id}")
def delete_alert(alert_id: int, db: Session = Depends(get_db)) -> dict:
    rule = db.get(PriceAlert, alert_id)
    if not rule:
        raise HTTPException(status_code=404, detail="告警规则不存在")
    db.delete(rule)
    db.commit()
    return {"deleted": alert_id}


@router.post("/evaluate")
def evaluate_alerts_now(db: Session = Depends(get_db)) -> dict:
    st_res = scan_watchlist_short_term_anomalies(db, broadcast=True)
    events = evaluate_active_alerts(db, broadcast=True)
    return {
        "triggered_count": len(events) + st_res["triggered_count"],
        "events": [*st_res["events"], *events],
    }


@router.post("/test")
def test_alert_dispatch(db: Session = Depends(get_db)) -> dict:
    now = now_shanghai()
    msg = f"这是一条 DINGPAN 短线与告警通道测试消息（上海时间 {now.strftime('%H:%M:%S')}）。"
    webhooks_sent = dispatch_webhooks("通道连通性测试", msg)
    channels = ["web", *webhooks_sent]
    ev = AlertEvent(
        alert_id=None,
        symbol="000001",
        name="系统测试",
        alert_type="test",
        message=msg,
        trigger_price=None,
        trigger_pct=None,
        channels_notified_json=json.dumps(channels, ensure_ascii=False),
        triggered_at=now,
    )
    db.add(ev)
    db.commit()
    db.refresh(ev)
    out = _serialize_event(ev)
    ws_manager.broadcast_threadsafe("price_alert", out)
    return {"ok": True, "channels_notified": channels, "event": out}
