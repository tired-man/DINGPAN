"""Intraday price & anomaly alerts CRUD, manual evaluation, and webhook test endpoints."""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException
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
from app.timezone import now_shanghai
from app.ws.manager import ws_manager

router = APIRouter(prefix="/api/alerts", tags=["alerts"])


class AlertCreate(BaseModel):
    symbol: str = Field(..., min_length=6, max_length=12)
    name: str | None = None
    alert_type: str = Field(..., pattern="^(price_above|price_below|pct_above|pct_below|vol_ratio_above)$")
    threshold: float
    cooldown_minutes: int = Field(default=30, ge=1, le=1440)
    channels: list[str] = Field(default_factory=lambda: ["web", "webhook"])
    note: str = Field(default="", max_length=200)


class AlertUpdate(BaseModel):
    enabled: bool | None = None
    threshold: float | None = None
    cooldown_minutes: int | None = Field(default=None, ge=1, le=1440)
    channels: list[str] | None = None
    note: str | None = Field(default=None, max_length=200)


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
    return {
        "id": ev.id,
        "alert_id": ev.alert_id,
        "symbol": ev.symbol,
        "name": ev.name,
        "alert_type": ev.alert_type,
        "message": ev.message,
        "trigger_price": ev.trigger_price,
        "trigger_pct": ev.trigger_pct,
        "channels_notified": json.loads(ev.channels_notified_json or "[]"),
        "triggered_at": ev.triggered_at.isoformat() if ev.triggered_at else None,
    }


@router.get("")
def list_alerts(db: Session = Depends(get_db)) -> dict:
    rules = db.scalars(select(PriceAlert).order_by(PriceAlert.enabled.desc(), PriceAlert.created_at.desc())).all()
    events = db.scalars(select(AlertEvent).order_by(AlertEvent.triggered_at.desc()).limit(30)).all()
    return {
        "rules": [_serialize_rule(r) for r in rules],
        "events": [_serialize_event(e) for e in events],
        "webhooks": configured_webhook_channels(),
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
    events = evaluate_active_alerts(db, broadcast=True)
    return {"triggered_count": len(events), "events": events}


@router.post("/test")
def test_alert_dispatch(db: Session = Depends(get_db)) -> dict:
    now = now_shanghai()
    msg = f"这是一条 DINGPAN 告警通道测试消息（上海时间 {now.strftime('%H:%M:%S')}）。"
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
