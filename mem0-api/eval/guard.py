# SPDX-License-Identifier: AGPL-3.0-only
"""The rules every LLM eval run obeys on the shared server: load < 20, available memory > 12 GB, never between
02:20 and 04:30 (the nightly eval window). `wait_ok()` blocks until all three hold, or raises `Stop` at --until."""
from __future__ import annotations

import os
import time
from datetime import datetime


class Stop(Exception):
    pass


def load1() -> float:
    return os.getloadavg()[0]


def avail_gb() -> float:
    for line in open("/proc/meminfo"):
        if line.startswith("MemAvailable:"):
            return int(line.split()[1]) / 1024 / 1024
    return 0.0


def in_window(now: datetime) -> bool:
    m = now.hour * 60 + now.minute
    return 2 * 60 + 20 <= m < 4 * 60 + 30


def wait_ok(until: str = "02:15", max_load: float = 20.0, min_gb: float = 12.0, poll: float = 30.0) -> None:
    """`until` HH:MM: the run stops (raises Stop) when the clock reaches it between 18:00 and the window."""
    while True:
        now = datetime.now()
        hhmm = now.strftime("%H:%M")
        if until and "00:00" <= hhmm and hhmm >= until and hhmm < "18:00":
            raise Stop(f"reached {until}")
        if not in_window(now) and load1() < max_load and avail_gb() > min_gb:
            return
        time.sleep(poll)
