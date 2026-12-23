export type Point = [number, number];

export interface Quote {
  symbol: string;
  proxy?: string;
  name?: string | null;
  price: number | null;
  prev_close: number | null;
  change: number | null;
  change_pct: number | null;
  time?: number | null;
  high?: number | null;
  low?: number | null;
  volume?: number | null;
  points: Point[];
  source: string;
  delayed?: boolean;
  stale?: boolean;
  as_of?: string;
  range?: string;
}

export interface MarketItem { label: string; symbol: string; unit?: string; fred?: string; quote: Quote | null }
export interface SectorItem { label: string; symbol: string; quote: Quote | null }
export interface InsiderFlag { kind: "insider" | "congress"; score: number; id: string; label: string }
export interface StockItem { symbol: string; quote: Quote | null; insider?: InsiderFlag | null; headline?: string | null; story_id?: string | null; outlets?: number; mentions?: number; yahoo_rank?: number | null }

export interface Article { id: string; source: string; title: string; link: string; summary?: string; published: number }
export interface Story {
  id: string; title: string; summary: string; why: string[]; tone: string | null; summarized: boolean;
  tickers: string[]; topics: string[]; outlets: string[]; count: number; first: number; last: number;
  score: number; articles: Article[];
  tier?: number; tier_label?: string; kind?: string | null; lead?: StoryLead | null;
}
/** Whether the stock moved before or after the first headline. Absent when it cannot be told. */
export interface StoryLead { symbol: string; verdict: "price" | "news" | "mixed"; before_pct: number; after_pct: number; total_pct: number }

export interface Macro {
  label: string; fred: string; unit: string; decimals: number; note: string;
  latest: [string, number] | null; prior: [string, number] | null; year_ago: [string, number] | null;
  series: [string, number][]; stale?: boolean;
  group?: string | null;          // a titled section of the Economy panel; none = the main list
  good?: "up" | "down" | null;   // the direction that is good news; colours the arrow and line
}

export interface CalEvent { source: string; kind: string; title: string; date: string; time?: string | null; detail?: string; link?: string }

export interface JobStatus { ok: boolean; at?: number; error?: string; error_at?: number; errors?: Record<string, string>; fails?: number; retry_at?: number }

export interface Reason { text: string; points: number }
export interface InsiderItem {
  below?: boolean;   // under the usual score bar; shown so a quiet day is not a blank panel
  id: string; kind: "insider" | "congress" | "whale"; symbol: string; company: string; who: string;
  value: number | null; trade_date: string; filed: string; url: string; score: number; reasons: Reason[]; cluster: string[];
  // Form 4 purchases
  role?: string; shares?: number; price?: number; stake_change?: number | null; joint_owners?: string[];
  // Congress
  chamber?: "House" | "Senate"; district?: string; owner?: string; side?: "buy" | "sell" | "exchange"; type?: string;
  amount?: string; lag_days?: number | null; sector?: string | null; committees?: string[]; committee_match?: string[]; lots?: number; comment?: string;
  // Polymarket whales
  outcome?: string; avg_price?: number | null; wallets?: { wallet: string; name: string; rank: number | null; cash: number; shares: number; first: number; url: string }[];
  related?: InsiderItem[];
}

export interface Overview {
  now: number;
  session: "regular" | "extended" | "closed";
  markets: MarketItem[];
  sectors: SectorItem[];
  watchlist: StockItem[];
  trending: StockItem[];
  problems?: Problem[];           // panels that have been empty or broken for a while
  macro: Macro[];
  economy_stocks?: { symbol: string; label: string; group?: string; quote: Quote | null }[];
  calendar: CalEvent[];
  stories: Story[];
  insiders: InsiderItem[];
  status: Record<string, JobStatus>;
  live_channels: string[];
  live_default: string | null;
  topics: string[];
  sources: string[];
}

export interface LiveStream { name: string; kind: "youtube" | "youtube_channel" | "link"; video_id?: string; channel_id?: string; live?: boolean; url: string; error?: string }

