"""News keyword pre-filter & LLM_FAST_MODEL batch tagging with deterministic rule fallback."""

from __future__ import annotations

import json
import logging
from typing import Any

from app.ai.client import chat_json_with_retry
from app.collectors.stock_directory import SEED_STOCKS
from app.config import get_settings

logger = logging.getLogger("dingpan.ai.news")

HIGH_IMPACT_KEYWORDS = (
    "央行", "证监会", "工信部", "国务院", "降准", "降息", "政治局", "财政",
    "重大合同", "业绩预增", "业绩暴雷", "立案调查", "停牌", "并购重组",
    "算力", "芯片", "半导体", "人工智能", "新能源", "涨停", "核按钮", "回购", "减持",
)
POSITIVE_KEYWORDS = (
    "利好", "增长", "突破", "新高", "预增", "景气", "上调", "加速", "支持", "回暖", "净流入", "回购", "中标", "量产", "放量",
)
NEGATIVE_KEYWORDS = (
    "减持", "立案", "风险提示", "异动", "下调", "暴雷", "亏损", "违约", "退市", "跌停", "分歧", "承压", "核按钮", "监管函",
)

SECTOR_KEYWORDS: dict[str, tuple[str, ...]] = {
    "算力/AI": ("算力", "AI", "人工智能", "大模型", "GPU", "服务器"),
    "光模块CPO": ("光模块", "CPO", "光互联"),
    "半导体": ("半导体", "芯片", "晶圆", "光刻", "存储"),
    "新能源汽车": ("新能源", "电池", "汽车", "智驾", "鸿蒙", "超充"),
    "券商金融": ("券商", "证券", "央行", "流动性", "逆回购", "银行", "保险"),
    "大消费": ("白酒", "消费", "家电", "以旧换新", "免税"),
    "医药生物": ("医药", "创新药", "CXO", "医疗"),
    "高股息/周期": ("煤炭", "石油", "电力", "航运", "有色", "钢铁"),
}


def _rule_tag_item(item: dict[str, Any]) -> dict[str, Any]:
    text = f"{item.get('title', '')} {item.get('content', '')}"
    pos_hits = sum(1 for kw in POSITIVE_KEYWORDS if kw in text)
    neg_hits = sum(1 for kw in NEGATIVE_KEYWORDS if kw in text)

    if item.get("ai_processed") and item.get("ai_summary"):
        return item

    if neg_hits > pos_hits:
        sentiment = "negative"
    elif pos_hits > neg_hits:
        sentiment = "positive"
    else:
        sentiment = "neutral"

    impact = 2
    hi_hits = sum(1 for kw in HIGH_IMPACT_KEYWORDS if kw in text)
    if hi_hits >= 3:
        impact = 5
    elif hi_hits == 2:
        impact = 4
    elif hi_hits == 1:
        impact = 3

    sectors = item.get("related_sectors") or [
        sec for sec, kws in SECTOR_KEYWORDS.items() if any(kw in text for kw in kws)
    ][:4]

    stocks = item.get("related_stocks") or []
    if not stocks:
        matched: list[dict[str, str]] = []
        for sym, name, _mkt, _ind in SEED_STOCKS:
            if sym in text or (len(name) >= 2 and name in text):
                matched.append({"symbol": sym, "name": name})
                if len(matched) >= 4:
                    break
        stocks = matched

    title = str(item.get("title") or "").strip()
    summary = title[:45] if title else str(item.get("content") or "")[:45]

    return {
        **item,
        "sentiment": sentiment,
        "impact_level": max(1, min(5, impact)),
        "related_sectors": sectors,
        "related_stocks": stocks,
        "ai_summary": summary,
        "ai_processed": True,
    }


_DAILY_LLM_COUNTER: dict[str, int] = {}
DEFAULT_NEWS_LLM_DAILY_LIMIT = 60


def _can_consume_news_llm_quota() -> bool:
    import os
    from app.timezone import today_shanghai

    limit = int(os.getenv("LLM_NEWS_DAILY_LIMIT", str(DEFAULT_NEWS_LLM_DAILY_LIMIT)) or 0)
    if limit <= 0:
        return False
    key = today_shanghai().isoformat()
    used = _DAILY_LLM_COUNTER.get(key, 0)
    if used >= limit:
        return False
    _DAILY_LLM_COUNTER[key] = used + 1
    return True


def process_news_batch(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Pre-filter noise and batch-tag unprocessed high-signal news using LLM_FAST_MODEL (quota-capped)."""
    if not items:
        return []

    unprocessed_indices = [
        i for i, it in enumerate(items)
        if not it.get("ai_processed")
    ]
    if not unprocessed_indices:
        return items

    # Only send keyword-relevant high-signal news to LLM_FAST_MODEL to save tokens
    settings = get_settings()
    if settings.effective_fast_api_key and _can_consume_news_llm_quota():
        batch_payload = []
        selected_indices = []
        for idx in unprocessed_indices[:12]:
            it = items[idx]
            text = f"{it.get('title', '')} {it.get('content', '')}"
            if any(kw in text for kw in HIGH_IMPACT_KEYWORDS):
                selected_indices.append(idx)
                batch_payload.append(
                    {
                        "idx": idx,
                        "title": str(it.get("title", ""))[:120],
                        "content": str(it.get("content", ""))[:300],
                    }
                )
        if batch_payload:
            sys_prompt = (
                "你是A股财经快讯结构化清洗助手。请对输入的每条快讯输出JSON对象："
                '{"items":[{"idx":0,"sentiment":"positive|neutral|negative","impact_level":1-5,'
                '"related_sectors":["板块"],"related_stocks":[{"symbol":"6位代码","name":"简称"}],'
                '"summary":"25字以内客观摘要"}]}。只输出合法JSON。'
            )
            llm_out = chat_json_with_retry(
                route="fast",
                system_prompt=sys_prompt,
                user_content=json.dumps(batch_payload, ensure_ascii=False),
                temperature=0.1,
                retries=1,
            )
            if isinstance(llm_out, dict) and isinstance(llm_out.get("items"), list):
                by_idx = {int(x["idx"]): x for x in llm_out["items"] if isinstance(x, dict) and "idx" in x}
                for idx in selected_indices:
                    tagged = by_idx.get(idx)
                    if tagged:
                        items[idx] = {
                            **items[idx],
                            "sentiment": tagged.get("sentiment") if tagged.get("sentiment") in {"positive", "neutral", "negative"} else "neutral",
                            "impact_level": max(1, min(5, int(tagged.get("impact_level") or 2))),
                            "related_sectors": tagged.get("related_sectors") or [],
                            "related_stocks": tagged.get("related_stocks") or [],
                            "ai_summary": str(tagged.get("summary") or items[idx].get("title", ""))[:120],
                            "ai_processed": True,
                        }

    # Fill any remaining untagged items with deterministic rule tagging
    return [_rule_tag_item(it) for it in items]
