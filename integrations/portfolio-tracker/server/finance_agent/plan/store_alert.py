# SPDX-License-Identifier: MPL-2.0
"""What the trend alerts remember between runs (docs/dev/eri-finance-cashflow.md 9.5, 14.2, slice CF7): memory twin and Postgres over `finance.alert_state`. One row per
person and item: the status when the last notice went out, when, the margin then, the furthest threshold that notice reached and a snooze date. The rules that read them
(who is told, when, how often) are `cashflow_alerts`; this store only keeps the facts. Rows hold opaque ids, states and cents; every call takes the PERSON and filters on it."""
from __future__ import annotations

import abc
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Dict, List, Optional

from . import registry
from .pg import PgBase, stmt


@dataclass(frozen=True)
class AlertRow:
    item_ref: str                              # `trend:<expense id>` or `reserve:<reserve id>`
    last_status: str = "covered"               # the status when the last notice went out (covered after a «back on track»)
    last_sent_at: Optional[datetime] = None
    last_margin_cents: Optional[int] = None
    last_threshold: Optional[int] = None
    snoozed_until: Optional[date] = None


class AlertStore(abc.ABC):
    @abc.abstractmethod
    async def ensure_schema(self) -> None: ...

    @abc.abstractmethod
    async def states(self, person: str) -> List[AlertRow]: ...

    @abc.abstractmethod
    async def put(self, person: str, row: AlertRow) -> None:
        """Insert or replace the row of this item."""


class MemoryAlerts(AlertStore):
    def __init__(self) -> None:
        self.rows: Dict[str, Dict[str, AlertRow]] = {}

    async def ensure_schema(self) -> None:
        return None

    async def states(self, person):
        return sorted(self.rows.get(person, {}).values(), key=lambda r: r.item_ref)

    async def put(self, person, row):
        self.rows.setdefault(person, {})[row.item_ref] = row


SQL_LIST = stmt("SELECT item_ref, last_status, last_sent_at, last_margin_cents, last_threshold::int AS last_threshold, snoozed_until FROM finance.alert_state "
                "WHERE person = %(person)s ORDER BY item_ref")
SQL_PUT = stmt("INSERT INTO finance.alert_state (person, item_ref, last_status, last_sent_at, last_margin_cents, last_threshold, snoozed_until) "
               "VALUES (%(person)s, %(ref)s, %(status)s, %(sent)s, %(margin)s, %(threshold)s, %(snooze)s) ON CONFLICT (person, item_ref) DO UPDATE SET "
               "last_status = EXCLUDED.last_status, last_sent_at = EXCLUDED.last_sent_at, last_margin_cents = EXCLUDED.last_margin_cents, "
               "last_threshold = EXCLUDED.last_threshold, snoozed_until = EXCLUDED.snoozed_until")


class PgAlerts(PgBase, AlertStore):
    schema_files = ("schema_plan_cf0.sql", "schema_plan_cf7.sql")

    async def states(self, person):
        out = []
        for r in await self._run([(SQL_LIST, {"person": person})], fetch=True):
            sent = r["last_sent_at"]
            if sent is not None and sent.tzinfo is None:
                sent = sent.replace(tzinfo=timezone.utc)
            out.append(AlertRow(r["item_ref"], r["last_status"], sent, None if r["last_margin_cents"] is None else int(r["last_margin_cents"]),
                                r["last_threshold"], r["snoozed_until"]))
        return out

    async def put(self, person, row):
        await self._run([(SQL_PUT, {"person": person, "ref": row.item_ref, "status": row.last_status, "sent": row.last_sent_at, "margin": row.last_margin_cents,
                                    "threshold": row.last_threshold, "snooze": row.snoozed_until})])


registry.register_store("alert", PgAlerts)
