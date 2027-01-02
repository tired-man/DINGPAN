"use client";

import { useMemo } from "react";
import type { EChartsOption } from "echarts";
import { AlertTriangle, Flame, Radar, RefreshCw, Sparkles, Zap } from "lucide-react";
import { EChartBox } from "@/components/charts/EChartBox";
import { changeTextClass, formatAmountCN, formatPct, getMarketPalette } from "@/lib/colors";
import type { AuctionCoreStock, AuctionRadarResponse, ColorSchemeMode } from "@/lib/types";

interface AuctionRadarProps {
  data: AuctionRadarResponse | null;
  loading: boolean;
  colorScheme: ColorSchemeMode;
  onRefresh: () => void;
  onSelectStock: (symbol: string) => void;
}

function AuctionSparklineCard({
  stock,
  colorScheme,
  onSelect,
}: {
  stock: AuctionCoreStock;
  colorScheme: ColorSchemeMode;
  onSelect: () => void;
}) {
  const palette = getMarketPalette(colorScheme);
  const gap = stock.gap_pct ?? 0;
  const lineColor = gap >= 0 ? palette.upHex : palette.downHex;

  const option: EChartsOption = useMemo(() => {
    const times = stock.ticks.map((t) => t.tick_time.slice(0, 5));
    const vals = stock.ticks.map((t) => t.pct_chg);
    const splitIdx = stock.ticks.findIndex((t) => t.tick_time >= "09:20:00");
    const splitLabel = splitIdx >= 0 ? times[splitIdx] : "09:20";

    return {
      backgroundColor: "transparent",
      animation: false,
      grid: { left: 36, right: 10, top: 18, bottom: 20 },
      tooltip: {
        trigger: "axis",
        backgroundColor: "#111822",
        borderColor: "#243244",
        textStyle: { color: "#e6edf5", fontSize: 11 },
        formatter: (params: unknown) => {
          const arr = Array.isArray(params) ? params : [params];
          const p = arr[0] as { name?: string; value?: number } | undefined;
          if (!p) return "";
          return `${p.name}<br/>参考涨幅: ${(p.value ?? 0) > 0 ? "+" : ""}${Number(p.value ?? 0).toFixed(2)}%`;
        },
      },
      xAxis: {
        type: "category",
        data: times,
        axisLine: { lineStyle: { color: "#222d3d" } },
        axisLabel: { color: "#64748b", fontSize: 10, interval: "auto" },
      },
      yAxis: {
        type: "value",
        scale: true,
        splitNumber: 3,
        splitLine: { lineStyle: { color: "rgba(31, 42, 56, 0.5)" } },
        axisLabel: {
          color: "#64748b",
          fontSize: 10,
          formatter: (v: number) => `${v > 0 ? "+" : ""}${v.toFixed(1)}%`,
        },
      },
      series: [
        {
          type: "line",
          data: vals,
          smooth: 0.2,
          showSymbol: false,
          lineStyle: { color: lineColor, width: 2 },
          areaStyle: { color: `${lineColor}1f` },
          markLine: {
            symbol: "none",
            silent: true,
            label: {
              formatter: "9:20 不可撤单",
              position: "insideEndTop",
              color: "#fbbf24",
              fontSize: 9,
              backgroundColor: "rgba(15,23,42,0.85)",
              padding: [2, 4],
            },
            lineStyle: { color: "#f59e0b", type: "dashed", width: 1.5 },
            data: [{ xAxis: splitLabel }],
          },
        },
      ],
    };
  }, [stock.ticks, lineColor]);

  return (
    <div
      onClick={onSelect}
      className="panel p-3 hover:border-sky-500/50 transition cursor-pointer flex flex-col gap-2"
    >
      <div className="flex items-start justify-between gap-2">
        <div>
          <div className="flex items-center gap-1.5">
            <span className="text-sm font-semibold text-slate-100">{stock.name}</span>
            <span className="font-mono text-xs text-sky-400">{stock.symbol}</span>
          </div>
          <div className="text-[11px] text-terminal-muted mt-0.5 tabular-nums">
            竞价额 {formatAmountCN(stock.auction_amount)}
            {stock.auction_amt_ratio !== null && ` · 占昨额 ${stock.auction_amt_ratio.toFixed(2)}%`}
          </div>
        </div>
        <div className="text-right tabular-nums">
          <div className={`font-mono text-base font-bold ${changeTextClass(stock.gap_pct, colorScheme)}`}>
            {formatPct(stock.gap_pct)}
          </div>
          <div className="text-[10px] font-mono text-terminal-muted">
            开 {stock.open_price?.toFixed(2) ?? "-"}
          </div>
        </div>
      </div>

      {/* Anomaly tags */}
      <div className="flex flex-wrap items-center gap-1.5">
        {stock.pre_drop_flag && (
          <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[10px] font-medium bg-amber-500/20 text-amber-300 border border-amber-500/40">
            <AlertTriangle className="w-3 h-3" />
            9:20 撤单诱多
          </span>
        )}
        {stock.late_surge_flag && (
          <span className={`inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[10px] font-medium border ${palette.upBg} ${palette.upText} ${palette.upBorder}`}>
            <Zap className="w-3 h-3" />
            9:23后抢筹
          </span>
        )}
        {stock.auction_tag && !stock.pre_drop_flag && !stock.late_surge_flag && (
          <span className="px-1.5 py-0.5 rounded text-[10px] bg-terminal-bg border border-terminal-border text-slate-300">
            {stock.auction_tag}
          </span>
        )}
      </div>

      {/* 9:15-9:25 ECharts Sparkline with 9:20 split line */}
      <div className="bg-terminal-bg border border-[#18212d] rounded p-1">
        <EChartBox option={option} height={135} />
      </div>
    </div>
  );
}

