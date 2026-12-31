# Blackumber

A self-running dashboard for economic and financial news and data: intraday
markets, sectors, stocks in the news, FRED economy indicators, an economic
calendar, live TV news, and story summaries grouped across many feeds.

**Status:** first working version of layout A ("Trading desk"). Panels can be
dragged by their title and resized; the arrangement is saved in the browser.
Phones get a single stacked column. Click any tile, row, story or indicator for
a detail view.

Also here: `lab/`, a research lab where Claude proposes strategies and plain
code backtests them (no trading). See [lab/README.md](lab/README.md).

## Run it

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # optional keys
python -m dashboard         # http://127.0.0.1:8050
```

Most of it works without keys: Yahoo (quotes) and RSS (news). FRED (economy) needs a
free `FRED_API_KEY` since FRED stopped serving its keyless CSV to scripts (Dec 2026).
Edit `config.toml` for symbols, feeds, live channels and refresh rates.

The built page is committed in `dashboard/static`, so Node is only needed to
change the page:

```bash
cd web && npm install
npm run dev      # http://localhost:5173, proxies /api to the Python server
npm run build    # rebuilds dashboard/static
```

### Story summaries

Headlines from all feeds are grouped into stories locally (TF-IDF similarity
plus shared tickers and names), so ten articles about one event become one card
with links to every source. Each multi-source story gets a short summary from
Claude. Give it a credential with `ant auth login` on your machine, or set
`ANTHROPIC_API_KEY` in `.env`. Without one, stories still group and link; they
just use the lead headline instead of a summary.

`[stories] model` defaults to `claude-opus-5-5`. `claude-haiku-5-5` costs about
1/40th as much and is usually good enough for headline summaries.
`max_summaries_per_run` caps spend per news refresh, and a story is only
summarized again when new articles join it.

### Smart money: insiders, Congress and whales

- **Company insiders (SEC Form 4).** The server reads EDGAR's latest-filings feed
  every 5 minutes on weekdays and keeps only open-market purchases (code P) of
  $250K or more. Stock grants, option exercises, sales, gifts and trades under a
  Rule 10b5-1 plan are dropped. Set `SEC_USER_AGENT` in `.env` to your name and
  email: the SEC requires it and blocks anonymous clients.
- **Congress (House and Senate PTRs).** Read every 2 hours from Financial
  Modeling Prep, which turns the official House Clerk PDFs and Senate eFD pages
  into rows with the filing link. Needs `FMP_API_KEY`; about 24 calls a day.
  Members have up to 45 days to report, so these are disclosures, not live trades.
  Only trades reported above $50K are shown (`congress_min_amount`).
- **Score (0-100).** Size, who bought (CEO/CFO beats a director), several
  insiders or members buying the same stock, a member whose committee oversees
  the company's sector, insiders and Congress buying the same name, and whether
  it's in today's news. Each item shows its score breakdown and links to the
  official filing. Items under `min_score` are hidden; at `trending_score` the
  ticker joins "In the news". Weights and the committee-to-sector map are in
  `config.toml`.

- **Polymarket whales.** Every 2 minutes the server checks the recent buys of
  the 50 most profitable Polymarket wallets this month (public Data API, no key)
  and raises an alert when 3 or more buy the same outcome within 15 minutes.
  Settings are under `[whales]` in `config.toml`.

### Live TV

Bloomberg TV is the default. The other channels are free YouTube live streams.
The server checks each channel's `/live` page for the current video and whether
the owner allows embedding; if not, the panel shows a link instead. CNN has no
free embeddable stream, so it isn't listed.

## Market intelligence panels

Six panels sit under the main desk: Market mood (our own fear and greed score from eight
inputs, and a seven-check regime radar), Rates & stress (Treasury yield curve, stress
gauges, central bank rates), Events (Polymarket's busiest questions, SEC 8-K filings by
item, earnings calendar), Commodities & currencies (with a running US debt estimate),
Crypto (coins, stablecoin pegs, spot Bitcoin funds) and Positioning (CFTC futures
positioning).

Each dataset is a job in `dashboard/intel.py` with its own cadence. Jobs run one at a
time and record when they last worked. The **Data
health** button in the header shows every job as fresh, stale, failing or waiting for a
key, with a "Run now" button, plus the server's memory, swap and disk, and a once-a-day
check of which data hosts answer from this machine (including hosts planned for later).

Feeds recover by themselves (`dashboard/heal.py`): a failed one is retried after 2, 5 and 15 minutes, then hourly,
a run stuck for 30 minutes is stopped, and a loop that crashes is started again. A gauge still down after about
two hours goes to the watchdog, which alerts on the site and by email, and says when it is back. What retrying cannot fix, a daily
Claude check reads from `/api/feeds` (token only), repairs, merges and has put live: see `docs/feed-repair.md`.

Sources, all free: FRED, US Treasury fiscal data, ECB reference rates, CFTC public
reporting, CoinGecko, mempool.space, alternative.me, Polymarket, Kalshi, SEC EDGAR
(`SEC_USER_AGENT`), Finnhub (`FINNHUB_API_KEY`, earnings only) and Tiingo for the funds
behind gold, silver, copper and the Bitcoin funds (about a dozen extra symbols against
the monthly Tiingo allowance). Override the lists under `[intel]` in `config.toml`:
`coins`, `stablecoins`, `central_banks`, `commodities`, `btc_etfs`.

Tests run every job against a stand-in internet (`tests/fakes.py`), so `pytest` needs no
network.

## World events map

One panel maps the last week of earthquakes (USGS, magnitude 4.5 and up), wildfires, storms
and volcanoes (NASA EONET), orange and red disaster alerts (GDACS) and severe US weather
warnings (National Weather Service). None needs a key. The `world` job in
`dashboard/intel.py` reads all four every 15 minutes and keeps whatever answered. The base
map is drawn from country outlines bundled with the page (Natural Earth, public domain, via
the `world-atlas` package), so no map tile service is involved.

The map also shades countries named in the last 24 hours of stored headlines, and lists them
with how the count compares to their usual day. This is a plain word match in
`dashboard/geo.py` (country, its people, its capital), with no outside service. The United
States is left out because most market headlines are about it.

## API

| Endpoint | What |
| --- | --- |
| `GET /api/overview` | markets, sectors, watchlist, stocks in the news, stories, economy, calendar, source status |
| `GET /api/news?topic=&source=&symbol=` | stored headlines |
| `GET /api/chart/{symbol}?range=1d\|5d\|1mo\|6mo\|1y\|5y\|max` | price history for the detail view |
| `GET /api/story/{id}` | one story with all its source articles |
| `GET /api/insiders?symbol=&kind=insider\|congress` | scored insider purchases and congressional trades |
| `GET /api/insider/{id}` | one filing with its score breakdown and other activity in the same stock |
| `GET /api/macro/{fred_id}` | full history of one indicator |
| `GET /api/live/{channel}` | current live video for a configured channel |
| `POST /api/refresh` | run every job once now |
| `GET /api/intel` | every market-intelligence gauge, with the age and state of each |
| `GET /api/world?hours=72` | map events from the last N hours, with layer names and per-source errors |
| `GET /api/health` | job freshness, host reachability, server memory, swap and disk |
| `POST /api/intel/refresh/{job}` | run one gauge job now |
| `POST /api/v1/company-news` | grouped news about one company, for other apps with their own token (`docs/company-news.md`) |

## Data notes

- Yahoo Finance endpoints are unofficial: no key, no published limits, and
  heavy use gets temporary blocks. Alpaca's free plan is an official backup for
  stocks and ETFs (`watchlist_provider = "alpaca"` plus keys in `.env`).
- The repo is public: keys belong in `.env`, which is git-ignored.
- `docs/sources_catalog.toml` lists free news and data sources (URL, coverage,
  key, limits, format, whether it answers from AWS, and whether it is worth
  adding). `docs/news-sources.md` is generated from it with
  `python -m scripts.catalog_markdown`. On the server,
  `python -m scripts.probe_sources --update` fetches every keyless source and
  records which ones answer.
