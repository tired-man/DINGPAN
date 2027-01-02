"""Watchlist management & Tonghuashun-compatible external sync center (NO scraping / NO login).

Supports:
- Multi-format file (.txt/.csv/.xlsx, UTF-8 & GBK/GB18030) and clipboard text import
- AI screenshot vision import + local stock_directory cross-validation
- 3-column Diff preview (to_add / already_exists / only_in_current) and incremental merge
- Strict <= 20 limit enforcement on is_auction_core
- Reverse exports: plain 6-digit .txt (direct re-import to Tonghuashun PC) and UTF-8-BOM .csv
"""

from __future__ import annotations

import csv
import io
import re
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.vision_importer import extract_watchlist_from_image
from app.collectors.manager import collector_manager
from app.collectors.stock_directory import (
    ensure_stock_directory_seeded,
    infer_market,
    is_valid_cn_security_code,
    lookup_by_name,
    lookup_stock,
)
from app.config import get_settings
from app.db.models import StockDirectory, Watchlist
from app.db.session import get_db
from app.db.upsert import upsert_rows
from app.timezone import now_shanghai

router = APIRouter(prefix="/api/watchlist", tags=["watchlist"])

CODE_RE = re.compile(r"(?<!\d)(\d{6})(?!\d)")
# Tongdaxin .blk format uses 7-digit codes: 1 + SH 6-digit, 0 + SZ 6-digit, 2 + BJ 6-digit
TDX_BLK_CODE_RE = re.compile(r"(?<!\d)([012])(\d{6})(?!\d)")
TDX_HASH_CODE_RE = re.compile(r"(?<!\d)([012])#(\d{6})(?!\d)")


def _decode_bytes_safe(raw: bytes) -> str:
    """Decode uploaded text/csv/.blk supporting UTF-8-BOM, UTF-8, GB18030, and GBK cleanly."""
    for encoding in ("utf-8-sig", "utf-8", "gb18030", "gbk"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="ignore")


def _extract_tokens_from_xlsx(raw: bytes) -> str:
    import openpyxl

    wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    lines: list[str] = []
    for sheet in wb.worksheets:
        for row in sheet.iter_rows(values_only=True):
            cells = [str(c).strip() for c in row if c is not None and str(c).strip()]
            if cells:
                lines.append(" ".join(cells))
    wb.close()
    return "\n".join(lines)


def _normalize_tdx_blk_text(text: str) -> str:
    """Convert Tongdaxin `.blk` 7-digit lines (`1588710`, `0300750`, `2835185`) or `1#588710` into 6-digit codes."""
    normalized = TDX_HASH_CODE_RE.sub(r"\2", text)
    out_lines: list[str] = []
    for line in normalized.splitlines():
        s = line.strip()
        if not s:
            continue
        m7 = TDX_BLK_CODE_RE.fullmatch(s)
        if m7 and is_valid_cn_security_code(m7.group(2)):
            out_lines.append(m7.group(2))
        else:
            # Also expand inline 7-digit TDX codes separated by whitespace/commas
            expanded = TDX_BLK_CODE_RE.sub(
                lambda m: m.group(2) if is_valid_cn_security_code(m.group(2)) else m.group(0),
                s,
            )
            out_lines.append(expanded)
    return "\n".join(out_lines)


