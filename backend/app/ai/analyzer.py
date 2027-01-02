"""Multi-dimensional Stock Trend Analysis & 9:26 Morning Auction Briefing Engine.

- Uses LLM_REASONING_MODEL when configured, with strict JSON validation & retries.
- Automatically degrades to quantitative rule-based scenario engine when LLM_API_KEY
  is unset or unavailable, ensuring full functionality out-of-the-box.
- Automatically writes every analysis to `strategy_signals` with frozen metrics snapshot.
"""

from __future__ import annotations

import json
import logging
from datetime import date
from typing import Any

from sqlalchemy.orm import Session

from app.ai.client import chat_json_with_retry
from app.ai.strategies import resolve_strategy_weights
from app.collectors.manager import collector_manager
from app.collectors.stock_directory import price_precision_for_symbol, upsert_stock_directory_entry
from app.config import get_settings
from app.db.models import AuctionSnapshot, NewsItem, StrategySignal
from app.engines.technical_engine import compute_technical_analysis
from app.scheduler.jobs import collect_and_persist_sentiment
from app.timezone import latest_trading_day, now_shanghai

logger = logging.getLogger("dingpan.ai.analyzer")


def _score_dimensions_quant(
    strategy_key: str,
    tech: dict[str, Any],
    flow: dict[str, Any] | None,
    sentiment: dict[str, Any],
    auction: dict[str, Any] | None,
    related_news: list[dict[str, Any]],
) -> dict[str, float]:
    # 1. Technical dimension (0-100)
    tech_score = float(tech.get("technical_score", 50.0))

    # 2. Sentiment dimension (0-100)
    mkt_sent = float(sentiment.get("sentiment_score", 50.0))
    auction_adj = 0.0
    if auction and auction.get("gap_pct") is not None:
        gap = float(auction["gap_pct"])
        if strategy_key == "short_term":
            auction_adj += max(-15.0, min(15.0, gap * 2.5))
            if auction.get("late_surge_flag"):
                auction_adj += 10.0
            if auction.get("pre_drop_flag"):
                auction_adj -= 12.0
        elif strategy_key == "swing_trend":
            # Downplay single-day auction noise for swing trend
            auction_adj += max(-4.0, min(4.0, gap * 0.6))
        else:
            auction_adj += max(-8.0, min(8.0, gap * 1.2))
    sent_score = max(5.0, min(95.0, mkt_sent + auction_adj))

    # 3. Capital flow dimension (0-100) — neutral 50.0 if live capital flow is unavailable/Mock
    if flow:
        main_ratio = float(flow.get("main_net_ratio", 0.0))
        five_day = float(flow.get("five_day_net_inflow", 0.0))
        margin_chg = float(flow.get("margin_balance_change_pct", 0.0))
        cap_score = 50.0 + max(-25.0, min(25.0, main_ratio * 3.0))
        if five_day > 0:
            cap_score += 10.0 if strategy_key == "swing_trend" else 6.0
        elif five_day < 0:
            cap_score -= 10.0 if strategy_key == "swing_trend" else 6.0
        if strategy_key == "swing_trend":
            cap_score += max(-8.0, min(8.0, margin_chg * 2.5))
        cap_score = max(5.0, min(95.0, cap_score))
    else:
        cap_score = 50.0

    # 4. News / catalyst dimension (0-100)
    news_score = 50.0
    for n in related_news[:6]:
        lvl = int(n.get("impact_level", 2))
        s = n.get("sentiment", "neutral")
        weight = lvl * (3.2 if strategy_key == "event_driven" else 2.2)
        if s == "positive":
            news_score += weight
        elif s == "negative":
            news_score -= weight * 1.25
    news_score = max(5.0, min(95.0, news_score))

    return {
        "news": round(news_score, 1),
        "sentiment": round(sent_score, 1),
        "capital": round(cap_score, 1),
        "technical": round(tech_score, 1),
    }


