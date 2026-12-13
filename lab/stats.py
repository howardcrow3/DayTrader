"""Performance statistics, including the deflated Sharpe ratio.

Daily returns in, plain numbers out. Sharpe ratios are annualized for display;
the deflated Sharpe works in per-day units, as in Bailey & Lopez de Prado (2014).
"""
from __future__ import annotations

import math
from statistics import NormalDist

import numpy as np
import pandas as pd

DAYS = 252
EULER = 0.5772156649015329
_N = NormalDist()


def sharpe(r: pd.Series) -> float:
    r = r.dropna()
    sd = r.std(ddof=1)
    return float(r.mean() / sd * math.sqrt(DAYS)) if len(r) > 1 and sd > 0 else 0.0


def t_stat(r: pd.Series) -> float:
    r = r.dropna()
    sd = r.std(ddof=1)
    return float(r.mean() / sd * math.sqrt(len(r))) if len(r) > 1 and sd > 0 else 0.0


def max_drawdown(r: pd.Series) -> float:
    wealth = (1 + r.fillna(0)).cumprod()
    return float((1 - wealth / wealth.cummax()).max()) if len(wealth) else 0.0


def annual_return(r: pd.Series) -> float:
    r = r.dropna()
    if not len(r):
        return 0.0
    total = float((1 + r).prod())
    return total ** (DAYS / len(r)) - 1 if total > 0 else -1.0


def expected_max_sharpe(n_trials: int, var_sr: float) -> float:
    """Expected best per-day Sharpe among n_trials of pure noise (the SR0 benchmark)."""
    if n_trials <= 1 or var_sr <= 0:
        return 0.0
    a = _N.inv_cdf(1 - 1 / n_trials)
    b = _N.inv_cdf(1 - 1 / (n_trials * math.e))
    return math.sqrt(var_sr) * ((1 - EULER) * a + EULER * b)


def deflated_sharpe(r: pd.Series, n_trials: int, trial_sharpes: list[float] | None = None) -> float:
    """Probability that the true Sharpe beats the best of n_trials noise strategies.

    trial_sharpes: per-day Sharpe of every trial in the ledger; their variance
    sets the noise benchmark. With fewer than 5 the variance of a Sharpe estimate
    under no skill, 1/T, is used instead.
    """
    r = r.dropna()
    t = len(r)
    if t < 3 or r.std(ddof=1) == 0:
        return 0.0
    sr = float(r.mean() / r.std(ddof=1))
    if trial_sharpes and len(trial_sharpes) >= 5:
        var_sr = float(np.var(trial_sharpes, ddof=1))
    else:
        var_sr = 1.0 / t
    sr0 = expected_max_sharpe(n_trials, var_sr)
    skew = float(r.skew())
    kurt = float(r.kurt()) + 3.0  # pandas gives excess kurtosis
    denom = 1 - skew * sr + (kurt - 1) / 4 * sr ** 2
    if denom <= 0:
        return 0.0
    return float(_N.cdf((sr - sr0) * math.sqrt(t - 1) / math.sqrt(denom)))


def per_day_sharpe(r: pd.Series) -> float:
    r = r.dropna()
    sd = r.std(ddof=1)
    return float(r.mean() / sd) if len(r) > 1 and sd > 0 else 0.0


def summary(r: pd.Series) -> dict:
    return {"sharpe": round(sharpe(r), 3), "t_stat": round(t_stat(r), 3), "max_drawdown": round(max_drawdown(r), 4),
            "annual_return": round(annual_return(r), 4), "days": int(r.dropna().shape[0])}
