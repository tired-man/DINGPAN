"use client";

import { memo } from "react";
import { changeTextClass, formatAmountCN, getMarketPalette } from "@/lib/colors";
import type { ColorSchemeMode, OrderBookResponse } from "@/lib/types";

interface OrderBookPanelProps {
  data: OrderBookResponse | null;
  colorScheme: ColorSchemeMode;
}

export const OrderBookPanel = memo(function OrderBookPanel({ data, colorScheme }: OrderBookPanelProps) {
  const palette = getMarketPalette(colorScheme);
  const book = data?.book;
  const prec = data?.stock.price_precision ?? (data?.stock.asset_type === "etf" ? 3 : 2);

  if (!book) {
    return (
      <div className="h-full flex items-center justify-center text-[11px] text-terminal-muted p-3">
        正在加载五档盘口...
      </div>
    );
  }

  const asksDesc = [...(book.asks || [])].sort((a, b) => b.level - a.level);
  const bidsAsc = [...(book.bids || [])].sort((a, b) => a.level - b.level);
  const maxVol = Math.max(
    1,
    ...asksDesc.map((x) => x.volume || 0),
    ...bidsAsc.map((x) => x.volume || 0)
  );
  const totalIO = Math.max(1, (book.outer_vol || 0) + (book.inner_vol || 0));
  const outerPct = Math.round(((book.outer_vol || 0) / totalIO) * 100);
  const ticks = (book.ticks || []).slice(-20).reverse();

  return (
    <div className="flex flex-col h-full bg-[#0c1118] text-[11px] tabular-nums select-none">
      {/* Header */}
      <div className="px-2.5 py-1.5 border-b border-[#18212d] flex items-center justify-between">
        <span className="font-semibold text-slate-200">五档盘口</span>
        <span className="text-[10px] font-mono text-terminal-muted">
          委比{" "}
          <span className={changeTextClass(book.bid_ask_ratio, colorScheme)}>
            {book.bid_ask_ratio > 0 ? "+" : ""}
            {book.bid_ask_ratio.toFixed(1)}%
          </span>
        </span>
      </div>

      {/* Asks (Sell 5 -> Sell 1) */}
      <div className="px-2 py-1 space-y-0.5 border-b border-[#18212d]">
        {asksDesc.map((lv) => {
          const widthPct = Math.min(100, Math.round((lv.volume / maxVol) * 100));
          const pColor =
            lv.price > book.pre_close
              ? palette.upText
              : lv.price < book.pre_close
              ? palette.downText
              : "text-slate-300";
          return (
            <div key={`a${lv.level}`} className="relative flex items-center justify-between px-1 py-0.5 rounded-sm overflow-hidden">
              <div
                className="absolute right-0 top-0 bottom-0 opacity-15"
                style={{ width: `${widthPct}%`, backgroundColor: palette.downHex }}
              />
              <span className="relative text-slate-500 w-7">卖{lv.level}</span>
              <span className={`relative font-mono font-medium ${pColor}`}>
                {lv.price > 0 ? lv.price.toFixed(prec) : "—"}
              </span>
              <span className="relative font-mono text-slate-300 w-14 text-right">
                {Math.round(lv.volume)}
              </span>
            </div>
          );
        })}
      </div>

      {/* Last Price Divider */}
      <div className="px-2.5 py-1 border-b border-[#18212d] flex items-center justify-between bg-terminal-bg/60">
        <span className={`font-mono text-xs font-bold ${changeTextClass(book.pct_chg, colorScheme)}`}>
          {book.price.toFixed(prec)}
        </span>
        <span className="text-[10px] text-terminal-muted font-mono">
          委差 {book.bid_ask_diff > 0 ? "+" : ""}
          {Math.round(book.bid_ask_diff)}
        </span>
      </div>

      {/* Bids (Buy 1 -> Buy 5) */}
      <div className="px-2 py-1 space-y-0.5 border-b border-[#18212d]">
        {bidsAsc.map((lv) => {
          const widthPct = Math.min(100, Math.round((lv.volume / maxVol) * 100));
          const pColor =
            lv.price > book.pre_close
              ? palette.upText
              : lv.price < book.pre_close
              ? palette.downText
              : "text-slate-300";
          return (
            <div key={`b${lv.level}`} className="relative flex items-center justify-between px-1 py-0.5 rounded-sm overflow-hidden">
              <div
                className="absolute right-0 top-0 bottom-0 opacity-15"
                style={{ width: `${widthPct}%`, backgroundColor: palette.upHex }}
              />
              <span className="relative text-slate-500 w-7">买{lv.level}</span>
              <span className={`relative font-mono font-medium ${pColor}`}>
                {lv.price > 0 ? lv.price.toFixed(prec) : "—"}
              </span>
              <span className="relative font-mono text-slate-300 w-14 text-right">
                {Math.round(lv.volume)}
              </span>
            </div>
          );
        })}
      </div>

      {/* Outer / Inner Vol Bar */}
      <div className="px-2.5 py-1.5 border-b border-[#18212d] space-y-1">
        <div className="flex justify-between text-[10px] font-mono">
          <span className={palette.upText}>外盘 {Math.round(book.outer_vol || 0)}</span>
          <span className={palette.downText}>内盘 {Math.round(book.inner_vol || 0)}</span>
        </div>
        <div className="h-1.5 rounded-full overflow-hidden flex bg-slate-800">
          <div style={{ width: `${outerPct}%`, backgroundColor: palette.upHex }} />
          <div style={{ width: `${100 - outerPct}%`, backgroundColor: palette.downHex }} />
        </div>
      </div>

      {/* Recent Trade Ticks */}
      <div className="px-2.5 py-1 border-b border-[#18212d] flex items-center justify-between">
        <span className="font-semibold text-slate-300 text-[10px]">逐笔明细</span>
        <span className="text-[10px] text-terminal-muted font-mono">≥50万高亮</span>
      </div>
      <div className="flex-1 overflow-y-auto max-h-[165px] divide-y divide-[#141c26] px-2">
        {ticks.length === 0 ? (
          <div className="py-3 text-center text-[10px] text-slate-500">暂无逐笔明细</div>
        ) : (
          ticks.map((tk, idx) => {
            const isBig = tk.amount >= 500000;
            const sideColor =
              tk.side === "B" ? palette.upText : tk.side === "S" ? palette.downText : "text-slate-400";
            return (
              <div
                key={`${tk.time}-${idx}`}
                className={`py-0.5 flex items-center justify-between font-mono text-[10px] ${
                  isBig ? "bg-amber-500/10 px-1 rounded" : ""
                }`}
                title={`成交额 ${formatAmountCN(tk.amount)}`}
              >
                <span className="text-slate-500 w-12">{tk.time.slice(0, 8)}</span>
                <span className={sideColor}>{tk.price.toFixed(prec)}</span>
                <span className={`w-12 text-right ${isBig ? "text-amber-300 font-semibold" : "text-slate-300"}`}>
                  {Math.round(tk.volume)}
                  <span className={`ml-0.5 ${sideColor}`}>{tk.side}</span>
                </span>
              </div>
            );
          })
        )}
      </div>
    </div>
  );
});
