"""H-0003: hold Treasury ETFs for the last trading days of each month.

Evidence: Hartley & Schwarz (2019) found positive Treasury returns over the last
3 trading days of the month (1990-2018), attributed to index-benchmarked
investors buying at the month-end index rebalance. Here: IEI, IEF and TLT at 1/3
each for those days, cash otherwise.

Month ends are located with the NYSE holiday rules below, never with the dates
in the price data: the last date in the data is not the last of its month.
"""
import pandas as pd
from pandas.tseries.holiday import (
    AbstractHolidayCalendar, GoodFriday, Holiday, USLaborDay, USMartinLutherKingJr, USMemorialDay,
    USPresidentsDay, USThanksgivingDay, nearest_workday, sunday_to_monday,
)
from pandas.tseries.offsets import CustomBusinessDay

NAME = "treasury_month_end"
CARD = "H-0003"
HYPOTHESIS = ("Treasury ETFs earn positive returns over the last 3 trading days of each month because "
              "index-benchmarked investors buy at the month-end index rebalance.")
PARAMS = {"hold_days": [3]}
COSTS = {"fee_bps": 1, "slippage_bps": 2}  # large, liquid ETFs
EVENTS: list[str] = []
ETFS = ["IEI", "IEF", "TLT"]
# The engine's one-day lag: row d first earns the return of the 2nd session after d.
FIRST_EARNING_SESSION = 2


class NYSEHolidays(AbstractHolidayCalendar):
    """Scheduled full-day closures, 2016 onward. Columbus Day and Veterans Day are sessions.

    Unscheduled closures (2018-12-05, 2025-01-09) are left out on purpose: they
    were not known in advance. Early closes count as sessions.
    """
    rules = [
        # A Saturday New Year's Day is not observed on the Friday before.
        Holiday("New Year's Day", month=1, day=1, observance=sunday_to_monday),
        USMartinLutherKingJr,
        USPresidentsDay,
        GoodFriday,
        USMemorialDay,
        Holiday("Juneteenth", month=6, day=19, start_date="2022-01-01", observance=nearest_workday),
        Holiday("Independence Day", month=7, day=4, observance=nearest_workday),
        USLaborDay,
        USThanksgivingDay,
        Holiday("Christmas Day", month=12, day=25, observance=nearest_workday),
    ]


def nyse_sessions(start: pd.Timestamp, end: pd.Timestamp) -> pd.DatetimeIndex:
    # whole years with a year's margin, so observed dates near the edges are never missed
    holidays = NYSEHolidays().holidays(f"{start.year - 1}-01-01", f"{end.year + 1}-12-31")
    return pd.date_range(start, end, freq=CustomBusinessDay(holidays=list(holidays)))


def sessions_left(dates: pd.DatetimeIndex) -> pd.Series:
    """Scheduled NYSE sessions after each date within its calendar month."""
    days = dates.normalize()
    month_end = days + pd.offsets.MonthEnd(0)
    sessions = nyse_sessions(days[0], month_end[-1])
    left = sessions.searchsorted(month_end, side="right") - sessions.searchsorted(days, side="right")
    return pd.Series(left, index=dates)


def universe(events: dict) -> list[str] | None:
    return ETFS


def weights(ctx, hold_days: int) -> pd.DataFrame:
    left = sessions_left(ctx.close.index)
    # hold_days=3 gives 2, 3 or 4 sessions left
    on = left.between(FIRST_EARNING_SESSION, FIRST_EARNING_SESSION + hold_days - 1)
    # every date gets a row, zeros included: the engine forward-fills missing rows
    w = on.astype(float) / len(ETFS)
    return pd.DataFrame({s: w for s in ETFS}, index=ctx.close.index)
