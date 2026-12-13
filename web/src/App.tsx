import { useQuery } from "@tanstack/react-query";
import { lazy, Suspense, useCallback, useEffect, useMemo, useState } from "react";
import { Responsive, WidthProvider, type Layout, type Layouts } from "react-grid-layout";
import { api } from "./api";
import { Calendar } from "./components/Calendar";
import { Detail } from "./components/Detail";
import { Economy } from "./components/Economy";
import { Health } from "./components/Health";
import { Insiders } from "./components/Insiders";
import { CryptoPanel, Events, Mood, Positioning, Rates, WorldMoney } from "./components/Intel";
import { Live } from "./components/Live";
import { Markets } from "./components/Markets";
import { Panel } from "./components/Panel";
import { Sectors } from "./components/Sectors";
import { Stocks } from "./components/Stocks";
import { Stories } from "./components/Stories";
import { Tape } from "./components/Tape";
import { DetailContext, type DetailTarget } from "./detail";
import { ago } from "./format";

// The map library is large, so it loads on its own after the rest of the page.
const WorldMap = lazy(() => import("./components/WorldMap"));
const Grid = WidthProvider(Responsive);
const LAYOUT_KEY = "daytrader.layout.v4";
const BREAKPOINTS = { lg: 1400, md: 1000, sm: 700, xs: 0 };
const COLS = { lg: 12, md: 8, sm: 6, xs: 1 };

type Box = [string, number, number, number, number];
const box = (b: Box[]): Layout[] => b.map(([i, x, y, w, h]) => ({ i, x, y, w, h, minW: 1, minH: 3 }));

/** Layout A, "Trading desk": markets strip, then live+sectors | stocks | stories, then economy + calendar. */
const DEFAULTS: Layouts = {
  lg: box([["markets", 0, 0, 12, 4], ["live", 0, 4, 4, 9], ["sectors", 0, 13, 4, 7], ["stocks", 4, 4, 4, 16], ["stories", 8, 4, 4, 16], ["economy", 0, 20, 8, 9], ["calendar", 8, 20, 4, 9], ["insiders", 0, 29, 12, 11], ["mood", 0, 55, 4, 12], ["rates", 4, 55, 4, 12], ["events", 8, 55, 4, 12], ["worldmoney", 0, 67, 4, 11], ["crypto", 4, 67, 4, 11], ["positioning", 8, 67, 4, 11], ["world", 0, 40, 12, 15]]),
  md: box([["markets", 0, 0, 8, 8], ["live", 0, 8, 4, 9], ["sectors", 4, 8, 4, 9], ["stories", 0, 17, 4, 16], ["stocks", 4, 17, 4, 16], ["economy", 0, 33, 8, 11], ["insiders", 0, 44, 8, 12], ["calendar", 0, 56, 8, 8], ["mood", 0, 79, 4, 12], ["rates", 4, 79, 4, 12], ["events", 0, 91, 4, 12], ["worldmoney", 4, 91, 4, 12], ["crypto", 0, 103, 4, 11], ["positioning", 4, 103, 4, 11], ["world", 0, 64, 8, 15]]),
  sm: box([["markets", 0, 0, 6, 10], ["live", 0, 10, 6, 10], ["stories", 0, 20, 6, 16], ["stocks", 0, 36, 6, 14], ["sectors", 0, 50, 6, 8], ["economy", 0, 58, 6, 14], ["insiders", 0, 72, 6, 13], ["calendar", 0, 85, 6, 9], ["mood", 0, 110, 6, 12], ["rates", 0, 122, 6, 12], ["events", 0, 134, 6, 12], ["worldmoney", 0, 146, 6, 11], ["crypto", 0, 157, 6, 11], ["positioning", 0, 168, 6, 11], ["world", 0, 94, 6, 16]]),
  xs: box([["markets", 0, 0, 1, 14], ["live", 0, 14, 1, 8], ["stories", 0, 22, 1, 16], ["stocks", 0, 38, 1, 14], ["sectors", 0, 52, 1, 9], ["economy", 0, 61, 1, 22], ["calendar", 0, 83, 1, 10], ["insiders", 0, 93, 1, 14], ["mood", 0, 125, 1, 12], ["rates", 0, 137, 1, 12], ["events", 0, 149, 1, 12], ["worldmoney", 0, 161, 1, 11], ["crypto", 0, 172, 1, 11], ["positioning", 0, 183, 1, 11], ["world", 0, 107, 1, 18]]),
};

