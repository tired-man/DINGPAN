"use client";

import { useCallback, useEffect, useState } from "react";
import { AuctionRadar } from "@/components/AuctionRadar";
import { AuthGate } from "@/components/AuthGate";
import { MainWorkbench } from "@/components/MainWorkbench";
import { SettingsModal } from "@/components/SettingsModal";
import { StatsDashboard } from "@/components/StatsDashboard";
import { type ActiveTab, TopStatusBar } from "@/components/TopStatusBar";
import { WatchlistSyncModal } from "@/components/WatchlistSyncModal";
import { apiFetch } from "@/lib/api";
import type {
  AnalysisResult,
  AuctionRadarResponse,
  ColorSchemeMode,
  DimensionWeights,
  KLineResponse,
  MarketOverview,
  NewsItem,
  ReviewNote,
  StrategyPreset,
  StrategyProfileKey,
  WatchlistResponse,
} from "@/lib/types";
import { useLiveWebSocket } from "@/lib/ws";

export default function HomePage() {
  // Auth gate state
  const [authChecked, setAuthChecked] = useState(false);
  const [authenticated, setAuthenticated] = useState(true);

  // Navigation & modals
  const [activeTab, setActiveTab] = useState<ActiveTab>("workbench");
  const [syncModalOpen, setSyncModalOpen] = useState(false);
  const [settingsModalOpen, setSettingsModalOpen] = useState(false);

  // Global user preferences
  const [colorScheme, setColorScheme] = useState<ColorSchemeMode>("red_up");
  const [defaultFeeRate, setDefaultFeeRate] = useState(0.0012);
  const [activeStrategy, setActiveStrategy] = useState<StrategyProfileKey>("short_term");
  const [presets, setPresets] = useState<StrategyPreset[]>([]);
  const [customWeights, setCustomWeights] = useState<DimensionWeights>({
    news: 25,
    sentiment: 25,
    capital: 25,
    technical: 25,
  });

  // Core data states
  const [overview, setOverview] = useState<MarketOverview | null>(null);
  const [watchlist, setWatchlist] = useState<WatchlistResponse | null>(null);
  const [news, setNews] = useState<NewsItem[]>([]);
  const [newsMinImpact, setNewsMinImpact] = useState(1);
  const [newsWatchlistOnly, setNewsWatchlistOnly] = useState(false);

  const [selectedSymbol, setSelectedSymbol] = useState("300750");
  const [klinePeriod, setKlinePeriod] = useState<"daily" | "weekly" | "monthly">("daily");
  const [klineData, setKlineData] = useState<KLineResponse | null>(null);
  const [klineLoading, setKlineLoading] = useState(false);

  const [analysis, setAnalysis] = useState<AnalysisResult | null>(null);
  const [analyzing, setAnalyzing] = useState(false);
  const [notes, setNotes] = useState<ReviewNote[]>([]);

  const [auctionData, setAuctionData] = useState<AuctionRadarResponse | null>(null);
  const [auctionLoading, setAuctionLoading] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [toast, setToast] = useState<string | null>(null);

  const showToast = useCallback((msg: string) => {
    setToast(msg);
    setTimeout(() => {
      setToast((cur) => (cur === msg ? null : cur));
    }, 3500);
  }, []);

  // 1. Check optional APP_ACCESS_PASSWORD gate
  useEffect(() => {
    apiFetch<{ auth_required: boolean; authenticated: boolean }>("/api/auth/status")
      .then((res) => {
        setAuthenticated(!res.auth_required || res.authenticated);
      })
      .catch(() => {
        setAuthenticated(true);
      })
      .finally(() => setAuthChecked(true));
  }, []);

  const loadOverview = useCallback(async (force = false) => {
    const res = await apiFetch<MarketOverview>(`/api/market/overview?force_refresh=${force}`);
    setOverview(res);
  }, []);

  const loadWatchlist = useCallback(async () => {
    const res = await apiFetch<WatchlistResponse>("/api/watchlist");
    setWatchlist(res);
  }, []);

  const loadNews = useCallback(
    async (minImpact = newsMinImpact, wlOnly = newsWatchlistOnly, force = false) => {
      const qs = new URLSearchParams({
        limit: "30",
        min_impact: String(minImpact),
        watchlist_only: String(wlOnly),
        force_refresh: String(force),
      });
      const res = await apiFetch<{ items: NewsItem[] }>(`/api/market/news?${qs.toString()}`);
      setNews(res.items || []);
    },
    [newsMinImpact, newsWatchlistOnly]
  );

  const loadStrategiesAndSettings = useCallback(async () => {
    const [stratRes, setRes] = await Promise.all([
      apiFetch<{
        active_strategy_profile: StrategyProfileKey;
        custom_weights: DimensionWeights;
        presets: StrategyPreset[];
      }>("/api/ai/strategies"),
      apiFetch<{
        preferences: {
          active_strategy_profile: StrategyProfileKey;
          custom_weights: DimensionWeights;
          color_scheme: ColorSchemeMode;
          default_fee_rate: number;
        };
      }>("/api/settings"),
    ]);
    setPresets(stratRes.presets || []);
    setActiveStrategy(setRes.preferences.active_strategy_profile || "short_term");
    if (setRes.preferences.custom_weights) setCustomWeights(setRes.preferences.custom_weights);
    if (setRes.preferences.color_scheme) setColorScheme(setRes.preferences.color_scheme);
    if (typeof setRes.preferences.default_fee_rate === "number") {
      setDefaultFeeRate(setRes.preferences.default_fee_rate);
    }
  }, []);

  const loadKline = useCallback(
    async (sym: string, period: "daily" | "weekly" | "monthly" = klinePeriod) => {
      setKlineLoading(true);
      try {
        const res = await apiFetch<KLineResponse>(
          `/api/market/kline/${encodeURIComponent(sym)}?period=${period}&count=120`
        );
        setKlineData(res);
      } finally {
        setKlineLoading(false);
      }
    },
    [klinePeriod]
  );

  const loadNotes = useCallback(async (sym: string) => {
    const res = await apiFetch<{ items: ReviewNote[] }>(
      `/api/settings/notes?symbol=${encodeURIComponent(sym)}&limit=15`
    );
    setNotes(res.items || []);
  }, []);

  const runAnalysis = useCallback(
    async (
      sym: string,
      overrideProfile?: StrategyProfileKey,
      overrideWeights?: DimensionWeights,
      persist = true
    ) => {
      setAnalyzing(true);
      try {
        const prof = overrideProfile || activeStrategy;
        const res = await apiFetch<AnalysisResult>("/api/ai/analyze", {
          method: "POST",
          body: JSON.stringify({
            symbol: sym,
            strategy_profile: prof,
            custom_weights: prof === "custom" ? overrideWeights || customWeights : undefined,
            persist_signal: persist,
          }),
        });
        setAnalysis(res);
      } finally {
        setAnalyzing(false);
      }
    },
    [activeStrategy, customWeights]
  );

  const loadAuctionRadar = useCallback(async (force = false) => {
    setAuctionLoading(true);
    try {
      const res = await apiFetch<AuctionRadarResponse>(
        `/api/auction/radar?force_refresh=${force}`
      );
      setAuctionData(res);
    } finally {
      setAuctionLoading(false);
    }
  }, []);

  // 2. Initial bootstrap once authenticated
  useEffect(() => {
    if (!authChecked || !authenticated) return;
    Promise.all([
      loadOverview(),
      loadWatchlist(),
      loadNews(1, false),
      loadStrategiesAndSettings(),
    ]).catch((err) => showToast(err instanceof Error ? err.message : "初始化数据加载失败"));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [authChecked, authenticated]);

  // 3. Load K-line, notes, and initial analysis when selectedSymbol or period changes
  useEffect(() => {
    if (!authChecked || !authenticated) return;
    loadKline(selectedSymbol, klinePeriod).catch(() => {});
    loadNotes(selectedSymbol).catch(() => {});
  }, [authChecked, authenticated, selectedSymbol, klinePeriod, loadKline, loadNotes]);

  useEffect(() => {
    if (!authChecked || !authenticated) return;
    runAnalysis(selectedSymbol, activeStrategy, customWeights, false).catch(() => {});
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [authChecked, authenticated, selectedSymbol]);

  // 4. Load auction radar when user switches to Auction tab
  useEffect(() => {
    if (!authChecked || !authenticated) return;
    if (activeTab === "auction" && !auctionData) {
      loadAuctionRadar(false).catch(() => {});
    }
  }, [authChecked, authenticated, activeTab, auctionData, loadAuctionRadar]);

  // 5. Real-time WebSocket stream
  const { connected: wsConnected } = useLiveWebSocket(authChecked && authenticated, (msg) => {
    if (msg.type === "news") {
      loadNews(newsMinImpact, newsWatchlistOnly, false).catch(() => {});
    } else if (msg.type === "sentiment" && msg.data && typeof msg.data === "object") {
      setOverview((prev) =>
        prev
          ? {
              ...prev,
              sentiment: { ...prev.sentiment, ...(msg.data as MarketOverview["sentiment"]) },
            }
          : prev
      );
    } else if (msg.type === "auction_tick" && activeTab === "auction") {
      loadAuctionRadar(false).catch(() => {});
    }
  });

  // Handlers
  async function handleStrategyChange(nextProfile: StrategyProfileKey) {
    setActiveStrategy(nextProfile);
    try {
      await apiFetch("/api/settings", {
        method: "PUT",
        body: JSON.stringify({ active_strategy_profile: nextProfile }),
      });
      await runAnalysis(selectedSymbol, nextProfile, customWeights, true);
      showToast(`已切换策略视角并记录信号流水`);
    } catch (err) {
      showToast(err instanceof Error ? err.message : "切换策略失败");
    }
  }

  async function handleSaveCustomWeights(weights: DimensionWeights) {
    setCustomWeights(weights);
    setActiveStrategy("custom");
    await apiFetch("/api/settings", {
      method: "PUT",
      body: JSON.stringify({
        active_strategy_profile: "custom",
        custom_weights: weights,
      }),
    });
  }

  async function handleColorSchemeChange(next: ColorSchemeMode) {
    setColorScheme(next);
    await apiFetch("/api/settings", {
      method: "PUT",
      body: JSON.stringify({ color_scheme: next }),
    }).catch(() => {});
  }

  async function handleSeedDemoWatchlist() {
    const res = await apiFetch<WatchlistResponse>("/api/watchlist/seed-demo", { method: "POST" });
    setWatchlist(res);
    if (res.items[0]) setSelectedSymbol(res.items[0].symbol);
    showToast("已导入 6 只演示自选股（含 4 只竞价核心监控）");
  }

  async function handleQuickAddWatchlist(sym: string) {
    try {
      await apiFetch("/api/watchlist", {
        method: "POST",
        body: JSON.stringify({ symbol: sym, group_tag: "默认自选" }),
      });
      await loadWatchlist();
      showToast(`已将 ${sym} 加入自选股`);
    } catch (err) {
      showToast(err instanceof Error ? err.message : "添加自选失败");
    }
  }

  async function handleToggleCore(sym: string, nextVal: boolean) {
    try {
      await apiFetch(`/api/watchlist/${encodeURIComponent(sym)}`, {
        method: "PATCH",
        body: JSON.stringify({ is_auction_core: nextVal }),
      });
      await loadWatchlist();
      showToast(nextVal ? `${sym} 已加入竞价核心监控池` : `${sym} 已移出竞价核心池`);
    } catch (err) {
      showToast(err instanceof Error ? err.message : "核心池上限提醒");
    }
  }

  async function handleDeleteWatchlist(sym: string) {
    await apiFetch(`/api/watchlist/${encodeURIComponent(sym)}`, { method: "DELETE" });
    await loadWatchlist();
    showToast(`已移除 ${sym}`);
  }

  async function handleCreateNote(title: string, content: string) {
    await apiFetch("/api/settings/notes", {
      method: "POST",
      body: JSON.stringify({
        symbol: selectedSymbol,
        signal_id: analysis?.signal_id ?? null,
        title,
        content,
        tags: [activeStrategy],
      }),
    });
    await loadNotes(selectedSymbol);
    showToast("复盘笔记已保存");
  }

  async function handleRefreshAll() {
    setRefreshing(true);
    try {
      await Promise.all([
        loadOverview(true),
        loadNews(newsMinImpact, newsWatchlistOnly, true),
        loadKline(selectedSymbol, klinePeriod),
        activeTab === "auction" ? loadAuctionRadar(true) : Promise.resolve(),
      ]);
      showToast("市场数据已刷新");
    } finally {
      setRefreshing(false);
    }
  }

  if (!authChecked) {
    return (
      <div className="min-h-screen bg-terminal-bg flex items-center justify-center text-xs text-terminal-muted">
        正在初始化 DINGPAN 量化终端...
      </div>
    );
  }

  if (!authenticated) {
    return <AuthGate onAuthenticated={() => setAuthenticated(true)} />;
  }

  return (
    <div className="min-h-screen flex flex-col bg-terminal-bg text-terminal-text">
      <TopStatusBar
        overview={overview}
        activeTab={activeTab}
        onTabChange={setActiveTab}
        activeStrategy={activeStrategy}
        presets={presets}
        onStrategyChange={handleStrategyChange}
        colorScheme={colorScheme}
        onToggleColorScheme={() =>
          handleColorSchemeChange(colorScheme === "red_up" ? "green_up" : "red_up")
        }
        wsConnected={wsConnected}
        onSelectStock={(sym) => {
          setSelectedSymbol(sym);
          setActiveTab("workbench");
        }}
        onOpenWatchlistSync={() => setSyncModalOpen(true)}
        onOpenSettings={() => setSettingsModalOpen(true)}
        onRefreshAll={handleRefreshAll}
        refreshing={refreshing}
      />

      {/* Toast Notification */}
      {toast && (
        <div
          role="status"
          className="fixed bottom-11 left-1/2 -translate-x-1/2 z-40 px-4 py-2 rounded-md bg-sky-950/95 border border-sky-500/40 text-sky-200 text-xs shadow-xl"
        >
          {toast}
        </div>
      )}

      {/* Main Content Area */}
      <main className="flex-1 p-3 lg:p-4 max-w-[1920px] w-full mx-auto">
        {activeTab === "workbench" && (
          <MainWorkbench
            selectedSymbol={selectedSymbol}
            onSelectSymbol={setSelectedSymbol}
            watchlist={watchlist}
            news={news}
            newsMinImpact={newsMinImpact}
            newsWatchlistOnly={newsWatchlistOnly}
            onNewsFilterChange={(minImp, wlOnly) => {
              setNewsMinImpact(minImp);
              setNewsWatchlistOnly(wlOnly);
              loadNews(minImp, wlOnly, false).catch(() => {});
            }}
            klineData={klineData}
            klineLoading={klineLoading}
            klinePeriod={klinePeriod}
            onKlinePeriodChange={setKlinePeriod}
            analysis={analysis}
            analyzing={analyzing}
            activeStrategy={activeStrategy}
            presets={presets}
            customWeights={customWeights}
            colorScheme={colorScheme}
            notes={notes}
            onSeedDemoWatchlist={handleSeedDemoWatchlist}
            onOpenWatchlistSync={() => setSyncModalOpen(true)}
            onQuickAddWatchlist={handleQuickAddWatchlist}
            onToggleCore={handleToggleCore}
            onDeleteWatchlist={handleDeleteWatchlist}
            onRunAnalysis={(prof, weights) => runAnalysis(selectedSymbol, prof, weights, true)}
            onSaveCustomWeights={handleSaveCustomWeights}
            onCreateNote={handleCreateNote}
          />
        )}

        {activeTab === "auction" && (
          <AuctionRadar
            data={auctionData}
            loading={auctionLoading}
            colorScheme={colorScheme}
            onRefresh={() => loadAuctionRadar(true)}
            onSelectStock={(sym) => {
              setSelectedSymbol(sym);
              setActiveTab("workbench");
            }}
          />
        )}

        {activeTab === "stats" && (
          <StatsDashboard
            colorScheme={colorScheme}
            defaultFeeRate={defaultFeeRate}
            onSelectStock={(sym) => {
              setSelectedSymbol(sym);
              setActiveTab("workbench");
            }}
          />
        )}
      </main>

      {/* Modals */}
      <WatchlistSyncModal
        open={syncModalOpen}
        onClose={() => setSyncModalOpen(false)}
        onSynced={() => {
          loadWatchlist().catch(() => {});
          showToast("自选股同步已完成");
        }}
      />
      <SettingsModal
        open={settingsModalOpen}
        onClose={() => setSettingsModalOpen(false)}
        colorScheme={colorScheme}
        onChangeColorScheme={handleColorSchemeChange}
        onImported={() => {
          loadWatchlist().catch(() => {});
          loadStrategiesAndSettings().catch(() => {});
          loadNotes(selectedSymbol).catch(() => {});
          showToast("脱敏配置已导入并生效");
        }}
      />

      {/* Persistent Disclaimer Footer */}
      <footer className="border-t border-terminal-border bg-[#080c11] px-4 py-2 text-[11px] text-terminal-muted flex flex-wrap items-center justify-between gap-2">
        <span>
          免责声明：<strong className="text-slate-300">仅供数据分析研究，不构成投资建议</strong>。股市有风险，入市需谨慎。
        </span>
        <span className="font-mono">
          DINGPAN · TZ=Asia/Shanghai · {overview?.shanghai_display || ""}
        </span>
      </footer>
    </div>
  );
}
