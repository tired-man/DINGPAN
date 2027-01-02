"""Intraday price / pct_chg / vol_ratio anomaly alert engine with cooldown & multi-channel dispatch.

Supported notification channels:
- Web UI real-time push via WebSocket (`price_alert` event -> toast, Web Audio chime, desktop notification)
- WeCom / Enterprise WeChat Webhook (`WECHAT_WEBHOOK_URL`)
- Feishu / Lark Webhook (`FEISHU_WEBHOOK_URL`)
- Telegram Bot API (`TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHAT_ID`)
- Generic JSON Webhook (`GENERIC_WEBHOOK_URL`)
"""

from __future__ import annotations

import json
import logging
from datetime import timedelta
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.collectors.manager import collector_manager
from app.collectors.stock_directory import price_precision_for_symbol
from app.config import get_settings
from app.db.models import AlertEvent, PriceAlert
from app.timezone import now_shanghai, to_shanghai
from app.ws.manager import ws_manager

logger = logging.getLogger("dingpan.engines.alerts")

ALERT_TYPE_LABELS: dict[str, str] = {
    "price_above": "价格上破",
    "price_below": "价格跌破",
    "pct_above": "日内涨幅达标",
    "pct_below": "日内跌幅触发",
    "vol_ratio_above": "量比放量异动",
    "approaching_limit_up": "冲击涨停",
    "limit_up_sealed": "涨停封板",
    "seal_depleting": "涨停封单不足预警",
    "board_broken": "涨停炸板预警",
    "rocket_surge": "短线火箭急拉",
    "rapid_dive": "短线高台跳水",
    "block_buy": "主力大单主买",
}


def configured_webhook_channels() -> dict[str, bool]:
    s = get_settings()
    return {
        "wechat": bool(s.wechat_webhook_url.strip()),
        "feishu": bool(s.feishu_webhook_url.strip()),
        "telegram": bool(s.telegram_bot_token.strip() and s.telegram_chat_id.strip()),
        "generic": bool(s.generic_webhook_url.strip()),
    }


def dispatch_webhooks(title: str, message: str, meta: dict[str, Any] | None = None) -> list[str]:
    """Send alert notification to all configured webhook targets without ever raising."""
    s = get_settings()
    sent: list[str] = []
    full_text = f"【DINGPAN 盘中告警】{title}\n{message}"

    def _post(url: str, body: dict[str, Any], use_llm_proxy: bool = False) -> bool:
        proxy = (s.llm_proxy_url.strip() or None) if use_llm_proxy else None
        try:
            with httpx.Client(proxy=proxy, timeout=4.0, trust_env=False) as client:
                resp = client.post(url, json=body)
                return 200 <= resp.status_code < 300
        except Exception as exc:
            logger.warning("Alert webhook failed (%s): %s", url[:32], exc)
            return False

    if s.wechat_webhook_url.strip():
        if _post(s.wechat_webhook_url.strip(), {"msgtype": "text", "text": {"content": full_text}}):
            sent.append("wechat")

    if s.feishu_webhook_url.strip():
        if _post(s.feishu_webhook_url.strip(), {"msg_type": "text", "content": {"text": full_text}}):
            sent.append("feishu")

    if s.telegram_bot_token.strip() and s.telegram_chat_id.strip():
        tg_url = f"https://api.telegram.org/bot{s.telegram_bot_token.strip()}/sendMessage"
        if _post(tg_url, {"chat_id": s.telegram_chat_id.strip(), "text": full_text}, use_llm_proxy=True):
            sent.append("telegram")

    if s.generic_webhook_url.strip():
        if _post(
            s.generic_webhook_url.strip(),
            {"title": title, "message": message, "meta": meta or {}, "timestamp": now_shanghai().isoformat()},
        ):
            sent.append("generic")

    return sent


