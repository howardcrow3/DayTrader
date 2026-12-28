"""Self-healing for the background jobs: when to try a failed one again, and keeping the loops themselves alive.

A failed feed is tried again after 2, 5 and 15 minutes, because most failures are a timeout or one bad
answer. After that it slows to once an hour: a site that is blocking this server only blocks harder when
asked every few minutes (seen live: AAII asked every 15 minutes for five days). What retrying cannot fix,
such as a page that changed, is the watchdog's to report.
"""
from __future__ import annotations

import asyncio
import logging
import re
from typing import Awaitable, Callable

log = logging.getLogger("dashboard.heal")

STEPS = (120, 300, 900, 900, 3600)   # wait after the 1st, 2nd, ... failure in a row; the last one repeats
RATE_LIMITED = re.compile(r"\b429\b|too many requests|rate.?limit", re.I)
RETRY_AFTER = re.compile(r"retry after (\d+)\s*s", re.I)


def wait(fails: int, every: float, error: str | None = None, floor: float = 0) -> float:
    """Seconds until the next try after `fails` failures in a row. Never longer than the job's own `every`.

    `floor` is the soonest a job may be retried, for sources that count calls. A source that says
    "too many requests" is given an hour, unless it says itself how long to wait: then that is the least."""
    step = STEPS[min(max(fails, 1), len(STEPS)) - 1]
    if error and RATE_LIMITED.search(error):
        said = RETRY_AFTER.search(error)
        step = max(step, int(said.group(1)) if said else 3600)
    return min(every, max(step, floor))


async def keep_running(name: str, fn: Callable[[], Awaitable[None]], pause: float = 30) -> None:
    """Run a background loop and start it again if it crashes. Cancelling still stops it.

    A loop that returns has decided it has nothing to do (the written brief without an Anthropic key), so it is left alone."""
    while True:
        try:
            await fn()
            log.info("%s has nothing to do and stopped", name)
            return
        except Exception:  # noqa: BLE001 - one crash must not leave the site frozen until a restart
            log.exception("%s crashed; starting it again in %.0f s", name, pause)
        await asyncio.sleep(pause)
