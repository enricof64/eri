#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Which Alertmanager alerts reach the phone (audit A9/R3).

The old bridge forwarded `critical` and dropped every `warning`, so a cache at 95% (a warning
that flaps around its threshold) never produced one notification. Policy now:

* critical, firing   -> notify, priority by alertname (default high);
* critical, resolved -> notify at minimum priority (silent confirmation);
* warning, firing    -> notify at LOW priority, at most once per `WARN_COOLDOWN_S` per alert
                        (a flapping rule must not buzz the phone every few minutes);
* warning, resolved and info -> never.

Pure functions: the HTTP/ntfy part of the bridge calls `decide()` and posts what it returns.
"""
from __future__ import annotations

import os
import time
from typing import Dict, Optional, Tuple

WARN_COOLDOWN_S = int(os.getenv("ALERT_WARN_COOLDOWN_S", str(6 * 3600)))
DEFAULT_PRIORITY = "4"
WARN_PRIORITY = "2"

_last_sent: Dict[str, float] = {}


def decide(alert: dict, priorities: Optional[Dict[str, str]] = None,
           now: Optional[float] = None) -> Optional[Tuple[str, str]]:
    """(ntfy priority, tag) or None to stay quiet."""
    now = time.time() if now is None else now
    labels = alert.get("labels", {})
    name = labels.get("alertname", "unknown")
    firing = alert.get("status", "firing") == "firing"
    severity = labels.get("severity", "warning")
    if severity == "critical":
        if firing:
            return (priorities or {}).get(name, DEFAULT_PRIORITY), "rotating_light"
        return "1", "white_check_mark"
    if severity == "warning" and firing:
        key = f"{name}|{labels.get('instance', '')}|{labels.get('mountpoint', '')}"
        last = _last_sent.get(key)
        if last is not None and now - last < WARN_COOLDOWN_S:
            return None
        _last_sent[key] = now
        return WARN_PRIORITY, "warning"
    return None


def reset() -> None:
    _last_sent.clear()
