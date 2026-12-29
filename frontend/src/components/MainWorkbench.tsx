"use client";

import { useState } from "react";
import {
  FolderSync,
  Newspaper,
  Sparkles,
  Star,
  Trash2,
} from "lucide-react";
import { KLineChart } from "@/components/KLineChart";
import { StrategyPanel } from "@/components/StrategyPanel";
import { getMarketPalette } from "@/lib/colors";
import type {
  AnalysisResult,
  ColorSchemeMode,
  DimensionWeights,
  KLineResponse,
  NewsItem,
  ReviewNote,
  StrategyPreset,
  StrategyProfileKey,
  WatchlistResponse,
} from "@/lib/types";

interface MainWorkbenchProps {
  selectedSymbol: string;
  onSelectSymbol: (sym: string) => void;
  watchlist: WatchlistResponse | null;
  news: NewsItem[];
  newsMinImpact: number;
  newsWatchlistOnly: boolean;
  onNewsFilterChange: (minImpact: number, watchlistOnly: boolean) => void;
  klineData: KLineResponse | null;
  klineLoading: boolean;
  klinePeriod: "daily" | "weekly" | "monthly";
  onKlinePeriodChange: (p: "daily" | "weekly" | "monthly") => void;
  analysis: AnalysisResult | null;
  analyzing: boolean;
  activeStrategy: StrategyProfileKey;
  presets: StrategyPreset[];
  customWeights: DimensionWeights;
  colorScheme: ColorSchemeMode;
  notes: ReviewNote[];
  onSeedDemoWatchlist: () => void;
  onOpenWatchlistSync: () => void;
  onQuickAddWatchlist: (symbol: string) => void;
  onToggleCore: (symbol: string, nextVal: boolean) => void;
  onDeleteWatchlist: (symbol: string) => void;
  onRunAnalysis: (overrideProfile?: StrategyProfileKey, overrideWeights?: DimensionWeights) => void;
  onSaveCustomWeights: (weights: DimensionWeights) => void;
  onCreateNote: (title: string, content: string) => Promise<void>;
}