def _parse_text_to_verified_stocks(db: Session, text: str) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """Extract 6-digit A-share/ETF codes (including TDX .blk 7-digit codes) & names, verified against directory."""
    ensure_stock_directory_seeded(db)
    text = _normalize_tdx_blk_text(text)
    all_dir = db.scalars(select(StockDirectory)).all()
    by_sym = {s.symbol: {"symbol": s.symbol, "name": s.name, "market": s.market, "industry": s.industry} for s in all_dir}
    by_name = {s.name: {"symbol": s.symbol, "name": s.name, "market": s.market, "industry": s.industry} for s in all_dir}

    verified: list[dict[str, Any]] = []
    unrecognized: list[dict[str, str]] = []
    seen: set[str] = set()

    # 1. Regex extract all 6-digit codes first
    for m in CODE_RE.finditer(text):
        code = m.group(1)
        if code in seen:
            continue
        info = by_sym.get(code)
        if info:
            seen.add(code)
            verified.append({**info, "mismatch": False, "mismatch_reason": ""})
        elif is_valid_cn_security_code(code):
            # Valid A-share / ETF code prefix — attempt fast live name resolution
            resolved = collector_manager.resolve_stock_info(code, db=db, allow_live=True)
            seen.add(code)
            if resolved["name"] != code:
                verified.append({**resolved, "mismatch": False, "mismatch_reason": ""})
            else:
                verified.append(
                    {
                        "symbol": code,
                        "name": code,
                        "market": infer_market(code),
                        "industry": "",
                        "mismatch": True,
                        "mismatch_reason": "代码格式符合A股/ETF规则，但离线简称映射表暂未收录，入库后联网自动补全",
                    }
                )
        else:
            unrecognized.append({"raw": code, "reason": "非有效A股/ETF 6位代码"})

    # 2. Match Chinese stock names line/token-wise for entries pasted without numeric codes
    tokens = [t.strip() for t in re.split(r"[\s,，;；|\t\r\n]+", text) if t.strip()]
    for tok in tokens:
        if tok.isdigit() or len(tok) < 2 or len(tok) > 12:
            continue
        info = by_name.get(tok)
        if info and info["symbol"] not in seen:
            seen.add(info["symbol"])
            verified.append({**info, "mismatch": False, "mismatch_reason": ""})

    return verified, unrecognized


