"""Phase A regression tests: P0 bug fixes, statistical rigor, mock isolation & LLM quota safety."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.collectors.manager import collector_manager
from app.collectors.stock_directory import compute_limit_prices, evaluate_limit_flags, is_new_stock_name
from app.db.models import DailyStockMetric, MarketSentimentSnapshot, StrategySignal
from app.engines.stats_engine import compute_strategy_stats_summary
from app.timezone import SHANGHAI_TZ, is_closing_auction_available, now_shanghai


def _metric(td: date, sym: str, close_p: float = 10.0, **kwargs) -> DailyStockMetric:
    now = now_shanghai()
    return DailyStockMetric(
        trade_date=td,
        symbol=sym,
        name=kwargs.pop("name", "测试股"),
        open=kwargs.pop("open", close_p),
        high=kwargs.pop("high", close_p),
        low=kwargs.pop("low", close_p),
        close=close_p,
        pre_close=kwargs.pop("pre_close", close_p),
        pct_chg=kwargs.pop("pct_chg", 0.0),
        volume=kwargs.pop("volume", 10000.0),
        amount=kwargs.pop("amount", 1e7),
        turnover_rate=kwargs.pop("turnover_rate", 4.0),
        vol_ratio=kwargs.pop("vol_ratio", 1.1),
        amplitude=kwargs.pop("amplitude", 2.0),
        adj_factor=1.0,
        hfq_open=close_p,
        hfq_high=close_p,
        hfq_low=close_p,
        hfq_close=close_p,
        is_limit_up=False,
        is_limit_down=False,
        is_broken_board=False,
        is_one_word_board=kwargs.pop("is_one_word_board", False),
        consecutive_boards=0,
        is_suspended=False,
        ret_t1_open=kwargs.pop("ret_t1_open", None),
        ret_t1_close=kwargs.pop("ret_t1_close", None),
        ret_t1_intraday=kwargs.pop("ret_t1_intraday", None),
        ret_t3_close=kwargs.pop("ret_t3_close", None),
        ret_t5_close=kwargs.pop("ret_t5_close", None),
        t1_open_untradeable=kwargs.pop("t1_open_untradeable", False),
        created_at=now,
        updated_at=now,
    )


def _sig(
    td: date,
    sym: str,
    direction: str = "bullish",
    entry_basis: str = "t_close",
    data_status: str = "Live",
) -> StrategySignal:
    return StrategySignal(
        trade_date=td,
        created_at=now_shanghai(),
        symbol=sym,
        name="测试股",
        strategy_profile="short_term",
        signal_source="ai_analysis",
        signal_direction=direction,
        overall_score=75.0 if direction == "bullish" else 30.0 if direction == "bearish" else 50.0,
        dimension_scores_json="{}",
        weights_snapshot_json="{}",
        entry_basis=entry_basis,
        status="settled_all",
        ai_summary="test",
        ai_result_json="{}",
        metrics_snapshot_json=json.dumps({"data_status": data_status}),
    )


def test_limit_prices_precision_for_etf_st_star_bj_and_ipo():
    # ETF 3-decimal precision (588710 is 20% STAR ETF)
    up, dn = compute_limit_prices("588710", 1.234, name="科创半导体设备ETF")
    assert up == pytest.approx(1.481, abs=1e-4)
    assert dn == pytest.approx(0.987, abs=1e-4)

    # ST 5% limit
    up_st, dn_st = compute_limit_prices("000001", 10.00, name="*ST测试")
    assert up_st == 10.50
    assert dn_st == 9.50

    # IPO first 5 days (N/C prefix) has no price limit
    assert is_new_stock_name("N科创芯") is True
    assert is_new_stock_name("C新股") is True
    assert compute_limit_prices("688999", 20.0, name="N科创芯") == (None, None)

    flags = evaluate_limit_flags("588710", 1.481, 1.481, 1.481, 1.481, 1.234, name="科创半导体设备ETF")
    assert flags["is_limit_up"] is True
    assert flags["is_one_word_board"] is True


def test_stats_direction_entry_basis_and_daily_equal_weight_nav(db_session):
    d1 = date(2026, 11, 2)
    d2 = date(2026, 11, 3)

    # Same day d1: 2 bullish signals each +5.0% -> equal-weight daily return MUST be avg(+4.88, +4.88) = +4.88%, NOT (1.0488)^2!
    db_session.add(_metric(d1, "600001", ret_t1_close=5.0))
    db_session.add(_metric(d1, "600002", ret_t1_close=5.0))
    db_session.add(_sig(d1, "600001", direction="bullish"))
    db_session.add(_sig(d1, "600002", direction="bullish"))

    # d2: 1 bearish signal where stock dropped -4.0% -> directional return = +4.0% (a win!)
    db_session.add(_metric(d2, "600003", ret_t1_close=-4.0))
    db_session.add(_sig(d2, "600003", direction="bearish"))

    # d2: 1 neutral signal -> excluded from directional win rate by default
    db_session.add(_metric(d2, "600004", ret_t1_close=-2.0))
    db_session.add(_sig(d2, "600004", direction="neutral"))
    db_session.commit()

    res = compute_strategy_stats_summary(db_session, return_horizon="t1_close", fee_rate=0.0012)
    kpi = res["kpi"]
    assert kpi["sample_count"] == 3  # neutral excluded
    assert kpi["excluded_neutral_count"] == 1
    assert kpi["trading_days"] == 2
    assert kpi["net_win_rate"] == pytest.approx(100.0)
    # Day 1 NAV = 1.0488; Day 2 NAV = 1.0488 * (1 + 0.0388) = 1.08949344 -> +8.95%
    expected_total = (1.0488 * 1.0388 - 1.0) * 100.0
    assert kpi["total_return_pct"] == pytest.approx(expected_total, abs=0.05)
    assert len(kpi["equity_curve"]) == 2
    assert kpi["equity_curve"][0]["signal_count"] == 2
    assert "by_direction" in res["breakdowns"]


def test_stats_t1_open_entry_basis_uses_intraday_and_relative_t3(db_session):
    d1 = date(2026, 11, 5)
    # T close = 100, T+1 open = 110 (+10%), T+1 close = 104.5 (intraday = -5%), T+3 close = 121 (+21% vs T close, +10% vs T+1 open)
    db_session.add(
        _metric(
            d1,
            "300750",
            ret_t1_open=10.0,
            ret_t1_close=4.5,
            ret_t1_intraday=-5.0,
            ret_t3_close=21.0,
            t1_open_untradeable=False,
        )
    )
    db_session.add(_sig(d1, "300750", direction="bullish", entry_basis="t1_open"))
    db_session.commit()

    r_t1 = compute_strategy_stats_summary(db_session, return_horizon="t1_close", fee_rate=0.0)
    assert r_t1["kpi"]["expectancy_pct"] == pytest.approx(-5.0, abs=1e-2)

    r_t3 = compute_strategy_stats_summary(db_session, return_horizon="t3_close", fee_rate=0.0)
    assert r_t3["kpi"]["expectancy_pct"] == pytest.approx(10.0, abs=1e-2)


def test_mock_db_rows_not_washed_into_cached(db_session, monkeypatch):
    # Insert a Mock sentiment snapshot into DB
    today = date(2026, 12, 30)
    db_session.add(
        MarketSentimentSnapshot(
            trade_date=today,
            snapshot_bucket="10:00",
            snapshot_time=now_shanghai(),
            up_count=2000,
            down_count=2000,
            flat_count=100,
            limit_up_count=40,
            limit_down_count=5,
            broken_board_count=8,
            broken_board_rate=16.7,
            max_consecutive_boards=4,
            prev_limit_up_premium=1.2,
            total_market_amount=9e11,
            vol_change_ratio=1.0,
            sentiment_score=55.0,
            sentiment_cycle="修复",
            data_source="mock",
        )
    )
    db_session.commit()

    # In auto mode when live providers fail, DB mock row MUST NOT be returned as "Cached"
    monkeypatch.setenv("DATA_MODE", "auto")
    from app.config import get_settings

    get_settings.cache_clear()
    collector_manager.cache.clear()
    with patch.object(collector_manager.akshare, "fetch_market_breadth", side_effect=RuntimeError("blocked")):
        with patch.object(collector_manager.tdx, "fetch_market_breadth", side_effect=NotImplementedError()):
            _data, status = collector_manager.get_market_breadth(db=db_session, force_live=False)
            assert status == "Mock"
    get_settings.cache_clear()


def test_closing_auction_time_gate():
    td = date(2026, 12, 30)
    morning_dt = datetime(2026, 12, 30, 9, 35, 0, tzinfo=SHANGHAI_TZ)
    closing_dt = datetime(2026, 12, 30, 14, 58, 0, tzinfo=SHANGHAI_TZ)
    assert is_closing_auction_available(td, dt=morning_dt) is False
    assert is_closing_auction_available(td, dt=closing_dt) is True
    assert is_closing_auction_available(td - timedelta(days=1), dt=morning_dt) is True


def test_zero_llm_cost_latest_signal_and_etf_precision(client: TestClient):
    with patch("app.ai.analyzer.chat_json_with_retry") as mock_llm:
        resp = client.get("/api/ai/signals/latest?symbol=588710&strategy_profile=short_term")
        assert resp.status_code == 200
        body = resp.json()
        assert body["stock"]["symbol"] == "588710"
        assert body["stock"]["price_precision"] == 3
        assert body["analysis_mode"] == "rule_fallback"
        # Must NEVER call LLM when switching symbols via /signals/latest
        mock_llm.assert_not_called()


def test_settings_import_uses_infer_market_for_sh_etf(client: TestClient):
    resp = client.post(
        "/api/settings/import",
        json={
            "watchlist": [{"symbol": "588710", "name": "科创半导体设备ETF", "group_tag": "ETF"}],
            "replace_watchlist": False,
        },
    )
    assert resp.status_code == 200
    wl = client.get("/api/watchlist").json()
    etf = next(x for x in wl["items"] if x["symbol"] == "588710")
    assert etf["market"] == "SH"
