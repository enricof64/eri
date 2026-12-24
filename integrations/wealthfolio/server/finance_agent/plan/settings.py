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


FIELDS = tuple(f for f in PlanSetting.__dataclass_fields__ if f != "person")


def clean(patch: Dict[str, Any]) -> Dict[str, Any]:
    """Validated subset of `patch` (unknown keys are refused, not ignored)."""
    out: Dict[str, Any] = {}
    for k, v in patch.items():
        if k not in FIELDS:
            raise ValueError(f"unknown setting: {k}")
        if k in ("enabled", "transfers_auto", "afford_include_variable", "afford_include_reserve", "lookup_allowed", "require_cards", "cashflow_enabled", "notify_trend", "split_personal"):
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


SQL_GET = stmt("SELECT person, enabled, transfers_auto, buffer_mode, buffer_value::float8 AS buffer_value, afford_include_variable, "
               "afford_include_reserve, week_start, lookup_allowed, require_cards, cashflow_enabled, period_mode, period_day, notify_trend, "
               "quiet_from, quiet_to, min_runway_periods::int AS min_runway_periods, irregular_cap_bp::int AS irregular_cap_bp, "
               "forecast_horizon_days::int AS forecast_horizon_days, month_mode, split_personal, activity_sweep_cents::bigint AS activity_sweep_cents "
               "FROM finance.plan_setting WHERE person = %(person)s")
SQL_PUT = stmt("INSERT INTO finance.plan_setting (person, enabled, transfers_auto, buffer_mode, buffer_value, afford_include_variable, "
               "afford_include_reserve, week_start, lookup_allowed, require_cards, cashflow_enabled, period_mode, period_day, notify_trend, quiet_from, quiet_to, min_runway_periods, irregular_cap_bp, forecast_horizon_days, month_mode, split_personal, activity_sweep_cents) VALUES (%(person)s, %(enabled)s, %(transfers_auto)s, "
               "%(buffer_mode)s, %(buffer_value)s, %(afford_include_variable)s, %(afford_include_reserve)s, %(week_start)s, "
               "%(lookup_allowed)s, %(require_cards)s, %(cashflow_enabled)s, %(period_mode)s, %(period_day)s, %(notify_trend)s, %(quiet_from)s, %(quiet_to)s, %(min_runway_periods)s, %(irregular_cap_bp)s, %(forecast_horizon_days)s, %(month_mode)s, %(split_personal)s, %(activity_sweep_cents)s) ON CONFLICT (person) DO UPDATE SET enabled = EXCLUDED.enabled, "
               "transfers_auto = EXCLUDED.transfers_auto, buffer_mode = EXCLUDED.buffer_mode, buffer_value = EXCLUDED.buffer_value, "
               "afford_include_variable = EXCLUDED.afford_include_variable, afford_include_reserve = EXCLUDED.afford_include_reserve, "
               "week_start = EXCLUDED.week_start, lookup_allowed = EXCLUDED.lookup_allowed, require_cards = EXCLUDED.require_cards, "
               "cashflow_enabled = EXCLUDED.cashflow_enabled, period_mode = EXCLUDED.period_mode, period_day = EXCLUDED.period_day, notify_trend = EXCLUDED.notify_trend, "
               "quiet_from = EXCLUDED.quiet_from, quiet_to = EXCLUDED.quiet_to, min_runway_periods = EXCLUDED.min_runway_periods, "
               "irregular_cap_bp = EXCLUDED.irregular_cap_bp, forecast_horizon_days = EXCLUDED.forecast_horizon_days, month_mode = EXCLUDED.month_mode, "
               "split_personal = EXCLUDED.split_personal, activity_sweep_cents = EXCLUDED.activity_sweep_cents, updated_at = now()")
SQL_ENABLED = stmt("SELECT person FROM finance.plan_setting WHERE enabled ORDER BY person")
SQL_AUDIT = stmt("INSERT INTO finance.audit (actor, scope, action) VALUES (%(actor)s, %(scope)s, %(action)s)")


class PgSettings(PgBase, SettingsStore):
    schema_files = ("schema_plan_b1.sql", "schema_plan_cf0.sql", "schema_plan_cf5b.sql")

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