def _build_three_column_diff(
    db: Session,
    verified: list[dict[str, Any]],
    unrecognized: list[dict[str, Any]],
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    settings = get_settings()
    existing_rows = db.scalars(select(Watchlist).order_by(Watchlist.created_at.asc())).all()
    existing_map = {w.symbol: w for w in existing_rows}
    current_core_count = sum(1 for w in existing_rows if w.is_auction_core)

    to_add: list[dict[str, Any]] = []
    already_exists: list[dict[str, Any]] = []
    incoming_syms: set[str] = set()

    for item in verified:
        sym = item["symbol"]
        incoming_syms.add(sym)
        if sym in existing_map:
            ex = existing_map[sym]
            already_exists.append(
                {
                    **item,
                    "existing_group_tag": ex.group_tag,
                    "existing_notes": ex.notes,
                    "is_auction_core": ex.is_auction_core,
                }
            )
        else:
            to_add.append({**item, "selected": True})

    only_in_current = [
        {
            "symbol": w.symbol,
            "name": w.name,
            "market": w.market,
            "group_tag": w.group_tag,
            "is_auction_core": w.is_auction_core,
        }
        for w in existing_rows
        if w.symbol not in incoming_syms
    ]

    return {
        "to_add": to_add,
        "already_exists": already_exists,
        "only_in_current": only_in_current,
        "unrecognized": unrecognized,
        "current_core_count": current_core_count,
        "max_core_count": settings.max_auction_core_stocks,
        "remaining_core_slots": max(0, settings.max_auction_core_stocks - current_core_count),
        **(extra or {}),
    }


def _serialize_watchlist_item(w: Watchlist) -> dict[str, Any]:
    return {
        "id": w.id,
        "symbol": w.symbol,
        "name": w.name,
        "market": w.market,
        "group_tag": w.group_tag,
        "is_auction_core": w.is_auction_core,
        "notes": w.notes,
        "strategy_override": w.strategy_override,
        "created_at": w.created_at.isoformat() if w.created_at else None,
        "updated_at": w.updated_at.isoformat() if w.updated_at else None,
    }


class WatchlistCreate(BaseModel):
    symbol: str = Field(..., min_length=6, max_length=12)
    name: str | None = None
    market: str | None = None
    group_tag: str = "默认自选"
    is_auction_core: bool = False
    notes: str = ""
    strategy_override: str | None = None


class WatchlistUpdate(BaseModel):
    name: str | None = None
    group_tag: str | None = None
    is_auction_core: bool | None = None
    notes: str | None = None
    strategy_override: str | None = None


class CommitItem(BaseModel):
    symbol: str
    name: str | None = None
    market: str | None = None
    is_auction_core: bool | None = None


class ImportCommitRequest(BaseModel):
    items: list[CommitItem]
    group_tag: str = "同花顺导入"
    mark_auction_core: bool = False
    delete_missing: bool = False
    missing_symbols_to_delete: list[str] = Field(default_factory=list)


@router.get("")
def list_watchlist(
    group_tag: str | None = None,
    core_only: bool = False,
    db: Session = Depends(get_db),
) -> dict:
    settings = get_settings()
    stmt = select(Watchlist).order_by(Watchlist.is_auction_core.desc(), Watchlist.created_at.asc())
    if group_tag:
        stmt = stmt.where(Watchlist.group_tag == group_tag.strip())
    if core_only:
        stmt = stmt.where(Watchlist.is_auction_core.is_(True))
    rows = db.scalars(stmt).all()

    all_rows = db.scalars(select(Watchlist)).all()
    core_count = sum(1 for w in all_rows if w.is_auction_core)
    groups = sorted({w.group_tag for w in all_rows if w.group_tag})
    return {
        "items": [_serialize_watchlist_item(w) for w in rows],
        "total": len(all_rows),
        "core_count": core_count,
        "max_core_count": settings.max_auction_core_stocks,
        "groups": groups,
    }


@router.post("")
def add_watchlist_item(payload: WatchlistCreate, db: Session = Depends(get_db)) -> dict:
    settings = get_settings()
    sym = payload.symbol.strip()
    if len(sym) != 6 or not sym.isdigit():
        raise HTTPException(status_code=400, detail="股票代码必须为6位数字")

    existing = db.scalar(select(Watchlist).where(Watchlist.symbol == sym))
    if payload.is_auction_core and (not existing or not existing.is_auction_core):
        core_count = db.scalar(
            select(func.count()).select_from(Watchlist).where(Watchlist.is_auction_core.is_(True))
        ) or 0
        if core_count >= settings.max_auction_core_stocks:
            raise HTTPException(
                status_code=400,
                detail=f"竞价核心高频监控池已达上限（≤ {settings.max_auction_core_stocks} 只），请先取消部分核心星标。",
            )

    info = collector_manager.resolve_stock_info(sym, db=db, allow_live=True)
    now = now_shanghai()
    name = (payload.name or info["name"] or sym).strip()[:64]
    market = (payload.market or info["market"] or infer_market(sym)).strip()[:8]

    upsert_rows(
        db,
        Watchlist,
        [
            {
                "symbol": sym,
                "name": name,
                "market": market,
                "group_tag": payload.group_tag.strip() or "默认自选",
                "is_auction_core": payload.is_auction_core,
                "notes": payload.notes,
                "strategy_override": payload.strategy_override,
                "created_at": now,
                "updated_at": now,
            }
        ],
        index_elements=["symbol"],
        update_columns=["name", "market", "group_tag", "is_auction_core", "notes", "strategy_override", "updated_at"],
    )
    db.commit()
    saved = db.scalar(select(Watchlist).where(Watchlist.symbol == sym))
    assert saved is not None
    return _serialize_watchlist_item(saved)


@router.patch("/{symbol}")
def update_watchlist_item(symbol: str, payload: WatchlistUpdate, db: Session = Depends(get_db)) -> dict:
    settings = get_settings()
    item = db.scalar(select(Watchlist).where(Watchlist.symbol == symbol.strip()))
    if not item:
        raise HTTPException(status_code=404, detail="自选股不存在")

    if payload.is_auction_core is True and not item.is_auction_core:
        core_count = db.scalar(
            select(func.count()).select_from(Watchlist).where(Watchlist.is_auction_core.is_(True))
        ) or 0
        if core_count >= settings.max_auction_core_stocks:
            raise HTTPException(
                status_code=400,
                detail=f"竞价核心高频监控池已达上限（≤ {settings.max_auction_core_stocks} 只）",
            )

    if payload.name is not None:
        item.name = payload.name.strip()[:64]
    if payload.group_tag is not None:
        item.group_tag = payload.group_tag.strip() or "默认自选"
    if payload.is_auction_core is not None:
        item.is_auction_core = payload.is_auction_core
    if payload.notes is not None:
        item.notes = payload.notes
    if payload.strategy_override is not None:
        item.strategy_override = payload.strategy_override or None
    item.updated_at = now_shanghai()
    db.commit()
    db.refresh(item)
    return _serialize_watchlist_item(item)


@router.delete("/{symbol}")
def delete_watchlist_item(symbol: str, db: Session = Depends(get_db)) -> dict:
    item = db.scalar(select(Watchlist).where(Watchlist.symbol == symbol.strip()))
    if not item:
        raise HTTPException(status_code=404, detail="自选股不存在")
    db.delete(item)
    db.commit()
    return {"deleted": True, "symbol": symbol.strip()}


@router.post("/seed-demo")
def seed_demo_watchlist(db: Session = Depends(get_db)) -> dict:
    """Populate a curated starter watchlist for quick exploration."""
    ensure_stock_directory_seeded(db)
    starter = [
        ("300308", "算力主线", True, "CPO光模块龙头"),
        ("688981", "半导体主线", True, "国产晶圆核心"),
        ("300750", "新能源权重", True, "动力电池龙头"),
        ("002594", "新能源权重", True, "整车趋势中军"),
        ("300059", "金融科技", True, "市场情绪风向标"),
        ("600519", "核心蓝筹", False, "高端消费锚定"),
    ]
    now = now_shanghai()
    rows = []
    for sym, grp, is_core, note in starter:
        info = lookup_stock(db, sym)
        rows.append(
            {
                "symbol": sym,
                "name": info["name"] if info else sym,
                "market": info["market"] if info else infer_market(sym),
                "group_tag": grp,
                "is_auction_core": is_core,
                "notes": note,
                "strategy_override": None,
                "created_at": now,
                "updated_at": now,
            }
        )
    upsert_rows(db, Watchlist, rows, index_elements=["symbol"], do_nothing=True)
    db.commit()
    return list_watchlist(db=db)


@router.post("/import/parse")
async def import_parse_file_or_text(
    text: str | None = Form(default=None),
    file: UploadFile | None = File(default=None),
    db: Session = Depends(get_db),
) -> dict:
    """Parse .txt/.csv/.xlsx (UTF-8 & GBK/GB18030) or pasted text and return 3-column Diff."""
    extracted_text_parts: list[str] = []
    if text and text.strip():
        extracted_text_parts.append(text.strip())

    filename = ""
    if file is not None:
        filename = (file.filename or "").lower()
        raw = await file.read()
        if filename.endswith(".xlsx"):
            try:
                extracted_text_parts.append(_extract_tokens_from_xlsx(raw))
            except Exception as exc:
                raise HTTPException(status_code=400, detail=f"解析 Excel (.xlsx) 失败: {exc}")
        else:
            extracted_text_parts.append(_decode_bytes_safe(raw))

    combined = "\n".join(extracted_text_parts).strip()
    if not combined:
        raise HTTPException(status_code=400, detail="请上传 .txt/.csv/.xlsx 文件或粘贴自选文本")

    verified, unrecognized = _parse_text_to_verified_stocks(db, combined)
    return _build_three_column_diff(
        db,
        verified,
        unrecognized,
        extra={"source_filename": filename or "clipboard_text"},
    )


@router.post("/import/image")
async def import_parse_image(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
) -> dict:
    """Extract watchlist from Tonghuashun/app screenshot via LLM_FAST_MODEL vision + directory cross-check."""
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="上传图片为空")
    vision_res = extract_watchlist_from_image(
        db=db,
        image_bytes=raw,
        content_type=file.content_type or "image/png",
    )
    return _build_three_column_diff(
        db,
        vision_res["verified"],
        vision_res["unrecognized"],
        extra={
            "vision_available": vision_res["vision_available"],
            "message": vision_res["message"],
        },
    )


