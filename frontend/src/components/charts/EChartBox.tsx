"use client";

import { useEffect, useRef } from "react";
import type { EChartsOption } from "echarts";
import type { EChartsType } from "echarts/core";

interface EChartBoxProps {
  option: EChartsOption;
  className?: string;
  height?: number | string;
  /** When changed, forces a clean notMerge replace; otherwise performs flicker-free incremental diff update. */
  resetKey?: string;
}

let _echartsCorePromise: Promise<typeof import("echarts/core")> | null = null;

function loadModularECharts(): Promise<typeof import("echarts/core")> {
  if (!_echartsCorePromise) {
    _echartsCorePromise = Promise.all([
      import("echarts/core"),
      import("echarts/charts"),
      import("echarts/components"),
      import("echarts/renderers"),
    ]).then(([core, charts, comps, renderers]) => {
      core.use([
        charts.LineChart,
        charts.BarChart,
        charts.GaugeChart,
        charts.RadarChart,
        comps.GridComponent,
        comps.TooltipComponent,
        comps.LegendComponent,
        comps.MarkLineComponent,
        comps.MarkPointComponent,
        comps.RadarComponent,
        comps.AxisPointerComponent,
        renderers.CanvasRenderer,
      ]);
      return core;
    });
  }
  return _echartsCorePromise;
}

export function EChartBox({
  option,
  className = "",
  height = 220,
  resetKey,
}: EChartBoxProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<EChartsType | null>(null);
  const prevResetKeyRef = useRef<string | undefined>(resetKey);

  useEffect(() => {
    let disposed = false;
    let ro: ResizeObserver | null = null;

    async function mount() {
      const echarts = await loadModularECharts();
      if (disposed || !containerRef.current) return;
      const instance = echarts.init(containerRef.current, undefined, { renderer: "canvas" });
      chartRef.current = instance;
      instance.setOption(option as Parameters<EChartsType["setOption"]>[0], true);

      ro = new ResizeObserver(() => {
        if (!disposed) {
          instance.resize();
        }
      });
      ro.observe(containerRef.current);
    }

    mount();

    return () => {
      disposed = true;
      ro?.disconnect();
      chartRef.current?.dispose();
      chartRef.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (!chartRef.current) return;
    const keyChanged = prevResetKeyRef.current !== resetKey;
    prevResetKeyRef.current = resetKey;
    if (keyChanged || resetKey === undefined) {
      chartRef.current.setOption(option as Parameters<EChartsType["setOption"]>[0], true);
    } else {
      chartRef.current.setOption(option as Parameters<EChartsType["setOption"]>[0], {
        notMerge: false,
        lazyUpdate: true,
      });
    }
  }, [option, resetKey]);

  return (
    <div
      ref={containerRef}
      className={`w-full ${className}`}
      style={{ height: typeof height === "number" ? `${height}px` : height }}
    />
  );
}
