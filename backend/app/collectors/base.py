"""Base data adapter, strictly isolated DATA_PROXY_URL context, retry & circuit breaker."""

from __future__ import annotations

import logging
import random
import threading
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from contextlib import contextmanager
from datetime import date
from typing import Any, TypeVar

logger = logging.getLogger("dingpan.collectors.base")
T = TypeVar("T")

_PROXY_LOCAL = threading.local()
_REQUESTS_PATCHED = False
_PATCH_LOCK = threading.Lock()


def _install_scoped_requests_proxy_hook() -> None:
    """Patch requests.Session.merge_environment_settings once to honor thread-local DATA_PROXY_URL.

    This guarantees DATA_PROXY_URL applies ONLY to data collector threads and NEVER
    mutates global os.environ HTTP_PROXY / HTTPS_PROXY or leaks into LLM clients.
    """
    global _REQUESTS_PATCHED
    if _REQUESTS_PATCHED:
        return
    with _PATCH_LOCK:
        if _REQUESTS_PATCHED:
            return
        import requests

        original_merge = requests.Session.merge_environment_settings

        def _scoped_merge(self, url, proxies, stream, verify, cert):
            merged = original_merge(self, url, proxies, stream, verify, cert)
            scoped_proxy = getattr(_PROXY_LOCAL, "data_proxy_url", None)
            if scoped_proxy is not None:
                if scoped_proxy:
                    merged["proxies"] = {"http": scoped_proxy, "https": scoped_proxy}
                else:
                    # Explicitly isolate data calls from ambient shell proxies when unset
                    merged["proxies"] = {}
            return merged

        requests.Session.merge_environment_settings = _scoped_merge  # type: ignore[method-assign]
        _REQUESTS_PATCHED = True


@contextmanager
def scoped_data_proxy(proxy_url: str | None):
    """Context manager scoping DATA_PROXY_URL exclusively to domestic data requests."""
    _install_scoped_requests_proxy_hook()
    prev = getattr(_PROXY_LOCAL, "data_proxy_url", None)
    _PROXY_LOCAL.data_proxy_url = (proxy_url or "").strip()
    try:
        yield
    finally:
        if prev is None:
            if hasattr(_PROXY_LOCAL, "data_proxy_url"):
                delattr(_PROXY_LOCAL, "data_proxy_url")
        else:
            _PROXY_LOCAL.data_proxy_url = prev


class CircuitBreaker:
    """Simple per-source circuit breaker preventing WAF hammering on repeated failures."""

    def __init__(self, failure_threshold: int = 3, cooldown_seconds: float = 120.0):
        self.failure_threshold = failure_threshold
        self.cooldown_seconds = cooldown_seconds
        self._failures: dict[str, int] = {}
        self._open_until: dict[str, float] = {}
        self._lock = threading.Lock()

    def is_open(self, key: str) -> bool:
        with self._lock:
            until = self._open_until.get(key, 0.0)
            if until > time.monotonic():
                return True
            if until > 0.0:
                self._open_until.pop(key, None)
                self._failures[key] = 0
            return False

    def record_success(self, key: str) -> None:
        with self._lock:
            self._failures[key] = 0
            self._open_until.pop(key, None)

    def record_failure(self, key: str) -> None:
        with self._lock:
            count = self._failures.get(key, 0) + 1
            self._failures[key] = count
            if count >= self.failure_threshold:
                self._open_until[key] = time.monotonic() + self.cooldown_seconds
                logger.warning(
                    "Circuit breaker opened for '%s' after %d failures (cooldown=%ss)",
                    key,
                    count,
                    self.cooldown_seconds,
                )

    def reset(self) -> None:
        with self._lock:
            self._failures.clear()
            self._open_until.clear()


def run_with_backoff(
    fn: Callable[[], T],
    retries: int = 2,
    base_delay: float = 0.4,
    max_delay: float = 3.0,
) -> T:
    """Execute a collector callable with randomized exponential backoff."""
    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        try:
            return fn()
        except Exception as exc:
            last_exc = exc
            if attempt >= retries:
                break
            sleep_sec = min(max_delay, base_delay * (2**attempt)) * random.uniform(0.7, 1.3)
            time.sleep(sleep_sec)
    assert last_exc is not None
    raise last_exc


class MarketDataAdapter(ABC):
    """Abstract adapter interface implemented by AKShare, Tushare, and Mock providers."""

    name: str = "base"

    @abstractmethod
    def fetch_indices(self) -> list[dict[str, Any]]:
        raise NotImplementedError

    @abstractmethod
    def fetch_market_breadth(self) -> dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    def fetch_news(self, limit: int = 30) -> list[dict[str, Any]]:
        raise NotImplementedError

    @abstractmethod
    def fetch_kline(self, symbol: str, period: str = "daily", count: int = 120) -> list[dict[str, Any]]:
        raise NotImplementedError

    @abstractmethod
    def fetch_capital_flow(self, symbol: str) -> dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    def fetch_pre_auction_ticks(self, symbol: str, trade_date: date) -> list[dict[str, Any]]:
        raise NotImplementedError

    @abstractmethod
    def fetch_auction_market_stats(self, trade_date: date) -> dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    def fetch_closing_auction_anomalies(
        self, symbols: list[str], trade_date: date
    ) -> list[dict[str, Any]]:
        raise NotImplementedError

    def fetch_core_bid_ask(self, symbol: str) -> dict[str, Any] | None:
        return None
