"""Unified DataCollectorManager implementing Live -> Cached -> Mock auto-degradation.

Core rules:
- Non-trading hours serve local cache without hammering upstream free APIs.
- Repeated upstream failures open the circuit breaker and transparently degrade
  to Cached or Mock data so the service NEVER crashes.
- Tracks real-time data status (`Live` / `Cached` / `Mock`) in `runtime_state`.
"""

from __future__ import annotations

import logging
import time
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.collectors.akshare_adapter import AKShareAdapter
from app.collectors.base import CircuitBreaker
from app.collectors.mock_provider import MockMarketAdapter
from app.collectors.tushare_adapter import TushareProAdapter
from app.config import get_settings
from app.db.models import AuctionTick, MarketSentimentSnapshot, NewsItem
from app.runtime_state import DataSourceStatus, runtime_state
from app.timezone import is_active_market_window, latest_trading_day, now_shanghai

logger = logging.getLogger("dingpan.collectors.manager")


class _TTLCache:
    def __init__(self) -> None:
        self._store: dict[str, tuple[float, Any, DataSourceStatus]] = {}

    def get(self, key: str, allow_stale: bool = False) -> tuple[Any, DataSourceStatus] | None:
        entry = self._store.get(key)
        if not entry:
            return None
        expires_at, val, src = entry
        if allow_stale or time.monotonic() < expires_at:
            return val, src
        return None

    def set(self, key: str, value: Any, ttl: float, status: DataSourceStatus) -> None:
        self._store[key] = (time.monotonic() + ttl, value, status)

    def clear(self) -> None:
        self._store.clear()


