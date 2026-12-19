import { useEffect, useRef, useState, type ReactNode } from "react";
import type { Aaii, Breadth, CotRow, Crypto, Curve, Debt, FearGreed, Fx, IntelData, JobState, Regime, Stress } from "../api";
import { useOpenDetail } from "../detail";
import { ago, compact, fmtChange, fmtDate, fmtPrice } from "../format";
import { Panel } from "./Panel";

const pct = (v: number | null | undefined, d = 2) => (v == null ? "–" : `${v >= 0 ? "+" : ""}${v.toFixed(d)}%`);
const cls = (v: number | null | undefined) => (v == null || v === 0 ? "flat" : v > 0 ? "up" : "down");
const usd = (v: number | null | undefined) => (v == null ? "–" : `$${compact(v)}`);

/** Plain line for a list of numbers; colour follows the first-to-last direction unless told otherwise. */
export function Line({ values, tone, height = 22 }: { values: number[]; tone?: string; height?: number }) {
  if (!values || values.length < 2) return <svg className="spark" viewBox="0 0 120 28" style={{ height }} aria-hidden="true" />;
  const lo = Math.min(...values), hi = Math.max(...values);
  const d = values.map((v, i) => `${i ? "L" : "M"}${((i / (values.length - 1)) * 120).toFixed(1)} ${(26 - ((v - lo) / (hi - lo || 1)) * 24).toFixed(1)}`).join(" ");
  return (
    <svg className="spark" viewBox="0 0 120 28" preserveAspectRatio="none" style={{ height }} aria-hidden="true">
      <path d={d} className={`line ${tone ?? cls(values[values.length - 1] - values[0])}`} />
    </svg>
  );
}

const WAITING: Record<JobState, string> = {
  pending: "Waiting for the first refresh.", failing: "This source is not answering the server right now.",
  needs_key: "Needs a key that is not set yet.", stale: "", fresh: "",
};

/** Footer line: how old the data is, or why there is none. */
function Age({ data, job }: { data: IntelData | undefined; job: string }) {
  const state = data?.states[job], age = data?.ages[job];
  if (!data || !state) return null;
  if (age == null) return <p className="empty">{WAITING[state]}</p>;
  return <p className={`age ${state === "fresh" ? "" : "warn"}`}>Updated {ago(Date.now() / 1000 - age)}{state === "stale" ? " · stale" : state === "failing" ? " · last refresh failed" : ""}</p>;
}

function Tabs<T extends string>({ tabs, value, onChange }: { tabs: [T, string][]; value: T; onChange: (t: T) => void }) {
  return (
    <div className="seg" role="tablist">
      {tabs.map(([k, label]) => <button key={k} role="tab" aria-selected={value === k} className={value === k ? "on" : ""} onClick={() => onChange(k)}>{label}</button>)}
    </div>
  );
}

// --- Fear & greed and regime ------------------------------------------------------------
const FG_NAMES: Record<string, string> = { volatility: "Volatility", trend: "Trend", momentum: "Momentum", credit: "Credit", liquidity: "Liquidity", breadth: "Breadth", sentiment: "Sentiment", positioning: "Positioning" };
const fgTone = (s: number) => (s < 25 ? "fear2" : s < 45 ? "fear1" : s < 55 ? "mid" : s < 75 ? "greed1" : "greed2");

function Dial({ score }: { score: number }) {
  const a = Math.PI * (1 - score / 100), x = 60 + 46 * Math.cos(a), y = 58 - 46 * Math.sin(a);
  const arc = (from: number, to: number) => {
    const p = (t: number) => `${(60 + 50 * Math.cos(Math.PI * (1 - t / 100))).toFixed(1)} ${(58 - 50 * Math.sin(Math.PI * (1 - t / 100))).toFixed(1)}`;
    return `M${p(from)} A50 50 0 0 1 ${p(to)}`;
  };
  return (
    <svg className="dial" viewBox="0 0 120 66" role="img" aria-label={`Score ${score} of 100`}>
      {[[0, 25, "fear2"], [25, 45, "fear1"], [45, 55, "mid"], [55, 75, "greed1"], [75, 100, "greed2"]].map(([f, t, c]) =>
        <path key={c as string} d={arc((f as number) + 0.8, (t as number) - 0.8)} className={`arc ${c}`} />)}
      <line x1="60" y1="58" x2={x} y2={y} className="needle" /><circle cx="60" cy="58" r="3" className="hub" />
    </svg>
  );
}

const FG_ZONES: [number, number, string, string][] = [[0, 25, "fear2", "Extreme fear"], [25, 45, "fear1", "Fear"], [45, 55, "mid", "Neutral"], [55, 75, "greed1", "Greed"], [75, 100, "greed2", "Extreme greed"]];
const FG_RANGES: [string, number][] = [["1M", 31], ["3M", 92], ["1Y", 366]];

/** Width of an element in CSS pixels, kept current as it resizes. */
function useWidth<T extends HTMLElement>(): [React.RefObject<T | null>, number] {
  const ref = useRef<T>(null), [w, setW] = useState(0);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver(([e]) => setW(Math.round(e.contentRect.width)));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return [ref, w];
}

