"use client";

import { useEffect, useRef, useState } from "react";
import { AlertTriangle, Star, TrendingDown, TrendingUp } from "lucide-react";
import { changeTextClass, formatAmountCN, formatPct, getMarketPalette } from "@/lib/colors";
import type { ColorSchemeMode, KLineResponse } from "@/lib/types";

interface KLineChartProps {
  data: KLineResponse | null;
  loading: boolean;
  period: "daily" | "weekly" | "monthly";
  onPeriodChange: (p: "daily" | "weekly" | "monthly") => void;
  colorScheme: ColorSchemeMode;
  inWatchlist: boolean;
  isAuctionCore: boolean;
  onQuickAddWatchlist: () => void;
  onToggleAuctionCore: () => void;
}

export function KLineChart({
  data,
  loading,
  period,
  onPeriodChange,
  colorScheme,
  inWatchlist,
  isAuctionCore,
  onQuickAddWatchlist,
  onToggleAuctionCore,
}: KLineChartProps) {
  const chartContainerRef = useRef<HTMLDivElement | null>(null);
  const [showMA, setShowMA] = useState(true);
  const [showBOLL, setShowBOLL] = useState(true);
  const [showLevels, setShowLevels] = useState(true);
  const [showMarkers, setShowMarkers] = useState(true);

  const palette = getMarketPalette(colorScheme);
  const prec = data?.stock.price_precision ?? (data?.stock.asset_type === "etf" ? 3 : 2);
  const minMove = prec === 3 ? 0.001 : 0.01;

  useEffect(() => {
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
        width: el.clientWidth || 680,
        height: 410,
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
          timeVisible: false,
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

      const candleData = data!.bars.map((b) => ({
        time: b.trade_date as import("lightweight-charts").Time,
        open: b.open,
        high: b.high,
        low: b.low,
        close: b.close,
      }));
      candleSeries.setData(candleData);

      // Volume histogram
      const volSeries = chart.addHistogramSeries({
        priceFormat: { type: "volume" },
        priceScaleId: "",
      });
      volSeries.priceScale().applyOptions({
        scaleMargins: { top: 0.8, bottom: 0.0 },
      });
      volSeries.setData(
        data!.bars.map((b) => ({
          time: b.trade_date as import("lightweight-charts").Time,
          value: b.volume,
          color:
            b.close >= b.open
              ? `${palette.upHex}66`
              : `${palette.downHex}66`,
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
            data!.bars
              .filter((b) => b[def.key] !== null)
              .map((b) => ({
                time: b.trade_date as import("lightweight-charts").Time,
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
            data!.bars
              .filter((b) => b[def.key] !== null)
              .map((b) => ({
                time: b.trade_date as import("lightweight-charts").Time,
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

      // News event markers aligned to nearest available bar date
      if (showMarkers && data!.event_markers?.length) {
        const barDates = new Set(data!.bars.map((b) => b.trade_date));
        const fallbackDate = data!.bars[data!.bars.length - 1]?.trade_date;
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
  }, [data, showMA, showBOLL, showLevels, showMarkers, palette.upHex, palette.downHex, prec, minMove]);

  const latest = data?.latest;
  const flow = data?.capital_flow;

  return (
    <section className="panel flex flex-col overflow-hidden">
      {/* Stock Header */}
      <div className="panel-header px-3.5 py-2.5 flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-baseline gap-2">
          <h2 className="text-base font-bold text-slate-100">
            {data?.stock.name || "加载中..."}
          </h2>
          <span className="font-mono text-xs text-sky-400 font-semibold">
            {data?.stock.market ? `${data.stock.market}.` : ""}
            {data?.stock.symbol}
          </span>
          {data?.stock.asset_type === "etf" && (
            <span className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-sky-500/15 border border-sky-500/40 text-sky-300 font-semibold">
              ETF · {data.stock.limit_pct ?? 10}%
            </span>
          )}
          {data?.stock.industry && (
            <span className="text-[11px] px-1.5 py-0.5 rounded bg-terminal-bg border border-terminal-border text-slate-400">
              {data.stock.industry}
            </span>
          )}
          {latest && (
            <div className="flex items-baseline gap-2 pl-1 tabular-nums">
              <span className={`font-mono text-lg font-bold ${changeTextClass(latest.pct_chg, colorScheme)}`}>
                {latest.close.toFixed(prec)}
              </span>
              <span className={`font-mono text-xs font-semibold ${changeTextClass(latest.pct_chg, colorScheme)}`}>
                {formatPct(latest.pct_chg)}
              </span>
              <span className="text-[11px] text-terminal-muted hidden sm:inline">
                换手 {latest.turnover_rate.toFixed(2)}% · 量比 {(latest.vol_ratio ?? 1).toFixed(2)} · 额 {formatAmountCN(latest.amount)}
              </span>
            </div>
          )}
        </div>

        <div className="flex items-center gap-1.5">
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

      {/* Period & Overlay Toolbar */}
      <div className="px-3.5 py-1.5 border-b border-[#18212d] flex flex-wrap items-center justify-between gap-2 text-[11px]">
        <div className="flex items-center gap-1">
          {(
            [
              ["daily", "日线"],
              ["weekly", "周线"],
              ["monthly", "月线"],
            ] as const
          ).map(([pKey, label]) => (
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
        </div>

        <div className="flex flex-wrap items-center gap-3 text-slate-300">
          <label className="inline-flex items-center gap-1 cursor-pointer">
            <input type="checkbox" checked={showMA} onChange={(e) => setShowMA(e.target.checked)} />
            <span>均线 MA</span>
          </label>
          <label className="inline-flex items-center gap-1 cursor-pointer">
            <input type="checkbox" checked={showBOLL} onChange={(e) => setShowBOLL(e.target.checked)} />
            <span>布林 BOLL</span>
          </label>
          <label className="inline-flex items-center gap-1 cursor-pointer">
            <input type="checkbox" checked={showLevels} onChange={(e) => setShowLevels(e.target.checked)} />
            <span>支撑/阻力</span>
          </label>
          <label className="inline-flex items-center gap-1 cursor-pointer">
            <input type="checkbox" checked={showMarkers} onChange={(e) => setShowMarkers(e.target.checked)} />
            <span>快讯打点</span>
          </label>
        </div>
      </div>

      {/* Prominent Mock Fallback Warning Banner */}
      {data?.data_status === "Mock" && (
        <div
          role="alert"
          className="px-3.5 py-2 bg-amber-500/10 border-b border-amber-500/30 text-[11px] text-amber-200 flex items-center gap-2"
        >
          <AlertTriangle className="w-3.5 h-3.5 text-amber-400 shrink-0" />
          <span>
            当前标的（{data.stock.symbol}）实时行情源暂不可达，已自动降级为模拟数据（Mock），价格非实盘报价；接入通达信（TDX_DATA_DIR / TDX_GATEWAY_URL）或刷新网络后即可恢复实盘行情。
          </span>
        </div>
      )}

      {/* Lightweight Charts Canvas */}
      <div className="relative bg-[#0b1017] min-h-[410px]">
        {loading && (
          <div className="absolute inset-0 z-10 flex items-center justify-center bg-[#0b1017]/75 text-xs text-slate-400">
            正在加载 K 线与技术图形指标...
          </div>
        )}
        <div ref={chartContainerRef} className="w-full h-[410px]" />
      </div>

      {/* Bottom Quantitative Readout Strip: Indicators + Capital Flow + Pattern Signals */}
      <div className="p-3 border-t border-terminal-border space-y-2.5 bg-[#0c1118]">
        {/* Key Indicator & Capital Flow Metrics */}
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
            <div className="text-[10px] text-terminal-muted">当日主力净流入</div>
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
