"use client";

import { memo, useMemo } from "react";
import type { EChartsOption } from "echarts";
import { EChartBox } from "@/components/charts/EChartBox";
import { formatAmountCN, getMarketPalette } from "@/lib/colors";
import type { ColorSchemeMode, MinuteResponse } from "@/lib/types";

interface IntradayChartProps {
  data: MinuteResponse | null;
  loading: boolean;
  colorScheme: ColorSchemeMode;
}

export const IntradayChart = memo(function IntradayChart({ data, loading, colorScheme }: IntradayChartProps) {
  const palette = getMarketPalette(colorScheme);
  const prec = data?.stock.price_precision ?? (data?.stock.asset_type === "etf" ? 3 : 2);

  const option: EChartsOption = useMemo(() => {
    const points = data?.points || [];
    const preClose = data?.pre_close || (points[0]?.price ?? 0);
    if (!points.length || preClose <= 0) {
      return { backgroundColor: "transparent" };
    }

    const times = points.map((p) => p.time);
    const prices = points.map((p) => p.price);
    const avgs = points.map((p) => p.avg_price);
    const vols = points.map((p, idx) => {
      const prevP = idx > 0 ? points[idx - 1].price : preClose;
      const isUp = p.price >= prevP;
      return {
        value: p.volume,
        itemStyle: { color: isUp ? `${palette.upHex}aa` : `${palette.downHex}aa` },
      };
    });

    // Symmetric Y-axis centered strictly on pre_close
    let maxDev = 0;
    for (const p of points) {
      maxDev = Math.max(maxDev, Math.abs(p.price - preClose), Math.abs(p.avg_price - preClose));
    }
    const minBand = preClose * 0.008;
    const halfSpan = Math.max(maxDev * 1.15, minBand);
    const yMin = Number((preClose - halfSpan).toFixed(prec));
    const yMax = Number((preClose + halfSpan).toFixed(prec));
    const latestPrice = prices[prices.length - 1];
    const lineColor = latestPrice >= preClose ? palette.upHex : palette.downHex;

    return {
      backgroundColor: "#0b1017",
      animation: false,
      axisPointer: {
        link: [{ xAxisIndex: "all" }],
        lineStyle: { color: "#475569", type: "dashed" },
      },
      tooltip: {
        trigger: "axis",
        axisPointer: { type: "cross" },
        backgroundColor: "#111822",
        borderColor: "#243244",
        textStyle: { color: "#e6edf5", fontSize: 11, fontFamily: "JetBrains Mono, monospace" },
        formatter: (params: unknown) => {
          const arr = Array.isArray(params) ? params : [params];
          const first = arr[0] as { dataIndex?: number } | undefined;
          const idx = first?.dataIndex ?? -1;
          const pt = points[idx];
          if (!pt) return "";
          const sign = pt.pct_chg > 0 ? "+" : "";
          const color = pt.pct_chg >= 0 ? palette.upHex : palette.downHex;
          return [
            `<div style="font-weight:600;margin-bottom:4px">${data?.trade_date || ""} ${pt.time}</div>`,
            `<div>现价: <span style="color:${color};font-weight:700">${pt.price.toFixed(prec)}</span> (${sign}${pt.pct_chg.toFixed(2)}%)</div>`,
            `<div>均价: <span style="color:#fbbf24">${pt.avg_price.toFixed(prec)}</span></div>`,
            `<div>分时量: ${Math.round(pt.volume)} 手 · 额: ${formatAmountCN(pt.amount)}</div>`,
          ].join("");
        },
      },
      grid: [
        { left: 56, right: 54, top: 18, height: "64%" },
        { left: 56, right: 54, top: "77%", height: "16%" },
      ],
      xAxis: [
        {
          type: "category",
          gridIndex: 0,
          data: times,
          boundaryGap: false,
          axisLine: { lineStyle: { color: "#1f2a38" } },
          axisTick: { show: false },
          axisLabel: { show: false },
          splitLine: { show: true, lineStyle: { color: "rgba(31,42,56,0.4)" } },
        },
        {
          type: "category",
          gridIndex: 1,
          data: times,
          boundaryGap: false,
          axisLine: { lineStyle: { color: "#1f2a38" } },
          axisTick: { show: false },
          axisLabel: {
            color: "#64748b",
            fontSize: 10,
            interval: (index: number, value: string) =>
              value === "09:30" || value === "10:30" || value === "11:30" || value === "14:00" || value === "15:00" || index === times.length - 1,
          },
        },
      ],
      yAxis: [
        {
          type: "value",
          gridIndex: 0,
          min: yMin,
          max: yMax,
          splitNumber: 4,
          splitLine: { lineStyle: { color: "rgba(31,42,56,0.45)" } },
          axisLabel: {
            color: (val?: string | number) => {
              const num = Number(val ?? 0);
              if (num > preClose + 1e-6) return palette.upHex;
              if (num < preClose - 1e-6) return palette.downHex;
              return "#94a3b8";
            },
            fontSize: 10,
            fontFamily: "JetBrains Mono, monospace",
            formatter: (v: number) => v.toFixed(prec),
          },
        },
        {
          type: "value",
          gridIndex: 0,
          position: "right",
          min: yMin,
          max: yMax,
          splitNumber: 4,
          splitLine: { show: false },
          axisLabel: {
            color: (val?: string | number) => {
              const num = Number(val ?? 0);
              if (num > preClose + 1e-6) return palette.upHex;
              if (num < preClose - 1e-6) return palette.downHex;
              return "#94a3b8";
            },
            fontSize: 10,
            fontFamily: "JetBrains Mono, monospace",
            formatter: (v: number) => {
              const pct = ((v / preClose - 1) * 100);
              return `${pct > 0 ? "+" : ""}${pct.toFixed(2)}%`;
            },
          },
        },
        {
          type: "value",
          gridIndex: 1,
          splitNumber: 2,
          splitLine: { show: false },
          axisLabel: {
            color: "#64748b",
            fontSize: 9,
            formatter: (v: number) => (v >= 10000 ? `${(v / 10000).toFixed(1)}万` : `${Math.round(v)}`),
          },
        },
      ],
      series: [
        {
          name: "分时价",
          type: "line",
          xAxisIndex: 0,
          yAxisIndex: 0,
          data: prices,
          showSymbol: false,
          lineStyle: { color: lineColor, width: 1.8 },
          areaStyle: {
            color: {
              type: "linear",
              x: 0,
              y: 0,
              x2: 0,
              y2: 1,
              colorStops: [
                { offset: 0, color: `${lineColor}33` },
                { offset: 1, color: `${lineColor}03` },
              ],
            },
          },
          markLine: {
            symbol: "none",
            silent: true,
            lineStyle: { color: "#64748b", type: "dashed", width: 1 },
            label: {
              show: true,
              position: "insideStartTop",
              formatter: `昨收 ${preClose.toFixed(prec)}`,
              color: "#94a3b8",
              fontSize: 10,
            },
            data: [{ yAxis: preClose }],
          },
        },
        {
          name: "均价 VWAP",
          type: "line",
          xAxisIndex: 0,
          yAxisIndex: 0,
          data: avgs,
          showSymbol: false,
          lineStyle: { color: "#fbbf24", width: 1.3 },
        },
        {
          name: "分时量",
          type: "bar",
          xAxisIndex: 1,
          yAxisIndex: 2,
          data: vols,
          barMaxWidth: 5,
        },
      ],
    };
  }, [data, palette.upHex, palette.downHex, prec]);

  return (
    <div className="relative bg-[#0b1017] min-h-[410px]">
      {loading && (
        <div className="absolute inset-0 z-10 flex items-center justify-center bg-[#0b1017]/70 text-xs text-slate-400">
          正在加载当日分时与均价线...
        </div>
      )}
      {!loading && (!data || !data.points.length) ? (
        <div className="h-[410px] flex items-center justify-center text-xs text-terminal-muted">
          暂无当日分时走势数据
        </div>
      ) : (
        <EChartBox option={option} height={410} resetKey={data?.stock.symbol} />
      )}
    </div>
  );
});