/** Fear & greed over time on a fixed 0-100 scale, with the five zones shaded and labelled, dated axis and hover readout. */
function FgTrend({ history }: { history: [string, number][] }) {
  const [ref, width] = useWidth<HTMLDivElement>();
  const [range, setRange] = useState(92);
  const [hover, setHover] = useState<number | null>(null);
  const cut = new Date(Date.now() - range * 864e5).toISOString().slice(0, 10);
  const recent = history.filter(([d]) => d >= cut), pts = recent.length > 1 ? recent : history;
  const span = history.length ? (Date.parse(history[history.length - 1][0]) - Date.parse(history[0][0])) / 864e5 : 0;
  const ranges = FG_RANGES.filter(([, days], i) => i === 0 || span > FG_RANGES[i - 1][1]);
  const H = 150, L = 26, R = 92, T = 8, B = 20, w = Math.max(width, 200), pw = w - L - R, ph = H - T - B;
  const y = (v: number) => T + ph * (1 - v / 100);
  const t0 = pts.length ? Date.parse(pts[0][0]) : 0, t1 = pts.length ? Date.parse(pts[pts.length - 1][0]) : 1;
  const x = (d: string) => L + (t1 > t0 ? ((Date.parse(d) - t0) / (t1 - t0)) * pw : pw / 2);
  const path = pts.map(([d, v], i) => `${i ? "L" : "M"}${x(d).toFixed(1)} ${y(v).toFixed(1)}`).join(" ");
  const last = pts[pts.length - 1], h = hover != null ? pts[hover] : null;
  const ticks = pts.length < 2 ? [] : [0, Math.floor((pts.length - 1) / 2), pts.length - 1].filter((v, i, a) => a.indexOf(v) === i);
  const onMove = (e: React.PointerEvent<SVGRectElement>) => {
    const px = e.clientX - e.currentTarget.getBoundingClientRect().left + L;
    let best = 0;
    pts.forEach(([d], i) => { if (Math.abs(x(d) - px) < Math.abs(x(pts[best][0]) - px)) best = i; });
    setHover(best);
  };
  return (
    <div className="fg-trend" ref={ref}>
      <div className="fg-trend-head">
        <span className="hint">{h ? <>{fmtDate(h[0])}: <span className={`num ${fgTone(h[1])}`}>{h[1]}</span> ({FG_ZONES.find(([, t]) => h[1] < t || t === 100)![3].toLowerCase()})</>
          : pts.length > 1 ? <>Daily score since {fmtDate(pts[0][0])}</> : "Trend fills in as daily scores are recorded."}</span>
        {ranges.length > 1 && <div className="seg">{ranges.map(([k, days]) => <button key={k} className={range === days ? "on" : ""} aria-pressed={range === days} onClick={() => setRange(days)}>{k}</button>)}</div>}
      </div>
      {width > 0 && pts.length > 1 && (
        <svg width={w} height={H} role="img" aria-label={`Fear and greed from ${pts[0][1]} on ${fmtDate(pts[0][0])} to ${last[1]} on ${fmtDate(last[0])}`}>
          {FG_ZONES.map(([f, t, c, name]) => (
            <g key={c} className={c}>
              <rect x={L} y={y(t)} width={pw} height={y(f) - y(t)} className="fg-zone" />
              <text x={L + pw + 8} y={(y(f) + y(t)) / 2} dy="0.35em" className="fg-zone-name">{name}</text>
            </g>))}
          {[25, 45, 55, 75].map((v) => <line key={v} x1={L} x2={L + pw} y1={y(v)} y2={y(v)} className="fg-grid" />)}
          <line x1={L} x2={L + pw} y1={y(50)} y2={y(50)} className="fg-grid mid50" />
          {[0, 25, 50, 75, 100].map((v) => <text key={v} x={L - 6} y={y(v)} dy="0.35em" textAnchor="end" className="fg-axis">{v}</text>)}
          {ticks.map((i) => <text key={i} x={x(pts[i][0])} y={H - 4} textAnchor={i === 0 ? "start" : i === pts.length - 1 ? "end" : "middle"} className="fg-axis">{fmtDate(pts[i][0])}</text>)}
          <path d={path} className="fg-line" />
          {h && <line x1={x(h[0])} x2={x(h[0])} y1={T} y2={T + ph} className="fg-cross" />}
          {(h ? [h] : [last]).map(([d, v]) => <circle key={d} cx={x(d)} cy={y(v)} r={4} className={`fg-dot ${fgTone(v)}`} />)}
          <rect x={L} y={T} width={pw} height={ph} fill="transparent" onPointerMove={onMove} onPointerLeave={() => setHover(null)} />
        </svg>
      )}
    </div>
  );
}

