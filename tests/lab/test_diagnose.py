import numpy as np
import pandas as pd
import pytest

from lab import data, diagnose, ledger, runner
from lab.settings import load as load_settings
from lab.sources import alpaca_bars
from lab.store import Store
from lake import prices as lake_prices
from lake.sources.alpaca_actions import COLUMNS as ACTION_COLUMNS

STRATEGY = '''
import pandas as pd
NAME, CARD, HYPOTHESIS = "hold_all", "H-9001", "x"
PARAMS = {"k": [1, 2]}
COSTS = {"fee_bps": 1, "slippage_bps": 2}
def universe(events):
    return [f"S{i:02d}" for i in range(10)]
def weights(ctx, k):
    return ctx.close.notna().astype(float) / (10.0 * k)
'''


def _bars(store, close, root):
    long = close.stack().rename("close").reset_index()
    long.columns = ["date", "symbol", "close"]
    long["date"] = long["date"].dt.strftime("%Y-%m-%d")
    for c in ("open", "high", "low"):
        long[c] = long["close"]
    long["volume"] = 1e6
    for year, part in long.groupby(long["date"].str[:4]):
        data.write_part(store, int(year), "p0000", part[alpaca_bars.COLUMNS], root)


def _actions(rows):
    return pd.DataFrame([{c: r.get(c) for c in ACTION_COLUMNS} for r in rows], columns=ACTION_COLUMNS)


@pytest.fixture
def world(tmp_path):
    """Ten stocks. S03 has a 1-for-10 reverse split on `split`, but the lab's prices were
    re-adjusted for it only from `seam`, two weeks earlier. S05 really does jump 60%."""
    rng = np.random.default_rng(4)
    idx = pd.bdate_range("2016-01-04", periods=2600)
    traded = pd.DataFrame(50 * np.cumprod(1 + rng.normal(0.0002, 0.01, (len(idx), 10)), axis=0),
                          index=idx, columns=[f"S{i:02d}" for i in range(10)])
    seam, split, jump = idx[2560], idx[2570], idx[2500]
    traded.loc[jump:, "S05"] *= 1.6
    adjusted = traded.copy()
    adjusted.loc[seam:, "S03"] *= 10          # traded prices x10 up to the split, and the old ones left alone
    traded.loc[split:, "S03"] *= 10
    store, lake = Store(tmp_path / "lab"), Store(tmp_path / "lake")
    _bars(store, adjusted, data.ROOT)
    _bars(lake, traded, lake_prices.RAW_ROOT)
    lake.put_frame(f"{lake_prices.ACTIONS}/recent.parquet", _actions([
        {"type": "reverse_split", "symbol": "S03", "old_rate": 10.0, "new_rate": 1.0,
         "ex_date": str(split.date()), "known_at": str(split.date())}]))
    folder = tmp_path / "strategies"
    folder.mkdir()
    (folder / "H-9001_hold_all.py").write_text(STRATEGY)
    settings = load_settings()
    runner.run_new(store, settings, folder)
    return store, lake, settings, folder, seam, jump


def test_finds_the_split_seam_and_corrects_the_score(world):
    store, lake, settings, folder, seam, jump = world
    before = ledger.load(store)
    d = diagnose.diagnose(store, lake, settings, "H-9001", folder)
    assert ledger.load(store) == before  # the record is untouched
    assert d["reproduced"]
    assert d["replayed"]["sharpe"] == before[0]["result"]["oos"]["sharpe"]
    assert d["replayed"]["trades"] == before[0]["result"]["oos"]["trades"]
    assert d["replayed"]["deflated_sharpe"] == before[0]["deflated_sharpe"]
    assert d["extreme_days"][0]["date"] == str(seam.date()) and d["extreme_days"][0]["top"][0] == "S03"
    wrong = [m for m in d["moves"] if m["status"] == "wrong"]
    assert [(m["symbol"], m["date"]) for m in wrong] == [("S03", str(seam.date()))]
    assert "applied only to prices from this day on" in wrong[0]["why"]
    assert abs(wrong[0]["true_ret"]) < 0.06
    real = next(m for m in d["moves"] if m["symbol"] == "S05" and m["date"] == str(jump.date()))
    assert real["status"] == "agrees"
    fixed = d["scores"]["wrong prices corrected"]
    assert fixed["annual_return"] < d["replayed"]["annual_return"]
    assert "S03" in diagnose.text(d)


def test_without_the_lake_big_moves_are_unchecked_not_wrong(world):
    store, _, settings, folder, *_ = world
    d = diagnose.diagnose(store, None, settings, "H-9001", folder)
    assert d["moves_checked"]["wrong"] == 0 and d["moves_checked"]["unchecked"] > 0
    assert d["scores"]["wrong prices corrected"]["sharpe"] == d["replayed"]["sharpe"]


def test_an_edited_strategy_is_refused(world):
    store, lake, settings, folder, *_ = world
    f = folder / "H-9001_hold_all.py"
    f.write_text(f.read_text() + "\n# edited\n")
    with pytest.raises(SystemExit, match="changed since"):
        diagnose.diagnose(store, lake, settings, "H-9001", folder)


D0, D1 = pd.Timestamp("2024-03-04"), pd.Timestamp("2024-03-05")


@pytest.mark.parametrize("ratio, traded, action, status", [
    (10.0, (1.0, 10.0), {"type": "reverse_split", "old_rate": 10.0, "new_rate": 1.0}, "wrong"),   # not applied
    (1.02, (1.0, 10.2), {"type": "reverse_split", "old_rate": 10.0, "new_rate": 1.0}, "agrees"),  # applied
    (1.0, (100.0, 25.0), {"type": "forward_split", "old_rate": 1.0, "new_rate": 4.0}, "agrees"),
    (2.0, (5.0, 10.0), None, "agrees"),                                                           # a real double
    (3.0, (5.0, 5.1), None, "wrong"),
    (3.0, (5.0, 5.1), {"type": "spin_off"}, "unclear"),
])
def test_check_move(ratio, traded, action, status):
    acts = _actions([{"symbol": "X", "ex_date": "2024-03-05", **action}] if action else [])
    out = diagnose.check_move(D1, D0, ratio, pd.Series(traded, index=[D0, D1]), acts, [])
    assert out["status"] == status


def test_moves_across_missing_prices_are_reported():
    idx = pd.bdate_range("2024-01-01", periods=5)
    close = pd.DataFrame({"A": [10, 10, np.nan, 4, 4], "B": [1.0] * 5}, index=idx)
    held = pd.DataFrame({"A": [0.5] * 5, "B": [0.5] * 5}, index=idx)
    out = diagnose.skipped_moves(held, close)
    assert out["count"] == 1 and out["total_contribution"] == pytest.approx(-0.3)
