import { useQuery } from "@tanstack/react-query";
import { lazy, Suspense, useCallback, useEffect, useMemo, useState } from "react";
import { Responsive, WidthProvider, type Layout, type Layouts } from "react-grid-layout";
import { api } from "./api";
import { Calendar } from "./components/Calendar";
import { Detail } from "./components/Detail";
import { Economy } from "./components/Economy";
import { Health } from "./components/Health";
import { Insiders } from "./components/Insiders";
import { Alerts } from "./components/Alerts";
import { Brief } from "./components/Brief";
import { Palette } from "./components/Palette";
import { Signals } from "./components/Signals";
import { CryptoPanel, Events, Mood, Positioning, Rates, Supply, WorldMoney } from "./components/Intel";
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
const ROW_HEIGHT = 30, ROW_GAP = 28, TILE_MIN = 104, TILE_GAP = 16, TILE_ROW_GAP = 12;  // one grid row and the gap between panels, in pixels
const box = (b: Box[]): Layout[] => b.map(([i, x, y, w, h]) => ({ i, x, y, w, h, minW: 1, minH: 3 }));

/** Layout A, "Trading desk": markets strip, then live+sectors | stocks | stories, then economy + calendar. */
const DEFAULTS: Layouts = {
  lg: box([["markets", 0, 0, 12, 4], ["live", 0, 16, 4, 9], ["sectors", 0, 25, 4, 7], ["stocks", 4, 16, 4, 16], ["stories", 8, 16, 4, 16], ["economy", 0, 32, 8, 13], ["calendar", 8, 32, 4, 13], ["insiders", 0, 41, 12, 11], ["mood", 0, 67, 4, 12], ["rates", 4, 67, 4, 12], ["events", 8, 67, 4, 12], ["worldmoney", 0, 79, 4, 11], ["crypto", 4, 79, 4, 11], ["positioning", 8, 79, 4, 11], ["supply", 0, 90, 12, 10], ["world", 0, 52, 12, 15], ["signals", 0, 9, 8, 7], ["alerts", 8, 9, 4, 7], ["brief", 0, 4, 12, 7]]),
  md: box([["markets", 0, 0, 8, 8], ["live", 0, 23, 4, 9], ["sectors", 4, 23, 4, 9], ["stories", 0, 32, 4, 16], ["stocks", 4, 32, 4, 16], ["economy", 0, 48, 8, 16], ["insiders", 0, 59, 8, 12], ["calendar", 0, 71, 8, 8], ["mood", 0, 94, 4, 12], ["rates", 4, 94, 4, 12], ["events", 0, 106, 4, 12], ["worldmoney", 4, 106, 4, 12], ["crypto", 0, 118, 4, 11], ["positioning", 4, 118, 4, 11], ["supply", 0, 129, 8, 11], ["world", 0, 79, 8, 15], ["signals", 0, 15, 8, 8], ["alerts", 0, 22.5, 8, 6], ["brief", 0, 8, 8, 8]]),
  sm: box([["markets", 0, 0, 6, 10], ["live", 0, 27, 6, 10], ["stories", 0, 37, 6, 16], ["stocks", 0, 53, 6, 14], ["sectors", 0, 67, 6, 8], ["economy", 0, 75, 6, 14], ["insiders", 0, 89, 6, 13], ["calendar", 0, 102, 6, 9], ["mood", 0, 127, 6, 12], ["rates", 0, 139, 6, 12], ["events", 0, 151, 6, 12], ["worldmoney", 0, 163, 6, 11], ["crypto", 0, 174, 6, 11], ["positioning", 0, 185, 6, 11], ["supply", 0, 196, 6, 12], ["world", 0, 111, 6, 16], ["signals", 0, 18, 6, 9], ["alerts", 0, 26.5, 6, 7], ["brief", 0, 10, 6, 10]]),
  xs: box([["markets", 0, 0, 1, 14], ["live", 0, 37, 1, 8], ["stories", 0, 45, 1, 16], ["stocks", 0, 61, 1, 14], ["sectors", 0, 75, 1, 9], ["economy", 0, 84, 1, 22], ["calendar", 0, 106, 1, 10], ["insiders", 0, 116, 1, 14], ["mood", 0, 148, 1, 12], ["rates", 0, 160, 1, 12], ["events", 0, 172, 1, 12], ["worldmoney", 0, 184, 1, 11], ["crypto", 0, 195, 1, 11], ["positioning", 0, 206, 1, 11], ["supply", 0, 217, 1, 13], ["world", 0, 130, 1, 18], ["signals", 0, 26, 1, 11], ["alerts", 0, 36.5, 1, 9], ["brief", 0, 14, 1, 12]]),
};

