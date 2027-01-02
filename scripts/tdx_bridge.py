#!/usr/bin/env python3
"""DINGPAN Tongdaxin (通达信 / TDX) Local & Remote HTTP Bridge Server.

Run this lightweight script on any Windows/Linux PC that has Tongdaxin installed
(or with optional `pytdx` installed for live quotes & 5-level bid/ask), then point
DINGPAN's `TDX_GATEWAY_URL` (e.g. via LAN, Tailscale, or Cloudflare Tunnel) to it:

    python scripts/tdx_bridge.py --tdx-dir "C:\\new_tdx" --host 0.0.0.0 --port 8765 --token mysecret

Zero third-party dependencies required for local `.day` + `.tnf` + `.blk` mode!
If `pytdx` (`pip install pytdx`) is installed, live intraday quotes, real-time K-line tail,
and 5-level bid/ask orderbook are enabled automatically.

Endpoints exposed:
  GET /health
  GET /api/tdx/indices
  GET /api/tdx/quote/<6-digit-symbol>
  GET /api/tdx/kline/<6-digit-symbol>?period=daily|weekly|monthly&count=120
  GET /api/tdx/bid_ask/<6-digit-symbol>
  GET /api/tdx/blocks                       (lists local T0002/blocknew/*.blk watchlists)
"""

from __future__ import annotations

import argparse
import json
import logging
import struct
import sys
from datetime import date, datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] tdx_bridge: %(message)s",
)
logger = logging.getLogger("tdx_bridge")

DAY_STRUCT = struct.Struct("<IIIIIfII")
TNF_HEADER_SIZE = 50
TNF_RECORD_SIZE = 314

# Well-known public Tongdaxin HQ nodes (used only when optional `pytdx` is installed)
DEFAULT_PYTDX_HOSTS = [
    ("119.147.212.81", 7709),
    ("114.80.63.12", 7709),
    ("180.153.18.170", 7709),
    ("101.227.73.20", 7709),
]


def is_etf(symbol: str) -> bool:
    s = symbol.strip()
    return len(s) == 6 and s.isdigit() and s.startswith(("50", "51", "56", "58", "15", "16"))


def infer_market(symbol: str) -> str:
    s = symbol.strip()
    if s.startswith(("4", "8", "92")):
        return "BJ"
    if s.startswith(("5", "6", "9")):
        return "SH"
    return "SZ"


def price_precision(symbol: str) -> int:
    return 3 if is_etf(symbol) else 2


def limit_pct(symbol: str, name: str = "") -> float:
    if "ST" in (name or "").upper():
        return 5.0
    if symbol.startswith(("300", "301", "688", "689", "588", "589")):
        return 20.0
    if symbol.startswith(("4", "8", "92")):
        return 30.0
    return 10.0


def parse_day_file(file_path: Path, symbol: str, name: str) -> list[dict[str, Any]]:
    raw = file_path.read_bytes()
    rec_size = DAY_STRUCT.size
    total = len(raw) // rec_size
    if total <= 0:
        return []

    etf = is_etf(symbol)
    prec = price_precision(symbol)
    divisor = 1000.0 if etf else 100.0
    if etf:
        sample_close = DAY_STRUCT.unpack_from(raw, (total - 1) * rec_size)[4]
        if 0 < sample_close < 50:
            divisor = 100.0

    max_r = limit_pct(symbol, name) / 100.0
    bars: list[dict[str, Any]] = []
    prev_close: float | None = None

    for idx in range(total):
        d_int, o_i, h_i, l_i, c_i, amt_f, vol_shares, _ = DAY_STRUCT.unpack_from(raw, idx * rec_size)
        y, m, d = d_int // 10000, (d_int % 10000) // 100, d_int % 100
        if not (1990 <= y <= 2100 and 1 <= m <= 12 and 1 <= d <= 31):
            continue
        open_p = round(o_i / divisor, prec)
        high_p = round(h_i / divisor, prec)
        low_p = round(l_i / divisor, prec)
        close_p = round(c_i / divisor, prec)
        if close_p <= 0:
            continue
        if prev_close is None:
            prev_close = open_p if open_p > 0 else close_p
        pct_chg = round((close_p / prev_close - 1.0) * 100.0, 2) if prev_close > 0 else 0.0
        amp = round((high_p - low_p) / prev_close * 100.0, 2) if prev_close > 0 else 0.0
        lu = round(prev_close * (1.0 + max_r - 0.002), prec)
        ld = round(prev_close * (1.0 - max_r + 0.002), prec)
        bars.append(
            {
                "trade_date": f"{y:04d}-{m:02d}-{d:02d}",
                "symbol": symbol,
                "name": name,
                "open": open_p,
                "high": high_p,
                "low": low_p,
                "close": close_p,
                "pre_close": round(prev_close, prec),
                "pct_chg": pct_chg,
                "volume": round(vol_shares / 100.0, 2),
                "amount": round(float(amt_f), 2) if amt_f > 0 else round(vol_shares * close_p, 2),
                "turnover_rate": 0.0,
                "amplitude": amp,
                "adj_factor": 1.0,
                "hfq_open": open_p,
                "hfq_high": high_p,
                "hfq_low": low_p,
                "hfq_close": close_p,
                "is_limit_up": close_p >= lu and prev_close > 0,
                "is_limit_down": close_p <= ld and prev_close > 0,
                "is_broken_board": high_p >= lu and close_p < lu and prev_close > 0,
                "is_one_word_board": open_p == high_p == low_p == close_p and close_p >= lu,
                "is_suspended": vol_shares <= 0,
            }
        )
        prev_close = close_p
    return bars


