"""Phase B tests: intraday minute, minute K-lines, adjust modes, 5-level order book, batch quotes, market depth & built-in TDX TCP decoders."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.collectors.tdx_direct_adapter import (
    apply_xdxr_adjustment,
    decode_tdx_varint,
    tdx_market_id,
)
from app.collectors.tencent_adapter import (
    parse_tencent_min_kline_payload,
    parse_tencent_minute_payload,
    parse_tencent_quote_text,
)


def test_tencent_5level_book_ticks_minute_and_mkline_parsers():
    # Tencent quote with 5 bids, 5 asks, and recent ticks in field[29]
    fields = ["0"] * 52
    fields[1] = "科创半导体设备ETF"
    fields[2] = "588710"
    fields[3] = "1.235"
    fields[4] = "1.200"
    fields[5] = "1.210"
    fields[7] = "85000"  # outer
    fields[8] = "62000"  # inner
    for i in range(5):
        fields[9 + i * 2] = f"{1.235 - i * 0.001:.3f}"
        fields[10 + i * 2] = str(500 + i * 100)
        fields[19 + i * 2] = f"{1.236 + i * 0.001:.3f}"
        fields[20 + i * 2] = str(400 + i * 100)
    fields[29] = "14:58:10/1.235/200/B/24700/1|14:58:25/1.234/150/S/18510/2"
    fields[30] = "20261230150000"
    fields[31] = "0.035"
    fields[32] = "2.92"
    fields[33] = "1.248"
    fields[34] = "1.205"
    fields[36] = "147000"
    fields[37] = "18154"
    fields[38] = "4.25"
    fields[43] = "3.58"
    fields[49] = "1.42"
    text = f'v_sh588710="{"~".join(fields)}";'
    parsed = parse_tencent_quote_text(text)
    q = parsed["sh588710"]
    assert q["name"] == "科创半导体设备ETF"
    assert len(q["bids"]) == 5 and len(q["asks"]) == 5
    assert q["bids"][0]["price"] == 1.235
    assert q["asks"][4]["price"] == 1.240
    assert q["outer_vol"] == 85000.0
    assert q["inner_vol"] == 62000.0
    assert len(q["ticks"]) == 2
    assert q["ticks"][0]["side"] == "B"

    # Tencent intraday minute payload
    min_payload = {
        "data": {
            "sh588710": {
                "data": {
                    "date": "20261230",
                    "data": [
                        "0930 1.210 1000 121000",
                        "0931 1.220 2500 304000",
                        "0932 1.235 4500 551000",
                    ],
                },
                "qt": {"sh588710": fields},
            }
        }
    }
    m_res = parse_tencent_minute_payload(min_payload, symbol="588710", tc_code="sh588710", precision=3)
    assert m_res["pre_close"] == 1.200
    assert len(m_res["points"]) == 3
    assert m_res["points"][0]["time"] == "09:30"
    assert m_res["points"][2]["price"] == 1.235
    assert m_res["points"][2]["volume"] == 2000.0

    # Tencent minute K-line payload
    mk_payload = {
        "data": {
            "sh588710": {
                "m15": [
                    ["202612300945", "1.210", "1.222", "1.228", "1.208", "18000"],
                    ["202612301000", "1.222", "1.235", "1.240", "1.218", "22000"],
                ],
                "qt": {"sh588710": fields},
            }
        }
    }
    mk_bars, resolved = parse_tencent_min_kline_payload(mk_payload, symbol="588710", period="15m")
    assert len(mk_bars) == 2
    assert mk_bars[0]["trade_date"] == "2026-12-30 09:45"
    assert resolved and resolved["name"] == "科创半导体设备ETF"


def test_tdx_direct_varint_and_xdxr_adjustment():
    # Positive single-byte varint: 42 (0x2a)
    val, pos = decode_tdx_varint(bytes([42]), 0)
    assert val == 42 and pos == 1
    # Negative single-byte varint: sign bit 0x40 + 10 -> -10
    val_neg, pos2 = decode_tdx_varint(bytes([0x40 | 10]), 0)
    assert val_neg == -10 and pos2 == 1
    assert tdx_market_id("588710") == 1
    assert tdx_market_id("300750") == 0

    # XDXR 2-for-1 split adjustment (10送10 -> songzhuangu=10)
    raw_bars = [
        {"trade_date": "2026-11-01", "open": 20.0, "high": 20.5, "low": 19.5, "close": 20.0, "pre_close": 19.8},
        {"trade_date": "2026-11-02", "open": 10.0, "high": 10.5, "low": 9.8, "close": 10.2, "pre_close": 10.0},
    ]
    xdxr = [{"trade_date": "2026-11-02", "fenhong": 0.0, "songzhuangu": 10.0, "peigu": 0.0, "peigujia": 0.0}]
    qfq = apply_xdxr_adjustment(raw_bars, xdxr, adjust="qfq", precision=2)
    assert qfq[0]["close"] == pytest.approx(10.0, abs=0.02)
    assert qfq[1]["close"] == pytest.approx(10.2, abs=0.02)
    assert qfq[1]["hfq_close"] == pytest.approx(20.4, abs=0.02)


def test_phase_b_market_api_endpoints_all_return_valid_payloads(client: TestClient):
    # 1. Intraday minute chart for ETF 588710
    r_min = client.get("/api/market/minute/588710")
    assert r_min.status_code == 200
    d_min = r_min.json()
    assert d_min["stock"]["symbol"] == "588710"
    assert d_min["stock"]["price_precision"] == 3
    assert len(d_min["points"]) >= 120
    assert "avg_price" in d_min["points"][0]

    # 2. 5-level order book & trade ticks
    r_book = client.get("/api/market/orderbook/300750")
    assert r_book.status_code == 200
    d_book = r_book.json()
    assert len(d_book["book"]["bids"]) == 5
    assert len(d_book["book"]["asks"]) == 5
    assert len(d_book["book"]["ticks"]) >= 10

    # 3. Minute K-line (15m) & adjust modes
    for period in ("5m", "15m", "30m", "60m", "daily"):
        r_kl = client.get(f"/api/market/kline/588710?period={period}&adjust=qfq&count=60")
        assert r_kl.status_code == 200
        body = r_kl.json()
        assert body["period"] == period
        assert body["adjust"] == "qfq"
        assert len(body["bars"]) >= 20

    # 4. Batch realtime quotes for watchlist
    r_batch = client.post("/api/market/quotes/batch", json={"symbols": ["588710", "300750", "600519"]})
    assert r_batch.status_code == 200
    items = r_batch.json()["items"]
    assert len(items) == 3
    assert {x["symbol"] for x in items} == {"588710", "300750", "600519"}

    # 5. Market depth (sectors, ladder, broken, limit-down)
    r_depth = client.get("/api/market/depth")
    assert r_depth.status_code == 200
    depth = r_depth.json()
    assert len(depth["industries"]) >= 5
    assert len(depth["concepts"]) >= 5
    assert len(depth["limit_up_ladder"]) >= 3
    assert "broken_pool" in depth and "limit_down_pool" in depth
