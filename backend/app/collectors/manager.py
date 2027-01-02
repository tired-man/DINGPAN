"""Unified DataCollectorManager implementing TDX -> Tencent/Sina -> AKShare -> Cached -> Mock.

Core rules:
- Respects `DATA_PROVIDER` (`auto` | `tdx` | `tencent` | `akshare` | `mock`) and `DATA_MODE`.
- Non-trading hours serve local cache without polling upstream APIs, EXCEPT on a cold cache miss
  where a single one-shot live fetch populates a long-TTL (600s) cache before ever falling back to Mock.
- Repeated upstream failures open a per-provider circuit breaker and transparently degrade
  to the next provider -> Cached -> structured Mock so the service NEVER crashes.
- Tracks real-time data status (`Live` / `Cached` / `Mock`) in `runtime_state`.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.collectors.akshare_adapter import AKShareAdapter
from app.collectors.base import CircuitBreaker
from app.collectors.mock_provider import MockMarketAdapter
from app.collectors.stock_directory import (
    enrich_stock_info,
    infer_market,
    lookup_stock,
    upsert_stock_directory_entry,
)
from app.collectors.tdx_adapter import TdxAdapter
from app.collectors.tdx_direct_adapter import TdxDirectAdapter
from app.collectors.tencent_adapter import TencentSinaAdapter
from app.collectors.tushare_adapter import TushareProAdapter
from app.config import get_settings
from app.db.models import AuctionTick, MarketSentimentSnapshot, NewsItem
from app.runtime_state import DataSourceStatus, runtime_state
from app.timezone import is_active_market_window, latest_trading_day

logger = logging.getLogger("dingpan.collectors.manager")

OFF_HOURS_CACHE_TTL = 600.0


class _TTLCache:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._store: dict[str, tuple[float, Any, DataSourceStatus]] = {}

    def get(self, key: str, allow_stale: bool = False) -> tuple[Any, DataSourceStatus] | None:
        with self._lock:
            entry = self._store.get(key)
        if not entry:
            return None
        expires_at, val, src = entry
        if allow_stale or time.monotonic() < expires_at:
            return val, src
        return None

    def set(self, key: str, value: Any, ttl: float, status: DataSourceStatus) -> None:
        with self._lock:
            if len(self._store) > 1500:
                now = time.monotonic()
                expired = [k for k, (exp, _, _) in self._store.items() if exp < now]
                for k in expired[:500]:
                    self._store.pop(k, None)
            self._store[key] = (time.monotonic() + ttl, value, status)

    def clear(self) -> None:
        with self._lock:
            self._store.clear()


class _KeyedSingleflight:
    """Coalesce concurrent cache misses on the exact same cache_key so upstream is called once."""

    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._locks: dict[str, threading.Lock] = {}

    def lock_for(self, key: str) -> threading.Lock:
        with self._guard:
            if len(self._locks) > 512:
                unlocked = [k for k, lk in self._locks.items() if not lk.locked()]
                for k in unlocked[:256]:
                    self._locks.pop(k, None)
            lk = self._locks.get(key)
            if lk is None:
                lk = threading.Lock()
                self._locks[key] = lk
            return lk


class DataCollectorManager:
    """Orchestrates TDX (gateway/dir & built-in TCP), Tencent/Sina, AKShare, Tushare Pro, cache & Mock."""

    def __init__(self) -> None:
        self.tdx = TdxAdapter()
        self.tdx_direct = TdxDirectAdapter()
        self.tencent = TencentSinaAdapter()
        self.akshare = AKShareAdapter()
        self.tushare = TushareProAdapter()
        self.mock = MockMarketAdapter()
        self.breaker = CircuitBreaker(failure_threshold=2, cooldown_seconds=120.0)
        self.cache = _TTLCache()
        self._singleflight = _KeyedSingleflight()
        self.executor = ThreadPoolExecutor(max_workers=8, thread_name_prefix="dingpan-io")

    def _ordered_providers(
        self, candidates: list[tuple[str, Callable[[], Any]]]
    ) -> list[tuple[str, Callable[[], Any]]]:
        """Filter and prioritize candidate providers according to DATA_PROVIDER setting."""
        settings = get_settings()
        pref = settings.data_provider
        if pref == "mock" or settings.data_mode == "mock":
            return []

        available = []
        for name, fn in candidates:
            if name == "tdx" and not self.tdx.is_available:
                continue
            if name == "tdx_direct" and not self.tdx_direct.is_available:
                continue
            if name == "tushare" and not self.tushare.enabled:
                continue
            available.append((name, fn))

        if pref == "auto":
            return available

        preferred = [(name, fn) for name, fn in available if name == pref]
        others = [(name, fn) for name, fn in available if name != pref]
        return preferred + others

    def _run_with_fallback(
        self,
        cache_key: str,
        endpoint_key: str,
        providers: list[tuple[str, Callable[[], Any]]],
        mock_fn: Callable[[], Any],
        ttl: float = 60.0,
        force_live: bool = False,
        db_cache_fn=None,
    ) -> tuple[Any, DataSourceStatus]:
        # 1. Lock-free fast path on fresh memory cache hit
        if not force_live:
            cached = self.cache.get(cache_key, allow_stale=False)
            if cached is not None:
                val, orig_status = cached
                effective: DataSourceStatus = "Mock" if orig_status == "Mock" else "Cached"
                return val, effective

        # Coalesce concurrent identical cache misses via Singleflight per-key lock
        key_lock = self._singleflight.lock_for(cache_key)
        with key_lock:
            if not force_live:
                cached = self.cache.get(cache_key, allow_stale=False)
                if cached is not None:
                    val, orig_status = cached
                    effective = "Mock" if orig_status == "Mock" else "Cached"
                    return val, effective

            settings = get_settings()
            mode = settings.data_mode
            active_window = is_active_market_window()
            eff_ttl = ttl if active_window else max(ttl, OFF_HOURS_CACHE_TTL)

            # 2. Outside trading hours in `auto` mode: prefer any non-Mock stale cache or non-Mock DB cache first
            if mode == "auto" and not force_live and not active_window:
                stale = self.cache.get(cache_key, allow_stale=True)
                if stale is not None and stale[1] != "Mock":
                    self.cache.set(cache_key, stale[0], ttl=OFF_HOURS_CACHE_TTL, status="Cached")
                    runtime_state.mark_data_status("Cached", provider="cache", endpoint=endpoint_key)
                    return stale[0], "Cached"
                if db_cache_fn is not None:
                    try:
                        db_val = db_cache_fn()
                        if db_val:
                            self.cache.set(cache_key, db_val, ttl=OFF_HOURS_CACHE_TTL, status="Cached")
                            runtime_state.mark_data_status("Cached", provider="database", endpoint=endpoint_key)
                            return db_val, "Cached"
                    except Exception:
                        pass

            # 3. Try live provider chain (active window, live/force_live, OR cold cache miss off-hours!)
            ordered = self._ordered_providers(providers)
            if mode != "mock" and ordered:
                last_exc: Exception | None = None
                for prov_name, fn in ordered:
                    cb_key = f"{prov_name}:{endpoint_key}"
                    if not force_live and self.breaker.is_open(cb_key):
                        continue
                    try:
                        data = fn()
                        self.breaker.record_success(cb_key)
                        self.cache.set(cache_key, data, ttl=eff_ttl, status="Live")
                        runtime_state.mark_data_status("Live", provider=prov_name, error=None, endpoint=endpoint_key)
                        return data, "Live"
                    except NotImplementedError:
                        continue
                    except Exception as exc:
                        last_exc = exc
                        self.breaker.record_failure(cb_key)
                        logger.warning(
                            "Live collector '%s' degraded (%s): %s",
                            cb_key,
                            type(exc).__name__,
                            exc,
                        )
                if last_exc is not None:
                    runtime_state.mark_data_status("Cached", error=f"{endpoint_key}: {last_exc}", endpoint=endpoint_key)

            # 4. Degrade to stale memory cache (non-Mock preferred) -> non-Mock DB cache -> structured Mock
            stale = self.cache.get(cache_key, allow_stale=True)
            if stale is not None and stale[1] != "Mock":
                runtime_state.mark_data_status("Cached", provider="cache", endpoint=endpoint_key)
                return stale[0], "Cached"

            if db_cache_fn is not None:
                try:
                    db_val = db_cache_fn()
                    if db_val:
                        self.cache.set(cache_key, db_val, ttl=180.0, status="Cached")
                        runtime_state.mark_data_status("Cached", provider="database", endpoint=endpoint_key)
                        return db_val, "Cached"
                except Exception:
                    pass

            mock_data = mock_fn()
            self.cache.set(cache_key, mock_data, ttl=min(ttl, 45.0), status="Mock")
            runtime_state.mark_data_status("Mock", provider="mock", endpoint=endpoint_key)
            return mock_data, "Mock"

    def resolve_stock_info(
        self, symbol: str, db: Session | None = None, allow_live: bool = True
    ) -> dict[str, Any]:
        """Resolve accurate Chinese name, market (SH/SZ/BJ), asset_type & precision for any 6-digit code."""
        sym = symbol.strip()
        if db is not None:
            found = lookup_stock(db, sym)
            if found and found["name"] != sym:
                return found

        # Check adapter in-memory caches first
        for adapter in (self.tdx, self.tencent):
            cached_info = adapter.resolved_names.get(sym)
            if cached_info and cached_info.get("name") and cached_info["name"] != sym:
                if db is not None:
                    return upsert_stock_directory_entry(
                        db,
                        sym,
                        cached_info["name"],
                        cached_info.get("market"),
                        cached_info.get("industry", ""),
                    )
                return enrich_stock_info(cached_info)

        # Perform fast live resolution via TDX / Tencent when permitted
        settings = get_settings()
        if allow_live and settings.data_mode != "mock" and settings.data_provider != "mock":
            resolvers = self._ordered_providers(
                [
                    ("tdx", lambda: self.tdx.resolve_stock_info(sym)),
                    ("tencent", lambda: self.tencent.resolve_stock_info(sym)),
                ]
            )
            for _prov, fn in resolvers:
                try:
                    info = fn()
                    if info and info.get("name") and info["name"] != sym:
                        if db is not None:
                            return upsert_stock_directory_entry(
                                db,
                                sym,
                                info["name"],
                                info.get("market"),
                                info.get("industry", ""),
                            )
                        return enrich_stock_info(info)
                except Exception:
                    continue

        return enrich_stock_info(
            {
                "symbol": sym,
                "name": sym,
                "market": infer_market(sym),
                "industry": "",
            }
        )

    def get_indices(self, force_live: bool = False) -> tuple[list[dict[str, Any]], DataSourceStatus]:
        return self._run_with_fallback(
            cache_key="indices",
            endpoint_key="indices",
            providers=[
                ("tdx", self.tdx.fetch_indices),
                ("tencent", self.tencent.fetch_indices),
                ("akshare", self.akshare.fetch_indices),
            ],
            mock_fn=self.mock.fetch_indices,
            ttl=30.0,
            force_live=force_live,
        )

    def get_market_breadth(
        self, db: Session | None = None, force_live: bool = False
    ) -> tuple[dict[str, Any], DataSourceStatus]:
        latest_td = latest_trading_day()

        def _db_fallback():
            if db is None:
                return None
            snap = db.scalar(
                select(MarketSentimentSnapshot)
                .where(
                    MarketSentimentSnapshot.data_source != "mock",
                    MarketSentimentSnapshot.trade_date >= latest_td,
                )
                .order_by(MarketSentimentSnapshot.snapshot_time.desc())
                .limit(1)
            )
            if not snap:
                return None
            return {
                "trade_date": snap.trade_date,
                "up_count": snap.up_count,
                "down_count": snap.down_count,
                "flat_count": snap.flat_count,
                "limit_up_count": snap.limit_up_count,
                "limit_down_count": snap.limit_down_count,
                "broken_board_count": snap.broken_board_count,
                "broken_board_rate": snap.broken_board_rate,
                "max_consecutive_boards": snap.max_consecutive_boards,
                "prev_limit_up_premium": snap.prev_limit_up_premium,
                "total_market_amount": snap.total_market_amount,
                "vol_change_ratio": snap.vol_change_ratio,
            }

        data, status = self._run_with_fallback(
            cache_key="market_breadth",
            endpoint_key="breadth",
            providers=[
                ("tdx", self.tdx.fetch_market_breadth),
                ("akshare", self.akshare.fetch_market_breadth),
            ],
            mock_fn=self.mock.fetch_market_breadth,
            ttl=45.0,
            force_live=force_live,
            db_cache_fn=_db_fallback,
        )
        # Refine vol_change_ratio vs prior day's last real snapshot if live defaulted to 1.0
        if db is not None and status == "Live" and data.get("total_market_amount", 0) > 0:
            prev_snap = db.scalar(
                select(MarketSentimentSnapshot)
                .where(
                    MarketSentimentSnapshot.trade_date < data["trade_date"],
                    MarketSentimentSnapshot.data_source != "mock",
                )
                .order_by(MarketSentimentSnapshot.trade_date.desc(), MarketSentimentSnapshot.snapshot_time.desc())
                .limit(1)
            )
            if prev_snap and prev_snap.total_market_amount > 0:
                data["vol_change_ratio"] = round(
                    data["total_market_amount"] / prev_snap.total_market_amount, 3
                )
        return data, status

    def get_news(
        self, limit: int = 30, db: Session | None = None, force_live: bool = False
    ) -> tuple[list[dict[str, Any]], DataSourceStatus]:
        def _db_fallback():
            if db is None:
                return None
            rows = db.scalars(
                select(NewsItem)
                .where(~NewsItem.source.ilike("%mock%"), ~NewsItem.source.ilike("%模拟%"))
                .order_by(NewsItem.published_at.desc())
                .limit(limit)
            ).all()
            if not rows:
                return None
            import json

            return [
                {
                    "id": r.id,
                    "source": r.source,
                    "published_at": r.published_at,
                    "title": r.title,
                    "content": r.content,
                    "content_hash": r.content_hash,
                    "sentiment": r.sentiment,
                    "impact_level": r.impact_level,
                    "related_sectors": json.loads(r.related_sectors_json or "[]"),
                    "related_stocks": json.loads(r.related_stocks_json or "[]"),
                    "ai_summary": r.ai_summary,
                    "ai_processed": r.ai_processed,
                }
                for r in rows
            ]

        return self._run_with_fallback(
            cache_key=f"news:{limit}",
            endpoint_key="news",
            providers=[("akshare", lambda: self.akshare.fetch_news(limit=limit))],
            mock_fn=lambda: self.mock.fetch_news(limit=limit),
            ttl=40.0,
            force_live=force_live,
            db_cache_fn=_db_fallback,
        )

    def get_kline(
        self,
        symbol: str,
        period: str = "daily",
        count: int = 120,
        adjust: str = "qfq",
        force_live: bool = False,
    ) -> tuple[list[dict[str, Any]], DataSourceStatus]:
        sym = symbol.strip()
        adj = adjust if adjust in {"qfq", "hfq", "none"} else "qfq"
        is_min = period in {"5m", "15m", "30m", "60m"}
        ttl = 20.0 if is_min else 90.0

        def _call_kline(adapter_fn):
            try:
                return adapter_fn(sym, period=period, count=count, adjust=adj)
            except TypeError:
                return adapter_fn(sym, period=period, count=count)

        providers: list[tuple[str, Callable[[], Any]]] = [
            ("tencent", lambda: _call_kline(self.tencent.fetch_kline)),
            ("tdx_direct", lambda: _call_kline(self.tdx_direct.fetch_kline)),
            ("akshare", lambda: _call_kline(self.akshare.fetch_kline)),
        ]
        if not is_min:
            providers.insert(0, ("tdx", lambda: _call_kline(self.tdx.fetch_kline)))
        return self._run_with_fallback(
            cache_key=f"kline:{sym}:{period}:{adj}:{count}",
            endpoint_key="kline",
            providers=providers,
            mock_fn=lambda: self.mock.fetch_kline(sym, period=period, count=count, adjust=adj),
            ttl=ttl,
            force_live=force_live,
        )

    def get_intraday_minute(
        self, symbol: str, force_live: bool = False
    ) -> tuple[dict[str, Any], DataSourceStatus]:
        """Fetch today's 1-minute time-sharing chart (price + VWAP + volume)."""
        sym = symbol.strip()
        return self._run_with_fallback(
            cache_key=f"minute:{sym}",
            endpoint_key="minute",
            providers=[
                ("tencent", lambda: self.tencent.fetch_intraday_minute(sym)),
                ("tdx_direct", lambda: self.tdx_direct.fetch_intraday_minute(sym)),
            ],
            mock_fn=lambda: self.mock.fetch_intraday_minute(sym),
            ttl=8.0,
            force_live=force_live,
        )

    def get_order_book(
        self, symbol: str, force_live: bool = False
    ) -> tuple[dict[str, Any], DataSourceStatus]:
        """Fetch complete 5-level bid/ask order book + recent transaction ticks."""
        sym = symbol.strip()
        return self._run_with_fallback(
            cache_key=f"orderbook:{sym}",
            endpoint_key="orderbook",
            providers=[
                ("tencent", lambda: self.tencent.fetch_order_book(sym)),
                ("tdx_direct", lambda: self.tdx_direct.fetch_order_book(sym)),
                ("tdx", lambda: self.tdx.fetch_core_bid_ask(sym)),
            ],
            mock_fn=lambda: self.mock.fetch_order_book(sym),
            ttl=5.0,
            force_live=force_live,
        )

    def get_realtime_snapshot(
        self, symbol: str, force_live: bool = False
    ) -> tuple[dict[str, Any], DataSourceStatus, dict[str, Any], DataSourceStatus]:
        """Fetch intraday 1-min chart + 5-level order book in one coalesced/parallel operation."""
        sym = symbol.strip()
        min_payload, min_status = self.get_intraday_minute(sym, force_live=force_live)
        embedded_q = min_payload.get("quote") if isinstance(min_payload, dict) else None
        if (
            isinstance(embedded_q, dict)
            and float(embedded_q.get("price") or 0.0) > 0
            and embedded_q.get("bids")
        ):
            # Tencent minute/query already includes the full 5-level quote + ticks -> zero extra HTTP call!
            self.cache.set(f"orderbook:{sym}", embedded_q, ttl=5.0, status=min_status)
            return min_payload, min_status, embedded_q, min_status

        book_payload, book_status = self.get_order_book(sym, force_live=force_live)
        return min_payload, min_status, book_payload, book_status

    def get_batch_quotes(
        self, symbols: list[str], force_live: bool = False
    ) -> tuple[list[dict[str, Any]], DataSourceStatus]:
        """Fetch real-time batch quotes for watchlist rendering in a single upstream call."""
        cleaned = list(dict.fromkeys(s.strip() for s in symbols if s and len(s.strip()) == 6 and s.strip().isdigit()))[:80]
        if not cleaned:
            return [], "Cached"
        key = "batch_quotes:" + ",".join(sorted(cleaned))
        return self._run_with_fallback(
            cache_key=key,
            endpoint_key="quotes",
            providers=[
                ("tencent", lambda: self.tencent.fetch_batch_quotes(cleaned)),
                ("tdx_direct", lambda: self.tdx_direct.fetch_batch_quotes(cleaned)),
            ],
            mock_fn=lambda: self.mock.fetch_batch_quotes(cleaned),
            ttl=6.0,
            force_live=force_live,
        )

    def get_market_depth(
        self, trade_date: date | None = None, force_live: bool = False
    ) -> tuple[dict[str, Any], DataSourceStatus]:
        """Fetch industry/concept sector rankings, consecutive-board ladder, broken & limit-down pools."""
        td = trade_date or latest_trading_day()
        return self._run_with_fallback(
            cache_key=f"market_depth:{td.isoformat()}",
            endpoint_key="depth",
            providers=[
                ("akshare", lambda: self.akshare.fetch_market_depth(td)),
            ],
            mock_fn=lambda: self.mock.fetch_market_depth(td),
            ttl=45.0,
            force_live=force_live,
        )

    def get_capital_flow(
        self, symbol: str, force_live: bool = False
    ) -> tuple[dict[str, Any], DataSourceStatus]:
        sym = symbol.strip()
        return self._run_with_fallback(
            cache_key=f"flow:{sym}",
            endpoint_key="flow",
            providers=[
                ("tdx", lambda: self.tdx.fetch_capital_flow(sym)),
                ("akshare", lambda: self.akshare.fetch_capital_flow(sym)),
            ],
            mock_fn=lambda: self.mock.fetch_capital_flow(sym),
            ttl=90.0,
            force_live=force_live,
        )

    def _resolve_prior_close(self, symbol: str, trade_date: date) -> float | None:
        """Best-effort real prior close for accurate pre-auction gap_pct calculation."""
        try:
            bars, st = self.get_kline(symbol, period="daily", count=5)
            if bars and st != "Mock":
                if str(bars[-1].get("trade_date", ""))[:10] == trade_date.isoformat():
                    pc = float(bars[-1].get("pre_close") or 0.0)
                    if pc > 0:
                        return pc
                    if len(bars) >= 2:
                        return float(bars[-2].get("close") or 0.0) or None
                return float(bars[-1].get("close") or 0.0) or None
        except Exception:
            pass
        return None

    def get_pre_auction_ticks(
        self,
        symbol: str,
        trade_date: date | None = None,
        db: Session | None = None,
        force_live: bool = False,
    ) -> tuple[list[dict[str, Any]], DataSourceStatus]:
        td = trade_date or latest_trading_day()
        sym = symbol.strip()

        def _db_fallback():
            if db is None:
                return None
            rows = db.scalars(
                select(AuctionTick)
                .where(
                    AuctionTick.trade_date == td,
                    AuctionTick.symbol == sym,
                    AuctionTick.data_source != "mock",
                )
                .order_by(AuctionTick.tick_time.asc())
            ).all()
            if not rows:
                return None
            return [
                {
                    "trade_date": r.trade_date,
                    "symbol": r.symbol,
                    "tick_time": r.tick_time,
                    "price": r.price,
                    "pre_close": r.pre_close,
                    "pct_chg": r.pct_chg,
                    "volume": r.volume,
                    "amount": r.amount,
                    "unmatched_volume": r.unmatched_volume,
                    "phase": r.phase,
                    "data_source": r.data_source,
                }
                for r in rows
            ]

        def _fetch_ak_pre_min():
            pc = self._resolve_prior_close(sym, td)
            return self.akshare.fetch_pre_auction_ticks(sym, td, pre_close=pc)

        def _fetch_tushare_open_auction():
            rows = self.tushare.fetch_live_open_auction(td, symbol=sym) or self.tushare.fetch_historical_open_auction(td, symbol=sym)
            if not rows:
                raise RuntimeError(f"Tushare auction empty for {sym}")
            r = rows[0]
            price = float(r.get("price") or r.get("open") or 0.0)
            pc = float(r.get("pre_close") or self._resolve_prior_close(sym, td) or price)
            if price <= 0:
                raise RuntimeError(f"Tushare auction invalid price for {sym}")
            pct = round((price / pc - 1.0) * 100.0, 2) if pc > 0 else 0.0
            return [
                {
                    "trade_date": td,
                    "symbol": sym,
                    "tick_time": "09:25:00",
                    "price": price,
                    "pre_close": pc,
                    "pct_chg": pct,
                    "volume": float(r.get("vol") or 0.0),
                    "amount": float(r.get("amount") or 0.0),
                    "unmatched_volume": None,
                    "phase": "locked_920_925",
                    "data_source": "tushare",
                }
            ]

        return self._run_with_fallback(
            cache_key=f"auction_ticks:{sym}:{td.isoformat()}",
            endpoint_key="pre_min",
            providers=[
                ("tdx", lambda: self.tdx.fetch_pre_auction_ticks(sym, td)),
                ("tushare", _fetch_tushare_open_auction),
                ("akshare", _fetch_ak_pre_min),
            ],
            mock_fn=lambda: self.mock.fetch_pre_auction_ticks(sym, td),
            ttl=20.0,
            force_live=force_live,
            db_cache_fn=_db_fallback,
        )

    def get_auction_market_stats(
        self, trade_date: date | None = None, force_live: bool = False
    ) -> tuple[dict[str, Any], DataSourceStatus]:
        td = trade_date or latest_trading_day()
        return self._run_with_fallback(
            cache_key=f"auction_market:{td.isoformat()}",
            endpoint_key="auction_market",
            providers=[("akshare", lambda: self.akshare.fetch_auction_market_stats(td))],
            mock_fn=lambda: self.mock.fetch_auction_market_stats(td),
            ttl=30.0,
            force_live=force_live,
        )

    def get_closing_auction_anomalies(
        self, symbols: list[str], trade_date: date | None = None, force_live: bool = False
    ) -> tuple[list[dict[str, Any]], DataSourceStatus]:
        td = trade_date or latest_trading_day()
        capped = list(dict.fromkeys(symbols))[:20]
        return self._run_with_fallback(
            cache_key=f"closing_anomalies:{td.isoformat()}:{','.join(sorted(capped))}",
            endpoint_key="closing",
            providers=[("akshare", lambda: self.akshare.fetch_closing_auction_anomalies(capped, td))],
            mock_fn=lambda: self.mock.fetch_closing_auction_anomalies(capped, td),
            ttl=60.0,
            force_live=force_live,
        )

    def get_core_bid_ask(
        self, symbol: str, allowed_core_symbols: set[str], force_live: bool = False
    ) -> dict[str, Any] | None:
        """Guard bid/ask polling strictly to is_auction_core=True (<= 20 stocks)."""
        max_core = get_settings().max_auction_core_stocks
        if len(allowed_core_symbols) > max_core or symbol not in allowed_core_symbols:
            raise ValueError(
                f"stock_bid_ask_em strictly limited to is_auction_core=True (<= {max_core} stocks)"
            )
        val, _ = self._run_with_fallback(
            cache_key=f"bid_ask:{symbol}",
            endpoint_key="bid_ask",
            providers=[
                ("tdx", lambda: self.tdx.fetch_core_bid_ask(symbol)),
                ("tencent", lambda: self.tencent.fetch_core_bid_ask(symbol)),
                ("tdx_direct", lambda: self.tdx_direct.fetch_core_bid_ask(symbol)),
                ("akshare", lambda: self.akshare.fetch_core_bid_ask(symbol)),
            ],
            mock_fn=lambda: self.mock.fetch_core_bid_ask(symbol),
            ttl=10.0,
            force_live=force_live,
        )
        return val


collector_manager = DataCollectorManager()
