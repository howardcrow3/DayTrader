import type { Macro } from "../api";
import { useOpenDetail } from "../detail";
import { fmtDate, fmtMacro } from "../format";

function MiniLine({ series, tone }: { series: [string, number][]; tone: string }) {
  if (series.length < 2) return null;
  const vals = series.map((s) => s[1]);
  const lo = Math.min(...vals), hi = Math.max(...vals);
  const d = series.map((s, i) => `${i ? "L" : "M"}${((i / (series.length - 1)) * 120).toFixed(1)} ${(30 - ((s[1] - lo) / (hi - lo || 1)) * 28).toFixed(1)}`).join(" ");
  const zero = lo < 0 && hi > 0 ? 30 - ((0 - lo) / (hi - lo)) * 28 : null;
  return (
    <svg className="mini" viewBox="0 0 120 32" preserveAspectRatio="none" aria-hidden="true">
      {zero != null && <line x1="0" x2="120" y1={zero} y2={zero} className="baseline" />}
      <path d={d} className={`line series ${tone}`} />
    </svg>
  );
}

export function Economy({ items }: { items: Macro[] }) {
  const open = useOpenDetail();
  if (!items.length) return <p className="voice">Nothing from FRED <b>yet.</b></p>;
  return (
    <div className="macro">
      {items.map((m) => {
        const delta = m.latest && m.prior ? m.latest[1] - m.prior[1] : null;
        // Good or bad news, not up or down: rising unemployment is red, rising payrolls green.
        const toneOf = (d: number | null) => (!m.good || d == null || d === 0 ? "" : (d > 0) === (m.good === "up") ? "good" : "bad");
        const pts = m.series.slice(-36);
        const trend = pts.length > 1 ? pts[pts.length - 1][1] - pts[0][1] : null;
        return (
          <button key={m.fred} className="mcard" onClick={() => open({ kind: "macro", id: m.fred })} title={m.note}>
            <span className="mlabel">{m.label}</span>
            <span className="mval num">{m.latest ? fmtMacro(m.latest[1], m.unit, m.decimals) : <span className="redact w6" />}</span>
            <span className="msub">
              {m.latest ? fmtDate(m.latest[0]) : ""}
              {m.prior ? ` · prior ${fmtMacro(m.prior[1], m.unit, m.decimals)}` : ""}
              {delta != null && delta !== 0 ? <span className={`arrow ${toneOf(delta)}`}>{delta > 0 ? " ▲" : " ▼"}</span> : ""}
            </span>
            <MiniLine series={pts} tone={toneOf(trend)} />
          </button>
        );
      })}
    </div>
  );
}
