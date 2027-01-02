import type { ColorSchemeMode } from "./types";

export interface PaletteTokens {
  upHex: string;
  downHex: string;
  flatHex: string;
  upText: string;
  downText: string;
  flatText: string;
  upBg: string;
  downBg: string;
  upBorder: string;
  downBorder: string;
}

/**
 * A-share default: Red Up / Green Down (红涨绿跌)
 * Toggleable to international Green Up / Red Down (绿涨红跌)
 */
export function getMarketPalette(scheme: ColorSchemeMode): PaletteTokens {
  if (scheme === "green_up") {
    return {
      upHex: "#22c55e",
      downHex: "#ef4444",
      flatHex: "#94a3b8",
      upText: "text-emerald-400",
      downText: "text-rose-400",
      flatText: "text-slate-400",
      upBg: "bg-emerald-500/15",
      downBg: "bg-rose-500/15",
      upBorder: "border-emerald-500/40",
      downBorder: "border-rose-500/40",
    };
  }
  return {
    upHex: "#ef4444",
    downHex: "#22c55e",
    flatHex: "#94a3b8",
    upText: "text-rose-400",
    downText: "text-emerald-400",
    flatText: "text-slate-400",
    upBg: "bg-rose-500/15",
    downBg: "bg-emerald-500/15",
    upBorder: "border-rose-500/40",
    downBorder: "border-emerald-500/40",
  };
}

export function changeTextClass(val: number | null | undefined, scheme: ColorSchemeMode): string {
  const p = getMarketPalette(scheme);
  if (val === null || val === undefined || Math.abs(val) < 1e-6) return p.flatText;
  return val > 0 ? p.upText : p.downText;
}

export function formatPct(val: number | null | undefined, digits = 2): string {
  if (val === null || val === undefined || Number.isNaN(val)) return "—";
  const sign = val > 0 ? "+" : "";
  return `${sign}${val.toFixed(digits)}%`;
}

export function formatAmountCN(yuan: number | null | undefined): string {
  if (yuan === null || yuan === undefined || Number.isNaN(yuan)) return "—";
  const abs = Math.abs(yuan);
  const sign = yuan < 0 ? "-" : "";
  if (abs >= 1e12) return `${sign}${(abs / 1e12).toFixed(2)}万亿`;
  if (abs >= 1e8) return `${sign}${(abs / 1e8).toFixed(2)}亿`;
  if (abs >= 1e4) return `${sign}${(abs / 1e4).toFixed(0)}万`;
  return `${sign}${abs.toFixed(0)}`;
}

export function sentimentCycleBadgeClass(cycle: string | null | undefined): string {
  switch (cycle) {
    case "主升":
      return "bg-rose-500/20 text-rose-300 border-rose-500/40";
    case "修复":
      return "bg-amber-500/20 text-amber-300 border-amber-500/40";
    case "分歧":
      return "bg-sky-500/20 text-sky-300 border-sky-500/40";
    case "退潮":
      return "bg-emerald-500/20 text-emerald-300 border-emerald-500/40";
    case "冰点":
      return "bg-cyan-500/20 text-cyan-200 border-cyan-500/40";
    default:
      return "bg-slate-700/40 text-slate-300 border-slate-600/50";
  }
}
