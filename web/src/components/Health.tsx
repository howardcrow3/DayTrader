import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
import { api, type JobState } from "../api";
import { ago } from "../format";

const STATE: Record<JobState, [string, string]> = {
  fresh: ["Fresh", "up"], stale: ["Stale", "warn"], failing: ["Failing", "down"], pending: ["Not run yet", "muted"], needs_key: ["Needs a key", "warn"],
};
const PHASE: Record<string, string> = { now: "In use today", markets: "Market panels", map: "World map (planned)", news: "News signals (planned)" };
const gb = (v?: number) => (v == null ? "–" : `${(v / 1024 ** 3).toFixed(2)} GB`);
const every = (s: number) => (s < 3600 ? `${Math.round(s / 60)} min` : s < 86400 ? `${Math.round(s / 3600)} h` : `${Math.round(s / 86400)} d`);

/** What the server is doing about a failed feed: how often it has tried and when it tries next. */
const retry = (f: { fails?: number; retry_at?: number | null }, now: number) => {
  if (!f.retry_at) return "";
  const m = Math.ceil((f.retry_at - now) / 60);
  return `Tried ${f.fails === 1 ? "once" : `${f.fails ?? 0} times`}. Next try ${m <= 1 ? "within a minute" : `in ${m} min`}.`;
};

