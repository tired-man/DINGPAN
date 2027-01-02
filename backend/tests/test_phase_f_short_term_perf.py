"""Phase F tests: A-share short-term intraday radar, auto-sentinel, coalesced snapshot API, Singleflight & GZip."""

from __future__ import annotations

import threading
import time

from app.collectors.manager import DataCollectorManager
from app.engines.short_term_engine import (
    DEFAULT_SENTINEL_CONFIG,
    ShortTermStateTracker,
    compute_quote_board_metrics,
    short_term_tracker,
)


def test_short_term_board_metrics_and_9_patterns():
    tracker = ShortTermStateTracker()
    cfg = {**DEFAULT_SENTINEL_CONFIG, "cooldown_minutes": 10}

    # 1. Approaching 10% main-board limit-up (pre_close=10.00 -> limit_up=11.00, price=10.88 -> dist=1.20%)
    bm, sigs = tracker.evaluate_quote(
        {
            "symbol": "002261",
            "name": "拓维信息",
            "pre_close": 10.00,
            "open": 10.20,
            "high": 10.90,
            "low": 10.15,
            "price": 10.88,
            "pct_chg": 8.80,
            "volume": 120000,
            "amount": 1.28e8,
            "bid1": 10.88,
            "bid1_vol": 2500,
            "ask1": 10.89,
            "ask1_vol": 1800,
            "ticks": [{"time": "10:05:12", "price": 10.88, "volume": 1500, "amount": 1_632_000.0, "side": "B"}],
        },
        cfg,
        respect_cooldown=True,
    )
    assert bm["limit_up_price"] == 11.00
    assert bm["limit_down_price"] == 9.00
    assert bm["dist_to_limit_up_pct"] == 1.20
    fired_types = {s["alert_type"] for s in sigs}
    assert "approaching_limit_up" in fired_types
    assert "block_buy" in fired_types

    # 2. Limit-up sealed with healthy 5500万 seal -> fires limit_up_sealed (and rocket_surge from 10.88->11.00 if >=2.2%)
    bm2, sigs2 = tracker.evaluate_quote(
        {
            "symbol": "002261",
            "name": "拓维信息",
            "pre_close": 10.00,
            "open": 10.20,
            "high": 11.00,
            "low": 10.15,
            "price": 11.00,
            "pct_chg": 10.00,
            "volume": 160000,
            "amount": 1.72e8,
            "bid1": 11.00,
            "bid1_vol": 50000,  # 50000 hands * 100 * 11.00 = 55,000,000 (5500万)
            "ask1": 0.0,
            "ask1_vol": 0.0,
        },
        cfg,
        respect_cooldown=True,
    )
    assert bm2["is_limit_up"] is True
    assert bm2["seal_amount"] == 55_000_000.0
    assert "limit_up_sealed" in {s["alert_type"] for s in sigs2}

    # 3. Seal depleting (< 1500万 and < 35% of 5500万 peak) -> fires seal_depleting
    _bm3, sigs3 = tracker.evaluate_quote(
        {
            "symbol": "002261",
            "name": "拓维信息",
            "pre_close": 10.00,
            "open": 10.20,
            "high": 11.00,
            "low": 10.15,
            "price": 11.00,
            "pct_chg": 10.00,
            "volume": 195000,
            "amount": 2.10e8,
            "bid1": 11.00,
            "bid1_vol": 6000,  # 660万
            "ask1": 0.0,
            "ask1_vol": 0.0,
        },
        cfg,
        respect_cooldown=True,
    )
    assert "seal_depleting" in {s["alert_type"] for s in sigs3}

    # 4. Board broken (high=11.00, current price drops to 10.65 -> -3.5% dive) -> fires board_broken & rapid_dive
    bm4, sigs4 = tracker.evaluate_quote(
        {
            "symbol": "002261",
            "name": "拓维信息",
            "pre_close": 10.00,
            "open": 10.20,
            "high": 11.00,
            "low": 10.15,
            "price": 10.65,
            "pct_chg": 6.50,
            "volume": 240000,
            "amount": 2.58e8,
            "bid1": 10.64,
            "bid1_vol": 800,
            "ask1": 10.65,
            "ask1_vol": 1200,
        },
        cfg,
        respect_cooldown=True,
    )
    assert bm4["is_broken_board"] is True
    t4 = {s["alert_type"] for s in sigs4}
    assert "board_broken" in t4
    assert "rapid_dive" in t4

    # 5. Rocket surge on a fresh 20cm stock via 1-min points
    _bm5, sigs5 = tracker.evaluate_quote(
        {
            "symbol": "300308",
            "name": "中际旭创",
            "pre_close": 100.00,
            "open": 101.00,
            "high": 105.50,
            "low": 100.50,
            "price": 105.20,
            "pct_chg": 5.20,
            "volume": 90000,
            "amount": 9.3e8,
        },
        cfg,
        minute_points=[
            {"time": "09:40", "price": 101.0, "avg_price": 101.0},
            {"time": "09:41", "price": 101.5, "avg_price": 101.2},
            {"time": "09:42", "price": 102.8, "avg_price": 101.8},
            {"time": "09:43", "price": 105.2, "avg_price": 102.5},
        ],
        respect_cooldown=True,
    )
    assert "rocket_surge" in {s["alert_type"] for s in sigs5}


