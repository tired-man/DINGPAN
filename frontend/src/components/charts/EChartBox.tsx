"use client";

import { useEffect, useRef } from "react";
import type { ECharts, EChartsOption } from "echarts";

interface EChartBoxProps {
  option: EChartsOption;
  className?: string;
  height?: number | string;
}

export function EChartBox({ option, className = "", height = 220 }: EChartBoxProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<ECharts | null>(null);

  useEffect(() => {
    let disposed = false;
    let ro: ResizeObserver | null = null;

    async function mount() {
      const echarts = await import("echarts");
      if (disposed || !containerRef.current) return;
      const instance = echarts.init(containerRef.current, undefined, { renderer: "canvas" });
      chartRef.current = instance;
      instance.setOption(option, true);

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
    if (chartRef.current) {
      chartRef.current.setOption(option, true);
    }
  }, [option]);

  return (
    <div
      ref={containerRef}
      className={`w-full ${className}`}
      style={{ height: typeof height === "number" ? `${height}px` : height }}
    />
  );
}