export function AuctionRadar({
  data,
  loading,
  colorScheme,
  onRefresh,
  onSelectStock,
}: AuctionRadarProps) {
  const palette = getMarketPalette(colorScheme);
  const summary = data?.market_summary;

  const regimeClass = useMemo(() => {
    switch (summary?.market_auction_label) {
      case "超预期一致":
        return `${palette.upBg} ${palette.upText} ${palette.upBorder}`;
      case "核按钮恐慌":
        return `${palette.downBg} ${palette.downText} ${palette.downBorder}`;
      case "良性分歧":
        return "bg-sky-500/15 text-sky-300 border-sky-500/40";
      default:
        return "bg-amber-500/15 text-amber-300 border-amber-500/40";
    }
  }, [summary?.market_auction_label, palette]);

  return (
    <div className="space-y-4">
      {/* Top Market Auction Mood Strip */}
      <section className="panel p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <Radar className="w-5 h-5 text-sky-400" />
            <div>
              <h2 className="text-sm font-bold text-slate-100">
                集合竞价雷达（9:15–9:25 早盘博弈 · 14:57–15:00 尾盘异动）
              </h2>
              <p className="text-xs text-terminal-muted">
                交易日 {data?.trade_date || "--"} · 盘前分时每日落库留档，盘口采集严控核心池 ≤ 20 只
              </p>
            </div>
          </div>
          <div className="flex items-center gap-2">
            {summary && (
              <span className={`px-3 py-1 rounded text-xs font-bold border ${regimeClass}`}>
                全市场竞价定性：{summary.market_auction_label}
              </span>
            )}
            <button
              id="auction-refresh-btn"
              type="button"
              disabled={loading}
              onClick={onRefresh}
              className="px-3 py-1.5 rounded bg-sky-600 hover:bg-sky-500 disabled:opacity-50 text-white text-xs font-medium inline-flex items-center gap-1.5"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} />
              刷新竞价快照
            </button>
          </div>
        </div>

        {/* High/Low Open Temperature Bar + Key Counters */}
        {summary && (
          <div className="grid grid-cols-1 md:grid-cols-12 gap-3 pt-1">
            <div className="md:col-span-5 bg-terminal-bg border border-terminal-border rounded-md p-3 space-y-2">
              <div className="flex justify-between text-xs tabular-nums">
                <span className={palette.upText}>高开占比 {summary.high_open_ratio.toFixed(1)}%</span>
                <span className="text-slate-400">平开 {summary.flat_open_ratio.toFixed(1)}%</span>
                <span className={palette.downText}>低开占比 {summary.low_open_ratio.toFixed(1)}%</span>
              </div>
              <div className="h-3 rounded-full overflow-hidden flex bg-slate-800">
                <div
                  style={{ width: `${summary.high_open_ratio}%`, backgroundColor: palette.upHex }}
                />
                <div
                  style={{ width: `${summary.flat_open_ratio}%`, backgroundColor: "#64748b" }}
                />
                <div
                  style={{ width: `${summary.low_open_ratio}%`, backgroundColor: palette.downHex }}
                />
              </div>
              <div className="flex justify-between text-[11px] text-terminal-muted tabular-nums">
                <span>昨日涨停今日竞价溢价：<strong className={`font-mono ${changeTextClass(summary.prev_limit_up_avg_gap, colorScheme)}`}>{formatPct(summary.prev_limit_up_avg_gap)}</strong></span>
                <span>竞价涨停 <strong className={palette.upText}>{summary.auction_limit_up_count}</strong> / 跌停 <strong className={palette.downText}>{summary.auction_limit_down_count}</strong></span>
              </div>
            </div>

            {/* 9:26 AI Morning Auction Briefing */}
            <div className="md:col-span-7 bg-terminal-bg border border-terminal-border rounded-md p-3 space-y-2">
              <div className="flex items-center justify-between">
                <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-sky-300">
                  <Sparkles className="w-3.5 h-3.5" />
                  9:26 早盘竞价 AI 快评简报
                </span>
                <span className="text-[10px] font-mono text-terminal-muted">
                  {summary.ai_briefing_json?.mode === "llm" ? "LLM 推理" : "量化规则生成"}
                </span>
              </div>
              <p className="text-xs text-slate-200 leading-relaxed">{summary.ai_briefing_text}</p>
              {summary.ai_briefing_json?.action_guidance && (
                <p className="text-[11px] text-amber-300/90 bg-amber-500/10 border border-amber-500/25 rounded px-2.5 py-1.5">
                  开盘纪律：{summary.ai_briefing_json.action_guidance}
                </p>
              )}
              {(summary.ai_briefing_json?.risk_alerts || []).length > 0 && (
                <div className="text-[11px] text-rose-300 space-y-0.5">
                  {summary.ai_briefing_json.risk_alerts!.map((al, i) => (
                    <div key={i}>⚠ {al}</div>
                  ))}
                </div>
              )}
            </div>
          </div>
        )}
      </section>

      {/* Core Pool 9:15-9:25 Sparklines Grid */}
      <section className="space-y-2.5">
        <div className="flex items-center justify-between">
          <h3 className="text-xs font-semibold text-slate-200 inline-flex items-center gap-1.5">
            <Flame className="w-3.5 h-3.5 text-amber-400" />
            自选核心股 9:15–9:25 竞价匹配价轨迹（虚线标识 9:20 不可撤单分界线）
          </h3>
          <span className="text-[11px] text-terminal-muted">点击卡片跳转主看板查看 K 线与 AI 推演</span>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3">
          {(data?.core_stocks || []).map((st) => (
            <AuctionSparklineCard
              key={st.symbol}
              stock={st}
              colorScheme={colorScheme}
              onSelect={() => onSelectStock(st.symbol)}
            />
          ))}
        </div>
      </section>

      {/* 15:00 Closing Auction Anomaly Leaderboard */}
      <section className="panel overflow-hidden">
        <div className="panel-header px-3.5 py-2.5 flex items-center justify-between">
          <h3 className="text-xs font-semibold text-slate-100">
            14:57–15:00 尾盘集合竞价异动榜（偷袭 / 砸盘 / 封炸板检测）
          </h3>
          <span className="text-[11px] text-terminal-muted">按尾盘偏离度绝对值排序</span>
        </div>
        <div className="overflow-x-auto" role="region" aria-label="尾盘集合竞价异动表" tabIndex={0}>
          <table className="w-full text-xs text-left min-w-[640px]">
            <thead className="bg-terminal-bg text-terminal-muted border-b border-terminal-border">
              <tr>
                <th scope="col" className="px-3.5 py-2 font-medium">标的</th>
                <th scope="col" className="px-3.5 py-2 font-medium text-right">14:57 末价</th>
                <th scope="col" className="px-3.5 py-2 font-medium text-right">15:00 收盘价</th>
                <th scope="col" className="px-3.5 py-2 font-medium text-right">尾盘偏离度</th>
                <th scope="col" className="px-3.5 py-2 font-medium">异动定性</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#18212d] tabular-nums">
              {(data?.closing_anomalies || []).map((row) => (
                <tr
                  key={row.symbol}
                  onClick={() => onSelectStock(row.symbol)}
                  className="hover:bg-terminal-hover/50 cursor-pointer"
                >
                  <td className="px-3.5 py-2">
                    <span className="font-medium text-slate-100 mr-2">{row.name}</span>
                    <span className="font-mono text-sky-400">{row.symbol}</span>
                  </td>
                  <td className="px-3.5 py-2 text-right font-mono text-slate-300">
                    {row.price_1457?.toFixed(2) ?? "—"}
                  </td>
                  <td className="px-3.5 py-2 text-right font-mono text-slate-100 font-medium">
                    {row.close_price_1500?.toFixed(2) ?? "—"}
                  </td>
                  <td className={`px-3.5 py-2 text-right font-mono font-semibold ${changeTextClass(row.closing_auction_dev, colorScheme)}`}>
                    {formatPct(row.closing_auction_dev)}
                  </td>
                  <td className="px-3.5 py-2">
                    <span className="px-2 py-0.5 rounded bg-terminal-bg border border-terminal-border text-[11px] text-slate-200">
                      {row.closing_anomaly_type || "平稳收盘"}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