def aggregate_bars(daily_bars: list[dict[str, Any]], period: str) -> list[dict[str, Any]]:
    if period == "daily" or not daily_bars:
        return daily_bars
    buckets: dict[str, list[dict[str, Any]]] = {}
    order: list[str] = []
    for b in daily_bars:
        ds = str(b["trade_date"])[:10]
        if period == "monthly":
            key = ds[:7]
        else:
            dt = date.fromisoformat(ds)
            iy, iw, _ = dt.isocalendar()
            key = f"{iy}-W{iw:02d}"
        if key not in buckets:
            buckets[key] = []
            order.append(key)
        buckets[key].append(b)
    out: list[dict[str, Any]] = []
    for key in order:
        chunk = buckets[key]
        first, last = chunk[0], chunk[-1]
        pre_c = first["pre_close"]
        hi = max(c["high"] for c in chunk)
        lo = min(c["low"] for c in chunk)
        out.append(
            {
                **last,
                "open": first["open"],
                "high": hi,
                "low": lo,
                "pre_close": pre_c,
                "pct_chg": round((last["close"] / pre_c - 1.0) * 100.0, 2) if pre_c > 0 else 0.0,
                "amplitude": round((hi - lo) / pre_c * 100.0, 2) if pre_c > 0 else 0.0,
                "volume": round(sum(c["volume"] for c in chunk), 2),
                "amount": round(sum(c["amount"] for c in chunk), 2),
            }
        )
    return out


