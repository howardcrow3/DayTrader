import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState, type ReactNode } from "react";
import { api, type CalEvent, type InsiderItem, type Overview, type Quote } from "../api";
import { useOpenDetail, type DetailTarget } from "../detail";
import { ago, arrow, compact, dir, fmtChange, fmtDate, fmtMacro, fmtPrice } from "../format";
import { MacroChart } from "./MacroChart";
import { PriceChart } from "./PriceChart";
import { money, scoreClass, what, who } from "./Insiders";
import { TONE, leadText } from "./Stories";

const RANGES: [string, string][] = [["1d", "1D"], ["5d", "5D"], ["1mo", "1M"], ["6mo", "6M"], ["1y", "1Y"], ["5y", "5Y"], ["max", "Max"]];

/** Full-screen drill-down for any clicked item. Esc or the backdrop closes it. */
export function Detail({ target, overview, onClose }: { target: DetailTarget; overview?: Overview; onClose: () => void }) {
  useEffect(() => {
    const key = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [onClose]);
  return (
    <div className="backdrop" onClick={onClose}>
      <div className="detail" role="dialog" aria-modal="true" onClick={(e) => e.stopPropagation()}>
        <button className="close" onClick={onClose} aria-label="Close">×</button>
        {target.kind === "quote" && <QuoteDetail symbol={target.symbol} label={target.label} unit={target.unit} overview={overview} />}
        {target.kind === "story" && <StoryDetail id={target.id} overview={overview} />}
        {target.kind === "macro" && <MacroDetail id={target.id} />}
        {target.kind === "event" && <EventDetail event={target.event} />}
        {target.kind === "filing" && <FilingDetail id={target.id} overview={overview} />}
      </div>
    </div>
  );
}

function findQuote(o: Overview | undefined, symbol: string): Quote | null {
  if (!o) return null;
  for (const list of [o.markets, o.sectors, o.watchlist, o.trending]) {
    const hit = (list as { symbol: string; quote: Quote | null }[]).find((x) => x.symbol === symbol);
    if (hit?.quote) return hit.quote;
  }
  return null;
}

function Stat({ k, v }: { k: string; v: ReactNode }) {
  return <div className="stat"><span className="muted small">{k}</span><span className="num">{v}</span></div>;
}

function QuoteDetail({ symbol, label, unit, overview }: { symbol: string; label?: string; unit?: string; overview?: Overview }) {
  const [range, setRange] = useState("1d");
  const chart = useQuery({ queryKey: ["chart", symbol, range], queryFn: () => api.chart(symbol, range), refetchInterval: range === "1d" ? 60_000 : false });
  const news = useQuery({ queryKey: ["news", symbol], queryFn: () => api.news(symbol) });
  const live = findQuote(overview, symbol);
  const q = range === "1d" ? (chart.data ?? live) : live ?? chart.data;
  const c = chart.data;
  const first = c?.points?.[0]?.[1];
  const last = c?.points?.at(-1)?.[1];
  const rangeChg = range !== "1d" && first && last ? ((last - first) / first) * 100 : null;
  const d = range === "1d" ? dir(q) : rangeChg == null ? "flat" : rangeChg >= 0 ? "up" : "down";
  const stories = (overview?.stories ?? []).filter((s) => s.tickers.includes(symbol));
  const filings = (overview?.insiders ?? []).filter((i) => i.symbol === symbol);
  const open = useOpenDetail();
  // The same cached answers the panels use: what else the site knows about this symbol.
  const intel = useQuery({ queryKey: ["intel"], queryFn: api.intel, staleTime: 60_000 }).data;
  const signal = useQuery({ queryKey: ["signals"], queryFn: api.signals, staleTime: 120_000 }).data?.signals.find((x) => x.symbol === symbol);
  const today = new Date().toISOString().slice(0, 10);
  const earn = (intel?.earnings ?? []).filter((e) => e.symbol === symbol && e.date >= today).sort((x, y) => x.date.localeCompare(y.date))[0];
  const eightK = (intel?.filings ?? []).filter((f) => f.symbol === symbol).slice(0, 6);
  const isStock = /^[A-Z][A-Z0-9.-]{0,9}$/.test(symbol);
  const card = useQuery({ queryKey: ["ticker", symbol], queryFn: () => api.ticker(symbol), enabled: isStock, staleTime: 3_600_000 }).data;
  const st = card?.stats;
  const qc = useQueryClient();
  const [watching, setWatching] = useState<string | null>(null);
  const watch = async (move: number) => {
    try { await api.addMonitor({ kind: "move", symbol, op: "above", value: String(move), words: "", only: "" }); setWatching(`You will get an alert when ${symbol} moves ${move}% in a day.`); }
    catch (e) { setWatching(e instanceof Error ? e.message : "Could not add that."); }
    qc.invalidateQueries({ queryKey: ["monitors"] });
  };
  const pc = (n: number | null | undefined) => n == null ? "–" : <span className={n >= 0 ? "up" : "down"}>{n >= 0 ? "+" : ""}{n.toFixed(1)}%</span>;
  return (
    <>
      <header className="d-head">
        <div>
          <h1>{label ?? symbol} {label && <span className="muted num">{symbol}</span>}</h1>
          {q?.name && q.name !== label && <p className="muted">{q.name}</p>}
        </div>
        <div className="d-price">
          <span className="big num">{fmtPrice(q?.price, unit)}</span>
          <span className={`num ${dir(q)}`}>{arrow(dir(q))} {fmtChange(q, unit)} today</span>
          {rangeChg != null && <span className={`num small ${d}`}>{rangeChg >= 0 ? "+" : ""}{rangeChg.toFixed(2)}% over {RANGES.find((r) => r[0] === range)?.[1]}</span>}
        </div>
      </header>
      <div className="seg ranges">
        {RANGES.map(([r, l]) => <button key={r} className={r === range ? "on" : ""} onClick={() => setRange(r)}>{l}</button>)}
      </div>
      <div className="chart-box">
        {chart.isLoading && <p className="empty">Loading chart…</p>}
        {chart.isError && <p className="empty">Chart unavailable: {(chart.error as Error).message}</p>}
        {c && c.points.length > 1 && <PriceChart key={range} points={c.points} base={range === "1d" ? c.prev_close : null} up={d !== "down"} intraday={range === "1d" || range === "5d" || range === "1mo"} />}
      </div>
      <div className="stats">
        <Stat k="Prev close" v={fmtPrice(q?.prev_close, unit)} />
        <Stat k="Day low" v={fmtPrice(q?.low, unit)} />
        <Stat k="Day high" v={fmtPrice(q?.high, unit)} />
        <Stat k="Volume" v={compact(q?.volume)} />
        <Stat k="Source" v={<span className="small">{q?.source ?? "–"}{q?.delayed ? " (EOD)" : ""}</span>} />
      </div>
      {st && (
        <section>
          <h3>The past year</h3>
          <div className="stats">
            <Stat k="1 week" v={pc(st.week)} />
            <Stat k="1 month" v={pc(st.month)} />
            <Stat k="3 months" v={pc(st.quarter)} />
            <Stat k="1 year" v={pc(st.year)} />
            <Stat k="From 52-week high" v={pc(st.from_high)} />
            <Stat k="50-day average" v={st.avg50 == null ? "–" : <>{fmtPrice(st.avg50, unit)} <span className={`small ${st.last >= st.avg50 ? "up" : "down"}`}>{st.last >= st.avg50 ? "above" : "below"}</span></>} />
            <Stat k="200-day average" v={st.avg200 == null ? "–" : <>{fmtPrice(st.avg200, unit)} <span className={`small ${st.last >= st.avg200 ? "up" : "down"}`}>{st.last >= st.avg200 ? "above" : "below"}</span></>} />
            <Stat k="Swing (30-day, yearly rate)" v={`${st.vol30.toFixed(0)}%`} />
          </div>
          {st.range_pos != null && (
            <div className="range52" title={`52-week range ${fmtPrice(st.low, unit)} to ${fmtPrice(st.high, unit)}`}>
              <span className="small muted num">{fmtPrice(st.low, unit)}</span>
              <span className="range52-bar"><span style={{ left: `${st.range_pos}%` }} /></span>
              <span className="small muted num">{fmtPrice(st.high, unit)}</span>
            </div>
          )}
        </section>
      )}
      {isStock && (
        <p className="small muted watch-row">
          {watching ?? <>Alert me when {symbol} moves{" "}
            {[3, 5, 8].map((n, i) => <span key={n}>{i > 0 && ", "}<button className="link" onClick={() => watch(n)}>{n}%</button></span>)} in a day.
            {(card?.monitors?.length ?? 0) > 0 && ` Watching already: ${card!.monitors!.map((m) => m.label).join("; ")}.`}</>}
        </p>
      )}
      {(signal || earn) && (
        <section className="radar">
          {signal && <p className={`radar-line ${signal.tone}`}><span className="signal-kind">Signal</span><span>{signal.title.replace(`${symbol}: `, "")}</span></p>}
          {earn && <p className="radar-line"><span className="signal-kind">Earnings</span><span>Reports {fmtDate(earn.date)}{earn.hour === "bmo" ? ", before the open" : earn.hour === "amc" ? ", after the close" : ""}{earn.eps_est != null ? ` · estimate $${earn.eps_est.toFixed(2)} a share` : ""}</span></p>}
        </section>
      )}
      {eightK.length > 0 && (
        <section>
          <h3>Company filings (8-K)</h3>
          <ul className="d-list">
            {eightK.map((f) => (
              <li key={f.id}><a href={f.url} target="_blank" rel="noreferrer">{f.company}: items {f.items.join(", ")}</a>
                <span className="muted small"> · {ago(new Date(f.filed).getTime() / 1000)}{f.high ? " · flagged" : ""}</span></li>
            ))}
          </ul>
        </section>
      )}
      {stories.length > 0 && (
        <section>
          <h3>Stories mentioning {symbol}</h3>
          <ul className="d-list">
            {stories.map((s) => (
              <li key={s.id}><button className="linkish" onClick={() => open({ kind: "story", id: s.id })}>{s.title}</button>
                <span className="muted small"> · {s.outlets.length} sources · {ago(s.last)}</span></li>
            ))}
          </ul>
        </section>
      )}
      {filings.length > 0 && (
        <section>
          <h3>Insider and Congress trades</h3>
          <ul className="d-list">
            {filings.map((i) => (
              <li key={i.id}><button className="linkish" onClick={() => open({ kind: "filing", id: i.id })}>{what(i)}: {who(i)}</button>
                <span className="muted small"> · score {i.score} · {fmtDate(i.trade_date)}</span></li>
            ))}
          </ul>
        </section>
      )}
      <section>
        <h3>Headlines</h3>
        {news.data?.length ? (
          <ul className="d-list">
            {news.data.map((a) => (
              <li key={a.id}><a href={a.link} target="_blank" rel="noreferrer">{a.title}</a> <span className="muted small">· {a.source} · {ago(a.published)}</span></li>
            ))}
          </ul>
        ) : <p className="empty">{news.isLoading ? "Loading…" : "No recent headlines for this symbol."}</p>}
      </section>
    </>
  );
}

function StoryDetail({ id, overview }: { id: string; overview?: Overview }) {
  const story = useQuery({ queryKey: ["story", id], queryFn: () => api.story(id) });
  const open = useOpenDetail();
  const s = story.data ?? overview?.stories.find((x) => x.id === id);
  if (!s) {
    if (!story.isError) return <p className="empty">Loading…</p>;
    // Only the server saying it has never heard of the story means it aged out; anything else (a dropped
    // connection, an expired sign-in) is worth another try.
    const gone = /unknown story/.test(String(story.error));
    return <p className="empty">{gone ? "This story has aged out." : <>Couldn't load this story. <button className="link" onClick={() => story.refetch()}>Try again</button></>}</p>;
  }
  const span = Math.max(1, s.last - s.first);
  const tone = s.tone ? TONE[s.tone] : null;
  return (
    <>
      <header className="d-head">
        <div>
          <p className="kicker">{[s.kind, ...s.topics.filter((t) => t !== s.kind)].filter(Boolean).join(" · ") || "Story"}</p>
          <h1>{s.title}</h1>
          <p className="muted small">{s.count} articles from {s.outlets.length} {s.outlets.length === 1 ? "source" : "sources"} · first seen {ago(s.first)} · updated {ago(s.last)}
            {s.tier_label && <> · best source: {s.tier_label.toLowerCase()}</>}
            {tone && <> · <span className={tone.cls}>{tone.label}</span></>}</p>
          {s.lead && <p className="small"><strong>{s.lead.verdict === "price" ? "The price moved first." : s.lead.verdict === "news" ? "The headline came first." : "Price and headline moved together."}</strong> {leadText(s.lead)}</p>}
        </div>
      </header>
      {s.summary ? <p className="lede">{s.summary}</p> : <p className="muted">No summary yet. {s.summarized ? "" : "Summaries need an Anthropic credential; see the README."}</p>}
      {s.why.length > 0 && (
        <section>
          <h3>Why it matters</h3>
          <ul className="why-list">{s.why.map((w, i) => <li key={i}>{w}</li>)}</ul>
        </section>
      )}
      {s.tickers.length > 0 && (
        <section>
          <h3>Tickers</h3>
          <div className="ticker-row">
            {s.tickers.map((t) => {
              const q = findQuote(overview, t), d = dir(q);
              return (
                <button key={t} className="ticker" onClick={() => open({ kind: "quote", symbol: t })}>
                  <span className="sym num">{t}</span>
                  <span className={`num small ${d}`}>{q ? `${arrow(d)} ${fmtChange(q)}` : "quote"}</span>
                </button>
              );
            })}
          </div>
        </section>
      )}
      <section>
        <h3>Coverage timeline</h3>
        <div className="timeline" aria-hidden="true">
          {s.articles.map((a) => <span key={a.id} className="tick" style={{ left: `${((a.published - s.first) / span) * 100}%` }} title={`${a.source}: ${a.title}`} />)}
        </div>
        <div className="timeline-labels muted small"><span>{ago(s.first)}</span><span>{ago(s.last)}</span></div>
      </section>
      <section>
        <h3>Sources ({s.articles.length})</h3>
        <table className="sources">
          <tbody>
            {s.articles.map((a) => (
              <tr key={a.id}>
                <td className="muted small nowrap">{a.source}</td>
                <td><a href={a.link} target="_blank" rel="noreferrer">{a.title}</a>{a.summary && <div className="muted small clamp">{a.summary}</div>}</td>
                <td className="muted small nowrap r">{ago(a.published)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
    </>
  );
}

function MacroDetail({ id }: { id: string }) {
  const m = useQuery({ queryKey: ["macro", id], queryFn: () => api.macro(id) });
  if (!m.data) return <p className="empty">{m.isError ? "Series unavailable." : "Loading…"}</p>;
  const x = m.data;
  const recent = x.series.slice(-12).reverse();
  return (
    <>
      <header className="d-head">
        <div>
          <h1>{x.label}</h1>
          <p className="muted small">{x.note} · FRED <a href={`https://fred.stlouisfed.org/series/${x.fred}`} target="_blank" rel="noreferrer">{x.fred}</a></p>
        </div>
        <div className="d-price">
          <span className="big num">{fmtMacro(x.latest?.[1], x.unit, x.decimals)}</span>
          <span className="muted small">{x.latest ? fmtDate(x.latest[0]) : ""}</span>
        </div>
      </header>
      <div className="stats">
        <Stat k="Prior" v={fmtMacro(x.prior?.[1], x.unit, x.decimals)} />
        <Stat k="Year ago" v={fmtMacro(x.year_ago?.[1], x.unit, x.decimals)} />
      </div>
      <div className="chart-box tall"><MacroChart series={x.series} unit={x.unit} decimals={x.decimals} label={x.label} /></div>
      <section>
        <h3>Recent readings</h3>
        <table className="sources">
          <tbody>{recent.map(([d, v]) => <tr key={d}><td className="num">{fmtDate(d)}</td><td className="num r">{fmtMacro(v, x.unit, x.decimals)}</td></tr>)}</tbody>
        </table>
      </section>
    </>
  );
}

function EventDetail({ event: e }: { event: CalEvent }) {
  return (
    <>
      <header className="d-head">
        <div>
          <p className="kicker">{e.source}</p>
          <h1>{e.title}</h1>
          <p className="muted">{fmtDate(e.date)}{e.time ? ` at ${e.time} ET` : ""}</p>
        </div>
      </header>
      {e.detail && <p className="lede">{e.detail}</p>}
      {e.link && <p><a href={e.link} target="_blank" rel="noreferrer">Official release page</a></p>}
    </>
  );
}

function FilingDetail({ id, overview }: { id: string; overview?: Overview }) {
  const q = useQuery({ queryKey: ["insider", id], queryFn: () => api.insider(id) });
  const open = useOpenDetail();
  const i = q.data ?? overview?.insiders.find((x) => x.id === id);
  if (!i) return <p className="empty">{q.isError ? "This filing has aged out." : "Loading…"}</p>;
  if (i.kind === "whale") return <WhaleDetail i={i} />;
  const quote = findQuote(overview, i.symbol), d = dir(quote);
  const insider = i.kind === "insider";
  return (
    <>
      <header className="d-head">
        <div>
          <p className="kicker">{insider ? "SEC Form 4 · open-market purchase" : `${i.chamber} periodic transaction report`}</p>
          <h1>{i.company} <span className="muted num">{i.symbol}</span></h1>
          <p className="muted">{who(i)}</p>
        </div>
        <div className="d-price">
          <span className={`score big-score ${scoreClass(i.score)}`}>{i.score}</span>
          <span className="muted small">signal score</span>
        </div>
      </header>
      <div className="stats">
        <Stat k={insider ? "Bought" : i.side === "buy" ? "Bought" : i.side === "sell" ? "Sold" : "Type"} v={insider ? money(i.value) : i.amount} />
        {insider && <Stat k="Shares" v={compact(i.shares)} />}
        {insider && <Stat k="Avg price" v={fmtPrice(i.price)} />}
        {insider && i.stake_change != null && <Stat k="Stake change" v={`+${(i.stake_change * 100).toFixed(0)}%`} />}
        <Stat k="Trade date" v={fmtDate(i.trade_date)} />
        <Stat k="Filed" v={`${fmtDate(i.filed)}${i.lag_days != null ? ` (${i.lag_days}d)` : ""}`} />
        <Stat k="Price now" v={<button className="linkish num" onClick={() => open({ kind: "quote", symbol: i.symbol })}>{fmtPrice(quote?.price)} <span className={d}>{fmtChange(quote)}</span></button>} />
        {!insider && i.sector && <Stat k="Sector" v={<span className="small">{i.sector}</span>} />}
      </div>
      <section>
        <h3>Why it scored {i.score}</h3>
        <table className="sources">
          <tbody>{i.reasons.map((r) => <tr key={r.text}><td>{r.text}</td><td className="num r">+{r.points}</td></tr>)}</tbody>
        </table>
      </section>
      {!insider && (i.committees?.length ?? 0) > 0 && (
        <section>
          <h3>Committees</h3>
          <p className="small">{i.committees!.map((c, n) => <span key={c} className={i.committee_match?.includes(c) ? "accent" : ""}>{n ? " · " : ""}{c}</span>)}</p>
        </section>
      )}
      {i.cluster.length > 0 && (
        <section>
          <h3>{insider ? "Other insiders buying" : "Other members, same trade"}</h3>
          <p>{i.cluster.join(", ")}</p>
        </section>
      )}
      {(i.related?.length ?? 0) > 0 && (
        <section>
          <h3>Other activity in {i.symbol}</h3>
          <ul className="d-list">
            {i.related!.map((r) => (
              <li key={r.id}><button className="linkish" onClick={() => open({ kind: "filing", id: r.id })}>{what(r)}: {who(r)}</button>
                <span className="muted small"> · score {r.score} · {fmtDate(r.trade_date)}</span></li>
            ))}
          </ul>
        </section>
      )}
      <p style={{ marginTop: 18 }}><a href={i.url} target="_blank" rel="noreferrer">Open the official filing ↗</a></p>
      {!insider && <p className="muted small">Members have up to 45 days to report a trade, so this is a disclosure, not a live signal. Amounts are the ranges members report.</p>}
    </>
  );
}

function WhaleDetail({ i }: { i: InsiderItem }) {
  const time = (ts: number) => new Date(ts * 1000).toLocaleString("en-US", { timeZone: "America/New_York", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
  return (
    <>
      <header className="d-head">
        <div>
          <p className="kicker">Polymarket · top wallets buying together</p>
          <h1>{i.company}</h1>
          <p className="muted">Outcome bought: <span className="accent">{i.outcome}</span></p>
        </div>
        <div className="d-price">
          <span className={`score big-score ${scoreClass(i.score)}`}>{i.score}</span>
          <span className="muted small">signal score</span>
        </div>
      </header>
      <div className="stats">
        <Stat k="Wallets" v={i.wallets?.length ?? 0} />
        <Stat k="Bought together" v={money(i.value)} />
        <Stat k="Avg price" v={i.avg_price != null ? `${(i.avg_price * 100).toFixed(0)}¢` : "–"} />
      </div>
      <section>
        <h3>Why it scored {i.score}</h3>
        <table className="sources"><tbody>{i.reasons.map((r) => <tr key={r.text}><td>{r.text}</td><td className="num r">+{r.points}</td></tr>)}</tbody></table>
      </section>
      <section>
        <h3>Wallets</h3>
        <table className="sources">
          <tbody>{i.wallets?.map((w) => (
            <tr key={w.wallet}>
              <td><a href={w.url} target="_blank" rel="noreferrer">{w.name}</a>{w.rank ? <span className="muted small"> · #{w.rank} by profit</span> : null}</td>
              <td className="num r">{money(w.cash)}</td>
              <td className="muted small r nowrap">{time(w.first)} ET</td>
            </tr>))}</tbody>
        </table>
      </section>
      <p style={{ marginTop: 18 }}><a href={i.url} target="_blank" rel="noreferrer">Open the market on Polymarket ↗</a></p>
      <p className="muted small">Prices are the cost of one share that pays $1 if the outcome happens, so 62¢ means the market puts it at about 62%.</p>
    </>
  );
}