function FearGreedView({ fg }: { fg: FearGreed }) {
  return (
    <>
      <div className="fg-top">
        <Dial score={fg.score} />
        <div>
          <div className={`fg-score num ${fgTone(fg.score)}`}>{fg.score}</div>
          <div className="fg-label">{fg.label}</div>
        </div>
      </div>
      <FgTrend history={fg.history} />
      <ul className="bars">
        {fg.parts.map((p) => (
          <li key={p.key} title={p.note}>
            <span className="bar-name">{FG_NAMES[p.key]}</span>
            <span className="bar-track"><span className={`bar-fill ${fgTone(p.score)}`} style={{ width: `${Math.max(p.score, 2)}%` }} /></span>
            <span className="num bar-val">{p.score}</span>
            <span className="bar-detail muted">{p.detail}</span>
          </li>
        ))}
      </ul>
      {fg.missing.length > 0 && <p className="hint">Built from {fg.coverage}% of its inputs. Not available: {fg.missing.map((k) => FG_NAMES[k].toLowerCase()).join(", ")}.</p>}
    </>
  );
}

function RegimeView({ r }: { r: Regime }) {
  return (
    <>
      <div className="verdict">
        <span className={`verdict-word ${r.verdict === "Risk on" ? "up" : "warn"}`}>{r.verdict ?? "–"}</span>
        <span className="muted">{r.bullish} of {r.known} checks positive{r.mayer != null ? ` · Bitcoin at ${r.mayer.toFixed(2)}× its 200-day average` : ""}</span>
      </div>
      <ul className="checks">
        {r.signals.map((s) => (
          <li key={s.name} title={s.rule}>
            <span className={`mark ${s.bullish == null ? "flat" : s.bullish ? "up" : "down"}`}>{s.bullish == null ? "?" : s.bullish ? "✓" : "✕"}</span>
            <span className="check-name">{s.name}</span><span className="muted check-val">{s.value}</span>
          </li>
        ))}
      </ul>
      <p className="hint">Risk on when at least 57% of the checks with data are positive. Hover a row for its rule.</p>
    </>
  );
}

/** Two-sided bar: how a count splits between a good side and a bad side. */
function Split({ left, right, leftLabel, rightLabel }: { left: number; right: number; leftLabel: string; rightLabel: string }) {
  const total = left + right || 1;
  return (
    <div className="split" role="img" aria-label={`${left} ${leftLabel}, ${right} ${rightLabel}`}>
      <span className="num up">{compact(left)}</span>
      <span className="split-track"><span className="split-up" style={{ width: `${(left / total) * 100}%` }} /></span>
      <span className="num down">{compact(right)}</span>
      <span className="split-names muted"><span>{leftLabel}</span><span>{rightLabel}</span></span>
    </div>
  );
}

