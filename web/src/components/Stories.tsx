import { useMemo, useState } from "react";
import type { Story, StoryLead } from "../api";
import { useOpenDetail } from "../detail";
import { ago } from "../format";
import { Panel } from "./Panel";

export const TONE: Record<string, { label: string; cls: string }> = {
  positive: { label: "Positive", cls: "up" },
  negative: { label: "Negative", cls: "down" },
  mixed: { label: "Mixed", cls: "warn" },
  neutral: { label: "Neutral", cls: "muted" },
};

export function leadText(l: StoryLead): string {
  const pct = (n: number) => `${n > 0 ? "+" : ""}${n.toFixed(1)}%`;
  return `${l.symbol} is ${pct(l.total_pct)} on the day: ${pct(l.before_pct)} before the first headline and ${pct(l.after_pct)} after it.`;
}

export function Stories({ stories, topics, query }: { stories: Story[]; topics: string[]; query: string }) {
  const [topic, setTopic] = useState<string | null>(null);
  const open = useOpenDetail();
  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    return stories.filter((s) => (!topic || s.topics.includes(topic)) &&
      (!q || s.title.toLowerCase().includes(q) || s.summary.toLowerCase().includes(q) || s.tickers.some((t) => t.toLowerCase() === q)));
  }, [stories, topic, query]);
  const articles = stories.reduce((n, s) => n + s.count, 0);
  return (
    <Panel title="Top stories" right={<span className="muted small">{articles} articles → {stories.length} stories</span>}>
      <div className="chips">
        <button className={`chip ${topic === null ? "on" : ""}`} onClick={() => setTopic(null)}>All</button>
        {topics.map((t) => <button key={t} className={`chip ${topic === t ? "on" : ""}`} onClick={() => setTopic(t)}>{t}</button>)}
      </div>
      {shown.length === 0 && <p className="empty">{stories.length ? "No stories match." : "The wires are quiet. Waiting for the first refresh."}</p>}
      <ol className="stories">
        {shown.map((s) => (
          <li key={s.id}>
            <button className="story" onClick={() => open({ kind: "story", id: s.id })}>
              <span className="story-title">{s.title}</span>
              {s.summary && <span className="story-sum">{s.summary}</span>}
              <span className="story-meta">
                {s.kind && <span className="story-kind">{s.kind}</span>}
                {s.tier === 1 && <span title="Published by the institution itself">Official</span>}
                <span>{s.outlets.length} {s.outlets.length === 1 ? "source" : "sources"}</span>
                <span>{ago(s.last)}</span>
                {s.tickers.length > 0 && <span className="num">{s.tickers.slice(0, 4).join(" ")}</span>}
                {s.tone && TONE[s.tone] && <span>{TONE[s.tone].label}</span>}
                {s.lead && s.lead.verdict !== "mixed" && <span title={leadText(s.lead)}>{s.lead.verdict === "price" ? "Price moved first" : "Headline first"}</span>}
              </span>
            </button>
          </li>
        ))}
      </ol>
    </Panel>
  );
}