class DataCollectorManager:
    """Orchestrates AKShare, Tushare Pro, local cache, and structured Mock fallback."""

    def __init__(self) -> None:
        self.akshare = AKShareAdapter()
        self.tushare = TushareProAdapter()
        self.mock = MockMarketAdapter()
        self.breaker = CircuitBreaker(failure_threshold=2, cooldown_seconds=120.0)
        self.cache = _TTLCache()

    def _should_try_live(self, force_live: bool = False) -> bool:
        mode = get_settings().data_mode
        if mode == "mock":
            return False
        if mode == "live" or force_live:
            return True
        # In `auto` mode, prefer cache outside active trading hours unless no cache exists
        return is_active_market_window()

    def _run_with_fallback(
        self,
        cache_key: str,
        endpoint_key: str,
        live_fn,
        mock_fn,
        ttl: float = 60.0,
        force_live: bool = False,
        db_cache_fn=None,
    ) -> tuple[Any, DataSourceStatus]:
        mode = get_settings().data_mode

        # 1. Fresh memory cache hit (unless force_live)
        if not force_live:
            cached = self.cache.get(cache_key, allow_stale=False)
            if cached is not None:
                val, orig_status = cached
                effective: DataSourceStatus = "Mock" if orig_status == "Mock" else "Cached"
                return val, effective

        # 2. Outside trading hours in `auto` mode: check stale memory cache or DB cache first
        if mode == "auto" and not force_live and not is_active_market_window():
            stale = self.cache.get(cache_key, allow_stale=True)
            if stale is not None:
                runtime_state.mark_data_status("Cached", provider="cache")
                return stale[0], "Cached"
            if db_cache_fn is not None:
                db_val = db_cache_fn()
                if db_val:
                    self.cache.set(cache_key, db_val, ttl=300.0, status="Cached")
                    runtime_state.mark_data_status("Cached", provider="database")
                    return db_val, "Cached"

        # 3. Try live adapter ONLY when permitted (active trading hours in auto mode, or live/force_live)
        if mode != "mock" and self._should_try_live(force_live=force_live):
            if not self.breaker.is_open(endpoint_key):
                try:
                    data = live_fn()
                    self.breaker.record_success(endpoint_key)
                    self.cache.set(cache_key, data, ttl=ttl, status="Live")
                    runtime_state.mark_data_status("Live", provider=self.akshare.name, error=None)
                    return data, "Live"
                except Exception as exc:
                    self.breaker.record_failure(endpoint_key)
                    logger.warning("Live collector '%s' degraded (%s): %s", endpoint_key, type(exc).__name__, exc)
                    runtime_state.mark_data_status("Cached", error=f"{endpoint_key}: {exc}")

        # 4. Degrade to stale memory cache -> DB cache -> structured Mock
        stale = self.cache.get(cache_key, allow_stale=True)
        if stale is not None:
            runtime_state.mark_data_status("Cached", provider="cache")
            return stale[0], "Cached"

        if db_cache_fn is not None:
            try:
                db_val = db_cache_fn()
                if db_val:
                    self.cache.set(cache_key, db_val, ttl=180.0, status="Cached")
                    runtime_state.mark_data_status("Cached", provider="database")
                    return db_val, "Cached"
            except Exception:
                pass

        mock_data = mock_fn()
        self.cache.set(cache_key, mock_data, ttl=min(ttl, 45.0), status="Mock")
        runtime_state.mark_data_status("Mock", provider="mock")
        return mock_data, "Mock"

    def get_indices(self, force_live: bool = False) -> tuple[list[dict[str, Any]], DataSourceStatus]:
        return self._run_with_fallback(
            cache_key="indices",
            endpoint_key="akshare:indices",
            live_fn=self.akshare.fetch_indices,
            mock_fn=self.mock.fetch_indices,
            ttl=30.0,
            force_live=force_live,
        )

    def get_market_breadth(
        self, db: Session | None = None, force_live: bool = False
    ) -> tuple[dict[str, Any], DataSourceStatus]:
        def _db_fallback():
            if db is None:
                return None
            snap = db.scalar(
                select(MarketSentimentSnapshot).order_by(MarketSentimentSnapshot.snapshot_time.desc()).limit(1)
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
            endpoint_key="akshare:breadth",
            live_fn=self.akshare.fetch_market_breadth,
            mock_fn=self.mock.fetch_market_breadth,
            ttl=45.0,
            force_live=force_live,
            db_cache_fn=_db_fallback,
        )
        # Refine vol_change_ratio vs prior day's last snapshot if live defaulted to 1.0
        if db is not None and status == "Live" and data.get("total_market_amount", 0) > 0:
            prev_snap = db.scalar(
                select(MarketSentimentSnapshot)
                .where(MarketSentimentSnapshot.trade_date < data["trade_date"])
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
                select(NewsItem).order_by(NewsItem.published_at.desc()).limit(limit)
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
            endpoint_key="akshare:news",
            live_fn=lambda: self.akshare.fetch_news(limit=limit),
            mock_fn=lambda: self.mock.fetch_news(limit=limit),
            ttl=40.0,
            force_live=force_live,
            db_cache_fn=_db_fallback,
        )

    def get_kline(
        self, symbol: str, period: str = "daily", count: int = 120, force_live: bool = False
    ) -> tuple[list[dict[str, Any]], DataSourceStatus]:
        sym = symbol.strip()
        return self._run_with_fallback(
            cache_key=f"kline:{sym}:{period}:{count}",
            endpoint_key="akshare:kline",
            live_fn=lambda: self.akshare.fetch_kline(sym, period=period, count=count),
            mock_fn=lambda: self.mock.fetch_kline(sym, period=period, count=count),
            ttl=90.0,
            force_live=force_live,
        )

    def get_capital_flow(
        self, symbol: str, force_live: bool = False
    ) -> tuple[dict[str, Any], DataSourceStatus]:
        sym = symbol.strip()
        return self._run_with_fallback(
            cache_key=f"flow:{sym}",
            endpoint_key="akshare:flow",
            live_fn=lambda: self.akshare.fetch_capital_flow(sym),
            mock_fn=lambda: self.mock.fetch_capital_flow(sym),
            ttl=90.0,
            force_live=force_live,
        )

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
                .where(AuctionTick.trade_date == td, AuctionTick.symbol == sym)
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

        return self._run_with_fallback(
            cache_key=f"auction_ticks:{sym}:{td.isoformat()}",
            endpoint_key="akshare:pre_min",
            live_fn=lambda: self.akshare.fetch_pre_auction_ticks(sym, td),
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
            endpoint_key="akshare:auction_market",
            live_fn=lambda: self.akshare.fetch_auction_market_stats(td),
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
            endpoint_key="akshare:closing",
            live_fn=lambda: self.akshare.fetch_closing_auction_anomalies(capped, td),
            mock_fn=lambda: self.mock.fetch_closing_auction_anomalies(capped, td),
            ttl=60.0,
            force_live=force_live,
        )

    def get_core_bid_ask(
        self, symbol: str, allowed_core_symbols: set[str], force_live: bool = False
    ) -> dict[str, Any] | None:
        """Guard stock_bid_ask_em strictly to is_auction_core=True (<= 20 stocks)."""
        max_core = get_settings().max_auction_core_stocks
        if len(allowed_core_symbols) > max_core or symbol not in allowed_core_symbols:
            raise ValueError(
                f"stock_bid_ask_em strictly limited to is_auction_core=True (<= {max_core} stocks)"
            )
        val, _ = self._run_with_fallback(
            cache_key=f"bid_ask:{symbol}",
            endpoint_key="akshare:bid_ask",
            live_fn=lambda: self.akshare.fetch_core_bid_ask(symbol) or self.mock.fetch_core_bid_ask(symbol),
            mock_fn=lambda: self.mock.fetch_core_bid_ask(symbol),
            ttl=10.0,
            force_live=force_live,
        )
        return val


collector_manager = DataCollectorManager()
