"""Fast, lightweight Tencent / Sina market data adapter for A-shares and SH/SZ ETFs.

Why this adapter exists alongside AKShare & TDX:
- Zero heavy startup imports (uses only `httpx` + stdlib).
- Works globally (including overseas Cloud Run regions where EastMoney WAF throttles).
- Natively supports BOTH A-share equities (`sh600519`, `sz300750`, `bj835185`) AND
  all Shanghai / Shenzhen ETFs (`sh588710`, `sh510300`, `sz159915`) with 3-decimal pricing
  and exact official exchange Chinese names.
- Strictly honors `DATA_PROXY_URL` (`trust_env=False`) so it never leaks into LLM traffic.
"""

from __future__ import annotations

import logging
import re
from datetime import date
from typing import Any

import httpx

from app.collectors.base import MarketDataAdapter
from app.collectors.stock_directory import (
    infer_market,
    is_etf_symbol,
    limit_pct_for_symbol,
    price_precision_for_symbol,
)
from app.config import get_settings

logger = logging.getLogger("dingpan.collectors.tencent")

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "*/*",
}

_QT_LINE_RE = re.compile(r'v_([a-z]{2}\d{6})="([^"]*)"')
_SINA_LINE_RE = re.compile(r'hq_str_([a-z]{2}\d{6})="([^"]*)"')


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        if val is None:
            return default
        s = str(val).strip().replace("%", "").replace(",", "")
        if not s or s == "-":
            return default
        return float(s)
    except (ValueError, TypeError):
        return default


def _decode_cn_response(raw: bytes) -> str:
    for enc in ("gbk", "gb18030", "utf-8"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="ignore")


def to_tencent_symbol(symbol: str, market: str | None = None) -> str:
    """Convert a 6-digit code into Tencent/Sina prefixed code (`sh588710`, `sz300750`, `bj835185`)."""
    sym = symbol.strip()
    if len(sym) == 8 and sym[:2].lower() in {"sh", "sz", "bj"}:
        return sym.lower()
    mkt = (market or infer_market(sym)).strip().lower()
    return f"{mkt}{sym}"


