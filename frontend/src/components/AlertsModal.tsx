"use client";

import { useCallback, useEffect, useState } from "react";
import {
  Bell,
  BellRing,
  CheckCircle2,
  Play,
  Plus,
  Radar,
  Save,
  Send,
  Trash2,
  Volume2,
  VolumeX,
  X,
  Zap,
} from "lucide-react";
import { apiFetch } from "@/lib/api";
import type {
  AlertEventItem,
  PriceAlertRule,
  ShortTermSentinelConfig,
  ShortTermSignalCatalogItem,
} from "@/lib/types";

interface AlertsModalProps {
  open: boolean;
  initialTab?: "sentinel" | "rules";
  onClose: () => void;
  defaultSymbol: string;
  defaultPrice?: number;
  soundEnabled: boolean;
  onToggleSound: () => void;
  onRulesChanged: (activeCount: number) => void;
  onSentinelChanged?: (cfg: ShortTermSentinelConfig) => void;
  onEventsUpdated?: (events: AlertEventItem[]) => void;
  onNotifyToast: (msg: string) => void;
}

const ALERT_TYPE_OPTIONS: { value: string; label: string; unit: string; hint: string; defaultTh?: string }[] = [
  { value: "approaching_limit_up", label: "🔥 冲击涨停 (距涨停≤)", unit: "%", hint: "距精确涨停价小于等于该百分比时提醒（默认 1.5%）", defaultTh: "1.5" },
  { value: "limit_up_sealed", label: "🔒 涨停封板提醒", unit: "元", hint: "标的触及涨停并封板时立即提醒（阈值填 0 即可）", defaultTh: "0" },
  { value: "seal_depleting", label: "⚠️ 涨停封单不足预警 (<)", unit: "万", hint: "涨停状态下买一封单低于该金额（万元）时预警撤单炸板风险", defaultTh: "1500" },
  { value: "board_broken", label: "💥 涨停炸板逃生预警", unit: "元", hint: "当日摸板后打开涨停板回落时立即紧急提醒（阈值填 0 即可）", defaultTh: "0" },
  { value: "block_buy", label: "⚡ 主力大单主买 (≥)", unit: "万", hint: "逐笔出现大于等于该金额（万元）的主动外盘扫货时提醒", defaultTh: "100" },
  { value: "price_above", label: "价格上破 (≥)", unit: "元", hint: "现价高于等于目标价时提醒" },
  { value: "price_below", label: "价格跌破 (≤)", unit: "元", hint: "现价低于等于止损/预警价时提醒" },
  { value: "pct_above", label: "涨幅达标 (≥)", unit: "%", hint: "日内涨幅达到阈值（如 5 表示 +5%）", defaultTh: "5" },
  { value: "pct_below", label: "跌幅预警 (≤)", unit: "%", hint: "日内跌幅触发阈值（如 -3 表示 -3%）", defaultTh: "-3" },
  { value: "vol_ratio_above", label: "量比异动 (≥)", unit: "倍", hint: "量比放大超过阈值（如 2.5）", defaultTh: "2.5" },
];

const DEFAULT_CATALOG: ShortTermSignalCatalogItem[] = [
  { key: "approaching_limit_up", label: "冲击涨停", direction: "bullish", tone: "attack", badge: "冲板" },
  { key: "limit_up_sealed", label: "涨停封板", direction: "bullish", tone: "attack", badge: "封板" },
  { key: "seal_depleting", label: "封单不足预警", direction: "bearish", tone: "danger", badge: "撤单" },
  { key: "board_broken", label: "涨停炸板", direction: "bearish", tone: "danger", badge: "炸板" },
  { key: "limit_down_pry", label: "跌停撬板", direction: "bullish", tone: "attack", badge: "撬板" },
  { key: "rocket_surge", label: "火箭发射(急拉)", direction: "bullish", tone: "attack", badge: "急拉" },
  { key: "rapid_dive", label: "高台跳水(急跌)", direction: "bearish", tone: "danger", badge: "跳水" },
  { key: "vwap_breakout", label: "放量上穿均线", direction: "bullish", tone: "attack", badge: "强承接" },
  { key: "vwap_breakdown", label: "跌破分时均线", direction: "bearish", tone: "danger", badge: "破均线" },
  { key: "block_buy", label: "主力大单主买", direction: "bullish", tone: "attack", badge: "主买" },
  { key: "block_sell", label: "主力大单主卖", direction: "bearish", tone: "danger", badge: "主卖" },
];