def _weighted_overall(dim_scores: dict[str, float], weights: dict[str, float]) -> float:
    total_w = sum(weights.values()) or 100.0
    val = sum(dim_scores[k] * (weights[k] / total_w) for k in ("news", "sentiment", "capital", "technical"))
    return round(max(0.0, min(100.0, val)), 1)


def _direction_from_score(score: float) -> str:
    if score >= 60.0:
        return "bullish"
    if score <= 42.0:
        return "bearish"
    return "neutral"


def _build_rule_fallback_result(
    stock: dict[str, Any],
    strategy_preset,
    weights: dict[str, float],
    dim_scores: dict[str, float],
    overall_score: float,
    tech: dict[str, Any],
    flow: dict[str, Any] | None,
    sentiment: dict[str, Any],
    auction: dict[str, Any] | None,
    related_news: list[dict[str, Any]],
) -> dict[str, Any]:
    prec = int(stock.get("price_precision") or price_precision_for_symbol(stock["symbol"]))
    latest = tech.get("latest") or {}
    close_p = float(latest.get("close") or 0.0)
    pct_chg = float(latest.get("pct_chg") or 0.0)
    ma20 = latest.get("ma20")
    rsi14 = latest.get("rsi14")
    vol_ratio = latest.get("vol_ratio")
    key_levels = tech.get("key_levels") or {}
    supports = key_levels.get("support_levels") or [round(close_p * 0.96, prec)]
    resistances = key_levels.get("resistance_levels") or [round(close_p * 1.05, prec)]
    invalidation = key_levels.get("invalidation_level") or round(close_p * 0.93, prec)

    # Scenario probabilities calibrated to overall_score
    bull_p = int(round(max(12, min(72, (overall_score - 15) * 0.85))))
    bear_p = int(round(max(12, min(68, (85 - overall_score) * 0.8))))
    neut_p = max(10, 100 - bull_p - bear_p)
    # Normalize strictly to 100
    diff = 100 - (bull_p + neut_p + bear_p)
    neut_p += diff

    sig_names = [s["name"] for s in (tech.get("signals") or [])][:3] or ["均线震荡整理"]
    if flow:
        main_net_yi = float(flow.get("main_net_inflow", 0.0)) / 1e8
        five_day_yi = float(flow.get("five_day_net_inflow", 0.0)) / 1e8
        flow_desc = f"资金面当日主力净流入 {main_net_yi:+.2f} 亿元（近5日累计 {five_day_yi:+.2f} 亿元）。"
    else:
        flow_desc = "资金面：暂无实盘主力资金数据（已按中性基准评估，未采用模拟数据）。"

    auction_desc = "暂无当日早盘竞价留档"
    if auction and auction.get("gap_pct") is not None:
        flags = []
        if auction.get("pre_drop_flag"):
            flags.append("9:20撤单诱多")
        if auction.get("late_surge_flag"):
            flags.append("9:23后尾段抢筹")
        flag_str = f"（{'/'.join(flags)}）" if flags else ""
        ratio_str = f"，竞价占昨额比 {auction['auction_amt_ratio']:.2f}%" if auction.get("auction_amt_ratio") else ""
        auction_desc = f"早盘竞价开盘 {auction['gap_pct']:+.2f}%{ratio_str} [{auction.get('auction_tag', '平稳')}]{flag_str}"

    news_desc = (
        f"近阶段捕捉 {len(related_news)} 条关联快讯（最高影响级 {max(int(n.get('impact_level', 1)) for n in related_news)} 级："
        f"“{related_news[0]['title'][:28]}”）"
        if related_news
        else "暂无直接点名高优公告/快讯，以板块与大势联动为主"
    )

    ma20_str = f"{ma20:.{prec}f}" if isinstance(ma20, (int, float)) else "-"
    reasoning = (
        f"【{strategy_preset.label}视角 · 规则量化推演】{stock['name']}({stock['symbol']}) 最新价 {close_p:.{prec}f}（{pct_chg:+.2f}%），"
        f"MA20={ma20_str}，RSI14={rsi14 if rsi14 is not None else '-'}，量比={vol_ratio if vol_ratio is not None else '-'}，"
        f"技术形态触发：{', '.join(sig_names)}。{flow_desc}"
        f"竞价端：{auction_desc}。大环境全市场情绪温度 {sentiment.get('sentiment_score', 50)} 分（{sentiment.get('sentiment_cycle', '修复')}周期，"
        f"涨停 {sentiment.get('limit_up_count', 0)} 家、炸板率 {sentiment.get('broken_board_rate', 0)}%）。消息面：{news_desc}。"
    )

    return {
        "overall_score": overall_score,
        "signal_direction": _direction_from_score(overall_score),
        "dimension_scores": dim_scores,
        "weights_used": weights,
        "trend_scenarios": {
            "bullish": {
                "label": "乐观情景（1-5交易日）",
                "probability": bull_p,
                "target_range": f"{resistances[0]:.{prec}f} - {resistances[-1]:.{prec}f}",
                "trigger_condition": f"放量站稳 {resistances[0]:.{prec}f} 且主力资金承接为正",
                "description": f"若大盘维持{sentiment.get('sentiment_cycle', '修复')}或升温且量比保持 >1.2，有望向上测试阻力区 {resistances[0]:.{prec}f}。",
            },
            "neutral": {
                "label": "中性震荡（1-5交易日）",
                "probability": neut_p,
                "target_range": f"{supports[0]:.{prec}f} - {resistances[0]:.{prec}f}",
                "trigger_condition": f"量能温和缩量，股价在 {supports[0]:.{prec}f} 至 {resistances[0]:.{prec}f} 区间换手",
                "description": "存量博弈下围绕短期均线消化浮筹，等待板块催化或情绪周期明朗。",
            },
            "bearish": {
                "label": "悲观情景（1-5交易日）",
                "probability": bear_p,
                "target_range": f"{invalidation:.{prec}f} - {supports[0]:.{prec}f}",
                "trigger_condition": f"放量跌破支撑位 {supports[0]:.{prec}f} 或情绪转入退潮/炸板率骤升",
                "description": f"若有效跌穿逻辑失效位 {invalidation:.{prec}f} 且资金持续流出，需防范加速回撤。",
            },
        },
        "key_levels": {
            "support_levels": supports,
            "resistance_levels": resistances,
            "invalidation_level": invalidation,
        },
        "reasoning": reasoning,
        "ai_summary": f"{strategy_preset.short_label}评分 {overall_score}（{_direction_from_score(overall_score)}）：支撑 {supports[0]:.{prec}f} / 阻力 {resistances[0]:.{prec}f}",
        "analysis_mode": "rule_fallback",
    }


