"""Zero-dependency pure-Python Tongdaxin (通达信) TCP protocol client packaged inside backend.

Connects directly to public Tongdaxin quotation servers (port 7709) using only Python stdlib
(`socket`, `struct`, `zlib`), eliminating any need to install or keep the Windows Tongdaxin
desktop client running. Supports:
- Automatic multi-host latency probing & failover across public Chinese broker TDX nodes
- Batch real-time quotes + complete 5-level bid/ask order book (cmd 0x053e)
- Intraday 1-minute time-sharing chart with VWAP average price line (cmd 0x051d)
- Multi-period K-line bars: 5m / 15m / 30m / 60m / daily / weekly / monthly (cmd 0x052d)
- Recent transaction tick details with B/S direction (cmd 0x0fc5)
- Ex-dividend / ex-rights adjustment factors (cmd 0x000f) for accurate qfq / hfq pricing
"""

from __future__ import annotations

import logging
import socket
import struct
import threading
import time
import zlib
from datetime import date, datetime
from typing import Any

from app.collectors.base import MarketDataAdapter
from app.collectors.stock_directory import (
    evaluate_limit_flags,
    infer_market,
    is_etf_symbol,
    price_precision_for_symbol,
)
from app.config import get_settings
from app.timezone import today_shanghai

logger = logging.getLogger("dingpan.collectors.tdx_direct")

# Public Tongdaxin TCP quotation nodes (broker market-data frontends)
DEFAULT_TDX_HOSTS: list[tuple[str, int, str]] = [
    ("119.147.212.81", 7709, "深圳双线主站1"),
    ("114.80.63.12", 7709, "上海双线主站1"),
    ("114.80.63.35", 7709, "上海双线主站2"),
    ("180.153.18.170", 7709, "上海电信主站1"),
    ("180.153.18.171", 7709, "上海电信主站2"),
    ("124.74.236.94", 7721, "上海电信主站3"),
    ("218.75.126.9", 7709, "杭州电信主站"),
    ("115.238.90.165", 7709, "杭州联通主站"),
    ("123.125.108.23", 7709, "北京联通主站"),
    ("123.125.108.24", 7709, "北京电信主站"),
    ("60.12.136.250", 7709, "宁波主站"),
    ("218.108.98.244", 7709, "浙江主站"),
]

# TDX handshake packets (standard protocol v1)
_SETUP_CMD1 = bytes.fromhex("0c0218930001030003000d0001")
_SETUP_CMD2 = bytes.fromhex("0c0218940001030003000d0002")
_SETUP_CMD3 = bytes.fromhex("0c031899000120002000db0fd5d0c9ccd6a4a8af0000008fc22540130000d500c9ccbdf0d7ea00000002")

_PERIOD_TO_TDX_CATEGORY: dict[str, int] = {
    "5m": 0,
    "15m": 1,
    "30m": 2,
    "60m": 3,
    "daily": 9,
    "weekly": 5,
    "monthly": 6,
}


def tdx_market_id(symbol: str) -> int:
    """TDX market code: 0 = SZ (and BJ), 1 = SH."""
    return 1 if infer_market(symbol) == "SH" else 0


def decode_tdx_varint(data: bytes, pos: int) -> tuple[int, int]:
    """Decode Tongdaxin variable-length signed integer (used for prices & volumes)."""
    pos_byte = 6
    bdata = data[pos]
    intdata = bdata & 0x3F
    sign = bool(bdata & 0x40)
    if bdata & 0x80:
        while True:
            pos += 1
            bdata = data[pos]
            intdata += (bdata & 0x7F) << pos_byte
            pos_byte += 7
            if not (bdata & 0x80):
                break
    pos += 1
    if sign:
        intdata = -intdata
    return intdata, pos


