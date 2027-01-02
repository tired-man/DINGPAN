"""Phase 5 regression & feature tests:
- Cold-start lazy import verification (zero heavy libs on boot)
- ETF (588710) market inference, 20% limit, 3-decimal precision & name lookup
- Tencent/Sina quote + fqkline parser accuracy
- Off-hours cold-cache one-shot live fetch (no false Mock when live succeeds)
- Tongdaxin (TDX) local .day binary + .tnf parser & .blk watchlist import
- TDX diagnostics in /api/health & /api/settings + secret stripping
"""

from __future__ import annotations

import json
import struct
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.collectors.manager import DataCollectorManager
from app.collectors.stock_directory import (
    asset_type_for_symbol,
    infer_market,
    is_etf_symbol,
    is_valid_cn_security_code,
    limit_pct_for_symbol,
    price_precision_for_symbol,
)
from app.collectors.tdx_adapter import TdxAdapter, parse_tdx_day_bytes
from app.collectors.tencent_adapter import (
    parse_sina_quote_text,
    parse_tencent_kline_payload,
    parse_tencent_quote_text,
)
from app.config import reload_settings


def test_cold_start_import_has_no_heavy_modules():
    """Importing app.main MUST NOT eagerly load akshare, pandas, numpy, openai, openpyxl, or apscheduler."""
    backend_dir = Path(__file__).resolve().parent.parent
    code = (
        "import json, sys; import app.main; "
        "heavy=['akshare','pandas','numpy','openai','openpyxl','apscheduler','requests']; "
        "print(json.dumps([m for m in heavy if m in sys.modules]))"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(backend_dir),
        capture_output=True,
        text=True,
        check=True,
    )
    loaded = json.loads(proc.stdout.strip().splitlines()[-1])
    assert loaded == [], f"Heavy modules eagerly loaded at startup: {loaded}"


def test_etf_588710_classification_and_api(client: TestClient):
    assert infer_market("588710") == "SH"
    assert infer_market("510300") == "SH"
    assert infer_market("159915") == "SZ"
    assert infer_market("920001") == "BJ"
    assert infer_market("835185") == "BJ"

    assert is_etf_symbol("588710") is True
    assert is_etf_symbol("300750") is False
    assert asset_type_for_symbol("588710") == "etf"
    assert price_precision_for_symbol("588710") == 3
    assert price_precision_for_symbol("300750") == 2
    assert limit_pct_for_symbol("588710") == 20.0
    assert limit_pct_for_symbol("510300") == 10.0
    assert is_valid_cn_security_code("588710") is True

    resp = client.get("/api/market/kline/588710?period=daily&count=40")
    assert resp.status_code == 200
    data = resp.json()
    assert data["stock"]["symbol"] == "588710"
    assert data["stock"]["name"] == "科创半导体设备ETF"
    assert data["stock"]["market"] == "SH"
    assert data["stock"]["asset_type"] == "etf"
    assert data["stock"]["price_precision"] == 3
    assert len(data["bars"]) == 40
    # ETF mock anchor is around 1.120 (not 8-95 RMB)
    assert 0.3 <= data["latest"]["close"] <= 5.0