def analyze_stock_multidimensional(
    db: Session,
    symbol: str,
    strategy_profile: str = "short_term",
    custom_weights: dict[str, float] | None = None,
    entry_basis: str = "t_close",
    persist_signal: bool = True,
    allow_llm: bool = True,
) -> dict[str, Any]:
    """Run full 4-dimensional analysis (LLM_REASONING_MODEL when `allow_llm=True` or rule fallback)."""
    sym = symbol.strip()
    preset, weights = resolve_strategy_weights(strategy_profile, custom_weights)
    settings = get_settings()

    # Gather 5 inputs: technicals, capital flow, auction snapshot, related news, market sentiment
    bars, kline_status = collector_manager.get_kline(sym, period="daily", count=120)
    bar_name = str(bars[-1].get("name") or "").strip() if bars else ""
    if kline_status != "Mock" and bar_name and bar_name != sym:
        stock = upsert_stock_directory_entry(db, sym, bar_name)
    else:
        stock = collector_manager.resolve_stock_info(sym, db=db, allow_live=True)

    tech = compute_technical_analysis(bars, price_precision=price_precision_for_symbol(sym))
    raw_flow, flow_status = collector_manager.get_capital_flow(sym)
    # Isolate Mock capital flow when not explicitly in mock mode so fake numbers never pollute analysis
    effective_flow = raw_flow if (flow_status != "Mock" or settings.data_mode == "mock") else None
    sentiment = collect_and_persist_sentiment(db)

    td = latest_trading_day()
    snap_row = db.query(AuctionSnapshot).filter(
        AuctionSnapshot.trade_date == td, AuctionSnapshot.symbol == sym
    ).first()
    auction_data: dict[str, Any] | None = None
    if (
        snap_row
        and snap_row.gap_pct is not None
        and (snap_row.auction_source != "mock" or settings.data_mode == "mock")
    ):
        auction_data = {
            "gap_pct": snap_row.gap_pct,
            "auction_volume": snap_row.auction_volume,
            "auction_amount": snap_row.auction_amount,
            "auction_amt_ratio": snap_row.auction_amt_ratio,
            "pre_drop_flag": snap_row.pre_drop_flag,
            "late_surge_flag": snap_row.late_surge_flag,
            "closing_auction_dev": snap_row.closing_auction_dev,
            "auction_tag": snap_row.auction_tag,
        }

    # Fetch up to 6 recent news items matching symbol/name/industry
    recent_news_rows = db.query(NewsItem).order_by(NewsItem.published_at.desc()).limit(40).all()
    related_news: list[dict[str, Any]] = []
    for n in recent_news_rows:
        haystack = f"{n.title} {n.content} {n.related_stocks_json} {n.related_sectors_json}"
        if (
            sym in haystack
            or (stock["name"] != sym and stock["name"] in haystack)
            or (stock.get("industry") and stock["industry"] in haystack)
        ):
            related_news.append(
                {
                    "title": n.title,
                    "sentiment": n.sentiment,
                    "impact_level": n.impact_level,
                    "summary": n.ai_summary or n.title,
                }
            )
            if len(related_news) >= 6:
                break

    dim_scores = _score_dimensions_quant(preset.key, tech, effective_flow, sentiment, auction_data, related_news)
    overall_score = _weighted_overall(dim_scores, weights)

    # Start from quantitative baseline; upgrade via LLM_REASONING_MODEL ONLY when allow_llm=True & configured
    result = _build_rule_fallback_result(
        stock=stock,
        strategy_preset=preset,
        weights=weights,
        dim_scores=dim_scores,
        overall_score=overall_score,
        tech=tech,
        flow=effective_flow,
        sentiment=sentiment,
        auction=auction_data,
        related_news=related_news,
    )

    if allow_llm and settings.llm_configured:
        context_payload = {
            "stock": stock,
            "strategy_profile": preset.key,
            "strategy_label": preset.label,
            "weights": weights,
            "latest_bar": tech["latest"],
            "technical_signals": tech["signals"],
            "quant_key_levels": tech["key_levels"],
            "capital_flow": effective_flow or {"note": "暂无实盘主力资金数据"},
            "auction_snapshot": auction_data or {"note": "暂无当日实盘竞价留档"},
            "market_sentiment": {
                "sentiment_score": sentiment["sentiment_score"],
                "sentiment_cycle": sentiment["sentiment_cycle"],
                "limit_up_count": sentiment["limit_up_count"],
                "limit_down_count": sentiment["limit_down_count"],
                "broken_board_rate": sentiment["broken_board_rate"],
                "max_consecutive_boards": sentiment["max_consecutive_boards"],
                "prev_limit_up_premium": sentiment["prev_limit_up_premium"],
                "data_source": sentiment.get("data_source", "unknown"),
            },
            "related_news": related_news,
            "baseline_dimension_scores": dim_scores,
        }
        schema_prompt = (
            f"{preset.system_prompt}\n"
            "请严格输出如下结构的JSON（概率之和必须等于100，严禁输出空泛套话，reasoning必须引用输入的具体数值；若某项输入注明暂无实盘数据则不得编造数字）：\n"
            '{"overall_score": 0-100, "signal_direction": "bullish|neutral|bearish", '
            '"dimension_scores": {"news": 0-100, "sentiment": 0-100, "capital": 0-100, "technical": 0-100}, '
            '"trend_scenarios": {"bullish": {"label":"乐观情景","probability":45,"target_range":"..","trigger_condition":"..","description":".."}, '
            '"neutral": {"label":"中性震荡","probability":35,"target_range":"..","trigger_condition":"..","description":".."}, '
            '"bearish": {"label":"悲观情景","probability":20,"target_range":"..","trigger_condition":"..","description":".."}}, '
            '"key_levels": {"support_levels":[0.0], "resistance_levels":[0.0], "invalidation_level":0.0}, '
            '"ai_summary": "一句核心结论", "reasoning": "引用具体数据的详尽推演"}'
        )
        llm_out = chat_json_with_retry(
            route="reasoning",
            system_prompt=schema_prompt,
            user_content=json.dumps(context_payload, ensure_ascii=False),
            temperature=0.2,
            retries=2,
        )
        if isinstance(llm_out, dict) and "overall_score" in llm_out and "reasoning" in llm_out:
            try:
                ds = llm_out.get("dimension_scores") or dim_scores
                norm_ds = {
                    k: round(max(0.0, min(100.0, float(ds.get(k, dim_scores[k])))), 1)
                    for k in ("news", "sentiment", "capital", "technical")
                }
                ov = round(max(0.0, min(100.0, float(llm_out["overall_score"]))), 1)
                direction = llm_out.get("signal_direction")
                if direction not in {"bullish", "neutral", "bearish"}:
                    direction = _direction_from_score(ov)
                result = {
                    **result,
                    "overall_score": ov,
                    "signal_direction": direction,
                    "dimension_scores": norm_ds,
                    "trend_scenarios": llm_out.get("trend_scenarios") or result["trend_scenarios"],
                    "key_levels": llm_out.get("key_levels") or result["key_levels"],
                    "reasoning": str(llm_out["reasoning"]),
                    "ai_summary": str(llm_out.get("ai_summary") or result["ai_summary"])[:300],
                    "analysis_mode": "llm",
                }
            except Exception as exc:
                logger.warning("LLM output validation failed, using quant fallback: %s", exc)

    metrics_snapshot = {
        "close": tech["latest"].get("close"),
        "pct_chg": tech["latest"].get("pct_chg"),
        "turnover_rate": tech["latest"].get("turnover_rate"),
        "vol_ratio": tech["latest"].get("vol_ratio"),
        "main_net_inflow": effective_flow.get("main_net_inflow") if effective_flow else None,
        "flow_data_status": flow_status,
        "auction": auction_data,
        "market_sentiment_score": sentiment.get("sentiment_score"),
        "sentiment_cycle": sentiment.get("sentiment_cycle"),
        "data_status": kline_status,
    }

    signal_id: int | None = None
    if persist_signal:
        now = now_shanghai()
        sig = StrategySignal(
            trade_date=td,
            created_at=now,
            symbol=sym,
            name=stock["name"],
            strategy_profile=preset.key,
            signal_source="ai_analysis",
            signal_direction=result["signal_direction"],
            overall_score=result["overall_score"],
            dimension_scores_json=json.dumps(result["dimension_scores"], ensure_ascii=False),
            weights_snapshot_json=json.dumps(weights, ensure_ascii=False),
            entry_basis=entry_basis if entry_basis in {"t_close", "t1_open"} else "t_close",
            status="pending",
            ai_summary=result["ai_summary"],
            ai_result_json=json.dumps(result, ensure_ascii=False),
            metrics_snapshot_json=json.dumps(metrics_snapshot, ensure_ascii=False),
        )
        db.add(sig)
        db.commit()
        db.refresh(sig)
        signal_id = sig.id

    return {
        "signal_id": signal_id,
        "trade_date": td.isoformat(),
        "stock": stock,
        "strategy_profile": preset.key,
        "strategy_label": preset.label,
        "data_status": kline_status,
        "metrics_snapshot": metrics_snapshot,
        **result,
    }