def decode_tdx_float_vol(ivol: int) -> float:
    """Decode Tongdaxin custom 32-bit float encoding used for turnover amounts / volumes."""
    logpoint = ivol >> (8 * 3)
    hleax = (ivol >> (8 * 2)) & 0xFF
    lheax = (ivol >> 8) & 0xFF
    lleax = ivol & 0xFF
    dwEcx = logpoint * 2 - 0x7F
    dwEdx = logpoint * 2 - 0x86
    dwEsi = logpoint * 2 - 0x8E
    dwEax = logpoint * 2 - 0x96
    tmpEax = -dwEcx if dwEcx < 0 else dwEcx
    dbl_xmm6 = pow(2.0, tmpEax)
    if dwEcx < 0:
        dbl_xmm6 = 1.0 / dbl_xmm6
    if hleax > 0x80:
        dbl_xmm4 = pow(2.0, dwEdx) if dwEdx >= 0 else 1.0 / pow(2.0, -dwEdx)
        dbl_xmm0 = pow(2.0, dwEdx + 1) if (dwEdx + 1) >= 0 else 1.0 / pow(2.0, -(dwEdx + 1))
        dbl_xmm4 = dbl_xmm4 * (hleax - 0x80) + dbl_xmm0
    else:
        dbl_xmm4 = (pow(2.0, dwEdx) if dwEdx >= 0 else 1.0 / pow(2.0, -dwEdx)) * hleax
    dbl_xmm3 = (pow(2.0, dwEsi) if dwEsi >= 0 else 1.0 / pow(2.0, -dwEsi)) * lheax
    dbl_xmm1 = (pow(2.0, dwEax) if dwEax >= 0 else 1.0 / pow(2.0, -dwEax)) * lleax
    return dbl_xmm6 + dbl_xmm4 + dbl_xmm3 + dbl_xmm1


def apply_xdxr_adjustment(
    bars: list[dict[str, Any]],
    xdxr_records: list[dict[str, Any]],
    adjust: str = "qfq",
    precision: int = 2,
) -> list[dict[str, Any]]:
    """Apply Tongdaxin XDXR (ex-dividend/split) records to compute exact qfq / hfq adjusted bars.

    Each xdxr record: `{trade_date: 'YYYY-MM-DD', fenhong: yuan/10sh, songzhuangu: sh/10sh, peigu: sh/10sh, peigujia: yuan}`.
    """
    if not bars or not xdxr_records:
        return bars

    events_by_date: dict[str, list[dict[str, Any]]] = {}
    for ev in xdxr_records:
        d = str(ev.get("trade_date", ""))[:10]
        if d:
            events_by_date.setdefault(d, []).append(ev)

    # Walk forward to compute cumulative HFQ factor per bar
    n = len(bars)
    hfq_factors = [1.0] * n
    cur_factor = 1.0
    for i, b in enumerate(bars):
        d = str(b["trade_date"])[:10]
        if i > 0 and d in events_by_date:
            prev_close = float(bars[i - 1]["close"])
            if prev_close > 0:
                for ev in events_by_date[d]:
                    fh = float(ev.get("fenhong") or 0.0) / 10.0
                    szg = float(ev.get("songzhuangu") or 0.0) / 10.0
                    pg = float(ev.get("peigu") or 0.0) / 10.0
                    pgj = float(ev.get("peigujia") or 0.0)
                    denom = 1.0 + szg + pg
                    if denom > 0:
                        ex_price = (prev_close - fh + pg * pgj) / denom
                        if ex_price > 0:
                            cur_factor *= prev_close / ex_price
        hfq_factors[i] = cur_factor

    latest_factor = hfq_factors[-1] if hfq_factors else 1.0
    out: list[dict[str, Any]] = []
    for i, b in enumerate(bars):
        hf = hfq_factors[i]
        qf = hf / latest_factor if latest_factor > 0 else 1.0
        raw_o, raw_h, raw_l, raw_c = b["open"], b["high"], b["low"], b["close"]
        raw_pc = b["pre_close"]
        nb = {
            **b,
            "adj_factor": round(hf, 6),
            "hfq_open": round(raw_o * hf, 4),
            "hfq_high": round(raw_h * hf, 4),
            "hfq_low": round(raw_l * hf, 4),
            "hfq_close": round(raw_c * hf, 4),
        }
        if adjust == "qfq":
            nb["open"] = round(raw_o * qf, precision)
            nb["high"] = round(raw_h * qf, precision)
            nb["low"] = round(raw_l * qf, precision)
            nb["close"] = round(raw_c * qf, precision)
            nb["pre_close"] = round(raw_pc * qf, precision)
        elif adjust == "hfq":
            nb["open"] = round(raw_o * hf, precision)
            nb["high"] = round(raw_h * hf, precision)
            nb["low"] = round(raw_l * hf, precision)
            nb["close"] = round(raw_c * hf, precision)
            nb["pre_close"] = round(raw_pc * hf, precision)
        out.append(nb)
    return out