def test_tencent_and_sina_parsers():
    # Minimal 50-field Tencent qt string for sh588710
    fields = [""] * 52
    fields[0] = "1"
    fields[1] = "科创半导"
    fields[2] = "588710"
    fields[3] = "1.148"
    fields[4] = "1.120"
    fields[5] = "1.125"
    fields[6] = "520000"
    fields[9] = "1.147"
    fields[10] = "1800"
    fields[19] = "1.148"
    fields[20] = "2100"
    fields[30] = "20261230150000"
    fields[31] = "0.028"
    fields[32] = "2.50"
    fields[33] = "1.156"
    fields[34] = "1.119"
    fields[36] = "520000"
    fields[37] = "59320"  # 59,320 万元 = 5.932e8 元
    fields[38] = "4.85"
    fields[43] = "3.30"
    fields[49] = "1.42"
    raw_qt = f'v_sh588710="{"~".join(fields)}";'
    parsed = parse_tencent_quote_text(raw_qt)
    assert "sh588710" in parsed
    q = parsed["sh588710"]
    assert q["name"] == "科创半导"
    assert q["market"] == "SH"
    assert q["price"] == 1.148
    assert q["amount"] == 593200000.0
    assert q["pct_chg"] == 2.5

    # Sina HQ fallback format
    sina_fields = [
        "科创半导体ETF", "1.125", "1.120", "1.148", "1.156", "1.119",
        "1.147", "1.148", "52000000", "593200000",
        "180000", "1.147", "0", "0", "0", "0", "0", "0", "0", "0",
        "210000", "1.148", "0", "0", "0", "0", "0", "0", "0", "0",
        "2026-12-30", "15:00:00", "00",
    ]
    raw_sina = f'var hq_str_sh588710="{",".join(sina_fields)}";'
    s_parsed = parse_sina_quote_text(raw_sina)
    assert s_parsed["sh588710"]["name"] == "科创半导体ETF"
    assert s_parsed["sh588710"]["price"] == 1.148
    assert s_parsed["sh588710"]["volume"] == 520000.0

    # Tencent fqkline JSON: note Tencent column order is [date, OPEN, CLOSE, HIGH, LOW, VOLUME]
    payload = {
        "code": 0,
        "data": {
            "sh588710": {
                "day": [
                    ["2026-12-29", "1.100", "1.120", "1.132", "1.095", "410000"],
                    ["2026-12-30", "1.125", "1.148", "1.156", "1.119", "520000"],
                ],
                "qt": {"sh588710": fields},
            }
        },
    }
    bars, resolved = parse_tencent_kline_payload(payload, symbol="588710", period="daily")
    assert resolved is not None and resolved["name"] == "科创半导"
    assert len(bars) == 2
    assert bars[1]["open"] == 1.125
    assert bars[1]["close"] == 1.148
    assert bars[1]["high"] == 1.156
    assert bars[1]["low"] == 1.119
    assert bars[1]["high"] >= max(bars[1]["open"], bars[1]["close"]) >= bars[1]["low"]
    assert bars[1]["amount"] == 593200000.0


def test_off_hours_cold_cache_fetches_live_once(monkeypatch: pytest.MonkeyPatch):
    """Outside trading hours in DATA_MODE=auto, cold cache MUST try live once instead of immediately Mocking."""
    monkeypatch.setenv("DATA_MODE", "auto")
    monkeypatch.setenv("DATA_PROVIDER", "auto")
    reload_settings()

    import app.collectors.manager as mgr_mod

    monkeypatch.setattr(mgr_mod, "is_active_market_window", lambda: False)
    mgr = DataCollectorManager()
    call_count = {"n": 0}

    def _fake_tencent_kline(sym: str, period: str = "daily", count: int = 120):
        call_count["n"] += 1
        return [
            {
                "trade_date": "2026-12-30",
                "symbol": sym,
                "name": "科创半导体设备ETF",
                "open": 1.125,
                "high": 1.156,
                "low": 1.119,
                "close": 1.148,
                "pre_close": 1.120,
                "pct_chg": 2.5,
                "volume": 520000.0,
                "amount": 593200000.0,
                "turnover_rate": 4.85,
                "amplitude": 3.3,
                "adj_factor": 1.0,
                "hfq_open": 1.125,
                "hfq_high": 1.156,
                "hfq_low": 1.119,
                "hfq_close": 1.148,
                "is_limit_up": False,
                "is_limit_down": False,
                "is_broken_board": False,
                "is_one_word_board": False,
                "is_suspended": False,
            }
        ]

    monkeypatch.setattr(mgr.tencent, "fetch_kline", _fake_tencent_kline)

    # First call (cold cache) -> hits Tencent live once
    bars1, status1 = mgr.get_kline("588710", period="daily", count=60)
    assert status1 == "Live"
    assert call_count["n"] == 1
    assert bars1[0]["close"] == 1.148

    # Second call -> serves long-TTL cache without polling upstream again
    bars2, status2 = mgr.get_kline("588710", period="daily", count=60)
    assert status2 == "Cached"
    assert call_count["n"] == 1
    assert bars2[0]["close"] == 1.148