const PHONE_ORDER = ["markets", "brief", "signals", "alerts", "live", "stories", "stocks", "mood", "world", "insiders", "sectors", "events", "rates", "economy", "worldmoney", "supply", "crypto", "positioning", "calendar"];

function loadLayouts(): Layouts {
  try {
    const saved = JSON.parse(localStorage.getItem(LAYOUT_KEY) ?? "null");
    if (saved && typeof saved === "object") {
      // A panel added since the layout was saved takes its default place; nothing the person arranged moves.
      for (const bp of Object.keys(DEFAULTS)) {
        const have = new Set((saved[bp] ?? []).map((l: Layout) => l.i));
        // Alerts belongs with Signals, so it goes directly under that panel wherever the person put it.
        const sig = (saved[bp] ?? []).find((l: Layout) => l.i === "signals");
        const place = (l: Layout): Layout => l.i === "alerts" && sig ? { ...l, x: sig.x, w: sig.w, y: sig.y + sig.h - 0.5 } : { ...l, y: Infinity };
        saved[bp] = [...(saved[bp] ?? []), ...DEFAULTS[bp].filter((l) => !have.has(l.i)).map(place)];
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
  const [palette, setPalette] = useState(false);
  useEffect(() => {
    const k = (e: KeyboardEvent) => { if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") { e.preventDefault(); setPalette((p) => !p); } };
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, []);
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
  const broken = (data?.problems ?? []).filter((p) => !p.id.startsWith("job:"));   // failed jobs are already named beside this
  const session = data ? SESSION[data.session] : null;
  const narrow = useNarrow();
  // The markets strip is exactly as tall as its tiles need. A fixed height left a band of empty space
  // under one row of tiles on a wide screen, and a saved layout would have kept it.
  const tileCount = data?.markets.length ?? 0;
  useEffect(() => {
    if (narrow || !tileCount) return;
    const panel = document.querySelector<HTMLElement>('.panel[aria-label="Markets"]');
    const tiles = panel?.querySelector<HTMLElement>(".tiles"), head = panel?.querySelector<HTMLElement>(".panel-head"), body = panel?.querySelector<HTMLElement>(".panel-body");
    if (!panel || !tiles || !head || !body) return;
    let spread = 0;
    const fit = () => {
      if (!tiles.offsetHeight) return;
      // Even rows: 12 tiles sit as 12, 6+6 or 4+4+4, never 10 with 2 left over.
      const most = Math.max(1, Math.floor((tiles.clientWidth + TILE_GAP) / (TILE_MIN + TILE_GAP)));
      const cols = Math.ceil(tileCount / Math.ceil(tileCount / most));
      const want = `repeat(${cols}, minmax(0, 1fr))`;
      if (tiles.style.gridTemplateColumns !== want) tiles.style.gridTemplateColumns = want;
      const pad = getComputedStyle(body);
      const gaps = Math.ceil(tileCount / cols) - 1;
      const px = head.offsetHeight + tiles.offsetHeight - spread * gaps + parseFloat(pad.paddingTop) + parseFloat(pad.paddingBottom);
      const rows = Math.max(2, Math.ceil((px + ROW_GAP) / (ROW_HEIGHT + ROW_GAP)));
      // Panels snap to whole grid rows, so share what is left over between the tile rows rather than
      // leaving it as a strip underneath.
      const spare = rows * ROW_HEIGHT + (rows - 1) * ROW_GAP - px;
      const next = gaps > 0 ? Math.max(0, Math.floor(spare / gaps)) : 0;
      if (next !== spread) { spread = next; tiles.style.rowGap = `${TILE_ROW_GAP + spread}px`; }
      setLayouts((prev) => {
        let changed = false;
        const next: Layouts = {};
        for (const bp of Object.keys(prev)) next[bp] = prev[bp].map((l) => (l.i === "markets" && l.h !== rows ? (changed = true, { ...l, h: rows, minH: 2 }) : l));
        return changed ? next : prev;
      });
    };
    const watch = new ResizeObserver(fit);
    watch.observe(tiles);
    fit();
    return () => { watch.disconnect(); tiles.style.rowGap = ""; tiles.style.gridTemplateColumns = ""; };
  }, [narrow, tileCount]);
  // The Economy panel grows to show every tile: nothing in it should need scrolling. Like Markets, this wins over
  // a saved layout, because the list gets longer when measures are added.
  const econCount = (data?.macro.length ?? 0) + (data?.economy_stocks?.length ?? 0);
  useEffect(() => {
    if (narrow || !econCount) return;
    const panel = document.querySelector<HTMLElement>('.panel[aria-label="Economy"]');
    const grid = panel?.querySelector<HTMLElement>(".macro"), head = panel?.querySelector<HTMLElement>(".panel-head"), body = panel?.querySelector<HTMLElement>(".panel-body");
    if (!panel || !grid || !head || !body) return;
    const fit = () => {
      if (!grid.offsetHeight) return;
      const pad = getComputedStyle(body);
      const px = head.offsetHeight + grid.offsetHeight + parseFloat(pad.paddingTop) + parseFloat(pad.paddingBottom) + 2;
      const rows = Math.max(4, Math.ceil((px + ROW_GAP) / (ROW_HEIGHT + ROW_GAP)));
      setLayouts((prev) => {
        let changed = false;
        const next: Layouts = {};
        for (const bp of Object.keys(prev)) next[bp] = prev[bp].map((l) => (l.i === "economy" && l.h !== rows ? (changed = true, { ...l, h: rows }) : l));
        return changed ? next : prev;
      });
    };
    const watch = new ResizeObserver(fit);
    watch.observe(grid);
    fit();
    return () => watch.disconnect();
  }, [narrow, econCount]);
  const panels = [
    <div key="markets"><Panel title="Markets"><Markets items={data?.markets ?? []} /></Panel></div>,
    <div key="brief"><Brief /></div>,
    <div key="signals"><Signals /></div>,
    <div key="alerts"><Alerts /></div>,
    <div key="live"><Live channels={data?.live_channels ?? []} fallback={data?.live_default ?? null} /></div>,
    <div key="sectors"><Panel title="Sectors"><Sectors items={data?.sectors ?? []} /></Panel></div>,
    <div key="stocks"><Stocks trending={data?.trending ?? []} watchlist={data?.watchlist ?? []} /></div>,
    <div key="stories"><Stories stories={data?.stories ?? []} topics={data?.topics ?? []} query={query} /></div>,
    <div key="economy"><Panel title="Economy"><Economy items={data?.macro ?? []} stocks={data?.economy_stocks ?? []} /></Panel></div>,
    <div key="insiders"><Insiders items={data?.insiders ?? []} status={data?.status ?? {}} /></div>,
    <div key="calendar"><Panel title="Calendar"><Calendar events={data?.calendar ?? []} /></Panel></div>,
    <div key="world"><Suspense fallback={<Panel title="World events"><p className="voice">Drawing the <b>map.</b></p></Panel>}><WorldMap /></Suspense></div>,
    <div key="mood"><Mood data={intel} /></div>,
    <div key="rates"><Rates data={intel} /></div>,
    <div key="events"><Events data={intel} /></div>,
    <div key="worldmoney"><WorldMoney data={intel} /></div>,
    <div key="crypto"><CryptoPanel data={intel} /></div>,
    <div key="positioning"><Positioning data={intel} /></div>,
    <div key="supply"><Supply data={intel} /></div>,
  ];
  const paletteActions = useMemo(() => [
    { label: "Open data health", run: () => setHealth(true) },
    { label: "Reset the layout", run: () => { localStorage.removeItem(LAYOUT_KEY); setLayouts(DEFAULTS); } },
    { label: "Add a monitor", run: () => document.querySelector('.panel[aria-label="Alerts"]')?.scrollIntoView({ behavior: "smooth", block: "start" }) },
  ], []);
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
        <button className="ghost kbd" onClick={() => setPalette(true)} title="Go to a panel, a ticker, a story or an action">{/Mac|iPhone|iPad/.test(navigator.platform) ? "⌘K" : "Ctrl K"}</button>
        <div className="status">
          {error ? <span className="down">Server unreachable</span>
            : failing.length || broken.length ? <>
              {failing.length > 0 && <span className="warn" title={failing.map((k) => `${k}: ${data?.status[k].error ?? ""}`).join("\n")}>⚠ {failing.join(", ")} failing</span>}
              {broken.length > 0 && <button className="ghost warn" onClick={() => setHealth(true)} title={broken.map((p) => `${p.label}: ${p.detail}`).join("\n")}>⚠ {broken.length === 1 ? broken[0].label : `${broken.length} panels`} empty or broken</button>}
            </>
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
        <Grid className="grid" layouts={layouts} breakpoints={BREAKPOINTS} cols={COLS} rowHeight={ROW_HEIGHT} margin={[ROW_GAP, ROW_GAP]}
          draggableHandle=".drag-handle" onLayoutChange={onLayout} compactType="vertical">
          {panels}
        </Grid>
      )}
      {detail && <Detail target={detail} overview={data} onClose={close} />}
      {health && <Health onClose={() => setHealth(false)} />}
      {palette && <Palette overview={data} open={setDetail} actions={paletteActions} onClose={() => setPalette(false)} />}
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
