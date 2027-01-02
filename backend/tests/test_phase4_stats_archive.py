"""Phase 4 tests: archive idempotency, suspended-skipping adjusted returns, untradeable filter, risk stats & BOM CSV."""

from __future__ import annotations

import json
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.db.models import DailyStockMetric, StrategySignal
from app.engines.archive_engine import backfill_forward_returns, run_daily_close_archive
from app.engines.stats_engine import compute_strategy_stats_summary
from app.timezone import now_shanghai


def _make_metric(
    td: date,
    symbol: str,
    open_p: float,
    high_p: float,
    low_p: float,
    close_p: float,
    pre_close: float,
    adj_factor: float = 1.0,
    volume: float = 100000.0,
    is_suspended: bool = False,
    is_one_word_board: bool = False,
    gap_pct: float | None = None,
    turnover_rate: float = 4.5,
    vol_ratio: float = 1.2,
    sentiment_cycle: str = "主升",
) -> DailyStockMetric:
    now = now_shanghai()
    return DailyStockMetric(
        trade_date=td,
        symbol=symbol,
        name="测试标的",
        open=open_p,
        high=high_p,
        low=low_p,
        close=close_p,
        pre_close=pre_close,
        pct_chg=round((close_p / pre_close - 1) * 100, 2) if pre_close else 0.0,
        volume=volume,
        amount=volume * 100 * close_p,
        turnover_rate=turnover_rate,
        vol_ratio=vol_ratio,
        amplitude=round((high_p - low_p) / pre_close * 100, 2) if pre_close else 0.0,
        adj_factor=adj_factor,
        hfq_open=round(open_p * adj_factor, 4),
        hfq_high=round(high_p * adj_factor, 4),
        hfq_low=round(low_p * adj_factor, 4),
        hfq_close=round(close_p * adj_factor, 4),
        is_limit_up=is_one_word_board,
        is_limit_down=False,
        is_broken_board=False,
        is_one_word_board=is_one_word_board,
        consecutive_boards=1 if is_one_word_board else 0,
        is_suspended=is_suspended,
        gap_pct=gap_pct,
        auction_source="mock" if gap_pct is not None else None,
        sentiment_cycle=sentiment_cycle,
        market_sentiment_score=68.0,
        created_at=now,
        updated_at=now,
    )


def _make_signal(
    td: date,
    symbol: str,
    strategy_profile: str = "short_term",
    overall_score: float = 75.0,
) -> StrategySignal:
    now = now_shanghai()
    return StrategySignal(
        trade_date=td,
        created_at=now,
        symbol=symbol,
        name="测试标的",
        strategy_profile=strategy_profile,
        signal_source="ai_analysis",
        signal_direction="bullish",
        overall_score=overall_score,
        dimension_scores_json=json.dumps({"news": 70, "sentiment": 75, "capital": 72, "technical": 78}),
        weights_snapshot_json=json.dumps({"news": 30, "sentiment": 35, "capital": 25, "technical": 10}),
        entry_basis="t_close",
        status="pending",
        ai_summary="测试信号",
        ai_result_json="{}",
        metrics_snapshot_json="{}",
    )


