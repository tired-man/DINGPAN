"use client";

import { useEffect, useRef, useState } from "react";
import {
  Activity,
  BarChart3,
  Bell,
  Flame,
  FolderSync,
  Layers,
  LayoutDashboard,
  Palette,
  Radar,
  RefreshCw,
  Search,
  Settings,
  Wifi,
  WifiOff,
} from "lucide-react";
import { apiFetch } from "@/lib/api";
import {
  changeTextClass,
  formatAmountCN,
  formatPct,
  sentimentCycleBadgeClass,
} from "@/lib/colors";
import type {
  ColorSchemeMode,
  MarketOverview,
  StockInfo,
  StrategyPreset,
  StrategyProfileKey,
} from "@/lib/types";

export type ActiveTab = "workbench" | "depth" | "auction" | "stats";

interface TopStatusBarProps {
  overview: MarketOverview | null;
  activeTab: ActiveTab;
  onTabChange: (tab: ActiveTab) => void;
  activeStrategy: StrategyProfileKey;
  presets: StrategyPreset[];
  onStrategyChange: (key: StrategyProfileKey) => void;
  colorScheme: ColorSchemeMode;
  onToggleColorScheme: () => void;
  wsConnected: boolean;
  onSelectStock: (symbol: string) => void;
  onOpenWatchlistSync: () => void;
  onOpenAlerts: () => void;
  activeAlertCount: number;
  onOpenSettings: () => void;
  onRefreshAll: () => void;
  refreshing: boolean;
}

