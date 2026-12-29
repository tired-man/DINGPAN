"""Phase 1 tests: timezone locking, DB schema, idempotent UPSERT, auth gate, health & config export."""

from __future__ import annotations

import os
from datetime import date, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select

from app.config import reload_settings
from app.db.models import (
    DailyStockMetric,
    NewsItem,
    Watchlist,
)
from app.db.session import get_engine
from app.db.upsert import upsert_rows
from app.main import create_app
from app.timezone import SHANGHAI_TZ, TradingPhase, get_trading_phase, now_shanghai


def test_shanghai_timezone_and_trading_phases():
    assert os.environ.get("TZ") == "Asia/Shanghai"
    now = now_shanghai()
    assert now.tzinfo is not None
    assert str(now.tzinfo) == "Asia/Shanghai"

    # Tuesday 2026-12-29 trading phases
    assert get_trading_phase(datetime(2026, 12, 29, 9, 17, tzinfo=SHANGHAI_TZ)) == TradingPhase.AUCTION_CANCELABLE
    assert get_trading_phase(datetime(2026, 12, 29, 9, 22, tzinfo=SHANGHAI_TZ)) == TradingPhase.AUCTION_LOCKED
    assert get_trading_phase(datetime(2026, 12, 29, 9, 26, tzinfo=SHANGHAI_TZ)) == TradingPhase.AUCTION_SETTLE
    assert get_trading_phase(datetime(2026, 12, 29, 10, 30, tzinfo=SHANGHAI_TZ)) == TradingPhase.MORNING_CONTINUOUS
    assert get_trading_phase(datetime(2026, 12, 29, 12, 0, tzinfo=SHANGHAI_TZ)) == TradingPhase.LUNCH_BREAK
    assert get_trading_phase(datetime(2026, 12, 29, 14, 0, tzinfo=SHANGHAI_TZ)) == TradingPhase.AFTERNOON_CONTINUOUS
    assert get_trading_phase(datetime(2026, 12, 29, 14, 58, tzinfo=SHANGHAI_TZ)) == TradingPhase.CLOSING_AUCTION
    assert get_trading_phase(datetime(2026, 12, 29, 15, 30, tzinfo=SHANGHAI_TZ)) == TradingPhase.POST_MARKET
    # Weekend
    assert get_trading_phase(datetime(2026, 12, 27, 10, 0, tzinfo=SHANGHAI_TZ)) == TradingPhase.NON_TRADING_DAY


def test_all_core_tables_created(isolated_db):
    inspector = inspect(get_engine())
    tables = set(inspector.get_table_names())
    expected = {
        "watchlist",
        "news_items",
        "market_sentiment_snapshots",
        "auction_ticks",
        "auction_snapshots",
        "auction_market_summaries",
        "daily_stock_metrics",
        "strategy_signals",
        "app_settings",
        "review_notes",
        "stock_directory",
    }
    assert expected.issubset(tables)


def test_idempotent_upsert_and_null_auction_fields(db_session):
    td = date(2026, 12, 29)
    row = {
        "trade_date": td,
        "symbol": "000001",
        "name": "平安银行",
        "open": 11.2,
        "high": 11.5,
        "low": 11.1,
        "close": 11.45,
        "pre_close": 11.15,
        "pct_chg": 2.69,
        "volume": 1200000.0,
        "amount": 1350000000.0,
        "turnover_rate": 0.62,
        "vol_ratio": 1.25,
        "amplitude": 3.59,
        "adj_factor": 1.0,
        "gap_pct": None,
        "auction_volume": None,
        "auction_amount": None,
        "auction_source": None,
    }
    upsert_rows(db_session, DailyStockMetric, [row], index_elements=["trade_date", "symbol"])
    # Repeat with updated close -> should update in-place, never duplicate
    row2 = dict(row, close=11.50, pct_chg=3.14)
    upsert_rows(db_session, DailyStockMetric, [row2], index_elements=["trade_date", "symbol"])
    db_session.commit()

    rows = db_session.scalars(select(DailyStockMetric)).all()
    assert len(rows) == 1
    assert rows[0].close == pytest.approx(11.50)
    # Missing auction fields must stay NULL, never 0
    assert rows[0].gap_pct is None
    assert rows[0].auction_volume is None
    assert rows[0].auction_amount is None
    assert rows[0].auction_source is None

    # Dedup news items by content_hash
    now = now_shanghai()
    news_row = {
        "source": "cls",
        "published_at": now,
        "title": "测试快讯",
        "content": "测试内容",
        "content_hash": "hash_abc_123",
    }
    upsert_rows(db_session, NewsItem, [news_row], index_elements=["content_hash"], do_nothing=True)
    upsert_rows(db_session, NewsItem, [news_row], index_elements=["content_hash"], do_nothing=True)
    db_session.commit()
    assert len(db_session.scalars(select(NewsItem)).all()) == 1


