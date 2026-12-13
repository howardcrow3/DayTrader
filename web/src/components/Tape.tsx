import type { Overview } from "../api";
import { useOpenDetail } from "../detail";
import { arrow, dir, fmtChange, fmtDate } from "../format";

/** The ticker strip under the header: indices, then the newest signal of each kind. Slow loop, pauses on hover. */
export function Tape({ data }: { data: Overview | undefined }) {
  const open = useOpenDetail();
  if (!data) return <div className="tape" aria-hidden="true"><div><span className="redact w12 loading" /></div></div>;
  const items: { key: string; name: string; text: string; cls?: string; go?: () => void }[] = [];
  for (const m of data.markets) {
    if (m.quote?.price == null) continue;
    const d = dir(m.quote);
    items.push({ key: m.symbol, name: m.label, text: `${arrow(d)} ${fmtChange(m.quote, m.unit)}`, cls: d, go: () => open({ kind: "quote", symbol: m.symbol, label: m.label, unit: m.unit }) });
  }
  const newest = (k: string) => data.insiders.filter((i) => i.kind === k).sort((a, b) => (b.filed ?? "").localeCompare(a.filed ?? ""))[0];
  const money = (v: number | null) => (v == null ? "" : v >= 1e6 ? `$${(v / 1e6).toFixed(1)}M` : `$${Math.round(v / 1e3)}K`);
  const ins = newest("insider");
  if (ins) items.push({ key: "ins", name: "Form 4", text: `${ins.symbol} ${(ins.role ?? "insider").toLowerCase()} buys ${money(ins.value)}`, go: () => open({ kind: "filing", id: ins.id }) });
  const cong = newest("congress");
  if (cong) items.push({ key: "cong", name: cong.chamber ?? "Congress", text: `${cong.symbol} ${cong.side ?? "trade"} ${cong.amount ?? ""}`.trim(), go: () => open({ kind: "filing", id: cong.id }) });
  const whale = newest("whale");
  if (whale) items.push({ key: "whale", name: "Whales", text: `${whale.wallets?.length || "several"} wallets · ${whale.company}`, go: () => open({ kind: "filing", id: whale.id }) });
  const story = data.stories[0];
  if (story) items.push({ key: "story", name: "News", text: story.title, go: () => open({ kind: "story", id: story.id }) });
  const today = new Date().toISOString().slice(0, 10);
  const fomc = data.calendar.find((e) => /fomc/i.test(`${e.kind} ${e.title}`) && e.date >= today);
  if (fomc) items.push({ key: "fomc", name: "FOMC", text: fmtDate(fomc.date) });
  if (!items.length) return null;
  const row = (copy: number) => items.map((it) => (
    <button key={`${copy}-${it.key}`} tabIndex={copy ? -1 : 0} onClick={it.go} disabled={!it.go}>
      <b>{it.name}</b><span className={it.cls}>{it.text}</span>
    </button>
  ));
  return (
    <div className="tape" role="marquee" aria-label="Ticker">
      <div style={{ animationDuration: `${Math.max(40, items.length * 7)}s` }}>{row(0)}<span aria-hidden="true">{row(1)}</span></div>
    </div>
  );
}
