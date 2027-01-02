"""Phase E tests: WebSocket auth enforcement, Cloud Scheduler cron secret, diagnostics & ephemeral DB warning."""

from __future__ import annotations

import pytest
from starlette.websockets import WebSocketDisconnect

from app.config import get_settings


def test_websocket_enforces_access_password_gate(client, monkeypatch):
    monkeypatch.setenv("APP_ACCESS_PASSWORD", "super-secret-ws-pass")
    get_settings.cache_clear()
    try:
        # 1. Unauthenticated WebSocket connection must be rejected with close code 4401
        with pytest.raises(WebSocketDisconnect) as exc_info:
            with client.websocket_connect("/ws/live") as ws:
                ws.receive_json()
        assert exc_info.value.code == 4401

        # 2. Authenticate via POST /api/auth/login -> sets cookie -> WebSocket succeeds
        login_resp = client.post("/api/auth/login", json={"password": "super-secret-ws-pass"})
        assert login_resp.status_code == 200
        token = login_resp.json()["token"]

        with client.websocket_connect(f"/ws/live?token={token}") as ws:
            msg = ws.receive_json()
            assert msg["type"] == "connected"
    finally:
        monkeypatch.setenv("APP_ACCESS_PASSWORD", "")
        get_settings.cache_clear()


def test_internal_cron_endpoint_security_and_execution(client, monkeypatch):
    # 1. When CRON_SECRET is unset, must return 503
    monkeypatch.setenv("CRON_SECRET", "")
    get_settings.cache_clear()
    resp_unconfigured = client.post("/api/internal/cron/evaluate_alerts")
    assert resp_unconfigured.status_code == 503

    # 2. Configure CRON_SECRET + APP_ACCESS_PASSWORD -> cron uses X-Cron-Secret (bypasses cookie gate)
    monkeypatch.setenv("CRON_SECRET", "cron-secret-2026")
    monkeypatch.setenv("APP_ACCESS_PASSWORD", "ui-password")
    get_settings.cache_clear()
    try:
        # Wrong secret -> 401
        resp_bad = client.post(
            "/api/internal/cron/evaluate_alerts",
            headers={"X-Cron-Secret": "wrong-secret"},
        )
        assert resp_bad.status_code == 401

        # Unknown job -> 404
        resp_404 = client.post(
            "/api/internal/cron/nonexistent_job",
            headers={"X-Cron-Secret": "cron-secret-2026"},
        )
        assert resp_404.status_code == 404

        # Valid secret & valid job -> 200
        resp_ok = client.post(
            "/api/internal/cron/evaluate_alerts",
            headers={"X-Cron-Secret": "cron-secret-2026"},
        )
        assert resp_ok.status_code == 200
        data = resp_ok.json()
        assert data["ok"] is True
        assert data["job"] == "evaluate_alerts"
    finally:
        monkeypatch.setenv("CRON_SECRET", "")
        monkeypatch.setenv("APP_ACCESS_PASSWORD", "")
        get_settings.cache_clear()


def test_health_ephemeral_db_warning_and_diagnostics_endpoint(client, monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    get_settings.cache_clear()
    try:
        health_resp = client.get("/api/health")
        assert health_resp.status_code == 200
        h = health_resp.json()
        assert h["database"]["is_ephemeral_db"] is True
        assert h["database"]["persistence_warning"] is True
        assert "tdx_direct_enabled" in h["data_source"]
        assert "webhooks_configured" in h["alerts"]

        diag_resp = client.post("/api/settings/diagnostics")
        assert diag_resp.status_code == 200
        diag = diag_resp.json()
        assert diag["persistence_warning"] is True
        keys = {c["key"] for c in diag["checks"]}
        assert {"database", "tencent", "tdx_direct", "llm", "webhooks", "security"}.issubset(keys)
    finally:
        monkeypatch.setenv("APP_ENV", "development")
        get_settings.cache_clear()
