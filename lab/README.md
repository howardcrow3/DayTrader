# Research lab

Claude proposes strategy ideas and writes them as code; plain Python on the
server tests them with no LLM involved. Nothing here places orders.

```
weekly Claude run (WEEKLY.md)                 server, Tue-Sat 10:15 UTC (deploy/)
  scout subagent  -> lab/cards/H-xxxx.json      pull lab/proposals
  quant subagent  -> lab/strategies/H-xxxx_*.py  update prices + insider events
  push to lab/proposals, email Howard            backtest files not yet in the ledger
                                                 ledger + summary -> S3
```

## How a strategy is judged

`lab/engine.py` runs each file the same way:

- **Timing:** weights decided at the close of day d trade at the close of d+1.
- **Costs:** every unit of turnover pays the file's fee + slippage (2 bps minimum).
- **At most 3 parameters**, their candidate values fixed in the file (27 combinations at most).
- **Look-ahead test:** the strategy is rerun on history cut at 6 dates; any
  weight that changes means it peeked at the future, and it is killed.
- **Walk-forward:** 4 folds; each picks its parameters on the first 70% and is
  judged on the unseen 30%. Only those slices count.
- **Gates** (`gates.toml`, default KILL): deflated Sharpe >= 0.95 given every
  trial in the ledger, out-of-sample Sharpe >= 0.7, t-stat >= 2, drawdown <= 25%,
  100+ trades, 500+ out-of-sample days, history from before 2020.
- **Ledger:** each file is tested once, by its hash. Editing a file makes it a
  new trial, and all trials raise the bar for every later idea.

Claude Code is denied edits to `gates.toml`, `gates.py`, `stats.py` and
`ledger.py` (`.claude/settings.json`). Only Howard changes those.

## Data (all free)

| What | Source | Store key |
| --- | --- | --- |
| Daily bars since 2016, split/dividend adjusted, listed exchanges only | Alpaca Basic plan | `bars/alpaca/<year>/p<nnnn>.parquet` |
| Bars for delisted names Alpaca lacks (unadjusted) | DoltHub post-no-preference/stocks | `bars/dolthub/fill.parquet` |
| Insider open-market buys since 2016 | SEC Form 3/4/5 quarterly data sets | `events/insider_buys/<y>q<q>.parquet` |
| Ledger and summary | the backtester | `ledger/ledger.json`, `ledger/summary.md` |

Two guards on prices:

- **Splits:** when a stock's adjusted prices are restated (a split, or a dividend above 2%), its
  whole history is downloaded again that night, so old and new prices are on the same scale.
- **Impossible jumps:** a close 10 or more times the previous day's is taken as a wrong price. That
  stock's prices are left out from the false fall before it (if any) to 20 trading days after it, so
  nothing is held or earned there. This also leaves out a real gain that large.

Everything is written to `data/lab/` and mirrored to `s3://$LAB_S3_BUCKET/lab/`.
`python -m lab check-delisted` shows whether SIVB, BBBY, FRC, SBNY and TWTR
have bars, and from which source.

## Commands

```
python -m lab backfill | update | refresh-history | insiders | fill-delisted | check-delisted
python -m lab test lab/strategies/H-0001_insider_buys.py   # evaluate, record nothing
python -m lab run        # test new files, record them
python -m lab diagnose H-0001  # what drove a recorded result; checks its prices, records nothing
python -m lab report     # ledger summary
python -m lab nightly    # all of the above, as the server runs it
python -m lab.selfcheck FILE   # well-formed and causal, on synthetic data
python -m lab.remote summary   # read the server's ledger summary from S3
```

## Setup

1. AWS CloudShell (Ohio): `bash lab/deploy/aws-setup.sh` creates the bucket,
   gives the server read/write access through its instance role, and prints a
   read-only key for the weekly Claude run.
2. Server: `sudo LAB_S3_BUCKET=<bucket> bash lab/deploy/install-lab.sh`. It
   copies the Alpaca keys and SEC_USER_AGENT from `/opt/daytrader/.env`. The
   first nightly run downloads about 10 years of history (roughly an hour).
3. Claude environment variables: LAB_READER_KEY_ID, LAB_READER_SECRET,
   LAB_S3_BUCKET, for the weekly scheduled task.
