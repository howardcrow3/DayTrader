import { useState } from "react";
import type { InsiderItem, JobStatus } from "../api";
import { useOpenDetail } from "../detail";
import { fmtDate } from "../format";
import { Panel } from "./Panel";

export function money(v: number | null | undefined): string {
  if (v == null) return "–";
  return v >= 1e6 ? `$${(v / 1e6).toFixed(1)}M` : `$${Math.round(v / 1e3)}K`;
}

export function scoreClass(s: number): string {
  return s >= 80 ? "hot" : s >= 65 ? "warm" : "cool";
}

export function who(i: InsiderItem): string {
  if (i.kind === "whale") return i.company;
  if (i.kind === "insider") return `${i.who} · ${i.role}`;
  const seat = i.chamber === "Senate" ? `Sen., ${i.district}` : `Rep., ${i.district}`;
  return `${i.who} (${seat})${i.owner && i.owner !== "Self" ? ` · ${i.owner.toLowerCase()}` : ""}`;
}

export function what(i: InsiderItem): string {
  if (i.kind === "whale") return `${i.cluster.length} wallets bought "${i.outcome}" ${money(i.value)}`;
  if (i.kind === "insider") return `Bought ${money(i.value)}`;
  return `${i.side === "buy" ? "Bought" : i.side === "sell" ? "Sold" : "Exchanged"} ${i.amount}`;
}

type Tab = "all" | "insider" | "congress" | "whale";

export function Insiders({ items, status }: { items: InsiderItem[]; status: Record<string, JobStatus> }) {
  const [tab, setTab] = useState<Tab>("all");
  const open = useOpenDetail();
  const rows = items.filter((i) => tab === "all" || i.kind === tab);
  const setup = [status.insiders, status.congress, status.whales].filter((s) => s && !s.ok && s.error?.startsWith("Set ")).map((s) => s!.error);
  return (
    <Panel title="Smart money" right={
      <div className="seg" role="tablist">
        {(["all", "insider", "congress", "whale"] as Tab[]).map((t) => (
          <button key={t} role="tab" aria-selected={tab === t} className={tab === t ? "on" : ""} onClick={() => setTab(t)}>
            {t === "all" ? "All" : t === "insider" ? "Insiders" : t === "congress" ? "Congress" : "Whales"}
          </button>
        ))}
      </div>}>
      <p className="hint">Insider open-market buys over $250K, congressional stock trades over $50K, and Polymarket markets that several top wallets bought together. Scored 0 to 100.</p>
      {setup.map((m) => <p key={m} className="empty warn">{m}</p>)}
      {rows.length === 0 && !setup.length && <p className="empty">Nothing to show for this tab right now.</p>}
      {rows.length > 0 && rows.every((i) => i.below) && <p className="hint">A quiet stretch: nothing scores 50 or more, so these are the best of the rest.</p>}
      <table className="quotes insiders">
        <tbody>
          {rows.map((i) => (
            <tr key={i.id} className={i.below ? "quiet" : ""} tabIndex={0} onClick={() => open({ kind: "filing", id: i.id })}
              onKeyDown={(e) => e.key === "Enter" && open({ kind: "filing", id: i.id })}>
              <td className="score-cell"><span className={`score ${scoreClass(i.score)}`}>{i.score}</span></td>
              <th scope="row">
                <div>{i.symbol && <span className="sym num">{i.symbol}</span>} <span className={`tag ${i.kind}`}>{i.kind === "insider" ? "Form 4" : i.kind === "whale" ? "Polymarket" : i.chamber}</span>
                  {i.kind !== "whale" && i.cluster.length > 0 && <span className="muted small"> +{i.cluster.length} more</span>}</div>
                <div className="why">{who(i)}</div>
              </th>
              <td className="r">
                <div className={`small num ${i.kind === "congress" && i.side === "sell" ? "down" : ""}`}>{what(i)}</div>
                <div className="muted small">{i.trade_date ? fmtDate(i.trade_date) : ""}{i.kind === "congress" && i.lag_days != null ? ` · filed ${i.lag_days}d later` : ""}</div>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </Panel>
  );
}
