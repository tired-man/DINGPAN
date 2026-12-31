"""AKShare free open-source data collector adapter with strict proxy isolation and guardrails."""

from __future__ import annotations

import hashlib
import logging
import math
from datetime import date, datetime, timedelta
from typing import Any

from app.collectors.base import MarketDataAdapter, run_with_backoff, scoped_data_proxy
from app.collectors.stock_directory import (
    infer_market,
    is_etf_symbol,
    limit_pct_for_symbol,
    price_precision_for_symbol,
)
from app.config import get_settings
from app.timezone import SHANGHAI_TZ, now_shanghai, today_shanghai

logger = logging.getLogger("dingpan.collectors.akshare")


def _get_ak():
    import akshare as ak

    return ak


def _get_pd():
    import pandas as pd

    return pd


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        if val is None:
            return default
        if isinstance(val, float) and (math.isnan(val) or math.isinf(val)):
            return default
        return float(str(val).replace("%", "").replace(",", "").strip())
    except (ValueError, TypeError):
        return default


class AKShareAdapter(MarketDataAdapter):
    """Default free A-share data collector using AKShare (lazily imported)."""

    name = "akshare"

    def _call(self, fn):
        proxy = get_settings().data_proxy_url
        with scoped_data_proxy(proxy):
            return run_with_backoff(fn, retries=1, base_delay=0.35, max_delay=2.0)

    def fetch_indices(self) -> list[dict[str, Any]]:
        ak = _get_ak()
        target_codes = {
            "000001": "上证指数",
            "399001": "深证成指",
            "399006": "创业板指",
            "000688": "科创50",
            "000300": "沪深300",
        }
        spot_fn = getattr(ak, "index_zh_spot_em", None) or getattr(ak, "stock_zh_index_spot_em")
        df = self._call(lambda: spot_fn(symbol="沪深重要指数"))
        if df is None or df.empty:
            raise RuntimeError("AKShare returned empty index dataframe")

        results: list[dict[str, Any]] = []
        for _, row in df.iterrows():
            code = str(row.get("代码", "")).strip()
            if code in target_codes:
                results.append(
                    {
                        "symbol": code,
                        "name": str(row.get("名称") or target_codes[code]),
                        "price": _safe_float(row.get("最新价")),
                        "change": _safe_float(row.get("涨跌额")),
                        "pct_chg": _safe_float(row.get("涨跌幅")),
                        "amount": _safe_float(row.get("成交额")),
                    }
                )
        if not results:
            raise RuntimeError("No target A-share indices found in AKShare spot response")
        # Preserve canonical order
        order = list(target_codes.keys())
        results.sort(key=lambda x: order.index(x["symbol"]) if x["symbol"] in order else 99)
        return results

    def fetch_market_breadth(self) -> dict[str, Any]:
        ak = _get_ak()
        pd = _get_pd()
        td = today_shanghai()
        td_str = td.strftime("%Y%m%d")

        spot_df = self._call(ak.stock_zh_a_spot_em)
        if spot_df is None or spot_df.empty:
            raise RuntimeError("AKShare returned empty A-share spot dataframe")

        pct_col = pd.to_numeric(spot_df.get("涨跌幅"), errors="coerce").dropna()
        up_count = int((pct_col > 0).sum())
        down_count = int((pct_col < 0).sum())
        flat_count = int((pct_col == 0).sum())
        total_amount = float(pd.to_numeric(spot_df.get("成交额"), errors="coerce").fillna(0).sum())

        limit_up_count = 0
        max_boards = 1
        broken_count = 0
        prev_zt_premium = 0.0
        limit_down_count = int((pct_col <= -9.8).sum())

        try:
            zt_df = self._call(lambda: ak.stock_zt_pool_em(date=td_str))
            if zt_df is not None and not zt_df.empty:
                limit_up_count = len(zt_df)
                if "连板数" in zt_df.columns:
                    max_boards = int(pd.to_numeric(zt_df["连板数"], errors="coerce").fillna(1).max())
        except Exception:
            limit_up_count = int((pct_col >= 9.8).sum())

        try:
            zb_df = self._call(lambda: ak.stock_zt_pool_zbgc_em(date=td_str))
            if zb_df is not None and not zb_df.empty:
                broken_count = len(zb_df)
        except Exception:
            broken_count = 0

        try:
            prev_df = self._call(lambda: ak.stock_zt_pool_previous_em(date=td_str))
            if prev_df is not None and not prev_df.empty and "涨跌幅" in prev_df.columns:
                prev_zt_premium = round(
                    float(pd.to_numeric(prev_df["涨跌幅"], errors="coerce").dropna().mean() or 0.0),
                    2,
                )
        except Exception:
            prev_zt_premium = 0.0

        broken_rate = round(broken_count / max(1, limit_up_count + broken_count) * 100.0, 2)
        return {
            "trade_date": td,
            "up_count": up_count,
            "down_count": down_count,
            "flat_count": flat_count,
            "limit_up_count": limit_up_count,
            "limit_down_count": limit_down_count,
            "broken_board_count": broken_count,
            "broken_board_rate": broken_rate,
            "max_consecutive_boards": max_boards,
            "prev_limit_up_premium": prev_zt_premium,
            "total_market_amount": total_amount,
            "vol_change_ratio": 1.0,  # refined against prior snapshot in collector manager
        }

    def fetch_news(self, limit: int = 30) -> list[dict[str, Any]]:
        ak = _get_ak()
        cls_fn = getattr(ak, "stock_news_global_cls", None) or getattr(ak, "stock_info_global_cls")
        df = self._call(lambda: cls_fn(symbol="全部"))
        if df is None or df.empty:
            raise RuntimeError("AKShare CLS news returned empty dataframe")

        items: list[dict[str, Any]] = []
        now = now_shanghai()
        for _, row in df.head(limit).iterrows():
            title = str(row.get("标题") or "").strip()
            content = str(row.get("内容") or title).strip()
            if not title and content:
                title = content[:60]
            if not content:
                continue
            pub_date = str(row.get("发布日期") or now.strftime("%Y-%m-%d")).strip()
            pub_time = str(row.get("发布时间") or now.strftime("%H:%M:%S")).strip()
            try:
                published_at = datetime.strptime(f"{pub_date} {pub_time}", "%Y-%m-%d %H:%M:%S").replace(
                    tzinfo=SHANGHAI_TZ
                )
            except ValueError:
                published_at = now
            content_hash = hashlib.sha256(f"cls:{title}:{content[:200]}".encode("utf-8")).hexdigest()
            items.append(
                {
                    "source": "财联社",
                    "published_at": published_at,
                    "title": title[:500],
                    "content": content,
                    "content_hash": content_hash,
                    "sentiment": "neutral",
                    "impact_level": 2,
                    "related_sectors": [],
                    "related_stocks": [],
                    "ai_summary": "",
                    "ai_processed": False,
                }
            )
        return items

    def fetch_kline(self, symbol: str, period: str = "daily", count: int = 120) -> list[dict[str, Any]]:
        ak = _get_ak()
        sym = symbol.strip()
        end_d = today_shanghai()
        lookback_days = max(count * 2, 220) if period == "daily" else max(count * 10, 900)
        start_d = end_d - timedelta(days=lookback_days)
        start_str = start_d.strftime("%Y%m%d")
        end_str = end_d.strftime("%Y%m%d")

        if is_etf_symbol(sym):
            hist_fn = getattr(ak, "fund_etf_hist_em", None) or getattr(ak, "stock_zh_a_hist_em")
        else:
            hist_fn = getattr(ak, "stock_zh_a_hist_em", None) or getattr(ak, "stock_zh_a_hist")

        raw_df = self._call(
            lambda: hist_fn(
                symbol=sym, period=period, start_date=start_str, end_date=end_str, adjust=""
            )
        )
        if raw_df is None or raw_df.empty:
            raise RuntimeError(f"AKShare K-line empty for {sym}")

        hfq_map: dict[str, tuple[float, float, float, float]] = {}
        try:
            hfq_df = self._call(
                lambda: hist_fn(
                    symbol=sym, period=period, start_date=start_str, end_date=end_str, adjust="hfq"
                )
            )
            if hfq_df is not None and not hfq_df.empty:
                for _, hr in hfq_df.iterrows():
                    dkey = str(hr["日期"])[:10]
                    hfq_map[dkey] = (
                        _safe_float(hr["开盘"]),
                        _safe_float(hr["最高"]),
                        _safe_float(hr["最低"]),
                        _safe_float(hr["收盘"]),
                    )
        except Exception as exc:
            logger.debug("HFQ K-line fallback to raw for %s: %s", sym, exc)

        limit_pct = limit_pct_for_symbol(sym)
        prec = price_precision_for_symbol(sym)
        max_r = limit_pct / 100.0
        bars: list[dict[str, Any]] = []
        prev_close: float | None = None

        for _, row in raw_df.tail(count).iterrows():
            dkey = str(row["日期"])[:10]
            open_p = _safe_float(row["开盘"])
            high_p = _safe_float(row["最高"])
            low_p = _safe_float(row["最低"])
            close_p = _safe_float(row["收盘"])
            pct_chg = _safe_float(row.get("涨跌幅"))
            if prev_close is None:
                prev_close = round(close_p / (1.0 + pct_chg / 100.0), 4) if pct_chg != -100 else close_p

            hfq_vals = hfq_map.get(dkey, (open_p, high_p, low_p, close_p))
            adj_factor = round(hfq_vals[3] / close_p, 6) if close_p > 0 else 1.0
            limit_up_p = round(prev_close * (1 + max_r - 0.002), prec)
            limit_down_p = round(prev_close * (1 - max_r + 0.002), prec)

            bars.append(
                {
                    "trade_date": dkey,
                    "symbol": sym,
                    "open": open_p,
                    "high": high_p,
                    "low": low_p,
                    "close": close_p,
                    "pre_close": round(prev_close, 4),
                    "pct_chg": pct_chg,
                    "volume": _safe_float(row.get("成交量")),
                    "amount": _safe_float(row.get("成交额")),
                    "turnover_rate": _safe_float(row.get("换手率")),
                    "amplitude": _safe_float(row.get("振幅")),
                    "adj_factor": adj_factor,
                    "hfq_open": hfq_vals[0],
                    "hfq_high": hfq_vals[1],
                    "hfq_low": hfq_vals[2],
                    "hfq_close": hfq_vals[3],
                    "is_limit_up": close_p >= limit_up_p and prev_close > 0,
                    "is_limit_down": close_p <= limit_down_p and prev_close > 0,
                    "is_broken_board": high_p >= limit_up_p and close_p < limit_up_p and prev_close > 0,
                    "is_one_word_board": open_p == high_p == low_p == close_p and close_p >= limit_up_p,
                    "is_suspended": _safe_float(row.get("成交量")) <= 0,
                }
            )
            prev_close = close_p

        return bars

    def fetch_capital_flow(self, symbol: str) -> dict[str, Any]:
        ak = _get_ak()
        sym = symbol.strip()
        mkt = infer_market(sym).lower()
        flow_fn = getattr(ak, "stock_fund_flow_individual_hist_em", None) or getattr(
            ak, "stock_individual_fund_flow"
        )
        df = self._call(lambda: flow_fn(stock=sym, market=mkt))
        if df is None or df.empty:
            raise RuntimeError(f"AKShare capital flow empty for {sym}")

        recent = df.tail(5)
        latest = recent.iloc[-1]
        five_series = [round(_safe_float(x), 2) for x in recent.get("主力净流入-净额", []).tolist()]
        return {
            "symbol": sym,
            "trade_date": str(latest.get("日期") or today_shanghai().isoformat())[:10],
            "main_net_inflow": _safe_float(latest.get("主力净流入-净额")),
            "main_net_ratio": _safe_float(latest.get("主力净流入-净占比")),
            "super_large_net": _safe_float(latest.get("超大单净流入-净额")),
            "large_net": _safe_float(latest.get("大单净流入-净额")),
            "medium_net": _safe_float(latest.get("中单净流入-净额")),
            "small_net": _safe_float(latest.get("小单净流入-净额")),
            "five_day_net_inflow": round(sum(five_series), 2),
            "five_day_series": five_series,
            "margin_balance_change_pct": 0.0,
        }

    def fetch_pre_auction_ticks(self, symbol: str, trade_date: date) -> list[dict[str, Any]]:
        """Fetch 9:15-9:25 pre-market auction minute bars via AKShare stock_zh_a_hist_pre_min_em."""
        ak = _get_ak()
        sym = symbol.strip()
        df = self._call(
            lambda: ak.stock_zh_a_hist_pre_min_em(
                symbol=sym, start_time="09:15:00", end_time="09:26:00"
            )
        )
        if df is None or df.empty:
            raise RuntimeError(f"AKShare pre-min auction empty for {sym}")

        ticks: list[dict[str, Any]] = []
        first_open = _safe_float(df.iloc[0].get("开盘") or df.iloc[0].get("最新价"), 1.0)
        pre_close = first_open

        for _, row in df.iterrows():
            ts_raw = str(row.get("时间", "")).strip()
            tick_time = ts_raw[-8:] if len(ts_raw) >= 8 else ts_raw
            if not ("09:15:00" <= tick_time <= "09:25:59"):
                continue
            price = _safe_float(row.get("收盘") or row.get("最新价") or row.get("开盘"))
            if price <= 0:
                continue
            pct_chg = round((price / pre_close - 1.0) * 100.0, 2) if pre_close > 0 else 0.0
            phase = "cancelable_915_920" if tick_time < "09:20:00" else "locked_920_925"
            ticks.append(
                {
                    "trade_date": trade_date,
                    "symbol": sym,
                    "tick_time": tick_time,
                    "price": price,
                    "pre_close": pre_close,
                    "pct_chg": pct_chg,
                    "volume": _safe_float(row.get("成交量")),
                    "amount": _safe_float(row.get("成交额")),
                    "unmatched_volume": None,
                    "phase": phase,
                    "data_source": "akshare_pre_min",
                }
            )
        return ticks

    def fetch_core_bid_ask(self, symbol: str) -> dict[str, Any] | None:
        """Strictly restricted to core auction watchlist (<= 20 symbols)."""
        ak = _get_ak()
        sym = symbol.strip()
        df = self._call(lambda: ak.stock_bid_ask_em(symbol=sym))
        if df is None or df.empty:
            return None
        kv = {str(r["item"]): r["value"] for _, r in df.iterrows() if "item" in r and "value" in r}
        return {
            "symbol": sym,
            "bid1": _safe_float(kv.get("buy_1")),
            "bid1_vol": _safe_float(kv.get("buy_1_vol")),
            "ask1": _safe_float(kv.get("sell_1")),
            "ask1_vol": _safe_float(kv.get("sell_1_vol")),
            "data_source": "akshare_bid_ask",
        }

    def fetch_auction_market_stats(self, trade_date: date) -> dict[str, Any]:
        ak = _get_ak()
        pd = _get_pd()
        spot_df = self._call(ak.stock_zh_a_spot_em)
        if spot_df is None or spot_df.empty:
            raise RuntimeError("AKShare spot empty for auction market stats")

        open_col = pd.to_numeric(spot_df.get("今开"), errors="coerce")
        pre_col = pd.to_numeric(spot_df.get("昨收"), errors="coerce")
        valid = (open_col > 0) & (pre_col > 0)
        gaps = ((open_col[valid] / pre_col[valid]) - 1.0) * 100.0
        total = max(1, len(gaps))

        high_open = round(float((gaps > 0.05).sum()) / total * 100.0, 2)
        low_open = round(float((gaps < -0.05).sum()) / total * 100.0, 2)
        flat_open = round(max(0.0, 100.0 - high_open - low_open), 2)

        prev_gap = 0.0
        try:
            td_str = trade_date.strftime("%Y%m%d")
            prev_df = self._call(lambda: ak.stock_zt_pool_previous_em(date=td_str))
            if prev_df is not None and not prev_df.empty and "涨跌幅" in prev_df.columns:
                prev_gap = round(float(pd.to_numeric(prev_df["涨跌幅"], errors="coerce").dropna().mean() or 0.0), 2)
        except Exception:
            pass

        return {
            "trade_date": trade_date,
            "prev_limit_up_avg_gap": prev_gap,
            "auction_limit_up_count": int((gaps >= 9.8).sum()),
            "auction_limit_down_count": int((gaps <= -9.8).sum()),
            "high_open_ratio": high_open,
            "low_open_ratio": low_open,
            "flat_open_ratio": flat_open,
            "data_source": "akshare",
        }

    def fetch_closing_auction_anomalies(
        self, symbols: list[str], trade_date: date
    ) -> list[dict[str, Any]]:
        ak = _get_ak()
        results: list[dict[str, Any]] = []
        for sym in symbols[:20]:
            try:
                df = self._call(
                    lambda s=sym: ak.stock_zh_a_hist_min_em(symbol=s, period="1", adjust="")
                )
                if df is None or df.empty:
                    continue
                day_df = df[df["时间"].astype(str).str.startswith(trade_date.isoformat())]
                if day_df.empty:
                    continue
                r1457 = day_df[day_df["时间"].astype(str).str.contains("14:57")]
                r1500 = day_df.tail(1)
                if r1457.empty or r1500.empty:
                    continue
                p1457 = _safe_float(r1457.iloc[-1]["收盘"])
                p1500 = _safe_float(r1500.iloc[-1]["收盘"])
                if p1457 <= 0 or p1500 <= 0:
                    continue
                dev = round((p1500 / p1457 - 1.0) * 100.0, 2)
                results.append(
                    {
                        "trade_date": trade_date,
                        "symbol": sym,
                        "price_1457": p1457,
                        "close_price_1500": p1500,
                        "closing_auction_dev": dev,
                        "data_source": "akshare_min",
                    }
                )
            except Exception as exc:
                logger.debug("Closing auction fetch failed for %s: %s", sym, exc)
        results.sort(key=lambda x: abs(x["closing_auction_dev"]), reverse=True)
        return results

    def fetch_stock_directory(self) -> list[dict[str, str]]:
        ak = _get_ak()
        df = self._call(ak.stock_info_a_code_name)
        if df is None or df.empty:
            return []
        out: list[dict[str, str]] = []
        for _, row in df.iterrows():
            code = str(row.get("code", "")).strip()
            name = str(row.get("name", "")).strip()
            if len(code) == 6 and code.isdigit() and name:
                out.append({"symbol": code, "name": name, "market": infer_market(code), "industry": ""})
        return out
