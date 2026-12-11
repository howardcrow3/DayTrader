import type { SectorItem } from "../api";
import { useOpenDetail } from "../detail";
import { fmtChange } from "../format";

/** Diverging fill: red for down, green for up, gray near zero; the signed number always shows. */
export function heat(pct: number | null | undefined): string {
  if (pct == null) return "var(--neutral)";
  const a = Math.min(Math.abs(pct) / 2, 1);
  const c = pct >= 0 ? "46,160,90" : "214,69,69";
  return `rgba(${c},${(0.15 + a * 0.6).toFixed(2)})`;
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
          <span className="cell-val num">{fmtChange(s.quote)}</span>
        </button>
      ))}
    </div>
  );
}
