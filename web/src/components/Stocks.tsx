import { useState } from "react";
import type { StockItem } from "../api";
import { useOpenDetail } from "../detail";
import { arrow, dir, fmtChange, fmtPrice } from "../format";
import { Panel } from "./Panel";
import { Sparkline } from "./Sparkline";

export function Stocks({ trending, watchlist }: { trending: StockItem[]; watchlist: StockItem[] }) {
  const [tab, setTab] = useState<"news" | "watch">("news");
  const open = useOpenDetail();
  const rows = tab === "news" ? trending : watchlist;
  return (
    <Panel title="Stocks" right={
      <div className="seg" role="tablist">
        <button role="tab" aria-selected={tab === "news"} className={tab === "news" ? "on" : ""} onClick={() => setTab("news")}>In the news</button>
        <button role="tab" aria-selected={tab === "watch"} className={tab === "watch" ? "on" : ""} onClick={() => setTab("watch")}>Watchlist</button>
      </div>}>
      {tab === "news" && <p className="hint">Rotates with the news: Yahoo trending plus how many outlets cover each name.</p>}
      {rows.length === 0 && <p className="empty">{tab === "news" ? "Waiting for the first news refresh." : "Add tickers to the watchlist in config.toml."}</p>}
      <table className="quotes">
        <tbody>
          {rows.map((r) => {
            const q = r.quote, d = dir(q);
            return (
              <tr key={r.symbol} onClick={() => open({ kind: "quote", symbol: r.symbol })} tabIndex={0}
                onKeyDown={(e) => e.key === "Enter" && open({ kind: "quote", symbol: r.symbol })}>
                <th scope="row">
                  <div><span className="sym num">{r.symbol}</span>{r.outlets ? <span className="muted small"> {r.outlets} {r.outlets === 1 ? "outlet" : "outlets"}</span> : null}
                    {r.insider && <span className={`tag ${r.insider.kind}`} title={`Score ${r.insider.score}`}
                      onClick={(e) => { e.stopPropagation(); open({ kind: "filing", id: r.insider!.id }); }}>{r.insider.label}</span>}</div>
                  <div className="why">{r.headline ?? q?.name ?? ""}</div>
                </th>
                <td className="r num">
                  {q?.price == null ? <><div><span className="redact w6" /></div><div className="small"><span className="redact w4" /></div></> : <>
                    <div>{fmtPrice(q.price)}</div>
                    <div className={`small ${d}`}>{arrow(d)} {fmtChange(q)}</div>
                  </>}
                </td>
                <td className="spark-cell"><Sparkline points={q?.points ?? []} base={q?.prev_close} dir={d} /></td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </Panel>
  );
}
