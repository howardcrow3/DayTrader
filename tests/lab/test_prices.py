import datetime as dt

import numpy as np
import pandas as pd

from lab import data
from lab.sources import alpaca_bars
from lab.store import Store


def _long(close: pd.DataFrame) -> pd.DataFrame:
    df = close.stack().rename("close").reset_index()
    df.columns = ["date", "symbol", "close"]
    df["date"] = df["date"].dt.strftime("%Y-%m-%d")
    return df.assign(open=df["close"], high=df["close"], low=df["close"], volume=1e6)[alpaca_bars.COLUMNS]


class Vendor:
    """Serves adjusted bars as Alpaca does: a split rewrites every earlier price from its ex-date on."""
    def __init__(self, traded: pd.DataFrame, splits: dict[str, tuple[str, float]]):
        self.traded, self.splits, self.today, self.asked = traded, splits, None, []

    def bars(self, symbols, start, end, adjustment="all"):
        self.asked.append((tuple(symbols), start))
        c = self.traded.loc[start:end, [s for s in symbols if s in self.traded]].copy()
        for s, (ex, f) in self.splits.items():
            if s in c and pd.Timestamp(ex) < pd.Timestamp(self.today):
                c.loc[c.index < ex, s] *= f
        return _long(c)

    def assets(self, status):
        syms = list(self.traded.columns) if status == "active" else []
        return pd.DataFrame({"symbol": syms, "name": "", "exchange": "NYSE", "status": status, "tradable": True})


def _night(store, vendor, day):
    vendor.today = day
    data.update_recent(store, vendor, today=day)
    return data.refresh_history(store, vendor, "2024-01-01", today=day)


def test_a_split_after_the_backfill_refreshes_the_whole_history(tmp_path):
    idx = pd.bdate_range("2024-01-01", "2026-12-31")
    rng = np.random.default_rng(0)
    smooth = pd.DataFrame(20 * np.cumprod(1 + rng.normal(0, 0.005, (len(idx), 3)), axis=0), index=idx, columns=["A", "B", "C"])
    traded = smooth.copy()
    traded.loc["2026-12-16":, "B"] *= 5     # 1-for-5 reverse split: under the jump screen, so only a refresh fixes it
    vendor = Vendor(traded, {"B": ("2026-12-16", 5.0)})
    store = Store(tmp_path / "s")
    vendor.today = dt.date(2026, 12, 12)
    data.backfill(store, vendor, "2024-01-01", today=vendor.today)

    refreshed = {d: _night(store, vendor, dt.date(2026, 12, d)) for d in (15, 16, 17, 18)}
    assert refreshed == {15: [], 16: [], 17: ["B"], 18: []}   # once, on the first night it can be seen
    close = data.load_panel(store, ["A", "B", "C"], "2024-01-01", "2026-12-17")["close"]
    assert close.pct_change().abs().max().max() < 0.05
    assert close["B"].iloc[0] == np.float32(traded["B"].iloc[0] * 5)


def test_an_old_seam_is_found_later_and_a_cut_off_refresh_is_resumed(tmp_path):
    idx = pd.bdate_range("2024-01-01", "2026-12-31")
    traded = pd.DataFrame(20.0, index=idx, columns=["A", "B"])
    traded.loc["2026-12-16":, "B"] = 5.0
    vendor = Vendor(traded, {"B": ("2026-12-16", 0.25)})
    store = Store(tmp_path / "s")
    vendor.today = dt.date(2026, 12, 12)
    data.backfill(store, vendor, "2024-01-01", today=vendor.today)
    for d in range(14, 32):  # weeks of updates without refreshes, as the lab ran until now
        vendor.today = dt.date(2026, 12, d)
        data.update_recent(store, vendor, today=vendor.today)
    assert data.restated_symbols(store, [2025, 2026]) == ["B"]

    write, calls = data.write_part, []

    def dies_on_second_year(store_, year, *a, **k):
        calls.append(year)
        if len(calls) == 2:
            raise ConnectionError("cut off")
        write(store_, year, *a, **k)
    data.write_part = dies_on_second_year
    try:
        data.refresh_history(store, vendor, "2024-01-01", today=vendor.today)
    except ConnectionError:
        pass
    finally:
        data.write_part = write
    assert data.refresh_history(store, vendor, "2024-01-01", today=vendor.today) == ["B"]
    assert data.refresh_history(store, vendor, "2024-01-01", today=vendor.today) == []
    close = data.load_panel(store, ["B"], "2024-01-01", "2026-12-30")["close"]["B"]
    assert (close == 5.0).all()


def test_two_batches_on_one_day_do_not_overwrite_each_other(tmp_path):
    idx = pd.bdate_range("2026-01-01", "2026-12-31")
    traded = pd.DataFrame(20.0, index=idx, columns=["A", "B", "C"])
    traded.loc["2026-12-16":] = 5.0
    vendor = Vendor(traded, {s: ("2026-12-16", 0.25) for s in "ABC"})
    store = Store(tmp_path / "s")
    vendor.today = dt.date(2026, 12, 12)
    data.backfill(store, vendor, "2026-01-01", today=vendor.today)
    vendor.today = dt.date(2026, 12, 17)
    data.update_recent(store, vendor, today=vendor.today)
    assert data.refresh_history(store, vendor, "2026-01-01", today=vendor.today, chunk=2) == ["A", "B", "C"]
    assert (data.load_panel(store, list("ABC"), "2026-01-01", "2026-12-16")["close"] == 5.0).all().all()


def _panel(series):
    return np.array(series, dtype=np.float32)[:, None]


def test_the_false_fall_and_rebound_is_left_out():
    # IGSC in March and April 2018: -99.9%, +5,733%, then +3,471%, with real prices on both sides
    c = _panel([3.0] * 30 + [0.0015, 0.0015] + [0.0875] * 6 + [3.12] * 40)
    bad = data.untrusted_prices(c)[:, 0]
    assert list(np.nonzero(bad)[0]) == list(range(30, 38 + 21))


def test_real_crashes_and_large_real_moves_stay():
    crash = [100.0] * 30 + [40.0, 0.4, 0.3, 0.2, 0.2]      # a failed bank: never comes back
    spike = [5.0] * 10 + [20.0] + [6.0] * 24               # +300% in a day happens
    assert not data.untrusted_prices(np.column_stack([crash, spike]).astype(np.float32)).any()


def test_load_panel_blanks_close_and_open_together(tmp_path):
    idx = pd.bdate_range("2024-01-01", periods=80)
    close = pd.DataFrame({"A": 10.0, "X": [3.0] * 30 + [0.0015] * 2 + [3.0] * 48}, index=idx)
    store = Store(tmp_path / "s")
    data.write_part(store, 2024, "p0000", _long(close))
    p = data.load_panel(store, None, "2024-01-01", "2024-12-31", fields=("open", "close"))
    for f in ("close", "open"):
        assert p[f]["X"].isna().sum() == 2 + 21 and p[f]["A"].notna().all()
    assert p["close"]["X"].pct_change(fill_method=None).abs().max() == 0
