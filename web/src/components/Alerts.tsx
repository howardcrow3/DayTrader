import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type Alert, type MonitorDraft } from "../api";
import { useOpenDetail } from "../detail";
import { ago } from "../format";
import { Panel } from "./Panel";

const KINDS: { key: MonitorDraft["kind"]; label: string }[] = [
  { key: "price", label: "Price level" }, { key: "move", label: "Daily move" }, { key: "keyword", label: "News words" }, { key: "signal", label: "Signals" },
];
const canNotify = typeof window !== "undefined" && "Notification" in window;

/** Things you asked to be told about: the alerts they raised, and the monitors themselves. */
export function Alerts() {
  const qc = useQueryClient();
  const { data } = useQuery({ queryKey: ["monitors"], queryFn: api.monitors, refetchInterval: 30_000 });
  const open = useOpenDetail();
  const [tab, setTab] = useState<"alerts" | "monitors">("alerts");
  const [draft, setDraft] = useState<MonitorDraft>({ kind: "price", symbol: "", op: "above", value: "", words: "", only: "" });
  const [why, setWhy] = useState<string | null>(null);
  const [notify, setNotify] = useState(canNotify ? Notification.permission : "denied");
  const told = useRef<Set<string> | null>(null);
  const refresh = () => qc.invalidateQueries({ queryKey: ["monitors"] });

  // A browser notification for each alert that arrives while the page is open. Alerts already there
  // when the page loads are not announced again.
  useEffect(() => {
    if (!data) return;
    if (told.current === null) { told.current = new Set(data.alerts.map((a) => a.id)); return; }
    for (const a of data.alerts) {
      if (told.current.has(a.id)) continue;
      told.current.add(a.id);
      if (canNotify && Notification.permission === "granted") {
        try { new Notification(a.title, { body: `${a.monitor}. ${a.detail ?? ""}`.trim(), tag: a.id }); } catch { /* some browsers only allow this from a service worker */ }
      }
    }
  }, [data]);

  const add = async (e: React.FormEvent) => {
    e.preventDefault();
    setWhy(null);
    try { await api.addMonitor(draft); setDraft({ ...draft, symbol: "", value: "", words: "" }); setTab("alerts"); refresh(); }
    catch (err) { setWhy(err instanceof Error ? err.message : "Could not add that."); }
  };
  const act = (a: Alert) => {
    if (a.story_id) open({ kind: "story", id: a.story_id });
    else if (a.symbol) open({ kind: "quote", symbol: a.symbol });
    else if (a.url) window.open(a.url, "_blank", "noopener");
  };
  const alerts = data?.alerts ?? [], monitors = data?.monitors ?? [];
  const set = (patch: Partial<MonitorDraft>) => setDraft({ ...draft, ...patch });
  return (
    <Panel title="Alerts" right={
      <div className="seg">
        <button className={tab === "alerts" ? "on" : ""} onClick={() => setTab("alerts")}>Alerts{data?.unseen ? ` · ${data.unseen}` : ""}</button>
        <button className={tab === "monitors" ? "on" : ""} onClick={() => setTab("monitors")}>Monitors{monitors.length ? ` · ${monitors.length}` : ""}</button>
      </div>}>
      {!data ? <p className="voice">Checking your <b>monitors.</b></p> : tab === "alerts" ? (
        <>
          {alerts.length === 0 ? <p className="empty">{monitors.length ? "Nothing has tripped yet. Your monitors are checked every minute." : "No monitors yet. Add one under Monitors: a price level, a daily move, words in the news, or strong signals."}</p> : (
            <ul className="signals alerts">
              {alerts.map((a) => (
                <li key={a.id}>
                  <button className={`signal ${a.seen ? "" : "warn"}`} onClick={() => act(a)} disabled={!(a.story_id || a.symbol || a.url)}>
                    <span className="signal-kind">{a.monitor} · {ago(a.at)}</span>
                    <span className="signal-title">{a.title}</span>
                    {a.detail && <span className="signal-detail muted">{a.detail}</span>}
                  </button>
                </li>
              ))}
            </ul>
          )}
          <p className="age">
            {data.unseen > 0 && <><button className="link" onClick={async () => { await api.alertsSeen(); refresh(); }}>Mark all read</button> · </>}
            {alerts.length > 0 && <><button className="link" onClick={async () => { await api.alertsClear(); refresh(); }}>Clear</button> · </>}
            {!canNotify ? "This browser cannot show notifications."
              : notify === "granted" ? "Notifications are on while this page is open."
              : notify === "denied" ? "Notifications are blocked for this site in your browser."
              : <button className="link" onClick={async () => setNotify(await Notification.requestPermission())}>Notify me in this browser</button>}
          </p>
        </>
      ) : (
        <>
          <form className="monitor-form" onSubmit={add}>
            <select value={draft.kind} onChange={(e) => set({ kind: e.target.value as MonitorDraft["kind"] })} aria-label="Kind of monitor">
              {KINDS.map((k) => <option key={k.key} value={k.key}>{k.label}</option>)}
            </select>
            {(draft.kind === "price" || draft.kind === "move") && <input value={draft.symbol} onChange={(e) => set({ symbol: e.target.value.toUpperCase() })} placeholder="Ticker" aria-label="Ticker" size={7} />}
            {draft.kind === "price" && <select value={draft.op} onChange={(e) => set({ op: e.target.value as "above" | "below" })} aria-label="Direction"><option value="above">goes above</option><option value="below">goes below</option></select>}
            {draft.kind === "keyword" ? <input className="wide" value={draft.words} onChange={(e) => set({ words: e.target.value })} placeholder="Words or phrases, separated by commas" aria-label="Words" />
              : <input value={draft.value} onChange={(e) => set({ value: e.target.value })} inputMode="decimal" size={8} aria-label="Value"
                  placeholder={draft.kind === "price" ? "Price" : draft.kind === "move" ? "Percent" : "Strength 1-100"} />}
            {draft.kind === "signal" && <select value={draft.only} onChange={(e) => set({ only: e.target.value })} aria-label="Kind of signal"><option value="">any kind</option>{(data.signal_kinds ?? []).map((k) => <option key={k} value={k}>{k}</option>)}</select>}
            <button className="ghost" type="submit">Add</button>
          </form>
          {why && <p className="down small">{why}</p>}
          {monitors.length === 0 ? <p className="empty">No monitors yet.</p> : (
            <ul className="monitor-list">
              {monitors.map((m) => (
                <li key={m.id}><span>{m.label}</span><button className="link" onClick={async () => { await api.removeMonitor(m.id); refresh(); }} aria-label={`Remove ${m.label}`}>Remove</button></li>
              ))}
            </ul>
          )}
        </>
      )}
    </Panel>
  );
}