function BreadthView({ b }: { b: Breadth }) {
  const m = b.market, s = b.sectors, open = useOpenDetail();
  const share = (v: number | null, label: string) => v != null && (
    <li><span className="bar-name">{label}</span>
      <span className="bar-track"><span className={`bar-fill ${fgTone(v)}`} style={{ width: `${Math.max(v, 2)}%` }} /><span className="bar-tick" style={{ left: "50%" }} /></span>
      <span className="num bar-val">{v.toFixed(0)}%</span></li>);
  return (
    <>
      {m ? (
        <>
          <p className="hint">{compact(m.universe)} listed stocks and funds priced ${m.min_price ?? 5} or more, at the close on {fmtDate(m.as_of)}.</p>
          <ul className="bars wide breadth-bars">{share(m.latest.above50, "Above 50-day")}{share(m.latest.above200, "Above 200-day")}</ul>
          <Split left={m.latest.advancers} right={m.latest.decliners} leftLabel="advancing" rightLabel="declining" />
          <Split left={m.latest.highs} right={m.latest.lows} leftLabel="new 52-week highs" rightLabel="new lows" />
          {m.history.length > 5 && <><p className="hint breadth-cap">Share above the 50-day average, last {m.history.length} sessions</p>
            <Line values={m.history.map((h) => h.above50 ?? 0)} tone="series" height={34} /></>}
        </>
      ) : <p className="hint">Whole-market breadth appears here after the research lab's nightly run. Until then, the sector view below.</p>}
      {s && (
        <>
          <div className="verdict"><span className={`verdict-word ${s.up > s.down ? "up" : s.up < s.down ? "down" : "flat"}`}>{s.up} of {s.total}</span><span className="muted">sectors higher today</span></div>
          <ul className="chips plain-list">{s.rows.map((r) => (
            <li key={r.symbol}><button className="chip" onClick={() => open({ kind: "quote", symbol: r.symbol, label: `${r.name} (${r.symbol})` })}>{r.name} <span className={`num ${cls(r.change_pct)}`}>{pct(r.change_pct, 1)}</span></button></li>))}</ul>
        </>
      )}
    </>
  );
}

export function Mood({ data }: { data?: IntelData }) {
  const [tab, setTab] = useState<"fg" | "regime" | "breadth">("fg");
  return (
    <Panel title="Market mood" right={<Tabs tabs={[["fg", "Fear & greed"], ["regime", "Regime"], ["breadth", "Breadth"]]} value={tab} onChange={setTab} />}>
      {tab === "fg" && data?.fear_greed && <FearGreedView fg={data.fear_greed} />}
      {tab === "regime" && data?.regime && <RegimeView r={data.regime} />}
      {tab === "breadth" && data?.breadth && <BreadthView b={data.breadth} />}
      <Age data={data} job={tab === "fg" ? "fear_greed" : tab} />
    </Panel>
  );
}

// --- Rates: yield curve and stress ------------------------------------------------------
function CurveChart({ c }: { c: Curve }) {
  const pts = c.points, W = 320, H = 150, L = 30, B = 20, T = 8;
  const all = pts.flatMap((p) => [p.now, p.month_ago, p.year_ago].filter((v): v is number => v != null));
  const lo = Math.floor(Math.min(...all) * 2) / 2, hi = Math.ceil(Math.max(...all) * 2) / 2;
  const x = (i: number) => L + (i / (pts.length - 1 || 1)) * (W - L - 6), y = (v: number) => T + (1 - (v - lo) / (hi - lo || 1)) * (H - T - B);
  const path = (key: "now" | "month_ago" | "year_ago") => pts.map((p, i) => (p[key] == null ? "" : `${i && pts[i - 1][key] != null ? "L" : "M"}${x(i).toFixed(1)} ${y(p[key]!).toFixed(1)}`)).join(" ");
  const ticks = Array.from({ length: Math.round((hi - lo) / 0.5) + 1 }, (_, i) => lo + i * 0.5).filter((_, i, a) => a.length <= 6 || i % 2 === 0);
  return (
    <svg className="curve" viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Treasury yield curve: today, a month ago and a year ago">
      {ticks.map((t) => <g key={t}><line x1={L} x2={W - 6} y1={y(t)} y2={y(t)} className="gridline" /><text x={L - 4} y={y(t) + 3} className="axis" textAnchor="end">{t.toFixed(1)}</text></g>)}
      {pts.map((p, i) => <text key={p.tenor} x={x(i)} y={H - 5} className="axis" textAnchor="middle">{p.tenor}</text>)}
      <path d={path("year_ago")} className="cl ghost2" /><path d={path("month_ago")} className="cl ghost1" /><path d={path("now")} className="cl now" />
      {pts.map((p, i) => <circle key={p.tenor} cx={x(i)} cy={y(p.now)} r="2.2" className="cdot"><title>{`${p.tenor}: ${p.now.toFixed(2)}%`}</title></circle>)}
    </svg>
  );
}

function SpreadStat({ label, s }: { label: string; s: Curve["spread_10y_2y"] }) {
  if (!s) return null;
  return (
    <div className="stat">
      <span className="mlabel">{label}</span>
      <span className={`mval num ${s.inverted ? "down" : ""}`}>{s.latest >= 0 ? "+" : ""}{s.latest.toFixed(2)} pt</span>
      <span className="msub">{s.inverted ? `Inverted for ${s.inverted_days} trading days` : "Normal (long rates above short)"}</span>
      <Line values={s.series.slice(-250).map((o) => o[1])} tone="series" />
    </div>
  );
}

function StressView({ s }: { s: Stress }) {
  return (
    <>
      {s.score != null && <div className="verdict"><span className={`verdict-word ${s.score >= 60 ? "warn" : "up"}`}>{s.label}</span><span className="muted">Average stress percentile {s.score} of 100 over five years</span></div>}
      <div className="macro">
        {s.cards.map((c) => (
          <div key={c.id} className="mcard" title={c.note}>
            <span className="mlabel">{c.label}</span>
            <span className="mval num">{c.latest[1].toFixed(c.decimals)}{c.unit === "%" ? "%" : c.unit ? ` ${c.unit}` : ""}</span>
            <span className="msub">{fmtDate(c.latest[0])}{c.percentile != null ? ` · ${c.percentile}th percentile` : ""}{c.level && c.level !== "normal" ? ` · ${c.level}` : ""}</span>
            <Line values={c.series.map((o) => o[1])} tone="series" height={26} />
          </div>
        ))}
      </div>
    </>
  );
}

export function Rates({ data }: { data?: IntelData }) {
  const [tab, setTab] = useState<"curve" | "stress" | "banks">("curve");
  const c = data?.curve;
  return (
    <Panel title="Rates & stress" right={<Tabs tabs={[["curve", "Yield curve"], ["stress", "Stress"], ["banks", "Central banks"]]} value={tab} onChange={setTab} />}>
      {tab === "curve" && c && (
        <>
          <CurveChart c={c} />
          <div className="legend"><span className="key now" />Now ({fmtDate(c.as_of)})<span className="key ghost1" />A month ago<span className="key ghost2" />A year ago</div>
          <div className="stats two"><SpreadStat label="10-year minus 2-year" s={c.spread_10y_2y} /><SpreadStat label="10-year minus 3-month" s={c.spread_10y_3m} /></div>
        </>
      )}
      {tab === "stress" && data?.stress && <StressView s={data.stress} />}
      {tab === "banks" && data?.rates && (
        <table className="quotes plain">
          <thead><tr><th>Central bank</th><th className="r">Rate</th><th className="r">A year ago</th><th className="r">Last moved</th></tr></thead>
          <tbody>{data.rates.rows.map((b) => (
            <tr key={b.bank} title={b.label}>
              <th scope="row">{b.bank}<div className="why">{b.label}</div></th>
              <td className="r num">{b.rate.toFixed(2)}%</td>
              <td className={`r num ${b.year_ago == null ? "" : cls(b.rate - b.year_ago)}`}>{b.year_ago == null ? "–" : `${b.year_ago.toFixed(2)}%`}</td>
              <td className="r small muted">{b.last_change ? fmtDate(b.last_change) : "–"}</td>
            </tr>))}</tbody>
        </table>
      )}
      <Age data={data} job={tab === "banks" ? "rates" : tab} />
    </Panel>
  );
}

// --- Energy and shipping -----------------------------------------------------------------
const SHIP_STATE: Record<string, [string, string]> = { disrupted: ["Disrupted", "down"], slow: ["Slow", "warn"], busy: ["Busy", "up"], normal: ["Normal", "muted"] };

export function Supply({ data }: { data?: IntelData }) {
  const [tab, setTab] = useState<"shipping" | "energy">("shipping");
  const e = data?.energy, s = data?.shipping;
  return (
    <Panel title="Energy & shipping" right={<Tabs tabs={[["shipping", "Chokepoints"], ["energy", "Energy prices"]]} value={tab} onChange={setTab} />}>
      {tab === "shipping" && s && (
        <table className="quotes plain">
          <thead><tr><th>Chokepoint</th><th className="r">Ships a day</th><th className="r">Usual</th><th className="r">Change</th><th className="r">Tankers</th><th /><th className="r">State</th></tr></thead>
          <tbody>{s.rows.map((r) => {
            const st = r.state ? SHIP_STATE[r.state] : null;
            return (
              <tr key={r.name} className="static" title={`Average over the week to ${fmtDate(r.as_of)}, against the four weeks before. ${r.latest} ships on the latest day.`}>
                <th scope="row">{r.name}</th>
                <td className="r num">{r.ships_7d.toFixed(0)}</td>
                <td className="r num muted">{r.usual == null ? "–" : r.usual.toFixed(0)}</td>
                <td className={`r num ${cls(r.change_pct)}`}>{pct(r.change_pct, 0)}</td>
                <td className="r num muted">{r.tankers_7d.toFixed(0)}</td>
                <td className="spark-cell"><Line values={r.series} tone="series" /></td>
                <td className={`r small ${st ? st[1] : "muted"}`}>{st ? st[0] : "–"}</td>
              </tr>);
          })}</tbody>
        </table>
      )}
      {tab === "energy" && e && (
        <>
          <table className="quotes plain">
            <thead><tr><th>Price</th><th className="r">Latest</th><th className="r">Week</th><th className="r">Month</th><th className="r">Year</th><th /></tr></thead>
            <tbody>{e.rows.map((r) => (
              <tr key={r.id} className="static">
                <th scope="row">{r.label}<div className="why">{r.unit} · {fmtDate(r.date)}</div></th>
                <td className="r num">{fmtPrice(r.price)}</td>
                <td className={`r num ${cls(r.chg_1w)}`}>{pct(r.chg_1w, 1)}</td>
                <td className={`r num ${cls(r.chg_1m)}`}>{pct(r.chg_1m, 1)}</td>
                <td className={`r num ${cls(r.chg_1y)}`}>{pct(r.chg_1y, 0)}</td>
                <td className="spark-cell"><Line values={r.series} tone="series" /></td>
              </tr>))}</tbody>
          </table>
          {e.brent_wti && <p className="small muted">Brent is ${Math.abs(e.brent_wti.latest).toFixed(2)} a barrel {e.brent_wti.latest >= 0 ? "above" : "below"} WTI{e.brent_wti.month_ago != null ? `, against $${Math.abs(e.brent_wti.month_ago).toFixed(2)} ${e.brent_wti.month_ago >= 0 ? "above" : "below"} a month ago` : ""}. A wider gap points to trouble moving crude between the US and Europe.</p>}
        </>
      )}
      <Age data={data} job={tab} />
      {tab === "shipping" && s && <p className="age">Daily ship counts from IMF PortWatch, to {fmtDate(s.as_of)}. The count usually runs several days behind.</p>}
    </Panel>
  );
}

// --- World money: currencies, commodities, debt -----------------------------------------
function DebtView({ d }: { d: Debt }) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => { const t = setInterval(() => setNow(Date.now()), 1000); return () => clearInterval(t); }, []);
  // The Treasury publishes one figure a day; between figures the clock runs at last year's average pace.
  const since = Math.max(0, (now - new Date(`${d.as_of}T21:00:00Z`).getTime()) / 1000);
  const live = d.total + (d.per_second ?? 0) * since;
  return (
    <>
      <div className="debt num">${Math.round(live).toLocaleString("en-US")}</div>
      <p className="hint">Estimate: the Treasury's figure for {fmtDate(d.as_of)} plus {usd(d.per_second)} a second, last year's average pace.</p>
      <div className="stats">
        <div className="stat"><span className="mlabel">Held by the public</span><span className="mval num">{usd(d.public)}</span></div>
        <div className="stat"><span className="mlabel">Held by government funds</span><span className="mval num">{usd(d.intragov)}</span></div>
        <div className="stat"><span className="mlabel">Change in 30 days</span><span className="mval num">{d.change_30d == null ? "–" : `${d.change_30d >= 0 ? "+" : "-"}${usd(Math.abs(d.change_30d))}`}</span></div>
        <div className="stat"><span className="mlabel">Change in a year</span><span className="mval num">{d.change_1y == null ? "–" : `${d.change_1y >= 0 ? "+" : "-"}${usd(Math.abs(d.change_1y))}`}</span></div>
      </div>
    </>
  );
}