export function TopStatusBar({
  overview,
  activeTab,
  onTabChange,
  activeStrategy,
  presets,
  onStrategyChange,
  colorScheme,
  onToggleColorScheme,
  wsConnected,
  onSelectStock,
  onOpenWatchlistSync,
  onOpenAlerts,
  activeAlertCount,
  onOpenSettings,
  onRefreshAll,
  refreshing,
}: TopStatusBarProps) {
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<StockInfo[]>([]);
  const [openSearch, setOpenSearch] = useState(false);
  const searchWrapRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const trimmed = query.trim();
    if (!trimmed) {
      setResults([]);
      return;
    }
    const timer = setTimeout(async () => {
      try {
        const res = await apiFetch<{ items: StockInfo[] }>(
          `/api/market/search?q=${encodeURIComponent(trimmed)}&limit=10`
        );
        setResults(res.items || []);
        setOpenSearch(true);
      } catch {
        setResults([]);
      }
    }, 180);
    return () => clearTimeout(timer);
  }, [query]);

  useEffect(() => {
    function handleOutside(e: MouseEvent) {
      if (searchWrapRef.current && !searchWrapRef.current.contains(e.target as Node)) {
        setOpenSearch(false);
      }
    }
    document.addEventListener("mousedown", handleOutside);
    return () => document.removeEventListener("mousedown", handleOutside);
  }, []);

  const dataStatus = overview?.data_status || "Cached";
  const statusPill =
    dataStatus === "Live"
      ? "bg-emerald-500/15 text-emerald-300 border-emerald-500/40"
      : dataStatus === "Cached"
      ? "bg-sky-500/15 text-sky-300 border-sky-500/40"
      : "bg-amber-500/15 text-amber-300 border-amber-500/40";

  const statusDot =
    dataStatus === "Live"
      ? "bg-emerald-400"
      : dataStatus === "Cached"
      ? "bg-sky-400"
      : "bg-amber-400";

  const sentiment = overview?.sentiment;

  return (
    <header className="sticky top-0 z-30 border-b border-terminal-border bg-[#0b1017]/95 backdrop-blur">
      {/* Row 1: Brand + Live Indices Ticker + Sentiment Thermometer + Data Status */}
      <div className="px-3 lg:px-4 py-2 flex flex-wrap items-center justify-between gap-2 border-b border-[#18212d]">
        <div className="flex items-center gap-3">
          <div className="flex items-center gap-2">
            <div className="w-7 h-7 rounded bg-sky-500/15 border border-sky-500/40 flex items-center justify-center text-sky-400">
              <Activity className="w-4 h-4" />
            </div>
            <div>
              <h1 className="text-sm font-bold tracking-wide text-slate-100 leading-none">
                DINGPAN
              </h1>
              <span className="text-[10px] text-terminal-muted leading-none">
                A股量化研判终端
              </span>
            </div>
          </div>

          {/* Indices Ticker */}
          <div className="hidden xl:flex items-center gap-3 pl-3 border-l border-terminal-border">
            {(overview?.indices || []).slice(0, 4).map((idx) => (
              <div key={idx.symbol} className="flex items-baseline gap-1.5 text-xs tabular-nums">
                <span className="text-slate-400">{idx.name}</span>
                <span className="font-mono font-medium text-slate-100">
                  {idx.price.toFixed(2)}
                </span>
                <span className={`font-mono text-[11px] font-medium ${changeTextClass(idx.pct_chg, colorScheme)}`}>
                  {formatPct(idx.pct_chg)}
                </span>
              </div>
            ))}
          </div>
        </div>

        {/* Right: Market Amount + Sentiment Thermometer + Data Status */}
        <div className="flex flex-wrap items-center gap-2 text-xs">
          {sentiment && (
            <>
              <div className="flex items-center gap-1.5 px-2.5 py-1 rounded bg-terminal-surface border border-terminal-border tabular-nums">
                <span className="text-terminal-muted">两市成交</span>
                <span className="font-mono font-semibold text-slate-100">
                  {formatAmountCN(sentiment.total_market_amount)}
                </span>
                <span
                  className={`font-mono text-[11px] ${
                    sentiment.vol_change_ratio >= 1 ? "text-amber-300" : "text-slate-400"
                  }`}
                >
                  ({sentiment.vol_change_ratio >= 1 ? "+" : ""}
                  {((sentiment.vol_change_ratio - 1) * 100).toFixed(0)}%)
                </span>
              </div>

              <div className="flex items-center gap-2 px-2.5 py-1 rounded bg-terminal-surface border border-terminal-border tabular-nums">
                <Flame className="w-3.5 h-3.5 text-amber-400 shrink-0" />
                <span className="text-terminal-muted">情绪温度</span>
                <span className="font-mono font-bold text-slate-100">
                  {sentiment.sentiment_score.toFixed(1)}°
                </span>
                <span
                  className={`px-1.5 py-0.5 rounded text-[11px] font-medium border ${sentimentCycleBadgeClass(
                    sentiment.sentiment_cycle
                  )}`}
                >
                  {sentiment.sentiment_cycle}
                </span>
                <span className="hidden md:inline text-[11px] text-terminal-muted">
                  涨停 {sentiment.limit_up_count} / 炸板 {sentiment.broken_board_rate.toFixed(0)}%
                </span>
              </div>
            </>
          )}

          {/* Data Status & Shanghai Phase */}
          <div className="flex items-center gap-1.5">
            <span
              id="data-status-badge"
              className={`inline-flex items-center gap-1.5 px-2 py-1 rounded border text-[11px] font-mono font-medium ${statusPill}`}
              title={`当前数据源状态: ${dataStatus} | ${overview?.trading_phase_label || ""}`}
            >
              <span className={`w-1.5 h-1.5 rounded-full ${statusDot}`} />
              {dataStatus}
            </span>
            <span
              className="hidden sm:inline-flex items-center gap-1 px-2 py-1 rounded border border-terminal-border bg-terminal-surface text-[11px] font-mono text-slate-300"
              title="强制锁定中国上海时间 (Asia/Shanghai)"
            >
              {wsConnected ? (
                <Wifi className="w-3 h-3 text-emerald-400" />
              ) : (
                <WifiOff className="w-3 h-3 text-slate-500" />
              )}
              {overview?.trading_phase_label || "Asia/Shanghai"}
            </span>
          </div>
        </div>
      </div>

      {/* Row 2: 4-View Navigation + Strategy One-Click Switcher + Stock Search + Tools */}
      <div className="px-3 lg:px-4 py-1.5 flex flex-wrap items-center justify-between gap-2">
        {/* View Nav Tabs */}
        <nav aria-label="核心视图导航" className="flex items-center gap-1">
          <button
            id="nav-workbench"
            type="button"
            onClick={() => onTabChange("workbench")}
            className={`px-3 py-1.5 rounded text-xs font-medium inline-flex items-center gap-1.5 transition ${
              activeTab === "workbench"
                ? "bg-sky-500/20 text-sky-300 border border-sky-500/40"
                : "text-slate-300 hover:bg-terminal-elevated border border-transparent"
            }`}
          >
            <LayoutDashboard className="w-3.5 h-3.5" />
            主研判看板
          </button>
          <button
            id="nav-depth"
            type="button"
            onClick={() => onTabChange("depth")}
            className={`px-3 py-1.5 rounded text-xs font-medium inline-flex items-center gap-1.5 transition ${
              activeTab === "depth"
                ? "bg-sky-500/20 text-sky-300 border border-sky-500/40"
                : "text-slate-300 hover:bg-terminal-elevated border border-transparent"
            }`}
          >
            <Layers className="w-3.5 h-3.5" />
            市场深度
          </button>
          <button
            id="nav-auction"
            type="button"
            onClick={() => onTabChange("auction")}
            className={`px-3 py-1.5 rounded text-xs font-medium inline-flex items-center gap-1.5 transition ${
              activeTab === "auction"
                ? "bg-sky-500/20 text-sky-300 border border-sky-500/40"
                : "text-slate-300 hover:bg-terminal-elevated border border-transparent"
            }`}
          >
            <Radar className="w-3.5 h-3.5" />
            竞价雷达
          </button>
          <button
            id="nav-stats"
            type="button"
            onClick={() => onTabChange("stats")}
            className={`px-3 py-1.5 rounded text-xs font-medium inline-flex items-center gap-1.5 transition ${
              activeTab === "stats"
                ? "bg-sky-500/20 text-sky-300 border border-sky-500/40"
                : "text-slate-300 hover:bg-terminal-elevated border border-transparent"
            }`}
          >
            <BarChart3 className="w-3.5 h-3.5" />
            历史复盘与胜率
          </button>
          <button
            id="nav-sync-modal"
            type="button"
            onClick={onOpenWatchlistSync}
            className="px-3 py-1.5 rounded text-xs font-medium inline-flex items-center gap-1.5 text-slate-300 hover:bg-terminal-elevated border border-transparent transition"
          >
            <FolderSync className="w-3.5 h-3.5 text-amber-400" />
            自选同步
          </button>
          <button
            id="nav-alerts-modal"
            type="button"
            onClick={onOpenAlerts}
            className="px-2.5 py-1.5 rounded text-xs font-medium inline-flex items-center gap-1.5 text-slate-300 hover:bg-terminal-elevated border border-transparent transition"
            title="盘中价格/涨跌幅/量比告警与 Webhook 推送"
          >
            <Bell className="w-3.5 h-3.5 text-amber-400" />
            告警
            {activeAlertCount > 0 && (
              <span className="px-1.5 py-0 rounded-full bg-amber-500/25 border border-amber-500/40 text-amber-300 font-mono text-[10px]">
                {activeAlertCount}
              </span>
            )}
          </button>
        </nav>

        {/* Center/Right: Strategy Switcher + Stock Search + Color Toggle + Settings */}
        <div className="flex flex-wrap items-center gap-2">
          {/* Strategy Preset One-Click Switcher */}
          <div
            role="group"
            aria-label="策略预设一键切换"
            className="flex items-center bg-terminal-bg border border-terminal-border rounded p-0.5"
          >
            {(presets.length > 0
              ? presets
              : [
                  { key: "short_term" as const, short_label: "短线情绪" },
                  { key: "swing_trend" as const, short_label: "中线波段" },
                  { key: "event_driven" as const, short_label: "事件驱动" },
                  { key: "custom" as const, short_label: "自定义" },
                ]
            ).map((p) => (
              <button
                key={p.key}
                id={`strategy-btn-${p.key}`}
                type="button"
                onClick={() => onStrategyChange(p.key)}
                className={`px-2.5 py-1 rounded text-[11px] font-medium transition ${
                  activeStrategy === p.key
                    ? "bg-sky-600 text-white shadow-sm"
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                {p.short_label}
              </button>
            ))}
          </div>

          {/* Fast Stock Search */}
          <div ref={searchWrapRef} className="relative">
            <div className="flex items-center bg-terminal-bg border border-terminal-border rounded px-2 py-1 focus-within:border-sky-400">
              <Search className="w-3.5 h-3.5 text-slate-400 mr-1.5 shrink-0" />
              <input
                id="stock-quick-search"
                type="search"
                value={query}
                onChange={(e) => setQuery(e.target.value.replace(/^\/+/, ""))}
                onFocus={() => results.length > 0 && setOpenSearch(true)}
                onKeyDown={(e) => {
                  if (e.key === "Escape") {
                    setOpenSearch(false);
                    (e.currentTarget as HTMLInputElement).blur();
                    return;
                  }
                  if (e.key === "Enter" && query.trim()) {
                    const m = query.trim().match(/\d{6}/);
                    if (m) {
                      onSelectStock(m[0]);
                      setQuery("");
                      setOpenSearch(false);
                    } else if (results[0]) {
                      onSelectStock(results[0].symbol);
                      setQuery("");
                      setOpenSearch(false);
                    }
                  }
                }}
                placeholder="搜代码/简称 (/快搜 · ↑↓切股)"
                title="快捷键：按 / 聚焦快搜，↑ / ↓ 极速切换自选股，Alt+1 分时，Alt+2 日线，Alt+A 短线提醒"
                className="bg-transparent text-xs text-slate-100 placeholder-slate-500 w-48 focus:outline-none"
              />
            </div>

            {openSearch && results.length > 0 && (
              <div className="absolute right-0 mt-1 w-80 panel shadow-2xl z-50 max-h-72 overflow-y-auto py-1">
                {results.map((item) => (
                  <button
                    key={item.symbol}
                    type="button"
                    onClick={() => {
                      onSelectStock(item.symbol);
                      setQuery("");
                      setOpenSearch(false);
                    }}
                    className="w-full px-3 py-2 text-left hover:bg-terminal-hover flex items-center justify-between gap-2 text-xs"
                  >
                    <div className="flex items-center gap-1.5 min-w-0">
                      <span className="font-mono font-semibold text-sky-300 shrink-0">{item.symbol}</span>
                      <span className="text-slate-100 font-medium truncate">{item.name}</span>
                      {item.asset_type === "etf" && (
                        <span className="text-[10px] font-mono px-1 rounded bg-sky-500/15 text-sky-300 border border-sky-500/30 shrink-0">
                          ETF
                        </span>
                      )}
                    </div>
                    <span className="text-[11px] text-terminal-muted shrink-0">
                      {item.market} · {item.industry || (item.asset_type === "etf" ? "基金" : "A股")}
                    </span>
                  </button>
                ))}
              </div>
            )}
          </div>

          {/* Red-Up / Green-Up Toggle */}
          <button
            id="color-scheme-toggle"
            type="button"
            onClick={onToggleColorScheme}
            title="切换涨跌配色：A股红涨绿跌 / 国际绿涨红跌"
            className="px-2 py-1.5 rounded border border-terminal-border bg-terminal-surface hover:bg-terminal-hover text-[11px] text-slate-300 inline-flex items-center gap-1"
          >
            <Palette className="w-3.5 h-3.5 text-slate-400" />
            {colorScheme === "red_up" ? "红涨绿跌" : "绿涨红跌"}
          </button>

          <button
            id="refresh-all-btn"
            type="button"
            onClick={onRefreshAll}
            disabled={refreshing}
            title="刷新当前市场数据"
            className="p-1.5 rounded border border-terminal-border bg-terminal-surface hover:bg-terminal-hover text-slate-300 disabled:opacity-50"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${refreshing ? "animate-spin text-sky-400" : ""}`} />
          </button>

          <button
            id="open-settings-btn"
            type="button"
            onClick={onOpenSettings}
            title="系统设置与 JSON 配置导出/导入"
            className="p-1.5 rounded border border-terminal-border bg-terminal-surface hover:bg-terminal-hover text-slate-300"
          >
            <Settings className="w-3.5 h-3.5" />
          </button>
        </div>
      </div>
    </header>
  );
}
