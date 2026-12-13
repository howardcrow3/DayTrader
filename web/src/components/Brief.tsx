import { useQuery } from "@tanstack/react-query";
import { api } from "../api";
import { useOpenDetail } from "../detail";
import { ago } from "../format";
import { Panel } from "./Panel";

/** Where things stand, in a few sentences built from the numbers on the page. */
export function Brief() {
  const { data } = useQuery({ queryKey: ["brief"], queryFn: api.brief, refetchInterval: 120_000 });
  const open = useOpenDetail();
  const day = data ? new Date(`${data.date}T12:00:00`).toLocaleDateString("en-US", { weekday: "long", month: "long", day: "numeric" }) : "";
  return (
    <Panel title="The brief" right={<span className="muted panel-note">{day}</span>}>
      {!data ? <p className="voice">Gathering the <b>morning.</b></p>
        : data.lines.length === 0 && !data.headline ? <p className="empty">The brief writes itself once the first data arrives.</p>
        : (
          <div className="brief">
            {data.headline && <p className="brief-head">{data.headline}</p>}
            {data.written && (
              <div className="brief-take">
                <p>{data.written.take}</p>
                {data.written.watch.length > 0 && <ul>{data.written.watch.map((w, i) => <li key={i}>{w}</li>)}</ul>}
                <p className="age" title="Written from the facts shown below and nothing else. The lines underneath are assembled by rule.">Written by Claude {ago(data.written.at)}</p>
              </div>
            )}
            <dl className="brief-lines">
              {data.lines.map((l) => <div key={l.label}><dt>{l.label}</dt><dd>{l.text}</dd></div>)}
              {data.stories.length > 0 && (
                <div><dt>Stories</dt><dd>{data.stories.map((s, i) => (
                  <span key={s.id}>{i > 0 && " · "}<button className="link" onClick={() => open({ kind: "story", id: s.id })}>{s.title}</button></span>))}</dd></div>)}
            </dl>
          </div>
        )}
    </Panel>
  );
}
