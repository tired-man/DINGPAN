"use client";

import { useCallback, useEffect, useState } from "react";
import { AlertsModal } from "@/components/AlertsModal";
import { AuctionRadar } from "@/components/AuctionRadar";
import { AuthGate } from "@/components/AuthGate";
import { MainWorkbench } from "@/components/MainWorkbench";
import { MarketDepthView } from "@/components/MarketDepthView";
import { SettingsModal } from "@/components/SettingsModal";
import { StatsDashboard } from "@/components/StatsDashboard";
import { type ActiveTab, TopStatusBar } from "@/components/TopStatusBar";
import { WatchlistSyncModal } from "@/components/WatchlistSyncModal";
import { apiFetch } from "@/lib/api";
import type {
  AdjustMode,
  AlertEventItem,
  AnalysisResult,
  AuctionRadarResponse,
  BatchQuotesResponse,
  BoardMetrics,
  ChartPeriod,
  ColorSchemeMode,
  DimensionWeights,
  KLineResponse,
  MarketDepthResponse,
  MarketOverview,
  MinuteResponse,
  NewsItem,
  OrderBookData,
  OrderBookResponse,
  PriceAlertRule,
  RealtimeSnapshotResponse,
  ReviewNote,
  ShortTermLiveSignal,
  ShortTermSentinelConfig,
  StrategyPreset,
  StrategyProfileKey,
  WatchlistResponse,
} from "@/lib/types";
import { useLiveWebSocket } from "@/lib/ws";

function playAlertChime(tone: "attack" | "danger" = "attack") {
  try {
    const AudioCtx =
      window.AudioContext ||
      (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!AudioCtx) return;
    const ctx = new AudioCtx();
    const now = ctx.currentTime;
    const playTone = (freq: number, start: number, dur: number, wave: OscillatorType = "sine") => {
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = wave;
      osc.frequency.setValueAtTime(freq, start);
      gain.gain.setValueAtTime(0.001, start);
      gain.gain.exponentialRampToValueAtTime(0.13, start + 0.02);
      gain.gain.exponentialRampToValueAtTime(0.001, start + dur);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start(start);
      osc.stop(start + dur);
    };
    if (tone === "danger") {
      // Urgent descending warning chime for board-break / seal-depleting / rapid-dive
      playTone(740, now, 0.16, "triangle");
      playTone(523.25, now + 0.18, 0.24, "triangle");
    } else {
      // Crisp ascending attack triad for limit-up approach / rocket surge / block buy
      playTone(880, now, 0.12, "sine");
      playTone(1174.66, now + 0.13, 0.14, "sine");
      playTone(1396.91, now + 0.28, 0.18, "sine");
    }
    setTimeout(() => {
      ctx.close().catch(() => {});
    }, 700);
  } catch {
    // ignore autoplay restriction errors
  }
}

