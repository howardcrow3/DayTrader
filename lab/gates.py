"""PASS or KILL. Default KILL: every gate must hold."""
from __future__ import annotations

import tomllib
from pathlib import Path

GATES_FILE = Path(__file__).resolve().parent / "gates.toml"


def load(path: Path = GATES_FILE) -> dict:
    with open(path, "rb") as f:
        return tomllib.load(f)["gates"]


def judge(result: dict, deflated: float, g: dict | None = None) -> dict:
    g = g or load()
    o = result["oos"]
    checks = [
        ("look-ahead test", result["lookahead"]["ok"], "weights changed when future data was removed"),
        ("history before 2020", result["data"]["start"] <= g["data_must_start_by"],
         f"data starts {result['data']['start']}"),
        ("deflated Sharpe", deflated >= g["deflated_sharpe_min"], f"{deflated:.3f} < {g['deflated_sharpe_min']}"),
        ("out-of-sample Sharpe", o["sharpe"] >= g["oos_sharpe_min"], f"{o['sharpe']:.2f} < {g['oos_sharpe_min']}"),
        ("out-of-sample t-stat", o["t_stat"] >= g["oos_t_stat_min"], f"{o['t_stat']:.2f} < {g['oos_t_stat_min']}"),
        ("max drawdown", o["max_drawdown"] <= g["max_drawdown_max"],
         f"{o['max_drawdown']:.1%} > {g['max_drawdown_max']:.0%}"),
        ("trades", o["trades"] >= g["min_trades"], f"{o['trades']} < {g['min_trades']}"),
        ("out-of-sample days", o["days"] >= g["min_oos_days"], f"{o['days']} < {g['min_oos_days']}"),
    ]
    failed = [{"gate": name, "why": why} for name, ok, why in checks if not ok]
    return {"verdict": "PASS" if not failed else "KILL", "failed": failed}
