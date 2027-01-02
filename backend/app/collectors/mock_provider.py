"""Deterministic structured mock provider for A-share offline & degraded fallback."""

from __future__ import annotations

import hashlib
import math
import random
from datetime import date, datetime, timedelta
from typing import Any

from app.collectors.base import MarketDataAdapter
from app.collectors.stock_directory import (
    SEED_MAP,
    infer_market,
    is_etf_symbol,
    limit_pct_for_symbol,
    price_precision_for_symbol,
)
from app.timezone import SHANGHAI_TZ, latest_trading_day, now_shanghai, recent_trading_days


def _rng(seed_key: str) -> random.Random:
    digest = hashlib.sha256(seed_key.encode("utf-8")).hexdigest()
    return random.Random(int(digest[:16], 16))


def _base_price_for_symbol(symbol: str) -> float:
    anchors = {
        "600519": 1528.0,
        "300750": 268.5,
        "002594": 292.0,
        "000001": 11.85,
        "601318": 54.6,
        "300059": 24.8,
        "000858": 148.2,
        "300308": 136.4,
        "688981": 96.5,
        "688256": 542.0,
        "002371": 388.0,
        "601138": 26.4,
        "000977": 48.9,
        "300502": 118.2,
        "600030": 29.5,
        "002230": 51.2,
        "588710": 1.120,
        "588000": 1.045,
        "588200": 1.480,
        "510300": 3.980,
        "159915": 2.150,
    }
    if symbol in anchors:
        return anchors[symbol]
    r = _rng(f"base_price:{symbol}")
    if is_etf_symbol(symbol):
        return round(r.uniform(0.75, 3.80), 3)
    return round(r.uniform(8.0, 95.0), 2)