function FxView({ fx }: { fx: Fx }) {
  return (
    <>
      <p className="hint">ECB reference rates for {fmtDate(fx.as_of)}, set once a day. {fx.dollar_1d != null && <>The dollar moved <span className={cls(fx.dollar_1d)}>{pct(fx.dollar_1d)}</span> against this group.</>}</p>
      <table className="quotes plain">
        <thead><tr><th>Pair</th><th className="r">Rate</th><th className="r">Day</th><th className="r">Month</th><th /></tr></thead>
        <tbody>{fx.pairs.map((p) => (
          <tr key={p.pair}><th scope="row" className="num">{p.pair}</th><td className="r num">{fmtPrice(p.rate)}</td>
            <td className={`r num ${cls(p.chg_1d)}`}>{pct(p.chg_1d)}</td><td className={`r num ${cls(p.chg_30d)}`}>{pct(p.chg_30d, 1)}</td>
            <td className="spark-cell"><Line values={p.series} tone="series" /></td></tr>))}</tbody>
      </table>
    </>
  );
}

export function WorldMoney({ data }: { data?: IntelData }) {
  const [tab, setTab] = useState<"commodities" | "fx" | "debt">("commodities");
  const open = useOpenDetail();
  return (
    <Panel title="Commodities & currencies" right={<Tabs tabs={[["commodities", "Commodities"], ["fx", "Currencies"], ["debt", "US debt"]]} value={tab} onChange={setTab} />}>
      {tab === "commodities" && data?.commodities && (
        <table className="quotes">
          <thead><tr><th>Commodity</th><th className="r">Price</th><th className="r">Day</th><th className="r">Month</th><th /></tr></thead>
          <tbody>{data.commodities.rows.map((c) => {
            const q = c.quote;
            const click = c.etf ? () => open({ kind: "quote", symbol: c.etf!, label: `${c.label} (${c.etf})` }) : undefined;
            return (
              <tr key={c.label} onClick={click} className={click ? "" : "static"}>
                <th scope="row">{c.label}<div className="why">{c.price != null ? `${c.unit} · ${fmtDate(c.date!)}` : c.etf ? `via ${c.etf} fund` : ""}</div></th>
                <td className="r num">{c.price != null ? fmtPrice(c.price) : fmtPrice(q?.price)}</td>
                <td className={`r num ${c.price != null ? cls(c.chg_1d) : cls(q?.change_pct)}`}>{c.price != null ? pct(c.chg_1d) : fmtChange(q)}</td>
                <td className={`r num ${cls(c.chg_30d)}`}>{c.price != null ? pct(c.chg_30d, 1) : "–"}</td>
                <td className="spark-cell">{c.series ? <Line values={c.series} tone="series" /> : null}</td>
              </tr>);
          })}</tbody>
        </table>
      )}
      {tab === "fx" && data?.fx && <FxView fx={data.fx} />}
      {tab === "debt" && data?.debt && <DebtView d={data.debt} />}
      <Age data={data} job={tab} />
    </Panel>
  );
}