@router.post("/import/commit")
def import_commit(payload: ImportCommitRequest, db: Session = Depends(get_db)) -> dict:
    """Incrementally commit selected diff items, preserving existing tags/notes and enforcing <= 20 core cap."""
    settings = get_settings()
    ensure_stock_directory_seeded(db)

    existing_rows = db.scalars(select(Watchlist)).all()
    existing_syms = {w.symbol for w in existing_rows}
    current_core = sum(1 for w in existing_rows if w.is_auction_core)
    remaining_core = max(0, settings.max_auction_core_stocks - current_core)

    now = now_shanghai()
    to_insert: list[dict[str, Any]] = []
    skipped_existing = 0
    core_capped_count = 0

    for item in payload.items:
        sym = item.symbol.strip()
        if len(sym) != 6 or not sym.isdigit():
            continue
        if sym in existing_syms:
            # Preserve existing tags & notes strictly
            skipped_existing += 1
            continue
        existing_syms.add(sym)

        want_core = item.is_auction_core if item.is_auction_core is not None else payload.mark_auction_core
        actual_core = False
        if want_core:
            if remaining_core > 0:
                actual_core = True
                remaining_core -= 1
            else:
                core_capped_count += 1

        info = lookup_stock(db, sym)
        name = (item.name or (info["name"] if info else sym)).strip()[:64]
        market = (item.market or (info["market"] if info else infer_market(sym))).strip()[:8]
        to_insert.append(
            {
                "symbol": sym,
                "name": name,
                "market": market,
                "group_tag": payload.group_tag.strip() or "同花顺导入",
                "is_auction_core": actual_core,
                "notes": "",
                "strategy_override": None,
                "created_at": now,
                "updated_at": now,
            }
        )

    if to_insert:
        upsert_rows(db, Watchlist, to_insert, index_elements=["symbol"], do_nothing=True)

    deleted_count = 0
    if payload.delete_missing and payload.missing_symbols_to_delete:
        for sym in payload.missing_symbols_to_delete:
            row = db.scalar(select(Watchlist).where(Watchlist.symbol == sym.strip()))
            if row:
                db.delete(row)
                deleted_count += 1

    db.commit()

    warning = None
    if core_capped_count > 0:
        warning = (
            f"竞价核心监控池上限为 {settings.max_auction_core_stocks} 只，已有 {core_capped_count} 只自动降级为普通自选。"
        )
    return {
        "added_count": len(to_insert),
        "skipped_existing_count": skipped_existing,
        "deleted_count": deleted_count,
        "core_capped_count": core_capped_count,
        "core_limit_warning": warning,
    }


