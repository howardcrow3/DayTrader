import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api, type Signal } from "../api";
import { useOpenDetail } from "../detail";
import { ago } from "../format";
import { Panel } from "./Panel";

const KIND: Record<Signal["kind"], string> = { converge: "Several sources", topic: "News surge", gauge: "Gauge", odds: "Odds", world: "World", lead: "Price first", supply: "Energy and shipping" };

/** The few things across every panel that are out of the ordinary right now, strongest first. */
export function Signals() {
  const { data } = useQuery({ queryKey: ["signals"], queryFn: api.signals, refetchInterval: 120_000 });
  const open = useOpenDetail();
  const [all, setAll] = useState(false);
  const rows = data?.signals ?? [], shown = all ? rows : rows.slice(0, 10);
  const act = (s: Signal) => {
    if (s.story_id) open({ kind: "story", id: s.story_id });
    else if (s.symbol) open({ kind: "quote", symbol: s.symbol });
    else if (s.url) window.open(s.url, "_blank", "noopener");
  };
  return (
    <Panel title="Signals" right={data && <span className="muted panel-note">{rows.length ? `${rows.length} now` : ""}</span>}>
      {!data ? <p className="voice">Reading the <b>room.</b></p>
        : rows.length === 0 ? <p className="empty">Nothing out of the ordinary right now. This fills in when a stock shows up in several places at once, a news topic surges, or a gauge reaches an extreme.</p>
        : (
          <ul className="signals">
            {shown.map((s) => {
              const live = Boolean(s.story_id || s.symbol || s.url);
              return (
                <li key={s.id}>
                  <button className={`signal ${s.tone}`} onClick={() => act(s)} disabled={!live} title={live ? "Open" : undefined}>
                    <span className="signal-kind">{KIND[s.kind]}{s.url && !s.story_id && !s.symbol ? " ↗" : ""}</span>
                    <span className="signal-title">{s.title}</span>
                    {s.detail && <span className="signal-detail muted">{s.detail}</span>}
                  </button>
                </li>
              );
            })}
          </ul>
        )}
      {data && rows.length > 0 && <p className="age">Checked {ago(data.at)}{rows.length > 10 && <> · <button className="link" onClick={() => setAll(!all)}>{all ? "Show the top 10" : `Show all ${rows.length}`}</button></>}</p>}
    </Panel>
  );
}