const PHONE_ORDER = ["markets", "live", "stories", "stocks", "mood", "world", "insiders", "sectors", "events", "rates", "economy", "worldmoney", "crypto", "positioning", "calendar"];

function loadLayouts(): Layouts {
  try {
    const saved = JSON.parse(localStorage.getItem(LAYOUT_KEY) ?? "null");
    if (saved && typeof saved === "object") {
      // A panel added since the layout was saved takes its default place; nothing the person arranged moves.
      for (const bp of Object.keys(DEFAULTS)) {
        const have = new Set((saved[bp] ?? []).map((l: Layout) => l.i));
        saved[bp] = [...(saved[bp] ?? []), ...DEFAULTS[bp].filter((l) => !have.has(l.i)).map((l) => ({ ...l, y: Infinity }))];
      }
      return saved as Layouts;
    }
  } catch { /* ignore a bad saved layout */ }
  return DEFAULTS;
}

function useClock() {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => { const t = setInterval(() => setNow(new Date()), 1000); return () => clearInterval(t); }, []);
  return now;
}

/** Phones get a simple stacked page; drag-and-resize starts at 700px wide. */
function useNarrow() {
  const q = "(max-width: 699px)";
  const [narrow, setNarrow] = useState(() => window.matchMedia(q).matches);
  useEffect(() => {
    const m = window.matchMedia(q), on = () => setNarrow(m.matches);
    m.addEventListener("change", on);
    return () => m.removeEventListener("change", on);
  }, []);
  return narrow;
}

const SESSION = { regular: ["Market open", "up"], extended: ["Extended hours", "warn"], closed: ["Market closed", "muted"] } as const;

