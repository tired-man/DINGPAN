"""Tongdaxin (通达信 / TDX) data adapter supporting BOTH local binary files and HTTP bridge gateway.

Modes:
1. HTTP Gateway (`TDX_GATEWAY_URL` + optional `TDX_GATEWAY_TOKEN`):
   Connects to `scripts/tdx_bridge.py` (running on your Windows/Linux PC with Tongdaxin,
   exposed via LAN, Tailscale, or reverse proxy) for live quotes, K-lines, 5-level bid/ask,
   and call auction ticks.
2. Local Directory (`TDX_DATA_DIR`):
   Pure-Python zero-dependency reader for Tongdaxin local binary files:
   - `vipdoc/{sh,sz,bj}/lday/{sh,sz,bj}{code}.day` (32-byte little-endian daily OHLCV records)
   - `T0002/hq_cache/{shm,szm,bjm}.tnf` (official Tongdaxin security code -> Chinese name table)
"""

from __future__ import annotations

import logging
import struct
from datetime import date
from pathlib import Path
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

logger = logging.getLogger("dingpan.collectors.tdx")

_DAY_RECORD_STRUCT = struct.Struct("<IIIIIfII")  # 32 bytes per daily bar
_TNF_HEADER_SIZE = 50
_TNF_RECORD_SIZE = 314


def _resolve_vipdoc_root(tdx_dir: str) -> Path | None:
    if not tdx_dir or not tdx_dir.strip():
        return None
    p = Path(tdx_dir.strip()).expanduser()
    if not p.exists():
        return None
    if (p / "sh").is_dir() or (p / "sz").is_dir():
        return p
    if (p / "vipdoc").is_dir():
        return p / "vipdoc"
    return None


def _resolve_tdx_root(tdx_dir: str) -> Path | None:
    if not tdx_dir or not tdx_dir.strip():
        return None
    p = Path(tdx_dir.strip()).expanduser()
    if not p.exists():
        return None
    if p.name.lower() == "vipdoc":
        return p.parent
    return p


def parse_tdx_day_bytes(raw: bytes, symbol: str, stock_name: str | None = None) -> list[dict[str, Any]]:
    """Parse raw Tongdaxin `.day` 32-byte binary records into normalized DINGPAN OHLCV bars."""
    sym = symbol.strip()
    is_etf = is_etf_symbol(sym)
    prec = price_precision_for_symbol(sym)
    name = (stock_name or sym).strip()
    limit_pct = limit_pct_for_symbol(sym, name)
    max_r = limit_pct / 100.0

    rec_size = _DAY_RECORD_STRUCT.size
    total_records = len(raw) // rec_size
    if total_records <= 0:
        return []

    # Detect price divisor: stocks use /100; ETFs typically use /1000 (auto-detect /100 if legacy TDX)
    divisor = 1000.0 if is_etf else 100.0
    if is_etf:
        sample_close = _DAY_RECORD_STRUCT.unpack_from(raw, (total_records - 1) * rec_size)[4]
        if 0 < sample_close < 50:
            divisor = 100.0

    bars: list[dict[str, Any]] = []
    prev_close: float | None = None

    for idx in range(total_records):
        d_int, o_i, h_i, l_i, c_i, amt_f, vol_shares, _reserved = _DAY_RECORD_STRUCT.unpack_from(
            raw, idx * rec_size
        )
        year = d_int // 10000
        month = (d_int % 10000) // 100
        day = d_int % 100
        if not (1990 <= year <= 2100 and 1 <= month <= 12 and 1 <= day <= 31):
            continue
        dkey = f"{year:04d}-{month:02d}-{day:02d}"

        open_p = round(o_i / divisor, prec)
        high_p = round(h_i / divisor, prec)
        low_p = round(l_i / divisor, prec)
        close_p = round(c_i / divisor, prec)
        if close_p <= 0:
            continue

        if prev_close is None:
            prev_close = open_p if open_p > 0 else close_p

        # TDX stores volume in shares; DINGPAN standardizes volume in hands (1 hand = 100 shares)
        volume_hands = round(vol_shares / 100.0, 2)
        amount_yuan = round(float(amt_f), 2) if amt_f > 0 else round(vol_shares * close_p, 2)
        pct_chg = round((close_p / prev_close - 1.0) * 100.0, 2) if prev_close > 0 else 0.0
        amplitude = round((high_p - low_p) / prev_close * 100.0, 2) if prev_close > 0 else 0.0
        limit_up_p = round(prev_close * (1.0 + max_r - 0.002), prec)
        limit_down_p = round(prev_close * (1.0 - max_r + 0.002), prec)

        bars.append(
            {
                "trade_date": dkey,
                "symbol": sym,
                "name": name,
                "open": open_p,
                "high": high_p,
                "low": low_p,
                "close": close_p,
                "pre_close": round(prev_close, prec),
                "pct_chg": pct_chg,
                "volume": volume_hands,
                "amount": amount_yuan,
                "turnover_rate": 0.0,
                "amplitude": amplitude,
                "adj_factor": 1.0,
                "hfq_open": open_p,
                "hfq_high": high_p,
                "hfq_low": low_p,
                "hfq_close": close_p,
                "is_limit_up": close_p >= limit_up_p and prev_close > 0,
                "is_limit_down": close_p <= limit_down_p and prev_close > 0,
                "is_broken_board": high_p >= limit_up_p and close_p < limit_up_p and prev_close > 0,
                "is_one_word_board": open_p == high_p == low_p == close_p and close_p >= limit_up_p,
                "is_suspended": vol_shares <= 0,
            }
        )
        prev_close = close_p

    return bars


