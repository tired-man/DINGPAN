"use client";

import { useEffect, useRef, useState } from "react";
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  Download,
  RefreshCw,
  Settings,
  Upload,
  X,
} from "lucide-react";
import { apiFetch, downloadBlob } from "@/lib/api";
import type { ColorSchemeMode } from "@/lib/types";

interface SettingsModalProps {
  open: boolean;
  onClose: () => void;
  colorScheme: ColorSchemeMode;
  onChangeColorScheme: (scheme: ColorSchemeMode) => void;
  onImported: () => void;
}

interface HealthInfo {
  database: {
    connected: boolean;
    dialect: string;
    is_ephemeral_db?: boolean;
    persistence_warning?: boolean;
  };
  data_source: {
    status: string;
    provider: string;
    configured_provider?: string;
    mode: string;
    tdx_mode?: string;
    tdx_configured?: boolean;
    tdx_direct_enabled?: boolean;
    tushare_configured: boolean;
    data_proxy_configured: boolean;
  };
  time: { timezone: string; shanghai_display: string; trading_phase_label: string };
  scheduler: {
    enabled: boolean;
    running: boolean;
    job_count: number;
    cron_secret_configured?: boolean;
  };
  ai: {
    llm_configured: boolean;
    mode: string;
    fast_model: string;
    reasoning_model: string;
    llm_proxy_configured: boolean;
  };
  alerts?: {
    webhooks_configured?: Record<string, boolean>;
  };
  auth: { password_gate_enabled: boolean };
}

interface DiagnosticCheckItem {
  key: string;
  label: string;
  status: "ok" | "warn" | "error" | "disabled";
  latency_ms: number | null;
  detail: string;
}

interface DiagnosticsResponse {
  checked_at: string;
  data_mode: string;
  persistence_warning: boolean;
  checks: DiagnosticCheckItem[];
}

