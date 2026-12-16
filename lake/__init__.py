"""The data lake: market, filing, macro and news data kept point-in-time for model training.

Three layers under the `lake/` prefix of the lab's S3 bucket (see docs/lake.md):
  raw/       bytes exactly as downloaded
  norm/      typed Parquet tables; every row has event_time and known_at
  datasets/  versioned training sets built from as-of views of norm/
"""
