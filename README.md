# Daytrader dashboard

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

Everything works without keys: Yahoo (quotes), FRED (economy), RSS (news).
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

## Data notes

- Yahoo Finance endpoints are unofficial: no key, no published limits, and
  heavy use gets temporary blocks. Alpaca's free plan is an official backup for
  stocks and ETFs (`watchlist_provider = "alpaca"` plus keys in `.env`).
- The repo is public: keys belong in `.env`, which is git-ignored.