def parse_tencent_quote_text(text: str) -> dict[str, dict[str, Any]]:
    """Parse one or more `v_sh588710="...";` lines from qt.gtimg.cn into structured quote dicts."""
    parsed: dict[str, dict[str, Any]] = {}
    for match in _QT_LINE_RE.finditer(text):
        tc_code = match.group(1).lower()
        body = match.group(2)
        if not body:
            continue
        fields = body.split("~")
        if len(fields) < 38:
            continue

        market = tc_code[:2].upper()
        sym = fields[2].strip() or tc_code[2:]
        name = fields[1].strip()
        if not name:
            continue

        prec = price_precision_for_symbol(sym)
        price = round(_safe_float(fields[3]), prec)
        pre_close = round(_safe_float(fields[4]), prec)
        open_p = round(_safe_float(fields[5]), prec)
        high_p = round(_safe_float(fields[33]), prec)
        low_p = round(_safe_float(fields[34]), prec)
        change = round(_safe_float(fields[31]), prec)
        pct_chg = round(_safe_float(fields[32]), 2)
        volume = _safe_float(fields[36] if len(fields) > 36 and fields[36] else fields[6])
        outer_vol = _safe_float(fields[7]) if len(fields) > 7 else 0.0
        inner_vol = _safe_float(fields[8]) if len(fields) > 8 else 0.0
        # Tencent field[37] is turnover amount in 万元 (10,000 RMB)
        amount_wan = _safe_float(fields[37])
        amount = round(amount_wan * 10000.0, 2)
        turnover_rate = round(_safe_float(fields[38]) if len(fields) > 38 else 0.0, 2)
        pe_ttm = round(_safe_float(fields[39]) if len(fields) > 39 else 0.0, 2)
        amplitude = round(_safe_float(fields[43]) if len(fields) > 43 else 0.0, 2)
        float_mv = round(_safe_float(fields[44]) if len(fields) > 44 else 0.0, 2)  # 亿元
        total_mv = round(_safe_float(fields[45]) if len(fields) > 45 else 0.0, 2)  # 亿元
        vol_ratio = round(_safe_float(fields[49]) if len(fields) > 49 else 0.0, 2)

        # Complete 5-level bids (indices 9..18) and asks (indices 19..28)
        bids: list[dict[str, Any]] = []
        asks: list[dict[str, Any]] = []
        for lvl in range(5):
            bp = round(_safe_float(fields[9 + lvl * 2]), prec) if len(fields) > 10 + lvl * 2 else 0.0
            bv = _safe_float(fields[10 + lvl * 2]) if len(fields) > 10 + lvl * 2 else 0.0
            ap = round(_safe_float(fields[19 + lvl * 2]), prec) if len(fields) > 20 + lvl * 2 else 0.0
            av = _safe_float(fields[20 + lvl * 2]) if len(fields) > 20 + lvl * 2 else 0.0
            bids.append({"level": lvl + 1, "price": bp, "volume": bv})
            asks.append({"level": lvl + 1, "price": ap, "volume": av})

        bid_sum = sum(x["volume"] for x in bids)
        ask_sum = sum(x["volume"] for x in asks)
        bid_ask_diff = round(bid_sum - ask_sum, 2)
        bid_ask_ratio = round(bid_ask_diff / (bid_sum + ask_sum) * 100.0, 2) if (bid_sum + ask_sum) > 0 else 0.0

        # Parse embedded recent ticks from field[29]: e.g. "14:59:57/12.34/100/B/123400/1234|..."
        ticks: list[dict[str, Any]] = []
        raw_ticks = fields[29].strip() if len(fields) > 29 else ""
        if raw_ticks and "/" in raw_ticks:
            for seg in raw_ticks.split("|"):
                parts = seg.split("/")
                if len(parts) >= 4:
                    t_price = round(_safe_float(parts[1]), prec)
                    t_vol = _safe_float(parts[2])
                    t_side = parts[3].strip().upper() if parts[3].strip() else "M"
                    t_amt = _safe_float(parts[4]) if len(parts) > 4 else round(t_price * t_vol * 100.0, 2)
                    if t_price > 0:
                        ticks.append(
                            {
                                "time": parts[0].strip()[:8],
                                "price": t_price,
                                "volume": t_vol,
                                "amount": t_amt,
                                "side": t_side if t_side in {"B", "S", "M"} else "M",
                            }
                        )

        parsed[tc_code] = {
            "symbol": sym,
            "name": name,
            "market": market,
            "price": price,
            "pre_close": pre_close,
            "open": open_p,
            "high": high_p,
            "low": low_p,
            "change": change,
            "pct_chg": pct_chg,
            "volume": volume,
            "amount": amount,
            "turnover_rate": turnover_rate,
            "amplitude": amplitude,
            "vol_ratio": vol_ratio,
            "outer_vol": outer_vol,
            "inner_vol": inner_vol,
            "pe_ttm": pe_ttm,
            "float_mv": float_mv,
            "total_mv": total_mv,
            "bids": bids,
            "asks": asks,
            "bid1": bids[0]["price"],
            "bid1_vol": bids[0]["volume"],
            "ask1": asks[0]["price"],
            "ask1_vol": asks[0]["volume"],
            "bid_ask_diff": bid_ask_diff,
            "bid_ask_ratio": bid_ask_ratio,
            "ticks": ticks,
            "timestamp": fields[30].strip() if len(fields) > 30 else "",
            "data_source": "tencent_qt",
        }
    return parsed


