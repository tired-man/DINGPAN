"use client";

import { useState } from "react";
import {
  FolderSync,
  Newspaper,
  Sparkles,
  Star,
  Trash2,
  Zap,
} from "lucide-react";
import { KLineChart } from "@/components/KLineChart";
import { ShortTermRadarPanel } from "@/components/ShortTermRadarPanel";
import { StrategyPanel } from "@/components/StrategyPanel";
import { changeTextClass, formatAmountCN, formatPct, getMarketPalette } from "@/lib/colors";
import type {
  AdjustMode,
  AlertEventItem,
  AnalysisResult,
  BoardMetrics,
  ChartPeriod,
  ColorSchemeMode,
  DimensionWeights,
  KLineResponse,
  MinuteResponse,
  NewsItem,
  OrderBookData,
  OrderBookResponse,
  ReviewNote,
  ShortTermLiveSignal,
  ShortTermSentinelConfig,
  StrategyPreset,
  StrategyProfileKey,
  WatchlistResponse,
} from "@/lib/types";

interface MainWorkbenchProps {
  selectedSymbol: string;
  onSelectSymbol: (sym: string) => void;
  watchlist: WatchlistResponse | null;
  quotesMap: Record<string, OrderBookData>;
  news: NewsItem[];
  newsMinImpact: number;
  newsWatchlistOnly: boolean;
  onNewsFilterChange: (minImpact: number, watchlistOnly: boolean) => void;
  shortTermEvents: AlertEventItem[];
  sentinelConfig: ShortTermSentinelConfig | null;
  scanningShortTerm: boolean;
  onScanShortTerm: () => void;
  onToggleSentinel: (enabled: boolean) => void;
  onOpenSentinelSettings: () => void;
  klineData: KLineResponse | null;
  minuteData: MinuteResponse | null;
  orderBook: OrderBookResponse | null;
  boardMetrics?: BoardMetrics | null;
  liveSignals?: ShortTermLiveSignal[];
  klineLoading: boolean;
  minuteLoading: boolean;
  klinePeriod: ChartPeriod;
  adjustMode: AdjustMode;
  autoRefresh: boolean;
  onKlinePeriodChange: (p: ChartPeriod) => void;
  onAdjustModeChange: (a: AdjustMode) => void;
  onToggleAutoRefresh: () => void;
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
  onOpenAlertForSymbol?: () => void;
}

type WatchlistSortKey = "default" | "pct_desc" | "pct_asc" | "amount_desc";

