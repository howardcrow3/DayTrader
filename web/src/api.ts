export type Point = [number, number];

export interface Quote {
  symbol: string;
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
}

export interface Macro {
  label: string; fred: string; unit: string; decimals: number; note: string;
  latest: [string, number] | null; prior: [string, number] | null; year_ago: [string, number] | null;
  series: [string, number][]; stale?: boolean;
}

export interface CalEvent { source: string; kind: string; title: string; date: string; time?: string | null; detail?: string; link?: string }

export interface JobStatus { ok: boolean; at?: number; error?: string; error_at?: number; errors?: Record<string, string> }

export interface Reason { text: string; points: number }
export interface InsiderItem {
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
  macro: Macro[];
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

async function get<T>(path: string): Promise<T> {
  const r = await fetch(path);
  if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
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
  news: (symbol: string) => get<Article[]>(`/api/news?symbol=${encodeURIComponent(symbol)}&limit=30`),
};
