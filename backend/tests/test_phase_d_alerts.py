"""Phase D tests: intraday price/pct/vol_ratio alerts, cooldown dedup, Mock guard, webhook & market depth."""

from __future__ import annotations

from unittest.mock import patch

from app.collectors.manager import collector_manager
from app.config import get_settings
from app.db.session import get_session_factory
from app.engines.alert_engine import evaluate_active_alerts


def test_alerts_crud_trigger_cooldown_and_test_endpoint(client):
    # 1. Create an alert rule
    create_resp = client.post(
        "/api/alerts",
        json={
            "symbol": "300750",
            "alert_type": "price_above",
            "threshold": 210.0,
            "cooldown_minutes": 30,
            "channels": ["web", "webhook"],
            "note": "突破前高提醒",
        },
    )
    assert create_resp.status_code == 200
    rule = create_resp.json()
    assert rule["symbol"] == "300750"
    assert rule["enabled"] is True
    assert rule["threshold"] == 210.0
    rule_id = rule["id"]

    # 2. Evaluate against controlled quote override -> triggers once
    with patch("app.engines.alert_engine.dispatch_webhooks", return_value=["feishu"]) as mock_wh:
        with get_session_factory()() as db:
            triggered = evaluate_active_alerts(
                db,
                quotes_override={
                    "300750": {
                        "symbol": "300750",
                        "name": "宁德时代",
                        "price": 215.50,
                        "pct_chg": 3.85,
                        "vol_ratio": 1.9,
                    }
                },
                broadcast=False,
            )
            assert len(triggered) == 1
            assert triggered[0]["symbol"] == "300750"
            assert "feishu" in triggered[0]["channels_notified"]
            assert mock_wh.call_count == 1

            # 3. Immediate re-evaluation inside 30-min cooldown -> suppressed
            triggered_again = evaluate_active_alerts(
                db,
                quotes_override={
                    "300750": {
                        "symbol": "300750",
                        "name": "宁德时代",
                        "price": 220.00,
                        "pct_chg": 5.5,
                        "vol_ratio": 2.4,
                    }
                },
                broadcast=False,
            )
            assert triggered_again == []

    # 4. PATCH toggle off & verify list includes rule and event
    patch_resp = client.patch(f"/api/alerts/{rule_id}", json={"enabled": False, "threshold": 225.0})
    assert patch_resp.status_code == 200
    assert patch_resp.json()["enabled"] is False
    assert patch_resp.json()["threshold"] == 225.0

    list_resp = client.get("/api/alerts")
    assert list_resp.status_code == 200
    body = list_resp.json()
    assert any(r["id"] == rule_id for r in body["rules"])
    assert len(body["events"]) >= 1

    # 5. Test dispatch endpoint
    with patch("app.routers.alerts.dispatch_webhooks", return_value=[]):
        test_resp = client.post("/api/alerts/test")
        assert test_resp.status_code == 200
        assert test_resp.json()["ok"] is True
        assert "web" in test_resp.json()["channels_notified"]

    # 6. Delete rule
    del_resp = client.delete(f"/api/alerts/{rule_id}")
    assert del_resp.status_code == 200


def test_alerts_suppress_mock_outside_mock_mode(client, monkeypatch):
    # Create an easily triggered pct_above rule
    resp = client.post(
        "/api/alerts",
        json={
            "symbol": "588710",
            "alert_type": "pct_above",
            "threshold": -50.0,
            "cooldown_minutes": 1,
            "channels": ["web", "webhook"],
        },
    )
    assert resp.status_code == 200

    # Simulate DATA_MODE=auto while batch quotes return Mock status -> must NOT fire false alerts
    monkeypatch.setenv("DATA_MODE", "auto")
    get_settings.cache_clear()
    try:
        with patch.object(
            collector_manager,
            "get_batch_quotes",
            return_value=([{"symbol": "588710", "name": "科创半导体ETF", "price": 1.250, "pct_chg": 4.2, "vol_ratio": 2.1}], "Mock"),
        ):
            with get_session_factory()() as db:
                events = evaluate_active_alerts(db, broadcast=False)
                assert events == []
    finally:
        monkeypatch.setenv("DATA_MODE", "mock")
        get_settings.cache_clear()


def test_market_depth_endpoint_schema(client):
    resp = client.get("/api/market/depth")
    assert resp.status_code == 200
    data = resp.json()
    assert "industries" in data and len(data["industries"]) >= 1
    assert "concepts" in data and len(data["concepts"]) >= 1
    assert "limit_up_ladder" in data and len(data["limit_up_ladder"]) >= 1
    assert "broken_pool" in data
    assert "limit_down_pool" in data
    # Verify ladder items have expected fields
    item = data["limit_up_ladder"][0]
    assert "symbol" in item and "consecutive_boards" in item and "first_seal_time" in item
