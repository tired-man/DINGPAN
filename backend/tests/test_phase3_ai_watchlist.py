"""Phase 3 tests: multi-strategy AI engine, signal logging, watchlist import/diff/vision/export."""

from __future__ import annotations

import io
import json
from pathlib import Path

import openpyxl
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.ai.news_processor import process_news_batch
from app.ai.vision_importer import cross_check_extracted_candidates
from app.db.models import StrategySignal, Watchlist


def test_strategy_presets_and_multidimensional_analysis_fallback(client: TestClient, db_session):
    strats = client.get("/api/ai/strategies").json()
    by_key = {p["key"]: p for p in strats["presets"]}
    assert by_key["short_term"]["weights"] == {"news": 30.0, "sentiment": 35.0, "capital": 25.0, "technical": 10.0}
    assert by_key["swing_trend"]["weights"] == {"news": 20.0, "sentiment": 15.0, "capital": 30.0, "technical": 35.0}
    assert by_key["event_driven"]["weights"] == {"news": 45.0, "sentiment": 10.0, "capital": 25.0, "technical": 20.0}
    assert "custom" in by_key

    # Trigger analysis under short_term and swing_trend (without LLM_API_KEY -> rule fallback)
    res_st = client.post(
        "/api/ai/analyze",
        json={"symbol": "300750", "strategy_profile": "short_term"},
    )
    assert res_st.status_code == 200
    d1 = res_st.json()
    assert d1["analysis_mode"] == "rule_fallback"
    assert d1["signal_id"] is not None
    assert 0 <= d1["overall_score"] <= 100
    probs = (
        d1["trend_scenarios"]["bullish"]["probability"]
        + d1["trend_scenarios"]["neutral"]["probability"]
        + d1["trend_scenarios"]["bearish"]["probability"]
    )
    assert probs == 100
    assert "宁德时代" in d1["reasoning"]
    assert "MA20" in d1["reasoning"]

    # Custom weights override
    res_cust = client.post(
        "/api/ai/analyze",
        json={
            "symbol": "300750",
            "strategy_profile": "custom",
            "custom_weights": {"news": 10, "sentiment": 10, "capital": 40, "technical": 40},
        },
    )
    assert res_cust.status_code == 200
    assert res_cust.json()["weights_used"]["technical"] == 40.0

    # Verify persisted strategy_signals rows with frozen snapshots
    signals = db_session.scalars(select(StrategySignal)).all()
    assert len(signals) == 2
    assert json.loads(signals[0].weights_snapshot_json)["sentiment"] == 35.0
    assert "close" in json.loads(signals[0].metrics_snapshot_json)

    # Query via API
    sig_list = client.get("/api/ai/signals?symbol=300750").json()
    assert len(sig_list["items"]) == 2


def test_news_batch_processor_rule_tagging():
    raw = [
        {
            "source": "cls",
            "title": "工信部加快推进国产算力芯片建设，中芯国际获重大合同利好",
            "content": "半导体产业链景气度大幅增长，预计业绩预增。",
            "content_hash": "h1",
            "ai_processed": False,
        },
        {
            "source": "cls",
            "title": "某公司收到监管函并面临大股东减持及立案调查风险提示",
            "content": "公司发布交易异常波动和立案调查风险提示公告。",
            "content_hash": "h2",
            "ai_processed": False,
        },
    ]
    out = process_news_batch(raw)
    assert out[0]["sentiment"] == "positive"
    assert out[0]["impact_level"] >= 4
    assert any(s["symbol"] == "688981" for s in out[0]["related_stocks"])
    assert out[1]["sentiment"] == "negative"
    assert out[1]["impact_level"] >= 4


