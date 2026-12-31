"""Phase 2 tests: collectors, fallback degradation, sentiment/auction/technical engines, scheduler & WS."""

from __future__ import annotations

import os
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.collectors.base import CircuitBreaker, scoped_data_proxy
from app.collectors.manager import DataCollectorManager
from app.config import reload_settings
from app.engines.auction_engine import (
    analyze_stock_auction_ticks,
    classify_closing_auction,
    classify_market_auction_regime,
)
from app.engines.sentiment_engine import compute_sentiment
from app.engines.technical_engine import compute_technical_analysis
from app.scheduler.jobs import start_scheduler, stop_scheduler


def test_sentiment_engine_five_stages():
    freezing = compute_sentiment(
        {
            "up_count": 620,
            "down_count": 4500,
            "flat_count": 100,
            "limit_up_count": 14,
            "limit_down_count": 58,
            "broken_board_count": 25,
            "broken_board_rate": 64.1,
            "max_consecutive_boards": 2,
            "prev_limit_up_premium": -3.5,
            "total_market_amount": 6.8e11,
            "vol_change_ratio": 0.72,
        }
    )
    assert freezing["sentiment_cycle"] == "冰点"
    assert 0 <= freezing["sentiment_score"] < 25

    main_up = compute_sentiment(
        {
            "up_count": 4200,
            "down_count": 900,
            "flat_count": 120,
            "limit_up_count": 118,
            "limit_down_count": 2,
            "broken_board_count": 15,
            "broken_board_rate": 11.3,
            "max_consecutive_boards": 8,
            "prev_limit_up_premium": 4.8,
            "total_market_amount": 2.1e12,
            "vol_change_ratio": 1.32,
        }
    )
    assert main_up["sentiment_cycle"] == "主升"
    assert main_up["sentiment_score"] >= 70

    ebb = compute_sentiment(
        {
            "up_count": 1800,
            "down_count": 3300,
            "flat_count": 120,
            "limit_up_count": 38,
            "limit_down_count": 22,
            "broken_board_count": 28,
            "broken_board_rate": 42.4,
            "max_consecutive_boards": 4,
            "prev_limit_up_premium": -1.8,
            "total_market_amount": 1.1e12,
            "vol_change_ratio": 0.85,
        },
        prev_score=74.0,
    )
    assert ebb["sentiment_cycle"] == "退潮"


def test_auction_engine_flags_and_regimes():
    td = date(2026, 12, 29)
    # 9:19:50 cancel drop + 9:23-9:25 late surge test cases
    fake_high_ticks = [
        {"tick_time": "09:16:00", "price": 10.60, "pre_close": 10.0, "pct_chg": 6.0, "volume": 1000, "amount": 1060000},
        {"tick_time": "09:19:45", "price": 10.55, "pre_close": 10.0, "pct_chg": 5.5, "volume": 1500, "amount": 1582500},
        {"tick_time": "09:20:00", "price": 10.20, "pre_close": 10.0, "pct_chg": 2.0, "volume": 1600, "amount": 1632000},
        {"tick_time": "09:23:00", "price": 10.18, "pre_close": 10.0, "pct_chg": 1.8, "volume": 2000, "amount": 2036000},
        {"tick_time": "09:25:00", "price": 10.15, "pre_close": 10.0, "pct_chg": 1.5, "volume": 2600, "amount": 2639000},
    ]
    res_drop = analyze_stock_auction_ticks("000001", "测试A", td, fake_high_ticks, prev_day_amount=52780000.0)
    assert res_drop["pre_drop_flag"] is True
    assert res_drop["late_surge_flag"] is False
    assert res_drop["auction_amt_ratio"] == pytest.approx(5.0, abs=0.05)
    assert "撤单诱多" in res_drop["auction_tag"]

    surge_ticks = [
        {"tick_time": "09:18:00", "price": 10.10, "pre_close": 10.0, "pct_chg": 1.0, "volume": 1000, "amount": 1010000},
        {"tick_time": "09:20:00", "price": 10.15, "pre_close": 10.0, "pct_chg": 1.5, "volume": 1400, "amount": 1421000},
        {"tick_time": "09:23:00", "price": 10.20, "pre_close": 10.0, "pct_chg": 2.0, "volume": 2000, "amount": 2040000},
        {"tick_time": "09:25:00", "price": 10.42, "pre_close": 10.0, "pct_chg": 4.2, "volume": 3800, "amount": 3959600},
    ]
    res_surge = analyze_stock_auction_ticks("000002", "测试B", td, surge_ticks)
    assert res_surge["pre_drop_flag"] is False
    assert res_surge["late_surge_flag"] is True
    assert "抢筹" in res_surge["auction_tag"]

    # Closing auction classification
    c_surge = classify_closing_auction(price_1457=20.0, close_price_1500=20.24)
    assert c_surge["closing_auction_dev"] == pytest.approx(1.2)
    assert "偷袭" in c_surge["closing_anomaly_type"]

    # Market regimes
    assert classify_market_auction_regime(
        {"prev_limit_up_avg_gap": 4.1, "auction_limit_up_count": 18, "auction_limit_down_count": 1, "high_open_ratio": 64.0}
    ) == "超预期一致"
    assert classify_market_auction_regime(
        {"prev_limit_up_avg_gap": -3.1, "auction_limit_up_count": 2, "auction_limit_down_count": 18, "high_open_ratio": 18.0}
    ) == "核按钮恐慌"