def parse_sina_quote_text(text: str) -> dict[str, dict[str, Any]]:
    """Parse `var hq_str_sh588710="...";` lines from hq.sinajs.cn."""
    parsed: dict[str, dict[str, Any]] = {}
    for match in _SINA_LINE_RE.finditer(text):
        tc_code = match.group(1).lower()
        body = match.group(2)
        if not body:
            continue
        fields = body.split(",")
        if len(fields) < 32:
            continue
        market = tc_code[:2].upper()
        sym = tc_code[2:]
        name = fields[0].strip()
        if not name:
            continue
        prec = price_precision_for_symbol(sym)
        open_p = round(_safe_float(fields[1]), prec)
        pre_close = round(_safe_float(fields[2]), prec)
        price = round(_safe_float(fields[3]), prec)
        high_p = round(_safe_float(fields[4]), prec)
        low_p = round(_safe_float(fields[5]), prec)
        # Sina volume is in shares; convert to hands (100 shares)
        volume = round(_safe_float(fields[8]) / 100.0, 2)
        amount = round(_safe_float(fields[9]), 2)
        change = round(price - pre_close, prec) if pre_close > 0 else 0.0
        pct_chg = round((price / pre_close - 1.0) * 100.0, 2) if pre_close > 0 else 0.0
        amplitude = round((high_p - low_p) / pre_close * 100.0, 2) if pre_close > 0 else 0.0
        bids = [
            {
                "level": lvl + 1,
                "price": round(_safe_float(fields[11 + lvl * 2]), prec),
                "volume": round(_safe_float(fields[10 + lvl * 2]) / 100.0, 2),
            }
            for lvl in range(5)
        ]
        asks = [
            {
                "level": lvl + 1,
                "price": round(_safe_float(fields[21 + lvl * 2]), prec),
                "volume": round(_safe_float(fields[20 + lvl * 2]) / 100.0, 2),
            }
            for lvl in range(5)
        ]
        bid_sum = sum(x["volume"] for x in bids)
        ask_sum = sum(x["volume"] for x in asks)
        bid_ask_diff = round(bid_sum - ask_sum, 2)
        bid_ask_ratio = round(bid_ask_diff / (bid_sum + ask_sum) * 100.0, 2) if (bid_sum + ask_sum) > 0 else 0.0
        parsed[tc_code] = {
            "symbol": sym,
            "name": name,
            "market": market,
            "price": price,
            "pre_close": pre_close,
            "open": open_p,
            "high": high_p,
            "low": low_p,
            "change": change,
            "pct_chg": pct_chg,
            "volume": volume,
            "amount": amount,
            "turnover_rate": 0.0,
            "amplitude": amplitude,
            "vol_ratio": 0.0,
            "outer_vol": 0.0,
            "inner_vol": 0.0,
            "bids": bids,
            "asks": asks,
            "bid1": bids[0]["price"],
            "bid1_vol": bids[0]["volume"],
            "ask1": asks[0]["price"],
            "ask1_vol": asks[0]["volume"],
            "bid_ask_diff": bid_ask_diff,
            "bid_ask_ratio": bid_ask_ratio,
            "ticks": [],
            "timestamp": f"{fields[30]} {fields[31]}".strip(),
            "data_source": "sina_hq",
        }
    return parsed