export function MainWorkbench({
  selectedSymbol,
  onSelectSymbol,
  watchlist,
  news,
  newsMinImpact,
  newsWatchlistOnly,
  onNewsFilterChange,
  klineData,
  klineLoading,
  klinePeriod,
  onKlinePeriodChange,
  analysis,
  analyzing,
  activeStrategy,
  presets,
  customWeights,
  colorScheme,
  notes,
  onSeedDemoWatchlist,
  onOpenWatchlistSync,
  onQuickAddWatchlist,
  onToggleCore,
  onDeleteWatchlist,
  onRunAnalysis,
  onSaveCustomWeights,
  onCreateNote,
}: MainWorkbenchProps) {
  const [groupFilter, setGroupFilter] = useState<string>("ALL");
  const palette = getMarketPalette(colorScheme);

  const wlItems = watchlist?.items || [];
  const filteredWl =
    groupFilter === "ALL"
      ? wlItems
      : groupFilter === "CORE"
      ? wlItems.filter((w) => w.is_auction_core)
      : wlItems.filter((w) => w.group_tag === groupFilter);

  const currentWlItem = wlItems.find((w) => w.symbol === selectedSymbol);

  return (
    <div className="grid grid-cols-1 lg:grid-cols-12 gap-3">
      {/* Left Column: Watchlist + Realtime AI News Waterfall */}
      <div className="lg:col-span-3 flex flex-col gap-3">
        {/* Watchlist Panel */}
        <section className="panel flex flex-col overflow-hidden">
          <div className="panel-header px-3 py-2 flex items-center justify-between gap-2">
            <div className="flex items-center gap-1.5">
              <Star className="w-3.5 h-3.5 text-amber-400 fill-amber-400" />
              <h2 className="text-xs font-semibold text-slate-100">自选监控池</h2>
              <span className="text-[10px] font-mono text-terminal-muted">
                核心 {watchlist?.core_count ?? 0}/{watchlist?.max_core_count ?? 20}
              </span>
            </div>
            <button
              id="left-import-sync-btn"
              type="button"
              onClick={onOpenWatchlistSync}
              className="px-2 py-0.5 rounded bg-terminal-bg hover:bg-terminal-hover border border-terminal-border text-[11px] text-sky-300 inline-flex items-center gap-1"
            >
              <FolderSync className="w-3 h-3" />
              导入/同步
            </button>
          </div>

          {/* Group filter chips */}
          {wlItems.length > 0 && (
            <div className="px-2.5 py-1.5 border-b border-[#18212d] flex items-center gap-1 overflow-x-auto text-[11px]">
              <button
                type="button"
                onClick={() => setGroupFilter("ALL")}
                className={`px-2 py-0.5 rounded shrink-0 ${
                  groupFilter === "ALL" ? "bg-sky-500/20 text-sky-300" : "text-slate-400 hover:text-slate-200"
                }`}
              >
                全部({wlItems.length})
              </button>
              <button
                type="button"
                onClick={() => setGroupFilter("CORE")}
                className={`px-2 py-0.5 rounded shrink-0 ${
                  groupFilter === "CORE" ? "bg-amber-500/20 text-amber-300" : "text-slate-400 hover:text-slate-200"
                }`}
              >
                ★ 核心({watchlist?.core_count ?? 0})
              </button>
              {(watchlist?.groups || []).map((g) => (
                <button
                  key={g}
                  type="button"
                  onClick={() => setGroupFilter(g)}
                  className={`px-2 py-0.5 rounded shrink-0 ${
                    groupFilter === g ? "bg-sky-500/20 text-sky-300" : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  {g}
                </button>
              ))}
            </div>
          )}

          {/* Watchlist rows */}
          <div className="max-h-64 overflow-y-auto divide-y divide-[#18212d]">
            {filteredWl.length === 0 ? (
              <div className="p-4 text-center space-y-2.5">
                <p className="text-xs text-terminal-muted">当前自选池为空</p>
                <div className="flex flex-col gap-1.5">
                  <button
                    id="seed-demo-watchlist-btn"
                    type="button"
                    onClick={onSeedDemoWatchlist}
                    className="w-full py-1.5 rounded bg-sky-600/20 hover:bg-sky-600/30 border border-sky-500/40 text-sky-300 text-xs font-medium inline-flex items-center justify-center gap-1.5"
                  >
                    <Sparkles className="w-3.5 h-3.5" />
                    一键导入演示自选股
                  </button>
                  <button
                    type="button"
                    onClick={onOpenWatchlistSync}
                    className="w-full py-1.5 rounded bg-terminal-bg hover:bg-terminal-hover border border-terminal-border text-slate-300 text-xs"
                  >
                    从同花顺文件 / 剪贴板导入
                  </button>
                </div>
              </div>
            ) : (
              filteredWl.map((item) => {
                const active = item.symbol === selectedSymbol;
                return (
                  <div
                    key={item.symbol}
                    className={`px-3 py-2 flex items-center justify-between gap-1.5 transition cursor-pointer ${
                      active ? "bg-sky-500/15" : "hover:bg-terminal-hover/60"
                    }`}
                    onClick={() => onSelectSymbol(item.symbol)}
                  >
                    <div className="min-w-0">
                      <div className="flex items-center gap-1.5">
                        <span className="text-xs font-medium text-slate-100 truncate">
                          {item.name}
                        </span>
                        <span className="font-mono text-[11px] text-sky-400">
                          {item.symbol}
                        </span>
                      </div>
                      <div className="text-[10px] text-terminal-muted truncate">
                        {item.group_tag}
                        {item.notes ? ` · ${item.notes}` : ""}
                      </div>
                    </div>
                    <div className="flex items-center gap-1 shrink-0" onClick={(e) => e.stopPropagation()}>
                      <button
                        type="button"
                        onClick={() => onToggleCore(item.symbol, !item.is_auction_core)}
                        title={item.is_auction_core ? "移出竞价核心池" : "加入竞价核心高频监控池"}
                        className="p-1 rounded hover:bg-terminal-bg"
                      >
                        <Star
                          className={`w-3.5 h-3.5 ${
                            item.is_auction_core
                              ? "fill-amber-400 text-amber-400"
                              : "text-slate-600 hover:text-slate-400"
                          }`}
                        />
                      </button>
                      <button
                        type="button"
                        onClick={() => onDeleteWatchlist(item.symbol)}
                        title="移出自选"
                        className="p-1 rounded hover:bg-terminal-bg text-slate-600 hover:text-rose-400"
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                      </button>
                    </div>
                  </div>
                );
              })
            )}
          </div>
        </section>

        {/* Realtime AI News Waterfall */}
        <section className="panel flex flex-col overflow-hidden flex-1">
          <div className="panel-header px-3 py-2 flex items-center justify-between gap-2">
            <div className="flex items-center gap-1.5">
              <Newspaper className="w-3.5 h-3.5 text-sky-400" />
              <h2 className="text-xs font-semibold text-slate-100">实时 AI 快讯流</h2>
            </div>
            <div className="flex items-center gap-2 text-[11px]">
              <select
                aria-label="快讯影响等级过滤"
                value={newsMinImpact}
                onChange={(e) => onNewsFilterChange(Number(e.target.value), newsWatchlistOnly)}
                className="bg-terminal-bg border border-terminal-border rounded px-1.5 py-0.5 text-[11px] text-slate-200"
              >
                <option value={1}>全部等级</option>
                <option value={3}>≥ 3级重要</option>
                <option value={4}>≥ 4级重磅</option>
              </select>
              <label className="inline-flex items-center gap-1 text-slate-300 cursor-pointer">
                <input
                  type="checkbox"
                  checked={newsWatchlistOnly}
                  onChange={(e) => onNewsFilterChange(newsMinImpact, e.target.checked)}
                />
                <span>自选</span>
              </label>
            </div>
          </div>

          <div className="max-h-[450px] overflow-y-auto divide-y divide-[#18212d]">
            {news.length === 0 ? (
              <div className="p-4 text-center text-xs text-terminal-muted">暂无符合筛选条件的快讯</div>
            ) : (
              news.map((item) => {
                const stripe =
                  item.sentiment === "positive"
                    ? palette.upHex
                    : item.sentiment === "negative"
                    ? palette.downHex
                    : "#475569";
                const timeStr = item.published_at ? item.published_at.slice(11, 16) : "";
                return (
                  <article
                    key={item.id}
                    className="p-2.5 hover:bg-terminal-hover/40 transition border-l-2"
                    style={{ borderLeftColor: stripe }}
                  >
                    <div className="flex items-center justify-between gap-2 text-[10px] text-terminal-muted mb-1">
                      <span className="font-mono">
                        {timeStr} · {item.source}
                      </span>
                      <span
                        className={`px-1.5 py-0.5 rounded font-mono ${
                          item.impact_level >= 4
                            ? "bg-amber-500/20 text-amber-300"
                            : "bg-slate-800 text-slate-400"
                        }`}
                      >
                        Lv.{item.impact_level}
                      </span>
                    </div>
                    <h3 className="text-xs font-medium text-slate-100 leading-snug">
                      {item.title}
                    </h3>
                    <div className="flex flex-wrap items-center gap-1 mt-1.5">
                      {item.related_sectors.slice(0, 3).map((sec) => (
                        <span
                          key={sec}
                          className="px-1.5 py-0.5 rounded bg-terminal-bg border border-terminal-border text-[10px] text-slate-400"
                        >
                          {sec}
                        </span>
                      ))}
                      {item.related_stocks.slice(0, 3).map((st) => (
                        <button
                          key={st.symbol}
                          type="button"
                          onClick={() => onSelectSymbol(st.symbol)}
                          className="px-1.5 py-0.5 rounded bg-sky-500/10 hover:bg-sky-500/20 border border-sky-500/30 text-[10px] text-sky-300 font-mono"
                        >
                          {st.name}
                        </button>
                      ))}
                    </div>
                  </article>
                );
              })
            )}
          </div>
        </section>
      </div>

      {/* Center Column: Interactive TradingView K-Line + Technicals */}
      <div className="lg:col-span-6">
        <KLineChart
          data={klineData}
          loading={klineLoading}
          period={klinePeriod}
          onPeriodChange={onKlinePeriodChange}
          colorScheme={colorScheme}
          inWatchlist={Boolean(currentWlItem)}
          isAuctionCore={Boolean(currentWlItem?.is_auction_core)}
          onQuickAddWatchlist={() => onQuickAddWatchlist(selectedSymbol)}
          onToggleAuctionCore={() =>
            currentWlItem && onToggleCore(selectedSymbol, !currentWlItem.is_auction_core)
          }
        />
      </div>

      {/* Right Column: 4D Strategy Radar + Scenarios + Review Notes */}
      <div className="lg:col-span-3">
        <StrategyPanel
          symbol={selectedSymbol}
          analysis={analysis}
          analyzing={analyzing}
          activeStrategy={activeStrategy}
          presets={presets}
          customWeights={customWeights}
          colorScheme={colorScheme}
          notes={notes}
          onRunAnalysis={onRunAnalysis}
          onSaveCustomWeights={onSaveCustomWeights}
          onCreateNote={onCreateNote}
        />
      </div>
    </div>
  );
}
