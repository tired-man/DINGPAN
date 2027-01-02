"use client";

import { useMemo, useState } from "react";
import type { EChartsOption } from "echarts";
import { BookmarkPlus, Cpu, RefreshCw, SlidersHorizontal, Sparkles } from "lucide-react";
import { EChartBox } from "@/components/charts/EChartBox";
import { getMarketPalette } from "@/lib/colors";
import type {
  AnalysisResult,
  ColorSchemeMode,
  DimensionWeights,
  ReviewNote,
  StrategyPreset,
  StrategyProfileKey,
} from "@/lib/types";

interface StrategyPanelProps {
  symbol: string;
  analysis: AnalysisResult | null;
  analyzing: boolean;
  activeStrategy: StrategyProfileKey;
  presets: StrategyPreset[];
  customWeights: DimensionWeights;
  colorScheme: ColorSchemeMode;
  notes: ReviewNote[];
  onRunAnalysis: (overrideProfile?: StrategyProfileKey, overrideWeights?: DimensionWeights) => void;
  onSaveCustomWeights: (weights: DimensionWeights) => void;
  onCreateNote: (title: string, content: string) => Promise<void>;
}

export function StrategyPanel({
  symbol,
  analysis,
  analyzing,
  activeStrategy,
  presets,
  customWeights,
  colorScheme,
  notes,
  onRunAnalysis,
  onSaveCustomWeights,
  onCreateNote,
}: StrategyPanelProps) {
  const [showSliders, setShowSliders] = useState(false);
  const [draftWeights, setDraftWeights] = useState<DimensionWeights>(customWeights);
  const [noteTitle, setNoteTitle] = useState("");
  const [noteContent, setNoteContent] = useState("");
  const [savingNote, setSavingNote] = useState(false);

  const palette = getMarketPalette(colorScheme);
  const activePreset = presets.find((p) => p.key === activeStrategy);

  const radarOption: EChartsOption = useMemo(() => {
    const scores = analysis?.dimension_scores || {
      news: 50,
      sentiment: 50,
      capital: 50,
      technical: 50,
    };
    const weights = analysis?.weights_used || activePreset?.weights || customWeights;
    return {
      backgroundColor: "transparent",
      tooltip: {
        trigger: "item",
        backgroundColor: "#111822",
        borderColor: "#243244",
        textStyle: { color: "#e6edf5", fontSize: 12 },
      },
      radar: {
        radius: "66%",
        center: ["50%", "52%"],
        indicator: [
          { name: `消息 (${Math.round(weights.news)}%)`, max: 100 },
          { name: `情绪 (${Math.round(weights.sentiment)}%)`, max: 100 },
          { name: `资金 (${Math.round(weights.capital)}%)`, max: 100 },
          { name: `技术 (${Math.round(weights.technical)}%)`, max: 100 },
        ],
        axisName: { color: "#94a3b8", fontSize: 11 },
        splitLine: { lineStyle: { color: "#1e293b" } },
        splitArea: { areaStyle: { color: ["rgba(15, 23, 42, 0.3)", "rgba(30, 41, 59, 0.25)"] } },
        axisLine: { lineStyle: { color: "#334155" } },
      },
      series: [
        {
          type: "radar",
          data: [
            {
              value: [scores.news, scores.sentiment, scores.capital, scores.technical],
              name: `${analysis?.stock.name || symbol} 四维评分`,
              symbol: "circle",
              symbolSize: 6,
              lineStyle: { color: "#38bdf8", width: 2 },
              itemStyle: { color: "#38bdf8" },
              areaStyle: { color: "rgba(56, 189, 248, 0.22)" },
            },
          ],
        },
      ],
    };
  }, [analysis, activePreset, customWeights, symbol]);

  const directionBadge = useMemo(() => {
    if (!analysis) return null;
    if (analysis.signal_direction === "bullish") {
      return (
        <span className={`px-2 py-0.5 rounded text-[11px] font-semibold border ${palette.upBg} ${palette.upText} ${palette.upBorder}`}>
          偏多看涨
        </span>
      );
    }
    if (analysis.signal_direction === "bearish") {
      return (
        <span className={`px-2 py-0.5 rounded text-[11px] font-semibold border ${palette.downBg} ${palette.downText} ${palette.downBorder}`}>
          偏空谨慎
        </span>
      );
    }
    return (
      <span className="px-2 py-0.5 rounded text-[11px] font-semibold border bg-slate-700/40 text-slate-300 border-slate-600">
        中性震荡
      </span>
    );
  }, [analysis, palette]);

  async function handleAddNote(e: React.FormEvent) {
    e.preventDefault();
    if (!noteTitle.trim() || !noteContent.trim()) return;
    setSavingNote(true);
    try {
      await onCreateNote(noteTitle.trim(), noteContent.trim());
      setNoteTitle("");
      setNoteContent("");
    } finally {
      setSavingNote(false);
    }
  }

  function handleSliderChange(dim: keyof DimensionWeights, val: number) {
    setDraftWeights((prev) => ({ ...prev, [dim]: val }));
  }

  function applyCustomWeights() {
    const sum = draftWeights.news + draftWeights.sentiment + draftWeights.capital + draftWeights.technical;
    if (sum <= 0) return;
    const normalized: DimensionWeights = {
      news: Math.round((draftWeights.news / sum) * 100),
      sentiment: Math.round((draftWeights.sentiment / sum) * 100),
      capital: Math.round((draftWeights.capital / sum) * 100),
      technical: 0,
    };
    normalized.technical = Math.max(0, 100 - normalized.news - normalized.sentiment - normalized.capital);
    setDraftWeights(normalized);
    onSaveCustomWeights(normalized);
    onRunAnalysis("custom", normalized);
  }

  return (
    <aside className="panel flex flex-col overflow-hidden">
      {/* Header */}
      <div className="panel-header px-3.5 py-2.5 flex items-center justify-between gap-2">
        <div className="flex items-center gap-2 min-w-0">
          <Sparkles className="w-4 h-4 text-sky-400 shrink-0" />
          <h2 className="text-xs font-semibold text-slate-100 truncate">
            多维 AI 研判 · {activePreset?.short_label || activeStrategy}
          </h2>
        </div>
        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={() => {
              setDraftWeights(customWeights);
              setShowSliders((v) => !v);
            }}
            className={`p-1.5 rounded border text-xs transition ${
              showSliders
                ? "bg-sky-500/20 border-sky-500/40 text-sky-300"
                : "bg-terminal-bg border-terminal-border text-slate-400 hover:text-slate-200"
            }`}
            title="调整四维自定义权重"
          >
            <SlidersHorizontal className="w-3.5 h-3.5" />
          </button>
          <button
            id="trigger-ai-analyze-btn"
            type="button"
            disabled={analyzing}
            onClick={() => onRunAnalysis()}
            className="px-2.5 py-1 rounded bg-sky-600 hover:bg-sky-500 disabled:opacity-50 text-white text-xs font-medium inline-flex items-center gap-1.5 transition"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${analyzing ? "animate-spin" : ""}`} />
            {analyzing ? "推演中..." : "立即推演"}
          </button>
        </div>
      </div>

      <div className="p-3.5 space-y-3.5 overflow-y-auto max-h-[760px]">
        {/* Custom Weight Sliders */}
        {showSliders && (
          <div className="p-3 rounded-md bg-terminal-bg border border-terminal-border space-y-2.5">
            <div className="flex items-center justify-between text-xs">
              <span className="font-medium text-slate-200">自定义四维权重滑块</span>
              <span className="text-[11px] text-terminal-muted">保存时自动归一化为 100%</span>
            </div>
            {(
              [
                ["news", "消息催化"],
                ["sentiment", "市场情绪"],
                ["capital", "资金流向"],
                ["technical", "技术结构"],
              ] as const
            ).map(([k, label]) => (
              <div key={k} className="space-y-1">
                <div className="flex justify-between text-[11px] text-slate-300">
                  <label htmlFor={`weight-${k}`}>{label}</label>
                  <span className="font-mono text-sky-300">{draftWeights[k]}%</span>
                </div>
                <input
                  id={`weight-${k}`}
                  type="range"
                  min={0}
                  max={80}
                  step={5}
                  value={draftWeights[k]}
                  onChange={(e) => handleSliderChange(k, Number(e.target.value))}
                  className="w-full"
                />
              </div>
            ))}
            <button
              type="button"
              onClick={applyCustomWeights}
              className="w-full py-1.5 rounded bg-sky-600 hover:bg-sky-500 text-white text-xs font-medium transition"
            >
              保存为自定义策略并重新推演
            </button>
          </div>
        )}

        {/* Overall Score & Mode Banner */}
        <div className="flex items-center justify-between bg-terminal-bg border border-terminal-border rounded-md px-3 py-2.5">
          <div>
            <div className="text-[11px] text-terminal-muted">综合策略评分 (0-100)</div>
            <div className="flex items-baseline gap-2 mt-0.5 tabular-nums">
              <span className="text-2xl font-mono font-bold text-slate-100">
                {analysis ? analysis.overall_score.toFixed(1) : "--"}
              </span>
              {directionBadge}
            </div>
          </div>
          <div className="text-right">
            <span
              className={`inline-flex items-center gap-1 px-2 py-0.5 rounded text-[10px] font-mono border ${
                analysis?.analysis_mode === "llm"
                  ? "bg-sky-500/15 text-sky-300 border-sky-500/40"
                  : "bg-slate-700/40 text-slate-300 border-slate-600"
              }`}
            >
              <Cpu className="w-3 h-3" />
              {analysis?.analysis_mode === "llm" ? "LLM 深度推理" : "规则引擎降级"}
            </span>
            <div className="text-[10px] text-terminal-muted mt-1">
              {analysis?.signal_id ? `信号流水 #${analysis.signal_id}` : "待触发推演"}
            </div>
          </div>
        </div>

        {/* 4D Radar Chart */}
        <div className="bg-terminal-bg border border-terminal-border rounded-md p-1.5">
          <EChartBox option={radarOption} height={195} />
        </div>

        {/* 1-5 Trading Day Multi-Scenario Probability Bar */}
        {analysis && (
          <div className="space-y-2">
            <div className="text-xs font-semibold text-slate-200">
              未来 1–5 交易日多空情景概率推演
            </div>
            {/* Stacked probability bar */}
            <div className="h-3 w-full rounded-full overflow-hidden flex bg-slate-800">
              <div
                style={{
                  width: `${analysis.trend_scenarios.bullish.probability}%`,
                  backgroundColor: palette.upHex,
                }}
                title={`乐观 ${analysis.trend_scenarios.bullish.probability}%`}
              />
              <div
                style={{
                  width: `${analysis.trend_scenarios.neutral.probability}%`,
                  backgroundColor: "#64748b",
                }}
                title={`中性 ${analysis.trend_scenarios.neutral.probability}%`}
              />
              <div
                style={{
                  width: `${analysis.trend_scenarios.bearish.probability}%`,
                  backgroundColor: palette.downHex,
                }}
                title={`悲观 ${analysis.trend_scenarios.bearish.probability}%`}
              />
            </div>

            <div className="space-y-1.5">
              {(
                [
                  ["bullish", analysis.trend_scenarios.bullish, palette.upText],
                  ["neutral", analysis.trend_scenarios.neutral, "text-slate-300"],
                  ["bearish", analysis.trend_scenarios.bearish, palette.downText],
                ] as const
              ).map(([k, sc, textCls]) => (
                <div
                  key={k}
                  className="bg-terminal-bg border border-terminal-border rounded px-2.5 py-2 text-[11px]"
                >
                  <div className="flex items-center justify-between font-medium">
                    <span className={textCls}>{sc.label}</span>
                    <span className="font-mono tabular-nums text-slate-100">
                      {sc.probability}% · 区间 {sc.target_range}
                    </span>
                  </div>
                  <p className="text-slate-400 mt-1 leading-relaxed">
                    触发：{sc.trigger_condition}
                  </p>
                </div>
              ))}
            </div>
          </div>
        )}

        {/* Key Levels + Structured Reasoning Card */}
        {analysis && (() => {
          const prec = analysis.stock.price_precision ?? (analysis.stock.asset_type === "etf" ? 3 : 2);
          return (
          <div className="space-y-2">
            <div className="grid grid-cols-3 gap-1.5 text-[11px] tabular-nums">
              <div className="bg-terminal-bg border border-terminal-border rounded p-2">
                <div className="text-[10px] text-terminal-muted">关键支撑位</div>
                <div className="font-mono font-semibold text-sky-300 mt-0.5">
                  {analysis.key_levels.support_levels[0]?.toFixed(prec) ?? "-"}
                </div>
              </div>
              <div className="bg-terminal-bg border border-terminal-border rounded p-2">
                <div className="text-[10px] text-terminal-muted">上方阻力位</div>
                <div className="font-mono font-semibold text-amber-300 mt-0.5">
                  {analysis.key_levels.resistance_levels[0]?.toFixed(prec) ?? "-"}
                </div>
              </div>
              <div className="bg-terminal-bg border border-terminal-border rounded p-2">
                <div className="text-[10px] text-terminal-muted">逻辑失效位</div>
                <div className={`font-mono font-semibold mt-0.5 ${palette.downText}`}>
                  {analysis.key_levels.invalidation_level?.toFixed(prec) ?? "-"}
                </div>
              </div>
            </div>

            <div className="bg-terminal-bg border border-terminal-border rounded-md p-3">
              <div className="text-[11px] font-semibold text-slate-200 mb-1">
                结构化研判逻辑（基于实测指标）
              </div>
              <p className="text-xs text-slate-300 leading-relaxed whitespace-pre-wrap">
                {analysis.reasoning}
              </p>
            </div>
          </div>
          );
        })()}

        {/* Quick Review Notes */}
        <div className="border-t border-terminal-border pt-3 space-y-2">
          <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-200">
            <BookmarkPlus className="w-3.5 h-3.5 text-amber-400" />
            快捷复盘记录（{symbol}）
          </div>
          <form onSubmit={handleAddNote} className="space-y-1.5">
            <input
              type="text"
              value={noteTitle}
              onChange={(e) => setNoteTitle(e.target.value)}
              placeholder="复盘标题，如：分歧转一致承接观察"
              className="w-full rounded bg-terminal-bg border border-terminal-border px-2.5 py-1.5 text-xs text-slate-100 focus:outline-none focus:border-sky-400"
            />
            <textarea
              rows={2}
              value={noteContent}
              onChange={(e) => setNoteContent(e.target.value)}
              placeholder="记录买卖逻辑、仓位纪律与验证条件..."
              className="w-full rounded bg-terminal-bg border border-terminal-border px-2.5 py-1.5 text-xs text-slate-100 focus:outline-none focus:border-sky-400 resize-none"
            />
            <button
              type="submit"
              disabled={savingNote || !noteTitle.trim() || !noteContent.trim()}
              className="w-full py-1.5 rounded bg-terminal-elevated hover:bg-terminal-hover disabled:opacity-40 border border-terminal-border text-xs text-slate-200 font-medium transition"
            >
              {savingNote ? "保存中..." : "保存复盘笔记"}
            </button>
          </form>

          {notes.length > 0 && (
            <div className="space-y-1.5 pt-1">
              {notes.slice(0, 3).map((n) => (
                <div key={n.id} className="bg-terminal-bg border border-terminal-border rounded p-2 text-[11px]">
                  <div className="flex items-center justify-between text-slate-200 font-medium">
                    <span className="truncate">{n.title}</span>
                    <span className="font-mono text-[10px] text-terminal-muted ml-2 shrink-0">
                      {n.trade_date}
                    </span>
                  </div>
                  <p className="text-slate-400 mt-0.5 line-clamp-2">{n.content}</p>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </aside>
  );
}