// --- Crypto -----------------------------------------------------------------------------
function CoinsView({ c }: { c: Crypto }) {
  return (
    <table className="quotes plain">
      <thead><tr><th>Coin</th><th className="r">Price</th><th className="r">24h</th><th className="r">7d</th><th /></tr></thead>
      <tbody>{c.coins.map((k) => (
        <tr key={k.id}><th scope="row"><span className="sym num">{k.symbol}</span> <span className="muted small">{k.name}</span></th>
          <td className="r num">${fmtPrice(k.price)}</td><td className={`r num ${cls(k.chg_24h)}`}>{pct(k.chg_24h)}</td>
          <td className={`r num ${cls(k.chg_7d)}`}>{pct(k.chg_7d, 1)}</td><td className="spark-cell"><Line values={k.spark ?? []} /></td></tr>))}</tbody>
    </table>
  );
}

export function CryptoPanel({ data }: { data?: IntelData }) {
  const [tab, setTab] = useState<"coins" | "pegs" | "etfs">("coins");
  const open = useOpenDetail();
  const f = data?.crypto_fng;
  return (
    <Panel title="Crypto" right={<Tabs tabs={[["coins", "Coins"], ["pegs", "Stablecoins"], ["etfs", "Bitcoin funds"]]} value={tab} onChange={setTab} />}>
      {f && tab === "coins" && <p className="hint">Crypto fear and greed: <span className={`num ${fgTone(f.value)}`}>{f.value}</span> ({f.label.toLowerCase()})</p>}
      {tab === "coins" && data?.crypto && <CoinsView c={data.crypto} />}
      {tab === "pegs" && data?.crypto && (
        <table className="quotes plain">
          <thead><tr><th>Stablecoin</th><th className="r">Price</th><th className="r">Off $1</th><th className="r">Size</th><th className="r">Peg</th></tr></thead>
          <tbody>{data.crypto.stablecoins.map((k) => (
            <tr key={k.id}><th scope="row"><span className="sym num">{k.symbol}</span></th><td className="r num">${k.price.toFixed(4)}</td>
              <td className="r num">{pct(k.deviation, 2)}</td><td className="r num">{usd(k.market_cap)}</td>
              <td className={`r small ${k.state === "on peg" ? "up" : k.state === "slight" ? "warn" : "down"}`}>{k.state}</td></tr>))}</tbody>
        </table>
      )}
      {tab === "etfs" && (
        <>
          <p className="hint">Spot Bitcoin funds: today's move and dollars traded. Fund inflows are not published free of charge, so this shows activity, not flows.</p>
          <table className="quotes">
            <thead><tr><th>Fund</th><th className="r">Price</th><th className="r">Day</th><th className="r">Traded today</th></tr></thead>
            <tbody>{(data?.btc_etfs ?? []).map((e) => (
              <tr key={e.symbol} onClick={() => open({ kind: "quote", symbol: e.symbol })}><th scope="row"><span className="sym num">{e.symbol}</span></th>
                <td className="r num">{fmtPrice(e.quote?.price)}</td><td className={`r num ${cls(e.quote?.change_pct)}`}>{fmtChange(e.quote)}</td>
                <td className="r num">{e.quote?.volume && e.quote.price ? usd(e.quote.volume * e.quote.price) : "–"}</td></tr>))}</tbody>
          </table>
        </>
      )}
      <Age data={data} job="crypto" />
    </Panel>
  );
}