def test_forward_returns_skip_suspended_and_use_adjusted_prices(db_session):
    sym = "600519"
    d0 = date(2026, 11, 2)
    # Day 0: close 20.0 (hfq 20.0)
    db_session.add(_make_metric(d0, sym, 19.5, 20.2, 19.4, 20.0, 19.6, adj_factor=1.0))
    # Day 1: SUSPENDED (must be skipped when finding T+1!)
    db_session.add(
        _make_metric(d0 + timedelta(days=1), sym, 20.0, 20.0, 20.0, 20.0, 20.0, adj_factor=1.0, volume=0.0, is_suspended=True)
    )
    # Day 2 (true T+1): 2-for-1 split -> raw open 10.5, high 11.5, low 10.0, close 11.0, adj=2.0
    # hfq: open=21.0 (+5%), high=23.0 (+15%), low=20.0 (0%), close=22.0 (+10%), intraday=(22/21-1)=+4.7619%
    db_session.add(_make_metric(d0 + timedelta(days=2), sym, 10.5, 11.5, 10.0, 11.0, 10.0, adj_factor=2.0))
    # Day 3 (true T+2): hfq high=24.0 (+20%), low=19.0 (-5%), close=21.0
    db_session.add(_make_metric(d0 + timedelta(days=3), sym, 11.0, 12.0, 9.5, 10.5, 11.0, adj_factor=2.0))
    # Day 4 (true T+3): hfq close=23.0 (+15%)
    db_session.add(_make_metric(d0 + timedelta(days=4), sym, 10.6, 11.6, 10.4, 11.5, 10.5, adj_factor=2.0))
    # Day 5 (true T+4): hfq close=23.4
    db_session.add(_make_metric(d0 + timedelta(days=5), sym, 11.5, 11.8, 11.4, 11.7, 11.5, adj_factor=2.0))
    # Day 6 (true T+5): hfq close=25.0 (+25%)
    db_session.add(_make_metric(d0 + timedelta(days=6), sym, 11.7, 12.6, 11.6, 12.5, 11.7, adj_factor=2.0))

    sig = _make_signal(d0, sym)
    db_session.add(sig)
    db_session.commit()

    res = backfill_forward_returns(db_session, symbols=[sym])
    assert res["metrics_updated"] >= 1
    assert res["signals_updated"] == 1

    m0 = db_session.scalar(
        select(DailyStockMetric).where(DailyStockMetric.trade_date == d0, DailyStockMetric.symbol == sym)
    )
    assert m0 is not None
    assert m0.ret_t1_open == pytest.approx(5.0, abs=1e-3)
    assert m0.ret_t1_close == pytest.approx(10.0, abs=1e-3)
    assert m0.ret_t1_intraday == pytest.approx((22.0 / 21.0 - 1.0) * 100.0, abs=1e-3)
    assert m0.ret_t1_high == pytest.approx(15.0, abs=1e-3)
    assert m0.ret_t1_low == pytest.approx(0.0, abs=1e-3)
    assert m0.ret_t3_close == pytest.approx(15.0, abs=1e-3)
    assert m0.max_gain_3d == pytest.approx(20.0, abs=1e-3)
    assert m0.max_dd_3d == pytest.approx(-5.0, abs=1e-3)
    assert m0.ret_t5_close == pytest.approx(25.0, abs=1e-3)
    assert m0.t1_open_untradeable is False

    db_session.refresh(sig)
    assert sig.status == "settled_all"


def test_exclude_untradeable_switch_affects_win_rate(db_session):
    base_d = date(2026, 10, 12)
    # 4 signals: 2 normal wins (+3%, +2%), 1 normal loss (-2%), 1 untradeable one-word board (+10%)
    cases = [
        (0, "000001", 3.0, False, False),
        (1, "000002", 2.0, False, False),
        (2, "000003", -2.0, False, False),
        (3, "000004", 10.0, True, True),  # one-word limit up -> untradeable!
    ]
    for offset, sym, ret_t1, one_word, t1_untr in cases:
        td = base_d + timedelta(days=offset)
        m = _make_metric(td, sym, 10.0, 10.5, 9.8, 10.2, 10.0, is_one_word_board=one_word, gap_pct=2.5)
        m.ret_t1_close = ret_t1
        m.t1_open_untradeable = t1_untr
        db_session.add(m)
        db_session.add(_make_signal(td, sym))
    db_session.commit()

    # Including untradeable: 3 / 4 = 75.0%
    inc = compute_strategy_stats_summary(db_session, return_horizon="t1_close", fee_rate=0.0012, exclude_untradeable=False)
    assert inc["kpi"]["sample_count"] == 4
    assert inc["kpi"]["net_win_rate"] == pytest.approx(75.0)
    assert inc["kpi"]["excluded_untradeable_count"] == 0

    # Excluding untradeable: 2 / 3 = 66.67%
    exc = compute_strategy_stats_summary(db_session, return_horizon="t1_close", fee_rate=0.0012, exclude_untradeable=True)
    assert exc["kpi"]["sample_count"] == 3
    assert exc["kpi"]["net_win_rate"] == pytest.approx(66.67, abs=0.02)
    assert exc["kpi"]["excluded_untradeable_count"] == 1