export default function HomePage() {
  // Auth gate state
  const [authChecked, setAuthChecked] = useState(false);
  const [authenticated, setAuthenticated] = useState(true);

  // Navigation & modals
  const [activeTab, setActiveTab] = useState<ActiveTab>("workbench");
  const [syncModalOpen, setSyncModalOpen] = useState(false);
  const [alertsModalOpen, setAlertsModalOpen] = useState(false);
  const [alertsInitialTab, setAlertsInitialTab] = useState<"sentinel" | "rules">("sentinel");
  const [settingsModalOpen, setSettingsModalOpen] = useState(false);
  const [activeAlertCount, setActiveAlertCount] = useState(0);
  const [alertSoundEnabled, setAlertSoundEnabled] = useState(true);

  // Short-term intraday radar & sentinel state
  const [shortTermEvents, setShortTermEvents] = useState<AlertEventItem[]>([]);
  const [sentinelConfig, setSentinelConfig] = useState<ShortTermSentinelConfig | null>(null);
  const [scanningShortTerm, setScanningShortTerm] = useState(false);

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
  const [quotesMap, setQuotesMap] = useState<Record<string, OrderBookData>>({});
  const [news, setNews] = useState<NewsItem[]>([]);
  const [newsMinImpact, setNewsMinImpact] = useState(1);
  const [newsWatchlistOnly, setNewsWatchlistOnly] = useState(false);

  const [selectedSymbol, setSelectedSymbol] = useState("300750");
  const [klinePeriod, setKlinePeriod] = useState<ChartPeriod>("minute");
  const [adjustMode, setAdjustMode] = useState<AdjustMode>("qfq");
  const [autoRefresh, setAutoRefresh] = useState(true);
  const [klineData, setKlineData] = useState<KLineResponse | null>(null);
  const [klineLoading, setKlineLoading] = useState(false);
  const [minuteData, setMinuteData] = useState<MinuteResponse | null>(null);
  const [minuteLoading, setMinuteLoading] = useState(false);
  const [orderBook, setOrderBook] = useState<OrderBookResponse | null>(null);
  const [boardMetrics, setBoardMetrics] = useState<BoardMetrics | null>(null);
  const [liveSignals, setLiveSignals] = useState<ShortTermLiveSignal[]>([]);

  const [analysis, setAnalysis] = useState<AnalysisResult | null>(null);
  const [analyzing, setAnalyzing] = useState(false);
  const [notes, setNotes] = useState<ReviewNote[]>([]);

  const [depthData, setDepthData] = useState<MarketDepthResponse | null>(null);
  const [depthLoading, setDepthLoading] = useState(false);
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

  const loadBatchQuotes = useCallback(async (symbols: string[], force = false) => {
    if (!symbols.length) return;
    try {
      const res = await apiFetch<BatchQuotesResponse>("/api/market/quotes/batch", {
        method: "POST",
        body: JSON.stringify({ symbols: symbols.slice(0, 80), force_refresh: force }),
      });
      if (res.items?.length) {
        setQuotesMap((prev) => {
          const next = { ...prev };
          for (const q of res.items) {
            next[q.symbol] = q;
          }
          return next;
        });
      }
    } catch {
      // ignore transient quote error
    }
  }, []);

  const loadWatchlist = useCallback(async () => {
    const res = await apiFetch<WatchlistResponse>("/api/watchlist");
    setWatchlist(res);
    const syms = (res.items || []).map((x) => x.symbol);
    if (syms.length) {
      loadBatchQuotes(syms, false).catch(() => {});
    }
  }, [loadBatchQuotes]);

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
    async (sym: string, period: ChartPeriod = klinePeriod, adj: AdjustMode = adjustMode) => {
      const apiPeriod = period === "minute" ? "daily" : period;
      const isMinBar = apiPeriod === "5m" || apiPeriod === "15m" || apiPeriod === "30m" || apiPeriod === "60m";
      setKlineLoading(true);
      try {
        const res = await apiFetch<KLineResponse>(
          `/api/market/kline/${encodeURIComponent(sym)}?period=${apiPeriod}&adjust=${adj}&count=120&include_flow=${!isMinBar}`
        );
        setKlineData(res);
      } finally {
        setKlineLoading(false);
      }
    },
    [klinePeriod, adjustMode]
  );

  const loadRealtimeSnapshot = useCallback(async (sym: string, silent = false, force = false) => {
    if (!silent) setMinuteLoading(true);
    try {
      const snap = await apiFetch<RealtimeSnapshotResponse>(
        `/api/market/snapshot/${encodeURIComponent(sym)}?force_refresh=${force}`
      );
      setMinuteData(snap.minute);
      setOrderBook(snap.orderbook);
      setBoardMetrics(snap.board_metrics);
      setLiveSignals(snap.live_signals || []);
      if (snap.orderbook?.book?.price > 0) {
        setQuotesMap((prev) => ({ ...prev, [sym]: snap.orderbook.book }));
      }
    } finally {
      if (!silent) setMinuteLoading(false);
    }
  }, []);

  const loadNotes = useCallback(async (sym: string) => {
    const res = await apiFetch<{ items: ReviewNote[] }>(
      `/api/settings/notes?symbol=${encodeURIComponent(sym)}&limit=15`
    );
    setNotes(res.items || []);
  }, []);

  const loadLatestBaseline = useCallback(
    async (sym: string, profile?: StrategyProfileKey) => {
      const prof = profile || activeStrategy;
      try {
        const res = await apiFetch<AnalysisResult>(
          `/api/ai/signals/latest?symbol=${encodeURIComponent(sym)}&strategy_profile=${encodeURIComponent(prof)}`
        );
        setAnalysis(res);
      } catch {
        // ignore transient error
      }
    },
    [activeStrategy]
  );

  const runAnalysis = useCallback(
    async (
      sym: string,
      overrideProfile?: StrategyProfileKey,
      overrideWeights?: DimensionWeights,
      persist = true,
      allowLlm = true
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
            allow_llm: allowLlm,
          }),
        });
        setAnalysis(res);
      } finally {
        setAnalyzing(false);
      }
    },
    [activeStrategy, customWeights]
  );

  const loadMarketDepth = useCallback(async (force = false) => {
    setDepthLoading(true);
    try {
      const res = await apiFetch<MarketDepthResponse>(
        `/api/market/depth?force_refresh=${force}`
      );
      setDepthData(res);
    } finally {
      setDepthLoading(false);
    }
  }, []);

  const loadAlertsAndShortTermFeed = useCallback(async () => {
    try {
      const res = await apiFetch<{
        rules: PriceAlertRule[];
        events: AlertEventItem[];
        sentinel?: ShortTermSentinelConfig;
      }>("/api/alerts");
      setActiveAlertCount((res.rules || []).filter((r) => r.enabled).length);
      if (res.sentinel) setSentinelConfig(res.sentinel);
      setShortTermEvents((res.events || []).filter((e) => e.alert_type !== "test"));
    } catch {
      // ignore
    }
  }, []);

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
      loadAlertsAndShortTermFeed(),
    ]).catch((err) => showToast(err instanceof Error ? err.message : "初始化数据加载失败"));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [authChecked, authenticated]);

  // 3. Prioritize single coalesced /api/market/snapshot on symbol change; defer daily K-line by 180ms when in minute mode
  useEffect(() => {
    if (!authChecked || !authenticated) return;
    if (klinePeriod === "minute") {
      const timer = setTimeout(() => {
        loadKline(selectedSymbol, "minute", adjustMode).catch(() => {});
      }, 180);
      return () => clearTimeout(timer);
    }
    loadKline(selectedSymbol, klinePeriod, adjustMode).catch(() => {});
  }, [authChecked, authenticated, selectedSymbol, klinePeriod, adjustMode, loadKline]);

  useEffect(() => {
    if (!authChecked || !authenticated) return;
    loadRealtimeSnapshot(selectedSymbol, false).catch(() => {});
    loadNotes(selectedSymbol).catch(() => {});
    loadLatestBaseline(selectedSymbol, activeStrategy).catch(() => {});
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [authChecked, authenticated, selectedSymbol]);

  // 3b. Intraday 8-second auto-refresh using single coalesced snapshot + watchlist batch quotes
  useEffect(() => {
    if (!authChecked || !authenticated || !autoRefresh || activeTab !== "workbench") return;
    const timer = setInterval(() => {
      if (typeof document !== "undefined" && document.visibilityState === "hidden") return;
      loadRealtimeSnapshot(selectedSymbol, true).catch(() => {});
      const syms = (watchlist?.items || []).map((x) => x.symbol);
      if (syms.length) {
        loadBatchQuotes(syms, false).catch(() => {});
      }
    }, 8000);
    return () => clearInterval(timer);
  }, [
    authChecked,
    authenticated,
    autoRefresh,
    activeTab,
    selectedSymbol,
    watchlist,
    loadRealtimeSnapshot,
    loadBatchQuotes,
  ]);

  // 4. Load auction radar or market depth when user switches tabs
  useEffect(() => {
    if (!authChecked || !authenticated) return;
    if (activeTab === "auction" && !auctionData) {
      loadAuctionRadar(false).catch(() => {});
    } else if (activeTab === "depth" && !depthData) {
      loadMarketDepth(false).catch(() => {});
    }
  }, [authChecked, authenticated, activeTab, auctionData, depthData, loadAuctionRadar, loadMarketDepth]);

  // 4b. Global Trading Hotkeys (/ quick search, ArrowUp/ArrowDown switch watchlist stock, Alt+1/2/3/A)
  useEffect(() => {
    if (!authChecked || !authenticated) return;
    function onKeyDown(e: KeyboardEvent) {
      if (syncModalOpen || alertsModalOpen || settingsModalOpen) return;
      const target = e.target as HTMLElement | null;
      const tag = target?.tagName?.toLowerCase();
      const isTyping =
        tag === "input" || tag === "textarea" || tag === "select" || target?.isContentEditable;

      if (!isTyping && e.key === "/") {
        e.preventDefault();
        const searchEl = document.getElementById("stock-quick-search") as HTMLInputElement | null;
        searchEl?.focus();
        return;
      }

      if (!isTyping && (e.key === "ArrowDown" || e.key === "ArrowUp")) {
        const items = watchlist?.items || [];
        if (items.length >= 2) {
          e.preventDefault();
          const curIdx = items.findIndex((w) => w.symbol === selectedSymbol);
          const nextIdx =
            e.key === "ArrowDown"
              ? (curIdx + 1) % items.length
              : (curIdx - 1 + items.length) % items.length;
          setSelectedSymbol(items[nextIdx].symbol);
          setActiveTab("workbench");
        }
        return;
      }

      if (e.altKey) {
        if (e.key === "1") {
          e.preventDefault();
          setActiveTab("workbench");
          setKlinePeriod("minute");
        } else if (e.key === "2") {
          e.preventDefault();
          setActiveTab("workbench");
          setKlinePeriod("daily");
        } else if (e.key === "3") {
          e.preventDefault();
          setActiveTab("depth");
        } else if (e.key.toLowerCase() === "a") {
          e.preventDefault();
          setAlertsInitialTab("sentinel");
          setAlertsModalOpen(true);
        }
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [
    authChecked,
    authenticated,
    syncModalOpen,
    alertsModalOpen,
    settingsModalOpen,
    watchlist,
    selectedSymbol,
  ]);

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
    } else if (msg.type === "price_alert" && msg.data && typeof msg.data === "object") {
      const ev = msg.data as AlertEventItem;
      if (ev.alert_type !== "test") {
        setShortTermEvents((prev) => {
          const deduped = prev.filter((x) => x.id !== ev.id);
          return [ev, ...deduped].slice(0, 40);
        });
      }
      const isDanger =
        ev.tone === "danger" ||
        ev.direction === "bearish" ||
        ["board_broken", "seal_depleting", "rapid_dive", "vwap_breakdown", "block_sell", "price_below", "pct_below"].includes(
          ev.alert_type
        );
      showToast(`${isDanger ? "⚠️" : "⚡"} ${ev.message || `${ev.name}(${ev.symbol})`}`);
      if (alertSoundEnabled) {
        playAlertChime(isDanger ? "danger" : "attack");
      }
      if (
        typeof window !== "undefined" &&
        "Notification" in window &&
        Notification.permission === "granted"
      ) {
        try {
          new Notification(`DINGPAN 短线提醒 · ${ev.name || ev.symbol}`, {
            body: ev.message,
          });
        } catch {
          // ignore notification error
        }
      }
    }
  });

  // Handlers
  async function handleScanShortTerm() {
    setScanningShortTerm(true);
    try {
      const res = await apiFetch<{
        scanned_count: number;
        short_term_triggered: number;
        rule_triggered: number;
        items: AlertEventItem[];
      }>("/api/alerts/short-term/scan", { method: "POST" });
      if (res.items) setShortTermEvents(res.items);
      const total = (res.short_term_triggered || 0) + (res.rule_triggered || 0);
      showToast(
        total > 0
          ? `扫描 ${res.scanned_count} 只自选：捕捉到 ${total} 条短线盘口信号`
          : `已扫描 ${res.scanned_count} 只自选股：盘口平稳无新增异动`
      );
    } catch (err) {
      showToast(err instanceof Error ? err.message : "短线扫描失败");
    } finally {
      setScanningShortTerm(false);
    }
  }

  async function handleToggleSentinel(nextEnabled: boolean) {
    try {
      const res = await apiFetch<{ sentinel: ShortTermSentinelConfig }>(
        "/api/alerts/short-term/config",
        {
          method: "PUT",
          body: JSON.stringify({ enabled: nextEnabled }),
        }
      );
      setSentinelConfig(res.sentinel);
      showToast(nextEnabled ? "已开启自选短线盘口自动哨兵" : "已暂停自选短线自动哨兵");
    } catch (err) {
      showToast(err instanceof Error ? err.message : "更新短线哨兵失败");
    }
  }

  async function handleStrategyChange(nextProfile: StrategyProfileKey) {
    setActiveStrategy(nextProfile);
    try {
      await apiFetch("/api/settings", {
        method: "PUT",
        body: JSON.stringify({ active_strategy_profile: nextProfile }),
      });
      await runAnalysis(selectedSymbol, nextProfile, customWeights, false, false);
      showToast(`已切换策略视角（点击“立即推演”可发起大模型深度研判）`);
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
    const syms = (res.items || []).map((x) => x.symbol);
    if (syms.length) loadBatchQuotes(syms, false).catch(() => {});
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
      const syms = (watchlist?.items || []).map((x) => x.symbol);
      await Promise.all([
        loadOverview(true),
        loadNews(newsMinImpact, newsWatchlistOnly, true),
        loadKline(selectedSymbol, klinePeriod, adjustMode),
        loadRealtimeSnapshot(selectedSymbol, true, true),
        syms.length ? loadBatchQuotes(syms, true) : Promise.resolve(),
        activeTab === "depth" ? loadMarketDepth(true) : Promise.resolve(),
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

  const currentSymbolPrice =
    orderBook?.book?.price ??
    quotesMap[selectedSymbol]?.price ??
    klineData?.bars?.[klineData.bars.length - 1]?.close;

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
        onOpenAlerts={() => {
          setAlertsInitialTab("sentinel");
          setAlertsModalOpen(true);
        }}
        activeAlertCount={activeAlertCount}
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
            quotesMap={quotesMap}
            news={news}
            newsMinImpact={newsMinImpact}
            newsWatchlistOnly={newsWatchlistOnly}
            onNewsFilterChange={(minImp, wlOnly) => {
              setNewsMinImpact(minImp);
              setNewsWatchlistOnly(wlOnly);
              loadNews(minImp, wlOnly, false).catch(() => {});
            }}
            shortTermEvents={shortTermEvents}
            sentinelConfig={sentinelConfig}
            scanningShortTerm={scanningShortTerm}
            onScanShortTerm={handleScanShortTerm}
            onToggleSentinel={handleToggleSentinel}
            onOpenSentinelSettings={() => {
              setAlertsInitialTab("sentinel");
              setAlertsModalOpen(true);
            }}
            klineData={klineData}
            minuteData={minuteData}
            orderBook={orderBook}
            boardMetrics={boardMetrics}
            liveSignals={liveSignals}
            klineLoading={klineLoading}
            minuteLoading={minuteLoading}
            klinePeriod={klinePeriod}
            adjustMode={adjustMode}
            autoRefresh={autoRefresh}
            onKlinePeriodChange={setKlinePeriod}
            onAdjustModeChange={setAdjustMode}
            onToggleAutoRefresh={() => setAutoRefresh((v) => !v)}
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
            onRunAnalysis={(prof, weights) => runAnalysis(selectedSymbol, prof, weights, true, true)}
            onSaveCustomWeights={handleSaveCustomWeights}
            onCreateNote={handleCreateNote}
            onOpenAlertForSymbol={() => {
              setAlertsInitialTab("rules");
              setAlertsModalOpen(true);
            }}
          />
        )}

        {activeTab === "depth" && (
          <MarketDepthView
            data={depthData}
            loading={depthLoading}
            colorScheme={colorScheme}
            onRefresh={() => loadMarketDepth(true)}
            onSelectStock={(sym) => {
              setSelectedSymbol(sym);
              setActiveTab("workbench");
            }}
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
      <AlertsModal
        open={alertsModalOpen}
        initialTab={alertsInitialTab}
        onClose={() => setAlertsModalOpen(false)}
        defaultSymbol={selectedSymbol}
        defaultPrice={currentSymbolPrice}
        soundEnabled={alertSoundEnabled}
        onToggleSound={() => setAlertSoundEnabled((v) => !v)}
        onRulesChanged={setActiveAlertCount}
        onSentinelChanged={setSentinelConfig}
        onEventsUpdated={setShortTermEvents}
        onNotifyToast={showToast}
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