class _TdxTcpSession:
    """Thread-safe raw TCP session for Tongdaxin 7709 quotation protocol."""

    def __init__(self, timeout: float = 3.0) -> None:
        self.timeout = timeout
        self._sock: socket.socket | None = None
        self._host: tuple[str, int, str] | None = None
        self._lock = threading.Lock()
        self._last_probe_ts: float = 0.0
        self._ordered_hosts: list[tuple[str, int, str]] = []

    def _candidate_hosts(self) -> list[tuple[str, int, str]]:
        custom = get_settings().tdx_direct_hosts.strip()
        hosts: list[tuple[str, int, str]] = []
        if custom:
            for item in custom.split(","):
                part = item.strip()
                if not part:
                    continue
                if ":" in part:
                    h, p_str = part.rsplit(":", 1)
                    try:
                        hosts.append((h.strip(), int(p_str.strip()), "自定义节点"))
                    except ValueError:
                        continue
                else:
                    hosts.append((part, 7709, "自定义节点"))
        hosts.extend(DEFAULT_TDX_HOSTS)
        return hosts

    def probe_best_host(self, max_check: int = 5) -> tuple[str, int, str, float] | None:
        """Measure TCP handshake latency across candidate nodes and sort fastest first."""
        results: list[tuple[float, tuple[str, int, str]]] = []
        for h in self._candidate_hosts()[:max_check]:
            t0 = time.monotonic()
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.settimeout(1.5)
            try:
                s.connect((h[0], h[1]))
                ms = (time.monotonic() - t0) * 1000.0
                results.append((ms, h))
            except OSError:
                continue
            finally:
                try:
                    s.close()
                except OSError:
                    pass
        if not results:
            return None
        results.sort(key=lambda x: x[0])
        self._ordered_hosts = [h for _, h in results] + [
            h for h in self._candidate_hosts() if h not in [x[1] for x in results]
        ]
        self._last_probe_ts = time.monotonic()
        best_ms, best_h = results[0]
        return best_h[0], best_h[1], best_h[2], round(best_ms, 1)

    def _close_locked(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None

    def _ensure_connected_locked(self) -> socket.socket:
        if self._sock is not None:
            return self._sock
        hosts = self._ordered_hosts or self._candidate_hosts()
        last_exc: Exception | None = None
        for host, port, label in hosts[:6]:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.settimeout(self.timeout)
            try:
                s.connect((host, port))
                self._sock = s
                self._host = (host, port, label)
                # Complete standard 3-packet handshake
                self._send_recv_locked(_SETUP_CMD1)
                self._send_recv_locked(_SETUP_CMD2)
                self._send_recv_locked(_SETUP_CMD3)
                logger.info("Connected built-in TDX TCP node %s:%d (%s)", host, port, label)
                return s
            except Exception as exc:
                last_exc = exc
                self._close_locked()
        raise RuntimeError(f"All built-in TDX TCP nodes unreachable: {last_exc}")

    def _recv_exact(self, sock: socket.socket, n: int) -> bytes:
        buf = bytearray()
        while len(buf) < n:
            chunk = sock.recv(n - len(buf))
            if not chunk:
                raise ConnectionError("TDX TCP connection closed prematurely")
            buf.extend(chunk)
        return bytes(buf)

    def _send_recv_locked(self, packet: bytes) -> bytes:
        assert self._sock is not None
        self._sock.sendall(packet)
        header = self._recv_exact(self._sock, 16)
        _z1, _z2, _z3, _z4, zip_size, unzip_size = struct.unpack("<IIIHhh", header)
        zip_size = struct.unpack_from("<H", header, 12)[0]
        unzip_size = struct.unpack_from("<H", header, 14)[0]
        body = self._recv_exact(self._sock, zip_size)
        if zip_size != unzip_size:
            return zlib.decompress(body)
        return body

    def request(self, packet: bytes) -> bytes:
        with self._lock:
            for attempt in range(2):
                try:
                    self._ensure_connected_locked()
                    return self._send_recv_locked(packet)
                except Exception:
                    self._close_locked()
                    if attempt == 1:
                        raise
            raise RuntimeError("TDX TCP request failed")


def _build_tdx_packet(cmd: int, payload: bytes, header_tag: int = 0x01086401) -> bytes:
    """Build standard Tongdaxin TCP request frame: 10-byte envelope + 2-byte cmd + payload."""
    body = struct.pack("<H", cmd) + payload
    pkt_len = len(body)
    envelope = struct.pack("<BIBHH", 0x0C, header_tag, 0x01, pkt_len, pkt_len)
    return envelope + body


class TdxDirectAdapter(MarketDataAdapter):
    """Built-in packaged Tongdaxin TCP protocol adapter (no local TDX client needed)."""

    name = "tdx_direct"

    def __init__(self) -> None:
        self._session = _TdxTcpSession(timeout=3.0)
        self.resolved_names: dict[str, dict[str, Any]] = {}

    @property
    def is_available(self) -> bool:
        return bool(get_settings().tdx_direct_enabled)

    def ping_best_host(self) -> dict[str, Any]:
        res = self._session.probe_best_host()
        if not res:
            return {"ok": False, "detail": "所有内置通达信主站均无法连接（海外/受限网络环境正常）"}
        host, port, label, ms = res
        return {"ok": True, "host": f"{host}:{port}", "label": label, "latency_ms": ms}

    def fetch_batch_quotes(self, symbols: list[str]) -> list[dict[str, Any]]:
        """Fetch real-time quotes + complete 5-level bid/ask via TDX cmd 0x053e."""
        cleaned = [s.strip() for s in symbols if s and len(s.strip()) == 6 and s.strip().isdigit()]
        if not cleaned:
            return []
        results: list[dict[str, Any]] = []
        # Max 80 stocks per packet
        for chunk_start in range(0, len(cleaned), 80):
            batch = cleaned[chunk_start : chunk_start + 80]
            payload = bytearray()
            payload.extend(bytes.fromhex("0500000000000000"))
            payload.extend(struct.pack("<H", len(batch)))
            for sym in batch:
                payload.extend(struct.pack("<B6s", tdx_market_id(sym), sym.encode("ascii")))
            pkt = _build_tdx_packet(0x053E, bytes(payload), header_tag=0x02060000)
            raw = self._session.request(pkt)
            results.extend(self._parse_quotes_response(raw))
        return results

    def _parse_quotes_response(self, raw: bytes) -> list[dict[str, Any]]:
        if len(raw) < 4:
            return []
        pos = 2
        count = struct.unpack_from("<H", raw, pos)[0]
        pos += 2
        out: list[dict[str, Any]] = []
        for _ in range(count):
            if pos + 9 > len(raw):
                break
            mkt_id = raw[pos]
            pos += 1
            code = raw[pos : pos + 6].decode("ascii", errors="ignore").strip()
            pos += 6
            _active1 = struct.unpack_from("<H", raw, pos)[0]
            pos += 2

            div = 1000.0 if is_etf_symbol(code) else 100.0
            prec = price_precision_for_symbol(code)
            price_i, pos = decode_tdx_varint(raw, pos)
            last_close_diff, pos = decode_tdx_varint(raw, pos)
            open_diff, pos = decode_tdx_varint(raw, pos)
            high_diff, pos = decode_tdx_varint(raw, pos)
            low_diff, pos = decode_tdx_varint(raw, pos)
            _rev1, pos = decode_tdx_varint(raw, pos)
            _rev2, pos = decode_tdx_varint(raw, pos)
            vol, pos = decode_tdx_varint(raw, pos)
            _cur_vol, pos = decode_tdx_varint(raw, pos)
            amt_raw = struct.unpack_from("<I", raw, pos)[0]
            pos += 4
            amount = round(decode_tdx_float_vol(amt_raw), 2)
            inner_vol, pos = decode_tdx_varint(raw, pos)
            outer_vol, pos = decode_tdx_varint(raw, pos)
            _rev3, pos = decode_tdx_varint(raw, pos)
            _rev4, pos = decode_tdx_varint(raw, pos)

            bids: list[dict[str, Any]] = []
            asks: list[dict[str, Any]] = []
            for lvl in range(1, 6):
                bp_diff, pos = decode_tdx_varint(raw, pos)
                ap_diff, pos = decode_tdx_varint(raw, pos)
                bv, pos = decode_tdx_varint(raw, pos)
                av, pos = decode_tdx_varint(raw, pos)
                bids.append({"level": lvl, "price": round((price_i + bp_diff) / div, prec), "volume": max(0, bv)})
                asks.append({"level": lvl, "price": round((price_i + ap_diff) / div, prec), "volume": max(0, av)})

            # Skip trailing metadata fields
            if pos + 10 <= len(raw):
                pos += 2
                _rev5, pos = decode_tdx_varint(raw, pos)
                _rev6, pos = decode_tdx_varint(raw, pos)
                _rev7, pos = decode_tdx_varint(raw, pos)
                _rev8, pos = decode_tdx_varint(raw, pos)
                pos += 2

            price = round(price_i / div, prec)
            pre_close = round((price_i + last_close_diff) / div, prec)
            open_p = round((price_i + open_diff) / div, prec)
            high_p = round((price_i + high_diff) / div, prec)
            low_p = round((price_i + low_diff) / div, prec)
            change = round(price - pre_close, prec) if pre_close > 0 else 0.0
            pct_chg = round((price / pre_close - 1.0) * 100.0, 2) if pre_close > 0 else 0.0
            bid_sum = sum(x["volume"] for x in bids)
            ask_sum = sum(x["volume"] for x in asks)
            bid_ask_diff = bid_sum - ask_sum
            bid_ask_ratio = round(bid_ask_diff / (bid_sum + ask_sum) * 100.0, 2) if (bid_sum + ask_sum) > 0 else 0.0

            out.append(
                {
                    "symbol": code,
                    "name": self.resolved_names.get(code, {}).get("name") or code,
                    "market": "SH" if mkt_id == 1 else infer_market(code),
                    "price": price,
                    "pre_close": pre_close,
                    "open": open_p,
                    "high": high_p,
                    "low": low_p,
                    "change": change,
                    "pct_chg": pct_chg,
                    "volume": float(vol),
                    "amount": amount,
                    "turnover_rate": 0.0,
                    "vol_ratio": 0.0,
                    "inner_vol": float(max(0, inner_vol)),
                    "outer_vol": float(max(0, outer_vol)),
                    "bids": bids,
                    "asks": asks,
                    "bid1": bids[0]["price"] if bids else price,
                    "bid1_vol": bids[0]["volume"] if bids else 0.0,
                    "ask1": asks[0]["price"] if asks else price,
                    "ask1_vol": asks[0]["volume"] if asks else 0.0,
                    "bid_ask_diff": bid_ask_diff,
                    "bid_ask_ratio": bid_ask_ratio,
                    "data_source": "tdx_direct",
                }
            )
        return out

    def fetch_intraday_minute(self, symbol: str) -> dict[str, Any]:
        """Fetch today's 1-minute time-sharing data (cmd 0x051d) + VWAP."""
        sym = symbol.strip()
        quotes = self.fetch_batch_quotes([sym])
        q = quotes[0] if quotes else None
        pre_close = float(q["pre_close"]) if q and q.get("pre_close", 0) > 0 else 0.0
        prec = price_precision_for_symbol(sym)
        div = 1000.0 if is_etf_symbol(sym) else 100.0

        mkt = tdx_market_id(sym)
        payload = struct.pack("<H6sI", mkt, sym.encode("ascii"), 0)
        pkt = _build_tdx_packet(0x051D, payload, header_tag=0x001B0000)
        raw = self._session.request(pkt)
        if len(raw) < 6:
            raise RuntimeError(f"TDX minute data empty for {sym}")

        num = struct.unpack_from("<H", raw, 0)[0]
        pos = 4
        last_price_i = 0
        cum_vol = 0.0
        cum_amt = 0.0
        points: list[dict[str, Any]] = []

        minute_labels: list[str] = []
        for m in range(121):
            hh = 9 + (30 + m) // 60
            mm = (30 + m) % 60
            minute_labels.append(f"{hh:02d}:{mm:02d}")
        for m in range(1, 121):
            hh = 13 + m // 60
            mm = m % 60
            minute_labels.append(f"{hh:02d}:{mm:02d}")

        for idx in range(min(num, len(minute_labels))):
            if pos >= len(raw):
                break
            p_diff, pos = decode_tdx_varint(raw, pos)
            _avg_diff, pos = decode_tdx_varint(raw, pos)
            vol, pos = decode_tdx_varint(raw, pos)
            last_price_i += p_diff
            price = round(last_price_i / div, prec)
            if pre_close <= 0:
                pre_close = price
            v = float(max(0, vol))
            cum_vol += v
            cum_amt += price * v * 100.0
            avg_price = round(cum_amt / (cum_vol * 100.0), prec) if cum_vol > 0 else price
            pct_chg = round((price / pre_close - 1.0) * 100.0, 2) if pre_close > 0 else 0.0
            points.append(
                {
                    "time": minute_labels[idx],
                    "price": price,
                    "avg_price": avg_price,
                    "volume": v,
                    "amount": round(price * v * 100.0, 2),
                    "pct_chg": pct_chg,
                }
            )

        if not points:
            raise RuntimeError(f"TDX minute parsed 0 points for {sym}")

        return {
            "symbol": sym,
            "trade_date": today_shanghai().isoformat(),
            "pre_close": round(pre_close, prec),
            "points": points,
            "quote": q,
            "data_source": "tdx_direct",
        }

    def fetch_transaction_ticks(self, symbol: str, count: int = 30) -> list[dict[str, Any]]:
        """Fetch recent transaction ticks (cmd 0x0fc5)."""
        sym = symbol.strip()
        mkt = tdx_market_id(sym)
        prec = price_precision_for_symbol(sym)
        div = 1000.0 if is_etf_symbol(sym) else 100.0
        payload = struct.pack("<H6sHH", mkt, sym.encode("ascii"), 0, min(count, 80))
        pkt = _build_tdx_packet(0x0FC5, payload, header_tag=0x00170000)
        raw = self._session.request(pkt)
        if len(raw) < 2:
            return []
        num = struct.unpack_from("<H", raw, 0)[0]
        pos = 2
        last_price_i = 0
        ticks: list[dict[str, Any]] = []
        for _ in range(num):
            if pos + 2 > len(raw):
                break
            mins = struct.unpack_from("<H", raw, pos)[0]
            pos += 2
            hh, mm = mins // 60, mins % 60
            p_diff, pos = decode_tdx_varint(raw, pos)
            vol, pos = decode_tdx_varint(raw, pos)
            _num_orders, pos = decode_tdx_varint(raw, pos)
            bs_flag, pos = decode_tdx_varint(raw, pos)
            _rev, pos = decode_tdx_varint(raw, pos)
            last_price_i += p_diff
            price = round(last_price_i / div, prec)
            side = "B" if bs_flag == 0 else "S" if bs_flag == 1 else "M"
            ticks.append(
                {
                    "time": f"{hh:02d}:{mm:02d}",
                    "price": price,
                    "volume": float(max(0, vol)),
                    "amount": round(price * max(0, vol) * 100.0, 2),
                    "side": side,
                }
            )
        return ticks[-count:]

    def fetch_order_book(self, symbol: str) -> dict[str, Any]:
        sym = symbol.strip()
        quotes = self.fetch_batch_quotes([sym])
        if not quotes:
            raise RuntimeError(f"TDX order book empty for {sym}")
        q = quotes[0]
        try:
            ticks = self.fetch_transaction_ticks(sym, count=30)
        except Exception:
            ticks = []
        return {
            **q,
            "ticks": ticks,
        }

    def fetch_xdxr_info(self, symbol: str) -> list[dict[str, Any]]:
        """Fetch ex-dividend / split records (cmd 0x000f) for accurate adjustment factors."""
        sym = symbol.strip()
        mkt = tdx_market_id(sym)
        payload = struct.pack("<HB6s", 0x0001, mkt, sym.encode("ascii"))
        pkt = _build_tdx_packet(0x000F, payload, header_tag=0x001F0000)
        raw = self._session.request(pkt)
        if len(raw) < 11:
            return []
        pos = 9
        num = struct.unpack_from("<H", raw, pos)[0]
        pos += 2
        records: list[dict[str, Any]] = []
        for _ in range(num):
            if pos + 29 > len(raw):
                break
            pos += 8
            year = struct.unpack_from("<H", raw, pos)[0]
            month = raw[pos + 2]
            day = raw[pos + 3]
            cat = raw[pos + 4]
            pos += 5
            ev_payload = raw[pos : pos + 16]
            pos += 16
            if cat == 1 and 1990 <= year <= 2100 and 1 <= month <= 12 and 1 <= day <= 31:
                fenhong, peigujia, songzhuangu, peigu = struct.unpack("<ffff", ev_payload)
                records.append(
                    {
                        "trade_date": f"{year:04d}-{month:02d}-{day:02d}",
                        "fenhong": fenhong,
                        "peigujia": peigujia,
                        "songzhuangu": songzhuangu,
                        "peigu": peigu,
                    }
                )
        return records

    def fetch_kline(
        self,
        symbol: str,
        period: str = "daily",
        count: int = 120,
        adjust: str = "qfq",
    ) -> list[dict[str, Any]]:
        """Fetch multi-period K-lines (5m/15m/30m/60m/daily/weekly/monthly) via TDX cmd 0x052d."""
        sym = symbol.strip()
        cat = _PERIOD_TO_TDX_CATEGORY.get(period, 9)
        mkt = tdx_market_id(sym)
        req_count = min(max(count, 20), 400)
        payload = struct.pack(
            "<H6sHHHHIIH",
            mkt,
            sym.encode("ascii"),
            cat,
            1,
            0,
            req_count,
            0,
            0,
            0,
        )
        pkt = _build_tdx_packet(0x052D, payload, header_tag=0x01086401)
        raw = self._session.request(pkt)
        if len(raw) < 2:
            raise RuntimeError(f"TDX K-line empty for {sym}")

        num = struct.unpack_from("<H", raw, 0)[0]
        pos = 2
        prec = price_precision_for_symbol(sym)
        div = 1000.0 if is_etf_symbol(sym) else 100.0
        is_intraday = period in {"5m", "15m", "30m", "60m"}

        bars: list[dict[str, Any]] = []
        pre_diff_base = 0
        prev_close: float | None = None

        for _ in range(num):
            if pos + 4 > len(raw):
                break
            if is_intraday:
                zipday, tmins = struct.unpack_from("<HH", raw, pos)
                pos += 4
                year = (zipday >> 11) + 2004
                month = (zipday % 2048) // 100
                day = (zipday % 2048) % 100
                hh, mm = tmins // 60, tmins % 60
                dkey = f"{year:04d}-{month:02d}-{day:02d} {hh:02d}:{mm:02d}"
            else:
                zipday = struct.unpack_from("<I", raw, pos)[0]
                pos += 4
                year = zipday // 10000
                month = (zipday % 10000) // 100
                day = zipday % 100
                dkey = f"{year:04d}-{month:02d}-{day:02d}"

            o_diff, pos = decode_tdx_varint(raw, pos)
            c_diff, pos = decode_tdx_varint(raw, pos)
            h_diff, pos = decode_tdx_varint(raw, pos)
            l_diff, pos = decode_tdx_varint(raw, pos)
            vol_raw, amt_raw = struct.unpack_from("<II", raw, pos)
            pos += 8

            open_i = o_diff + pre_diff_base
            close_i = open_i + c_diff
            high_i = open_i + h_diff
            low_i = open_i + l_diff
            pre_diff_base = close_i

            open_p = round(open_i / div, prec)
            close_p = round(close_i / div, prec)
            high_p = round(high_i / div, prec)
            low_p = round(low_i / div, prec)
            if close_p <= 0:
                continue

            if prev_close is None:
                prev_close = open_p if open_p > 0 else close_p
            vol_hands = round(decode_tdx_float_vol(vol_raw) / 100.0, 2)
            amount_yuan = round(decode_tdx_float_vol(amt_raw), 2)
            pct_chg = round((close_p / prev_close - 1.0) * 100.0, 2) if prev_close > 0 else 0.0
            amplitude = round((high_p - low_p) / prev_close * 100.0, 2) if prev_close > 0 else 0.0
            lim_flags = evaluate_limit_flags(sym, open_p, high_p, low_p, close_p, prev_close)

            bars.append(
                {
                    "trade_date": dkey,
                    "symbol": sym,
                    "open": open_p,
                    "high": high_p,
                    "low": low_p,
                    "close": close_p,
                    "pre_close": round(prev_close, prec),
                    "pct_chg": pct_chg,
                    "volume": vol_hands,
                    "amount": amount_yuan,
                    "turnover_rate": 0.0,
                    "amplitude": amplitude,
                    "adj_factor": 1.0,
                    "hfq_open": open_p,
                    "hfq_high": high_p,
                    "hfq_low": low_p,
                    "hfq_close": close_p,
                    **lim_flags,
                    "is_suspended": vol_hands <= 0,
                }
            )
            prev_close = close_p

        if not bars:
            raise RuntimeError(f"TDX K-line parsed 0 bars for {sym}")

        if not is_intraday and adjust in {"qfq", "hfq"}:
            try:
                xdxr = self.fetch_xdxr_info(sym)
                if xdxr:
                    bars = apply_xdxr_adjustment(bars, xdxr, adjust=adjust, precision=prec)
            except Exception as exc:
                logger.debug("TDX XDXR adjustment skipped for %s: %s", sym, exc)

        return bars[-count:]

    def fetch_indices(self) -> list[dict[str, Any]]:
        specs = [
            ("000001", "SH", "上证指数"),
            ("399001", "SZ", "深证成指"),
            ("399006", "SZ", "创业板指"),
            ("000688", "SH", "科创50"),
            ("000300", "SH", "沪深300"),
        ]
        # Note: 000001 SH index requires explicit mkt=1 so send custom batch
        payload = bytearray()
        payload.extend(bytes.fromhex("0500000000000000"))
        payload.extend(struct.pack("<H", len(specs)))
        for code, mkt_str, _nm in specs:
            payload.extend(struct.pack("<B6s", 1 if mkt_str == "SH" else 0, code.encode("ascii")))
        pkt = _build_tdx_packet(0x053E, bytes(payload), header_tag=0x02060000)
        raw = self._session.request(pkt)
        parsed = self._parse_quotes_response(raw)
        if not parsed:
            raise RuntimeError("TDX direct returned empty indices")
        out: list[dict[str, Any]] = []
        for idx, (code, _mkt_str, name) in enumerate(specs):
            if idx < len(parsed) and parsed[idx]["price"] > 0:
                q = parsed[idx]
                out.append(
                    {
                        "symbol": code,
                        "name": name,
                        "price": round(q["price"], 2),
                        "change": round(q["change"], 2),
                        "pct_chg": round(q["pct_chg"], 2),
                        "amount": q["amount"],
                    }
                )
        if not out:
            raise RuntimeError("TDX direct indices had 0 valid prices")
        return out

    def fetch_core_bid_ask(self, symbol: str) -> dict[str, Any] | None:
        return self.fetch_order_book(symbol)

    def fetch_market_breadth(self) -> dict[str, Any]:
        raise NotImplementedError("Market breadth uses AKShare")

    def fetch_news(self, limit: int = 30) -> list[dict[str, Any]]:
        raise NotImplementedError("News uses AKShare CLS")

    def fetch_capital_flow(self, symbol: str) -> dict[str, Any]:
        raise NotImplementedError("Capital flow uses AKShare")

    def fetch_pre_auction_ticks(self, symbol: str, trade_date: date) -> list[dict[str, Any]]:
        raise NotImplementedError("Pre-auction ticks use AKShare/TDX gateway")

    def fetch_auction_market_stats(self, trade_date: date) -> dict[str, Any]:
        raise NotImplementedError("Auction market stats use AKShare")

    def fetch_closing_auction_anomalies(
        self, symbols: list[str], trade_date: date
    ) -> list[dict[str, Any]]:
        raise NotImplementedError("Closing anomalies use AKShare")