def generate_morning_auction_briefing(
    trade_date: date,
    market_stats: dict[str, Any],
    core_snapshots: list[dict[str, Any]],
) -> dict[str, Any]:
    """Generate 9:26 morning auction briefing via LLM_REASONING_MODEL or structured rule fallback."""
    regime = market_stats.get("market_auction_label", "良性分歧")
    surges = [s for s in core_snapshots if s.get("late_surge_flag")]
    drops = [s for s in core_snapshots if s.get("pre_drop_flag")]
    highlights = [
        f"{s['name']}({s['symbol']}): 竞价 {s['gap_pct']:+.2f}% [{s['auction_tag']}]"
        for s in core_snapshots
        if s.get("gap_pct") is not None
    ][:6]

    fallback = {
        "regime": regime,
        "summary_text": (
            f"【{trade_date.isoformat()} 9:26 早盘竞价快评】市场定性：{regime}。"
            f"昨日涨停平均溢价 {market_stats.get('prev_limit_up_avg_gap', 0):+.2f}%，"
            f"高开占比 {market_stats.get('high_open_ratio', 50):.1f}%（涨停 {market_stats.get('auction_limit_up_count', 0)} / 跌停 {market_stats.get('auction_limit_down_count', 0)}）。"
            f"核心池发现 {len(surges)} 只尾段抢筹标的、{len(drops)} 只 9:20 撤单诱多标的，开盘前 15 分钟重点观察承接量能。"
        ),
        "action_guidance": (
            "竞价一致性偏强，避免盲目追高前排一字延伸，优先聚焦换手分歧转一致核心。"
            if regime == "超预期一致"
            else "竞价恐慌情绪蔓延，严控开盘追高与接飞刀，等待冰点分歧承接确认。"
            if regime == "核按钮恐慌"
            else "良性分歧格局下，重点跟踪 9:23 后抢筹且竞价占昨额比适中（3%-10%）的活口标的，规避 9:20 撤单诱多品种。"
        ),
        "highlights": highlights,
        "risk_alerts": [
            f"{s['name']}({s['symbol']}) 触发 9:20 撤单诱多信号（9:15-9:20高点 {s.get('peak_915_920_pct', 0):+.2f}% -> 9:25 {s.get('gap_pct', 0):+.2f}%）"
            for s in drops
        ],
        "mode": "rule_fallback",
    }

    if not get_settings().llm_configured:
        return fallback

    sys_prompt = (
        "你是A股短线集合竞价交易总监。请在9:26根据全市场竞价数据与核心监控池明细，"
        '输出JSON：{"regime":"..","summary_text":"120字以内硬核简报","action_guidance":"开盘应对纪律",'
        '"highlights":["要点"],"risk_alerts":["风险提示"]}。必须引用具体数字。'
    )
    user_payload = {
        "trade_date": trade_date.isoformat(),
        "market_stats": market_stats,
        "core_snapshots": [
            {
                "symbol": s["symbol"],
                "name": s["name"],
                "gap_pct": s.get("gap_pct"),
                "auction_amt_ratio": s.get("auction_amt_ratio"),
                "pre_drop_flag": s.get("pre_drop_flag"),
                "late_surge_flag": s.get("late_surge_flag"),
                "auction_tag": s.get("auction_tag"),
            }
            for s in core_snapshots[:20]
        ],
    }
    llm_out = chat_json_with_retry(
        route="reasoning",
        system_prompt=sys_prompt,
        user_content=json.dumps(user_payload, ensure_ascii=False),
        temperature=0.2,
        retries=1,
    )
    if isinstance(llm_out, dict) and llm_out.get("summary_text"):
        return {**fallback, **llm_out, "mode": "llm"}
    return fallback