@router.get("/export/txt")
def export_watchlist_txt(db: Session = Depends(get_db)) -> Response:
    """Export plain 6-digit codes (one per line) ready to re-import into Tonghuashun PC."""
    rows = db.scalars(select(Watchlist).order_by(Watchlist.created_at.asc())).all()
    content = "\n".join(w.symbol for w in rows) + ("\n" if rows else "")
    return Response(
        content=content.encode("utf-8"),
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="dingpan_watchlist_codes.txt"'},
    )


@router.get("/export/csv")
def export_watchlist_csv(db: Session = Depends(get_db)) -> Response:
    """Export full watchlist as UTF-8 with BOM CSV for seamless Excel/WPS Chinese display."""
    rows = db.scalars(select(Watchlist).order_by(Watchlist.created_at.asc())).all()
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["代码", "名称", "市场", "分组标签", "竞价核心监控", "策略覆盖", "备注", "加入时间"])
    for w in rows:
        writer.writerow(
            [
                w.symbol,
                w.name,
                w.market,
                w.group_tag,
                "是" if w.is_auction_core else "否",
                w.strategy_override or "",
                w.notes,
                w.created_at.strftime("%Y-%m-%d %H:%M:%S") if w.created_at else "",
            ]
        )
    return Response(
        content=buf.getvalue().encode("utf-8-sig"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="dingpan_watchlist.csv"'},
    )