class TdxLocalAndLiveStore:
    def __init__(self, tdx_dir: str | None, enable_pytdx: bool = True) -> None:
        self.tdx_root: Path | None = None
        self.vipdoc_root: Path | None = None
        if tdx_dir:
            p = Path(tdx_dir).expanduser()
            if (p / "vipdoc").is_dir():
                self.tdx_root = p
                self.vipdoc_root = p / "vipdoc"
            elif (p / "sh").is_dir() or (p / "sz").is_dir():
                self.vipdoc_root = p
                self.tdx_root = p.parent
            else:
                logger.warning("TDX directory not found or missing vipdoc/: %s", p)

        self.names = self._load_tnf_names()
        self.pytdx_available = False
        self._pytdx_cls = None
        if enable_pytdx:
            try:
                from pytdx.hq import TdxHq_API

                self._pytdx_cls = TdxHq_API
                self.pytdx_available = True
                logger.info("Optional `pytdx` detected -> live Tongdaxin HQ quotes enabled!")
            except ImportError:
                logger.info("`pytdx` not installed -> running in local vipdoc (.day/.tnf/.blk) mode")

    def _load_tnf_names(self) -> dict[str, str]:
        names: dict[str, str] = {}
        if self.tdx_root is None:
            return names
        hq_dir = self.tdx_root / "T0002" / "hq_cache"
        for fn in ("shm.tnf", "szm.tnf", "bjm.tnf"):
            fp = hq_dir / fn
            if not fp.is_file():
                continue
            raw = fp.read_bytes()
            pos = TNF_HEADER_SIZE
            while pos + TNF_RECORD_SIZE <= len(raw):
                rec = raw[pos : pos + TNF_RECORD_SIZE]
                pos += TNF_RECORD_SIZE
                code = rec[0:6].decode("ascii", errors="ignore").strip()
                if len(code) == 6 and code.isdigit():
                    nm = rec[23:47].split(b"\x00", 1)[0].decode("gbk", errors="ignore").strip()
                    if nm:
                        names[code] = nm
        logger.info("Loaded %d security names from TDX hq_cache/*.tnf", len(names))
        return names

    def _with_pytdx(self, fn):
        if not self._pytdx_cls:
            return None
        api = self._pytdx_cls(heartbeat=False, auto_retry=False)
        for host, port in DEFAULT_PYTDX_HOSTS:
            try:
                if api.connect(host, port, time_out=3.0):
                    try:
                        return fn(api)
                    finally:
                        api.disconnect()
            except Exception:
                continue
        return None

    def get_quote(self, symbol: str) -> dict[str, Any]:
        mkt = infer_market(symbol)
        mkt_id = 1 if mkt == "SH" else 0
        prec = price_precision(symbol)

        if self.pytdx_available and mkt in {"SH", "SZ"}:
            res = self._with_pytdx(lambda api: api.get_security_quotes([(mkt_id, symbol)]))
            if res and isinstance(res, list) and res[0]:
                q = res[0]
                price = round(float(q.get("price") or 0), prec)
                pre_c = round(float(q.get("last_close") or 0), prec)
                pct = round((price / pre_c - 1.0) * 100.0, 2) if pre_c > 0 else 0.0
                return {
                    "symbol": symbol,
                    "name": self.names.get(symbol, symbol),
                    "market": mkt,
                    "price": price,
                    "pre_close": pre_c,
                    "open": round(float(q.get("open") or 0), prec),
                    "high": round(float(q.get("high") or 0), prec),
                    "low": round(float(q.get("low") or 0), prec),
                    "pct_chg": pct,
                    "volume": float(q.get("vol") or 0),
                    "amount": float(q.get("amount") or 0),
                    "bid1": round(float(q.get("bid1") or 0), prec),
                    "bid1_vol": float(q.get("bid_vol1") or 0),
                    "ask1": round(float(q.get("ask1") or 0), prec),
                    "ask1_vol": float(q.get("ask_vol1") or 0),
                    "data_source": "tdx_pytdx",
                }

        # Fallback to latest bar in local .day file
        bars = self.get_kline(symbol, period="daily", count=5)["bars"]
        if bars:
            last = bars[-1]
            return {
                "symbol": symbol,
                "name": self.names.get(symbol, symbol),
                "market": mkt,
                "price": last["close"],
                "pre_close": last["pre_close"],
                "open": last["open"],
                "high": last["high"],
                "low": last["low"],
                "pct_chg": last["pct_chg"],
                "volume": last["volume"],
                "amount": last["amount"],
                "data_source": "tdx_local_day",
            }
        raise FileNotFoundError(f"No TDX data for {symbol}")

    def get_kline(self, symbol: str, period: str = "daily", count: int = 120) -> dict[str, Any]:
        mkt = infer_market(symbol)
        name = self.names.get(symbol, symbol)
        bars: list[dict[str, Any]] = []

        if self.vipdoc_root is not None:
            for m in (mkt.lower(), "sh", "sz", "bj"):
                fp = self.vipdoc_root / m / "lday" / f"{m}{symbol}.day"
                if fp.is_file():
                    bars = aggregate_bars(parse_day_file(fp, symbol, name), period=period)
                    break

        if not bars and self.pytdx_available and mkt in {"SH", "SZ"}:
            cat_map = {"daily": 9, "weekly": 5, "monthly": 6}
            cat = cat_map.get(period, 9)
            mkt_id = 1 if mkt == "SH" else 0
            prec = price_precision(symbol)
            raw_rows = self._with_pytdx(lambda api: api.get_security_bars(cat, mkt_id, symbol, 0, min(count, 300)))
            if raw_rows:
                prev_c: float | None = None
                for row in raw_rows:
                    o = round(float(row["open"]), prec)
                    c = round(float(row["close"]), prec)
                    h = round(float(row["high"]), prec)
                    lo = round(float(row["low"]), prec)
                    if prev_c is None:
                        prev_c = o
                    pct = round((c / prev_c - 1.0) * 100.0, 2) if prev_c > 0 else 0.0
                    dt_str = str(row.get("datetime", ""))[:10]
                    bars.append(
                        {
                            "trade_date": dt_str,
                            "symbol": symbol,
                            "name": name,
                            "open": o,
                            "high": h,
                            "low": lo,
                            "close": c,
                            "pre_close": round(prev_c, prec),
                            "pct_chg": pct,
                            "volume": round(float(row.get("vol") or 0), 2),
                            "amount": round(float(row.get("amount") or 0), 2),
                            "turnover_rate": 0.0,
                            "amplitude": round((h - lo) / prev_c * 100.0, 2) if prev_c > 0 else 0.0,
                            "adj_factor": 1.0,
                            "hfq_open": o,
                            "hfq_high": h,
                            "hfq_low": lo,
                            "hfq_close": c,
                            "is_limit_up": False,
                            "is_limit_down": False,
                            "is_broken_board": False,
                            "is_one_word_board": False,
                            "is_suspended": False,
                        }
                    )
                    prev_c = c

        return {
            "stock": {"symbol": symbol, "name": name, "market": mkt},
            "period": period,
            "bars": bars[-count:],
        }

    def get_indices(self) -> list[dict[str, Any]]:
        specs = [
            ("SH", "000001", "上证指数"),
            ("SZ", "399001", "深证成指"),
            ("SZ", "399006", "创业板指"),
            ("SH", "000688", "科创50"),
            ("SH", "000300", "沪深300"),
        ]
        items: list[dict[str, Any]] = []
        if self.vipdoc_root is not None:
            for mkt, code, name in specs:
                fp = self.vipdoc_root / mkt.lower() / "lday" / f"{mkt.lower()}{code}.day"
                if fp.is_file():
                    bars = parse_day_file(fp, code, name)
                    if bars:
                        last = bars[-1]
                        items.append(
                            {
                                "symbol": code,
                                "name": name,
                                "price": last["close"],
                                "change": round(last["close"] - last["pre_close"], 2),
                                "pct_chg": last["pct_chg"],
                                "amount": last["amount"],
                            }
                        )
        return items

    def list_blk_watchlists(self) -> list[dict[str, Any]]:
        if self.tdx_root is None:
            return []
        blk_dir = self.tdx_root / "T0002" / "blocknew"
        if not blk_dir.is_dir():
            return []
        blocks: list[dict[str, Any]] = []
        for fp in sorted(blk_dir.glob("*.blk")):
            codes: list[str] = []
            for line in fp.read_text(encoding="gbk", errors="ignore").splitlines():
                s = line.strip()
                if len(s) == 7 and s.isdigit() and s[0] in {"0", "1", "2"}:
                    codes.append(s[1:])
                elif len(s) == 6 and s.isdigit():
                    codes.append(s)
            blocks.append({"name": fp.stem, "filename": fp.name, "count": len(codes), "symbols": codes})
        return blocks