export function SettingsModal({
  open,
  onClose,
  colorScheme,
  onChangeColorScheme,
  onImported,
}: SettingsModalProps) {
  const dialogRef = useRef<HTMLDialogElement | null>(null);
  const [health, setHealth] = useState<HealthInfo | null>(null);
  const [diagnostics, setDiagnostics] = useState<DiagnosticsResponse | null>(null);
  const [runningDiag, setRunningDiag] = useState(false);
  const [feedback, setFeedback] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    const dlg = dialogRef.current;
    if (!dlg) return;
    if (open) {
      if (!dlg.open) dlg.showModal();
      apiFetch<HealthInfo>("/api/health").then(setHealth).catch(() => {});
    } else if (dlg.open) {
      dlg.close();
    }
  }, [open]);

  useEffect(() => {
    const dlg = dialogRef.current;
    if (!dlg) return;
    const handleClose = () => onClose();
    dlg.addEventListener("close", handleClose);
    return () => dlg.removeEventListener("close", handleClose);
  }, [onClose]);

  async function handleRunDiagnostics() {
    setRunningDiag(true);
    setError("");
    try {
      const res = await apiFetch<DiagnosticsResponse>("/api/settings/diagnostics", {
        method: "POST",
      });
      setDiagnostics(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "系统体检失败");
    } finally {
      setRunningDiag(false);
    }
  }

  async function handleImportJson(file: File) {
    setError("");
    setFeedback("");
    try {
      const text = await file.text();
      const parsed = JSON.parse(text);
      const res = await apiFetch<{
        imported_watchlist: number;
        imported_notes: number;
        core_capped_warning: boolean;
      }>("/api/settings/import", {
        method: "POST",
        body: JSON.stringify(parsed),
      });
      setFeedback(
        `配置导入成功：同步自选 ${res.imported_watchlist} 只，新增复盘记录 ${res.imported_notes} 条。`
      );
      onImported();
    } catch (err) {
      setError(err instanceof Error ? err.message : "JSON 配置导入失败");
    }
  }

  const showPersistenceWarning =
    Boolean(health?.database?.persistence_warning) ||
    Boolean(diagnostics?.persistence_warning);

  return (
    <dialog
      ref={dialogRef}
      id="settings-dialog"
      aria-labelledby="settings-dialog-title"
      {...({ closedby: "any" } as Record<string, string>)}
      className="w-[min(94vw,740px)] rounded-lg"
    >
      <div className="panel shadow-2xl overflow-hidden">
        <div className="panel-header px-4 py-3 flex items-center justify-between">
          <div className="flex items-center gap-2">
            <Settings className="w-4 h-4 text-sky-400" />
            <h1 id="settings-dialog-title" className="text-sm font-bold text-slate-100">
              系统体检、运行状态与配置导出 / 导入
            </h1>
          </div>
          <button
            type="button"
            onClick={() => dialogRef.current?.close()}
            aria-label="关闭设置"
            className="p-1 rounded hover:bg-terminal-hover text-slate-400 hover:text-slate-100"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="p-4 space-y-4 max-h-[82vh] overflow-y-auto text-xs">
          {showPersistenceWarning && (
            <div
              role="alert"
              className="text-amber-200 bg-amber-500/15 border border-amber-500/40 rounded px-3 py-2.5 flex items-start gap-2"
            >
              <AlertTriangle className="w-4 h-4 text-amber-400 shrink-0 mt-0.5" />
              <div>
                <div className="font-semibold">云端数据持久化提示（临时 SQLite）</div>
                <div className="text-[11px] text-amber-200/80 mt-0.5">
                  当前生产环境正在使用容器本地 SQLite，容器重启或缩容后自选股与复盘归档将重置。建议配置外部 PostgreSQL（如 Neon / Supabase 的 DATABASE_URL），并先点击下方导出 JSON 备份。
                </div>
              </div>
            </div>
          )}

          {error && (
            <div role="alert" className="text-rose-300 bg-rose-500/10 border border-rose-500/30 rounded px-3 py-2">
              {error}
            </div>
          )}
          {feedback && (
            <div className="text-emerald-300 bg-emerald-500/10 border border-emerald-500/30 rounded px-3 py-2 flex items-center gap-1.5">
              <CheckCircle2 className="w-4 h-4" />
              {feedback}
            </div>
          )}

          {/* Color Scheme */}
          <div className="bg-terminal-bg border border-terminal-border rounded-md p-3.5 flex items-center justify-between">
            <div>
              <div className="font-semibold text-slate-200">行情涨跌配色规范</div>
              <div className="text-[11px] text-terminal-muted mt-0.5">
                A 股默认红涨绿跌，支持一键切换国际绿涨红跌
              </div>
            </div>
            <div className="flex items-center gap-1 bg-terminal-surface border border-terminal-border rounded p-0.5">
              <button
                type="button"
                onClick={() => onChangeColorScheme("red_up")}
                className={`px-2.5 py-1 rounded ${
                  colorScheme === "red_up" ? "bg-rose-600 text-white" : "text-slate-400"
                }`}
              >
                红涨绿跌
              </button>
              <button
                type="button"
                onClick={() => onChangeColorScheme("green_up")}
                className={`px-2.5 py-1 rounded ${
                  colorScheme === "green_up" ? "bg-emerald-600 text-white" : "text-slate-400"
                }`}
              >
                绿涨红跌
              </button>
            </div>
          </div>

          {/* One-Click Data Source & System Diagnostics */}
          <div className="bg-terminal-bg border border-terminal-border rounded-md p-3.5 space-y-2.5">
            <div className="flex items-center justify-between gap-2">
              <div>
                <div className="font-semibold text-slate-200 flex items-center gap-1.5">
                  <Activity className="w-3.5 h-3.5 text-sky-400" />
                  数据源与系统一键体检
                </div>
                <p className="text-[11px] text-terminal-muted mt-0.5">
                  实时探测数据库持久化、腾讯极速行情、内置通达信 TCP 7709 节点延迟、AI 双模型与告警通道状态。
                </p>
              </div>
              <button
                id="run-diagnostics-btn"
                type="button"
                onClick={handleRunDiagnostics}
                disabled={runningDiag}
                className="px-3 py-1.5 rounded bg-sky-600 hover:bg-sky-500 text-white font-medium inline-flex items-center gap-1.5 shrink-0 disabled:opacity-50"
              >
                <RefreshCw className={`w-3.5 h-3.5 ${runningDiag ? "animate-spin" : ""}`} />
                {runningDiag ? "体检中..." : "开始体检"}
              </button>
            </div>

            {diagnostics && (
              <div id="diagnostics-results" className="divide-y divide-[#18212d] rounded border border-terminal-border bg-terminal-surface">
                {diagnostics.checks.map((item) => {
                  const pill =
                    item.status === "ok"
                      ? "bg-emerald-500/15 text-emerald-300 border-emerald-500/30"
                      : item.status === "warn"
                      ? "bg-amber-500/15 text-amber-300 border-amber-500/30"
                      : item.status === "error"
                      ? "bg-rose-500/15 text-rose-300 border-rose-500/30"
                      : "bg-slate-800 text-slate-400 border-slate-700";
                  const statusLabel =
                    item.status === "ok"
                      ? "正常"
                      : item.status === "warn"
                      ? "提示"
                      : item.status === "error"
                      ? "异常"
                      : "未启用";
                  return (
                    <div key={item.key} className="px-3 py-2 flex flex-wrap items-center justify-between gap-2 text-[11px]">
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-2">
                          <span className="font-semibold text-slate-200">{item.label}</span>
                          <span className={`px-1.5 py-0 rounded border text-[10px] ${pill}`}>
                            {statusLabel}
                          </span>
                          {item.latency_ms !== null && (
                            <span className="font-mono text-[10px] text-terminal-muted">
                              {item.latency_ms} ms
                            </span>
                          )}
                        </div>
                        <div className="text-slate-400 mt-0.5">{item.detail}</div>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          {/* JSON Export / Import */}
          <div className="bg-terminal-bg border border-terminal-border rounded-md p-3.5 space-y-2.5">
            <div>
              <div className="font-semibold text-slate-200">JSON 配置导出 / 导入（安全脱敏）</div>
              <p className="text-[11px] text-terminal-muted mt-0.5">
                导出自选股、自定义策略权重、配色偏好及复盘笔记，严格剔除所有 LLM API Key、Token 与访问密码，适合本地单机与 GCP 云端迁移。
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={() => downloadBlob("/api/settings/export", "dingpan_config_backup.json")}
                className="px-3 py-1.5 rounded bg-sky-600 hover:bg-sky-500 text-white font-medium inline-flex items-center gap-1.5"
              >
                <Download className="w-3.5 h-3.5" />
                导出脱敏 JSON 配置
              </button>
              <label className="px-3 py-1.5 rounded bg-terminal-elevated hover:bg-terminal-hover border border-terminal-border text-slate-200 font-medium inline-flex items-center gap-1.5 cursor-pointer">
                <Upload className="w-3.5 h-3.5" />
                导入 JSON 备份
                <input
                  type="file"
                  accept=".json"
                  className="hidden"
                  onChange={(e) => {
                    const f = e.target.files?.[0];
                    if (f) handleImportJson(f);
                    e.target.value = "";
                  }}
                />
              </label>
            </div>
          </div>

          {/* Runtime Diagnostics */}
          {health && (
            <div className="bg-terminal-bg border border-terminal-border rounded-md p-3.5 space-y-2">
              <div className="font-semibold text-slate-200">后端运行概况 (/api/health)</div>
              <div className="grid grid-cols-2 gap-2 text-[11px] font-mono">
                <div>时区时间：{health.time.shanghai_display}</div>
                <div>交易时段：{health.time.trading_phase_label}</div>
                <div>数据库：{health.database.dialect} ({health.database.connected ? "已连通" : "异常"})</div>
                <div>数据源：{health.data_source.status} ({health.data_source.provider} / 偏好:{health.data_source.configured_provider || "auto"})</div>
                <div>
                  通达信 (TDX)：
                  {health.data_source.tdx_mode === "gateway"
                    ? "HTTP 桥接网关"
                    : health.data_source.tdx_mode === "local_dir"
                    ? "本地 vipdoc 目录"
                    : health.data_source.tdx_mode === "gateway+local_dir"
                    ? "网关 + 本地目录"
                    : health.data_source.tdx_direct_enabled
                    ? "内置 TCP 7709 协议已启用"
                    : "未启用"}
                </div>
                <div>调度器：{health.scheduler.enabled ? `开启 (${health.scheduler.job_count} 任务)` : "关闭 (从节点模式)"}</div>
                <div>访问门禁：{health.auth.password_gate_enabled ? "已启用密码校验" : "开放模式"}</div>
                <div>快讯/视觉模型：{health.ai.fast_model}</div>
                <div>推理模型：{health.ai.reasoning_model} ({health.ai.llm_configured ? "LLM" : "规则降级"})</div>
                <div>行情代理：{health.data_source.data_proxy_configured ? "DATA_PROXY 已配置" : "直连"}</div>
                <div>大模型代理：{health.ai.llm_proxy_configured ? "LLM_PROXY 已配置" : "直连"}</div>
                <div>云端 Cron 鉴权：{health.scheduler.cron_secret_configured ? "CRON_SECRET 已配置" : "未配置"}</div>
              </div>
            </div>
          )}
        </div>
      </div>
    </dialog>
  );
}