def parse_tencent_kline_payload(
    payload: dict[str, Any],
    symbol: str,
    period: str = "daily",
    tc_code: str | None = None,
    hfq_payload: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """Parse Tencent `fqkline/get` JSON payload into normalized OHLCV bars + optional resolved stock info.

    Tencent kline bar order is strictly: `[date, open, close, high, low, volume, ...]`.
    """
    sym = symbol.strip()
    tc = tc_code or to_tencent_symbol(sym)
    data_root = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data_root, dict):
        return [], None

    stock_node = data_root.get(tc)
    if not isinstance(stock_node, dict):
        # Handle fallback when market prefix differed
        for k, v in data_root.items():
            if isinstance(v, dict) and k.lower().endswith(sym):
                tc = k.lower()
                stock_node = v
                break
    if not isinstance(stock_node, dict):
        return [], None

    # Extract official name and latest snapshot from embedded `qt` block if present
    resolved_info: dict[str, Any] | None = None
    latest_qt_amount = 0.0
    latest_qt_turnover = 0.0
    latest_qt_date = ""
    qt_block = stock_node.get("qt")
    if isinstance(qt_block, dict):
        qt_arr = qt_block.get(tc)
        if isinstance(qt_arr, list) and len(qt_arr) >= 38:
            qt_name = str(qt_arr[1]).strip()
            if qt_name:
                resolved_info = {
                    "symbol": sym,
                    "name": qt_name,
                    "market": tc[:2].upper(),
                    "industry": "ETF基金" if is_etf_symbol(sym) else "",
                }
            latest_qt_amount = round(_safe_float(qt_arr[37]) * 10000.0, 2)
            latest_qt_turnover = round(_safe_float(qt_arr[38]) if len(qt_arr) > 38 else 0.0, 2)
            ts = str(qt_arr[30]).strip() if len(qt_arr) > 30 else ""
            if len(ts) >= 8 and ts[:8].isdigit():
                latest_qt_date = f"{ts[:4]}-{ts[4:6]}-{ts[6:8]}"

    p_map = {"daily": "day", "weekly": "week", "monthly": "month"}
    p_key = p_map.get(period, "day")
    raw_rows = (
        stock_node.get(p_key)
        or stock_node.get(f"qfq{p_key}")
        or stock_node.get(f"hfq{p_key}")
        or []
    )
    if not isinstance(raw_rows, list) or not raw_rows:
        return [], resolved_info

    # Optional HFQ lookup map
    hfq_map: dict[str, tuple[float, float, float, float]] = {}
    if isinstance(hfq_payload, dict):
        h_root = hfq_payload.get("data")
        if isinstance(h_root, dict) and isinstance(h_root.get(tc), dict):
            h_node = h_root[tc]
            h_rows = h_node.get(f"hfq{p_key}") or h_node.get(p_key) or []
            for hr in h_rows:
                if isinstance(hr, list) and len(hr) >= 5:
                    dkey = str(hr[0])[:10]
                    # [date, open, close, high, low, ...]
                    hfq_map[dkey] = (
                        _safe_float(hr[1]),
                        _safe_float(hr[3]),
                        _safe_float(hr[4]),
                        _safe_float(hr[2]),
                    )

    stock_name = resolved_info["name"] if resolved_info else sym
    limit_pct = limit_pct_for_symbol(sym, stock_name)
    prec = price_precision_for_symbol(sym)
    max_r = limit_pct / 100.0

    bars: list[dict[str, Any]] = []
    prev_close: float | None = None

    for row in raw_rows:
        if not isinstance(row, list) or len(row) < 6:
            continue
        dkey = str(row[0]).strip()[:10]
        if len(dkey) != 10:
            continue
        open_p = round(_safe_float(row[1]), prec)
        close_p = round(_safe_float(row[2]), prec)
        high_p = round(_safe_float(row[3]), prec)
        low_p = round(_safe_float(row[4]), prec)
        vol = round(_safe_float(row[5]), 2)
        if close_p <= 0:
            continue

        if prev_close is None:
            prev_close = open_p if open_p > 0 else close_p

        pct_chg = round((close_p / prev_close - 1.0) * 100.0, 2) if prev_close > 0 else 0.0
        amplitude = round((high_p - low_p) / prev_close * 100.0, 2) if prev_close > 0 else 0.0

        # Estimate amount from avg price * volume * 100 (or exact qt amount on latest day)
        avg_p = (open_p + high_p + low_p + close_p) / 4.0
        amount = round(vol * 100.0 * avg_p, 2)
        turnover_rate = 0.0
        if len(row) >= 8 and isinstance(row[7], (int, float, str)):
            maybe_tr = _safe_float(row[7], -1.0)
            if 0.0 <= maybe_tr <= 100.0:
                turnover_rate = round(maybe_tr, 2)
        if len(row) >= 9 and isinstance(row[8], (int, float, str)):
            maybe_amt = _safe_float(row[8], -1.0)
            if maybe_amt > 0:
                amount = round(maybe_amt * 10000.0, 2)
        if dkey == latest_qt_date and latest_qt_amount > 0:
            amount = latest_qt_amount
            if latest_qt_turnover > 0:
                turnover_rate = latest_qt_turnover

        hfq_vals = hfq_map.get(dkey, (open_p, high_p, low_p, close_p))
        adj_factor = round(hfq_vals[3] / close_p, 6) if close_p > 0 else 1.0
        limit_up_p = round(prev_close * (1.0 + max_r - 0.002), prec)
        limit_down_p = round(prev_close * (1.0 - max_r + 0.002), prec)

        bars.append(
            {
                "trade_date": dkey,
                "symbol": sym,
                "name": stock_name,
                "open": open_p,
                "high": high_p,
                "low": low_p,
                "close": close_p,
                "pre_close": round(prev_close, prec),
                "pct_chg": pct_chg,
                "volume": vol,
                "amount": amount,
                "turnover_rate": turnover_rate,
                "amplitude": amplitude,
                "adj_factor": adj_factor,
                "hfq_open": round(hfq_vals[0], 4),
                "hfq_high": round(hfq_vals[1], 4),
                "hfq_low": round(hfq_vals[2], 4),
                "hfq_close": round(hfq_vals[3], 4),
                "is_limit_up": close_p >= limit_up_p and prev_close > 0,
                "is_limit_down": close_p <= limit_down_p and prev_close > 0,
                "is_broken_board": high_p >= limit_up_p and close_p < limit_up_p and prev_close > 0,
                "is_one_word_board": open_p == high_p == low_p == close_p and close_p >= limit_up_p,
                "is_suspended": vol <= 0,
            }
        )
        prev_close = close_p

    return bars, resolved_info


class _PooledClientLease:
    """Context manager leasing a shared thread-safe keep-alive httpx.Client without closing it on exit."""

    def __init__(self, adapter: TencentSinaAdapter, client: httpx.Client, proxy_key: str) -> None:
        self._adapter = adapter
        self._client = client
        self._proxy_key = proxy_key

    def __enter__(self) -> httpx.Client:
        return self._client

    def __exit__(self, exc_type, _exc, _tb) -> bool:
        if exc_type is not None and issubclass(exc_type, httpx.TransportError):
            self._adapter._reset_pool(self._proxy_key)
        return False