/** Every data source's freshness, which hosts answer from the server, and the server's memory and disk. */
export function Health({ onClose }: { onClose: () => void }) {
  const qc = useQueryClient();
  const { data, error } = useQuery({ queryKey: ["health"], queryFn: api.health, refetchInterval: 15_000 });
  useEffect(() => {
    const k = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [onClose]);
  const rerun = async (name: string) => { await api.rerun(name); qc.invalidateQueries({ queryKey: ["health"] }); qc.invalidateQueries({ queryKey: ["intel"] }); };
  const m = data?.system.memory, d = data?.system.disk;
  const probe = data?.probe.rows ?? [];
  return (
    <div className="backdrop" onClick={(e) => e.target === e.currentTarget && onClose()}>
      <div className="detail" role="dialog" aria-label="Data health">
        <button className="close" onClick={onClose} aria-label="Close">×</button>
        <div className="kicker">Data health</div>
        <h1>What is fresh, what is not, and why</h1>
        {error && <p className="down">The server did not answer.</p>}
        {data && (
          <>
            <h3>Server</h3>
            <div className="stats">
              <div className="stat"><span className="mlabel">Memory free</span><span className={`mval num ${m && m.available / m.total < 0.1 ? "down" : ""}`}>{m ? `${Math.round(m.available / 1024 ** 2)} MB` : "–"}</span><span className="msub">of {m ? `${Math.round(m.total / 1024 ** 2)} MB` : "–"}</span></div>
              <div className="stat"><span className="mlabel">Swap</span><span className={`mval num ${m && !m.swap_total ? "warn" : ""}`}>{m ? (m.swap_total ? gb(m.swap_total - m.swap_free) : "None") : "–"}</span><span className="msub">{m?.swap_total ? `used of ${gb(m.swap_total)}` : "no safety margin if memory runs out"}</span></div>
              <div className="stat"><span className="mlabel">Disk free</span><span className={`mval num ${d && d.free / d.total < 0.15 ? "down" : ""}`}>{gb(d?.free)}</span><span className="msub">of {gb(d?.total)}</span></div>
              <div className="stat"><span className="mlabel">This app</span><span className="mval num">{data.system.process_rss ? `${Math.round(data.system.process_rss / 1024 ** 2)} MB` : "–"}</span><span className="msub">memory · database {data.system.database ? `${(data.system.database / 1024 ** 2).toFixed(1)} MB` : "–"}</span></div>
            </div>

            <h3>Panel checks</h3>
            <p className="muted small">Does each panel have something to show? A feed can report that it is working and still leave its panel empty.
              {" "}A problem that lasts 15 minutes raises an alert on the Alerts panel{data.alert_channels?.length ? ` and by ${data.alert_channels.join(" and ")}` : ""}.
              {!data.alert_channels?.length && " No email or webhook is set up on the server yet, so alerts stay on the site."}</p>
            {!(data.checks ?? []).length ? <p className="muted">The first check runs three minutes after a restart.</p> : (
              <table className="sources">
                <tbody>{(data.checks ?? []).map((c) => {
                  const p = (data.problems ?? []).find((x) => x.id === c.id);
                  return (
                    <tr key={c.id}><td><strong>{c.label}</strong><div className="small muted clamp">{c.detail}</div></td>
                      <td className={`nowrap ${c.ok ? "up" : p?.alerting ? "down" : "warn"}`}>{c.ok ? "Has data" : p?.alerting ? "Empty or broken" : "Checking"}</td>
                      <td className="nowrap small muted">{p ? `since ${ago(p.since, data.now)}` : ""}</td><td /></tr>);
                })}</tbody>
              </table>)}

            <h3>Market gauges</h3>
            <table className="sources">
              <tbody>{data.jobs.map((j) => (
                <tr key={j.name}>
                  <td><strong>{j.label}</strong>{j.error && j.state !== "fresh" && <div className="small muted clamp">{j.error}</div>}{j.state !== "fresh" && j.retry_at ? <div className="small muted">{retry(j, data.now)}</div> : null}{j.needs && <div className="small muted">Set {j.needs} in the server's .env file</div>}</td>
                  <td className={`nowrap ${STATE[j.state][1]}`}>{STATE[j.state][0]}</td>
                  <td className="nowrap small muted">{j.age != null ? ago(data.now - j.age, data.now) : "never"} · every {every(j.every)}</td>
                  <td className="r"><button className="ghost" onClick={() => rerun(j.name)}>Run now</button></td>
                </tr>))}</tbody>
            </table>

            <h3>Core feeds</h3>
            <table className="sources">
              <tbody>{Object.entries(data.core).map(([name, s]) => (
                <tr key={name}><td><strong>{name}</strong>{!s.ok && s.error && <div className="small muted clamp">{s.error}</div>}{!s.ok && s.retry_at ? <div className="small muted">{retry(s, data.now)}</div> : null}</td>
                  <td className={`nowrap ${s.ok ? "up" : "down"}`}>{s.ok ? "Working" : "Failing"}</td>
                  <td className="nowrap small muted">{s.at ? ago(s.at, data.now) : "never"}</td><td /></tr>))}</tbody>
            </table>

            <h3>Which sites answer this server{data.probe.at ? ` (checked ${ago(data.probe.at, data.now)})` : ""}</h3>
            {probe.length === 0 ? <p className="muted">The check has not run yet. It runs within a minute of a restart, then once a day.</p> : (
              <>
                <p className="muted small">{probe.filter((p) => p.ok).length} of {probe.length} working{probe.some((p) => p.needs) ? `, ${probe.filter((p) => p.needs).length} waiting for a key` : ""}. A refused site cannot feed a panel from this server, whatever key is set.</p>
                <table className="sources">
                  <tbody>{Object.keys(PHASE).flatMap((ph) => [
                    <tr key={ph}><td colSpan={4} className="kicker">{PHASE[ph]}</td></tr>,
                    ...probe.filter((p) => p.phase === ph).map((p) => (
                      <tr key={p.name}><td><strong>{p.name}</strong> <span className="small muted">{p.host}</span>{p.error && <div className="small muted clamp">{p.error}</div>}</td>
                        <td className={`nowrap ${p.ok ? "up" : p.needs ? "muted" : "down"}`} title={p.error ?? ""}>{p.ok ? "Working" : p.needs ? `Needs ${p.needs}` : "Refused"}</td>
                        <td className="nowrap small muted num" title={p.error ?? ""}>{p.status ?? "no answer"}{p.ok || p.needs ? "" : p.status ? " · refused" : ""}</td><td className="r small muted num">{p.ms} ms</td></tr>)),
                  ])}</tbody>
                </table>
              </>
            )}
          </>
        )}
      </div>
    </div>
  );
}
