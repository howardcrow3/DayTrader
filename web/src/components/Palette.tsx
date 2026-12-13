import { useEffect, useMemo, useRef, useState } from "react";
import type { Overview } from "../api";
import type { DetailTarget } from "../detail";

interface Item { group: string; label: string; hint?: string; run: () => void }

/** Cmd+K (Ctrl+K): jump to a panel, open a stock or a story, or run an action, from the keyboard. */
export function Palette({ overview, open, actions, onClose }: {
  overview: Overview | undefined; open: (t: DetailTarget) => void; actions: { label: string; run: () => void }[]; onClose: () => void;
}) {
  const [q, setQ] = useState("");
  const [at, setAt] = useState(0);
  const list = useRef<HTMLUListElement>(null);

  const items = useMemo<Item[]>(() => {
    const out: Item[] = [];
    const seen = new Set<string>();
    const stock = (symbol: string, label?: string, unit?: string) => {
      if (seen.has(symbol)) return;
      seen.add(symbol);
      out.push({ group: "Quote", label: label ? `${label}` : symbol, hint: symbol, run: () => open({ kind: "quote", symbol, label, unit }) });
    };
    document.querySelectorAll<HTMLElement>(".panel[aria-label]").forEach((el) => {
      const name = el.getAttribute("aria-label") ?? "";
      out.push({ group: "Panel", label: name, run: () => el.scrollIntoView({ behavior: "smooth", block: "start" }) });
    });
    for (const a of actions) out.push({ group: "Action", ...a });
    for (const m of overview?.markets ?? []) stock(m.symbol, m.label, m.unit);
    for (const w of [...(overview?.watchlist ?? []), ...(overview?.trending ?? [])]) stock(w.symbol);
    for (const s of overview?.sectors ?? []) stock(s.symbol, s.label);
    for (const s of overview?.stories ?? []) out.push({ group: "Story", label: s.title, hint: s.tickers.slice(0, 3).join(" "), run: () => open({ kind: "story", id: s.id }) });
    return out;
  }, [overview, open, actions]);

  const shown = useMemo(() => {
    const words = q.trim().toLowerCase().split(/\s+/).filter(Boolean);
    const hits = words.length === 0 ? items.filter((i) => i.group !== "Story")
      : items.filter((i) => { const text = `${i.label} ${i.hint ?? ""} ${i.group}`.toLowerCase(); return words.every((w) => text.includes(w)); });
    const typed = q.trim().toUpperCase();
    if (/^[A-Z^][A-Z0-9.=^-]{0,9}$/.test(typed) && !items.some((i) => i.group === "Quote" && i.hint === typed))
      hits.unshift({ group: "Quote", label: `Open ${typed}`, hint: "any ticker", run: () => open({ kind: "quote", symbol: typed }) });
    return hits.slice(0, 40);
  }, [items, q, open]);

  useEffect(() => setAt(0), [q]);
  useEffect(() => { list.current?.children[at]?.scrollIntoView({ block: "nearest" }); }, [at]);
  const pick = (i: Item | undefined) => { if (!i) return; onClose(); i.run(); };
  const key = (e: React.KeyboardEvent) => {
    if (e.key === "ArrowDown") { e.preventDefault(); setAt((n) => Math.min(shown.length - 1, n + 1)); }
    else if (e.key === "ArrowUp") { e.preventDefault(); setAt((n) => Math.max(0, n - 1)); }
    else if (e.key === "Enter") { e.preventDefault(); pick(shown[at]); }
    else if (e.key === "Escape") onClose();
  };
  return (
    <div className="backdrop palette-back" onClick={(e) => e.target === e.currentTarget && onClose()}>
      <div className="palette" role="dialog" aria-label="Go to anything">
        <input autoFocus value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={key} placeholder="Go to a panel, a ticker, a story, or an action" aria-label="Search everything" />
        <ul ref={list} role="listbox">
          {shown.length === 0 && <li className="muted palette-none">Nothing matches.</li>}
          {shown.map((i, n) => (
            <li key={`${i.group}:${i.label}:${n}`} role="option" aria-selected={n === at} className={n === at ? "on" : ""} onMouseEnter={() => setAt(n)} onClick={() => pick(i)}>
              <span className="palette-group">{i.group}</span><span className="palette-label">{i.label}</span>{i.hint && <span className="palette-hint num">{i.hint}</span>}
            </li>
          ))}
        </ul>
        <p className="palette-foot muted">↑ ↓ to move · Enter to open · Esc to close</p>
      </div>
    </div>
  );
}