class TencentSinaAdapter(MarketDataAdapter):
    """Lightweight global A-share + ETF adapter using Tencent qt/fqkline & Sina fallback."""

    name = "tencent"

    def __init__(self) -> None:
        import threading

        self.resolved_names: dict[str, dict[str, Any]] = {}
        self._pool_lock = threading.Lock()
        self._pools: dict[str, httpx.Client] = {}

    def _reset_pool(self, proxy_key: str) -> None:
        with self._pool_lock:
            old = self._pools.pop(proxy_key, None)
        if old is not None:
            try:
                old.close()
            except Exception:
                pass

    def _client(self, timeout: float = 4.5) -> _PooledClientLease:
        proxy = get_settings().data_proxy_url.strip() or None
        proxy_key = f"{proxy or 'direct'}:{timeout:.1f}"
        with self._pool_lock:
            client = self._pools.get(proxy_key)
            if client is None or client.is_closed:
                client = httpx.Client(
                    proxy=proxy,
                    timeout=timeout,
                    headers=_HEADERS,
                    trust_env=False,
                    follow_redirects=True,
                    limits=httpx.Limits(
                        max_keepalive_connections=24,
                        max_connections=48,
                        keepalive_expiry=30.0,
                    ),
                )
                self._pools[proxy_key] = client
        return _PooledClientLease(self, client, proxy_key)

    def fetch_quote(self, symbol: str) -> dict[str, Any]:
        sym = symbol.strip()
        tc = to_tencent_symbol(sym)
        with self._client() as client:
            resp = client.get(f"https://qt.gtimg.cn/q={tc}")
            resp.raise_for_status()
            parsed = parse_tencent_quote_text(_decode_cn_response(resp.content))
            if tc in parsed and parsed[tc]["price"] > 0:
                q = parsed[tc]
                self.resolved_names[sym] = {
                    "symbol": sym,
                    "name": q["name"],
                    "market": q["market"],
                    "industry": "ETF基金" if is_etf_symbol(sym) else "",
                }
                return q

            # Fallback to Sina HQ
            s_resp = client.get(
                f"https://hq.sinajs.cn/list={tc}",
                headers={**_HEADERS, "Referer": "https://finance.sina.com.cn"},
            )
            s_resp.raise_for_status()
            s_parsed = parse_sina_quote_text(_decode_cn_response(s_resp.content))
            if tc in s_parsed and s_parsed[tc]["price"] > 0:
                q = s_parsed[tc]
                self.resolved_names[sym] = {
                    "symbol": sym,
                    "name": q["name"],
                    "market": q["market"],
                    "industry": "ETF基金" if is_etf_symbol(sym) else "",
                }
                return q

        raise RuntimeError(f"Tencent/Sina quote unavailable for {tc}")

    def resolve_stock_info(self, symbol: str) -> dict[str, Any] | None:
        sym = symbol.strip()
        if sym in self.resolved_names:
            return self.resolved_names[sym]
        try:
            q = self.fetch_quote(sym)
            return {
                "symbol": sym,
                "name": q["name"],
                "market": q["market"],
                "industry": "ETF基金" if is_etf_symbol(sym) else "",
            }
        except Exception as exc:
            logger.debug("Tencent resolve_stock_info failed for %s: %s", sym, exc)
            return None

    def fetch_indices(self) -> list[dict[str, Any]]:
        specs = [
            ("sh000001", "000001", "上证指数"),
            ("sz399001", "399001", "深证成指"),
            ("sz399006", "399006", "创业板指"),
            ("sh000688", "000688", "科创50"),
            ("sh000300", "000300", "沪深300"),
        ]
        codes = ",".join(tc for tc, _, _ in specs)
        with self._client() as client:
            resp = client.get(f"https://qt.gtimg.cn/q={codes}")
            resp.raise_for_status()
            parsed = parse_tencent_quote_text(_decode_cn_response(resp.content))

        results: list[dict[str, Any]] = []
        for tc, sym, fallback_name in specs:
            item = parsed.get(tc)
            if not item or item["price"] <= 0:
                continue
            results.append(
                {
                    "symbol": sym,
                    "name": item["name"] or fallback_name,
                    "price": round(item["price"], 2),
                    "change": round(item["change"], 2),
                    "pct_chg": round(item["pct_chg"], 2),
                    "amount": item["amount"],
                }
            )
        if not results:
            raise RuntimeError("Tencent returned empty index quotes")
        return results

    def fetch_batch_quotes(self, symbols: list[str]) -> list[dict[str, Any]]:
        """Fetch live quotes + 5-level books for up to 60 symbols per single HTTP request."""
        cleaned = list(dict.fromkeys(s.strip() for s in symbols if s and len(s.strip()) == 6 and s.strip().isdigit()))
        if not cleaned:
            return []
        out: list[dict[str, Any]] = []
        with self._client(timeout=5.0) as client:
            for i in range(0, len(cleaned), 60):
                chunk = cleaned[i : i + 60]
                tc_map = {to_tencent_symbol(s): s for s in chunk}
                codes = ",".join(tc_map.keys())
                resp = client.get(f"https://qt.gtimg.cn/q={codes}")
                resp.raise_for_status()
                parsed = parse_tencent_quote_text(_decode_cn_response(resp.content))
                for tc, sym in tc_map.items():
                    q = parsed.get(tc)
                    if q and q["price"] > 0:
                        self.resolved_names[sym] = {
                            "symbol": sym,
                            "name": q["name"],
                            "market": q["market"],
                            "industry": "ETF基金" if is_etf_symbol(sym) else "",
                        }
                        out.append(q)
        if not out:
            raise RuntimeError("Tencent batch quotes returned 0 items")
        return out

    def fetch_intraday_minute(self, symbol: str) -> dict[str, Any]:
        """Fetch today's 1-minute time-sharing data + VWAP from web.ifzq.gtimg.cn."""
        sym = symbol.strip()
        tc = to_tencent_symbol(sym)
        prec = price_precision_for_symbol(sym)
        with self._client(timeout=5.0) as client:
            resp = client.get(f"https://web.ifzq.gtimg.cn/appstock/app/minute/query?code={tc}")
            resp.raise_for_status()
            payload = resp.json()
        return parse_tencent_minute_payload(payload, symbol=sym, tc_code=tc, precision=prec)

    def fetch_order_book(self, symbol: str) -> dict[str, Any]:
        return self.fetch_quote(symbol)

    def fetch_kline(
        self,
        symbol: str,
        period: str = "daily",
        count: int = 120,
        adjust: str = "qfq",
    ) -> list[dict[str, Any]]:
        sym = symbol.strip()
        tc = to_tencent_symbol(sym)

        # Intraday minute K-lines: 5m / 15m / 30m / 60m
        if period in {"5m", "15m", "30m", "60m"}:
            m_key = f"m{period[:-1]}"
            req_count = min(max(count, 40), 320)
            with self._client(timeout=5.5) as client:
                url = f"https://ifzq.gtimg.cn/appstock/app/kline/mkline?param={tc},{m_key},,{req_count}"
                resp = client.get(url)
                resp.raise_for_status()
                raw_json = resp.json()
            bars, resolved = parse_tencent_min_kline_payload(
                raw_json, symbol=sym, period=period, tc_code=tc
            )
            if resolved and resolved.get("name"):
                self.resolved_names[sym] = resolved
            if not bars:
                raise RuntimeError(f"Tencent minute K-line returned empty bars for {tc} {period}")
            return bars[-count:]

        p_map = {"daily": "day", "weekly": "week", "monthly": "month"}
        p_key = p_map.get(period, "day")
        req_count = max(count, 60)
        adj_param = adjust if adjust in {"qfq", "hfq"} else ""

        with self._client(timeout=5.5) as client:
            primary_url = (
                f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
                f"?param={tc},{p_key},,,{req_count},{adj_param}"
            )
            resp = client.get(primary_url)
            resp.raise_for_status()
            raw_json = resp.json()

            hfq_json: dict[str, Any] | None = None
            if period == "daily" and adj_param != "hfq" and not is_etf_symbol(sym):
                try:
                    hfq_url = (
                        f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
                        f"?param={tc},{p_key},,,{req_count},hfq"
                    )
                    h_resp = client.get(hfq_url)
                    if h_resp.status_code == 200:
                        hfq_json = h_resp.json()
                except Exception as exc:
                    logger.debug("Tencent HFQ optional fetch skipped for %s: %s", tc, exc)
            elif adj_param == "hfq":
                hfq_json = raw_json

        bars, resolved = parse_tencent_kline_payload(
            raw_json, symbol=sym, period=period, tc_code=tc, hfq_payload=hfq_json
        )
        if resolved and resolved.get("name"):
            self.resolved_names[sym] = resolved
        if not bars:
            raise RuntimeError(f"Tencent K-line returned empty bars for {tc}")
        return bars[-count:]

    def fetch_core_bid_ask(self, symbol: str) -> dict[str, Any] | None:
        return self.fetch_order_book(symbol)

    # Endpoints below are not served by Tencent qt/fqkline directly -> raise so manager falls back to AKShare/TDX
    def fetch_market_breadth(self) -> dict[str, Any]:
        raise NotImplementedError("Market breadth uses AKShare/TDX")

    def fetch_news(self, limit: int = 30) -> list[dict[str, Any]]:
        raise NotImplementedError("News uses AKShare CLS")

    def fetch_capital_flow(self, symbol: str) -> dict[str, Any]:
        raise NotImplementedError("Capital flow uses AKShare/TDX")

    def fetch_pre_auction_ticks(self, symbol: str, trade_date: date) -> list[dict[str, Any]]:
        raise NotImplementedError("Pre-auction ticks use AKShare/TDX")

    def fetch_auction_market_stats(self, trade_date: date) -> dict[str, Any]:
        raise NotImplementedError("Auction market stats use AKShare/TDX")

    def fetch_closing_auction_anomalies(
        self, symbols: list[str], trade_date: date
    ) -> list[dict[str, Any]]:
        raise NotImplementedError("Closing anomalies use AKShare/TDX")


