import type { SectorItem } from "../api";
import { useOpenDetail } from "../detail";
import { arrow, dir, fmtChange } from "../format";

/** Diverging fill: red for down, green for up, gray near zero; the signed number always shows. */
export function heat(pct: number | null | undefined): string {
  if (pct == null) return "var(--ground)";
  const a = Math.min(Math.abs(pct) / 2, 1);
  const c = pct >= 0 ? "61,220,132" : "255,107,107";
  return `rgba(${c},${(0.02 + a * 0.1).toFixed(3)})`;
}

export function Sectors({ items }: { items: SectorItem[] }) {
  const open = useOpenDetail();
  const sorted = [...items].sort((a, b) => (b.quote?.change_pct ?? -99) - (a.quote?.change_pct ?? -99));
  return (
    <div className="heat">
      {sorted.map((s) => (
        <button key={s.symbol} className="cell" style={{ background: heat(s.quote?.change_pct) }}
          onClick={() => open({ kind: "quote", symbol: s.symbol, label: `${s.label} (${s.symbol})` })}>
          <span className="cell-name">{s.label}</span>
          {s.quote?.change_pct == null ? <span className="cell-val"><span className="redact w6" /></span>
            : <span className={`cell-val num ${dir(s.quote)}`}>{arrow(dir(s.quote))} {fmtChange(s.quote)}</span>}
        </button>
      ))}
    </div>
  );
}