def test_watchlist_gbk_csv_xlsx_text_diff_commit_and_exports(client: TestClient, db_session):
    # Pre-add 600519 with custom tag & note to verify incremental merge preserves them
    add_r = client.post(
        "/api/watchlist",
        json={
            "symbol": "600519",
            "group_tag": "保留分组",
            "is_auction_core": True,
            "notes": "绝不能被覆盖的备注",
        },
    )
    assert add_r.status_code == 200

    # Also add 000001 which won't be in incoming file -> should appear in only_in_current
    client.post("/api/watchlist", json={"symbol": "000001", "group_tag": "银行"})

    # 1. Test GBK-encoded CSV upload (common Tonghuashun PC export encoding!)
    gbk_csv = "代码,名称\n600519,贵州茅台\n300750,宁德时代\n比亚迪\n".encode("gb18030")
    parse_r = client.post(
        "/api/watchlist/import/parse",
        files={"file": ("ths_export.csv", gbk_csv, "text/csv")},
    )
    assert parse_r.status_code == 200
    diff = parse_r.json()
    to_add_syms = {x["symbol"] for x in diff["to_add"]}
    already_syms = {x["symbol"] for x in diff["already_exists"]}
    only_cur_syms = {x["symbol"] for x in diff["only_in_current"]}

    assert to_add_syms == {"300750", "002594"}
    assert already_syms == {"600519"}
    assert only_cur_syms == {"000001"}

    # 2. Test XLSX upload
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["代码", "股票名称"])
    ws.append(["300308", "中际旭创"])
    ws.append(["688981", "中芯国际"])
    xlsx_buf = io.BytesIO()
    wb.save(xlsx_buf)
    xlsx_parse = client.post(
        "/api/watchlist/import/parse",
        files={"file": ("ths.xlsx", xlsx_buf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert xlsx_parse.status_code == 200
    assert {x["symbol"] for x in xlsx_parse.json()["to_add"]} == {"300308", "688981"}

    # 3. Commit incremental merge (including 600519 to verify existing tag/notes preserved)
    commit_r = client.post(
        "/api/watchlist/import/commit",
        json={
            "items": [
                {"symbol": "600519"},
                {"symbol": "300750"},
                {"symbol": "002594"},
            ],
            "group_tag": "同花顺导入",
            "mark_auction_core": True,
            "delete_missing": False,
        },
    )
    assert commit_r.status_code == 200
    c_data = commit_r.json()
    assert c_data["added_count"] == 2
    assert c_data["skipped_existing_count"] == 1

    # Verify 600519 preserved old group_tag & notes, and 000001 was NOT deleted
    w_mt = db_session.scalar(select(Watchlist).where(Watchlist.symbol == "600519"))
    assert w_mt is not None
    assert w_mt.group_tag == "保留分组"
    assert w_mt.notes == "绝不能被覆盖的备注"
    assert db_session.scalar(select(Watchlist).where(Watchlist.symbol == "000001")) is not None

    # 4. Reverse exports (.txt and UTF-8-BOM .csv)
    txt_resp = client.get("/api/watchlist/export/txt")
    assert txt_resp.status_code == 200
    lines = [ln.strip() for ln in txt_resp.text.splitlines() if ln.strip()]
    assert set(lines) == {"600519", "000001", "300750", "002594"}

    csv_resp = client.get("/api/watchlist/export/csv")
    assert csv_resp.status_code == 200
    assert csv_resp.content.startswith(b"\xef\xbb\xbf")  # UTF-8 BOM
    assert "贵州茅台" in csv_resp.content.decode("utf-8-sig")


def test_core_auction_pool_20_stock_cap(client: TestClient):
    # Attempt to commit 23 stocks marked as is_auction_core=True -> caps at 20 with warning
    items = [{"symbol": f"6000{i:02d}"} for i in range(1, 24)]
    r = client.post(
        "/api/watchlist/import/commit",
        json={"items": items, "group_tag": "批量测试", "mark_auction_core": True},
    )
    assert r.status_code == 200
    data = r.json()
    assert data["added_count"] == 23
    assert data["core_capped_count"] == 3
    assert data["core_limit_warning"] is not None

    # Direct single-add of a 21st core stock must be rejected with HTTP 400
    bad = client.post("/api/watchlist", json={"symbol": "300750", "is_auction_core": True})
    assert bad.status_code == 400


def test_vision_cross_check_highlights_mismatch(db_session, client: TestClient):
    verified, unrec = cross_check_extracted_candidates(
        db_session,
        [
            {"symbol": "600519", "name": "贵州茅台"},
            {"symbol": "300750", "name": "宁得时代"},  # OCR typo -> should flag mismatch!
            {"symbol": "999999", "name": "不存在股票"},
        ],
    )
    assert len(verified) == 2
    by_sym = {v["symbol"]: v for v in verified}
    assert by_sym["600519"]["mismatch"] is False
    assert by_sym["300750"]["mismatch"] is True
    assert by_sym["300750"]["name"] == "宁德时代"
    assert len(unrec) == 1

    # Image endpoint without LLM_API_KEY returns graceful informative JSON (no crash)
    img_r = client.post(
        "/api/watchlist/import/image",
        files={"file": ("shot.png", b"\x89PNG\r\n\x1a\nfake", "image/png")},
    )
    assert img_r.status_code == 200
    assert img_r.json()["vision_available"] is False


def test_local_sync_script_compiles():
    script_path = Path(__file__).resolve().parents[2] / "scripts" / "local_watchlist_sync.py"
    assert script_path.exists()
    compile(script_path.read_text(encoding="utf-8"), str(script_path), "exec")