def parse_tencent_minute_payload(
    payload: dict[str, Any],
    symbol: str,
    tc_code: str | None = None,
    precision: int | None = None,
) -> dict[str, Any]:
    """Parse Tencent `minute/query` JSON into 1-minute points with VWAP average line."""
    sym = symbol.strip()
    tc = tc_code or to_tencent_symbol(sym)
    prec = precision if precision in (2, 3) else price_precision_for_symbol(sym)
    data_root = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data_root, dict):
        raise RuntimeError(f"Invalid Tencent minute payload for {tc}")
    node = data_root.get(tc)
    if not isinstance(node, dict):
        for k, v in data_root.items():
            if isinstance(v, dict) and k.lower().endswith(sym):
                tc = k.lower()
                node = v
                break
    if not isinstance(node, dict):
        raise RuntimeError(f"Missing symbol node in Tencent minute payload for {tc}")

    m_block = node.get("data") or {}
    raw_lines = m_block.get("data") or []
    raw_date = str(m_block.get("date") or "")
    trade_date_str = f"{raw_date[:4]}-{raw_date[4:6]}-{raw_date[6:8]}" if len(raw_date) == 8 else ""

    qt_arr = (node.get("qt") or {}).get(tc)
    pre_close = 0.0
    quote_summary: dict[str, Any] | None = None
    if isinstance(qt_arr, list) and len(qt_arr) >= 38:
        pre_close = round(_safe_float(qt_arr[4]), prec)
        q_text = f'v_{tc}="' + "~".join(str(x) for x in qt_arr) + '";'
        parsed_q = parse_tencent_quote_text(q_text)
        quote_summary = parsed_q.get(tc)

    points: list[dict[str, Any]] = []
    prev_cum_vol = 0.0
    prev_cum_amt = 0.0
    for line in raw_lines:
        if not isinstance(line, str):
            continue
        parts = line.strip().split()
        if len(parts) < 3:
            continue
        hhmm = parts[0]
        if len(hhmm) == 4 and hhmm.isdigit():
            t_label = f"{hhmm[:2]}:{hhmm[2:]}"
        else:
            t_label = hhmm[:5]
        price = round(_safe_float(parts[1]), prec)
        cum_vol = _safe_float(parts[2])
        cum_amt = _safe_float(parts[3]) if len(parts) >= 4 else 0.0
        if price <= 0:
            continue
        if pre_close <= 0:
            pre_close = price
        vol_inc = max(0.0, round(cum_vol - prev_cum_vol, 2))
        if cum_amt > 0:
            amt_inc = max(0.0, round(cum_amt - prev_cum_amt, 2))
            avg_price = round(cum_amt / (cum_vol * 100.0), prec) if cum_vol > 0 else price
            # Tencent ETF cumulative amount can be scaled differently; guard against out-of-range VWAP
            if avg_price <= 0 or avg_price > price * 2.0 or avg_price < price * 0.5:
                avg_price = round(cum_amt / max(1.0, cum_vol), prec)
                if avg_price <= 0 or avg_price > price * 2.0 or avg_price < price * 0.5:
                    avg_price = price
            prev_cum_amt = cum_amt
        else:
            amt_inc = round(price * vol_inc * 100.0, 2)
            prev_cum_amt += amt_inc
            avg_price = round(prev_cum_amt / (max(1.0, cum_vol) * 100.0), prec) if cum_vol > 0 else price
        prev_cum_vol = cum_vol
        pct_chg = round((price / pre_close - 1.0) * 100.0, 2) if pre_close > 0 else 0.0
        points.append(
            {
                "time": t_label,
                "price": price,
                "avg_price": avg_price,
                "volume": vol_inc,
                "amount": amt_inc,
                "pct_chg": pct_chg,
            }
        )

    if not points:
        raise RuntimeError(f"Tencent minute query returned 0 points for {tc}")

    return {
        "symbol": sym,
        "trade_date": trade_date_str,
        "pre_close": round(pre_close, prec),
        "points": points,
        "quote": quote_summary,
        "data_source": "tencent_minute",
    }


