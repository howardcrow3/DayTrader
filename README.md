# Daytrader dashboard

A self-running dashboard for economic and financial news and data: intraday
markets, sectors, stocks in the news, FRED economy indicators, an economic
calendar, live TV news, and story summaries grouped across many feeds.

**Status:** work in progress. The data server is drafted; the page is built
after a layout is picked from the mockups.

## Run it

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # optional keys
python -m dashboard         # http://127.0.0.1:8050
```

Everything works without keys: Yahoo (quotes), FRED (economy), RSS (news).
Edit `config.toml` for symbols, feeds, live channels and refresh rates.

## API (draft)

| Endpoint | What |
| --- | --- |
| `GET /api/overview` | markets, sectors, watchlist, trending stocks, economy, calendar, source status |
| `GET /api/news?topic=&source=&symbol=` | stored headlines |
| `GET /api/chart/{symbol}?range=1d\|5d\|1mo\|6mo\|1y\|5y\|max` | price history for the detail view |
| `GET /api/macro/{fred_id}` | full history of one indicator |
| `GET /api/live/{channel}` | current live video for a configured channel |
| `POST /api/refresh` | run every job once now |

## Data notes

- Yahoo Finance endpoints are unofficial: no key, no published limits, and
  heavy use gets temporary blocks. Alpaca's free plan is an official backup for
  stocks and ETFs (`watchlist_provider = "alpaca"` plus keys in `.env`).
- The repo is public: keys belong in `.env`, which is git-ignored.
