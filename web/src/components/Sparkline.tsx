import type { Point } from "../api";

/** Tiny intraday line with a dashed previous-close baseline. */
export function Sparkline({ points, base, dir, height = 26 }: { points: Point[]; base?: number | null; dir: string; height?: number }) {
  if (!points || points.length < 2) return <svg className="spark" viewBox="0 0 120 28" aria-hidden="true" style={{ height }} />;
  const vals = points.map((p) => p[1]);
  if (base != null) vals.push(base);
  const lo = Math.min(...vals), hi = Math.max(...vals);
  const t0 = points[0][0], t1 = points[points.length - 1][0];
  const x = (t: number) => ((t - t0) / (t1 - t0 || 1)) * 120;
  const y = (v: number) => 26 - ((v - lo) / (hi - lo || 1)) * 24;
  const d = points.map((p, i) => `${i ? "L" : "M"}${x(p[0]).toFixed(1)} ${y(p[1]).toFixed(1)}`).join(" ");
  return (
    <svg className="spark" viewBox="0 0 120 28" preserveAspectRatio="none" aria-hidden="true" style={{ height }}>
      {base != null && <line x1="0" x2="120" y1={y(base)} y2={y(base)} className="baseline" />}
      <path d={d} className={`line ${dir}`} />
    </svg>
  );
}
