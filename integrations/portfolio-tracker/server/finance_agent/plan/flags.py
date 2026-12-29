# SPDX-License-Identifier: MPL-2.0
"""The flags of SPEC 943.12. All off by default. `FINANCE_PLAN_ENABLED` is the master (it needs the native STORE and the view, not the
person's mode); each feature has its own flag so a slice can be dark-launched alone. The per-person switch is `plan_setting.enabled`."""
from __future__ import annotations

import os
from typing import Mapping, Optional

_ON = ("1", "true", "yes", "on")
FEATURES = ("TRANSFERS", "ENVELOPES", "RULES", "LLM", "SUBSCRIPTIONS", "WEB_LOOKUP", "AFFORD", "CHARTS", "CASHFLOW")
CASHFLOW_PARTS = ("ROLES", "RESERVES", "FORECAST", "YEAR", "ALERTS", "PLAN", "ACTIVITY", "INCOME", "TAX", "APPENDIX", "SWEEP")   # docs/dev/eri-finance-cashflow.md 14.1


def _on(env: Mapping[str, str], key: str) -> bool:
    return (env.get(key) or "").strip().lower() in _ON


def master(env: Optional[Mapping[str, str]] = None) -> bool:
    e = os.environ if env is None else env
    return _on(e, "FINANCE_PLAN_ENABLED") and _on(e, "FINANCE_NATIVE_ENABLED") and _on(e, "FINANCE_VIEW_ENABLED")


def feature(name: str, env: Optional[Mapping[str, str]] = None) -> bool:
    """`name` is one of FEATURES (`TRANSFERS`...). The master flag AND the feature's own flag."""
    if name not in FEATURES:
        raise ValueError("unknown plan feature")
    e = os.environ if env is None else env
    return master(e) and _on(e, f"FINANCE_PLAN_{name}")


def cashflow_part(part: str, env: Optional[Mapping[str, str]] = None) -> bool:
    """A part of the cash-flow layer (`FINANCE_PLAN_CASHFLOW_<PART>`): needs the `CASHFLOW` feature itself, so every part is OFF by default."""
    if part not in CASHFLOW_PARTS:
        raise ValueError("unknown cash-flow part")
    e = os.environ if env is None else env
    return feature("CASHFLOW", e) and _on(e, f"FINANCE_PLAN_CASHFLOW_{part}")


def sweep_months(env: Optional[Mapping[str, str]] = None) -> int:
    """`FINANCE_PLAN_SWEEP_MONTHS`: how many trailing months of side-activity sweeps feed the forecast (2 to 24, default 6)."""
    e = os.environ if env is None else env
    try:
        return max(2, min(24, int((e.get("FINANCE_PLAN_SWEEP_MONTHS") or "6").strip())))
    except ValueError:
        return 6


def stale_days(env: Optional[Mapping[str, str]] = None) -> int:
    e = os.environ if env is None else env
    try:
        return max(1, int((e.get("FINANCE_PLAN_STALE_DAYS") or "3").strip()))
    except ValueError:
        return 3


def holidays(env: Optional[Mapping[str, str]] = None) -> frozenset:
    """`FINANCE_HOLIDAYS`: comma-separated ISO days that are not business days. Default empty."""
    from datetime import date
    e = os.environ if env is None else env
    out = set()
    for s in (e.get("FINANCE_HOLIDAYS") or "").split(","):
        try:
            out.add(date.fromisoformat(s.strip()))
        except ValueError:
            continue
    return frozenset(out)