def test_tdx_binary_day_and_tnf_reader(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Verify pure-Python Tongdaxin .day binary parser (both ETF /1000 & stock /100) and .tnf name table."""
    sh_lday = tmp_path / "vipdoc" / "sh" / "lday"
    sz_lday = tmp_path / "vipdoc" / "sz" / "lday"
    hq_cache = tmp_path / "T0002" / "hq_cache"
    sh_lday.mkdir(parents=True)
    sz_lday.mkdir(parents=True)
    hq_cache.mkdir(parents=True)

    # Write synthetic sh588710.day (ETF scaled * 1000)
    rec_struct = struct.Struct("<IIIIIfII")
    etf_raw = b"".join(
        [
            rec_struct.pack(20261228, 1080, 1110, 1075, 1100, 380000000.0, 34500000, 0),
            rec_struct.pack(20261229, 1102, 1132, 1095, 1120, 460000000.0, 41000000, 0),
            rec_struct.pack(20261230, 1125, 1156, 1119, 1148, 593200000.0, 52000000, 0),
        ]
    )
    (sh_lday / "sh588710.day").write_bytes(etf_raw)

    # Write synthetic sz300750.day (stock scaled * 100)
    stk_raw = rec_struct.pack(20261230, 26500, 27200, 26350, 27050, 4200000000.0, 15600000, 0)
    (sz_lday / "sz300750.day").write_bytes(stk_raw)

    # Write synthetic shm.tnf (50-byte header + 314-byte record for 588710)
    tnf_rec = bytearray(314)
    tnf_rec[0:6] = b"588710"
    gbk_name = "科创半导ETF".encode("gbk")
    tnf_rec[23 : 23 + len(gbk_name)] = gbk_name
    (hq_cache / "shm.tnf").write_bytes(b"\x00" * 50 + bytes(tnf_rec))

    monkeypatch.setenv("TDX_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TDX_GATEWAY_URL", "")
    reload_settings()

    adapter = TdxAdapter()
    assert adapter.is_available is True

    info = adapter.resolve_stock_info("588710")
    assert info is not None
    assert info["name"] == "科创半导ETF"
    assert info["market"] == "SH"

    etf_bars = adapter.fetch_kline("588710", period="daily", count=10)
    assert len(etf_bars) == 3
    assert etf_bars[-1]["trade_date"] == "2026-12-30"
    assert etf_bars[-1]["close"] == 1.148
    assert etf_bars[-1]["volume"] == 520000.0  # shares -> hands
    assert etf_bars[-1]["pct_chg"] == 2.5

    weekly_bars = adapter.fetch_kline("588710", period="weekly", count=10)
    assert len(weekly_bars) == 1
    assert weekly_bars[0]["open"] == 1.08
    assert weekly_bars[0]["high"] == 1.156
    assert weekly_bars[0]["close"] == 1.148

    stk_bars = parse_tdx_day_bytes(stk_raw, symbol="300750", stock_name="宁德时代")
    assert stk_bars[0]["close"] == 270.5


def test_tdx_blk_watchlist_import_and_diagnostics(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    blk_content = "\n".join(["1588710", "0300750", "2835185", "1#600519"])
    resp = client.post(
        "/api/watchlist/import/parse",
        files={"file": ("zxg.blk", blk_content.encode("gbk"), "application/octet-stream")},
    )
    assert resp.status_code == 200
    data = resp.json()
    symbols = {item["symbol"]: item for item in data["to_add"]}
    assert "588710" in symbols
    assert symbols["588710"]["market"] == "SH"
    assert symbols["588710"]["name"] == "科创半导体设备ETF"
    assert "300750" in symbols
    assert "835185" in symbols
    assert "600519" in symbols

    # Health & settings expose TDX mode cleanly without leaking token
    monkeypatch.setenv("TDX_GATEWAY_URL", "http://127.0.0.1:8765")
    monkeypatch.setenv("TDX_GATEWAY_TOKEN", "super-secret-tdx-token")
    reload_settings()

    h = client.get("/api/health").json()
    assert h["data_source"]["tdx_mode"] == "gateway"
    assert h["data_source"]["tdx_configured"] is True

    exp = client.get("/api/settings/export").json()
    assert "super-secret-tdx-token" not in json.dumps(exp)