def test_exact_friction_expectancy_pl_ratio_pf_drawdown_and_losing_streak(db_session):
    base_d = date(2026, 9, 1)
    # Gross returns: [+5.0, +0.08, -2.0, -3.0, -1.0], fee_rate = 0.0012 (0.12%)
    # Net returns:   [+4.88, -0.04, -2.12, -3.12, -1.12]
    gross_seq = [5.0, 0.08, -2.0, -3.0, -1.0]
    for idx, g_ret in enumerate(gross_seq):
        td = base_d + timedelta(days=idx)
        sym = f"60010{idx}"
        m = _make_metric(td, sym, 10.0, 10.5, 9.8, 10.0, 10.0, gap_pct=1.2 if idx % 2 == 0 else -0.8)
        m.ret_t1_close = g_ret
        m.t1_open_untradeable = False
        db_session.add(m)
        db_session.add(_make_signal(td, sym, strategy_profile="short_term" if idx < 3 else "swing_trend"))
    db_session.commit()

    res = compute_strategy_stats_summary(db_session, return_horizon="t1_close", fee_rate=0.0012, exclude_untradeable=True)
    kpi = res["kpi"]

    assert kpi["sample_count"] == 5
    assert kpi["low_sample_warning"] is True
    # Gross wins: +5.0 & +0.08 -> 40%
    assert kpi["gross_win_rate"] == pytest.approx(40.0)
    # Net wins: only +4.88 (> 0); +0.08 - 0.12 = -0.04 flipped to loss -> 20%
    assert kpi["net_win_rate"] == pytest.approx(20.0)
    assert kpi["avg_win_pct"] == pytest.approx(4.88, abs=1e-3)
    assert kpi["avg_loss_pct"] == pytest.approx(-1.6, abs=1e-3)
    assert kpi["profit_loss_ratio"] == pytest.approx(4.88 / 1.6, abs=1e-3)
    assert kpi["profit_factor"] == pytest.approx(4.88 / 6.4, abs=1e-3)
    assert kpi["expectancy_pct"] == pytest.approx((4.88 - 6.4) / 5.0, abs=1e-3)
    assert kpi["max_losing_streak"] == 4

    # Verify exact compounded max drawdown from peak NAV 1.0488 down to final trough
    peak = 1.0488
    trough = peak * (1 - 0.0004) * (1 - 0.0212) * (1 - 0.0312) * (1 - 0.0112)
    expected_dd = abs((trough / peak - 1.0) * 100.0)
    assert kpi["max_drawdown_pct"] == pytest.approx(expected_dd, abs=0.03)
    assert len(kpi["equity_curve"]) == 5

    # Verify multi-dimensional breakdowns populated
    assert len(res["breakdowns"]["by_strategy"]) == 2
    assert len(res["breakdowns"]["by_gap_bucket"]) >= 2


def test_daily_archive_idempotent_and_preserves_null_auction(db_session):
    td = date(2026, 12, 29)
    r1 = run_daily_close_archive(db_session, trade_date=td, extra_symbols=["600519", "300750"])
    r2 = run_daily_close_archive(db_session, trade_date=td, extra_symbols=["600519", "300750"])
    assert r1["archived_count"] == 2
    assert r2["archived_count"] == 2

    total_rows = db_session.scalar(select(func.count()).select_from(DailyStockMetric))
    assert total_rows == 2

    # No AuctionSnapshot existed -> auction fields MUST stay NULL (never 0)
    rows = db_session.scalars(select(DailyStockMetric)).all()
    for row in rows:
        assert row.gap_pct is None
        assert row.auction_volume is None
        assert row.auction_amount is None
        assert row.auction_source is None


def test_stats_backfill_query_and_bom_csv_endpoints(client: TestClient):
    bf = client.post(
        "/api/stats/backfill",
        json={"symbols": ["300750", "600519"], "days": 35, "generate_rule_signals": True},
    )
    assert bf.status_code == 200
    bf_data = bf.json()
    assert bf_data["bars_upserted"] >= 60
    assert bf_data["metrics_updated"] >= 50

    summary = client.get("/api/stats/summary?return_horizon=t1_close&fee_rate=0.0012&exclude_untradeable=true")
    assert summary.status_code == 200
    s_data = summary.json()
    assert "kpi" in s_data and "breakdowns" in s_data
    assert "by_strategy" in s_data["breakdowns"]
    assert "by_turnover_bucket" in s_data["breakdowns"]
    assert "by_vol_ratio_bucket" in s_data["breakdowns"]

    q = client.post("/api/stats/query", json={"symbol": "300750", "page": 1, "page_size": 10})
    assert q.status_code == 200
    assert q.json()["total"] >= 30
    assert len(q.json()["items"]) == 10

    csv_resp = client.post("/api/stats/export/csv", json={"symbol": "300750"})
    assert csv_resp.status_code == 200
    # Must start with UTF-8 BOM for Excel/WPS Chinese compatibility
    assert csv_resp.content.startswith(b"\xef\xbb\xbf")
    text = csv_resp.content.decode("utf-8-sig")
    assert "交易日期,股票代码,股票名称" in text
    assert "300750" in text