export function AlertsModal({
  open,
  initialTab = "sentinel",
  onClose,
  defaultSymbol,
  defaultPrice,
  soundEnabled,
  onToggleSound,
  onRulesChanged,
  onSentinelChanged,
  onEventsUpdated,
  onNotifyToast,
}: AlertsModalProps) {
  const [tab, setTab] = useState<"sentinel" | "rules">(initialTab);
  const [rules, setRules] = useState<PriceAlertRule[]>([]);
  const [events, setEvents] = useState<AlertEventItem[]>([]);
  const [webhooks, setWebhooks] = useState<Record<string, boolean>>({});
  const [catalog, setCatalog] = useState<ShortTermSignalCatalogItem[]>(DEFAULT_CATALOG);
  const [sentinel, setSentinel] = useState<ShortTermSentinelConfig>({
    enabled: true,
    scope: "watchlist",
    enabled_types: DEFAULT_CATALOG.map((x) => x.key),
    surge_threshold_pct: 2.2,
    block_order_wan: 100,
    seal_warn_wan: 1500,
    cooldown_minutes: 10,
    push_web: true,
    push_webhook: false,
  });
  const [savingSentinel, setSavingSentinel] = useState(false);
  const [loading, setLoading] = useState(false);

  // Single-stock rule create form
  const [symbol, setSymbol] = useState(defaultSymbol);
  const [alertType, setAlertType] = useState("price_above");
  const [threshold, setThreshold] = useState("");
  const [cooldown, setCooldown] = useState("15");
  const [note, setNote] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [testing, setTesting] = useState(false);
  const [evaluating, setEvaluating] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadAlerts = useCallback(async () => {
    setLoading(true);
    try {
      const res = await apiFetch<{
        rules: PriceAlertRule[];
        events: AlertEventItem[];
        webhooks: Record<string, boolean>;
        sentinel?: ShortTermSentinelConfig;
        signal_catalog?: ShortTermSignalCatalogItem[];
      }>("/api/alerts");
      setRules(res.rules || []);
      setEvents(res.events || []);
      setWebhooks(res.webhooks || {});
      if (res.sentinel) {
        setSentinel(res.sentinel);
        onSentinelChanged?.(res.sentinel);
      }
      if (res.signal_catalog?.length) {
        setCatalog(res.signal_catalog);
      }
      onEventsUpdated?.((res.events || []).filter((e) => e.alert_type !== "test"));
      onRulesChanged((res.rules || []).filter((r) => r.enabled).length);
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载告警失败");
    } finally {
      setLoading(false);
    }
  }, [onRulesChanged, onSentinelChanged, onEventsUpdated]);

  useEffect(() => {
    if (!open) return;
    setTab(initialTab);
  }, [open, initialTab]);

  useEffect(() => {
    if (!open) return;
    setSymbol(defaultSymbol);
    const opt = ALERT_TYPE_OPTIONS.find((o) => o.value === alertType);
    if (defaultPrice && defaultPrice > 0 && alertType.startsWith("price_")) {
      const suggested =
        alertType === "price_above" ? defaultPrice * 1.03 : defaultPrice * 0.97;
      setThreshold(suggested.toFixed(defaultPrice < 10 ? 3 : 2));
    } else if (opt?.defaultTh !== undefined) {
      setThreshold(opt.defaultTh);
    }
    setError(null);
    loadAlerts();
  }, [open, defaultSymbol, defaultPrice, alertType, loadAlerts]);

  if (!open) return null;

  async function handleSaveSentinel() {
    setSavingSentinel(true);
    setError(null);
    try {
      const res = await apiFetch<{ sentinel: ShortTermSentinelConfig }>("/api/alerts/short-term/config", {
        method: "PUT",
        body: JSON.stringify(sentinel),
      });
      setSentinel(res.sentinel);
      onSentinelChanged?.(res.sentinel);
      onNotifyToast("短线自动盯盘哨兵设置已保存");
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存哨兵配置失败");
    } finally {
      setSavingSentinel(false);
    }
  }

  function toggleSentinelType(key: string) {
    setSentinel((prev) => {
      const exists = prev.enabled_types.includes(key);
      const next = exists
        ? prev.enabled_types.filter((x) => x !== key)
        : [...prev.enabled_types, key];
      return { ...prev, enabled_types: next };
    });
  }

  async function handleCreate(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    const numVal = Number(threshold === "" ? "0" : threshold);
    if (!/^\d{6}$/.test(symbol.trim())) {
      setError("请输入 6 位股票/ETF 代码");
      return;
    }
    if (!Number.isFinite(numVal)) {
      setError("请输入合法的触发阈值");
      return;
    }
    setSubmitting(true);
    try {
      await apiFetch("/api/alerts", {
        method: "POST",
        body: JSON.stringify({
          symbol: symbol.trim(),
          alert_type: alertType,
          threshold: numVal,
          cooldown_minutes: Math.max(1, Number(cooldown) || 15),
          channels: ["web", "webhook"],
          note: note.trim(),
        }),
      });
      setNote("");
      await loadAlerts();
      onNotifyToast(`已创建 ${symbol.trim()} 盘中监控规则`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "创建告警失败");
    } finally {
      setSubmitting(false);
    }
  }

  async function handleToggle(rule: PriceAlertRule) {
    try {
      await apiFetch(`/api/alerts/${rule.id}`, {
        method: "PATCH",
        body: JSON.stringify({ enabled: !rule.enabled }),
      });
      await loadAlerts();
    } catch (err) {
      setError(err instanceof Error ? err.message : "更新告警状态失败");
    }
  }

  async function handleDelete(id: number) {
    try {
      await apiFetch(`/api/alerts/${id}`, { method: "DELETE" });
      await loadAlerts();
      onNotifyToast("告警规则已删除");
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除失败");
    }
  }

  async function handleTestPush() {
    setTesting(true);
    setError(null);
    try {
      const res = await apiFetch<{ ok: boolean; channels_notified: string[] }>("/api/alerts/test", {
        method: "POST",
      });
      await loadAlerts();
      onNotifyToast(`测试推送已发送（通道: ${res.channels_notified.join(", ")}）`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "测试推送失败");
    } finally {
      setTesting(false);
    }
  }

  async function handleEvaluateNow() {
    setEvaluating(true);
    setError(null);
    try {
      const res = await apiFetch<{
        scanned_count: number;
        short_term_triggered: number;
        rule_triggered: number;
      }>("/api/alerts/short-term/scan", {
        method: "POST",
      });
      await loadAlerts();
      const total = (res.short_term_triggered || 0) + (res.rule_triggered || 0);
      onNotifyToast(
        total > 0
          ? `扫描 ${res.scanned_count} 只自选完成：触发 ${total} 条短线/价格提醒`
          : `已扫描 ${res.scanned_count} 只自选股：当前暂无新增触发`
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "检测失败");
    } finally {
      setEvaluating(false);
    }
  }

  async function requestDesktopPermission() {
    if (typeof window === "undefined" || !("Notification" in window)) {
      onNotifyToast("当前浏览器不支持桌面通知");
      return;
    }
    const perm = await Notification.requestPermission();
    onNotifyToast(perm === "granted" ? "已开启浏览器桌面通知" : "桌面通知未授权");
  }

  const currentTypeOpt = ALERT_TYPE_OPTIONS.find((o) => o.value === alertType) || ALERT_TYPE_OPTIONS[0];

  return (
    <div
      className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-center justify-center p-3"
      role="dialog"
      aria-modal="true"
      aria-label="盘中短线哨兵与价格告警中心"
    >
      <div className="panel w-full max-w-3xl max-h-[90vh] flex flex-col shadow-2xl">
        {/* Header */}
        <div className="px-4 py-3 border-b border-terminal-border flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-3">
            <div className="flex items-center gap-2">
              <BellRing className="w-4 h-4 text-amber-400" />
              <h2 className="text-sm font-semibold text-slate-100">短线异动哨兵 & 盘中告警中心</h2>
            </div>

            {/* Mode Switch Tabs */}
            <div className="flex items-center bg-terminal-bg border border-terminal-border rounded p-0.5 text-xs">
              <button
                id="alerts-tab-sentinel"
                type="button"
                onClick={() => setTab("sentinel")}
                className={`px-2.5 py-1 rounded font-medium inline-flex items-center gap-1 transition ${
                  tab === "sentinel" ? "bg-sky-600 text-white" : "text-slate-400 hover:text-slate-200"
                }`}
              >
                <Zap className="w-3 h-3" />
                自选短线自动哨兵
              </button>
              <button
                id="alerts-tab-rules"
                type="button"
                onClick={() => setTab("rules")}
                className={`px-2.5 py-1 rounded font-medium inline-flex items-center gap-1 transition ${
                  tab === "rules" ? "bg-sky-600 text-white" : "text-slate-400 hover:text-slate-200"
                }`}
              >
                <Bell className="w-3 h-3" />
                单股定点规则 ({rules.length})
              </button>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={onToggleSound}
              className="px-2 py-1 rounded border border-terminal-border bg-terminal-bg text-[11px] text-slate-300 hover:bg-terminal-hover inline-flex items-center gap-1"
              title="切换浏览器双音阶提示音（进攻上扬音 / 炸板跳水警报音）"
            >
              {soundEnabled ? (
                <Volume2 className="w-3.5 h-3.5 text-emerald-400" />
              ) : (
                <VolumeX className="w-3.5 h-3.5 text-slate-500" />
              )}
              {soundEnabled ? "声音开" : "已静音"}
            </button>
            <button
              type="button"
              onClick={requestDesktopPermission}
              className="px-2 py-1 rounded border border-terminal-border bg-terminal-bg text-[11px] text-slate-300 hover:bg-terminal-hover"
            >
              桌面通知权限
            </button>
            <button
              type="button"
              onClick={onClose}
              className="p-1 rounded hover:bg-terminal-hover text-slate-400 hover:text-slate-100"
              aria-label="关闭告警中心"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
        </div>

        {/* Body */}
        <div className="p-4 overflow-y-auto space-y-4">
          {/* Webhook Channels Status + Action Bar */}
          <div className="flex flex-wrap items-center justify-between gap-2 p-2.5 rounded bg-terminal-bg border border-terminal-border text-[11px]">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="text-terminal-muted">已配置推送通道：</span>
              <span className="px-1.5 py-0.5 rounded bg-emerald-500/15 text-emerald-300 border border-emerald-500/30">
                Web 弹窗/双音阶提示音
              </span>
              {(["wechat", "feishu", "telegram", "generic"] as const).map((ch) => {
                const labelMap = {
                  wechat: "企业微信",
                  feishu: "飞书",
                  telegram: "Telegram",
                  generic: "通用 Webhook",
                };
                const active = Boolean(webhooks[ch]);
                return (
                  <span
                    key={ch}
                    className={`px-1.5 py-0.5 rounded border ${
                      active
                        ? "bg-sky-500/15 text-sky-300 border-sky-500/30"
                        : "bg-terminal-surface text-slate-500 border-terminal-border"
                    }`}
                  >
                    {labelMap[ch]} {active ? "已启用" : "未配置"}
                  </span>
                );
              })}
            </div>
            <div className="flex items-center gap-1.5">
              <button
                id="alert-evaluate-now-btn"
                type="button"
                onClick={handleEvaluateNow}
                disabled={evaluating}
                className="px-2 py-1 rounded bg-terminal-surface border border-terminal-border hover:bg-terminal-hover text-slate-200 inline-flex items-center gap-1 disabled:opacity-50"
              >
                <Play className="w-3 h-3 text-sky-400" />
                {evaluating ? "扫描中..." : "立即全池扫描"}
              </button>
              <button
                id="alert-test-push-btn"
                type="button"
                onClick={handleTestPush}
                disabled={testing}
                className="px-2 py-1 rounded bg-amber-500/15 border border-amber-500/40 hover:bg-amber-500/25 text-amber-200 inline-flex items-center gap-1 disabled:opacity-50"
              >
                <Send className="w-3 h-3" />
                {testing ? "发送中..." : "测试推送"}
              </button>
            </div>
          </div>

          {error && (
            <div role="alert" className="px-3 py-2 rounded bg-rose-500/15 border border-rose-500/40 text-xs text-rose-200">
              {error}
            </div>
          )}

          {tab === "sentinel" ? (
            /* TAB 1: Global Watchlist Short-Term Auto-Sentinel */
            <div className="p-3.5 rounded bg-terminal-bg border border-terminal-border space-y-3.5 text-xs">
              <div className="flex flex-wrap items-center justify-between gap-2 pb-2.5 border-b border-[#18212d]">
                <div>
                  <div className="font-semibold text-slate-100 flex items-center gap-1.5">
                    <Radar className="w-4 h-4 text-sky-400" />
                    自选池盘中短线自动盯盘（无需逐股手填价格）
                  </div>
                  <p className="text-[11px] text-terminal-muted mt-0.5">
                    交易时段每 30 秒自动扫描全部自选股五档盘口、涨跌停封单与分时速率，捕捉打板机会与炸板跳水风险。
                  </p>
                </div>
                <label className="inline-flex items-center gap-2 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={sentinel.enabled}
                    onChange={(e) => setSentinel((s) => ({ ...s, enabled: e.target.checked }))}
                    className="accent-sky-500"
                  />
                  <span className={sentinel.enabled ? "text-emerald-300 font-semibold" : "text-slate-400"}>
                    {sentinel.enabled ? "已开启自动盯盘" : "已暂停"}
                  </span>
                </label>
              </div>

              {/* Scope & Thresholds */}
              <div className="grid grid-cols-2 sm:grid-cols-5 gap-2.5">
                <div>
                  <label className="block text-[11px] text-terminal-muted mb-1">监控股票池范围</label>
                  <select
                    value={sentinel.scope}
                    onChange={(e) =>
                      setSentinel((s) => ({ ...s, scope: e.target.value as "watchlist" | "core" }))
                    }
                    className="w-full bg-terminal-surface border border-terminal-border rounded px-2 py-1.5 text-xs text-slate-100"
                  >
                    <option value="watchlist">全部自选股</option>
                    <option value="core">仅 ★竞价核心池</option>
                  </select>
                </div>
                <div>
                  <label className="block text-[11px] text-terminal-muted mb-1">3分钟急拉/跳水(%)</label>
                  <input
                    type="number"
                    step="0.1"
                    min="0.8"
                    max="9.5"
                    value={sentinel.surge_threshold_pct}
                    onChange={(e) =>
                      setSentinel((s) => ({ ...s, surge_threshold_pct: Number(e.target.value) || 2.2 }))
                    }
                    className="w-full bg-terminal-surface border border-terminal-border rounded px-2 py-1.5 text-xs font-mono text-slate-100"
                  />
                </div>
                <div>
                  <label className="block text-[11px] text-terminal-muted mb-1">主力大单门槛(万)</label>
                  <input
                    type="number"
                    step="10"
                    min="20"
                    value={sentinel.block_order_wan}
                    onChange={(e) =>
                      setSentinel((s) => ({ ...s, block_order_wan: Number(e.target.value) || 100 }))
                    }
                    className="w-full bg-terminal-surface border border-terminal-border rounded px-2 py-1.5 text-xs font-mono text-slate-100"
                  />
                </div>
                <div>
                  <label className="block text-[11px] text-terminal-muted mb-1">封单预警线(万)</label>
                  <input
                    type="number"
                    step="100"
                    min="100"
                    value={sentinel.seal_warn_wan}
                    onChange={(e) =>
                      setSentinel((s) => ({ ...s, seal_warn_wan: Number(e.target.value) || 1500 }))
                    }
                    className="w-full bg-terminal-surface border border-terminal-border rounded px-2 py-1.5 text-xs font-mono text-slate-100"
                  />
                </div>
                <div>
                  <label className="block text-[11px] text-terminal-muted mb-1">同信号冷却(分钟)</label>
                  <input
                    type="number"
                    min="1"
                    max="240"
                    value={sentinel.cooldown_minutes}
                    onChange={(e) =>
                      setSentinel((s) => ({ ...s, cooldown_minutes: Number(e.target.value) || 10 }))
                    }
                    className="w-full bg-terminal-surface border border-terminal-border rounded px-2 py-1.5 text-xs font-mono text-slate-100"
                  />
                </div>
              </div>

              {/* Signal Type Checkboxes */}
              <div>
                <div className="text-[11px] text-terminal-muted mb-1.5">启用监控的短线盘口信号（点击切换）：</div>
                <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 gap-1.5">
                  {catalog.map((item) => {
                    const checked = sentinel.enabled_types.includes(item.key);
                    const isDanger = item.tone === "danger" || item.direction === "bearish";
                    return (
                      <button
                        key={item.key}
                        type="button"
                        onClick={() => toggleSentinelType(item.key)}
                        className={`px-2.5 py-1.5 rounded border text-left text-[11px] flex items-center justify-between transition ${
                          checked
                            ? isDanger
                              ? "bg-amber-500/15 border-amber-500/40 text-amber-200"
                              : "bg-rose-500/15 border-rose-500/40 text-rose-200"
                            : "bg-terminal-surface border-terminal-border text-slate-500"
                        }`}
                      >
                        <span>{item.label}</span>
                        <span className="font-mono text-[10px] opacity-80">{checked ? "✓" : "关"}</span>
                      </button>
                    );
                  })}
                </div>
              </div>

              {/* Push Channels & Save */}
              <div className="pt-2 border-t border-[#18212d] flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-4 text-[11px] text-slate-300">
                  <label className="inline-flex items-center gap-1.5 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={sentinel.push_web}
                      onChange={(e) => setSentinel((s) => ({ ...s, push_web: e.target.checked }))}
                    />
                    <span>浏览器弹窗 + 提示音播报</span>
                  </label>
                  <label className="inline-flex items-center gap-1.5 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={sentinel.push_webhook}
                      onChange={(e) => setSentinel((s) => ({ ...s, push_webhook: e.target.checked }))}
                    />
                    <span>同步推送到企微/飞书/Telegram Webhook</span>
                  </label>
                </div>

                <button
                  id="save-sentinel-config-btn"
                  type="button"
                  onClick={handleSaveSentinel}
                  disabled={savingSentinel}
                  className="px-3.5 py-1.5 rounded bg-sky-600 hover:bg-sky-500 text-white font-medium inline-flex items-center gap-1.5 disabled:opacity-50"
                >
                  <Save className="w-3.5 h-3.5" />
                  {savingSentinel ? "保存中..." : "保存短线哨兵配置"}
                </button>
              </div>
            </div>
          ) : (
            /* TAB 2: Single-Stock Custom Threshold & Pattern Rules */
            <>
              <form
                onSubmit={handleCreate}
                className="p-3 rounded bg-terminal-bg border border-terminal-border space-y-2.5"
              >
                <div className="flex flex-wrap items-center justify-between gap-1">
                  <span className="text-xs font-semibold text-slate-200">新建单股定点/盘口规则</span>
                  <span className="text-[11px] text-terminal-muted">{currentTypeOpt.hint}</span>
                </div>
                <div className="grid grid-cols-2 sm:grid-cols-12 gap-2">
                  <input
                    id="alert-symbol-input"
                    type="text"
                    value={symbol}
                    onChange={(e) => setSymbol(e.target.value)}
                    placeholder="6位代码"
                    maxLength={6}
                    className="col-span-1 sm:col-span-2 bg-terminal-surface border border-terminal-border rounded px-2.5 py-1.5 text-xs font-mono text-slate-100"
                  />
                  <select
                    id="alert-type-select"
                    value={alertType}
                    onChange={(e) => setAlertType(e.target.value)}
                    className="col-span-1 sm:col-span-4 bg-terminal-surface border border-terminal-border rounded px-2 py-1.5 text-xs text-slate-100"
                  >
                    {ALERT_TYPE_OPTIONS.map((opt) => (
                      <option key={opt.value} value={opt.value}>
                        {opt.label}
                      </option>
                    ))}
                  </select>
                  <div className="col-span-1 sm:col-span-2 relative">
                    <input
                      id="alert-threshold-input"
                      type="number"
                      step="any"
                      value={threshold}
                      onChange={(e) => setThreshold(e.target.value)}
                      placeholder="阈值"
                      className="w-full bg-terminal-surface border border-terminal-border rounded px-2.5 py-1.5 pr-7 text-xs font-mono text-slate-100"
                    />
                    <span className="absolute right-2 top-1/2 -translate-y-1/2 text-[10px] text-terminal-muted">
                      {currentTypeOpt.unit}
                    </span>
                  </div>
                  <input
                    type="number"
                    min={1}
                    max={1440}
                    value={cooldown}
                    onChange={(e) => setCooldown(e.target.value)}
                    placeholder="冷却(分)"
                    title="同一规则触发冷却时间（分钟）"
                    className="col-span-1 sm:col-span-2 bg-terminal-surface border border-terminal-border rounded px-2 py-1.5 text-xs font-mono text-slate-100"
                  />
                  <input
                    type="text"
                    value={note}
                    onChange={(e) => setNote(e.target.value)}
                    placeholder="备注（可选）"
                    className="col-span-2 sm:col-span-2 bg-terminal-surface border border-terminal-border rounded px-2.5 py-1.5 text-xs text-slate-100"
                  />
                </div>
                <div className="flex justify-end">
                  <button
                    id="alert-create-submit-btn"
                    type="submit"
                    disabled={submitting}
                    className="px-3 py-1.5 rounded bg-sky-600 hover:bg-sky-500 text-white text-xs font-medium inline-flex items-center gap-1 disabled:opacity-50"
                  >
                    <Plus className="w-3.5 h-3.5" />
                    {submitting ? "保存中..." : "添加单股规则"}
                  </button>
                </div>
              </form>

              {/* Active Rules List */}
              <div className="space-y-2">
                <div className="flex items-center justify-between">
                  <h3 className="text-xs font-semibold text-slate-200 flex items-center gap-1.5">
                    <Bell className="w-3.5 h-3.5 text-sky-400" />
                    单股监控规则列表 ({rules.length})
                  </h3>
                  {loading && <span className="text-[11px] text-terminal-muted">刷新中...</span>}
                </div>
                {rules.length === 0 ? (
                  <div className="p-4 rounded bg-terminal-bg border border-terminal-border text-center text-xs text-terminal-muted">
                    暂无单股自定义规则（上方可新建价格突破、止损、冲击涨停或封单预警规则）。
                  </div>
                ) : (
                  <div className="divide-y divide-[#18212d] rounded border border-terminal-border bg-terminal-bg">
                    {rules.map((r) => (
                      <div
                        key={r.id}
                        className="px-3 py-2 flex flex-wrap items-center justify-between gap-2 text-xs"
                      >
                        <div className="flex flex-wrap items-center gap-2">
                          <button
                            type="button"
                            onClick={() => handleToggle(r)}
                            className={`px-1.5 py-0.5 rounded text-[10px] font-medium border ${
                              r.enabled
                                ? "bg-emerald-500/15 text-emerald-300 border-emerald-500/40"
                                : "bg-slate-800 text-slate-400 border-slate-700"
                            }`}
                          >
                            {r.enabled ? "运行中" : "已暂停"}
                          </button>
                          <span className="font-mono text-sky-300 font-semibold">{r.symbol}</span>
                          <span className="text-slate-100 font-medium">{r.name}</span>
                          <span className="px-1.5 py-0.5 rounded bg-terminal-surface text-[11px] text-amber-300 font-mono">
                            {r.alert_type_label ||
                              ALERT_TYPE_OPTIONS.find((o) => o.value === r.alert_type)?.label ||
                              r.alert_type}{" "}
                            {r.threshold > 0 || r.alert_type.includes("pct") ? r.threshold : ""}
                          </span>
                          <span className="text-[10px] text-terminal-muted">冷却 {r.cooldown_minutes}m</span>
                          {r.note && <span className="text-[11px] text-slate-400">· {r.note}</span>}
                        </div>
                        <button
                          type="button"
                          onClick={() => handleDelete(r.id)}
                          className="p-1 rounded hover:bg-rose-500/20 text-slate-400 hover:text-rose-300"
                          title="删除规则"
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                        </button>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </>
          )}

          {/* Recent Triggered Events (shared across both tabs) */}
          <div className="space-y-2">
            <h3 className="text-xs font-semibold text-slate-200 flex items-center gap-1.5">
              <CheckCircle2 className="w-3.5 h-3.5 text-emerald-400" />
              近期短线异动与告警触发流水 ({events.length})
            </h3>
            {events.length === 0 ? (
              <div className="p-4 rounded bg-terminal-bg border border-terminal-border text-center text-xs text-terminal-muted">
                暂无告警触发记录
              </div>
            ) : (
              <div className="max-h-48 overflow-y-auto divide-y divide-[#18212d] rounded border border-terminal-border bg-terminal-bg">
                {events.map((ev) => (
                  <div key={ev.id} className="px-3 py-2 text-xs space-y-0.5">
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-slate-100">{ev.message}</span>
                      <span className="font-mono text-[10px] text-terminal-muted shrink-0">
                        {ev.triggered_at ? ev.triggered_at.slice(5, 19).replace("T", " ") : ""}
                      </span>
                    </div>
                    <div className="text-[10px] text-terminal-muted font-mono">
                      类型：{ev.label || ev.alert_type} · 已推送：{ev.channels_notified.join(", ") || "web"}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
