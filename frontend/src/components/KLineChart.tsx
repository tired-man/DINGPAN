"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import type { EChartsOption } from "echarts";
import {
  AlertTriangle,
  BellPlus,
  PanelRightClose,
  PanelRightOpen,
  Radio,
  ShieldAlert,
  Star,
  TrendingDown,
  TrendingUp,
  Zap,
} from "lucide-react";
import { IntradayChart } from "@/components/IntradayChart";
import { OrderBookPanel } from "@/components/OrderBookPanel";
import { EChartBox } from "@/components/charts/EChartBox";
import { changeTextClass, formatAmountCN, formatPct, getMarketPalette } from "@/lib/colors";
import type {
  AdjustMode,
  BoardMetrics,
  ChartPeriod,
  ColorSchemeMode,
  KLineResponse,
  MinuteResponse,
  OrderBookResponse,
  ShortTermLiveSignal,
  SubIndicator,
} from "@/lib/types";

interface KLineChartProps {
  data: KLineResponse | null;
  minuteData: MinuteResponse | null;
  orderBook: OrderBookResponse | null;
  boardMetrics?: BoardMetrics | null;
  liveSignals?: ShortTermLiveSignal[];
  loading: boolean;
  minuteLoading: boolean;
  period: ChartPeriod;
  adjust: AdjustMode;
  autoRefresh: boolean;
  onPeriodChange: (p: ChartPeriod) => void;
  onAdjustChange: (a: AdjustMode) => void;
  onToggleAutoRefresh: () => void;
  colorScheme: ColorSchemeMode;
  inWatchlist: boolean;
  isAuctionCore: boolean;
  onQuickAddWatchlist: () => void;
  onToggleAuctionCore: () => void;
  onOpenAlertForSymbol?: () => void;
}

const PERIOD_OPTIONS: ReadonlyArray<[ChartPeriod, string]> = [
  ["minute", "分时"],
  ["5m", "5分"],
  ["15m", "15分"],
  ["30m", "30分"],
  ["60m", "60分"],
  ["daily", "日线"],
  ["weekly", "周线"],
  ["monthly", "月线"],
];

const ADJUST_OPTIONS: ReadonlyArray<[AdjustMode, string]> = [
  ["qfq", "前复权"],
  ["hfq", "后复权"],
  ["none", "不复权"],
];

function parseChartTime(raw: string, isIntraday: boolean): import("lightweight-charts").Time {
  if (!isIntraday) {
    return raw.slice(0, 10) as import("lightweight-charts").Time;
  }
  // Format "YYYY-MM-DD HH:MM" -> display as CST wall-clock UTC seconds for lightweight-charts axis
  const clean = raw.replace("T", " ").trim();
  const [dPart, tPart = "09:30"] = clean.split(" ");
  const [y, m, d] = dPart.split("-").map(Number);
  const [hh, mm] = tPart.split(":").map(Number);
  const utcSec = Math.floor(Date.UTC(y || 2026, (m || 1) - 1, d || 1, hh || 9, mm || 30, 0) / 1000);
  return utcSec as import("lightweight-charts").UTCTimestamp;
}

