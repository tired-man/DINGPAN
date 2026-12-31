"use client";

import { useCallback, useEffect, useState } from "react";
import {
  Bell,
  BellRing,
  CheckCircle2,
  Play,
  Plus,
  Send,
  Trash2,
  Volume2,
  VolumeX,
  X,
} from "lucide-react";
import { apiFetch } from "@/lib/api";
import type { AlertEventItem, PriceAlertRule } from "@/lib/types";

interface AlertsModalProps {
  open: boolean;
  onClose: () => void;
  defaultSymbol: string;
  defaultPrice?: number;
  soundEnabled: boolean;
  onToggleSound: () => void;
  onRulesChanged: (activeCount: number) => void;
  onNotifyToast: (msg: string) => void;
}

const ALERT_TYPE_OPTIONS: { value: string; label: string; unit: string; hint: string }[] = [
  { value: "price_above", label: "价格上破 (≥)", unit: "元", hint: "现价高于等于目标价时提醒" },
  { value: "price_below", label: "价格跌破 (≤)", unit: "元", hint: "现价低于等于止损/预警价时提醒" },
  { value: "pct_above", label: "涨幅达标 (≥)", unit: "%", hint: "日内涨幅达到阈值（如 5 表示 +5%）" },
  { value: "pct_below", label: "跌幅预警 (≤)", unit: "%", hint: "日内跌幅触发阈值（如 -3 表示 -3%）" },
  { value: "vol_ratio_above", label: "量比异动 (≥)", unit: "倍", hint: "量比放大超过阈值（如 2.5）" },
];

export function AlertsModal({
  open,
  onClose,
  defaultSymbol,
  defaultPrice,
  soundEnabled,
  onToggleSound,
  onRulesChanged,
  onNotifyToast,
}: AlertsModalProps) {
  const [rules, setRules] = useState<PriceAlertRule[]>([]);
  const [events, setEvents] = useState<AlertEventItem[]>([]);
  const [webhooks, setWebhooks] = useState<Record<string, boolean>>({});
  const [loading, setLoading] = useState(false);

  // Create form
  const [symbol, setSymbol] = useState(defaultSymbol);
  const [alertType, setAlertType] = useState("price_above");
  const [threshold, setThreshold] = useState("");
  const [cooldown, setCooldown] = useState("30");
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
      }>("/api/alerts");
      setRules(res.rules || []);
      setEvents(res.events || []);
      setWebhooks(res.webhooks || {});
      onRulesChanged((res.rules || []).filter((r) => r.enabled).length);
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载告警失败");
    } finally {
      setLoading(false);
    }
  }, [onRulesChanged]);

  useEffect(() => {
    if (!open) return;
    setSymbol(defaultSymbol);
    if (defaultPrice && defaultPrice > 0 && alertType.startsWith("price_")) {
      const suggested =
        alertType === "price_above" ? defaultPrice * 1.03 : defaultPrice * 0.97;
      setThreshold(suggested.toFixed(defaultPrice < 10 ? 3 : 2));
    }
    setError(null);
    loadAlerts();
  }, [open, defaultSymbol, defaultPrice, alertType, loadAlerts]);

  if (!open) return null;

  async function handleCreate(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    const numVal = Number(threshold);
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
          cooldown_minutes: Math.max(1, Number(cooldown) || 30),
          channels: ["web", "webhook"],
          note: note.trim(),
        }),
      });
      setNote("");
      await loadAlerts();
      onNotifyToast(`已创建 ${symbol.trim()} 盘中告警规则`);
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
      const res = await apiFetch<{ triggered_count: number }>("/api/alerts/evaluate", {
        method: "POST",
      });
      await loadAlerts();
      onNotifyToast(
        res.triggered_count > 0
          ? `立即检测完成：触发 ${res.triggered_count} 条告警`
          : "立即检测完成：当前未触发新告警"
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
      aria-label="盘中价格与异动告警中心"
    >
      <div className="panel w-full max-w-3xl max-h-[88vh] flex flex-col shadow-2xl">
        {/* Header */}
        <div className="px-4 py-3 border-b border-terminal-border flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <BellRing className="w-4 h-4 text-amber-400" />
            <h2 className="text-sm font-semibold text-slate-100">盘中价格与异动告警中心</h2>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={onToggleSound}
              className="px-2 py-1 rounded border border-terminal-border bg-terminal-bg text-[11px] text-slate-300 hover:bg-terminal-hover inline-flex items-center gap-1"
              title="切换浏览器告警提示音"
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
                Web 弹窗/提示音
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
                {evaluating ? "检测中..." : "立即检测"}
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

          {/* Create Alert Form */}
          <form
            onSubmit={handleCreate}
            className="p-3 rounded bg-terminal-bg border border-terminal-border space-y-2.5"
          >
            <div className="flex items-center justify-between">
              <span className="text-xs font-semibold text-slate-200">新建告警规则</span>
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
                className="col-span-1 sm:col-span-3 bg-terminal-surface border border-terminal-border rounded px-2 py-1.5 text-xs text-slate-100"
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
                className="col-span-2 sm:col-span-3 bg-terminal-surface border border-terminal-border rounded px-2.5 py-1.5 text-xs text-slate-100"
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
                {submitting ? "保存中..." : "添加告警规则"}
              </button>
            </div>
          </form>

          {/* Active Rules List */}
          <div className="space-y-2">
            <div className="flex items-center justify-between">
              <h3 className="text-xs font-semibold text-slate-200 flex items-center gap-1.5">
                <Bell className="w-3.5 h-3.5 text-sky-400" />
                监控规则列表 ({rules.length})
              </h3>
              {loading && <span className="text-[11px] text-terminal-muted">刷新中...</span>}
            </div>
            {rules.length === 0 ? (
              <div className="p-5 rounded bg-terminal-bg border border-terminal-border text-center text-xs text-terminal-muted">
                暂无盘中告警规则，请在上方新建。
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
                        {ALERT_TYPE_OPTIONS.find((o) => o.value === r.alert_type)?.label || r.alert_type}{" "}
                        {r.threshold}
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

          {/* Recent Triggered Events */}
          <div className="space-y-2">
            <h3 className="text-xs font-semibold text-slate-200 flex items-center gap-1.5">
              <CheckCircle2 className="w-3.5 h-3.5 text-emerald-400" />
              近期触发历史 ({events.length})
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
                      已推送：{ev.channels_notified.join(", ") || "web"}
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
