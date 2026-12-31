"""Settings, review notes, and sanitized JSON config export/import endpoints."""

from __future__ import annotations

import json
from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.models import AppSetting, ReviewNote, Watchlist
from app.db.session import get_db
from app.db.upsert import upsert_rows
from app.timezone import now_shanghai, today_shanghai

router = APIRouter(prefix="/api/settings", tags=["settings"])

DEFAULT_USER_PREFERENCES: dict[str, Any] = {
    "active_strategy_profile": "short_term",
    "custom_weights": {
        "news": 25,
        "sentiment": 25,
        "capital": 25,
        "technical": 25,
    },
    "color_scheme": "red_up",  # red_up (A股默认红涨绿跌) | green_up (国际绿涨红跌)
    "default_fee_rate": 0.0012,
}

SENSITIVE_KEYS = {
    "llm_api_key",
    "llm_fast_api_key",
    "tushare_token",
    "tdx_gateway_token",
    "app_access_password",
    "app_secret_key",
    "database_url",
    "api_key",
    "password",
    "secret",
    "token",
}


def _strip_sensitive(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {
            k: _strip_sensitive(v)
            for k, v in obj.items()
            if k.lower() not in SENSITIVE_KEYS
            and not any(s in k.lower() for s in ("password", "api_key", "secret", "token"))
        }
    if isinstance(obj, list):
        return [_strip_sensitive(item) for item in obj]
    return obj


def _load_preferences(db: Session) -> dict[str, Any]:
    prefs = json.loads(json.dumps(DEFAULT_USER_PREFERENCES))
    row = db.get(AppSetting, "user_preferences")
    if row:
        try:
            saved = json.loads(row.value_json)
            if isinstance(saved, dict):
                prefs.update(_strip_sensitive(saved))
        except json.JSONDecodeError:
            pass
    return prefs


def _save_preferences(db: Session, prefs: dict[str, Any]) -> dict[str, Any]:
    clean = _strip_sensitive(prefs)
    merged = _load_preferences(db)
    merged.update(clean)
    now = now_shanghai()
    upsert_rows(
        db,
        AppSetting,
        [{"key": "user_preferences", "value_json": json.dumps(merged, ensure_ascii=False), "updated_at": now}],
        index_elements=["key"],
        update_columns=["value_json", "updated_at"],
    )
    db.commit()
    return merged


class PreferencesUpdate(BaseModel):
    active_strategy_profile: str | None = None
    custom_weights: dict[str, float] | None = None
    color_scheme: str | None = None
    default_fee_rate: float | None = Field(default=None, ge=0.0, le=0.05)


class ReviewNoteCreate(BaseModel):
    trade_date: date | None = None
    symbol: str | None = None
    signal_id: int | None = None
    title: str = Field(..., min_length=1, max_length=200)
    content: str = Field(..., min_length=1)
    tags: list[str] = Field(default_factory=list)


class ConfigImportPayload(BaseModel):
    version: str | None = "1.0"
    preferences: dict[str, Any] = Field(default_factory=dict)
    watchlist: list[dict[str, Any]] = Field(default_factory=list)
    review_notes: list[dict[str, Any]] = Field(default_factory=list)
    replace_watchlist: bool = False


@router.get("")
def get_user_settings(db: Session = Depends(get_db)) -> dict:
    settings = get_settings()
    prefs = _load_preferences(db)
    return {
        "preferences": prefs,
        "runtime": {
            "timezone": "Asia/Shanghai",
            "db_dialect": settings.db_dialect,
            "scheduler_enabled": settings.enable_scheduler,
            "data_provider": settings.data_provider,
            "tdx_mode": settings.tdx_mode,
            "tdx_configured": settings.tdx_configured,
            "llm_configured": settings.llm_configured,
            "llm_fast_model": settings.llm_fast_model,
            "llm_reasoning_model": settings.llm_reasoning_model,
            "data_proxy_configured": bool(settings.data_proxy_url.strip()),
            "llm_proxy_configured": bool(settings.llm_proxy_url.strip()),
            "tushare_configured": bool(settings.tushare_token.strip()),
            "max_auction_core_stocks": settings.max_auction_core_stocks,
        },
    }


@router.put("")
def update_user_settings(payload: PreferencesUpdate, db: Session = Depends(get_db)) -> dict:
    update_dict: dict[str, Any] = {}
    if payload.active_strategy_profile is not None:
        if payload.active_strategy_profile not in {"short_term", "swing_trend", "event_driven", "custom"}:
            raise HTTPException(status_code=400, detail="无效的策略预设标识")
        update_dict["active_strategy_profile"] = payload.active_strategy_profile
    if payload.custom_weights is not None:
        required_dims = {"news", "sentiment", "capital", "technical"}
        if not required_dims.issubset(payload.custom_weights.keys()):
            raise HTTPException(status_code=400, detail="权重必须包含 news/sentiment/capital/technical 四维")
        total = sum(max(0.0, float(payload.custom_weights[k])) for k in required_dims)
        if total <= 0:
            raise HTTPException(status_code=400, detail="权重之和必须大于 0")
        update_dict["custom_weights"] = {
            k: round(max(0.0, float(payload.custom_weights[k])) * 100.0 / total, 2)
            for k in ["news", "sentiment", "capital", "technical"]
        }
    if payload.color_scheme is not None:
        if payload.color_scheme not in {"red_up", "green_up"}:
            raise HTTPException(status_code=400, detail="color_scheme 仅支持 red_up 或 green_up")
        update_dict["color_scheme"] = payload.color_scheme
    if payload.default_fee_rate is not None:
        update_dict["default_fee_rate"] = payload.default_fee_rate

    saved = _save_preferences(db, update_dict)
    return {"preferences": saved}


@router.get("/notes")
def list_review_notes(
    symbol: str | None = None,
    limit: int = 50,
    db: Session = Depends(get_db),
) -> dict:
    stmt = select(ReviewNote).order_by(ReviewNote.created_at.desc()).limit(min(limit, 200))
    if symbol:
        stmt = stmt.where(ReviewNote.symbol == symbol.strip())
    rows = db.scalars(stmt).all()
    return {
        "items": [
            {
                "id": r.id,
                "trade_date": r.trade_date.isoformat(),
                "symbol": r.symbol,
                "signal_id": r.signal_id,
                "title": r.title,
                "content": r.content,
                "tags": json.loads(r.tags_json or "[]"),
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ]
    }


@router.post("/notes")
def create_review_note(payload: ReviewNoteCreate, db: Session = Depends(get_db)) -> dict:
    now = now_shanghai()
    note = ReviewNote(
        trade_date=payload.trade_date or today_shanghai(),
        symbol=payload.symbol.strip() if payload.symbol else None,
        signal_id=payload.signal_id,
        title=payload.title.strip(),
        content=payload.content.strip(),
        tags_json=json.dumps(payload.tags, ensure_ascii=False),
        created_at=now,
        updated_at=now,
    )
    db.add(note)
    db.commit()
    db.refresh(note)
    return {
        "id": note.id,
        "trade_date": note.trade_date.isoformat(),
        "symbol": note.symbol,
        "signal_id": note.signal_id,
        "title": note.title,
        "content": note.content,
        "tags": json.loads(note.tags_json or "[]"),
        "created_at": note.created_at.isoformat(),
    }


@router.delete("/notes/{note_id}")
def delete_review_note(note_id: int, db: Session = Depends(get_db)) -> dict:
    note = db.get(ReviewNote, note_id)
    if not note:
        raise HTTPException(status_code=404, detail="复盘记录不存在")
    db.delete(note)
    db.commit()
    return {"deleted": True, "id": note_id}


@router.get("/export")
def export_config_json(db: Session = Depends(get_db)) -> dict:
    """Export watchlist, custom strategy weights, preferences & review notes (excluding secrets)."""
    prefs = _load_preferences(db)
    watchlist_rows = db.scalars(select(Watchlist).order_by(Watchlist.created_at.asc())).all()
    notes_rows = db.scalars(select(ReviewNote).order_by(ReviewNote.created_at.asc())).all()

    return {
        "version": "1.0",
        "exported_at": now_shanghai().isoformat(),
        "note": "此导出文件已脱敏，不含任何 LLM API Key、Tushare Token 或访问密码。",
        "preferences": _strip_sensitive(prefs),
        "watchlist": [
            {
                "symbol": w.symbol,
                "name": w.name,
                "market": w.market,
                "group_tag": w.group_tag,
                "is_auction_core": w.is_auction_core,
                "notes": w.notes,
                "strategy_override": w.strategy_override,
            }
            for w in watchlist_rows
        ],
        "review_notes": [
            {
                "trade_date": n.trade_date.isoformat(),
                "symbol": n.symbol,
                "signal_id": n.signal_id,
                "title": n.title,
                "content": n.content,
                "tags": json.loads(n.tags_json or "[]"),
            }
            for n in notes_rows
        ],
    }


@router.post("/import")
def import_config_json(payload: ConfigImportPayload, db: Session = Depends(get_db)) -> dict:
    """Import sanitized JSON config (watchlist, preferences, review notes)."""
    settings = get_settings()
    now = now_shanghai()

    saved_prefs = _save_preferences(db, payload.preferences) if payload.preferences else _load_preferences(db)

    imported_watchlist = 0
    core_capped = False
    if payload.watchlist:
        if payload.replace_watchlist:
            db.query(Watchlist).delete()
            db.flush()

        existing_core_symbols = {
            w.symbol
            for w in db.scalars(select(Watchlist).where(Watchlist.is_auction_core.is_(True))).all()
        }
        rows_to_upsert: list[dict[str, Any]] = []
        for item in payload.watchlist:
            sym = str(item.get("symbol", "")).strip()
            if not sym or len(sym) != 6 or not sym.isdigit():
                continue
            want_core = bool(item.get("is_auction_core", False))
            if want_core and sym not in existing_core_symbols:
                if len(existing_core_symbols) >= settings.max_auction_core_stocks:
                    want_core = False
                    core_capped = True
                else:
                    existing_core_symbols.add(sym)
            rows_to_upsert.append(
                {
                    "symbol": sym,
                    "name": str(item.get("name") or sym)[:64],
                    "market": str(item.get("market") or ("SH" if sym.startswith(("6", "9")) else "BJ" if sym.startswith(("4", "8")) else "SZ"))[:8],
                    "group_tag": str(item.get("group_tag") or "导入自选")[:64],
                    "is_auction_core": want_core,
                    "notes": str(item.get("notes") or ""),
                    "strategy_override": item.get("strategy_override"),
                    "created_at": now,
                    "updated_at": now,
                }
            )
        if rows_to_upsert:
            upsert_rows(
                db,
                Watchlist,
                rows_to_upsert,
                index_elements=["symbol"],
                update_columns=["name", "market", "group_tag", "is_auction_core", "notes", "strategy_override", "updated_at"],
            )
            imported_watchlist = len(rows_to_upsert)

    imported_notes = 0
    if payload.review_notes:
        existing_sigs = {
            (n.trade_date.isoformat(), n.symbol, n.title)
            for n in db.scalars(select(ReviewNote)).all()
        }
        for item in payload.review_notes:
            title = str(item.get("title", "")).strip()
            content = str(item.get("content", "")).strip()
            if not title or not content:
                continue
            raw_date = str(item.get("trade_date") or today_shanghai().isoformat())
            try:
                td = date.fromisoformat(raw_date[:10])
            except ValueError:
                td = today_shanghai()
            sym = str(item.get("symbol")).strip() if item.get("symbol") else None
            sig = (td.isoformat(), sym, title)
            if sig in existing_sigs:
                continue
            existing_sigs.add(sig)
            db.add(
                ReviewNote(
                    trade_date=td,
                    symbol=sym,
                    signal_id=item.get("signal_id"),
                    title=title[:200],
                    content=content,
                    tags_json=json.dumps(item.get("tags") or [], ensure_ascii=False),
                    created_at=now,
                    updated_at=now,
                )
            )
            imported_notes += 1

    db.commit()
    return {
        "imported_watchlist": imported_watchlist,
        "imported_notes": imported_notes,
        "core_capped_warning": core_capped,
        "preferences": saved_prefs,
    }