def parse_tdx_day_file(file_path: Path, symbol: str, stock_name: str | None = None) -> list[dict[str, Any]]:
    raw = file_path.read_bytes()
    return parse_tdx_day_bytes(raw, symbol=symbol, stock_name=stock_name)


def aggregate_daily_bars(daily_bars: list[dict[str, Any]], period: str) -> list[dict[str, Any]]:
    """Aggregate daily OHLCV bars into weekly (ISO week) or monthly (YYYY-MM) bars."""
    if period == "daily" or not daily_bars:
        return daily_bars

    buckets: dict[str, list[dict[str, Any]]] = {}
    order: list[str] = []
    for bar in daily_bars:
        d_str = str(bar["trade_date"])[:10]
        if period == "monthly":
            key = d_str[:7]
        else:
            d = date.fromisoformat(d_str)
            iso_y, iso_w, _ = d.isocalendar()
            key = f"{iso_y}-W{iso_w:02d}"
        if key not in buckets:
            buckets[key] = []
            order.append(key)
        buckets[key].append(bar)

    out: list[dict[str, Any]] = []
    for key in order:
        chunk = buckets[key]
        first = chunk[0]
        last = chunk[-1]
        pre_c = first["pre_close"]
        close_p = last["close"]
        high_p = max(c["high"] for c in chunk)
        low_p = min(c["low"] for c in chunk)
        out.append(
            {
                **last,
                "open": first["open"],
                "high": high_p,
                "low": low_p,
                "close": close_p,
                "pre_close": pre_c,
                "pct_chg": round((close_p / pre_c - 1.0) * 100.0, 2) if pre_c > 0 else 0.0,
                "amplitude": round((high_p - low_p) / pre_c * 100.0, 2) if pre_c > 0 else 0.0,
                "volume": round(sum(c["volume"] for c in chunk), 2),
                "amount": round(sum(c["amount"] for c in chunk), 2),
                "turnover_rate": round(sum(c.get("turnover_rate", 0.0) for c in chunk), 2),
            }
        )
    return out


def parse_tdx_tnf_names(tnf_path: Path) -> dict[str, str]:
    """Best-effort parser for Tongdaxin `T0002/hq_cache/{shm,szm,bjm}.tnf` symbol->name table."""
    names: dict[str, str] = {}
    if not tnf_path.is_file():
        return names
    try:
        raw = tnf_path.read_bytes()
    except OSError:
        return names
    if len(raw) < _TNF_HEADER_SIZE + _TNF_RECORD_SIZE:
        return names

    pos = _TNF_HEADER_SIZE
    end = len(raw)
    while pos + _TNF_RECORD_SIZE <= end:
        rec = raw[pos : pos + _TNF_RECORD_SIZE]
        pos += _TNF_RECORD_SIZE
        code = rec[0:6].decode("ascii", errors="ignore").strip()
        if len(code) != 6 or not code.isdigit():
            continue
        raw_name = rec[23:47].split(b"\x00", 1)[0]
        name = raw_name.decode("gbk", errors="ignore").strip()
        if name:
            names[code] = name
    return names