class MockMarketAdapter(MarketDataAdapter):
    """Generates coherent, realistic A-share market, K-line, auction, and news data."""

    name = "mock"

    def fetch_indices(self) -> list[dict[str, Any]]:
        td = now_shanghai().date()
        r = _rng(f"indices:{td.isoformat()}")
        specs = [
            ("000001", "上证指数", 3368.42),
            ("399001", "深证成指", 10685.18),
            ("399006", "创业板指", 2218.65),
            ("000688", "科创50", 1012.34),
            ("000300", "沪深300", 3942.70),
        ]
        result = []
        for code, name, base in specs:
            pct = round(r.uniform(-1.15, 1.85), 2)
            close = round(base * (1 + pct / 100.0), 2)
            change = round(close - base, 2)
            result.append(
                {
                    "symbol": code,
                    "name": name,
                    "price": close,
                    "change": change,
                    "pct_chg": pct,
                    "amount": round(r.uniform(1.8e11, 6.2e11), 2),
                }
            )
        return result

    def fetch_market_breadth(self) -> dict[str, Any]:
        td = now_shanghai().date()
        r = _rng(f"breadth:{td.isoformat()}")
        up = r.randint(2450, 3680)
        flat = r.randint(120, 260)
        down = max(800, 5350 - up - flat)
        limit_up = r.randint(52, 108)
        limit_down = r.randint(2, 16)
        broken = r.randint(12, 34)
        broken_rate = round(broken / max(1, limit_up + broken) * 100.0, 2)
        total_amount = round(r.uniform(1.12e12, 1.88e12), 2)
        vol_ratio = round(r.uniform(0.92, 1.28), 3)
        return {
            "trade_date": td,
            "up_count": up,
            "down_count": down,
            "flat_count": flat,
            "limit_up_count": limit_up,
            "limit_down_count": limit_down,
            "broken_board_count": broken,
            "broken_board_rate": broken_rate,
            "max_consecutive_boards": r.randint(4, 8),
            "prev_limit_up_premium": round(r.uniform(0.8, 4.6), 2),
            "total_market_amount": total_amount,
            "vol_change_ratio": vol_ratio,
        }

    def fetch_news(self, limit: int = 30) -> list[dict[str, Any]]:
        now = now_shanghai()
        templates = [
            (
                "财联社",
                "工信部：加快推进算力基础设施高质量发展，国产AI芯片及光模块需求持续景气",
                "工信部相关负责人表示，将持续推动智算中心建设与高速光互联部署，加大对自主可控GPU、服务器及CPO光模块产业链协同支持力度。",
                "positive",
                5,
                ["算力", "光模块CPO", "半导体"],
                [{"symbol": "300308", "name": "中际旭创"}, {"symbol": "688256", "name": "寒武纪"}, {"symbol": "000977", "name": "浪潮信息"}],
            ),
            (
                "财联社",
                "央行开展逆回购操作维护月末流动性平稳，市场资金利率小幅回落",
                "央行今日开展大额逆回购操作，银行间市场DR007回落至1.72%附近，券商及高股息权重板块早盘资金承接良好。",
                "positive",
                4,
                ["证券", "银行", "高股息"],
                [{"symbol": "600030", "name": "中信证券"}, {"symbol": "600036", "name": "招商银行"}],
            ),
            (
                "东方财富",
                "宁德时代新一代超充电池量产装车加速，头部新能源链排产环比提升",
                "产业链调研显示，头部电池厂及锂电材料环节下月排产环比增长约8%，储能与快充车型渗透率继续上行。",
                "positive",
                4,
                ["动力电池", "新能源汽车", "储能"],
                [{"symbol": "300750", "name": "宁德时代"}, {"symbol": "002594", "name": "比亚迪"}, {"symbol": "300274", "name": "阳光电源"}],
            ),
            (
                "财联社",
                "多地出台消费以旧换新细则，白电及白酒渠道动销边际回暖",
                "商务部门联合地方财政推出新一轮家电换新补贴，同时高端白酒批价企稳，北向资金净流入消费核心资产。",
                "positive",
                3,
                ["白色家电", "白酒", "大消费"],
                [{"symbol": "600519", "name": "贵州茅台"}, {"symbol": "000333", "name": "美的集团"}, {"symbol": "000858", "name": "五粮液"}],
            ),
            (
                "东方财富",
                "部分高位题材股发布异动风险提示公告，短线资金高位分歧加大",
                "多家近期连板涨幅较大的中小盘标的发布交易异常波动提示，提醒投资者注意二级市场交易风险，高位接力情绪出现分歧。",
                "negative",
                4,
                ["高位题材", "情绪周期"],
                [{"symbol": "002261", "name": "拓维信息"}],
            ),
            (
                "财联社",
                "半导体设备国产替代订单饱满，北方华创、中芯国际等核心标的获机构密集调研",
                "最新机构调研纪要显示，国内晶圆厂资本开支保持韧性，刻蚀、薄膜沉积及先进封装设备验收节奏加快。",
                "positive",
                4,
                ["半导体设备", "晶圆代工"],
                [{"symbol": "002371", "name": "北方华创"}, {"symbol": "688981", "name": "中芯国际"}, {"symbol": "688041", "name": "海光信息"}],
            ),
            (
                "东方财富",
                "沪深两市半日成交额较昨日同期放量12%，主线科技与金融共振走强",
                "早盘开盘一小时成交显著放大，主力资金净流入电子、通信与非银金融板块，跌停家数维持低位。",
                "positive",
                3,
                ["全市场流动性", "金融科技"],
                [{"symbol": "300059", "name": "东方财富"}, {"symbol": "300033", "name": "同花顺"}],
            ),
            (
                "财联社",
                "海外科技巨头大幅上调年度AI资本开支指引，PCB与服务器供应链迎催化",
                "北美云厂商最新财报披露AI基础设施投入高于一致预期，A股算力硬件与高速PCB供应商早盘竞价普遍高开。",
                "positive",
                5,
                ["AI硬件", "PCB算力", "光模块CPO"],
                [{"symbol": "601138", "name": "工业富联"}, {"symbol": "300476", "name": "胜宏科技"}, {"symbol": "300502", "name": "新易盛"}],
            ),
            (
                "东方财富",
                "个别地产与传统周期板块表现平淡，存量博弈下资金聚焦高弹性成长主线",
                "盘面热点轮动加快，防御板块整体震荡整理，资金风险偏好向科技成长与并购重组方向倾斜。",
                "neutral",
                2,
                ["房地产", "周期"],
                [{"symbol": "000002", "name": "万科A"}],
            ),
            (
                "财联社",
                "汽车智能化渗透率突破新高，鸿蒙智行及头部自主品牌单周交付量创新高",
                "最新周度上险数据显示新能源乘用车渗透率维持高位，智能驾驶与车载算力环节关注度持续升温。",
                "positive",
                3,
                ["新能源汽车", "智能驾驶"],
                [{"symbol": "601127", "name": "赛力斯"}, {"symbol": "000625", "name": "长安汽车"}],
            ),
        ]

        items: list[dict[str, Any]] = []
        for idx, row in enumerate(templates[:limit]):
            src, title, content, sent, imp, sectors, stocks = row
            pub_time = now - timedelta(minutes=idx * 11 + 2)
            raw_hash = hashlib.sha256(f"{now.date().isoformat()}:{src}:{title}".encode("utf-8")).hexdigest()
            items.append(
                {
                    "source": src,
                    "published_at": pub_time,
                    "title": title,
                    "content": content,
                    "content_hash": raw_hash,
                    "sentiment": sent,
                    "impact_level": imp,
                    "related_sectors": sectors,
                    "related_stocks": stocks,
                    "ai_summary": f"{title[:36]}（模拟结构化摘要）",
                    "ai_processed": True,
                }
            )
        return items

    def fetch_kline(
        self,
        symbol: str,
        period: str = "daily",
        count: int = 120,
        adjust: str = "qfq",
    ) -> list[dict[str, Any]]:
        sym = symbol.strip()
        name = SEED_MAP.get(sym, (sym, infer_market(sym), ""))[0]
        limit_pct = limit_pct_for_symbol(sym, name)
        prec = price_precision_for_symbol(sym)
        r = _rng(f"kline:{sym}:{period}:{adjust}")

        if period in {"5m", "15m", "30m", "60m"}:
            step_m = int(period[:-1])
            bars_per_day = 240 // step_m
            need_days = max(3, (count // max(1, bars_per_day)) + 2)
            tdays = recent_trading_days(need_days)
            price = _base_price_for_symbol(sym) * r.uniform(0.92, 1.04)
            base_vol = r.uniform(3500, 28000)
            out_bars: list[dict[str, Any]] = []
            for td in tdays:
                slots: list[str] = []
                cur_m = 9 * 60 + 30 + step_m
                while cur_m <= 11 * 60 + 30:
                    slots.append(f"{cur_m // 60:02d}:{cur_m % 60:02d}")
                    cur_m += step_m
                cur_m = 13 * 60 + step_m
                while cur_m <= 15 * 60:
                    slots.append(f"{cur_m // 60:02d}:{cur_m % 60:02d}")
                    cur_m += step_m
                for sl in slots:
                    pre_close = round(price, prec)
                    ret = r.gauss(0.0002, 0.0045)
                    open_p = round(pre_close * (1.0 + r.gauss(0, 0.0012)), prec)
                    close_p = round(max(0.01, pre_close * (1.0 + ret)), prec)
                    high_p = round(max(open_p, close_p) * (1.0 + abs(r.gauss(0, 0.0025))), prec)
                    low_p = round(max(0.01, min(open_p, close_p) * (1.0 - abs(r.gauss(0, 0.0025)))), prec)
                    vol = round(base_vol * r.uniform(0.5, 2.2), 2)
                    avg_p = (open_p + high_p + low_p + close_p) / 4.0
                    out_bars.append(
                        {
                            "trade_date": f"{td.isoformat()} {sl}",
                            "symbol": sym,
                            "name": name,
                            "open": open_p,
                            "high": high_p,
                            "low": low_p,
                            "close": close_p,
                            "pre_close": pre_close,
                            "pct_chg": round((close_p / pre_close - 1.0) * 100.0, 2) if pre_close > 0 else 0.0,
                            "volume": vol,
                            "amount": round(vol * 100.0 * avg_p, 2),
                            "turnover_rate": round(r.uniform(0.05, 0.8), 2),
                            "amplitude": round((high_p - low_p) / max(0.01, pre_close) * 100.0, 2),
                            "adj_factor": 1.0,
                            "hfq_open": open_p,
                            "hfq_high": high_p,
                            "hfq_low": low_p,
                            "hfq_close": close_p,
                            "is_limit_up": False,
                            "is_limit_down": False,
                            "is_broken_board": False,
                            "is_one_word_board": False,
                            "is_suspended": False,
                        }
                    )
                    price = close_p
            return out_bars[-count:]

        trading_days = recent_trading_days(max(count, 60))

        price = _base_price_for_symbol(sym) * r.uniform(0.76, 0.96)
        adj_factor = 1.0
        base_vol = r.uniform(80000, 650000)
        bars: list[dict[str, Any]] = []

        # Create a slight dividend split event ~40 days ago to make adj_factor realistic
        split_idx = max(10, len(trading_days) - 42)
        for i, td in enumerate(trading_days):
            pre_close = round(price, prec)
            if i == split_idx:
                # Simulate a small cash dividend ex-right effect on adj_factor
                adj_factor = round(adj_factor * 1.025, 6)

            # Smooth sinusoidal regime + random walk so MA/MACD/BOLL show clear signals
            trend_drift = 0.0018 * math.sin(i / 14.0) + 0.0007
            # Give recent bars a slight upward momentum on even-hashed symbols for demo variety
            if i > len(trading_days) - 10:
                trend_drift += 0.003 if (int(sym[-1]) % 2 == 1) else -0.0015

            raw_ret = r.gauss(trend_drift, 0.022)
            max_r = limit_pct / 100.0
            ret = max(-max_r, min(max_r, raw_ret))

            gap = max(-max_r * 0.6, min(max_r * 0.6, r.gauss(0.001, 0.009)))
            open_p = round(pre_close * (1.0 + gap), prec)
            close_p = round(pre_close * (1.0 + ret), prec)
            limit_up_p = round(pre_close * (1.0 + max_r), prec)
            limit_down_p = round(pre_close * (1.0 - max_r), prec)
            open_p = max(limit_down_p, min(limit_up_p, open_p))
            close_p = max(limit_down_p, min(limit_up_p, close_p))

            spread_hi = abs(r.gauss(0.012, 0.008))
            spread_lo = abs(r.gauss(0.012, 0.008))
            high_p = min(limit_up_p, round(max(open_p, close_p) * (1.0 + spread_hi), prec))
            low_p = max(limit_down_p, round(min(open_p, close_p) * (1.0 - spread_lo), prec))

            pct_chg = round((close_p / pre_close - 1.0) * 100.0, 2) if pre_close > 0 else 0.0
            amplitude = round((high_p - low_p) / pre_close * 100.0, 2) if pre_close > 0 else 0.0

            vol_mult = (1.0 + abs(pct_chg) / 6.0) * r.uniform(0.65, 1.55)
            volume = round(base_vol * vol_mult, 2)  # hands (1 hand = 100 shares)
            avg_p = (open_p + high_p + low_p + close_p) / 4.0
            amount = round(volume * 100.0 * avg_p, 2)  # yuan
            turnover = round(r.uniform(0.8, 7.5) * min(2.2, vol_mult), 2)

            bars.append(
                {
                    "trade_date": td.isoformat(),
                    "symbol": sym,
                    "name": name,
                    "open": open_p,
                    "high": high_p,
                    "low": low_p,
                    "close": close_p,
                    "pre_close": pre_close,
                    "pct_chg": pct_chg,
                    "volume": volume,
                    "amount": amount,
                    "turnover_rate": turnover,
                    "amplitude": amplitude,
                    "adj_factor": adj_factor,
                    "hfq_open": round(open_p * adj_factor, 4),
                    "hfq_high": round(high_p * adj_factor, 4),
                    "hfq_low": round(low_p * adj_factor, 4),
                    "hfq_close": round(close_p * adj_factor, 4),
                    "is_limit_up": close_p >= round(pre_close * (1 + max_r - 0.002), 2),
                    "is_limit_down": close_p <= round(pre_close * (1 - max_r + 0.002), 2),
                    "is_broken_board": (
                        high_p >= round(pre_close * (1 + max_r - 0.002), 2)
                        and close_p < round(pre_close * (1 + max_r - 0.005), 2)
                    ),
                    "is_one_word_board": (
                        open_p == high_p == low_p == close_p
                        and close_p >= round(pre_close * (1 + max_r - 0.002), 2)
                    ),
                    "is_suspended": False,
                }
            )
            price = close_p

        if period == "weekly":
            return self._aggregate_bars(bars, group_size=5)[-count:]
        if period == "monthly":
            return self._aggregate_bars(bars, group_size=21)[-count:]
        return bars[-count:]

    @staticmethod
    def _aggregate_bars(daily_bars: list[dict[str, Any]], group_size: int) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for idx in range(0, len(daily_bars), group_size):
            chunk = daily_bars[idx : idx + group_size]
            if not chunk:
                continue
            pre_c = chunk[0]["pre_close"]
            close_p = chunk[-1]["close"]
            high_p = max(c["high"] for c in chunk)
            low_p = min(c["low"] for c in chunk)
            out.append(
                {
                    **chunk[-1],
                    "open": chunk[0]["open"],
                    "high": high_p,
                    "low": low_p,
                    "close": close_p,
                    "pre_close": pre_c,
                    "pct_chg": round((close_p / pre_c - 1.0) * 100.0, 2) if pre_c else 0.0,
                    "volume": round(sum(c["volume"] for c in chunk), 2),
                    "amount": round(sum(c["amount"] for c in chunk), 2),
                    "turnover_rate": round(sum(c["turnover_rate"] for c in chunk), 2),
                }
            )
        return out

    def fetch_capital_flow(self, symbol: str) -> dict[str, Any]:
        td = now_shanghai().date()
        r = _rng(f"flow:{symbol}:{td.isoformat()}")
        super_large = round(r.uniform(-1.8e8, 3.2e8), 2)
        large = round(r.uniform(-1.2e8, 2.1e8), 2)
        main_net = round(super_large + large, 2)
        medium = round(-main_net * r.uniform(0.25, 0.55), 2)
        small = round(-(main_net + medium), 2)
        five_day = [round(r.uniform(-2.2e8, 3.4e8), 2) for _ in range(4)] + [main_net]
        return {
            "symbol": symbol,
            "trade_date": td.isoformat(),
            "main_net_inflow": main_net,
            "main_net_ratio": round(r.uniform(-6.5, 9.5), 2),
            "super_large_net": super_large,
            "large_net": large,
            "medium_net": medium,
            "small_net": small,
            "five_day_net_inflow": round(sum(five_day), 2),
            "five_day_series": five_day,
            "margin_balance_change_pct": round(r.uniform(-1.8, 3.6), 2),
        }

    def fetch_pre_auction_ticks(self, symbol: str, trade_date: date) -> list[dict[str, Any]]:
        """Generate realistic 9:15:00-9:25:00 call auction ticks covering 3 archetypes:
        1) 9:19:50 fake-high cancel drop (`pre_drop_flag`)
        2) 9:23-9:25 late surge (`late_surge_flag` 抢筹)
        3) steady gap buildup / weak drift
        """
        r = _rng(f"auction:{symbol}:{trade_date.isoformat()}")
        pre_close = _base_price_for_symbol(symbol)
        # Choose archetype deterministically per symbol
        archetype = int(hashlib.md5(symbol.encode()).hexdigest()[:2], 16) % 4

        timestamps = [
            "09:15:00", "09:16:00", "09:17:00", "09:18:00", "09:19:00", "09:19:45",
            "09:20:00", "09:20:30", "09:21:00", "09:22:00", "09:23:00", "09:24:00", "09:24:30", "09:25:00",
        ]
        if archetype == 0:
            # 9:19:50 撤单诱多 (high before 9:20, drops sharply at 9:20)
            pct_curve = [4.5, 5.2, 6.0, 5.8, 6.2, 5.6, 2.3, 1.9, 1.7, 1.5, 1.4, 1.2, 1.1, 1.05]
        elif archetype == 1:
            # 9:23-9:25 尾段抢筹
            pct_curve = [1.2, 1.4, 1.5, 1.3, 1.6, 1.7, 1.8, 2.0, 2.1, 2.3, 2.6, 3.5, 4.1, 4.55]
        elif archetype == 2:
            # 温和承接高开
            pct_curve = [0.8, 1.1, 1.3, 1.2, 1.4, 1.5, 1.6, 1.8, 1.9, 2.1, 2.2, 2.4, 2.5, 2.65]
        else:
            # 弱势低开核按钮倾向
            pct_curve = [-0.5, -0.8, -1.1, -1.2, -1.4, -1.5, -1.8, -2.0, -2.2, -2.5, -2.8, -3.6, -4.1, -4.4]

        ticks: list[dict[str, Any]] = []
        cum_vol = r.uniform(1200, 6000)
        for idx, ts in enumerate(timestamps):
            jitter = r.uniform(-0.18, 0.18)
            pct = round(pct_curve[idx] + jitter, 2)
            price = round(pre_close * (1.0 + pct / 100.0), 2)
            cum_vol += r.uniform(600, 4200) * (1.8 if idx >= 10 else 1.0)
            amount = round(cum_vol * 100.0 * price, 2)
            phase = "cancelable_915_920" if ts < "09:20:00" else "locked_920_925"
            ticks.append(
                {
                    "trade_date": trade_date,
                    "symbol": symbol,
                    "tick_time": ts,
                    "price": price,
                    "pre_close": pre_close,
                    "pct_chg": pct,
                    "volume": round(cum_vol, 2),
                    "amount": amount,
                    "unmatched_volume": round(r.uniform(100, 1800), 2),
                    "phase": phase,
                    "data_source": "mock",
                }
            )
        return ticks

    def fetch_auction_market_stats(self, trade_date: date) -> dict[str, Any]:
        r = _rng(f"auction_market:{trade_date.isoformat()}")
        prev_gap = round(r.uniform(-1.2, 4.8), 2)
        high_open = round(r.uniform(36.0, 68.0), 2)
        flat_open = round(r.uniform(4.0, 8.0), 2)
        low_open = round(max(0.0, 100.0 - high_open - flat_open), 2)
        return {
            "trade_date": trade_date,
            "prev_limit_up_avg_gap": prev_gap,
            "auction_limit_up_count": r.randint(6, 28),
            "auction_limit_down_count": r.randint(0, 9),
            "high_open_ratio": high_open,
            "low_open_ratio": low_open,
            "flat_open_ratio": flat_open,
            "data_source": "mock",
        }

    def fetch_closing_auction_anomalies(
        self, symbols: list[str], trade_date: date
    ) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for sym in symbols:
            r = _rng(f"closing:{sym}:{trade_date.isoformat()}")
            name = SEED_MAP.get(sym, (sym, infer_market(sym), ""))[0]
            p1457 = round(_base_price_for_symbol(sym) * r.uniform(0.97, 1.05), 2)
            dev = round(r.choice([-1.45, -0.92, -0.25, 0.18, 0.95, 1.62]) + r.uniform(-0.15, 0.15), 2)
            p1500 = round(p1457 * (1.0 + dev / 100.0), 2)
            results.append(
                {
                    "trade_date": trade_date,
                    "symbol": sym,
                    "name": name,
                    "price_1457": p1457,
                    "close_price_1500": p1500,
                    "closing_auction_dev": dev,
                    "data_source": "mock",
                }
            )
        results.sort(key=lambda x: abs(x["closing_auction_dev"]), reverse=True)
        return results

    def fetch_core_bid_ask(self, symbol: str) -> dict[str, Any] | None:
        return self.fetch_order_book(symbol)

    def fetch_order_book(self, symbol: str) -> dict[str, Any]:
        from app.collectors.stock_directory import price_precision_for_symbol

        sym = symbol.strip()
        prec = price_precision_for_symbol(sym)
        step = 0.001 if prec == 3 else 0.01
        r = _rng(f"book:{sym}:{now_shanghai().strftime('%Y%m%d%H')}")
        base = round(_base_price_for_symbol(sym), prec)
        pre_close = round(base / (1.0 + r.uniform(-0.04, 0.05)), prec)
        open_p = round(pre_close * (1.0 + r.uniform(-0.02, 0.025)), prec)
        high_p = round(max(base, open_p) * r.uniform(1.002, 1.025), prec)
        low_p = round(min(base, open_p) * r.uniform(0.975, 0.998), prec)
        change = round(base - pre_close, prec)
        pct_chg = round((base / pre_close - 1.0) * 100.0, 2) if pre_close > 0 else 0.0

        bids = [
            {"level": i + 1, "price": round(max(step, base - i * step), prec), "volume": r.randint(120, 4800)}
            for i in range(5)
        ]
        asks = [
            {"level": i + 1, "price": round(base + (i + 1) * step, prec), "volume": r.randint(120, 4800)}
            for i in range(5)
        ]
        bid_sum = sum(x["volume"] for x in bids)
        ask_sum = sum(x["volume"] for x in asks)
        diff = bid_sum - ask_sum
        ratio = round(diff / max(1, bid_sum + ask_sum) * 100.0, 2)
        outer_vol = float(r.randint(25000, 180000))
        inner_vol = float(r.randint(22000, 175000))

        ticks: list[dict[str, Any]] = []
        base_min = 14 * 60 + 30
        for i in range(25):
            mm_tot = base_min + i
            hh, mm = mm_tot // 60, mm_tot % 60
            ss = r.randint(0, 59)
            t_p = round(base + r.choice([-2, -1, 0, 0, 1, 2]) * step, prec)
            t_v = r.randint(15, 1600)
            t_s = r.choice(["B", "B", "S", "S", "M"])
            ticks.append(
                {
                    "time": f"{hh:02d}:{mm:02d}:{ss:02d}",
                    "price": t_p,
                    "volume": float(t_v),
                    "amount": round(t_p * t_v * 100.0, 2),
                    "side": t_s,
                }
            )

        name = SEED_MAP.get(sym, (sym, infer_market(sym), ""))[0]
        vol = outer_vol + inner_vol
        return {
            "symbol": sym,
            "name": name,
            "market": infer_market(sym),
            "price": base,
            "pre_close": pre_close,
            "open": open_p,
            "high": high_p,
            "low": low_p,
            "change": change,
            "pct_chg": pct_chg,
            "volume": vol,
            "amount": round(vol * 100.0 * base, 2),
            "turnover_rate": round(r.uniform(0.8, 12.5), 2),
            "amplitude": round((high_p - low_p) / max(0.01, pre_close) * 100.0, 2),
            "vol_ratio": round(r.uniform(0.6, 2.8), 2),
            "outer_vol": outer_vol,
            "inner_vol": inner_vol,
            "float_mv": round(r.uniform(85.0, 2800.0), 2),
            "total_mv": round(r.uniform(110.0, 3500.0), 2),
            "bids": bids,
            "asks": asks,
            "bid1": bids[0]["price"],
            "bid1_vol": bids[0]["volume"],
            "ask1": asks[0]["price"],
            "ask1_vol": asks[0]["volume"],
            "bid_ask_diff": diff,
            "bid_ask_ratio": ratio,
            "ticks": ticks,
            "data_source": "mock",
        }

    def fetch_batch_quotes(self, symbols: list[str]) -> list[dict[str, Any]]:
        return [self.fetch_order_book(s) for s in symbols if s and len(s.strip()) == 6]

    def fetch_intraday_minute(self, symbol: str) -> dict[str, Any]:
        from app.collectors.stock_directory import price_precision_for_symbol

        sym = symbol.strip()
        prec = price_precision_for_symbol(sym)
        r = _rng(f"minute:{sym}:{latest_trading_day().isoformat()}")
        pre_close = round(_base_price_for_symbol(sym), prec)
        cur = round(pre_close * (1.0 + r.uniform(-0.015, 0.02)), prec)

        times: list[str] = []
        for m in range(121):
            hh = 9 + (30 + m) // 60
            mm = (30 + m) % 60
            times.append(f"{hh:02d}:{mm:02d}")
        for m in range(1, 121):
            hh = 13 + m // 60
            mm = m % 60
            times.append(f"{hh:02d}:{mm:02d}")

        points: list[dict[str, Any]] = []
        cum_vol = 0.0
        cum_amt = 0.0
        drift = r.uniform(-0.0001, 0.0002)
        for t in times:
            cur = round(max(0.01, cur * (1.0 + drift + r.gauss(0, 0.0018))), prec)
            v = float(r.randint(120, 3600))
            amt = round(cur * v * 100.0, 2)
            cum_vol += v
            cum_amt += amt
            avg_p = round(cum_amt / (cum_vol * 100.0), prec)
            pct = round((cur / pre_close - 1.0) * 100.0, 2)
            points.append(
                {
                    "time": t,
                    "price": cur,
                    "avg_price": avg_p,
                    "volume": v,
                    "amount": amt,
                    "pct_chg": pct,
                }
            )
        book = self.fetch_order_book(sym)
        book["price"] = points[-1]["price"]
        book["pre_close"] = pre_close
        book["pct_chg"] = points[-1]["pct_chg"]
        book["change"] = round(points[-1]["price"] - pre_close, prec)
        return {
            "symbol": sym,
            "trade_date": latest_trading_day().isoformat(),
            "pre_close": pre_close,
            "points": points,
            "quote": book,
            "data_source": "mock",
        }

    def fetch_market_depth(self, trade_date: date | None = None) -> dict[str, Any]:
        td = trade_date or latest_trading_day()
        r = _rng(f"depth:{td.isoformat()}")
        industries = [
            ("半导体设备", "688981", "中芯国际"),
            ("光模块CPO", "300308", "中际旭创"),
            ("人工智能", "002230", "科大讯飞"),
            ("新能源汽车", "002594", "比亚迪"),
            ("券商金融", "300059", "东方财富"),
            ("创新药", "600276", "恒瑞医药"),
            ("算力服务器", "000977", "浪潮信息"),
            ("消费电子", "002475", "立讯精密"),
            ("动力电池", "300750", "宁德时代"),
            ("白酒消费", "600519", "贵州茅台"),
        ]
        concepts = [
            ("AI算力", "688256", "寒武纪"),
            ("国产芯片", "002371", "北方华创"),
            ("低空经济", "000625", "长安汽车"),
            ("鸿蒙生态", "002261", "拓维信息"),
            ("华为汽车", "601127", "赛力斯"),
            ("存储芯片", "603986", "兆易创新"),
            ("机器人概念", "300124", "汇川技术"),
            ("中特估高股息", "601088", "中国神华"),
        ]

        def _make_sectors(src_list):
            items = []
            for name, lead_sym, lead_name in src_list:
                pct = round(r.uniform(-2.6, 5.4), 2)
                inflow = round(r.uniform(-18e8, 45e8), 2)
                items.append(
                    {
                        "name": name,
                        "pct_chg": pct,
                        "main_net_inflow": inflow,
                        "up_count": r.randint(12, 68),
                        "down_count": r.randint(4, 38),
                        "leader_symbol": lead_sym,
                        "leader_name": lead_name,
                        "leader_pct_chg": round(max(pct + 1.5, r.uniform(1.5, 10.0)), 2),
                    }
                )
            items.sort(key=lambda x: x["pct_chg"], reverse=True)
            return items

        ladder_seed = [
            ("002261", "拓维信息", 4, "鸿蒙算力", "09:31:15", 3.8e8),
            ("300308", "中际旭创", 3, "光模块CPO", "09:42:08", 2.9e8),
            ("002371", "北方华创", 2, "半导体设备", "10:08:22", 2.1e8),
            ("603019", "中科曙光", 2, "算力服务器", "10:25:40", 1.7e8),
            ("688256", "寒武纪", 1, "AI算力芯片", "11:12:03", 1.4e8),
            ("002156", "通富微电", 1, "半导体封测", "13:18:50", 1.1e8),
            ("300476", "胜宏科技", 1, "PCB算力", "14:05:12", 0.9e8),
        ]
        limit_up_ladder = [
            {
                "symbol": sym,
                "name": name,
                "consecutive_boards": bds,
                "industry": ind,
                "first_seal_time": ft,
                "seal_amount": sa,
                "pct_chg": 20.0 if sym.startswith(("300", "688")) else 10.0,
                "turnover_rate": round(r.uniform(6.5, 22.0), 2),
                "amount": round(r.uniform(8e8, 42e8), 2),
            }
            for sym, name, bds, ind, ft, sa in ladder_seed
        ]
        broken_pool = [
            {
                "symbol": "300418",
                "name": "昆仑万维",
                "industry": "人工智能",
                "pct_chg": round(r.uniform(4.2, 11.5), 2),
                "broken_count": r.randint(1, 3),
                "turnover_rate": round(r.uniform(12.0, 26.0), 2),
                "amount": round(r.uniform(12e8, 35e8), 2),
            },
            {
                "symbol": "000977",
                "name": "浪潮信息",
                "industry": "算力服务器",
                "pct_chg": round(r.uniform(2.5, 6.8), 2),
                "broken_count": r.randint(1, 2),
                "turnover_rate": round(r.uniform(9.0, 18.0), 2),
                "amount": round(r.uniform(15e8, 40e8), 2),
            },
        ]
        limit_down_pool = [
            {
                "symbol": "000002",
                "name": "万科A",
                "industry": "房地产",
                "pct_chg": -10.0,
                "turnover_rate": round(r.uniform(2.5, 7.5), 2),
                "amount": round(r.uniform(4e8, 12e8), 2),
            },
        ]
        return {
            "trade_date": td.isoformat(),
            "industries": _make_sectors(industries),
            "concepts": _make_sectors(concepts),
            "limit_up_ladder": limit_up_ladder,
            "broken_pool": broken_pool,
            "limit_down_pool": limit_down_pool,
            "data_source": "mock",
        }