// --- market intelligence gauges ---------------------------------------------------------
export type Obs = [string, number];
export interface CurvePoint { tenor: string; years: number; now: number; month_ago: number | null; year_ago: number | null }
export interface Spread { latest: number; date: string; inverted: boolean; inverted_days: number; series: Obs[] }
export interface Curve { as_of: string; points: CurvePoint[]; spread_10y_2y: Spread | null; spread_10y_3m: Spread | null }
export interface StressCard { id: string; label: string; unit: string; decimals: number; note: string; latest: Obs; prior: Obs; percentile: number | null; level: string | null; series: Obs[] }
export interface Stress { cards: StressCard[]; score: number | null; label: string | null }
export interface Debt { as_of: string; total: number; public: number | null; intragov: number | null; change_1d: number; change_30d: number | null; change_1y: number | null; per_second: number | null; series: Obs[] }
export interface FxPair { pair: string; rate: number; chg_1d: number | null; chg_30d: number | null; series: number[] }
export interface Fx { as_of: string; pairs: FxPair[]; dollar_1d: number | null }
export interface BankRate { bank: string; label: string; rate: number; date: string; last_change: string | null; year_ago: number | null; fred: string }
export interface Commodity { label: string; unit: string; price?: number; date?: string; chg_1d?: number | null; chg_30d?: number | null; chg_1y?: number | null; series?: number[]; source: string; etf?: string; quote?: Quote | null }
export interface Coin { id: string; symbol: string; name: string; price: number; market_cap: number | null; volume: number | null; chg_24h: number | null; chg_7d: number | null; spark?: number[]; deviation?: number; state?: string }
export interface Crypto { coins: Coin[]; stablecoins: Coin[] }
export interface CotRow { code: string; label: string; date: string; net: number; change: number; oi: number | null; net_pct_oi: number | null; percentile: number | null; series: number[] }
export interface AaiiRow { date: string; bullish: number; neutral: number; bearish: number }
export interface Aaii { latest: AaiiRow; spread: number; history: AaiiRow[]; averages: { bullish: number; neutral: number; bearish: number } }
export interface RegimeSignal { name: string; bullish: boolean | null; value: string; rule: string }
export interface Regime { signals: RegimeSignal[]; bullish: number; known: number; share: number | null; verdict: string | null; mayer: number | null }
export interface FgPart { key: string; score: number; weight: number; detail: string; note: string }
export interface FearGreed { score: number; label: string; parts: FgPart[]; missing: string[]; coverage: number; history: [string, number][] }
export interface Filing { id: string; form: string; company: string; cik: number; symbol: string | null; filed: string; url: string; items: string[]; high: boolean; watched: boolean }
export interface Earning { symbol: string; date: string; hour: string; eps_est: number | null; eps: number | null; rev_est: number | null; rev: number | null; watched: boolean }
export interface Prediction { id: string; source?: string; title: string; url: string; volume_24h: number | null; volume: number | null; end: string | null; markets: number; lead: { question: string; yes: number; outcome: string; chg_1d: number | null; volume_24h: number }; tags: string[] }
export type JobState = "fresh" | "stale" | "failing" | "pending" | "needs_key";
export interface BreadthDay { date: string; universe: number; above50: number | null; above200: number | null; advancers: number; decliners: number; highs: number; lows: number; ad_line: number }
export interface Breadth {
  sectors: { up: number; down: number; total: number; rows: { symbol: string; name: string; change_pct: number }[] } | null;
  market: { as_of: string; universe: number; min_price: number | null; latest: BreadthDay; history: BreadthDay[] } | null;
  market_missing: string | null;
}
export interface Signal { id: string; kind: "converge" | "topic" | "gauge" | "odds" | "world" | "lead" | "supply"; tone: "up" | "down" | "warn" | "flat"; title: string; detail: string; score: number; symbol?: string; story_id?: string; url?: string; streams?: string[] }
export interface BriefData { date: string; weekday: string; headline: string | null; headline_kind: string | null; lines: { label: string; text: string }[]; stories: { id: string; title: string; outlets: number }[]; signals: number; at: number; written?: { take: string; watch: string[]; at: number; model?: string } | null }
export interface EnergyRow { id: string; label: string; unit: string; price: number; date: string; chg_1w: number | null; chg_1m: number | null; chg_1y: number | null; series: number[] }
export interface Energy { rows: EnergyRow[]; brent_wti: { latest: number; date: string; month_ago: number | null; series: number[] } | null; as_of: string }
export interface Chokepoint { name: string; as_of: string; ships_7d: number; usual: number | null; change_pct: number | null; state: "disrupted" | "slow" | "busy" | "normal" | null; tankers_7d: number; containers_7d: number; latest: number; series: number[] }
export interface Shipping { as_of: string; rows: Chokepoint[] }
export interface IntelData {
  curve: Curve | null; stress: Stress | null; debt: Debt | null; fx: Fx | null; rates: { rows: BankRate[] } | null;
  commodities: { rows: Commodity[] } | null; crypto: Crypto | null; crypto_fng: { value: number; label: string; series: number[] } | null;
  cot: { as_of: string; rows: CotRow[] } | null; aaii: Aaii | null; regime: Regime | null; fear_greed: FearGreed | null;
  filings: Filing[] | null; earnings: Earning[] | null; predictions: Prediction[] | null; breadth: Breadth | null;
  btc_etfs: { symbol: string; quote: Quote | null }[];
  energy: Energy | null; shipping: Shipping | null;
  ages: Record<string, number | null>; states: Record<string, JobState>;
}
export interface HealthJob { name: string; label: string; state: JobState; age: number | null; every: number; max_age: number; error: string | null; needs: string | null; ms: number | null; count: number | null; fails?: number; retry_at?: number | null }
export interface ProbeRow { name: string; host: string; phase: string; status: number | null; ok: boolean; ms: number; error?: string; needs?: string }
export interface WorldEvent { id: string; layer: string; title: string; lat: number; lon: number; time: number; severity: 1 | 2 | 3; url: string | null; detail: string; source: string }
export interface CountryNews { id: string; name: string; lat: number; lon: number; count: number; usual: number; ratio: number | null; headlines: { title: string; link: string | null; source: string | null; published: number }[] }
export interface CountryRisk { id: string; name: string; lat: number; lon: number; score: number; level: "Calm" | "Watch" | "Elevated" | "High"; drivers: string[]; count: number; headlines: { title: string; link: string | null; source: string | null; published: number; kind: string }[] }
export interface TickerStats { last: number; week: number | null; month: number | null; quarter: number | null; year: number | null; high: number; low: number; range_pos: number | null; from_high: number; avg50: number | null; avg200: number | null; vol30: number; days: number }
export interface TickerCard { symbol: string; stats: TickerStats | null; why: string | null; monitors?: Monitor[] }
export interface World { risk?: CountryRisk[]; countries: CountryNews[]; events: WorldEvent[]; layers: Record<string, string>; counts: Record<string, number>; errors: Record<string, string>; age: number | null; now: number }
export interface Health {
  now: number; jobs: HealthJob[]; probe: { at?: number; rows?: ProbeRow[] };
  system: { memory?: { total: number; available: number; swap_total: number; swap_free: number }; process_rss?: number; disk?: { total: number; free: number }; database?: number; load?: number };
  core: Record<string, JobStatus>;
  checks?: PanelCheck[]; problems?: Problem[]; checked_at?: number | null; alert_channels?: string[];
}
export interface PanelCheck { id: string; label: string; ok: boolean; detail: string }
export interface Problem extends PanelCheck { since: number; alerting: boolean }

