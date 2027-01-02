"use client";

import { memo, useState } from "react";
import { Radar, RefreshCw, Settings2, ShieldAlert, Zap } from "lucide-react";
import { formatPct, getMarketPalette } from "@/lib/colors";
import type {
  AlertEventItem,
  ColorSchemeMode,
  ShortTermSentinelConfig,
} from "@/lib/types";

interface ShortTermRadarPanelProps {
  events: AlertEventItem[];
  sentinel: ShortTermSentinelConfig | null;
  scanning: boolean;
  colorScheme: ColorSchemeMode;
  onScanNow: () => void;
  onToggleSentinel: (enabled: boolean) => void;
  onOpenSentinelSettings: () => void;
  onSelectSymbol: (symbol: string) => void;
}

export const ShortTermRadarPanel = memo(function ShortTermRadarPanel({
  events,
  sentinel,
  scanning,
  colorScheme,
  onScanNow,
  onToggleSentinel,
  onOpenSentinelSettings,
  onSelectSymbol,
}: ShortTermRadarPanelProps) {
  const [filterDir, setFilterDir] = useState<"all" | "bullish" | "bearish">("all");
  const palette = getMarketPalette(colorScheme);
  const enabled = sentinel?.enabled ?? true;

  const filtered = events.filter((ev) => {
    if (filterDir === "all") return true;
    const isDanger =
      ev.direction === "bearish" ||
      ev.tone === "danger" ||
      ["board_broken", "seal_depleting", "rapid_dive", "vwap_breakdown", "block_sell", "price_below", "pct_below"].includes(
        ev.alert_type
      );
    return filterDir === "bearish" ? isDanger : !isDanger;
  });

  return (
    <div className="flex flex-col flex-1 min-h-0">
      {/* Control Strip */}
      <div className="px-2.5 py-2 border-b border-[#18212d] bg-[#0b1017] flex flex-wrap items-center justify-between gap-1.5 text-[11px]">
        <div className="flex items-center gap-1.5">
          <button
            id="sentinel-quick-toggle"
            type="button"
            onClick={() => onToggleSentinel(!enabled)}
            className={`px-2 py-0.5 rounded border font-mono text-[10px] inline-flex items-center gap-1 transition ${
              enabled
                ? "bg-emerald-500/15 border-emerald-500/40 text-emerald-300"
                : "bg-slate-800 border-slate-700 text-slate-400"
            }`}
            title="开启后盘中自动扫描自选池短线急拉、冲击涨停、炸板、封单不足、分时均线与主力大单异动"
          >
            <span className={`w-1.5 h-1.5 rounded-full ${enabled ? "bg-emerald-400 animate-pulse" : "bg-slate-500"}`} />
            {enabled ? "哨兵盯盘 ON" : "哨兵已暂停"}
          </button>

          <div className="flex items-center bg-terminal-surface border border-terminal-border rounded p-0.5 text-[10px]">
            <button
              type="button"
              onClick={() => setFilterDir("all")}
              className={`px-1.5 py-0.5 rounded ${
                filterDir === "all" ? "bg-sky-600 text-white" : "text-slate-400 hover:text-slate-200"
              }`}
            >
              全部
            </button>
            <button
              type="button"
              onClick={() => setFilterDir("bullish")}
              className={`px-1.5 py-0.5 rounded ${
                filterDir === "bullish" ? "bg-rose-600/80 text-white" : "text-slate-400 hover:text-slate-200"
              }`}
            >
              进攻
            </button>
            <button
              type="button"
              onClick={() => setFilterDir("bearish")}
              className={`px-1.5 py-0.5 rounded ${
                filterDir === "bearish" ? "bg-amber-600/80 text-white" : "text-slate-400 hover:text-slate-200"
              }`}
            >
              风控
            </button>
          </div>
        </div>

        <div className="flex items-center gap-1">
          <button
            id="short-term-scan-now-btn"
            type="button"
            onClick={onScanNow}
            disabled={scanning}
            className="px-2 py-0.5 rounded bg-sky-500/15 hover:bg-sky-500/25 border border-sky-500/35 text-sky-300 text-[10px] inline-flex items-center gap-1 disabled:opacity-50"
            title="立即对自选股执行一次盘口短线异动扫描"
          >
            <RefreshCw className={`w-3 h-3 ${scanning ? "animate-spin" : ""}`} />
            {scanning ? "扫描中" : "扫描"}
          </button>
          <button
            type="button"
            onClick={onOpenSentinelSettings}
            className="p-1 rounded bg-terminal-surface hover:bg-terminal-hover border border-terminal-border text-slate-400 hover:text-slate-200"
            title="配置短线哨兵阈值（急拉幅度、大单门槛、封单预警线、Webhook推送）"
          >
            <Settings2 className="w-3 h-3" />
          </button>
        </div>
      </div>

      {/* Live Anomaly Feed */}
      <div className="max-h-[450px] overflow-y-auto divide-y divide-[#18212d] tabular-nums">
        {filtered.length === 0 ? (
          <div className="p-5 text-center space-y-2">
            <Radar className="w-5 h-5 text-slate-600 mx-auto" />
            <p className="text-xs text-terminal-muted">
              当前暂无触发的短线盘口异动
            </p>
            <p className="text-[11px] text-slate-500 leading-relaxed">
              系统自动监控自选股：冲击涨停、封板/炸板、封单不足、3分钟火箭急拉/跳水、分时均线突破及百万大单主买主卖。
            </p>
          </div>
        ) : (
          filtered.map((ev) => {
            const isDanger =
              ev.direction === "bearish" ||
              ev.tone === "danger" ||
              ["board_broken", "seal_depleting", "rapid_dive", "vwap_breakdown", "block_sell", "price_below", "pct_below"].includes(
                ev.alert_type
              );
            const stripeColor = isDanger ? palette.downHex : palette.upHex;
            const badgeClass = isDanger
              ? `${palette.downBg} ${palette.downText} ${palette.downBorder}`
              : `${palette.upBg} ${palette.upText} ${palette.upBorder}`;
            const timeStr = ev.triggered_at ? ev.triggered_at.slice(11, 19) : "";

            return (
              <button
                key={ev.id}
                type="button"
                onClick={() => onSelectSymbol(ev.symbol)}
                className="w-full text-left p-2.5 hover:bg-terminal-hover/50 transition border-l-2 block"
                style={{ borderLeftColor: stripeColor }}
              >
                <div className="flex items-center justify-between gap-1.5 mb-1">
                  <div className="flex items-center gap-1.5 min-w-0">
                    <span className={`px-1.5 py-0 rounded border text-[10px] font-semibold shrink-0 inline-flex items-center gap-0.5 ${badgeClass}`}>
                      {isDanger ? <ShieldAlert className="w-2.5 h-2.5" /> : <Zap className="w-2.5 h-2.5" />}
                      {ev.badge || ev.label || "异动"}
                    </span>
                    <span className="text-xs font-semibold text-slate-100 truncate">
                      {ev.name || ev.symbol}
                    </span>
                    <span className="font-mono text-[10px] text-sky-400 shrink-0">
                      {ev.symbol}
                    </span>
                  </div>
                  <span className="font-mono text-[10px] text-terminal-muted shrink-0">
                    {timeStr}
                  </span>
                </div>

                <p className="text-[11px] text-slate-300 leading-snug">
                  {ev.message}
                </p>

                {(ev.trigger_price !== null || ev.trigger_pct !== null) && (
                  <div className="mt-1 flex items-center justify-between text-[10px] font-mono text-terminal-muted">
                    <span>
                      触发价 {ev.trigger_price !== null ? ev.trigger_price : "-"}
                      {ev.trigger_pct !== null ? ` (${formatPct(ev.trigger_pct)})` : ""}
                    </span>
                    <span className="text-sky-400/80">点击看盘口 →</span>
                  </div>
                )}
              </button>
            );
          })
        )}
      </div>
    </div>
  );
});
