import { AreaSeries, ColorType, createChart, LineStyle, type IChartApi, type UTCTimestamp } from "lightweight-charts";
import { useEffect, useRef } from "react";
import type { Point } from "../api";

function css(name: string) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

/** Price history with crosshair; dashed line = previous close (intraday ranges only). */
export function PriceChart({ points, base, up, intraday }: { points: Point[]; base?: number | null; up: boolean; intraday: boolean }) {
  const el = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  useEffect(() => {
    if (!el.current) return;
    const color = up ? css("--up") : css("--down");
    const chart = createChart(el.current, {
      autoSize: true,
      layout: { background: { type: ColorType.Solid, color: "transparent" }, textColor: css("--text-2"), fontFamily: "Inter, system-ui, sans-serif" },
      grid: { vertLines: { color: css("--grid") }, horzLines: { color: css("--grid") } },
      rightPriceScale: { borderVisible: false },
      timeScale: { borderVisible: false, timeVisible: intraday, secondsVisible: false },
      localization: {
        timeFormatter: (t: number) => new Date(t * 1000).toLocaleString("en-US", intraday
          ? { timeZone: "America/New_York", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }
          : { month: "short", day: "numeric", year: "numeric" }),
      },
    });
    const series = chart.addSeries(AreaSeries, { lineColor: color, topColor: color + "33", bottomColor: color + "00", lineWidth: 2 });
    const seen = new Set<number>();
    series.setData(points.filter(([t]) => (seen.has(t) ? false : (seen.add(t), true))).map(([t, v]) => ({ time: t as UTCTimestamp, value: v })));
    if (base != null && intraday) series.createPriceLine({ price: base, color: css("--text-2"), lineStyle: LineStyle.Dashed, lineWidth: 1, title: "prev close" });
    chart.timeScale().fitContent();
    chartRef.current = chart;
    return () => chart.remove();
  }, [points, base, up, intraday]);
  return <div ref={el} className="price-chart" />;
}