// --- Positioning: CFTC and AAII ---------------------------------------------------------
function CotView({ rows, asOf }: { rows: CotRow[]; asOf: string }) {
  return (
    <>
      <p className="hint">Large speculators' net futures position (long minus short) as of {fmtDate(asOf)}. The bar shows where it sits in the last three years.</p>
      <table className="quotes plain">
        <thead><tr><th>Market</th><th className="r">Net contracts</th><th className="r">Week</th><th>3-year range</th></tr></thead>
        <tbody>{rows.map((r) => (
          <tr key={r.code}><th scope="row">{r.label}</th><td className={`r num ${cls(r.net)}`}>{compact(r.net)}</td>
            <td className={`r num ${cls(r.change)}`}>{r.change >= 0 ? "+" : ""}{compact(r.change)}</td>
            <td className="range-cell">{r.percentile != null && <span className="range" title={`${r.percentile}th percentile`}><span className={`range-dot ${r.percentile >= 90 || r.percentile <= 10 ? "hot" : ""}`} style={{ left: `${r.percentile}%` }} /></span>}</td></tr>))}</tbody>
      </table>
    </>
  );
}

function AaiiView({ a }: { a: Aaii }) {
  const rows: [string, number, number, string][] = [["Bullish", a.latest.bullish, a.averages.bullish, "greed1"], ["Neutral", a.latest.neutral, a.averages.neutral, "mid"], ["Bearish", a.latest.bearish, a.averages.bearish, "fear1"]];
  return (
    <>
      <p className="hint">AAII's weekly survey of individual investors, week of {a.latest.date}. The tick marks the long-run average.</p>
      <ul className="bars wide">{rows.map(([name, v, avg, tone]) => (
        <li key={name}><span className="bar-name">{name}</span>
          <span className="bar-track"><span className={`bar-fill ${tone}`} style={{ width: `${v}%` }} /><span className="bar-tick" style={{ left: `${avg}%` }} /></span>
          <span className="num bar-val">{v.toFixed(1)}%</span></li>))}</ul>
      <div className="verdict"><span className={`verdict-word ${cls(a.spread)}`}>{a.spread >= 0 ? "+" : ""}{a.spread.toFixed(1)}</span><span className="muted">bulls minus bears, in points</span></div>
      {a.history.length > 3 && <Line values={[...a.history].reverse().map((h) => h.bullish - h.bearish)} tone="series" height={34} />}
    </>
  );
}

export function Positioning({ data }: { data?: IntelData }) {
  const [tab, setTab] = useState<"cot" | "aaii">("cot");
  return (
    <Panel title="Positioning" right={<Tabs tabs={[["cot", "Futures (CFTC)"], ["aaii", "Investor survey"]]} value={tab} onChange={setTab} />}>
      {tab === "cot" && data?.cot && <CotView rows={data.cot.rows} asOf={data.cot.as_of} />}
      {tab === "aaii" && data?.aaii && <AaiiView a={data.aaii} />}
      <Age data={data} job={tab} />
    </Panel>
  );
}