def test_health_endpoint(client: TestClient):
    resp = client.get("/api/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert data["database"]["connected"] is True
    assert data["database"]["dialect"] == "sqlite"
    assert data["time"]["timezone"] == "Asia/Shanghai"
    assert "shanghai_time" in data["time"]
    assert "status" in data["data_source"]
    assert data["scheduler"]["enabled"] is False


def test_password_access_gate(isolated_db, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("APP_ACCESS_PASSWORD", "quant-secret-2026")
    reload_settings()

    app = create_app()
    with TestClient(app) as tc:
        # /api/health remains public
        assert tc.get("/api/health").status_code == 200
        # /api/auth/status shows unauthenticated
        st = tc.get("/api/auth/status").json()
        assert st["auth_required"] is True
        assert st["authenticated"] is False
        # Protected route blocked
        assert tc.get("/api/settings").status_code == 401
        # Wrong password rejected
        assert tc.post("/api/auth/login", json={"password": "wrong"}).status_code == 401
        # Correct password succeeds and sets cookie + returns token
        login_resp = tc.post("/api/auth/login", json={"password": "quant-secret-2026"})
        assert login_resp.status_code == 200
        token = login_resp.json()["token"]
        assert token
        # Now cookie unlocks protected route
        assert tc.get("/api/settings").status_code == 200
        # Logout revokes cookie
        tc.post("/api/auth/logout")
        assert tc.get("/api/settings").status_code == 401
        # Bearer token still works for scripts (e.g. local_watchlist_sync.py)
        assert tc.get("/api/settings", headers={"Authorization": f"Bearer {token}"}).status_code == 200


def test_settings_json_export_import_strips_secrets(client: TestClient, db_session):
    now = now_shanghai()
    db_session.add(
        Watchlist(
            symbol="600519",
            name="贵州茅台",
            market="SH",
            group_tag="核心蓝筹",
            is_auction_core=True,
            notes="白酒龙头",
            created_at=now,
            updated_at=now,
        )
    )
    db_session.commit()

    # Update preferences and add a review note
    r = client.put(
        "/api/settings",
        json={
            "active_strategy_profile": "swing_trend",
            "custom_weights": {"news": 15, "sentiment": 15, "capital": 30, "technical": 40},
            "color_scheme": "red_up",
        },
    )
    assert r.status_code == 200

    note_r = client.post(
        "/api/settings/notes",
        json={"symbol": "600519", "title": "缩量回踩MA20", "content": "承接良好", "tags": ["波段"]},
    )
    assert note_r.status_code == 200

    exported = client.get("/api/settings/export").json()
    raw_str = str(exported).lower()
    assert "api_key" not in raw_str
    assert "password" not in raw_str
    assert len(exported["watchlist"]) == 1
    assert len(exported["review_notes"]) == 1
    assert exported["preferences"]["active_strategy_profile"] == "swing_trend"

    # Re-import idempotently
    imp = client.post("/api/settings/import", json=exported).json()
    assert imp["imported_watchlist"] == 1
    assert imp["imported_notes"] == 0  # already exists, deduplicated