def test_technical_engine_indicators_and_breakout():
    # Construct 70 ascending bars ending with a strong volume 20-day breakout
    bars = []
    price = 20.0
    for i in range(70):
        step = 0.12 if i < 69 else 1.6
        open_p = round(price, 2)
        close_p = round(price + step, 2)
        high_p = round(close_p + 0.15, 2)
        low_p = round(open_p - 0.10, 2)
        vol = 100000.0 if i < 69 else 260000.0
        bars.append(
            {
                "trade_date": f"2026-09-{(i % 28) + 1:02d}",
                "open": open_p,
                "high": high_p,
                "low": low_p,
                "close": close_p,
                "pre_close": open_p,
                "pct_chg": round((close_p / open_p - 1) * 100, 2),
                "volume": vol,
                "amount": vol * 100 * close_p,
                "turnover_rate": 2.5,
            }
        )
        price = close_p

    res = compute_technical_analysis(bars)
    latest = res["latest"]
    assert latest["ma5"] > latest["ma10"] > latest["ma20"] > latest["ma60"]
    assert latest["boll_upper"] > latest["boll_mid"] > latest["boll_lower"]
    assert latest["rsi14"] is not None and 0 <= latest["rsi14"] <= 100
    assert latest["kdj_k"] is not None
    assert latest["vol_ratio"] > 2.0

    signal_codes = {s["code"] for s in res["signals"]}
    assert "MA_BULL_ALIGNMENT" in signal_codes
    assert "BREAKOUT_20D_HIGH" in signal_codes
    assert len(res["key_levels"]["support_levels"]) >= 1
    assert len(res["key_levels"]["resistance_levels"]) >= 1
    assert res["technical_score"] > 60


def test_core_bid_ask_limit_and_proxy_isolation():
    mgr = DataCollectorManager()
    # Rejects > 20 core stocks or non-core symbol
    too_many = {f"{i:06d}" for i in range(21)}
    with pytest.raises(ValueError):
        mgr.get_core_bid_ask("000001", allowed_core_symbols=too_many)
    with pytest.raises(ValueError):
        mgr.get_core_bid_ask("999999", allowed_core_symbols={"000001", "600519"})

    # Scoped proxy does NOT mutate global os.environ
    before_http = os.environ.get("HTTP_PROXY")
    with scoped_data_proxy("http://127.0.0.1:7890"):
        assert os.environ.get("HTTP_PROXY") == before_http
    assert os.environ.get("HTTP_PROXY") == before_http


def test_live_failure_gracefully_degrades_to_mock(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DATA_MODE", "live")
    reload_settings()
    mgr = DataCollectorManager()

    def _boom():
        raise ConnectionError("WAF 403 rate limited")

    monkeypatch.setattr(mgr.tencent, "fetch_indices", _boom)
    monkeypatch.setattr(mgr.akshare, "fetch_indices", _boom)
    indices, status = mgr.get_indices(force_live=True)
    assert status == "Mock"
    assert len(indices) == 5
    assert indices[0]["symbol"] == "000001"

    # Circuit breaker opens after threshold failures
    cb = CircuitBreaker(failure_threshold=2, cooldown_seconds=60.0)
    cb.record_failure("ep")
    assert cb.is_open("ep") is False
    cb.record_failure("ep")
    assert cb.is_open("ep") is True


def test_phase2_api_endpoints_and_websocket(client: TestClient):
    ov = client.get("/api/market/overview")
    assert ov.status_code == 200
    ov_data = ov.json()
    assert len(ov_data["indices"]) == 5
    assert 0 <= ov_data["sentiment"]["sentiment_score"] <= 100
    assert ov_data["sentiment"]["sentiment_cycle"] in {"冰点", "修复", "主升", "分歧", "退潮"}
    assert ov_data["data_status"] in {"Live", "Cached", "Mock"}

    kl = client.get("/api/market/kline/300750?period=daily&count=90")
    assert kl.status_code == 200
    kl_data = kl.json()
    assert kl_data["stock"]["name"] == "宁德时代"
    assert len(kl_data["bars"]) == 90
    assert "ma20" in kl_data["latest"]
    assert "support_levels" in kl_data["key_levels"]

    news = client.get("/api/market/news?limit=10")
    assert news.status_code == 200
    assert len(news.json()["items"]) >= 5

    srch = client.get("/api/market/search?q=茅台")
    assert srch.status_code == 200
    assert any(x["symbol"] == "600519" for x in srch.json()["items"])

    radar = client.get("/api/auction/radar")
    assert radar.status_code == 200
    radar_data = radar.json()
    assert radar_data["market_summary"]["market_auction_label"] in {
        "超预期一致", "良性分歧", "弱势低于预期", "核按钮恐慌"
    }
    assert len(radar_data["core_stocks"]) >= 1
    assert len(radar_data["core_stocks"][0]["ticks"]) >= 5
    assert len(radar_data["closing_anomalies"]) >= 1

    # WebSocket connection + ping/pong
    with client.websocket_connect("/ws/live") as ws:
        hello = ws.receive_json()
        assert hello["type"] == "connected"
        ws.send_text("ping")
        pong = ws.receive_json()
        assert pong["type"] == "pong"


def test_scheduler_registers_shanghai_jobs(isolated_db, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("ENABLE_SCHEDULER", "true")
    reload_settings()
    sched = start_scheduler()
    try:
        assert sched is not None
        assert str(sched.timezone) == "Asia/Shanghai"
        job_ids = {j.id for j in sched.get_jobs()}
        assert "auction_cancelable_915_920" in job_ids
        assert "auction_locked_920_925" in job_ids
        assert "auction_settle_926" in job_ids
        assert "closing_auction_1500" in job_ids
        assert "daily_archive_1530" in job_ids
        assert "forward_return_settle_1600" in job_ids
    finally:
        stop_scheduler()
