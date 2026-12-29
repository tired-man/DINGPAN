"""Reserved Tushare Pro HTTP adapter (enabled when TUSHARE_TOKEN is configured).

Supports:
- `stk_auction`: 9:26-9:29 current-day opening call auction data
- `stk_auction_o`: post-market historical opening call auction data
- `stk_auction_c`: post-market historical closing call auction data
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Any

import httpx

from app.collectors.stock_directory import infer_market
from app.config import get_settings

logger = logging.getLogger("dingpan.collectors.tushare")
TUSHARE_API_URL = "https://api.tushare.pro"


def to_ts_code(symbol: str) -> str:
    mkt = infer_market(symbol)
    return f"{symbol.strip()}.{mkt}"


class TushareProAdapter:
    """Lightweight Tushare Pro adapter using isolated DATA_PROXY_URL httpx client."""

    name = "tushare"

    def __init__(self, token: str | None = None):
        self._token_override = token

    @property
    def token(self) -> str:
        return (self._token_override if self._token_override is not None else get_settings().tushare_token).strip()

    @property
    def enabled(self) -> bool:
        return bool(self.token)

    def _post(self, api_name: str, params: dict[str, Any], fields: str = "") -> list[dict[str, Any]]:
        if not self.enabled:
            return []
        proxy = get_settings().data_proxy_url.strip() or None
        payload = {
            "api_name": api_name,
            "token": self.token,
            "params": params,
            "fields": fields,
        }
        with httpx.Client(proxy=proxy, timeout=15.0, trust_env=False) as client:
            resp = client.post(TUSHARE_API_URL, json=payload)
            resp.raise_for_status()
            body = resp.json()
        if body.get("code") != 0:
            raise RuntimeError(f"Tushare {api_name} error: {body.get('msg')}")
        data = body.get("data") or {}
        cols = data.get("fields") or []
        items = data.get("items") or []
        return [dict(zip(cols, row)) for row in items]

    def fetch_live_open_auction(self, trade_date: date, symbol: str | None = None) -> list[dict[str, Any]]:
        """Call Tushare `stk_auction` (9:26-9:29 current-day opening auction)."""
        params: dict[str, Any] = {"trade_date": trade_date.strftime("%Y%m%d")}
        if symbol:
            params["ts_code"] = to_ts_code(symbol)
        return self._post("stk_auction", params)

    def fetch_historical_open_auction(self, trade_date: date, symbol: str | None = None) -> list[dict[str, Any]]:
        """Call Tushare `stk_auction_o` to backfill historical opening auction metrics."""
        params: dict[str, Any] = {"trade_date": trade_date.strftime("%Y%m%d")}
        if symbol:
            params["ts_code"] = to_ts_code(symbol)
        return self._post("stk_auction_o", params)

    def fetch_historical_close_auction(self, trade_date: date, symbol: str | None = None) -> list[dict[str, Any]]:
        """Call Tushare `stk_auction_c` to backfill historical closing auction metrics."""
        params: dict[str, Any] = {"trade_date": trade_date.strftime("%Y%m%d")}
        if symbol:
            params["ts_code"] = to_ts_code(symbol)
        return self._post("stk_auction_c", params)
