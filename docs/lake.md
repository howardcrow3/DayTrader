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
| `python -m lake status` | by hand | Rows archived, months present, last run |

Read the archive as of a date with `lake.news.load(store, known_by=..., licences={"open", "attribution"})`.
Parts are small (one per hour); compaction into monthly files is a later job.
