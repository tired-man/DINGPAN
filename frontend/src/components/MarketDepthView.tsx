"use client";

import { useMemo, useState } from "react";
import {
  AlertTriangle,
  Award,
  Flame,
  Layers,
  RefreshCw,
  TrendingDown,
  TrendingUp,
  Zap,
} from "lucide-react";
import { changeTextClass, formatAmountCN, formatPct } from "@/lib/colors";
import type {
  ColorSchemeMode,
  LimitUpLadderItem,
  MarketDepthResponse,
  SectorRankItem,
} from "@/lib/types";

interface MarketDepthViewProps {
  data: MarketDepthResponse | null;
  loading: boolean;
  colorScheme: ColorSchemeMode;
  onRefresh: () => void;
  onSelectStock: (symbol: string) => void;
}

export function MarketDepthView({
  data,
  loading,
  colorScheme,
  onRefresh,
  onSelectStock,
}: MarketDepthViewProps) {
  const [sectorTab, setSectorTab] = useState<"industries" | "concepts">("industries");
  const [poolTab, setPoolTab] = useState<"broken" | "limit_down">("broken");
  const [boardFilter, setBoardFilter] = useState<"all" | "multi" | "high" | "first">("all");

  const sectors: SectorRankItem[] = useMemo(() => {
    if (!data) return [];
    return sectorTab === "industries" ? data.industries || [] : data.concepts || [];
  }, [data, sectorTab]);

  // Short-term money-making effect & consecutive-board promotion stats
  const ecoStats = useMemo(() => {
    const lu = data?.limit_up_ladder || [];
    const brk = data?.broken_pool || [];
    const ld = data?.limit_down_pool || [];
    const totalAttempts = lu.length + brk.length;
    const sealSuccessRate = totalAttempts > 0 ? (lu.length / totalAttempts) * 100 : 0;

    const firstCount = lu.filter((x) => (x.consecutive_boards || 1) === 1).length;
    const secondCount = lu.filter((x) => x.consecutive_boards === 2).length;
    const thirdCount = lu.filter((x) => x.consecutive_boards === 3).length;
    const highCount = lu.filter((x) => (x.consecutive_boards || 1) >= 4).length;
    const multiBoardCount = secondCount + thirdCount + highCount;
    const multiBoardRatio = lu.length > 0 ? (multiBoardCount / lu.length) * 100 : 0;

    const topDragon = lu.length > 0 ? lu[0] : null;
    const totalSealAmount = lu.reduce((acc, x) => acc + (x.seal_amount || 0), 0);

    // Top 3 hot themes by limit-up concentration + top concept/industry boards
    const themeCounts = new Map<string, number>();
    for (const item of lu) {
      if (item.industry) {
        themeCounts.set(item.industry, (themeCounts.get(item.industry) || 0) + 1);
      }
    }
    const hotThemes = [...themeCounts.entries()]
      .sort((a, b) => b[1] - a[1])
      .slice(0, 3)
      .map(([name, cnt]) => ({ name, count: cnt }));

    return {
      sealSuccessRate,
      firstCount,
      secondCount,
      thirdCount,
      highCount,
      multiBoardCount,
      multiBoardRatio,
      topDragon,
      totalSealAmount,
      hotThemes,
      limitDownCount: ld.length,
    };
  }, [data]);

  // Group limit-up ladder by consecutive board height: 4+板, 3板, 2板, 首板
  const ladderGroups = useMemo(() => {
    const groups: { key: string; label: string; minBoards: number; maxBoards: number; items: LimitUpLadderItem[] }[] = [
      { key: "4plus", label: "高度空间板 (4板及以上)", minBoards: 4, maxBoards: 99, items: [] },
      { key: "3", label: "3连板 (成妖分水岭)", minBoards: 3, maxBoards: 3, items: [] },
      { key: "2", label: "2连板 (接力确认)", minBoards: 2, maxBoards: 2, items: [] },
      { key: "1", label: "首板 (发酵启动)", minBoards: 1, maxBoards: 1, items: [] },
    ];
    for (const item of data?.limit_up_ladder || []) {
      const b = Math.max(1, item.consecutive_boards || 1);
      if (boardFilter === "multi" && b < 2) continue;
      if (boardFilter === "high" && b < 3) continue;
      if (boardFilter === "first" && b !== 1) continue;
      const target = groups.find((g) => b >= g.minBoards && b <= g.maxBoards);
      if (target) target.items.push(item);
    }
    return groups;
  }, [data, boardFilter]);

  const maxBoardHeight = ecoStats.topDragon?.consecutive_boards || 0;

  return (
    <div className="space-y-3">
      {/* Header Bar */}
      <div className="panel px-3 py-2.5 flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-3">
          <div className="flex items-center gap-1.5">
            <Layers className="w-4 h-4 text-sky-400" />
            <h2 className="text-sm font-semibold text-slate-100">市场深度与短线打板生态</h2>
          </div>
          {data && (
            <div className="flex flex-wrap items-center gap-2 text-[11px] font-mono tabular-nums">
              <span className="px-2 py-0.5 rounded bg-terminal-bg border border-terminal-border text-slate-300">
                交易日 {data.trade_date}
              </span>
              <span className="px-2 py-0.5 rounded bg-amber-500/15 border border-amber-500/30 text-amber-300">
                空间高度 {maxBoardHeight}板
              </span>
              <span className="px-2 py-0.5 rounded bg-terminal-bg border border-terminal-border text-slate-300">
                总封单 {formatAmountCN(ecoStats.totalSealAmount)}
              </span>
              <span
                className={`px-1.5 py-0.5 rounded border text-[10px] ${
                  data.data_status === "Live"
                    ? "bg-emerald-500/15 text-emerald-300 border-emerald-500/30"
                    : data.data_status === "Cached"
                    ? "bg-sky-500/15 text-sky-300 border-sky-500/30"
                    : "bg-amber-500/15 text-amber-300 border-amber-500/30"
                }`}
              >
                {data.data_status}
              </span>
            </div>
          )}
        </div>

        <button
          id="refresh-depth-btn"
          type="button"
          onClick={onRefresh}
          disabled={loading}
          className="px-2.5 py-1 rounded text-xs font-medium bg-sky-600/20 hover:bg-sky-600/30 text-sky-300 border border-sky-500/40 inline-flex items-center gap-1.5 disabled:opacity-50"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} />
          刷新盘面深度
        </button>
      </div>

      {/* Short-Term Money-Making Effect & Promotion KPI Strip */}
      {data && (
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-2.5 tabular-nums">
          <div className="panel px-3 py-2.5">
            <div className="text-[11px] text-terminal-muted flex items-center justify-between">
              <span>打板封板成功率</span>
              <Zap className="w-3.5 h-3.5 text-amber-400" />
            </div>
            <div className="mt-1 flex items-baseline gap-2">
              <span
                className={`font-mono text-lg font-bold ${
                  ecoStats.sealSuccessRate >= 72
                    ? "text-rose-400"
                    : ecoStats.sealSuccessRate >= 58
                    ? "text-amber-300"
                    : "text-emerald-400"
                }`}
              >
                {ecoStats.sealSuccessRate.toFixed(1)}%
              </span>
              <span className="text-[11px] text-terminal-muted font-mono">
                成{data.limit_up_ladder.length} / 炸{data.broken_pool.length}
              </span>
            </div>
          </div>

          <div className="panel px-3 py-2.5">
            <div className="text-[11px] text-terminal-muted">连板梯队结构 (连板占比 {ecoStats.multiBoardRatio.toFixed(0)}%)</div>
            <div className="mt-1.5 flex items-center gap-1.5 text-xs font-mono">
              <span className="px-1.5 py-0.5 rounded bg-terminal-bg border border-terminal-border text-slate-300">
                首板 {ecoStats.firstCount}
              </span>
              <span className="text-slate-600">→</span>
              <span className="px-1.5 py-0.5 rounded bg-sky-500/15 border border-sky-500/30 text-sky-300">
                2板 {ecoStats.secondCount}
              </span>
              <span className="text-slate-600">→</span>
              <span className="px-1.5 py-0.5 rounded bg-amber-500/15 border border-amber-500/30 text-amber-300">
                3板+ {ecoStats.thirdCount + ecoStats.highCount}
              </span>
            </div>
          </div>

          <div className="panel px-3 py-2.5">
            <div className="text-[11px] text-terminal-muted flex items-center justify-between">
              <span>全市场最高空间龙头</span>
              <Award className="w-3.5 h-3.5 text-amber-400" />
            </div>
            {ecoStats.topDragon ? (
              <button
                type="button"
                onClick={() => onSelectStock(ecoStats.topDragon!.symbol)}
                className="mt-1 flex items-center justify-between w-full text-left hover:text-sky-300 transition"
              >
                <div>
                  <span className="text-sm font-bold text-slate-100">{ecoStats.topDragon.name}</span>
                  <span className="ml-1.5 font-mono text-[11px] text-sky-400">{ecoStats.topDragon.symbol}</span>
                </div>
                <span className="px-2 py-0.5 rounded bg-amber-500/20 border border-amber-500/40 text-amber-300 font-mono text-xs font-bold">
                  {ecoStats.topDragon.consecutive_boards}连板
                </span>
              </button>
            ) : (
              <div className="mt-1 text-xs text-terminal-muted">暂无连板股</div>
            )}
          </div>

          <div className="panel px-3 py-2.5">
            <div className="text-[11px] text-terminal-muted">涨停主线方向 TOP3（最强抱团）</div>
            <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
              {ecoStats.hotThemes.length === 0 ? (
                <span className="text-xs text-terminal-muted">分散轮动</span>
              ) : (
                ecoStats.hotThemes.map((th) => (
                  <span
                    key={th.name}
                    className="px-2 py-0.5 rounded bg-rose-500/15 border border-rose-500/30 text-rose-200 text-[11px] font-medium"
                  >
                    {th.name} ({th.count})
                  </span>
                ))
              )}
            </div>
          </div>
        </div>
      )}

      {/* Main Grid: Left Sector Rankings + Right Limit-Up Ladder & Pools */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-3">
        {/* Left 5 cols: Industry & Concept Rankings */}
        <section className="lg:col-span-5 panel flex flex-col">
          <div className="px-3 py-2 border-b border-terminal-border flex items-center justify-between gap-2">
            <div className="flex items-center gap-1.5">
              <TrendingUp className="w-3.5 h-3.5 text-sky-400" />
              <h3 className="text-xs font-semibold text-slate-200">板块领涨排行</h3>
            </div>
            <div className="flex items-center bg-terminal-bg border border-terminal-border rounded p-0.5 text-[11px]">
              <button
                id="depth-tab-industries"
                type="button"
                onClick={() => setSectorTab("industries")}
                className={`px-2 py-0.5 rounded transition ${
                  sectorTab === "industries"
                    ? "bg-sky-600 text-white"
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                行业板块 ({data?.industries.length || 0})
              </button>
              <button
                id="depth-tab-concepts"
                type="button"
                onClick={() => setSectorTab("concepts")}
                className={`px-2 py-0.5 rounded transition ${
                  sectorTab === "concepts"
                    ? "bg-sky-600 text-white"
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                概念题材 ({data?.concepts.length || 0})
              </button>
            </div>
          </div>

          <div className="overflow-x-auto max-h-[620px] overflow-y-auto">
            {loading && !data ? (
              <div className="p-8 text-center text-xs text-terminal-muted">正在加载板块排行...</div>
            ) : sectors.length === 0 ? (
              <div className="p-8 text-center text-xs text-terminal-muted">暂无板块数据</div>
            ) : (
              <table className="w-full text-xs tabular-nums">
                <thead className="sticky top-0 bg-terminal-surface border-b border-terminal-border text-[11px] text-terminal-muted">
                  <tr>
                    <th className="text-left py-2 px-2.5 font-medium">板块名称</th>
                    <th className="text-right py-2 px-2 font-medium">涨跌幅</th>
                    <th className="text-right py-2 px-2 font-medium">主力净流</th>
                    <th className="text-right py-2 px-2 font-medium hidden sm:table-cell">涨/跌家数</th>
                    <th className="text-right py-2 px-2.5 font-medium">领涨股</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#18212d]">
                  {sectors.map((sec, idx) => (
                    <tr key={`${sec.name}-${idx}`} className="hover:bg-terminal-hover/60">
                      <td className="py-2 px-2.5 font-medium text-slate-200">
                        <span className="text-[10px] font-mono text-terminal-muted mr-1.5">
                          {idx + 1}.
                        </span>
                        {sec.name}
                      </td>
                      <td
                        className={`py-2 px-2 text-right font-mono font-semibold ${changeTextClass(
                          sec.pct_chg,
                          colorScheme
                        )}`}
                      >
                        {formatPct(sec.pct_chg)}
                      </td>
                      <td
                        className={`py-2 px-2 text-right font-mono ${changeTextClass(
                          sec.main_net_inflow,
                          colorScheme
                        )}`}
                      >
                        {sec.main_net_inflow >= 0 ? "+" : ""}
                        {formatAmountCN(sec.main_net_inflow)}
                      </td>
                      <td className="py-2 px-2 text-right font-mono text-[11px] text-slate-400 hidden sm:table-cell">
                        <span className={changeTextClass(1, colorScheme)}>{sec.up_count}</span>
                        <span className="mx-0.5 text-slate-600">/</span>
                        <span className={changeTextClass(-1, colorScheme)}>{sec.down_count}</span>
                      </td>
                      <td className="py-2 px-2.5 text-right">
                        {sec.leader_symbol ? (
                          <button
                            type="button"
                            onClick={() => onSelectStock(sec.leader_symbol)}
                            className="inline-flex items-center gap-1 hover:underline text-sky-300"
                            title={`点击查看 ${sec.leader_name} (${sec.leader_symbol})`}
                          >
                            <span className="truncate max-w-[78px]">{sec.leader_name || sec.leader_symbol}</span>
                            <span
                              className={`font-mono text-[10px] ${changeTextClass(
                                sec.leader_pct_chg,
                                colorScheme
                              )}`}
                            >
                              {formatPct(sec.leader_pct_chg)}
                            </span>
                          </button>
                        ) : (
                          <span className="text-terminal-muted">—</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </section>

        {/* Right 7 cols: Consecutive-Board Limit-Up Ladder + Broken/Limit-Down Pools */}
        <div className="lg:col-span-7 space-y-3">
          {/* Limit-Up Ladder */}
          <section className="panel">
            <div className="px-3 py-2 border-b border-terminal-border flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-1.5">
                <Flame className="w-3.5 h-3.5 text-amber-400" />
                <h3 className="text-xs font-semibold text-slate-200">连板涨停梯队（点击标的跳回主看板）</h3>
              </div>
              <div className="flex items-center bg-terminal-bg border border-terminal-border rounded p-0.5 text-[10px]">
                {(
                  [
                    ["all", "全部梯队"],
                    ["multi", "连板(≥2板)"],
                    ["high", "高标(≥3板)"],
                    ["first", "首板挖掘"],
                  ] as const
                ).map(([k, lbl]) => (
                  <button
                    key={k}
                    type="button"
                    onClick={() => setBoardFilter(k)}
                    className={`px-2 py-0.5 rounded transition ${
                      boardFilter === k ? "bg-amber-600 text-white" : "text-slate-400 hover:text-slate-200"
                    }`}
                  >
                    {lbl}
                  </button>
                ))}
              </div>
            </div>

            <div className="p-3 space-y-3 max-h-[380px] overflow-y-auto">
              {loading && !data ? (
                <div className="py-6 text-center text-xs text-terminal-muted">正在加载连板梯队...</div>
              ) : (data?.limit_up_ladder || []).length === 0 ? (
                <div className="py-6 text-center text-xs text-terminal-muted">当前无涨停梯队数据</div>
              ) : (
                ladderGroups
                  .filter((g) => g.items.length > 0)
                  .map((group) => (
                    <div key={group.key} className="space-y-1.5">
                      <div className="flex items-center justify-between text-[11px]">
                        <span className="font-semibold text-amber-300">{group.label}</span>
                        <span className="font-mono text-terminal-muted">{group.items.length} 只</span>
                      </div>
                      <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-3 gap-2">
                        {group.items.map((st) => (
                          <button
                            key={st.symbol}
                            type="button"
                            onClick={() => onSelectStock(st.symbol)}
                            className="text-left p-2 rounded bg-terminal-bg border border-terminal-border hover:border-sky-500/60 hover:bg-terminal-hover/50 transition"
                          >
                            <div className="flex items-center justify-between gap-1">
                              <div className="flex items-center gap-1.5 min-w-0">
                                <span className="text-xs font-semibold text-slate-100 truncate">
                                  {st.name}
                                </span>
                                <span className="text-[10px] font-mono text-terminal-muted">
                                  {st.symbol}
                                </span>
                              </div>
                              <span className="px-1.5 py-0.5 rounded bg-amber-500/20 border border-amber-500/40 text-amber-300 font-mono text-[10px] font-bold shrink-0">
                                {st.consecutive_boards}板
                              </span>
                            </div>
                            <div className="mt-1.5 flex items-center justify-between text-[10px] font-mono text-slate-400">
                              <span className="truncate max-w-[90px] text-slate-300">{st.industry || "—"}</span>
                              <span>首封 {st.first_seal_time || "—"}</span>
                            </div>
                            <div className="mt-0.5 flex items-center justify-between text-[10px] font-mono tabular-nums text-terminal-muted">
                              <span>封单 {formatAmountCN(st.seal_amount)}</span>
                              <span>换手 {st.turnover_rate.toFixed(1)}%</span>
                            </div>
                          </button>
                        ))}
                      </div>
                    </div>
                  ))
              )}
            </div>
          </section>

          {/* Broken Pool & Limit-Down Pool */}
          <section className="panel">
            <div className="px-3 py-2 border-b border-terminal-border flex items-center justify-between gap-2">
              <div className="flex items-center gap-1.5">
                {poolTab === "broken" ? (
                  <AlertTriangle className="w-3.5 h-3.5 text-amber-400" />
                ) : (
                  <TrendingDown className="w-3.5 h-3.5 text-emerald-400" />
                )}
                <h3 className="text-xs font-semibold text-slate-200">情绪分歧与亏钱效应监控池</h3>
              </div>
              <div className="flex items-center bg-terminal-bg border border-terminal-border rounded p-0.5 text-[11px]">
                <button
                  id="depth-pool-broken"
                  type="button"
                  onClick={() => setPoolTab("broken")}
                  className={`px-2 py-0.5 rounded transition ${
                    poolTab === "broken"
                      ? "bg-amber-600/80 text-white"
                      : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  炸板池 ({data?.broken_pool.length || 0})
                </button>
                <button
                  id="depth-pool-limit-down"
                  type="button"
                  onClick={() => setPoolTab("limit_down")}
                  className={`px-2 py-0.5 rounded transition ${
                    poolTab === "limit_down"
                      ? "bg-slate-600 text-white"
                      : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  跌停池 ({data?.limit_down_pool.length || 0})
                </button>
              </div>
            </div>

            <div className="overflow-x-auto max-h-[220px] overflow-y-auto">
              {poolTab === "broken" ? (
                (data?.broken_pool || []).length === 0 ? (
                  <div className="p-6 text-center text-xs text-terminal-muted">当前无炸板样本</div>
                ) : (
                  <table className="w-full text-xs tabular-nums">
                    <thead className="sticky top-0 bg-terminal-surface border-b border-terminal-border text-[11px] text-terminal-muted">
                      <tr>
                        <th className="text-left py-1.5 px-2.5 font-medium">标的</th>
                        <th className="text-left py-1.5 px-2 font-medium">板块</th>
                        <th className="text-right py-1.5 px-2 font-medium">现涨幅</th>
                        <th className="text-right py-1.5 px-2 font-medium">炸板次数</th>
                        <th className="text-right py-1.5 px-2 font-medium">换手率</th>
                        <th className="text-right py-1.5 px-2.5 font-medium">成交额</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[#18212d]">
                      {data!.broken_pool.map((item) => (
                        <tr
                          key={item.symbol}
                          onClick={() => onSelectStock(item.symbol)}
                          className="hover:bg-terminal-hover/60 cursor-pointer"
                        >
                          <td className="py-1.5 px-2.5">
                            <span className="font-medium text-sky-300">{item.name}</span>
                            <span className="ml-1.5 font-mono text-[10px] text-terminal-muted">
                              {item.symbol}
                            </span>
                          </td>
                          <td className="py-1.5 px-2 text-slate-400">{item.industry || "—"}</td>
                          <td
                            className={`py-1.5 px-2 text-right font-mono font-medium ${changeTextClass(
                              item.pct_chg,
                              colorScheme
                            )}`}
                          >
                            {formatPct(item.pct_chg)}
                          </td>
                          <td className="py-1.5 px-2 text-right font-mono text-amber-300">
                            {item.broken_count}次
                          </td>
                          <td className="py-1.5 px-2 text-right font-mono text-slate-300">
                            {item.turnover_rate.toFixed(1)}%
                          </td>
                          <td className="py-1.5 px-2.5 text-right font-mono text-slate-300">
                            {formatAmountCN(item.amount)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )
              ) : (data?.limit_down_pool || []).length === 0 ? (
                <div className="p-6 text-center text-xs text-terminal-muted">当前无跌停标的</div>
              ) : (
                <table className="w-full text-xs tabular-nums">
                  <thead className="sticky top-0 bg-terminal-surface border-b border-terminal-border text-[11px] text-terminal-muted">
                    <tr>
                      <th className="text-left py-1.5 px-2.5 font-medium">标的</th>
                      <th className="text-left py-1.5 px-2 font-medium">板块</th>
                      <th className="text-right py-1.5 px-2 font-medium">跌幅</th>
                      <th className="text-right py-1.5 px-2 font-medium">换手率</th>
                      <th className="text-right py-1.5 px-2.5 font-medium">成交额</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#18212d]">
                    {data!.limit_down_pool.map((item) => (
                      <tr
                        key={item.symbol}
                        onClick={() => onSelectStock(item.symbol)}
                        className="hover:bg-terminal-hover/60 cursor-pointer"
                      >
                        <td className="py-1.5 px-2.5">
                          <span className="font-medium text-sky-300">{item.name}</span>
                          <span className="ml-1.5 font-mono text-[10px] text-terminal-muted">
                            {item.symbol}
                          </span>
                        </td>
                        <td className="py-1.5 px-2 text-slate-400">{item.industry || "—"}</td>
                        <td
                          className={`py-1.5 px-2 text-right font-mono font-medium ${changeTextClass(
                            item.pct_chg,
                            colorScheme
                          )}`}
                        >
                          {formatPct(item.pct_chg)}
                        </td>
                        <td className="py-1.5 px-2 text-right font-mono text-slate-300">
                          {item.turnover_rate.toFixed(1)}%
                        </td>
                        <td className="py-1.5 px-2.5 text-right font-mono text-slate-300">
                          {formatAmountCN(item.amount)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          </section>
        </div>
      </div>
    </div>
  );
}