class TdxAdapter(MarketDataAdapter):
    """Tongdaxin (通达信) adapter combining remote/local HTTP bridge & local vipdoc binary reader."""

    name = "tdx"

    def __init__(self) -> None:
        self._tnf_cache: dict[str, str] | None = None
        self._tnf_dir_loaded: str = ""
        self.resolved_names: dict[str, dict[str, Any]] = {}

    @property
    def is_available(self) -> bool:
        s = get_settings()
        return bool(s.tdx_gateway_url.strip() or _resolve_vipdoc_root(s.tdx_data_dir))

    def _gateway_client(self, timeout: float = 4.5) -> tuple[httpx.Client, str] | None:
        s = get_settings()
        base = s.tdx_gateway_url.strip().rstrip("/")
        if not base:
            return None
        headers = {"Accept": "application/json"}
        if s.tdx_gateway_token.strip():
            headers["Authorization"] = f"Bearer {s.tdx_gateway_token.strip()}"
        client = httpx.Client(
            timeout=timeout,
            headers=headers,
            trust_env=False,
            follow_redirects=True,
        )
        return client, base

    def _load_local_tnf_names(self) -> dict[str, str]:
        tdx_dir = get_settings().tdx_data_dir.strip()
        if self._tnf_cache is not None and self._tnf_dir_loaded == tdx_dir:
            return self._tnf_cache
        root = _resolve_tdx_root(tdx_dir)
        merged: dict[str, str] = {}
        if root is not None:
            hq_cache = root / "T0002" / "hq_cache"
            for fname in ("shm.tnf", "szm.tnf", "bjm.tnf"):
                merged.update(parse_tdx_tnf_names(hq_cache / fname))
        self._tnf_cache = merged
        self._tnf_dir_loaded = tdx_dir
        return merged

    def resolve_stock_info(self, symbol: str) -> dict[str, Any] | None:
        sym = symbol.strip()
        if sym in self.resolved_names:
            return self.resolved_names[sym]

        # 1. Try HTTP gateway quote
        gw = self._gateway_client(timeout=3.5)
        if gw is not None:
            client, base = gw
            try:
                with client:
                    resp = client.get(f"{base}/api/tdx/quote/{sym}")
                    if resp.status_code == 200:
                        data = resp.json()
                        nm = str(data.get("name") or "").strip()
                        if nm and nm != sym:
                            info = {
                                "symbol": sym,
                                "name": nm,
                                "market": str(data.get("market") or infer_market(sym)).upper(),
                                "industry": "ETF基金" if is_etf_symbol(sym) else "",
                            }
                            self.resolved_names[sym] = info
                            return info
            except Exception as exc:
                logger.debug("TDX gateway quote resolve failed for %s: %s", sym, exc)

        # 2. Try local TDX hq_cache/*.tnf
        local_names = self._load_local_tnf_names()
        if sym in local_names:
            info = {
                "symbol": sym,
                "name": local_names[sym],
                "market": infer_market(sym),
                "industry": "ETF基金" if is_etf_symbol(sym) else "",
            }
            self.resolved_names[sym] = info
            return info
        return None

    def fetch_indices(self) -> list[dict[str, Any]]:
        gw = self._gateway_client()
        if gw is not None:
            client, base = gw
            with client:
                resp = client.get(f"{base}/api/tdx/indices")
                resp.raise_for_status()
                payload = resp.json()
                items = payload.get("items") if isinstance(payload, dict) else payload
                if isinstance(items, list) and items:
                    return items

        # Fallback: read major index .day files from local vipdoc if available
        vipdoc = _resolve_vipdoc_root(get_settings().tdx_data_dir)
        if vipdoc is not None:
            specs = [
                ("sh", "000001", "上证指数"),
                ("sz", "399001", "深证成指"),
                ("sz", "399006", "创业板指"),
                ("sh", "000688", "科创50"),
                ("sh", "000300", "沪深300"),
            ]
            out: list[dict[str, Any]] = []
            for mkt, code, name in specs:
                fpath = vipdoc / mkt / "lday" / f"{mkt}{code}.day"
                if fpath.is_file():
                    bars = parse_tdx_day_file(fpath, symbol=code, stock_name=name)
                    if bars:
                        last = bars[-1]
                        out.append(
                            {
                                "symbol": code,
                                "name": name,
                                "price": last["close"],
                                "change": round(last["close"] - last["pre_close"], 2),
                                "pct_chg": last["pct_chg"],
                                "amount": last["amount"],
                            }
                        )
            if out:
                return out

        raise RuntimeError("TDX indices unavailable (neither gateway nor local vipdoc indices found)")

    def fetch_kline(self, symbol: str, period: str = "daily", count: int = 120) -> list[dict[str, Any]]:
        sym = symbol.strip()

        # 1. Try TDX HTTP gateway first (supports live intraday latest bar + pytdx)
        gw = self._gateway_client(timeout=5.5)
        if gw is not None:
            client, base = gw
            try:
                with client:
                    resp = client.get(
                        f"{base}/api/tdx/kline/{sym}",
                        params={"period": period, "count": count},
                    )
                    resp.raise_for_status()
                    payload = resp.json()
                    bars = payload.get("bars") if isinstance(payload, dict) else payload
                    if isinstance(payload, dict) and isinstance(payload.get("stock"), dict):
                        st = payload["stock"]
                        if st.get("name") and st["name"] != sym:
                            self.resolved_names[sym] = {
                                "symbol": sym,
                                "name": str(st["name"]),
                                "market": str(st.get("market") or infer_market(sym)).upper(),
                                "industry": str(st.get("industry") or ""),
                            }
                    if isinstance(bars, list) and bars:
                        return bars[-count:]
            except Exception as exc:
                logger.warning("TDX gateway kline failed for %s: %s", sym, exc)

        # 2. Try local vipdoc `.day` file directly
        vipdoc = _resolve_vipdoc_root(get_settings().tdx_data_dir)
        if vipdoc is not None:
            mkt = infer_market(sym).lower()
            candidates = [
                vipdoc / mkt / "lday" / f"{mkt}{sym}.day",
                vipdoc / "sh" / "lday" / f"sh{sym}.day",
                vipdoc / "sz" / "lday" / f"sz{sym}.day",
                vipdoc / "bj" / "lday" / f"bj{sym}.day",
            ]
            for fpath in candidates:
                if fpath.is_file():
                    local_names = self._load_local_tnf_names()
                    nm = local_names.get(sym, sym)
                    if nm != sym:
                        self.resolved_names[sym] = {
                            "symbol": sym,
                            "name": nm,
                            "market": fpath.parent.parent.name.upper(),
                            "industry": "ETF基金" if is_etf_symbol(sym) else "",
                        }
                    daily_bars = parse_tdx_day_file(fpath, symbol=sym, stock_name=nm)
                    if daily_bars:
                        bars = aggregate_daily_bars(daily_bars, period=period)
                        return bars[-count:]

        raise RuntimeError(f"TDX K-line unavailable for {sym}")

    def fetch_core_bid_ask(self, symbol: str) -> dict[str, Any] | None:
        sym = symbol.strip()
        gw = self._gateway_client(timeout=3.5)
        if gw is None:
            return None
        client, base = gw
        with client:
            resp = client.get(f"{base}/api/tdx/bid_ask/{sym}")
            resp.raise_for_status()
            data = resp.json()
            if isinstance(data, dict) and data.get("symbol"):
                return data
        return None

    def fetch_pre_auction_ticks(self, symbol: str, trade_date: date) -> list[dict[str, Any]]:
        sym = symbol.strip()
        gw = self._gateway_client(timeout=4.5)
        if gw is None:
            raise NotImplementedError("TDX pre-auction ticks require TDX_GATEWAY_URL")
        client, base = gw
        with client:
            resp = client.get(
                f"{base}/api/tdx/auction/ticks/{sym}",
                params={"trade_date": trade_date.isoformat()},
            )
            resp.raise_for_status()
            payload = resp.json()
            ticks = payload.get("ticks") if isinstance(payload, dict) else payload
            if isinstance(ticks, list) and ticks:
                return ticks
        raise RuntimeError(f"TDX gateway returned empty pre-auction ticks for {sym}")

    def fetch_market_breadth(self) -> dict[str, Any]:
        raise NotImplementedError("TDX market breadth uses AKShare fallback unless gateway adds it")

    def fetch_news(self, limit: int = 30) -> list[dict[str, Any]]:
        raise NotImplementedError("TDX does not provide 7x24 CLS news")

    def fetch_capital_flow(self, symbol: str) -> dict[str, Any]:
        raise NotImplementedError("TDX capital flow falls back to AKShare")

    def fetch_auction_market_stats(self, trade_date: date) -> dict[str, Any]:
        raise NotImplementedError("TDX market auction stats fall back to AKShare")

    def fetch_closing_auction_anomalies(
        self, symbols: list[str], trade_date: date
    ) -> list[dict[str, Any]]:
        raise NotImplementedError("TDX closing auction anomalies fall back to AKShare")
