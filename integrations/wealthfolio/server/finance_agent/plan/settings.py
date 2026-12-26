# SPDX-License-Identifier: MPL-2.0
"""The person's plan switch and knobs (SPEC 943.12, `finance.plan_setting`), plus the audit helper every slice uses.

`enabled` is the per-person switch: the master flag says the plan is AVAILABLE, this says it is ON for this person (default false).
A store that is down means «off»: the plan layer never takes a screen down."""
from __future__ import annotations

import abc
import re
from dataclasses import asdict, dataclass, replace
from typing import Any, Dict, List, Optional, Tuple

from ..native.store import StoreError
from .pg import PgBase, stmt

BUFFER_MODES = ("months", "amount")
PERIOD_MODES = ("auto", "manual_day", "calendar_month")
MONTH_MODES = ("calendar", "pay_aligned")
_HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_DAYS = {"reserve_lead_days": (1, 365), "big_expense_ratio_bp": (100, 10000), "alert_short_days": (1, 400), "alert_watch_days": (1, 400), "alert_final_days": (1, 400),
         "alert_last_days": (1, 400), "alert_daily_cap": (1, 10), "alert_repeat_days": (1, 90)}


def _tz(v: Any) -> Optional[str]:
    """An IANA zone name the host knows, or None (UTC)."""
    if v is None or v == "":
        return None
    if not isinstance(v, str) or len(v) > 64:
        raise ValueError("tz is a time zone name such as Europe/Paris")
    try:
        from zoneinfo import ZoneInfo
        ZoneInfo(v)
    except Exception:  # noqa: BLE001 - unknown name, missing data, bad key
        raise ValueError("tz is a time zone name such as Europe/Paris") from None
    return v


@dataclass(frozen=True)
class PlanSetting:
    person: str = ""
    enabled: bool = False
    transfers_auto: bool = False
    buffer_mode: str = "months"
    buffer_value: float = 1.0
    afford_include_variable: bool = True
    afford_include_reserve: bool = False
    week_start: int = 1
    lookup_allowed: bool = False
    require_cards: bool = False
    cashflow_enabled: bool = False        # docs/dev/eri-finance-cashflow.md 14.2: the person's own switch for the cash-flow layer
    period_mode: str = "auto"
    period_day: Optional[int] = None      # the day of month of `manual_day`
    notify_trend: bool = False            # trend alerts are OFF until the person turns them on (decided 2026-12-23)
    quiet_from: str = "21:00"
    quiet_to: str = "08:00"
    min_runway_periods: int = 3           # CF4 (6.2): a reserve due in fewer paydays than this is «catch up»
    irregular_cap_bp: int = 1500          # CF4 (5.5): the irregular set-asides never exceed this share of the monthly discretionary spend
    forecast_horizon_days: int = 90       # CF0 column, read from CF5b: the default `days` of the forecast route (7 to 120)
    month_mode: str = "calendar"          # CF5b (3.8): `calendar` or `pay_aligned` (from one payday to the day before the next)
    split_personal: bool = False          # CF5b (3.9): the forecast keeps the income accounts and the spending accounts as two pools, joined by the standing top-up
    activity_sweep_cents: int = 0         # CF5b (23.5): the fixed monthly amount the person moves from the side activity to the personal pool; 0 = off
    tz: Optional[str] = None              # CF7 (9.5): the person's time zone (IANA name) for the quiet hours; None reads as UTC
    reserve_lead_days: int = 60           # CF7 (6.5): a reserve behind its plan is nudged when its due date is this near
    big_expense_ratio_bp: int = 5000      # CF7 (9.4): an item above this share of the monthly spendable is a big expense of the year view
    notify_reserve: bool = False          # CF7 (6.5): the «remember this reserve» nudge, OFF until the person turns it on
    alert_short_days: int = 180           # CF7 (9.5): first notice for a `short` item this many days ahead
    alert_watch_days: int = 90            # ... for a `watch` item
    alert_final_days: int = 30            # ... final notice for any item not covered
    alert_last_days: int = 3              # ... last notice for a `short` item
    alert_daily_cap: int = 2              # at most this many cash-flow notifications a day
    alert_repeat_days: int = 14           # a notice repeats after this many days with the item still not covered


FIELDS = tuple(f for f in PlanSetting.__dataclass_fields__ if f != "person")


