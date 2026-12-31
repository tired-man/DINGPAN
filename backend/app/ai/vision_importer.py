"""AI screenshot watchlist importer using LLM_FAST_MODEL vision + local stock_directory cross-check."""

from __future__ import annotations

import base64
import logging
import re
from typing import Any

from sqlalchemy.orm import Session

from app.ai.client import chat_json_with_retry
from app.collectors.stock_directory import ensure_stock_directory_seeded, lookup_by_name, lookup_stock
from app.config import get_settings

logger = logging.getLogger("dingpan.ai.vision")


def cross_check_extracted_candidates(
    db: Session,
    candidates: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Cross-validate extracted (symbol, name) items against stock_directory.

    Returns (verified_items, unrecognized_items). Items whose OCR name disagrees with
    the authoritative directory name are flagged with `mismatch=True` for manual review.
    """
    ensure_stock_directory_seeded(db)
    verified: list[dict[str, Any]] = []
    unrecognized: list[dict[str, Any]] = []
    seen_symbols: set[str] = set()

    for raw in candidates:
        raw_sym = re.sub(r"\D", "", str(raw.get("symbol") or ""))
        raw_name = str(raw.get("name") or "").strip()

        matched = None
        mismatch = False
        mismatch_reason = ""

        if len(raw_sym) == 6:
            matched = lookup_stock(db, raw_sym)
            if not matched:
                from app.collectors.manager import collector_manager
                from app.collectors.stock_directory import is_valid_cn_security_code

                if is_valid_cn_security_code(raw_sym):
                    resolved = collector_manager.resolve_stock_info(raw_sym, db=db, allow_live=True)
                    if resolved and resolved.get("name") and resolved["name"] != raw_sym:
                        matched = resolved
            if matched:
                if raw_name and matched["name"].replace(" ", "") != raw_name.replace(" ", ""):
                    mismatch = True
                    mismatch_reason = f"截图识别简称“{raw_name}”与代码库“{matched['name']}”不一致，请人工核对"
            elif raw_name:
                by_name = lookup_by_name(db, raw_name)
                if by_name:
                    matched = by_name
                    mismatch = True
                    mismatch_reason = f"截图代码 {raw_sym} 未命中，已按简称匹配为 {by_name['symbol']}({by_name['name']})"
        elif raw_name:
            matched = lookup_by_name(db, raw_name)

        if matched:
            if matched["symbol"] in seen_symbols:
                continue
            seen_symbols.add(matched["symbol"])
            verified.append(
                {
                    "symbol": matched["symbol"],
                    "name": matched["name"],
                    "market": matched["market"],
                    "industry": matched.get("industry", ""),
                    "ocr_symbol": raw_sym or None,
                    "ocr_name": raw_name or None,
                    "mismatch": mismatch,
                    "mismatch_reason": mismatch_reason,
                }
            )
        else:
            unrecognized.append(
                {
                    "raw": f"{raw_sym} {raw_name}".strip(),
                    "reason": "未在A股代码映射表中核验通过",
                }
            )

    return verified, unrecognized


def extract_watchlist_from_image(
    db: Session,
    image_bytes: bytes,
    content_type: str = "image/png",
) -> dict[str, Any]:
    """Use LLM_FAST_MODEL vision capability to extract stock codes/names from screenshot."""
    settings = get_settings()
    if not settings.effective_fast_api_key:
        return {
            "vision_available": False,
            "message": "未配置 LLM_API_KEY（或 LLM_FAST_API_KEY），无法调用视觉模型识别截图；请在 .env 中配置后重试，或使用文件/文本粘贴导入。",
            "verified": [],
            "unrecognized": [],
        }

    b64 = base64.b64encode(image_bytes).decode("ascii")
    mime = content_type if content_type.startswith("image/") else "image/png"

    sys_prompt = (
        "你是A股自选股截图OCR结构化提取助手。请从图片中提取所有出现的A股股票6位数字代码与中文简称，"
        '严格返回JSON：{"items":[{"symbol":"600519","name":"贵州茅台"}]}。若只看到简称则symbol留空字符串，忽略涨跌幅与价格数字。'
    )
    user_content = [
        {"type": "text", "text": "请提取这张同花顺/行情软件自选股截图中的全部A股代码和简称，输出标准JSON。"},
        {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
    ]

    llm_out = chat_json_with_retry(
        route="fast",
        system_prompt=sys_prompt,
        user_content=user_content,
        temperature=0.0,
        retries=1,
    )
    if not isinstance(llm_out, dict) or not isinstance(llm_out.get("items"), list):
        return {
            "vision_available": True,
            "message": "视觉模型未能解析出有效自选列表，请确认截图清晰包含股票代码或名称。",
            "verified": [],
            "unrecognized": [],
        }

    verified, unrecognized = cross_check_extracted_candidates(db, llm_out["items"])
    return {
        "vision_available": True,
        "message": f"共识别并核验 {len(verified)} 只标的"
        + (f"（含 {sum(1 for v in verified if v['mismatch'])} 项名称/代码差异需确认）" if any(v["mismatch"] for v in verified) else ""),
        "verified": verified,
        "unrecognized": unrecognized,
    }
