import { LineChart } from "echarts/charts";
import { DataZoomComponent, GridComponent, MarkLineComponent, TooltipComponent } from "echarts/components";
import * as echarts from "echarts/core";
import { SVGRenderer } from "echarts/renderers";

echarts.use([LineChart, GridComponent, TooltipComponent, DataZoomComponent, MarkLineComponent, SVGRenderer]);
import { useEffect, useRef } from "react";

function css(name: string) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

/** Full history of one indicator with a hover tooltip and a zoom slider. */
export function MacroChart({ series, unit, decimals, label }: { series: [string, number][]; unit: string; decimals: number; label: string }) {
  const el = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!el.current) return;
    const chart = echarts.init(el.current, undefined, { renderer: "svg" });
    const start = series.length > 120 ? Math.max(0, 100 - (120 / series.length) * 100 * (series.length > 2000 ? 4 : 1)) : 0;
    chart.setOption({
      animation: false,
      grid: { left: 48, right: 16, top: 16, bottom: 56 },
      tooltip: {
        trigger: "axis",
        backgroundColor: css("--surface-2"), borderColor: css("--border"), textStyle: { color: css("--text") },
        valueFormatter: (v: number) => `${v.toFixed(decimals)}${unit === "%" ? "%" : unit === "k" ? "k" : ""}`,
      },
      xAxis: { type: "time", axisLine: { lineStyle: { color: css("--border") } }, axisLabel: { color: css("--text-2") } },
      yAxis: { type: "value", scale: true, splitLine: { lineStyle: { color: css("--grid") } }, axisLabel: { color: css("--text-2") } },
      dataZoom: [{ type: "inside", start }, { type: "slider", start, height: 20, bottom: 12, borderColor: css("--border"), textStyle: { color: css("--text-2") } }],
      series: [{
        name: label, type: "line", showSymbol: false, data: series, lineStyle: { width: 2, color: css("--series") }, itemStyle: { color: css("--series") },
        markLine: unit && series.some((s) => s[1] < 0) ? { silent: true, symbol: "none", data: [{ yAxis: 0 }], lineStyle: { color: css("--text-2"), type: "dashed" } } : undefined,
      }],
    });
    const ro = new ResizeObserver(() => chart.resize());
    ro.observe(el.current);
    return () => { ro.disconnect(); chart.dispose(); };
  }, [series, unit, decimals, label]);
  return <div ref={el} className="macro-chart" />;
}
