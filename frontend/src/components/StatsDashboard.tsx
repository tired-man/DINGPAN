"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import type { EChartsOption } from "echarts";
import {
  AlertTriangle,
  BarChart3,
  DatabaseZap,
  Download,
  Filter,
  RefreshCw,
} from "lucide-react";
import { EChartBox } from "@/components/charts/EChartBox";
import { apiFetch, downloadBlob } from "@/lib/api";
import { changeTextClass, formatAmountCN, formatPct, getMarketPalette } from "@/lib/colors";
import type {
  ColorSchemeMode,
  SampleMetricRow,
  StatsSummaryResponse,
} from "@/lib/types";

interface StatsDashboardProps {
  colorScheme: ColorSchemeMode;
  defaultFeeRate: number;
  onSelectStock: (symbol: string) => void;
}

type BreakdownTab =
  | "by_strategy"
  | "by_sentiment_cycle"
  | "by_gap_bucket"
  | "by_turnover_bucket"
  | "by_vol_ratio_bucket";

export function StatsDashboard({
  colorScheme,
  defaultFeeRate,
  onSelectStock,
}: StatsDashboardProps) {
  const [horizon, setHorizon] = useState("t1_close");
  const [feeRatePct, setFeeRatePct] = useState(Number((defaultFeeRate * 100).toFixed(2)));
  const [excludeUntradeable, setExcludeUntradeable] = useState(true);
  const [strategyFilter, setStrategyFilter] = useState("all");
  const [breakdownDim, setBreakdownDim] = useState<BreakdownTab>("by_strategy");

  const [summary, setSummary] = useState<StatsSummaryResponse | null>(null);
  const [loadingSummary, setLoadingSummary] = useState(false);

  // Explorer state
  const [symbolFilter, setSymbolFilter] = useState("");
  const [cycleFilter, setCycleFilter] = useState("all");
  const [minGap, setMinGap] = useState("");
  const [minTurnover, setMinTurnover] = useState("");
  const [minVolRatio, setMinVolRatio] = useState("");
  const [onlyLimitUp, setOnlyLimitUp] = useState(false);
  const [onlyWithSignal, setOnlyWithSignal] = useState(false);
  const [sortBy, setSortBy] = useState("trade_date");
  const [sortDir, setSortDir] = useState<"asc" | "desc">("desc");
  const [page, setPage] = useState(1);
  const [samples, setSamples] = useState<SampleMetricRow[]>([]);
  const [totalSamples, setTotalSamples] = useState(0);
  const [backfilling, setBackfilling] = useState(false);
  const [statusMsg, setStatusMsg] = useState("");

  const palette = getMarketPalette(colorScheme);

  const loadSummary = useCallback(async () => {
    setLoadingSummary(true);
    try {
      const qs = new URLSearchParams({
        return_horizon: horizon,
        fee_rate: String(feeRatePct / 100),
        exclude_untradeable: String(excludeUntradeable),
      });
      if (strategyFilter !== "all") qs.set("strategy_profile", strategyFilter);
      const res = await apiFetch<StatsSummaryResponse>(`/api/stats/summary?${qs.toString()}`);
      setSummary(res);
    } finally {
      setLoadingSummary(false);
    }
  }, [horizon, feeRatePct, excludeUntradeable, strategyFilter]);

  const buildQueryPayload = useCallback(
    (targetPage: number) => ({
      symbol: symbolFilter.trim() || null,
      strategy_profile: strategyFilter !== "all" ? strategyFilter : null,
      sentiment_cycle: cycleFilter !== "all" ? cycleFilter : null,
      min_gap_pct: minGap !== "" ? Number(minGap) : null,
      min_turnover: minTurnover !== "" ? Number(minTurnover) : null,
      min_vol_ratio: minVolRatio !== "" ? Number(minVolRatio) : null,
      only_limit_up: onlyLimitUp,
      exclude_untradeable: excludeUntradeable,
      only_with_signal: onlyWithSignal,
      sort_by: sortBy,
      sort_dir: sortDir,
      page: targetPage,
      page_size: 20,
    }),
    [
      symbolFilter,
      strategyFilter,
      cycleFilter,
      minGap,
      minTurnover,
      minVolRatio,
      onlyLimitUp,
      excludeUntradeable,
      onlyWithSignal,
      sortBy,
      sortDir,
    ]
  );

  const loadSamples = useCallback(
    async (targetPage = page) => {
      const res = await apiFetch<{
        total: number;
        items: SampleMetricRow[];
      }>("/api/stats/query", {
        method: "POST",
        body: JSON.stringify(buildQueryPayload(targetPage)),
      });
      setSamples(res.items || []);
      setTotalSamples(res.total || 0);
    },
    [buildQueryPayload, page]
  );

  useEffect(() => {
    loadSummary();
  }, [loadSummary]);

  useEffect(() => {
    loadSamples(page);
  }, [loadSamples, page]);

  async function handleBackfill() {
    setBackfilling(true);
    setStatusMsg("");
    try {
      const res = await apiFetch<{
        bars_upserted: number;
        signals_created: number;
        metrics_updated: number;
        signals_updated: number;
      }>("/api/stats/backfill", {
        method: "POST",
        body: JSON.stringify({ days: 55, generate_rule_signals: true }),
      });
      setStatusMsg(
        `历史回补完成：归档日度事实 ${res.bars_upserted} 条，前瞻收益结算 ${res.metrics_updated} 条，规则信号 ${res.signals_created} 条。`
      );
      await Promise.all([loadSummary(), loadSamples(1)]);
      setPage(1);
    } finally {
      setBackfilling(false);
    }
  }

  function handleSort(col: string) {
    if (sortBy === col) {
      setSortDir((d) => (d === "desc" ? "asc" : "desc"));
    } else {
      setSortBy(col);
      setSortDir("desc");
    }
    setPage(1);
  }

  const kpi = summary?.kpi;

  // Win-rate circular progress gauge
  const winRateRingOption: EChartsOption = useMemo(() => {
    const val = kpi?.net_win_rate ?? 0;
    return {
      backgroundColor: "transparent",
      series: [
        {
          type: "gauge",
          startAngle: 90,
          endAngle: -270,
          radius: "92%",
          pointer: { show: false },
          progress: {
            show: true,
            overlap: false,
            roundCap: true,
            itemStyle: { color: val >= 50 ? palette.upHex : "#f59e0b" },
          },
          axisLine: { lineStyle: { width: 8, color: [[1, "#1e293b"]] } },
          splitLine: { show: false },
          axisTick: { show: false },
          axisLabel: { show: false },
          data: [{ value: val }],
          detail: {
            valueAnimation: true,
            offsetCenter: [0, "4%"],
            fontSize: 16,
            fontWeight: "bold",
            fontFamily: "JetBrains Mono, monospace",
            color: "#e6edf5",
            formatter: "{value}%",
          },
        },
      ],
    };
  }, [kpi?.net_win_rate, palette.upHex]);

  // Equal-weight equity & drawdown dual chart
  const equityOption: EChartsOption = useMemo(() => {
    const pts = kpi?.equity_curve || [];
    return {
      backgroundColor: "transparent",
      tooltip: {
        trigger: "axis",
        backgroundColor: "#111822",
        borderColor: "#243244",
        textStyle: { color: "#e6edf5", fontSize: 11 },
      },
      legend: {
        data: ["等权累计收益(%)", "回撤(%)"],
        top: 4,
        textStyle: { color: "#94a3b8", fontSize: 11 },
      },
      grid: { left: 48, right: 48, top: 34, bottom: 26 },
      xAxis: {
        type: "category",
        data: pts.map((p) => p.trade_date),
        axisLine: { lineStyle: { color: "#222d3d" } },
        axisLabel: { color: "#64748b", fontSize: 10 },
      },
      yAxis: [
        {
          type: "value",
          name: "收益%",
          nameTextStyle: { color: "#64748b", fontSize: 10 },
          splitLine: { lineStyle: { color: "rgba(31, 42, 56, 0.5)" } },
          axisLabel: { color: "#94a3b8", fontSize: 10, formatter: "{value}%" },
        },
        {
          type: "value",
          name: "回撤%",
          nameTextStyle: { color: "#64748b", fontSize: 10 },
          splitLine: { show: false },
          axisLabel: { color: "#94a3b8", fontSize: 10, formatter: "{value}%" },
        },
      ],
      series: [
        {
          name: "等权累计收益(%)",
          type: "line",
          smooth: 0.25,
          showSymbol: false,
          data: pts.map((p) => p.cum_return_pct),
          lineStyle: { color: "#38bdf8", width: 2 },
          areaStyle: { color: "rgba(56, 189, 248, 0.14)" },
        },
        {
          name: "回撤(%)",
          type: "line",
          yAxisIndex: 1,
          showSymbol: false,
          data: pts.map((p) => p.drawdown_pct),
          lineStyle: { color: "#f59e0b", width: 1.5, type: "dashed" },
          areaStyle: { color: "rgba(245, 158, 11, 0.12)" },
        },
      ],
    };
  }, [kpi?.equity_curve]);

  // Multi-dimensional breakdown bar chart
  const breakdownOption: EChartsOption = useMemo(() => {
    const rows = summary?.breakdowns[breakdownDim] || [];
    return {
      backgroundColor: "transparent",
      tooltip: {
        trigger: "axis",
        axisPointer: { type: "shadow" },
        backgroundColor: "#111822",
        borderColor: "#243244",
        textStyle: { color: "#e6edf5", fontSize: 11 },
      },
      legend: {
        data: ["净胜率(%)", "期望收益(%)"],
        top: 4,
        textStyle: { color: "#94a3b8", fontSize: 11 },
      },
      grid: { left: 44, right: 44, top: 34, bottom: 38 },
      xAxis: {
        type: "category",
        data: rows.map((r) => `${r.bucket}\n(n=${r.sample_count})`),
        axisLine: { lineStyle: { color: "#222d3d" } },
        axisLabel: { color: "#94a3b8", fontSize: 10, interval: 0 },
      },
      yAxis: [
        {
          type: "value",
          max: 100,
          splitLine: { lineStyle: { color: "rgba(31, 42, 56, 0.5)" } },
          axisLabel: { color: "#94a3b8", fontSize: 10, formatter: "{value}%" },
        },
        {
          type: "value",
          splitLine: { show: false },
          axisLabel: { color: "#94a3b8", fontSize: 10, formatter: "{value}%" },
        },
      ],
      series: [
        {
          name: "净胜率(%)",
          type: "bar",
          barMaxWidth: 28,
          data: rows.map((r) => r.net_win_rate),
          itemStyle: { color: "#38bdf8", borderRadius: [3, 3, 0, 0] },
        },
        {
          name: "期望收益(%)",
          type: "line",
          yAxisIndex: 1,
          data: rows.map((r) => r.expectancy_pct),
          lineStyle: { color: palette.upHex, width: 2 },
          itemStyle: { color: palette.upHex },
        },
      ],
    };
  }, [summary, breakdownDim, palette.upHex]);

  const totalPages = Math.max(1, Math.ceil(totalSamples / 20));

  return (
    <div className="space-y-4">
      {/* Control Toolbar */}
      <section className="panel p-3.5 flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-3 text-xs">
          <div className="flex items-center gap-1.5 font-semibold text-slate-100">
            <BarChart3 className="w-4 h-4 text-sky-400" />
            策略胜率归因与历史复盘
          </div>

          <div className="flex items-center gap-1.5">
            <label htmlFor="stats-horizon" className="text-terminal-muted">结算口径:</label>
            <select
              id="stats-horizon"
              value={horizon}
              onChange={(e) => setHorizon(e.target.value)}
              className="bg-terminal-bg border border-terminal-border rounded px-2 py-1 text-xs text-slate-100"
            >
              <option value="t1_open">T+1 开盘溢价</option>
              <option value="t1_close">T+1 收盘收益</option>
              <option value="t1_intraday">T+1 日内收益(收/开)</option>
              <option value="t3_close">T+3 收盘收益</option>
              <option value="t5_close">T+5 收盘收益</option>
            </select>
          </div>

          <div className="flex items-center gap-1.5">
            <label htmlFor="stats-strategy" className="text-terminal-muted">策略:</label>
            <select
              id="stats-strategy"
              value={strategyFilter}
              onChange={(e) => setStrategyFilter(e.target.value)}
              className="bg-terminal-bg border border-terminal-border rounded px-2 py-1 text-xs text-slate-100"
            >
              <option value="all">全部策略</option>
              <option value="short_term">短线情绪/题材</option>
              <option value="swing_trend">中线波段/趋势</option>
              <option value="event_driven">事件驱动/潜伏</option>
              <option value="custom">自定义权重</option>
            </select>
          </div>

          <div className="flex items-center gap-1.5">
            <label htmlFor="stats-fee" className="text-terminal-muted">双边摩擦(%):</label>
            <input
              id="stats-fee"
              type="number"
              step={0.02}
              min={0}
              max={2}
              value={feeRatePct}
              onChange={(e) => setFeeRatePct(Math.max(0, Number(e.target.value)))}
              className="bg-terminal-bg border border-terminal-border rounded px-2 py-1 text-xs font-mono text-slate-100 w-16"
            />
          </div>

          <label className="inline-flex items-center gap-1.5 text-slate-200 cursor-pointer">
            <input
              id="stats-exclude-untradeable"
              type="checkbox"
              checked={excludeUntradeable}
              onChange={(e) => setExcludeUntradeable(e.target.checked)}
            />
            <span>剔除一字板不可买样本</span>
          </label>
        </div>

        <div className="flex items-center gap-2">
          <button
            id="stats-backfill-btn"
            type="button"
            disabled={backfilling}
            onClick={handleBackfill}
            className="px-3 py-1.5 rounded bg-sky-600 hover:bg-sky-500 disabled:opacity-50 text-white text-xs font-medium inline-flex items-center gap-1.5"
          >
            <DatabaseZap className="w-3.5 h-3.5" />
            {backfilling ? "回补结算中..." : "历史数据回补与归因扫描"}
          </button>
          <button
            type="button"
            onClick={() => {
              loadSummary();
              loadSamples(page);
            }}
            disabled={loadingSummary}
            className="p-1.5 rounded bg-terminal-bg hover:bg-terminal-hover border border-terminal-border text-slate-300"
            title="刷新统计"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loadingSummary ? "animate-spin" : ""}`} />
          </button>
        </div>
      </section>

      {statusMsg && (
        <div className="text-xs text-sky-300 bg-sky-500/10 border border-sky-500/30 rounded px-3.5 py-2">
          {statusMsg}
        </div>
      )}

      {/* Top KPI Cards Bar */}
      <section className="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-6 gap-3 tabular-nums">
        {/* Net Win Rate with Ring Gauge */}
        <div className="panel p-3 flex items-center gap-2">
          <div className="w-20 h-20 shrink-0">
            <EChartBox option={winRateRingOption} height={80} />
          </div>
          <div className="min-w-0">
            <div className="text-[11px] text-terminal-muted">净胜率 (扣费后)</div>
            <div className="font-mono text-sm font-bold text-slate-100 mt-0.5">
              {kpi ? `${kpi.net_win_rate.toFixed(1)}%` : "--"}
            </div>
            <div className="text-[10px] text-slate-400">
              毛胜率 {kpi ? `${kpi.gross_win_rate.toFixed(1)}%` : "--"}
            </div>
          </div>
        </div>

        {/* Profit/Loss Ratio */}
        <div className="panel p-3 flex flex-col justify-between">
          <div className="text-[11px] text-terminal-muted">盈亏比 (P/L Ratio)</div>
          <div className="font-mono text-xl font-bold text-slate-100">
            {kpi?.profit_loss_ratio !== null && kpi?.profit_loss_ratio !== undefined
              ? kpi.profit_loss_ratio.toFixed(2)
              : "—"}
          </div>
          <div className="text-[10px] text-slate-400">
            均盈 <span className={palette.upText}>{formatPct(kpi?.avg_win_pct)}</span> · 均亏{" "}
            <span className={palette.downText}>{formatPct(kpi?.avg_loss_pct)}</span>
          </div>
        </div>

        {/* Expectancy */}
        <div className="panel p-3 flex flex-col justify-between">
          <div className="text-[11px] text-terminal-muted">单笔期望收益</div>
          <div className={`font-mono text-xl font-bold ${changeTextClass(kpi?.expectancy_pct, colorScheme)}`}>
            {formatPct(kpi?.expectancy_pct)}
          </div>
          <div className="text-[10px] text-slate-400">
            等权累计 {formatPct(kpi?.total_return_pct)}
          </div>
        </div>

        {/* Profit Factor */}
        <div className="panel p-3 flex flex-col justify-between">
          <div className="text-[11px] text-terminal-muted">Profit Factor</div>
          <div className="font-mono text-xl font-bold text-sky-300">
            {kpi?.profit_factor !== null && kpi?.profit_factor !== undefined
              ? kpi.profit_factor.toFixed(2)
              : "—"}
          </div>
          <div className="text-[10px] text-slate-400">总盈利 / |总亏损|</div>
        </div>

        {/* Max Drawdown & Streak */}
        <div className="panel p-3 flex flex-col justify-between">
          <div className="text-[11px] text-terminal-muted">最大回撤 / 最大连亏</div>
          <div className={`font-mono text-xl font-bold ${palette.downText}`}>
            -{kpi ? kpi.max_drawdown_pct.toFixed(2) : "0.00"}%
          </div>
          <div className="text-[10px] text-slate-400">
            最大连亏 <strong className="text-slate-200">{kpi?.max_losing_streak ?? 0}</strong> 笔
          </div>
        </div>

        {/* Sample Count with <30 Amber Warning */}
        <div
          className={`panel p-3 flex flex-col justify-between ${
            kpi?.low_sample_warning ? "border-amber-500/50 bg-amber-500/5" : ""
          }`}
        >
          <div className="flex items-center justify-between text-[11px]">
            <span className="text-terminal-muted">有效结算样本</span>
            {kpi?.low_sample_warning && (
              <span className="inline-flex items-center gap-0.5 text-[10px] text-amber-300 font-medium">
                <AlertTriangle className="w-3 h-3" />
                &lt;30 样本不足
              </span>
            )}
          </div>
          <div className="font-mono text-xl font-bold text-slate-100">
            {kpi?.sample_count ?? 0}
          </div>
          <div className="text-[10px] text-slate-400">
            待结算 {kpi?.pending_count ?? 0} · 剔除一字板 {kpi?.excluded_untradeable_count ?? 0}
          </div>
        </div>
      </section>

      {/* Middle Charts Row: Equity/Drawdown Curve + Multi-Dim Breakdown Bar */}
      <section className="grid grid-cols-1 lg:grid-cols-12 gap-3">
        <div className="lg:col-span-6 panel p-3">
          <div className="text-xs font-semibold text-slate-200 mb-1">
            等权模拟累计收益曲线 & 动态回撤曲线
          </div>
          {(kpi?.equity_curve?.length || 0) === 0 ? (
            <div className="h-[240px] flex items-center justify-center text-xs text-terminal-muted">
              暂无已结算策略信号样本，可点击右上角「历史数据回补与归因扫描」快速生成验证。
            </div>
          ) : (
            <EChartBox option={equityOption} height={240} />
          )}
        </div>

        <div className="lg:col-span-6 panel p-3">
          <div className="flex flex-wrap items-center justify-between gap-2 mb-1">
            <span className="text-xs font-semibold text-slate-200">多维度胜率与期望收益归因对比</span>
            <div className="flex items-center gap-1 text-[11px]">
              {(
                [
                  ["by_strategy", "按策略"],
                  ["by_sentiment_cycle", "按情绪"],
                  ["by_gap_bucket", "按竞价"],
                  ["by_turnover_bucket", "按换手"],
                  ["by_vol_ratio_bucket", "按量比"],
                ] as const
              ).map(([dim, label]) => (
                <button
                  key={dim}
                  type="button"
                  onClick={() => setBreakdownDim(dim)}
                  className={`px-2 py-0.5 rounded ${
                    breakdownDim === dim
                      ? "bg-sky-500/20 text-sky-300 border border-sky-500/40"
                      : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>
          {(summary?.breakdowns[breakdownDim]?.length || 0) === 0 ? (
            <div className="h-[240px] flex items-center justify-center text-xs text-terminal-muted">
              暂无该维度分组样本
            </div>
          ) : (
            <EChartBox option={breakdownOption} height={240} />
          )}
        </div>
      </section>

      {/* Bottom Detail Explorer: Multi-Condition Filters + Accessible Sortable Table + BOM CSV Export */}
      <section className="panel overflow-hidden">
        <div className="panel-header px-3.5 py-2.5 flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-100">
            <Filter className="w-3.5 h-3.5 text-sky-400" />
            日度事实宽表与多维样本探索（共 {totalSamples} 条）
          </div>
          <button
            id="export-stats-csv-btn"
            type="button"
            onClick={() =>
              downloadBlob("/api/stats/export/csv", "dingpan_daily_metrics.csv", {
                method: "POST",
                body: JSON.stringify(buildQueryPayload(1)),
              })
            }
            className="px-3 py-1 rounded bg-emerald-600/20 hover:bg-emerald-600/30 border border-emerald-500/40 text-emerald-300 text-xs font-medium inline-flex items-center gap-1.5"
          >
            <Download className="w-3.5 h-3.5" />
            一键导出 CSV (UTF-8 BOM)
          </button>
        </div>

        {/* Multi-condition Filter Bar */}
        <div className="px-3.5 py-2.5 border-b border-terminal-border bg-[#0c1118] flex flex-wrap items-center gap-2.5 text-xs">
          <input
            type="text"
            value={symbolFilter}
            onChange={(e) => {
              setSymbolFilter(e.target.value);
              setPage(1);
            }}
            placeholder="股票代码 (如 300750)"
            className="bg-terminal-bg border border-terminal-border rounded px-2 py-1 text-xs font-mono text-slate-100 w-36"
          />
          <select
            aria-label="按情绪周期筛选"
            value={cycleFilter}
            onChange={(e) => {
              setCycleFilter(e.target.value);
              setPage(1);
            }}
            className="bg-terminal-bg border border-terminal-border rounded px-2 py-1 text-xs text-slate-100"
          >
            <option value="all">全部情绪周期</option>
            <option value="冰点">冰点</option>
            <option value="修复">修复</option>
            <option value="主升">主升</option>
            <option value="分歧">分歧</option>
            <option value="退潮">退潮</option>
          </select>
          <input
            type="number"
            step="0.5"
            value={minGap}
            onChange={(e) => {
              setMinGap(e.target.value);
              setPage(1);
            }}
            placeholder="最小竞价涨幅%"
            className="bg-terminal-bg border border-terminal-border rounded px-2 py-1 text-xs font-mono text-slate-100 w-32"
          />
          <input
            type="number"
            step="1"
            value={minTurnover}
            onChange={(e) => {
              setMinTurnover(e.target.value);
              setPage(1);
            }}
            placeholder="最小换手%"
            className="bg-terminal-bg border border-terminal-border rounded px-2 py-1 text-xs font-mono text-slate-100 w-24"
          />
          <input
            type="number"
            step="0.2"
            value={minVolRatio}
            onChange={(e) => {
              setMinVolRatio(e.target.value);
              setPage(1);
            }}
            placeholder="最小量比"
            className="bg-terminal-bg border border-terminal-border rounded px-2 py-1 text-xs font-mono text-slate-100 w-24"
          />
          <label className="inline-flex items-center gap-1 text-slate-300 cursor-pointer">
            <input
              type="checkbox"
              checked={onlyLimitUp}
              onChange={(e) => {
                setOnlyLimitUp(e.target.checked);
                setPage(1);
              }}
            />
            <span>仅涨停</span>
          </label>
          <label className="inline-flex items-center gap-1 text-slate-300 cursor-pointer">
            <input
              type="checkbox"
              checked={onlyWithSignal}
              onChange={(e) => {
                setOnlyWithSignal(e.target.checked);
                setPage(1);
              }}
            />
            <span>仅有信号</span>
          </label>
        </div>

        {/* Accessible Sortable Table */}
        <div
          className="overflow-x-auto"
          role="region"
          aria-labelledby="metrics-table-caption"
          tabIndex={0}
        >
          <table className="w-full text-[11px] text-left min-w-[1160px]">
            <caption id="metrics-table-caption" className="sr-only">
              历史日度事实与前瞻收益明细表
            </caption>
            <thead className="bg-terminal-bg text-terminal-muted border-b border-terminal-border">
              <tr>
                {(
                  [
                    ["trade_date", "交易日期", true],
                    ["symbol", "股票", true],
                    ["pct_chg", "当日涨幅", true],
                    ["gap_pct", "竞价涨幅", true],
                    ["auction_amt_ratio", "竞价占昨额", true],
                    ["amount", "成交额", true],
                    ["turnover_rate", "换手%", true],
                    ["vol_ratio", "量比", true],
                    ["sentiment_cycle", "情绪/评分", false],
                    ["ret_t1_open", "次日开盘", true],
                    ["ret_t1_close", "次日收盘", true],
                    ["ret_t1_intraday", "次日日内", false],
                    ["ret_t3_close", "3日收益", true],
                    ["ret_t5_close", "5日收益", true],
                    ["max_3d", "3日冲高/回撤", false],
                  ] as const
                ).map(([colKey, label, sortable]) => {
                  const isSorted = sortable && sortBy === colKey;
                  const ariaSort = isSorted
                    ? sortDir === "asc"
                      ? "ascending"
                      : "descending"
                    : undefined;
                  return (
                    <th
                      key={colKey}
                      scope="col"
                      aria-sort={ariaSort}
                      className={`font-medium whitespace-nowrap ${sortable ? "p-0" : "px-2.5 py-2"}`}
                    >
                      {sortable ? (
                        <button
                          type="button"
                          aria-description="Sortable"
                          onClick={() => handleSort(colKey)}
                          className="w-full h-full px-2.5 py-2 text-left hover:text-slate-100 focus-visible:outline focus-visible:outline-sky-400"
                        >
                          {label}
                          <span className="sort-indicator" aria-hidden="true" />
                        </button>
                      ) : (
                        label
                      )}
                    </th>
                  );
                })}
              </tr>
            </thead>
            <tbody className="divide-y divide-[#18212d] tabular-nums">
              {samples.length === 0 ? (
                <tr>
                  <td colSpan={15} className="px-4 py-8 text-center text-xs text-terminal-muted">
                    暂无历史样本数据，请点击上方「历史数据回补与归因扫描」拉取并自动结算。
                  </td>
                </tr>
              ) : (
                samples.map((r) => (
                  <tr
                    key={`${r.trade_date}-${r.symbol}`}
                    onClick={() => onSelectStock(r.symbol)}
                    className="hover:bg-terminal-hover/50 cursor-pointer"
                  >
                    <td className="px-2.5 py-2 font-mono text-slate-300">{r.trade_date}</td>
                    <td className="px-2.5 py-2 whitespace-nowrap">
                      <span className="text-slate-100 font-medium mr-1">{r.name}</span>
                      <span className="font-mono text-sky-400">{r.symbol}</span>
                    </td>
                    <td className={`px-2.5 py-2 font-mono font-medium ${changeTextClass(r.pct_chg, colorScheme)}`}>
                      {formatPct(r.pct_chg)}
                    </td>
                    <td className={`px-2.5 py-2 font-mono ${changeTextClass(r.gap_pct, colorScheme)}`}>
                      {formatPct(r.gap_pct)}
                    </td>
                    <td className="px-2.5 py-2 font-mono text-slate-300">
                      {r.auction_amt_ratio !== null ? `${r.auction_amt_ratio.toFixed(2)}%` : "—"}
                    </td>
                    <td className="px-2.5 py-2 font-mono text-slate-300">{formatAmountCN(r.amount)}</td>
                    <td className="px-2.5 py-2 font-mono text-slate-300">{r.turnover_rate.toFixed(2)}%</td>
                    <td className="px-2.5 py-2 font-mono text-slate-300">{r.vol_ratio.toFixed(2)}</td>
                    <td className="px-2.5 py-2 text-slate-300 whitespace-nowrap">
                      {r.sentiment_cycle || "—"}
                      {r.overall_score !== null && (
                        <span className="ml-1 font-mono text-sky-300">{r.overall_score.toFixed(0)}分</span>
                      )}
                    </td>
                    <td className={`px-2.5 py-2 font-mono ${changeTextClass(r.ret_t1_open, colorScheme)}`}>
                      {formatPct(r.ret_t1_open)}
                    </td>
                    <td className={`px-2.5 py-2 font-mono font-semibold ${changeTextClass(r.ret_t1_close, colorScheme)}`}>
                      {formatPct(r.ret_t1_close)}
                    </td>
                    <td className={`px-2.5 py-2 font-mono ${changeTextClass(r.ret_t1_intraday, colorScheme)}`}>
                      {formatPct(r.ret_t1_intraday)}
                    </td>
                    <td className={`px-2.5 py-2 font-mono ${changeTextClass(r.ret_t3_close, colorScheme)}`}>
                      {formatPct(r.ret_t3_close)}
                    </td>
                    <td className={`px-2.5 py-2 font-mono ${changeTextClass(r.ret_t5_close, colorScheme)}`}>
                      {formatPct(r.ret_t5_close)}
                    </td>
                    <td className="px-2.5 py-2 font-mono whitespace-nowrap">
                      <span className={palette.upText}>{formatPct(r.max_gain_3d, 1)}</span>
                      <span className="text-slate-500 mx-1">/</span>
                      <span className={palette.downText}>{formatPct(r.max_dd_3d, 1)}</span>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>

        {/* Pagination */}
        <div className="px-3.5 py-2 border-t border-terminal-border flex items-center justify-between text-xs text-slate-400">
          <span>
            第 {page} / {totalPages} 页（共 {totalSamples} 条记录）
          </span>
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              disabled={page <= 1}
              onClick={() => setPage((p) => Math.max(1, p - 1))}
              className="px-2.5 py-1 rounded bg-terminal-bg border border-terminal-border disabled:opacity-40 hover:bg-terminal-hover text-slate-200"
            >
              上一页
            </button>
            <button
              type="button"
              disabled={page >= totalPages}
              onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
              className="px-2.5 py-1 rounded bg-terminal-bg border border-terminal-border disabled:opacity-40 hover:bg-terminal-hover text-slate-200"
            >
              下一页
            </button>
          </div>
        </div>
      </section>
    </div>
  );
}