export function KLineChart({
  data,
  minuteData,
  orderBook,
  boardMetrics,
  liveSignals,
  loading,
  minuteLoading,
  period,
  adjust,
  autoRefresh,
  onPeriodChange,
  onAdjustChange,
  onToggleAutoRefresh,
  colorScheme,
  inWatchlist,
  isAuctionCore,
  onQuickAddWatchlist,
  onToggleAuctionCore,
  onOpenAlertForSymbol,
}: KLineChartProps) {
  const chartContainerRef = useRef<HTMLDivElement | null>(null);
  const [showMA, setShowMA] = useState(true);
  const [showBOLL, setShowBOLL] = useState(false);
  const [showLevels, setShowLevels] = useState(true);
  const [showMarkers, setShowMarkers] = useState(true);
  const [subIndicator, setSubIndicator] = useState<SubIndicator>("macd");
  const [showOrderBook, setShowOrderBook] = useState(true);

  const palette = getMarketPalette(colorScheme);
  const stockInfo = minuteData?.stock || data?.stock || orderBook?.stock;
  const prec = stockInfo?.price_precision ?? (stockInfo?.asset_type === "etf" ? 3 : 2);
  const minMove = prec === 3 ? 0.001 : 0.01;
  const isMinuteMode = period === "minute";
  const isIntradayKline = period === "5m" || period === "15m" || period === "30m" || period === "60m";

  useEffect(() => {
    if (isMinuteMode) return;
    if (!data || !data.bars.length || !chartContainerRef.current) return;
    let disposed = false;
    let ro: ResizeObserver | null = null;
    let chartCleanup: (() => void) | null = null;

    async function renderChart() {
      const lc = await import("lightweight-charts");
      if (disposed || !chartContainerRef.current) return;

      const el = chartContainerRef.current;
      el.innerHTML = "";

      const chart = lc.createChart(el, {
        width: el.clientWidth || 620,
        height: 360,
        layout: {
          background: { type: lc.ColorType.Solid, color: "#0b1017" },
          textColor: "#94a3b8",
          fontFamily: "JetBrains Mono, monospace",
        },
        grid: {
          vertLines: { color: "rgba(31, 42, 56, 0.55)" },
          horzLines: { color: "rgba(31, 42, 56, 0.55)" },
        },
        crosshair: {
          mode: lc.CrosshairMode.Normal,
          vertLine: { color: "#475569", labelBackgroundColor: "#1e293b" },
          horzLine: { color: "#475569", labelBackgroundColor: "#1e293b" },
        },
        rightPriceScale: {
          borderColor: "#1f2a38",
          scaleMargins: { top: 0.08, bottom: 0.24 },
        },
        timeScale: {
          borderColor: "#1f2a38",
          timeVisible: isIntradayKline,
          secondsVisible: false,
        },
      });

      const candleSeries = chart.addCandlestickSeries({
        upColor: palette.upHex,
        downColor: palette.downHex,
        wickUpColor: palette.upHex,
        wickDownColor: palette.downHex,
        borderVisible: false,
        priceFormat: { type: "price", precision: prec, minMove },
      });

      // Deduplicate timestamps strictly ascending for lightweight-charts safety
      const seenTimes = new Set<string | number>();
      const validBars = data!.bars.filter((b) => {
        const t = parseChartTime(b.trade_date, isIntradayKline);
        const key = String(t);
        if (seenTimes.has(key)) return false;
        seenTimes.add(key);
        return true;
      });

      candleSeries.setData(
        validBars.map((b) => ({
          time: parseChartTime(b.trade_date, isIntradayKline),
          open: b.open,
          high: b.high,
          low: b.low,
          close: b.close,
        }))
      );

      // Volume histogram
      const volSeries = chart.addHistogramSeries({
        priceFormat: { type: "volume" },
        priceScaleId: "",
      });
      volSeries.priceScale().applyOptions({
        scaleMargins: { top: 0.8, bottom: 0.0 },
      });
      volSeries.setData(
        validBars.map((b) => ({
          time: parseChartTime(b.trade_date, isIntradayKline),
          value: b.volume,
          color: b.close >= b.open ? `${palette.upHex}66` : `${palette.downHex}66`,
        }))
      );

      // Moving Averages
      if (showMA) {
        const maDefs: Array<{ key: "ma5" | "ma10" | "ma20" | "ma60"; color: string }> = [
          { key: "ma5", color: "#f8fafc" },
          { key: "ma10", color: "#fbbf24" },
          { key: "ma20", color: "#38bdf8" },
          { key: "ma60", color: "#f97316" },
        ];
        for (const def of maDefs) {
          const line = chart.addLineSeries({
            color: def.color,
            lineWidth: 1,
            priceLineVisible: false,
            lastValueVisible: false,
            crosshairMarkerVisible: false,
            priceFormat: { type: "price", precision: prec, minMove },
          });
          line.setData(
            validBars
              .filter((b) => b[def.key] !== null)
              .map((b) => ({
                time: parseChartTime(b.trade_date, isIntradayKline),
                value: b[def.key] as number,
              }))
          );
        }
      }

      // Bollinger Bands
      if (showBOLL) {
        const bollDefs: Array<{ key: "boll_upper" | "boll_lower"; color: string }> = [
          { key: "boll_upper", color: "rgba(148, 163, 184, 0.55)" },
          { key: "boll_lower", color: "rgba(148, 163, 184, 0.55)" },
        ];
        for (const def of bollDefs) {
          const line = chart.addLineSeries({
            color: def.color,
            lineWidth: 1,
            lineStyle: lc.LineStyle.Dotted,
            priceLineVisible: false,
            lastValueVisible: false,
            crosshairMarkerVisible: false,
            priceFormat: { type: "price", precision: prec, minMove },
          });
          line.setData(
            validBars
              .filter((b) => b[def.key] !== null)
              .map((b) => ({
                time: parseChartTime(b.trade_date, isIntradayKline),
                value: b[def.key] as number,
              }))
          );
        }
      }

      // Support / Resistance / Invalidation lines
      if (showLevels && data!.key_levels) {
        const s0 = data!.key_levels.support_levels[0];
        const r0 = data!.key_levels.resistance_levels[0];
        const inv = data!.key_levels.invalidation_level;
        if (r0) {
          candleSeries.createPriceLine({
            price: r0,
            color: "#fb923c",
            lineWidth: 1,
            lineStyle: lc.LineStyle.Dashed,
            axisLabelVisible: true,
            title: "阻力",
          });
        }
        if (s0) {
          candleSeries.createPriceLine({
            price: s0,
            color: "#38bdf8",
            lineWidth: 1,
            lineStyle: lc.LineStyle.Dashed,
            axisLabelVisible: true,
            title: "支撑",
          });
        }
        if (inv) {
          candleSeries.createPriceLine({
            price: inv,
            color: "#94a3b8",
            lineWidth: 1,
            lineStyle: lc.LineStyle.SparseDotted,
            axisLabelVisible: true,
            title: "失效",
          });
        }
      }

      // News event markers (daily/weekly/monthly only)
      if (!isIntradayKline && showMarkers && data!.event_markers?.length) {
        const barDates = new Set(validBars.map((b) => b.trade_date.slice(0, 10)));
        const fallbackDate = validBars[validBars.length - 1]?.trade_date.slice(0, 10);
        const markers: import("lightweight-charts").SeriesMarker<import("lightweight-charts").Time>[] = [];
        const usedDates = new Set<string>();
        for (const ev of data!.event_markers) {
          const d = ev.trade_date && barDates.has(ev.trade_date) ? ev.trade_date : fallbackDate;
          if (!d || usedDates.has(d)) continue;
          usedDates.add(d);
          markers.push({
            time: d as import("lightweight-charts").Time,
            position: ev.sentiment === "negative" ? "aboveBar" : "belowBar",
            color: ev.sentiment === "negative" ? "#f59e0b" : "#38bdf8",
            shape: ev.sentiment === "negative" ? "arrowDown" : "arrowUp",
            text: `讯Lv${ev.impact_level}`,
          });
        }
        markers.sort((a, b) => String(a.time).localeCompare(String(b.time)));
        if (markers.length) {
          candleSeries.setMarkers(markers);
        }
      }

      chart.timeScale().fitContent();

      ro = new ResizeObserver(() => {
        if (!disposed && chartContainerRef.current) {
          chart.applyOptions({ width: chartContainerRef.current.clientWidth });
        }
      });
      ro.observe(el);

      chartCleanup = () => {
        chart.remove();
      };
    }

    renderChart();

    return () => {
      disposed = true;
      ro?.disconnect();
      chartCleanup?.();
    };
  }, [data, isMinuteMode, isIntradayKline, showMA, showBOLL, showLevels, showMarkers, palette.upHex, palette.downHex, prec, minMove]);

  // Sub-chart ECharts option for MACD / KDJ / RSI
  const subOption: EChartsOption = useMemo(() => {
    const bars = data?.bars || [];
    if (!bars.length || subIndicator === "none") {
      return { backgroundColor: "transparent" };
    }
    const dates = bars.map((b) => (isIntradayKline ? b.trade_date.slice(5) : b.trade_date.slice(5)));

    const base: EChartsOption = {
      backgroundColor: "#0b1017",
      animation: false,
      grid: { left: 46, right: 44, top: 18, bottom: 20 },
      tooltip: {
        trigger: "axis",
        backgroundColor: "#111822",
        borderColor: "#243244",
        textStyle: { color: "#e6edf5", fontSize: 10, fontFamily: "JetBrains Mono, monospace" },
      },
      xAxis: {
        type: "category",
        data: dates,
        axisLine: { lineStyle: { color: "#1f2a38" } },
        axisLabel: { color: "#64748b", fontSize: 9 },
      },
      yAxis: {
        type: "value",
        scale: true,
        splitNumber: 2,
        splitLine: { lineStyle: { color: "rgba(31,42,56,0.45)" } },
        axisLabel: { color: "#64748b", fontSize: 9, fontFamily: "JetBrains Mono, monospace" },
      },
    };

    if (subIndicator === "macd") {
      return {
        ...base,
        series: [
          {
            name: "MACD柱",
            type: "bar",
            barMaxWidth: 5,
            data: bars.map((b) => ({
              value: b.macd_hist ?? 0,
              itemStyle: { color: (b.macd_hist ?? 0) >= 0 ? palette.upHex : palette.downHex },
            })),
          },
          {
            name: "DIF",
            type: "line",
            showSymbol: false,
            lineStyle: { color: "#f8fafc", width: 1.2 },
            data: bars.map((b) => b.macd_dif),
          },
          {
            name: "DEA",
            type: "line",
            showSymbol: false,
            lineStyle: { color: "#fbbf24", width: 1.2 },
            data: bars.map((b) => b.macd_dea),
          },
        ],
      };
    }

    if (subIndicator === "kdj") {
      return {
        ...base,
        series: [
          { name: "K", type: "line", showSymbol: false, lineStyle: { color: "#f8fafc", width: 1.2 }, data: bars.map((b) => b.kdj_k) },
          { name: "D", type: "line", showSymbol: false, lineStyle: { color: "#fbbf24", width: 1.2 }, data: bars.map((b) => b.kdj_d) },
          { name: "J", type: "line", showSymbol: false, lineStyle: { color: "#c084fc", width: 1.2 }, data: bars.map((b) => b.kdj_j) },
        ],
      };
    }

    return {
      ...base,
      yAxis: {
        ...base.yAxis,
        min: 0,
        max: 100,
      },
      series: [
        {
          name: "RSI(14)",
          type: "line",
          showSymbol: false,
          lineStyle: { color: "#38bdf8", width: 1.5 },
          data: bars.map((b) => b.rsi14),
          markLine: {
            symbol: "none",
            silent: true,
            lineStyle: { color: "#475569", type: "dashed", width: 1 },
            label: { color: "#64748b", fontSize: 9 },
            data: [{ yAxis: 70 }, { yAxis: 30 }],
          },
        },
      ],
    };
  }, [data, subIndicator, isIntradayKline, palette.upHex, palette.downHex]);

  const latest = data?.latest;
  const liveQuote = orderBook?.book || minuteData?.quote;
  const displayPrice = liveQuote?.price && liveQuote.price > 0 ? liveQuote.price : latest?.close;
  const displayPct = liveQuote ? liveQuote.pct_chg : latest?.pct_chg;
  const displayAmount = liveQuote?.amount && liveQuote.amount > 0 ? liveQuote.amount : latest?.amount;
  const displayTurnover = liveQuote?.turnover_rate && liveQuote.turnover_rate > 0 ? liveQuote.turnover_rate : latest?.turnover_rate;
  const displayVolRatio = liveQuote?.vol_ratio && liveQuote.vol_ratio > 0 ? liveQuote.vol_ratio : latest?.vol_ratio;

  const flow = data?.capital_flow;
  const activeDataStatus = isMinuteMode ? minuteData?.data_status : data?.data_status;

  // Compute or use server-supplied short-term board metrics & risk/reward ratio
  const effPreClose =
    boardMetrics?.pre_close ||
    liveQuote?.pre_close ||
    minuteData?.pre_close ||
    latest?.pre_close ||
    0;
  const effLimPct = boardMetrics?.limit_pct ?? stockInfo?.limit_pct ?? 10;
  const effLimitUp =
    boardMetrics?.limit_up_price ??
    (effPreClose > 0 ? Number((effPreClose * (1 + effLimPct / 100)).toFixed(prec)) : null);
  const effLimitDown =
    boardMetrics?.limit_down_price ??
    (effPreClose > 0 ? Number((effPreClose * (1 - effLimPct / 100)).toFixed(prec)) : null);
  const distToLu =
    boardMetrics?.dist_to_limit_up_pct ??
    (effLimitUp && effPreClose > 0 && displayPrice
      ? Math.max(0, Number((((effLimitUp - displayPrice) / effPreClose) * 100).toFixed(2)))
      : null);
  const lastMinPt = minuteData?.points?.length
    ? minuteData.points[minuteData.points.length - 1]
    : null;
  const effVwap = boardMetrics?.vwap ?? lastMinPt?.avg_price ?? null;
  const effVwapDev =
    boardMetrics?.vwap_dev_pct ??
    (effVwap && effVwap > 0 && displayPrice
      ? Number((((displayPrice / effVwap - 1) * 100)).toFixed(2))
      : 0);
  const effFloatMv = boardMetrics?.float_mv || liveQuote?.float_mv || 0;
  const sealAmt = boardMetrics?.seal_amount ?? 0;
  const sealRatio = boardMetrics?.seal_to_amount_ratio ?? 0;
  const isAtLu = boardMetrics?.is_limit_up ?? Boolean(effLimitUp && displayPrice && displayPrice >= effLimitUp - minMove * 0.5);
  const isBroken = boardMetrics?.is_broken_board ?? false;

  // Risk / Reward calculation against technical key_levels
  const stopLevel =
    data?.key_levels?.invalidation_level ?? data?.key_levels?.support_levels?.[0] ?? null;
  const targetLevel = data?.key_levels?.resistance_levels?.[0] ?? effLimitUp ?? null;
  const rrRatio = useMemo(() => {
    if (!displayPrice || !stopLevel || !targetLevel) return null;
    const risk = displayPrice - stopLevel;
    const reward = targetLevel - displayPrice;
    if (risk <= 0 || reward <= 0) return null;
    return (reward / risk).toFixed(2);
  }, [displayPrice, stopLevel, targetLevel]);

  return (
    <section className="panel flex flex-col overflow-hidden">
      {/* Stock Header */}
      <div className="panel-header px-3.5 py-2.5 flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-baseline gap-2">
          <h2 className="text-base font-bold text-slate-100">
            {stockInfo?.name || "加载中..."}
          </h2>
          <span className="font-mono text-xs text-sky-400 font-semibold">
            {stockInfo?.market ? `${stockInfo.market}.` : ""}
            {stockInfo?.symbol}
          </span>
          {stockInfo?.asset_type === "etf" && (
            <span className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-sky-500/15 border border-sky-500/40 text-sky-300 font-semibold">
              ETF · {stockInfo.limit_pct ?? 10}%
            </span>
          )}
          {stockInfo?.industry && (
            <span className="text-[11px] px-1.5 py-0.5 rounded bg-terminal-bg border border-terminal-border text-slate-400">
              {stockInfo.industry}
            </span>
          )}
          {displayPrice !== undefined && (
            <div className="flex items-baseline gap-2 pl-1 tabular-nums">
              <span className={`font-mono text-lg font-bold ${changeTextClass(displayPct, colorScheme)}`}>
                {displayPrice.toFixed(prec)}
              </span>
              <span className={`font-mono text-xs font-semibold ${changeTextClass(displayPct, colorScheme)}`}>
                {formatPct(displayPct)}
              </span>
              <span className="text-[11px] text-terminal-muted hidden sm:inline">
                换手 {(displayTurnover ?? 0).toFixed(2)}% · 量比 {(displayVolRatio ?? 1).toFixed(2)} · 额 {formatAmountCN(displayAmount)}
              </span>
            </div>
          )}
        </div>

        <div className="flex items-center gap-1.5">
          {onOpenAlertForSymbol && (
            <button
              type="button"
              onClick={onOpenAlertForSymbol}
              className="px-2 py-1 rounded bg-terminal-bg hover:bg-terminal-hover border border-terminal-border text-amber-300 text-xs inline-flex items-center gap-1"
              title="为当前标的设置盘中价格/短线打板告警 (Alt+A)"
            >
              <BellPlus className="w-3.5 h-3.5" />
              <span className="hidden xl:inline">短线提醒</span>
            </button>
          )}
          {!inWatchlist ? (
            <button
              type="button"
              onClick={onQuickAddWatchlist}
              className="px-2.5 py-1 rounded bg-sky-600/20 hover:bg-sky-600/30 border border-sky-500/40 text-sky-300 text-xs font-medium transition"
            >
              + 加入自选
            </button>
          ) : (
            <button
              type="button"
              onClick={onToggleAuctionCore}
              className={`px-2.5 py-1 rounded border text-xs inline-flex items-center gap-1 transition ${
                isAuctionCore
                  ? "bg-amber-500/15 border-amber-500/40 text-amber-300"
                  : "bg-terminal-bg border-terminal-border text-slate-400 hover:text-slate-200"
              }`}
              title="切换竞价核心高频监控池（上限20只）"
            >
              <Star className={`w-3.5 h-3.5 ${isAuctionCore ? "fill-amber-400 text-amber-400" : ""}`} />
              {isAuctionCore ? "竞价核心" : "设为核心"}
            </button>
          )}
        </div>
      </div>

      {/* Short-Term Intraday Board, Seal, VWAP & R:R Combat Strip */}
      <div className="px-3.5 py-1.5 border-b border-[#18212d] bg-[#090e15] flex flex-wrap items-center justify-between gap-2 text-[11px] font-mono tabular-nums">
        <div className="flex flex-wrap items-center gap-3">
          {effLimitUp !== null && (
            <span>
              <span className="text-terminal-muted">涨停 </span>
              <span className={`font-semibold ${palette.upText}`}>{effLimitUp.toFixed(prec)}</span>
            </span>
          )}
          {effLimitDown !== null && (
            <span>
              <span className="text-terminal-muted">跌停 </span>
              <span className={`font-semibold ${palette.downText}`}>{effLimitDown.toFixed(prec)}</span>
            </span>
          )}

          {isAtLu && sealAmt > 0 ? (
            <span className="px-1.5 py-0.5 rounded bg-amber-500/20 border border-amber-500/40 text-amber-300 font-semibold">
              封单 {formatAmountCN(sealAmt)} (封成比 {sealRatio.toFixed(1)}%)
            </span>
          ) : isBroken ? (
            <span className="px-1.5 py-0.5 rounded bg-amber-500/15 border border-amber-500/40 text-amber-300">
              ⚠️ 当日摸板炸板
            </span>
          ) : distToLu !== null && distToLu <= 2.2 ? (
            <span className={`px-1.5 py-0.5 rounded border font-semibold ${palette.upBg} ${palette.upText} ${palette.upBorder}`}>
              🔥 距涨停仅 {distToLu.toFixed(2)}%
            </span>
          ) : distToLu !== null ? (
            <span className="text-slate-400">
              距板 <span className="text-slate-200">{distToLu.toFixed(2)}%</span>
            </span>
          ) : null}

          {effVwap !== null && effVwap > 0 && (
            <span>
              <span className="text-terminal-muted">均价 </span>
              <span className="text-amber-300">{effVwap.toFixed(prec)}</span>
              <span className={`ml-1 ${changeTextClass(effVwapDev, colorScheme)}`}>
                ({effVwapDev >= 0 ? "水上+" : "水下"}
                {effVwapDev.toFixed(2)}%)
              </span>
            </span>
          )}

          {effFloatMv > 0 && (
            <span className="hidden md:inline text-slate-400">
              流通 <span className="text-slate-200">{effFloatMv.toFixed(1)}亿</span>
            </span>
          )}

          {rrRatio && (
            <span
              className="hidden sm:inline text-slate-400"
              title={`参考阻力 ${targetLevel?.toFixed(prec)} / 止损失效位 ${stopLevel?.toFixed(prec)}`}
            >
              盈亏比 <span className="text-sky-300 font-semibold">{rrRatio}:1</span>
            </span>
          )}
        </div>

        {/* Live Short-Term Signal Pills on Current Stock */}
        {liveSignals && liveSignals.length > 0 && (
          <div className="flex flex-wrap items-center gap-1">
            {liveSignals.slice(0, 3).map((sig) => {
              const isDanger = sig.tone === "danger" || sig.direction === "bearish";
              return (
                <span
                  key={sig.alert_type}
                  title={sig.message}
                  className={`px-1.5 py-0.5 rounded border text-[10px] font-sans font-semibold inline-flex items-center gap-0.5 ${
                    isDanger
                      ? `${palette.downBg} ${palette.downText} ${palette.downBorder}`
                      : `${palette.upBg} ${palette.upText} ${palette.upBorder}`
                  }`}
                >
                  {isDanger ? <ShieldAlert className="w-2.5 h-2.5" /> : <Zap className="w-2.5 h-2.5" />}
                  {sig.label}
                </span>
              );
            })}
          </div>
        )}
      </div>

      {/* Period, Adjust, Auto-Refresh & Overlay Toolbar */}
      <div className="px-3.5 py-1.5 border-b border-[#18212d] flex flex-wrap items-center justify-between gap-2 text-[11px]">
        <div className="flex flex-wrap items-center gap-1">
          {PERIOD_OPTIONS.map(([pKey, label]) => (
            <button
              key={pKey}
              type="button"
              onClick={() => onPeriodChange(pKey)}
              className={`px-2 py-0.5 rounded font-medium transition ${
                period === pKey
                  ? "bg-sky-500/20 text-sky-300 border border-sky-500/40"
                  : "text-slate-400 hover:text-slate-200 border border-transparent"
              }`}
            >
              {label}
            </button>
          ))}

          {!isMinuteMode && (
            <select
              aria-label="复权方式"
              value={adjust}
              onChange={(e) => onAdjustChange(e.target.value as AdjustMode)}
              className="ml-1 bg-terminal-bg border border-terminal-border rounded px-1.5 py-0.5 text-[11px] text-slate-200"
            >
              {ADJUST_OPTIONS.map(([val, lbl]) => (
                <option key={val} value={val}>
                  {lbl}
                </option>
              ))}
            </select>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2.5 text-slate-300">
          {!isMinuteMode && (
            <>
              <label className="inline-flex items-center gap-1 cursor-pointer">
                <input type="checkbox" checked={showMA} onChange={(e) => setShowMA(e.target.checked)} />
                <span>MA</span>
              </label>
              <label className="inline-flex items-center gap-1 cursor-pointer">
                <input type="checkbox" checked={showBOLL} onChange={(e) => setShowBOLL(e.target.checked)} />
                <span>BOLL</span>
              </label>
              <label className="inline-flex items-center gap-1 cursor-pointer">
                <input type="checkbox" checked={showLevels} onChange={(e) => setShowLevels(e.target.checked)} />
                <span>支撑阻力</span>
              </label>
              {!isIntradayKline && (
                <label className="inline-flex items-center gap-1 cursor-pointer">
                  <input type="checkbox" checked={showMarkers} onChange={(e) => setShowMarkers(e.target.checked)} />
                  <span>快讯打点</span>
                </label>
              )}
            </>
          )}

          <button
            type="button"
            onClick={onToggleAutoRefresh}
            className={`px-2 py-0.5 rounded border text-[10px] font-mono inline-flex items-center gap-1 ${
              autoRefresh
                ? "bg-emerald-500/15 border-emerald-500/40 text-emerald-300"
                : "bg-terminal-bg border-terminal-border text-slate-400"
            }`}
            title="交易时段自动每 8 秒刷新分时、五档盘口与自选实时报价"
          >
            <Radio className={`w-3 h-3 ${autoRefresh ? "animate-pulse" : ""}`} />
            {autoRefresh ? "实时刷新 ON" : "实时刷新 OFF"}
          </button>

          <button
            type="button"
            onClick={() => setShowOrderBook((v) => !v)}
            className="p-1 rounded bg-terminal-bg border border-terminal-border text-slate-400 hover:text-slate-200"
            title={showOrderBook ? "折叠五档盘口与逐笔" : "展开五档盘口与逐笔"}
          >
            {showOrderBook ? <PanelRightClose className="w-3.5 h-3.5" /> : <PanelRightOpen className="w-3.5 h-3.5" />}
          </button>
        </div>
      </div>

      {/* Prominent Mock Fallback Warning Banner */}
      {activeDataStatus === "Mock" && (
        <div
          role="alert"
          className="px-3.5 py-2 bg-amber-500/10 border-b border-amber-500/30 text-[11px] text-amber-200 flex items-center gap-2"
        >
          <AlertTriangle className="w-3.5 h-3.5 text-amber-400 shrink-0" />
          <span>
            当前标的（{stockInfo?.symbol}）{isMinuteMode ? "分时" : "K线"}实时行情源暂不可达，已自动降级为模拟数据（Mock），价格非实盘报价。
          </span>
        </div>
      )}

      {/* Main Chart + Collapsible Right 5-Level Order Book */}
      <div className={`grid grid-cols-1 ${showOrderBook ? "xl:grid-cols-12" : ""}`}>
        <div className={showOrderBook ? "xl:col-span-9 min-w-0" : "w-full"}>
          {isMinuteMode ? (
            <IntradayChart data={minuteData} loading={minuteLoading} colorScheme={colorScheme} />
          ) : (
            <div>
              <div className="relative bg-[#0b1017] min-h-[360px]">
                {loading && (
                  <div className="absolute inset-0 z-10 flex items-center justify-center bg-[#0b1017]/75 text-xs text-slate-400">
                    正在加载 {period} K 线与技术图形指标...
                  </div>
                )}
                <div ref={chartContainerRef} className="w-full h-[360px]" />
              </div>

              {/* Sub-indicator Switcher & Chart (MACD / KDJ / RSI) */}
              <div className="border-t border-[#18212d] bg-[#0b1017]">
                <div className="px-3 py-1 flex items-center justify-between text-[10px] border-b border-[#141c26]">
                  <div className="flex items-center gap-1.5">
                    <span className="text-terminal-muted">副图指标:</span>
                    {(
                      [
                        ["macd", "MACD"],
                        ["kdj", "KDJ"],
                        ["rsi", "RSI(14)"],
                        ["none", "隐藏"],
                      ] as const
                    ).map(([k, lbl]) => (
                      <button
                        key={k}
                        type="button"
                        onClick={() => setSubIndicator(k)}
                        className={`px-1.5 py-0.5 rounded font-mono ${
                          subIndicator === k
                            ? "bg-sky-500/20 text-sky-300"
                            : "text-slate-400 hover:text-slate-200"
                        }`}
                      >
                        {lbl}
                      </button>
                    ))}
                  </div>
                  {latest && subIndicator !== "none" && (
                    <span className="font-mono text-slate-400 tabular-nums">
                      {subIndicator === "macd" &&
                        `DIF ${latest.macd_dif?.toFixed(3) ?? "-"} · DEA ${latest.macd_dea?.toFixed(3) ?? "-"} · HIST ${latest.macd_hist?.toFixed(3) ?? "-"}`}
                      {subIndicator === "kdj" &&
                        `K ${latest.kdj_k?.toFixed(1) ?? "-"} · D ${latest.kdj_d?.toFixed(1) ?? "-"} · J ${latest.kdj_j?.toFixed(1) ?? "-"}`}
                      {subIndicator === "rsi" && `RSI(14) ${latest.rsi14?.toFixed(1) ?? "-"}`}
                    </span>
                  )}
                </div>
                {subIndicator !== "none" && data && data.bars.length > 0 && (
                  <EChartBox option={subOption} height={115} />
                )}
              </div>
            </div>
          )}
        </div>

        {showOrderBook && (
          <div className="xl:col-span-3 border-t xl:border-t-0 xl:border-l border-[#18212d]">
            <OrderBookPanel data={orderBook} colorScheme={colorScheme} />
          </div>
        )}
      </div>

      {/* Bottom Quantitative Readout Strip: Indicators + Capital Flow + Pattern Signals */}
      <div className="p-3 border-t border-terminal-border space-y-2.5 bg-[#0c1118]">
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-xs tabular-nums">
          <div className="bg-terminal-surface border border-terminal-border rounded px-2.5 py-1.5">
            <div className="text-[10px] text-terminal-muted">MA5 / MA20 / MA60</div>
            <div className="font-mono text-slate-200 mt-0.5">
              {latest?.ma5?.toFixed(prec) ?? "-"} / {latest?.ma20?.toFixed(prec) ?? "-"} / {latest?.ma60?.toFixed(prec) ?? "-"}
            </div>
          </div>
          <div className="bg-terminal-surface border border-terminal-border rounded px-2.5 py-1.5">
            <div className="text-[10px] text-terminal-muted">MACD / RSI(14) / KDJ</div>
            <div className="font-mono text-slate-200 mt-0.5">
              {latest?.macd_dif?.toFixed(2) ?? "-"} · R{latest?.rsi14?.toFixed(0) ?? "-"} · J{latest?.kdj_j?.toFixed(0) ?? "-"}
            </div>
          </div>
          <div className="bg-terminal-surface border border-terminal-border rounded px-2.5 py-1.5">
            <div className="flex items-center justify-between text-[10px] text-terminal-muted">
              <span>当日主力净流入</span>
              {data?.flow_data_status === "Mock" && (
                <span className="text-amber-400 font-mono">Mock</span>
              )}
            </div>
            <div className={`font-mono font-semibold mt-0.5 ${changeTextClass(flow?.main_net_inflow, colorScheme)}`}>
              {formatAmountCN(flow?.main_net_inflow)} ({formatPct(flow?.main_net_ratio, 1)})
            </div>
          </div>
          <div className="bg-terminal-surface border border-terminal-border rounded px-2.5 py-1.5">
            <div className="text-[10px] text-terminal-muted">近5日主力累计</div>
            <div className={`font-mono font-semibold mt-0.5 ${changeTextClass(flow?.five_day_net_inflow, colorScheme)}`}>
              {formatAmountCN(flow?.five_day_net_inflow)}
            </div>
          </div>
        </div>

        {/* Automated Technical Pattern Signals */}
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="text-[11px] text-terminal-muted mr-1">技术形态识别:</span>
          {(data?.signals || []).length === 0 ? (
            <span className="text-[11px] text-slate-500">常规震荡，无极端技术形态触发</span>
          ) : (
            data!.signals.map((sig) => (
              <span
                key={sig.code}
                title={sig.detail}
                className={`inline-flex items-center gap-1 px-2 py-0.5 rounded text-[11px] border ${
                  sig.direction === "bullish"
                    ? `${palette.upBg} ${palette.upText} ${palette.upBorder}`
                    : sig.direction === "bearish"
                    ? `${palette.downBg} ${palette.downText} ${palette.downBorder}`
                    : "bg-slate-700/30 text-slate-300 border-slate-600/40"
                }`}
              >
                {sig.direction === "bullish" ? (
                  <TrendingUp className="w-3 h-3" />
                ) : (
                  <TrendingDown className="w-3 h-3" />
                )}
                {sig.name}
              </span>
            ))
          )}
        </div>
      </div>
    </section>
  );
}
