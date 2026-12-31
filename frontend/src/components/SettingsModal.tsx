"use client";

import { useEffect, useRef, useState } from "react";
import { CheckCircle2, Download, Settings, Upload, X } from "lucide-react";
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
  database: { connected: boolean; dialect: string };
  data_source: {
    status: string;
    provider: string;
    configured_provider?: string;
    mode: string;
    tdx_mode?: string;
    tdx_configured?: boolean;
    tushare_configured: boolean;
    data_proxy_configured: boolean;
  };
  time: { timezone: string; shanghai_display: string; trading_phase_label: string };
  scheduler: { enabled: boolean; running: boolean; job_count: number };
  ai: { llm_configured: boolean; mode: string; fast_model: string; reasoning_model: string; llm_proxy_configured: boolean };
  auth: { password_gate_enabled: boolean };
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

  return (
    <dialog
      ref={dialogRef}
      id="settings-dialog"
      aria-labelledby="settings-dialog-title"
      {...({ closedby: "any" } as Record<string, string>)}
      className="w-[min(94vw,680px)] rounded-lg"
    >
      <div className="panel shadow-2xl overflow-hidden">
        <div className="panel-header px-4 py-3 flex items-center justify-between">
          <div className="flex items-center gap-2">
            <Settings className="w-4 h-4 text-sky-400" />
            <h1 id="settings-dialog-title" className="text-sm font-bold text-slate-100">
              系统状态与配置导出 / 导入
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

        <div className="p-4 space-y-4 max-h-[80vh] overflow-y-auto text-xs">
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
              <div className="font-semibold text-slate-200">后端运行诊断 (/api/health)</div>
              <div className="grid grid-cols-2 gap-2 text-[11px] font-mono">
                <div>时区时间：{health.time.shanghai_display}</div>
                <div>交易时段：{health.time.trading_phase_label}</div>
                <div>数据库：{health.database.dialect} ({health.database.connected ? "已连通" : "异常"})</div>
                <div>数据源：{health.data_source.status} ({health.data_source.provider} / 偏好:{health.data_source.configured_provider || "auto"})</div>
                <div>
                  通达信 (TDX)：
                  {health.data_source.tdx_mode === "gateway"
                    ? "HTTP 桥接网关已接入"
                    : health.data_source.tdx_mode === "local_dir"
                    ? "本地 vipdoc 目录直读"
                    : health.data_source.tdx_mode === "gateway+local_dir"
                    ? "网关 + 本地目录"
                    : "未接入 (可配 TDX_GATEWAY_URL / TDX_DATA_DIR)"}
                </div>
                <div>调度器：{health.scheduler.enabled ? `开启 (${health.scheduler.job_count} 任务)` : "关闭 (从节点模式)"}</div>
                <div>访问门禁：{health.auth.password_gate_enabled ? "已启用密码校验" : "开放模式"}</div>
                <div>快讯/视觉模型：{health.ai.fast_model}</div>
                <div>推理模型：{health.ai.reasoning_model} ({health.ai.llm_configured ? "LLM" : "规则降级"})</div>
                <div>行情代理：{health.data_source.data_proxy_configured ? "DATA_PROXY 已配置" : "直连"}</div>
                <div>大模型代理：{health.ai.llm_proxy_configured ? "LLM_PROXY 已配置" : "直连"}</div>
              </div>
            </div>
          )}
        </div>
      </div>
    </dialog>
  );
}