export function App() {
  const { data, error, dataUpdatedAt } = useQuery({ queryKey: ["overview"], queryFn: api.overview, refetchInterval: 30_000 });
  const { data: intel } = useQuery({ queryKey: ["intel"], queryFn: api.intel, refetchInterval: 60_000 });
  const [detail, setDetail] = useState<DetailTarget | null>(null);
  const [health, setHealth] = useState(false);
  const [query, setQuery] = useState("");
  const [layouts, setLayouts] = useState<Layouts>(loadLayouts);
  const now = useClock();
  const close = useCallback(() => setDetail(null), []);

  const onLayout = useCallback((_: Layout[], all: Layouts) => {
    setLayouts(all);
    localStorage.setItem(LAYOUT_KEY, JSON.stringify(all));
  }, []);
  const reset = () => { localStorage.removeItem(LAYOUT_KEY); setLayouts(DEFAULTS); };

  const failing = useMemo(() => Object.entries(data?.status ?? {}).filter(([, s]) => !s.ok).map(([k]) => k), [data]);
  const search = (e: React.FormEvent) => {
    e.preventDefault();
    const q = query.trim().toUpperCase();
    if (/^[A-Z^][A-Z0-9.=^-]{0,9}$/.test(q) && !(data?.stories ?? []).some((s) => s.title.toUpperCase().includes(q))) {
      setDetail({ kind: "quote", symbol: q });
    }
  };
  const session = data ? SESSION[data.session] : null;
  const narrow = useNarrow();
  const panels = [
    <div key="markets"><Panel title="Markets"><Markets items={data?.markets ?? []} /></Panel></div>,
    <div key="live"><Live channels={data?.live_channels ?? []} fallback={data?.live_default ?? null} /></div>,
    <div key="sectors"><Panel title="Sectors"><Sectors items={data?.sectors ?? []} /></Panel></div>,
    <div key="stocks"><Stocks trending={data?.trending ?? []} watchlist={data?.watchlist ?? []} /></div>,
    <div key="stories"><Stories stories={data?.stories ?? []} topics={data?.topics ?? []} query={query} /></div>,
    <div key="economy"><Panel title="Economy"><Economy items={data?.macro ?? []} /></Panel></div>,
    <div key="insiders"><Insiders items={data?.insiders ?? []} status={data?.status ?? {}} /></div>,
    <div key="calendar"><Panel title="Calendar"><Calendar events={data?.calendar ?? []} /></Panel></div>,
    <div key="world"><Suspense fallback={<Panel title="World events"><p className="voice">Drawing the <b>map.</b></p></Panel>}><WorldMap /></Suspense></div>,
    <div key="mood"><Mood data={intel} /></div>,
    <div key="rates"><Rates data={intel} /></div>,
    <div key="events"><Events data={intel} /></div>,
    <div key="worldmoney"><WorldMoney data={intel} /></div>,
    <div key="crypto"><CryptoPanel data={intel} /></div>,
    <div key="positioning"><Positioning data={intel} /></div>,
  ];
  const unwell = Object.entries(intel?.states ?? {}).filter(([, st]) => st === "failing" || st === "stale").length;

  return (
    <DetailContext.Provider value={setDetail}>
      <header className="top">
        <div className="brand"><span className="logo">◆</span>Blackumber</div>
        {session && <span className={`pill ${session[1]}`}><span className="dot" />{session[0]}</span>}
        <span className="clock num">{now.toLocaleTimeString("en-US", { timeZone: "America/New_York", hour: "numeric", minute: "2-digit", second: "2-digit" })} ET</span>
        <form className="search" onSubmit={search} role="search">
          <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Filter stories, or a ticker + Enter" aria-label="Search" />
        </form>
        <div className="status">
          {error ? <span className="down">Server unreachable</span>
            : failing.length ? <span className="warn" title={failing.map((k) => `${k}: ${data?.status[k].error ?? ""}`).join("\n")}>⚠ {failing.join(", ")} failing</span>
            : data ? <span className="muted">Updated {ago(dataUpdatedAt / 1000)}</span> : <span className="redact w8 loading" aria-label="Loading" />}
          <button className={`ghost ${unwell ? "warn" : ""}`} onClick={() => setHealth(true)} title="Freshness of every data source, and the server's memory and disk">
            Data health{unwell ? ` · ${unwell}` : ""}
          </button>
          {!narrow && <button className="ghost" onClick={reset} title="Put the panels back where they started">Reset layout</button>}
          <Account />
        </div>
      </header>
      <Tape data={data} />
      {narrow ? <div className="stack">{PHONE_ORDER.map((k) => panels.find((p) => p.key === k))}</div> : (
        <Grid className="grid" layouts={layouts} breakpoints={BREAKPOINTS} cols={COLS} rowHeight={30} margin={[28, 28]}
          draggableHandle=".drag-handle" onLayoutChange={onLayout} compactType="vertical">
          {panels}
        </Grid>
      )}
      {detail && <Detail target={detail} overview={data} onClose={close} />}
      {health && <Health onClose={() => setHealth(false)} />}
    </DetailContext.Provider>
  );
}


/** Signed-in Google account and a sign-out link; hidden when run locally without a login. */
function Account() {
  const [me, setMe] = useState<{ email: string | null; sign_out: string | null } | null>(null);
  useEffect(() => { api.me().then(setMe).catch(() => setMe(null)); }, []);
  if (!me?.email) return null;
  return (
    <span className="account" title={`Signed in with Google as ${me.email}`}>
      <span className="muted">{me.email}</span>
      <a className="ghost button" href={me.sign_out ?? "/oauth2/sign_out"}>Sign out</a>
    </span>
  );
}
