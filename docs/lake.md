# Data lake

Market, filing, macro and news data kept point-in-time, for training and evaluating models. The full plan
(sources, licences, schema, phases) is in the project's planning doc; this page covers what is built.

## Layout

Everything lives under the `lake/` prefix of the lab's S3 bucket (`LAB_S3_BUCKET`), written through
`lab/store.py`, with a local copy under `data/lake/` unless `LAB_KEEP_LOCAL=0`.

```
lake/raw/<source>/<dataset>/fetched=YYYY-MM-DD/   bytes as downloaded, never edited
lake/norm/<table>/year=YYYY/month=MM/part-*.parquet  typed tables, append-only
lake/datasets/<name>/<version>/                   training sets + dataset card
lake/_state/<job>.json                            each job's watermark
```

Every normalized row has `event_time` (when it happened) and `known_at` (when the public could know it).
A training example dated T may use only rows with `known_at <= T`.

## Licence classes

Each source in `docs/sources_catalog.toml` has a `licence`; the news archive copies it onto every row.

| Class | Meaning |
| --- | --- |
| open | Reuse freely (US government works) |
| attribution | Reuse with credit |
| personal | Private research only; never in a dataset for a released model |
| display | Shown on the dashboard, never stored (FRED) |

## Jobs

| Command | Schedule | What it does |
| --- | --- | --- |
| `python -m lake news-archive` | hourly (`lake-news.timer`) | Copies headlines the dashboard stored since the last run to `norm/news_items/`. Reads the dashboard database read-only. `known_at` is the later of `published` and the dashboard's `first_seen`. |
| `python -m lake nightly` | Tue-Sat 11:30 UTC (`lake-nightly.timer`, shares the lab's lock) | Backfills if missing, then the jobs below, the master and both checks; results in `_state/checks.json` |
| `bars-backfill`, `bars-update` | in nightly | Unadjusted daily bars (Alpaca `adjustment=raw`) since 2016 for every listed symbol, active and delisted: `norm/bars_daily_raw/<year>/` |
| `actions-backfill`, `actions-update` | in nightly | Splits, dividends, ticker changes and mergers from Alpaca by month: `norm/corporate_actions/` (raw pages in `raw/alpaca/corporate_actions/`) |
| `tickers` | in nightly | (CIK, symbol, first and last seen) from SEC Form 3/4/5 data sets since 2012, plus today's SEC ticker list: `norm/ticker_obs/` |
| `master` | in nightly | The security master: `norm/security_master/master.parquet`, dated copies in `history/` |
| `check-delisted` | in nightly | How SIVB, BBBY, FRC, SBNY and TWTR resolve, with their bars across ticker changes |
| `check-pit` | in nightly | Rebuilds adjusted prices from data cut at 6 dates and requires identical results |
| `python -m lake status` | by hand | What the lake holds |

## Security master

`lake/master.py` gives every security a permanent id: `C<CIK>` for a company's main listing (kept across
ticker changes such as FB to META), `C<CIK>-<SYMBOL>` for a second share class (GOOG beside GOOGL), and
`S-<SYMBOL>` where no CIK is known (ETFs, and banks that file with the FDIC, such as First Republic). Each
row says which symbol meant which id from `valid_from` to `valid_to`, so a reused ticker points to the right
company on each date. Join on `security_id`, never on a bare symbol. The master is today's knowledge of the
past: use it to identify securities, never as a feature.

## Prices as of a date

Bars are stored as traded. `lake.prices.adjusted_as_of(bars, actions, "2019-06-28")` adjusts for splits,
stock dividends and cash dividends whose ex-date is on or before that date, and nothing later. Spin-offs
are not adjusted yet. `lake.prices.history(store, master, security_id)` joins a security's bars across its
ticker changes and adds the lab's fill bars for delisted names Alpaca lacks.

Read the archive as of a date with `lake.news.load(store, known_by=..., licences={"open", "attribution"})`.
Parts are small (one per hour); compaction into monthly files is a later job.
