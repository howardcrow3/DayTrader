import type { Macro, Overview } from "../api";
import { useOpenDetail } from "../detail";
import { dir, fmtChange, fmtDate, fmtMacro, fmtPrice } from "../format";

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

type EconStock = NonNullable<Overview["economy_stocks"]>[number];

export function Economy({ items, stocks = [] }: { items: Macro[]; stocks?: EconStock[] }) {
  const open = useOpenDetail();
  if (!items.length) return <p className="voice">Nothing from FRED <b>yet.</b></p>;
  // The main list first, then each titled group (freight and shipping) with the stocks that belong to it.
  const groups: (string | null)[] = [null];
  for (const g of [...items.map((m) => m.group ?? null), ...stocks.map((s) => s.group ?? null)]) if (!groups.includes(g)) groups.push(g);
  const card = (m: Macro) => {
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
  };
  const stock = (s: EconStock) => {
    const d = dir(s.quote);
    const tone = d === "up" ? "good" : d === "down" ? "bad" : "";
    const pts: [string, number][] = (s.quote?.points ?? []).map((p, i) => [String(i), p[1]]);
    return (
      <button key={s.symbol} className="mcard" onClick={() => open({ kind: "quote", symbol: s.symbol, label: s.label })} title={`${s.label} (${s.symbol}) share price`}>
        <span className="mlabel">{s.label}</span>
        <span className="mval num">{s.quote?.price != null ? fmtPrice(s.quote.price) : <span className="redact w6" />}</span>
        <span className="msub">{s.symbol} · <span className={`arrow ${tone}`}>{fmtChange(s.quote)}</span> today</span>
        <MiniLine series={pts} tone={tone} />
      </button>
    );
  };
  return (
    <div className="macro">
      {groups.map((g) => {
        const ms = items.filter((m) => (m.group ?? null) === g), ss = stocks.filter((s) => (s.group ?? null) === g);
        if (!ms.length && !ss.length) return null;
        return [g && <h4 key={`g:${g}`} className="mgroup">{g}</h4>, ...ms.map(card), ...ss.map(stock)];
      })}
    </div>
  );
}