export function MainWorkbench({
  selectedSymbol,
  onSelectSymbol,
  watchlist,
  quotesMap,
  news,
  newsMinImpact,
  newsWatchlistOnly,
  onNewsFilterChange,
  shortTermEvents,
  sentinelConfig,
  scanningShortTerm,
  onScanShortTerm,
  onToggleSentinel,
  onOpenSentinelSettings,
  klineData,
  minuteData,
  orderBook,
  boardMetrics,
  liveSignals,
  klineLoading,
  minuteLoading,
  klinePeriod,
  adjustMode,
  autoRefresh,
  onKlinePeriodChange,
  onAdjustModeChange,
  onToggleAutoRefresh,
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
  onOpenAlertForSymbol,
}: MainWorkbenchProps) {
  const [groupFilter, setGroupFilter] = useState<string>("ALL");
  const [sortBy, setSortBy] = useState<WatchlistSortKey>("default");
  const [leftFeedTab, setLeftFeedTab] = useState<"radar" | "news">("radar");
  const palette = getMarketPalette(colorScheme);

  const wlItems = watchlist?.items || [];
  const filteredWl = (
    groupFilter === "ALL"
      ? wlItems
      : groupFilter === "CORE"
      ? wlItems.filter((w) => w.is_auction_core)
      : wlItems.filter((w) => w.group_tag === groupFilter)
  ).slice();

  if (sortBy === "pct_desc") {
    filteredWl.sort((a, b) => (quotesMap[b.symbol]?.pct_chg ?? -999) - (quotesMap[a.symbol]?.pct_chg ?? -999));
  } else if (sortBy === "pct_asc") {
    filteredWl.sort((a, b) => (quotesMap[a.symbol]?.pct_chg ?? 999) - (quotesMap[b.symbol]?.pct_chg ?? 999));
  } else if (sortBy === "amount_desc") {
    filteredWl.sort((a, b) => (quotesMap[b.symbol]?.amount ?? -1) - (quotesMap[a.symbol]?.amount ?? -1));
  }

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
              <h2 className="text-xs font-semibold text-slate-100">自选实时盯盘</h2>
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

          {/* Group filter chips + sort selector */}
          {wlItems.length > 0 && (
            <div className="px-2.5 py-1.5 border-b border-[#18212d] flex items-center justify-between gap-1.5 text-[11px]">
              <div className="flex items-center gap-1 overflow-x-auto">
                <button
                  type="button"
                  onClick={() => setGroupFilter("ALL")}
                  className={`px-1.5 py-0.5 rounded shrink-0 ${
                    groupFilter === "ALL" ? "bg-sky-500/20 text-sky-300" : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  全部({wlItems.length})
                </button>
                <button
                  type="button"
                  onClick={() => setGroupFilter("CORE")}
                  className={`px-1.5 py-0.5 rounded shrink-0 ${
                    groupFilter === "CORE" ? "bg-amber-500/20 text-amber-300" : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  ★核心
                </button>
                {(watchlist?.groups || []).map((g) => (
                  <button
                    key={g}
                    type="button"
                    onClick={() => setGroupFilter(g)}
                    className={`px-1.5 py-0.5 rounded shrink-0 ${
                      groupFilter === g ? "bg-sky-500/20 text-sky-300" : "text-slate-400 hover:text-slate-200"
                    }`}
                  >
                    {g}
                  </button>
                ))}
              </div>
              <select
                aria-label="自选排序"
                value={sortBy}
                onChange={(e) => setSortBy(e.target.value as WatchlistSortKey)}
                className="bg-terminal-bg border border-terminal-border rounded px-1 py-0.5 text-[10px] text-slate-300 shrink-0"
              >
                <option value="default">默认</option>
                <option value="pct_desc">涨幅↓</option>
                <option value="pct_asc">跌幅↑</option>
                <option value="amount_desc">成交额↓</option>
              </select>
            </div>
          )}

          {/* Watchlist rows with real-time quotes */}
          <div className="max-h-72 overflow-y-auto divide-y divide-[#18212d] tabular-nums">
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
                    从同花顺/通达信文件导入
                  </button>
                </div>
              </div>
            ) : (
              filteredWl.map((item) => {
                const active = item.symbol === selectedSymbol;
                const q = quotesMap[item.symbol];
                const isEtf = /^(50|51|56|58|15|16)/.test(item.symbol);
                const pPrec = isEtf ? 3 : 2;
                return (
                  <div
                    key={item.symbol}
                    className={`px-2.5 py-2 flex items-center justify-between gap-1.5 transition cursor-pointer ${
                      active ? "bg-sky-500/15" : "hover:bg-terminal-hover/60"
                    }`}
                    onClick={() => onSelectSymbol(item.symbol)}
                  >
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-1.5">
                        <span className="text-xs font-medium text-slate-100 truncate">
                          {item.name}
                        </span>
                        <span className="font-mono text-[10px] text-sky-400">
                          {item.symbol}
                        </span>
                      </div>
                      <div className="text-[10px] text-terminal-muted truncate">
                        {item.group_tag}
                        {q && q.amount > 0 ? ` · ${formatAmountCN(q.amount)}` : ""}
                        {q && q.turnover_rate > 0 ? ` · 换${q.turnover_rate.toFixed(1)}%` : ""}
                      </div>
                    </div>

                    {/* Live Price & Pct */}
                    {q && q.price > 0 && (
                      <div className="text-right font-mono shrink-0 pr-1">
                        <div className={`text-xs font-semibold ${changeTextClass(q.pct_chg, colorScheme)}`}>
                          {q.price.toFixed(pPrec)}
                        </div>
                        <div
                          className={`text-[10px] px-1 rounded ${
                            q.pct_chg > 0
                              ? `${palette.upBg} ${palette.upText}`
                              : q.pct_chg < 0
                              ? `${palette.downBg} ${palette.downText}`
                              : "bg-slate-800 text-slate-400"
                          }`}
                        >
                          {formatPct(q.pct_chg)}
                        </div>
                      </div>
                    )}

                    <div className="flex items-center gap-0.5 shrink-0" onClick={(e) => e.stopPropagation()}>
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

        {/* Short-Term Intraday Radar + Realtime AI News Dual-Tab Panel */}
        <section className="panel flex flex-col overflow-hidden flex-1">
          <div className="panel-header px-2.5 py-2 flex items-center justify-between gap-1.5">
            <div className="flex items-center bg-terminal-bg border border-terminal-border rounded p-0.5 text-xs">
              <button
                id="left-tab-short-term-radar"
                type="button"
                onClick={() => setLeftFeedTab("radar")}
                className={`px-2 py-0.5 rounded font-medium inline-flex items-center gap-1 transition ${
                  leftFeedTab === "radar"
                    ? "bg-amber-500/20 text-amber-300 border border-amber-500/40"
                    : "text-slate-400 hover:text-slate-200 border border-transparent"
                }`}
              >
                <Zap className="w-3 h-3 text-amber-400" />
                短线精灵
                {shortTermEvents.length > 0 && (
                  <span className="px-1 rounded-full bg-amber-500/25 text-[10px] font-mono text-amber-200">
                    {shortTermEvents.length}
                  </span>
                )}
              </button>
              <button
                id="left-tab-ai-news"
                type="button"
                onClick={() => setLeftFeedTab("news")}
                className={`px-2 py-0.5 rounded font-medium inline-flex items-center gap-1 transition ${
                  leftFeedTab === "news"
                    ? "bg-sky-500/20 text-sky-300 border border-sky-500/40"
                    : "text-slate-400 hover:text-slate-200 border border-transparent"
                }`}
              >
                <Newspaper className="w-3 h-3 text-sky-400" />
                AI快讯
              </button>
            </div>

            {leftFeedTab === "news" && (
              <div className="flex items-center gap-1.5 text-[11px]">
                <select
                  aria-label="快讯影响等级过滤"
                  value={newsMinImpact}
                  onChange={(e) => onNewsFilterChange(Number(e.target.value), newsWatchlistOnly)}
                  className="bg-terminal-bg border border-terminal-border rounded px-1.5 py-0.5 text-[10px] text-slate-200"
                >
                  <option value={1}>全部</option>
                  <option value={3}>≥3级</option>
                  <option value={4}>≥4级</option>
                </select>
                <label className="inline-flex items-center gap-1 text-slate-300 cursor-pointer text-[10px]">
                  <input
                    type="checkbox"
                    checked={newsWatchlistOnly}
                    onChange={(e) => onNewsFilterChange(newsMinImpact, e.target.checked)}
                  />
                  <span>自选</span>
                </label>
              </div>
            )}
          </div>

          {leftFeedTab === "radar" ? (
            <ShortTermRadarPanel
              events={shortTermEvents}
              sentinel={sentinelConfig}
              scanning={scanningShortTerm}
              colorScheme={colorScheme}
              onScanNow={onScanShortTerm}
              onToggleSentinel={onToggleSentinel}
              onOpenSentinelSettings={onOpenSentinelSettings}
              onSelectSymbol={onSelectSymbol}
            />
          ) : (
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
          )}
        </section>
      </div>

      {/* Center Column: Interactive Intraday + K-Line + 5-Level Order Book */}
      <div className="lg:col-span-6">
        <KLineChart
          data={klineData}
          minuteData={minuteData}
          orderBook={orderBook}
          boardMetrics={boardMetrics}
          liveSignals={liveSignals}
          loading={klineLoading}
          minuteLoading={minuteLoading}
          period={klinePeriod}
          adjust={adjustMode}
          autoRefresh={autoRefresh}
          onPeriodChange={onKlinePeriodChange}
          onAdjustChange={onAdjustModeChange}
          onToggleAutoRefresh={onToggleAutoRefresh}
          colorScheme={colorScheme}
          inWatchlist={Boolean(currentWlItem)}
          isAuctionCore={Boolean(currentWlItem?.is_auction_core)}
          onQuickAddWatchlist={() => onQuickAddWatchlist(selectedSymbol)}
          onToggleAuctionCore={() =>
            currentWlItem && onToggleCore(selectedSymbol, !currentWlItem.is_auction_core)
          }
          onOpenAlertForSymbol={onOpenAlertForSymbol}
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
