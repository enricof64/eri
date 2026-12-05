#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Memory guard of the gitops compose deploy that cannot postpone for ever (audit R1/R2/A3).

The deploy job (a cron every few minutes) skips a run when memory is tight. The original guard
looked at swap%: with zram a full swap says nothing about pressure (25 GB were available) and the
deploy stayed postponed for 3 weeks while the warning went to a webhook nobody listened to.

* `memory_ok` gates on `MemAvailable`, and uses swap only as a second condition when the swap is
  not compressed-memory-backed enough to matter (see `MIN_AVAIL_OVERRIDE_GB`): plenty of
  available RAM always wins.
* `Postponements` counts consecutive postponements in the state dir (atomic writes), and tells
  the caller when to alert: once after `ALERT_AFTER` postponements, then again every
  `REALERT_EVERY`. A successful run (`reset`) clears the streak.
* After `FORCE_AFTER` postponements `decide` returns "force": a guard that can wait for ever is
  an outage with extra steps. The caller runs the deploy with its own safety checks.

Integration into the deploy script: call it from your deploy script before `docker compose up`.
"""
from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Callable, Dict, Optional, Tuple

MIN_AVAIL_GB = float(os.getenv("GUARD_MIN_AVAIL_GB", "10"))
# With at least this much RAM available the swap level is ignored (compressed swap is full by design).
MIN_AVAIL_OVERRIDE_GB = float(os.getenv("GUARD_AVAIL_OVERRIDE_GB", "16"))
MAX_SWAP_PCT = float(os.getenv("GUARD_MAX_SWAP_PCT", "85"))
ALERT_AFTER = int(os.getenv("GUARD_ALERT_AFTER", "12"))          # x 10 min = 2 h
REALERT_EVERY = int(os.getenv("GUARD_REALERT_EVERY", "144"))     # x 10 min = 24 h
FORCE_AFTER = int(os.getenv("GUARD_FORCE_AFTER", "432"))         # x 10 min = 72 h


def read_meminfo(path: str = "/proc/meminfo") -> Dict[str, int]:
    m: Dict[str, int] = {}
    for line in open(path):
        k, v = line.split(":")
        m[k] = int(v.split()[0])
    return m


def memory_ok(m: Dict[str, int]) -> Tuple[bool, str]:
    avail_gb = m["MemAvailable"] / 1048576
    swap_pct = 100 * (m["SwapTotal"] - m["SwapFree"]) / m["SwapTotal"] if m.get("SwapTotal") else 0.0
    detail = f"avail={avail_gb:.1f}GB swap={swap_pct:.0f}%"
    if avail_gb < MIN_AVAIL_GB:
        return False, detail
    if avail_gb >= MIN_AVAIL_OVERRIDE_GB:
        return True, detail + " (swap ignored: plenty of RAM)"
    return swap_pct <= MAX_SWAP_PCT, detail


class Postponements:
    def __init__(self, state_dir: str):
        self.dir = Path(state_dir)

    def _file(self, name: str) -> Path:
        return self.dir / name

    def _get(self, name: str) -> int:
        try:
            return int(self._file(name).read_text().strip() or 0)
        except (OSError, ValueError):
            return 0

    def _set(self, name: str, v: int) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self._file(name + ".tmp")
        tmp.write_text(f"{v}\n")
        os.replace(tmp, self._file(name))

    def count(self) -> int:
        return self._get("postponed-count")

    def bump(self) -> int:
        n = self.count() + 1
        self._set("postponed-count", n)
        return n

    def reset(self) -> None:
        for n in ("postponed-count", "postponed-alerted"):
            try:
                self._file(n).unlink()
            except OSError:
                pass

    def should_alert(self, n: int) -> bool:
        """True once at ALERT_AFTER, then every REALERT_EVERY postponements."""
        if n < ALERT_AFTER:
            return False
        last = self._get("postponed-alerted")
        if last and n - last < REALERT_EVERY:
            return False
        self._set("postponed-alerted", n)
        return True


def decide(state: Postponements, mem: Dict[str, int],
           notify: Optional[Callable[[str, str], object]] = None) -> str:
    """'run' | 'postpone' | 'force'. Alerts through notify(status, text) when a streak gets long."""
    ok, detail = memory_ok(mem)
    if ok:
        state.reset()
        return "run"
    n = state.bump()
    if notify and state.should_alert(n):
        notify("failed", f"gitops compose deploy postponed {n} times in a row by the memory guard ({detail}). "
                         f"Nothing in git reaches the server until memory recovers"
                         f"{'; forcing at ' + str(FORCE_AFTER) if FORCE_AFTER else ''}.")
    if FORCE_AFTER and n >= FORCE_AFTER:
        return "force"
    return "postpone"


if __name__ == "__main__":      # a quick look: python3 gitops_guard.py STATE_DIR
    import sys
    st = Postponements(sys.argv[1] if len(sys.argv) > 1 else ".")
    print(memory_ok(read_meminfo()), "postponed:", st.count(), time.strftime("%F %T"))