def check_rule_condition(rule: PriceAlert, quote: dict[str, Any]) -> tuple[bool, str]:
    """Evaluate a single PriceAlert rule (threshold or short-term board pattern) against a live quote dict."""
    from app.engines.short_term_engine import compute_quote_board_metrics

    price = float(quote.get("price") or 0.0)
    pct = float(quote.get("pct_chg") or 0.0)
    vol_ratio = float(quote.get("vol_ratio") or 0.0)
    if price <= 0:
        return False, ""

    prec = price_precision_for_symbol(rule.symbol)
    t = rule.alert_type
    th = float(rule.threshold)
    name = rule.name or quote.get("name") or rule.symbol

    if t == "price_above" and price >= th:
        return True, f"{name}({rule.symbol}) 现价 {price:.{prec}f} 突破目标价 {th:.{prec}f}（{pct:+.2f}%）"
    if t == "price_below" and price <= th:
        return True, f"{name}({rule.symbol}) 现价 {price:.{prec}f} 跌破预警价 {th:.{prec}f}（{pct:+.2f}%）"
    if t == "pct_above" and pct >= th:
        return True, f"{name}({rule.symbol}) 日内涨幅 {pct:+.2f}% 达到阈值 ≥{th:+.2f}%（现价 {price:.{prec}f}）"
    if t == "pct_below" and pct <= th:
        return True, f"{name}({rule.symbol}) 日内跌幅 {pct:+.2f}% 触发阈值 ≤{th:+.2f}%（现价 {price:.{prec}f}）"
    if t == "vol_ratio_above" and vol_ratio >= th:
        return True, f"{name}({rule.symbol}) 量比 {vol_ratio:.2f} 突破 {th:.2f}（现价 {price:.{prec}f}，{pct:+.2f}%）"

    # Short-term board & order-flow rule types
    bm = compute_quote_board_metrics({**quote, "symbol": rule.symbol, "name": name})
    up_p = bm["limit_up_price"]
    if t == "approaching_limit_up" and up_p and bm["dist_to_limit_up_pct"] is not None:
        gap_th = th if th > 0 else 1.5
        if 0.0 < bm["dist_to_limit_up_pct"] <= gap_th and not bm["is_limit_up"]:
            return True, f"{name}({rule.symbol}) 冲击涨停！现价 {price:.{prec}f}，距涨停 {up_p:.{prec}f} 仅 {bm['dist_to_limit_up_pct']:.2f}%"
    if t == "limit_up_sealed" and bm["is_limit_up"] and bm["seal_amount"] > 0:
        return True, f"{name}({rule.symbol}) 已封死涨停 {price:.{prec}f}（买一封单 {bm['seal_amount'] / 1e4:.0f}万）"
    if t == "seal_depleting" and bm["is_limit_up"]:
        warn_wan = th if th > 0 else 1500.0
        if 0 <= bm["seal_amount"] < warn_wan * 10000.0:
            return True, f"{name}({rule.symbol}) 涨停封单不足 {warn_wan:.0f}万（仅剩 {bm['seal_amount'] / 1e4:.0f}万），警惕炸板！"
    if t == "board_broken" and bm["is_broken_board"]:
        return True, f"{name}({rule.symbol}) 涨停炸板！现价回落至 {price:.{prec}f}（{pct:+.2f}%）"
    if t == "block_buy":
        min_wan = th if th > 0 else 100.0
        for tk in reversed((quote.get("ticks") or [])[-10:]):
            if str(tk.get("side") or "").upper() == "B" and float(tk.get("amount") or 0.0) >= min_wan * 10000.0:
                return True, f"{name}({rule.symbol}) 出现主力大单主买 {float(tk['amount']) / 1e4:.0f}万（现价 {price:.{prec}f}）"
    return False, ""


def evaluate_active_alerts(
    db: Session,
    quotes_override: dict[str, dict[str, Any]] | None = None,
    broadcast: bool = True,
) -> list[dict[str, Any]]:
    """Evaluate all enabled PriceAlerts respecting cooldown windows and dispatch triggered alerts."""
    rules = db.scalars(select(PriceAlert).where(PriceAlert.enabled.is_(True))).all()
    if not rules:
        return []

    now = now_shanghai()
    due_rules: list[PriceAlert] = []
    for r in rules:
        if r.last_triggered_at is not None:
            last_t = to_shanghai(r.last_triggered_at)
            if last_t and (now - last_t) < timedelta(minutes=max(1, r.cooldown_minutes)):
                continue
        due_rules.append(r)

    if not due_rules:
        return []

    if quotes_override is not None:
        q_map = quotes_override
    else:
        syms = list({r.symbol for r in due_rules})
        quotes, status = collector_manager.get_batch_quotes(syms, force_live=False)
        if status == "Mock" and get_settings().data_mode != "mock":
            # Never fire false real-world webhook alerts on Mock fallback data
            return []
        q_map = {q["symbol"]: q for q in quotes}

    triggered_events: list[dict[str, Any]] = []
    for r in due_rules:
        q = q_map.get(r.symbol)
        if not q:
            continue
        hit, msg = check_rule_condition(r, q)
        if not hit:
            continue

        if r.note:
            msg = f"{msg} · 备注：{r.note}"

        channels = json.loads(r.channels_json or '["web","webhook"]')
        notified: list[str] = []
        if "web" in channels:
            notified.append("web")
        if "webhook" in channels:
            notified.extend(
                dispatch_webhooks(
                    title=f"{r.name or r.symbol} {ALERT_TYPE_LABELS.get(r.alert_type, r.alert_type)}",
                    message=msg,
                    meta={"symbol": r.symbol, "price": q.get("price"), "pct_chg": q.get("pct_chg")},
                )
            )

        ev = AlertEvent(
            alert_id=r.id,
            symbol=r.symbol,
            name=r.name or q.get("name") or r.symbol,
            alert_type=r.alert_type,
            message=msg,
            trigger_price=float(q.get("price") or 0.0),
            trigger_pct=float(q.get("pct_chg") or 0.0),
            channels_notified_json=json.dumps(notified, ensure_ascii=False),
            triggered_at=now,
        )
        r.last_triggered_at = now
        db.add(ev)
        db.flush()

        payload = {
            "id": ev.id,
            "alert_id": r.id,
            "symbol": ev.symbol,
            "name": ev.name,
            "alert_type": ev.alert_type,
            "message": ev.message,
            "trigger_price": ev.trigger_price,
            "trigger_pct": ev.trigger_pct,
            "channels_notified": notified,
            "triggered_at": now.isoformat(),
        }
        triggered_events.append(payload)
        if broadcast and "web" in channels:
            ws_manager.broadcast_threadsafe("price_alert", payload)

    if triggered_events:
        db.commit()
    return triggered_events