def parse_tencent_min_kline_payload(
    payload: dict[str, Any],
    symbol: str,
    period: str = "5m",
    tc_code: str | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """Parse Tencent `mkline` JSON payload for 5m/15m/30m/60m bars."""
    sym = symbol.strip()
    tc = tc_code or to_tencent_symbol(sym)
    m_key = f"m{period[:-1]}" if period.endswith("m") else "m5"
    prec = price_precision_for_symbol(sym)
    data_root = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data_root, dict):
        return [], None
    node = data_root.get(tc)
    if not isinstance(node, dict):
        for k, v in data_root.items():
            if isinstance(v, dict) and k.lower().endswith(sym):
                tc = k.lower()
                node = v
                break
    if not isinstance(node, dict):
        return [], None

    resolved_info: dict[str, Any] | None = None
    qt_arr = (node.get("qt") or {}).get(tc)
    if isinstance(qt_arr, list) and len(qt_arr) >= 4:
        qt_name = str(qt_arr[1]).strip()
        if qt_name:
            resolved_info = {
                "symbol": sym,
                "name": qt_name,
                "market": tc[:2].upper(),
                "industry": "ETF基金" if is_etf_symbol(sym) else "",
            }

    raw_rows = node.get(m_key) or []
    stock_name = resolved_info["name"] if resolved_info else sym
    bars: list[dict[str, Any]] = []
    prev_close: float | None = None
    for row in raw_rows:
        if not isinstance(row, list) or len(row) < 6:
            continue
        raw_ts = str(row[0]).strip()
        if len(raw_ts) == 12 and raw_ts.isdigit():
            dkey = f"{raw_ts[:4]}-{raw_ts[4:6]}-{raw_ts[6:8]} {raw_ts[8:10]}:{raw_ts[10:12]}"
        else:
            dkey = raw_ts[:16]
        open_p = round(_safe_float(row[1]), prec)
        close_p = round(_safe_float(row[2]), prec)
        high_p = round(_safe_float(row[3]), prec)
        low_p = round(_safe_float(row[4]), prec)
        vol = round(_safe_float(row[5]), 2)
        if close_p <= 0:
            continue
        if prev_close is None:
            prev_close = open_p if open_p > 0 else close_p
        pct_chg = round((close_p / prev_close - 1.0) * 100.0, 2) if prev_close > 0 else 0.0
        amplitude = round((high_p - low_p) / prev_close * 100.0, 2) if prev_close > 0 else 0.0
        avg_p = (open_p + high_p + low_p + close_p) / 4.0
        bars.append(
            {
                "trade_date": dkey,
                "symbol": sym,
                "name": stock_name,
                "open": open_p,
                "high": high_p,
                "low": low_p,
                "close": close_p,
                "pre_close": round(prev_close, prec),
                "pct_chg": pct_chg,
                "volume": vol,
                "amount": round(vol * 100.0 * avg_p, 2),
                "turnover_rate": 0.0,
                "amplitude": amplitude,
                "adj_factor": 1.0,
                "hfq_open": open_p,
                "hfq_high": high_p,
                "hfq_low": low_p,
                "hfq_close": close_p,
                "is_limit_up": False,
                "is_limit_down": False,
                "is_broken_board": False,
                "is_one_word_board": False,
                "is_suspended": vol <= 0,
            }
        )
        prev_close = close_p
    return bars, resolved_info