def test_short_term_sentinel_endpoints_and_single_stock_board_rules(client):
    short_term_tracker.reset()
    # Seed demo watchlist first
    seed_resp = client.post("/api/watchlist/seed-demo")
    assert seed_resp.status_code == 200

    # Update sentinel config
    cfg_resp = client.put(
        "/api/alerts/short-term/config",
        json={
            "enabled": True,
            "scope": "watchlist",
            "surge_threshold_pct": 1.8,
            "block_order_wan": 50.0,
            "seal_warn_wan": 1800.0,
            "cooldown_minutes": 5,
        },
    )
    assert cfg_resp.status_code == 200
    assert cfg_resp.json()["sentinel"]["block_order_wan"] == 50.0

    # Create a single-stock short-term board rule (`approaching_limit_up`)
    rule_resp = client.post(
        "/api/alerts",
        json={
            "symbol": "300308",
            "alert_type": "approaching_limit_up",
            "threshold": 1.8,
            "cooldown_minutes": 10,
            "note": "龙头冲板打板预备",
        },
    )
    assert rule_resp.status_code == 200
    assert rule_resp.json()["alert_type"] == "approaching_limit_up"

    # Trigger manual short-term scan
    scan_resp = client.post("/api/alerts/short-term/scan")
    assert scan_resp.status_code == 200
    scan_body = scan_resp.json()
    assert scan_body["scanned_count"] >= 4
    assert "items" in scan_body

    # Read short-term feed
    feed_resp = client.get("/api/alerts/short-term/feed")
    assert feed_resp.status_code == 200
    assert len(feed_resp.json()["signal_catalog"]) >= 10


def test_snapshot_endpoint_gzip_and_singleflight_stampede_protection(client):
    # 1. Bundled /api/market/snapshot/588710 returns 3-decimal ETF limit prices + minute + orderbook + gzip
    resp = client.get(
        "/api/market/snapshot/588710",
        headers={"Accept-Encoding": "gzip"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["stock"]["symbol"] == "588710"
    assert body["stock"]["price_precision"] == 3
    assert len(body["minute"]["points"]) > 50
    assert len(body["orderbook"]["book"]["bids"]) == 5
    bm = body["board_metrics"]
    assert bm["limit_pct"] == 20.0
    assert bm["limit_up_price"] is not None and bm["limit_down_price"] is not None
    # Verify ETF 3-decimal limit price calculation
    expected_lu, _ = compute_quote_board_metrics(body["orderbook"]["book"])["limit_up_price"], None
    assert bm["limit_up_price"] == expected_lu

    # 2. Singleflight: 10 concurrent threads hitting a cold cache key invoke upstream provider ONLY ONCE
    mgr = DataCollectorManager()
    call_counter = 0
    counter_lock = threading.Lock()

    def _slow_upstream():
        nonlocal call_counter
        with counter_lock:
            call_counter += 1
        time.sleep(0.06)
        return [{"symbol": "000001", "price": 3300.0}]

    results: list = []

    def _worker():
        val, _st = mgr._run_with_fallback(
            cache_key="sf_test_key",
            endpoint_key="sf_ep",
            providers=[],
            mock_fn=_slow_upstream,
            ttl=30.0,
        )
        results.append(val)

    threads = [threading.Thread(target=_worker) for _ in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(results) == 10
    assert call_counter == 1

    # 3. Persistent HTTP connection pool reuse in TencentSinaAdapter
    with mgr.tencent._client(timeout=4.5) as c1:
        pass
    with mgr.tencent._client(timeout=4.5) as c2:
        pass
    assert c1 is c2
    assert not c1.is_closed