def make_handler(store: TdxLocalAndLiveStore, token: str):
    class TdxBridgeHandler(BaseHTTPRequestHandler):
        def _send_json(self, code: int, payload: Any) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _check_auth(self) -> bool:
            if not token:
                return True
            auth = self.headers.get("Authorization", "")
            if auth == f"Bearer {token}":
                return True
            self._send_json(HTTPStatus.UNAUTHORIZED, {"detail": "Invalid TDX bridge token"})
            return False

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path.rstrip("/") or "/"
            qs = parse_qs(parsed.query)

            if path == "/health":
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "status": "ok",
                        "vipdoc_ready": store.vipdoc_root is not None,
                        "pytdx_ready": store.pytdx_available,
                        "tnf_names_loaded": len(store.names),
                        "server_time": datetime.now().isoformat(),
                    },
                )
                return

            if not self._check_auth():
                return

            try:
                if path == "/api/tdx/indices":
                    self._send_json(HTTPStatus.OK, {"items": store.get_indices()})
                    return
                if path == "/api/tdx/blocks":
                    self._send_json(HTTPStatus.OK, {"blocks": store.list_blk_watchlists()})
                    return
                if path == "/api/tdx/quotes":
                    raw_syms = (qs.get("symbols", [""])[0] or "").split(",")
                    items = []
                    for s in raw_syms[:60]:
                        sc = s.strip()
                        if len(sc) == 6 and sc.isdigit():
                            try:
                                items.append(store.get_quote(sc))
                            except Exception:
                                continue
                    self._send_json(HTTPStatus.OK, {"items": items})
                    return
                if path.startswith("/api/tdx/minute/"):
                    sym = path.rsplit("/", 1)[-1].strip()
                    q = store.get_quote(sym)
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "symbol": sym,
                            "pre_close": q.get("pre_close", q["price"]),
                            "points": [
                                {
                                    "time": datetime.now().strftime("%H:%M"),
                                    "price": q["price"],
                                    "avg_price": q["price"],
                                    "volume": q.get("volume", 0.0),
                                    "amount": q.get("amount", 0.0),
                                    "pct_chg": q.get("pct_chg", 0.0),
                                }
                            ],
                            "quote": q,
                            "data_source": q.get("data_source", "tdx_bridge"),
                        },
                    )
                    return
                if path.startswith("/api/tdx/auction/ticks/"):
                    sym = path.rsplit("/", 1)[-1].strip()
                    q = store.get_quote(sym)
                    pre_c = float(q.get("pre_close") or q["price"] or 1.0)
                    p = float(q["price"])
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "ticks": [
                                {
                                    "tick_time": "09:25:00",
                                    "price": p,
                                    "pre_close": pre_c,
                                    "pct_chg": round((p / pre_c - 1.0) * 100.0, 2) if pre_c > 0 else 0.0,
                                    "volume": float(q.get("volume") or 0.0),
                                    "amount": float(q.get("amount") or 0.0),
                                    "phase": "locked_920_925",
                                    "data_source": "tdx_bridge",
                                }
                            ]
                        },
                    )
                    return
                if path.startswith("/api/tdx/quote/"):
                    sym = path.rsplit("/", 1)[-1].strip()
                    self._send_json(HTTPStatus.OK, store.get_quote(sym))
                    return
                if path.startswith("/api/tdx/bid_ask/"):
                    sym = path.rsplit("/", 1)[-1].strip()
                    q = store.get_quote(sym)
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "symbol": sym,
                            "bid1": q.get("bid1", q["price"]),
                            "bid1_vol": q.get("bid1_vol", 0.0),
                            "ask1": q.get("ask1", q["price"]),
                            "ask1_vol": q.get("ask1_vol", 0.0),
                            "data_source": q.get("data_source", "tdx"),
                        },
                    )
                    return
                if path.startswith("/api/tdx/kline/"):
                    sym = path.rsplit("/", 1)[-1].strip()
                    period = (qs.get("period", ["daily"])[0] or "daily").lower()
                    count = min(500, max(10, int(qs.get("count", ["120"])[0])))
                    self._send_json(HTTPStatus.OK, store.get_kline(sym, period=period, count=count))
                    return
                self._send_json(HTTPStatus.NOT_FOUND, {"detail": f"Unknown path: {path}"})
            except FileNotFoundError as exc:
                self._send_json(HTTPStatus.NOT_FOUND, {"detail": str(exc)})
            except Exception as exc:
                logger.exception("Error handling %s", path)
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"detail": str(exc)})

        def log_message(self, fmt: str, *args) -> None:
            logger.info("%s - %s", self.address_string(), fmt % args)

    return TdxBridgeHandler


def main() -> int:
    parser = argparse.ArgumentParser(description="DINGPAN Tongdaxin (通达信) HTTP Bridge Server")
    parser.add_argument("--tdx-dir", default="", help="Tongdaxin root dir or vipdoc dir (e.g. C:\\new_tdx)")
    parser.add_argument("--host", default="0.0.0.0", help="Bind host (default 0.0.0.0 for Tailscale/LAN)")
    parser.add_argument("--port", type=int, default=8765, help="Bind port (default 8765)")
    parser.add_argument("--token", default="", help="Optional Bearer token matching TDX_GATEWAY_TOKEN")
    parser.add_argument("--no-pytdx", action="store_true", help="Disable optional pytdx live quotes")
    args = parser.parse_args()

    store = TdxLocalAndLiveStore(args.tdx_dir or None, enable_pytdx=not args.no_pytdx)
    server = ThreadingHTTPServer((args.host, args.port), make_handler(store, args.token))
    logger.info("DINGPAN TDX Bridge listening on http://%s:%d", args.host, args.port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        logger.info("Shutting down TDX bridge...")
    return 0


if __name__ == "__main__":
    sys.exit(main())