export interface Monitor { id: string; kind: "price" | "move" | "keyword" | "signal"; label: string; symbol?: string; op?: "above" | "below"; value?: number; words?: string[]; only?: string | null; created: number }
export interface Alert { id: string; monitor_id: string; monitor: string; kind: Monitor["kind"] | "system"; at: number; seen: boolean; title: string; detail?: string; symbol?: string; story_id?: string; url?: string }
export interface MonitorDraft { kind: Monitor["kind"]; symbol: string; op: "above" | "below"; value: string; words: string; only: string }
export interface MonitorData { monitors: Monitor[]; alerts: Alert[]; unseen: number; now: number; signal_kinds: string[] }

async function get<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(path, init);
  if (!r.ok) {
    const body = await r.text();
    let why = body;
    try { why = (JSON.parse(body) as { detail?: string }).detail ?? body; } catch { /* not JSON: show it as it came */ }
    throw new Error(why.slice(0, 200) || `error ${r.status}`);
  }
  return r.json() as Promise<T>;
}

export const api = {
  overview: () => get<Overview>("/api/overview"),
  me: () => get<{ email: string | null; sign_out: string | null }>("/api/me"),
  chart: (symbol: string, range: string) => get<Quote>(`/api/chart/${encodeURIComponent(symbol)}?range=${range}`),
  macro: (id: string) => get<Macro>(`/api/macro/${encodeURIComponent(id)}`),
  story: (id: string) => get<Story>(`/api/story/${encodeURIComponent(id)}`),
  live: (name: string) => get<LiveStream>(`/api/live/${encodeURIComponent(name)}`),
  insider: (id: string) => get<InsiderItem>(`/api/insider/${encodeURIComponent(id)}`),
  intel: () => get<IntelData>("/api/intel"),
  health: () => get<Health>("/api/health"),
  brief: () => get<BriefData>("/api/brief"),
  signals: () => get<{ signals: Signal[]; at: number }>("/api/signals"),
  world: (hours: number) => get<World>(`/api/world?hours=${hours}`),
  rerun: (name: string) => fetch(`/api/intel/refresh/${encodeURIComponent(name)}`, { method: "POST" }),
  ticker: (symbol: string) => get<TickerCard>(`/api/ticker/${encodeURIComponent(symbol)}`),
  monitors: () => get<MonitorData>("/api/monitors"),
  addMonitor: (m: MonitorDraft) => get<Monitor>("/api/monitors", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(m) }),
  removeMonitor: (id: string) => get<{ removed: string }>(`/api/monitors/${encodeURIComponent(id)}`, { method: "DELETE" }),
  alertsSeen: () => get<{ marked: number }>("/api/alerts/seen", { method: "POST" }),
  alertsClear: () => get<{ cleared: boolean }>("/api/alerts/clear", { method: "POST" }),
  news: (symbol: string) => get<Article[]>(`/api/news?symbol=${encodeURIComponent(symbol)}&limit=30`),
};