// --- Events: 8-K filings, earnings, prediction markets ----------------------------------
const ITEM: Record<string, string> = {
  "1.01": "Material agreement", "1.02": "Agreement ended", "1.03": "Bankruptcy", "1.05": "Cyber incident", "2.01": "Deal completed",
  "2.02": "Earnings", "2.03": "New debt", "2.04": "Debt called early", "2.05": "Restructuring", "2.06": "Write-down", "3.01": "Delisting notice",
  "3.02": "Share sale", "4.01": "Auditor change", "4.02": "Restated financials", "5.01": "Change of control", "5.02": "Executive change",
  "7.01": "Disclosure", "8.01": "Other event",
};
const HOUR: Record<string, string> = { bmo: "Before open", amc: "After close", dmh: "During hours" };

function when(iso: string): string {
  const t = new Date(iso);
  return Number.isNaN(t.getTime()) ? "" : ago(t.getTime() / 1000);
}

export function Events({ data }: { data?: IntelData }) {
  const [tab, setTab] = useState<"predictions" | "filings" | "earnings">("predictions");
  const [mine, setMine] = useState(false);
  const open = useOpenDetail();
  const filings = (data?.filings ?? []).filter((f) => !mine || f.watched);
  const earnings = (data?.earnings ?? []).filter((e) => !mine || e.watched);
  let lastDay = "";
  const body: ReactNode =
    tab === "predictions" ? (
      <>
        <p className="hint">The most-traded open questions on Polymarket and Kalshi in the last 24 hours, sports and entertainment left out.</p>
        <table className="quotes">
          <tbody>{(data?.predictions ?? []).map((p) => (
            <tr key={p.id} onClick={() => window.open(p.url, "_blank", "noopener")}>
              <th scope="row">{p.title}<div className="why">{p.markets > 1 ? `Leading: ${p.lead.question}` : p.lead.outcome}{p.end ? ` · ends ${fmtDate(p.end)}` : ""}{p.source ? ` · ${p.source}` : ""}</div></th>
              <td className="r num"><div>{Math.round(p.lead.yes * 100)}%</div>
                <div className={`small ${cls(p.lead.chg_1d)}`}>{p.lead.chg_1d == null ? "" : `${p.lead.chg_1d >= 0 ? "+" : ""}${(p.lead.chg_1d * 100).toFixed(0)} pt`}</div></td>
              <td className="r num small muted">{usd(p.volume_24h)}</td>
            </tr>))}</tbody>
        </table>
      </>
    ) : tab === "filings" ? (
      <>
        <p className="hint">Company event reports (Form 8-K) as the SEC receives them. Routine filings from companies you do not follow are hidden.</p>
        <table className="quotes">
          <tbody>{filings.map((f) => (
            <tr key={f.id} onClick={() => window.open(f.url, "_blank", "noopener")}>
              <th scope="row">{f.symbol && <span className="sym num">{f.symbol} </span>}{f.company}
                <div className="why">{f.items.filter((i) => ITEM[i]).map((i) => ITEM[i]).join(" · ") || "Items not listed"}</div></th>
              <td className="r small">{f.high && <span className="tag alert">Serious</span>}{f.watched && <span className="tag insider">Yours</span>}</td>
              <td className="r small muted nowrap">{when(f.filed)}</td>
            </tr>))}</tbody>
        </table>
        {data?.filings && filings.length === 0 && <p className="empty">Nothing from your watchlist yet.</p>}
      </>
    ) : (
      <>
        <table className="quotes">
          <tbody>{earnings.slice(0, 150).map((e) => {
            const head = e.date !== lastDay; lastDay = e.date;
            return [head && <tr key={e.date} className="static daybreak"><th colSpan={3}>{fmtDate(e.date)}</th></tr>,
              <tr key={e.date + e.symbol} onClick={() => open({ kind: "quote", symbol: e.symbol })}>
                <th scope="row"><span className="sym num">{e.symbol}</span>{e.watched && <span className="tag insider">Yours</span>}</th>
                <td className="small muted">{HOUR[e.hour] ?? ""}</td>
                <td className="r num small">{e.eps != null ? `EPS ${e.eps.toFixed(2)}${e.eps_est != null ? ` vs ${e.eps_est.toFixed(2)} expected` : ""}` : e.eps_est != null ? `EPS ${e.eps_est.toFixed(2)} expected` : ""}</td>
              </tr>];
          })}</tbody>
        </table>
      </>
    );
  return (
    <Panel title="Events" right={<>
      {tab !== "predictions" && <button className={`chip ${mine ? "on" : ""}`} onClick={() => setMine(!mine)} aria-pressed={mine}>My stocks</button>}
      <Tabs tabs={[["predictions", "Predictions"], ["filings", "8-K filings"], ["earnings", "Earnings"]]} value={tab} onChange={setTab} />
    </>}>
      {body}
      <Age data={data} job={tab} />
    </Panel>
  );
}