def clean(patch: Dict[str, Any]) -> Dict[str, Any]:
    """Validated subset of `patch` (unknown keys are refused, not ignored)."""
    out: Dict[str, Any] = {}
    for k, v in patch.items():
        if k not in FIELDS:
            raise ValueError(f"unknown setting: {k}")
        if k in ("enabled", "transfers_auto", "afford_include_variable", "afford_include_reserve", "lookup_allowed", "require_cards", "cashflow_enabled", "notify_trend", "split_personal", "notify_reserve"):
            if not isinstance(v, bool):
                raise ValueError(f"{k} is true or false")
            out[k] = v
        elif k == "buffer_mode":
            if v not in BUFFER_MODES:
                raise ValueError("buffer_mode is months or amount")
            out[k] = v
        elif k == "buffer_value":
            try:
                f = round(float(v), 2)
            except (TypeError, ValueError):
                raise ValueError("buffer_value is a number") from None
            if not 0 <= f <= 1_000_000:
                raise ValueError("buffer_value is between 0 and 1,000,000")
            out[k] = f
        elif k == "period_day":
            if v is not None and (isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= 31):
                raise ValueError("period_day is a day of the month, 1 to 31")
            out[k] = v
        elif k == "period_mode":
            if v not in PERIOD_MODES:
                raise ValueError("period_mode is auto, manual_day or calendar_month")
            out[k] = v
        elif k in ("quiet_from", "quiet_to"):
            if not isinstance(v, str) or not _HHMM.match(v):
                raise ValueError(f"{k} is a time as HH:MM")
            out[k] = v
        elif k == "min_runway_periods":
            if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= 24:
                raise ValueError("min_runway_periods is a whole number from 1 to 24")
            out[k] = v
        elif k == "irregular_cap_bp":
            if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= 10000:
                raise ValueError("irregular_cap_bp is a whole number from 0 to 10000 (basis points)")
            out[k] = v
        elif k == "forecast_horizon_days":
            if isinstance(v, bool) or not isinstance(v, int) or not 7 <= v <= 120:
                raise ValueError("forecast_horizon_days is a whole number of days from 7 to 120")
            out[k] = v
        elif k == "month_mode":
            if v not in MONTH_MODES:
                raise ValueError("month_mode is calendar or pay_aligned")
            out[k] = v
        elif k == "activity_sweep_cents":
            if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= 100_000_000:
                raise ValueError("activity_sweep_cents is a whole number of cents from 0 to 100000000")
            out[k] = v
        elif k == "tz":
            out[k] = _tz(v)
        elif k in _DAYS:
            lo, hi = _DAYS[k]
            if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
                raise ValueError(f"{k} is a whole number from {lo} to {hi}")
            out[k] = v
        elif k == "week_start":
            if v not in (0, 1):
                raise ValueError("week_start is 0 (Sunday) or 1 (Monday)")
            out[k] = int(v)
    return out


class SettingsStore(abc.ABC):
    @abc.abstractmethod
    async def ensure_schema(self) -> None: ...

    @abc.abstractmethod
    async def get(self, person: str) -> PlanSetting: ...

    @abc.abstractmethod
    async def put(self, person: str, patch: Dict[str, Any]) -> PlanSetting: ...

    @abc.abstractmethod
    async def enabled_persons(self) -> List[str]: ...

    @abc.abstractmethod
    async def audit(self, actor: str, person: str, action: str) -> None:
        """One row of `finance.audit`: who, whose scope, what (an id and a state, never an amount or a description)."""


class MemorySettings(SettingsStore):
    def __init__(self) -> None:
        self.rows: Dict[str, PlanSetting] = {}
        self.audits: List[Tuple[str, str, str]] = []

    async def ensure_schema(self) -> None:
        return None

    async def get(self, person: str) -> PlanSetting:
        return self.rows.get(person) or PlanSetting(person=person)

    async def put(self, person: str, patch: Dict[str, Any]) -> PlanSetting:
        cur = await self.get(person)
        new = replace(cur, **clean(patch))
        self.rows[person] = new
        return new

    async def enabled_persons(self) -> List[str]:
        return sorted(p for p, r in self.rows.items() if r.enabled)

    async def audit(self, actor: str, person: str, action: str) -> None:
        self.audits.append((actor, f"person:{person}", action[:120]))


_CASTS = {"buffer_value": "buffer_value::float8 AS buffer_value", "min_runway_periods": "min_runway_periods::int AS min_runway_periods", "irregular_cap_bp": "irregular_cap_bp::int AS irregular_cap_bp",
          "forecast_horizon_days": "forecast_horizon_days::int AS forecast_horizon_days", "activity_sweep_cents": "activity_sweep_cents::bigint AS activity_sweep_cents",
          **{k: f"{k}::int AS {k}" for k in ("reserve_lead_days", "big_expense_ratio_bp", "alert_short_days", "alert_watch_days", "alert_final_days", "alert_last_days", "alert_daily_cap",
                                             "alert_repeat_days")}}
_COLS = ("person",) + FIELDS                                    # every column of the setting: the statements are built from the fields, so a new field cannot be forgotten in one of them
SQL_GET = stmt("SELECT " + ", ".join(_CASTS.get(c, c) for c in _COLS) + " FROM finance.plan_setting WHERE person = %(person)s")
SQL_PUT = stmt("INSERT INTO finance.plan_setting (" + ", ".join(_COLS) + ") VALUES (" + ", ".join(f"%({c})s" for c in _COLS) + ") ON CONFLICT (person) DO UPDATE SET "
               + ", ".join(f"{c} = EXCLUDED.{c}" for c in FIELDS) + ", updated_at = now()")
SQL_ENABLED = stmt("SELECT person FROM finance.plan_setting WHERE enabled ORDER BY person")
SQL_AUDIT = stmt("INSERT INTO finance.audit (actor, scope, action) VALUES (%(actor)s, %(scope)s, %(action)s)")


class PgSettings(PgBase, SettingsStore):
    schema_files = ("schema_plan_b1.sql", "schema_plan_cf0.sql", "schema_plan_cf5b.sql", "schema_plan_cf7.sql")

    async def get(self, person: str) -> PlanSetting:
        rows = await self._run([(SQL_GET, {"person": person})], fetch=True)
        if not rows:
            return PlanSetting(person=person)
        r = rows[0]
        return PlanSetting(**{k: r[k] for k in ("person",) + FIELDS})

    async def put(self, person: str, patch: Dict[str, Any]) -> PlanSetting:
        new = replace(await self.get(person), **clean(patch))
        d = asdict(new)
        d["person"] = person
        await self._run([(SQL_PUT, d)])
        return new

    async def enabled_persons(self) -> List[str]:
        return [r["person"] for r in await self._run([(SQL_ENABLED, {})], fetch=True)]

    async def audit(self, actor: str, person: str, action: str) -> None:
        await self._run([(SQL_AUDIT, {"actor": actor[:80], "scope": f"person:{person}", "action": action[:120]})])
