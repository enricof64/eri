# SPDX-License-Identifier: MPL-2.0
"""The per-person switch between the wrapper's investment data and the native portfolio (SPEC 942.11, slice P6).

Modelled on the bank-data source switch of SPEC 924/937 (a flip of ONE row: nothing is copied, deleted or moved, the source left
is not touched, the same write switches back) but a SEPARATE setting: a person can be native for banking and still read their
investments from the wrapper. The default is the wrapper.

Rules, written once:

* **To native** only when `FINANCE_PORTFOLIO_ENABLED` is on (it needs `FINANCE_NATIVE_ENABLED`), the Wealthfolio history is imported
  (a boundary is recorded for one of the person's accounts) and the PROBATION of P5 allows it (`parity.probation_status`: the streak
  of clean daily parity runs, one clean month end, one dividend, a split when the history has one, the last pass at most seven days
  old). An explicit **override** passes the history and probation checks only: it needs a written reason, writes an audit row, logs a
  warning and is shown in the status as `override`. Nothing passes the flag.
* **To wrapper** at any time, also with the flag off or the probation lost. It never needs a reason and never touches the portfolio
  tables: they stay, ready for a later switch.
* The flip is only ever run after the person approved a card (brain-assist). This module takes the person as a parameter because the
  routes pass the SIGNED identity, never anything the caller typed.
* The audit trail holds a person id, two words and a short note. No amount, no instrument, no name.
"""
from __future__ import annotations

import abc
import hashlib
import logging
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from ..store import CONN_OPTIONS, PgStore, StoreError, dsn_from_env
from . import parity
from .source import PortfolioData, PortfolioSource
from .store import PortfolioError, PortfolioStore, portfolio_enabled

log = logging.getLogger("finance-agent.portfolio.switch")

SOURCES = ("wrapper", "native")
STATES = ("active", "preparing", "failed")
AUDIT_KINDS = ("switch", "override", "revert", "export")
SCHEMA_SWITCH_FILE = Path(__file__).resolve().parent.parent / "schema_portfolio_switch.sql"
ROLLBACK_SWITCH_FILE = Path(__file__).resolve().parent.parent / "schema_portfolio_switch_rollback.sql"
MIN_REASON = 10
MAX_NOTE = 200


class SwitchRefused(Exception):
    """A refusal with a message that is safe to show: `code` is machine readable, `message` plain words."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def norm(person: str) -> str:
    return (person or "").strip().lower()


def _handle(person: str) -> str:
    """What the log says instead of the person's id."""
    return hashlib.sha256(norm(person).encode()).hexdigest()[:8]


# ── the store of the setting and its audit ────────────────────────────────────

class SwitchStore(abc.ABC):
    @abc.abstractmethod
    async def ensure_schema(self) -> None: ...

    @abc.abstractmethod
    async def get(self, person: str) -> Optional[Dict[str, Any]]:
        """{source, previous_source, state, override, note, chosen_at} or None: no row means the wrapper."""

    @abc.abstractmethod
    async def put(self, person: str, source: str, previous: Optional[str], state: str, override: bool, note: str,
                  audit: Tuple[str, str, str]) -> None:
        """The row AND its audit row `(kind, from_source, to_source)` in ONE transaction: no flip without its trail."""

    @abc.abstractmethod
    async def audit_add(self, person: str, kind: str, from_source: str, to_source: str, note: str) -> None: ...

    @abc.abstractmethod
    async def audit(self, person: str, limit: int = 20) -> List[Dict[str, Any]]:
        """Newest first. Append-only: there is no way to change or remove a row."""


class MemorySwitchStore(SwitchStore):
    """The twin used by the tests, and by anyone who runs without a database. `down` simulates an unreachable store."""

    def __init__(self) -> None:
        self.rows: Dict[str, Dict[str, Any]] = {}
        self.trail: List[Dict[str, Any]] = []
        self.down = False
        self.schema_ensured = 0

    def _up(self) -> None:
        if self.down:
            raise StoreError("the native store is not reachable (test)")

    async def ensure_schema(self) -> None:
        self.schema_ensured += 1

    async def get(self, person: str) -> Optional[Dict[str, Any]]:
        self._up()
        r = self.rows.get(norm(person))
        return dict(r) if r else None

    async def put(self, person, source, previous, state, override, note, audit) -> None:
        self._up()
        p = norm(person)
        self.rows[p] = {"source": source, "previous_source": previous, "state": state, "override": bool(override),
                        "note": note[:MAX_NOTE]}
        self.trail.append({"person": p, "kind": audit[0], "from_source": audit[1], "to_source": audit[2], "note": note[:MAX_NOTE]})

    async def audit_add(self, person, kind, from_source, to_source, note) -> None:
        self._up()
        self.trail.append({"person": norm(person), "kind": kind, "from_source": from_source, "to_source": to_source,
                           "note": note[:MAX_NOTE]})

    async def audit(self, person: str, limit: int = 20) -> List[Dict[str, Any]]:
        self._up()
        return [dict(r) for r in reversed(self.trail) if r["person"] == norm(person)][:limit]


SQL_GET = ("SELECT source, previous_source, state, override, note, chosen_at FROM finance.portfolio_setting "
           "WHERE person = %(person)s")
SQL_PUT = ("INSERT INTO finance.portfolio_setting (person, source, previous_source, state, override, note, chosen_at) "
           "VALUES (%(person)s, %(source)s, %(previous)s, %(state)s, %(override)s, %(note)s, now()) "
           "ON CONFLICT (person) DO UPDATE SET source = EXCLUDED.source, previous_source = EXCLUDED.previous_source, "
           "state = EXCLUDED.state, override = EXCLUDED.override, note = EXCLUDED.note, chosen_at = now()")
SQL_AUDIT_ADD = ("INSERT INTO finance.portfolio_audit (person, kind, from_source, to_source, note) "
                 "VALUES (%(person)s, %(kind)s, %(from_source)s, %(to_source)s, %(note)s)")
SQL_AUDIT = ("SELECT kind, from_source, to_source, note, at FROM finance.portfolio_audit WHERE person = %(person)s "
             "ORDER BY at DESC, id DESC LIMIT %(limit)s")
STATEMENTS = (SQL_GET, SQL_PUT, SQL_AUDIT_ADD, SQL_AUDIT)


class PgSwitchStore(SwitchStore):
    """Postgres through `PgStore`'s connection (the OWNER role of schema `finance`). Verified against a fake driver only."""

    def __init__(self, dsn: str):
        self._pg = PgStore(dsn)

    async def _run(self, steps: Sequence[Tuple[str, Dict[str, Any]]], fetch: bool = False) -> List[Dict[str, Any]]:
        for sql, _ in steps:
            if sql not in STATEMENTS:
                raise StoreError("statement not allowed")
        conn = await self._pg._connect()
        try:
            rows: List[Dict[str, Any]] = []
            async with conn.cursor() as cur:
                for sql, params in steps:
                    await cur.execute(sql, params)
                    if fetch:
                        rows = list(await cur.fetchall())
            await conn.commit()
            return rows
        except Exception as e:  # noqa: BLE001 - never echo the DSN or a row
            await conn.rollback()
            raise StoreError(f"portfolio setting query failed ({type(e).__name__})") from None
        finally:
            await conn.close()

    async def ensure_schema(self) -> None:
        conn = await self._pg._connect()
        try:
            async with conn.cursor() as cur:
                await cur.execute(SCHEMA_SWITCH_FILE.read_text(encoding="utf-8"))
            await conn.commit()
        except Exception as e:  # noqa: BLE001
            await conn.rollback()
            raise StoreError(f"could not create the portfolio switch schema ({type(e).__name__})") from None
        finally:
            await conn.close()

    async def get(self, person: str) -> Optional[Dict[str, Any]]:
        rows = await self._run([(SQL_GET, {"person": norm(person)})], fetch=True)
        return dict(rows[0]) if rows else None

    async def put(self, person, source, previous, state, override, note, audit) -> None:
        p = norm(person)
        await self._run([
            (SQL_PUT, {"person": p, "source": source, "previous": previous, "state": state, "override": bool(override),
                       "note": note[:MAX_NOTE]}),
            (SQL_AUDIT_ADD, {"person": p, "kind": audit[0], "from_source": audit[1], "to_source": audit[2], "note": note[:MAX_NOTE]})])

    async def audit_add(self, person, kind, from_source, to_source, note) -> None:
        await self._run([(SQL_AUDIT_ADD, {"person": norm(person), "kind": kind, "from_source": from_source, "to_source": to_source,
                                          "note": note[:MAX_NOTE]})])

    async def audit(self, person: str, limit: int = 20) -> List[Dict[str, Any]]:
        return await self._run([(SQL_AUDIT, {"person": norm(person), "limit": max(1, min(int(limit), 200))})], fetch=True)


def switch_store_from_env(env: Optional[Mapping[str, str]] = None) -> PgSwitchStore:
    return PgSwitchStore(dsn_from_env(dict(env) if env is not None else None))


# ── what answers a person now ─────────────────────────────────────────────────

async def source_of(store: SwitchStore, person: str) -> str:
    """`native` only for a stored, ACTIVE native choice. No row, a failed or half-done switch, an unknown word, or a store that is
    down: the wrapper (a person on the wrapper is never disturbed)."""
    try:
        row = await store.get(person)
    except StoreError:
        return "wrapper"
    if row and row.get("state") == "active" and row.get("source") == "native":
        return "native"
    return "wrapper"


# ── the gate: who may flip to native, and why not ─────────────────────────────

HistoryCheck = Callable[[str, Sequence[str]], bool]


def _history_committed(person: str, account_ids: Sequence[str], env: Optional[Mapping[str, str]]) -> bool:
    """The Wealthfolio history import (942.8.4) recorded a boundary for one of the person's portfolio accounts."""
    from . import wf_import
    for a in account_ids:
        try:
            if wf_import.recorded_boundary(a, dict(env) if env is not None else None) is not None:
                return True
        except Exception:  # noqa: BLE001 - an unreadable file is "not committed": fail closed
            return False
    return False


@dataclass(frozen=True)
class Eligibility:
    ok: bool                       # can flip to native WITHOUT an override
    overridable: bool              # an explicit, audited override may flip it (only the flag is never overridable)
    reason: str                    # plain words, empty when ok
    flag: bool
    history: bool
    probation: Mapping[str, Any]

    def public(self) -> Dict[str, Any]:
        p = self.probation
        return {"ok": self.ok, "overridable": self.overridable, "reason": self.reason,
                "checks": {"flag": self.flag, "history_committed": self.history, "probation": p.get("status"),
                           "probation_eligible": bool(p.get("eligible"))},
                "probation_days": {"streak": p.get("streak", 0), "required": p.get("required_days", parity.PROBATION_DAYS),
                                   "last_pass": p.get("last_pass"), "fresh": bool(p.get("fresh")),
                                   "coverage": dict(p.get("coverage") or {})}}


async def eligibility(pstore: Optional[PortfolioStore], person: str, today: date, env: Optional[Mapping[str, str]] = None,
                      probation_state: Optional[Mapping[str, Any]] = None,
                      history_check: Optional[HistoryCheck] = None) -> Eligibility:
    """Pure over its inputs: the flag, the portfolio accounts of the person, the probation file. Writes nothing, calls nobody."""
    p = norm(person)
    flag = portfolio_enabled(env)
    if probation_state is None:
        probation_state = (parity.read_state(env).get("people") or {}).get(p)
    prob = parity.probation_status(probation_state, today)
    accounts: List[str] = []
    if pstore is not None and flag:
        try:
            accounts = [a.account_id for a in await pstore.accounts(p)]
        except (StoreError, PortfolioError):
            accounts = []
    hist = (history_check or (lambda who, ids: _history_committed(who, ids, env)))(p, accounts) if flag else False
    if not flag:
        return Eligibility(False, False, "the native portfolio is off on this server", False, hist, prob)
    if not hist:
        return Eligibility(False, True, "the investment history from the wrapper is not imported yet", True, False, prob)
    if not prob.get("eligible"):
        why = {"none": "no parity run is recorded yet", "failing": "the last parity run failed",
               "in_probation": f"the probation is not over: {prob.get('streak', 0)} of {prob.get('required_days', 30)} clean days"}
        if prob.get("status") == "ready":
            why["ready"] = "the last clean parity run is older than seven days"
        return Eligibility(False, True, why.get(str(prob.get("status")), "the probation does not allow it"), True, True, prob)
    return Eligibility(True, True, "", True, True, prob)


# ── the flip ──────────────────────────────────────────────────────────────────

async def switch(store: SwitchStore, pstore: Optional[PortfolioStore], person: str, target: str, today: date, *,
                 override_reason: str = "", env: Optional[Mapping[str, str]] = None,
                 probation_state: Optional[Mapping[str, Any]] = None, history_check: Optional[HistoryCheck] = None
                 ) -> Dict[str, Any]:
    """Flip `person` to `target`. Idempotent. A refusal changes nothing; a failed write leaves the old source."""
    p = norm(person)
    if target not in SOURCES:
        raise SwitchRefused("invalid", "the source is wrapper or native")
    current = await source_of(store, p)
    if target == current:
        return {"source": current, "changed": False}
    if target == "wrapper":
        await _write(store, p, "wrapper", current, False, "back to the wrapper", ("revert", current, "wrapper"))
        return {"source": "wrapper", "previous_source": current, "changed": True}
    el = await eligibility(pstore, p, today, env, probation_state, history_check)
    if not el.flag:
        raise SwitchRefused("flag_off", el.reason)
    reason = (override_reason or "").strip()
    if el.ok:
        await _write(store, p, "native", current, False, "", ("switch", current, "native"))
        return {"source": "native", "previous_source": current, "changed": True, "override": False}
    if not reason:
        raise SwitchRefused("not_ready", el.reason + ". Reach the probation first, or switch with an explicit override and a reason")
    if len(reason) < MIN_REASON:
        raise SwitchRefused("override_needs_reason", f"an override needs a written reason of at least {MIN_REASON} characters")
    await _write(store, p, "native", current, True, reason, ("override", current, "native"))
    log.warning("investment source switched to native WITHOUT passing the probation (override, person=%s): %s",
                _handle(p), el.reason)
    return {"source": "native", "previous_source": current, "changed": True, "override": True}


async def _write(store: SwitchStore, person: str, source: str, previous: str, override: bool, note: str, audit: Tuple[str, str, str]) -> None:
    try:
        await store.put(person, source, previous, "active", override, note, audit)
    except StoreError:
        raise SwitchRefused("failed", "the choice could not be saved: the old source is still active") from None


async def record_export(store: SwitchStore, person: str) -> None:
    """The export is for the owner's own session and is audited (SPEC 942.12). A trail that cannot be written refuses the export."""
    try:
        await store.audit_add(person, "export", "", "", "")
    except StoreError:
        raise SwitchRefused("failed", "the export could not be audited: nothing was exported") from None


# ── the status ────────────────────────────────────────────────────────────────

async def portfolio_facts(pstore: Optional[PortfolioStore], person: str, today: date) -> Dict[str, Any]:
    """Last recompute (the newest valuation day written, and how many accounts wait for one) and price coverage of that day:
    COUNTS only, never an instrument, an amount or a name."""
    out: Dict[str, Any] = {"accounts": 0, "last_recompute": None, "accounts_waiting": 0,
                           "price_coverage": {"positions": 0, "priced": 0, "carried": 0, "stale": 0, "missing": 0}}
    if pstore is None:
        return out
    last: Optional[date] = None
    cov = out["price_coverage"]
    try:
        accounts = await pstore.accounts(person)
        out["accounts"] = len(accounts)
        for a in accounts:
            if a.dirty_from is not None:
                out["accounts_waiting"] += 1
            snaps = await pstore.snapshots(person, a.account_id, start=today - timedelta(days=45), end=today)
            if not snaps:
                continue
            day = snaps[-1].day
            last = day if last is None or day > last else last
            for pos in await pstore.positions(person, a.account_id, start=day, end=day):
                cov["positions"] += 1
                st = str(pos.value_status.value)
                key = {"fresh": "priced", "manual": "priced"}.get(st, st)
                cov[key] = cov.get(key, 0) + 1
    except (StoreError, PortfolioError):
        out["unavailable"] = True
    out["last_recompute"] = last.isoformat() if last else None
    return out


async def status(store: Optional[SwitchStore], pstore: Optional[PortfolioStore], person: str, today: date,
                 env: Optional[Mapping[str, str]] = None, probation_state: Optional[Mapping[str, Any]] = None,
                 history_check: Optional[HistoryCheck] = None) -> Dict[str, Any]:
    p = norm(person)
    flag = portfolio_enabled(env)
    if not flag:
        return {"enabled": False, "source": "wrapper", "portfolio": "wrapper"}
    row: Optional[Dict[str, Any]] = None
    try:
        row = await store.get(p) if store is not None else None
    except StoreError:
        row = None
    cur = await source_of(store, p) if store is not None else "wrapper"
    el = await eligibility(pstore, p, today, env, probation_state, history_check)
    facts = await portfolio_facts(pstore, p, today)
    state = str((row or {}).get("state") or "")
    label = "preparing" if state == "preparing" else cur
    return {"enabled": True, "source": cur, "portfolio": label, "override": bool((row or {}).get("override")) and cur == "native",
            "previous_source": (row or {}).get("previous_source"),
            "can_switch": {"native": el.public(), "wrapper": {"ok": True, "overridable": False, "reason": ""}},
            "probation": el.public()["probation_days"], **facts}


# ── the gate on the read path ─────────────────────────────────────────────────

class GatedPortfolioSource:
    """A `PortfolioSource` that answers only for the people whose investment source is `native`: everybody else gets `None` (the
    adapter then behaves exactly as without a portfolio). A switch store that is down answers `None` too."""

    def __init__(self, inner: PortfolioSource, store: SwitchStore):
        self.inner, self.store = inner, store
        self._ready = False

    async def load(self, person: str, today: date) -> Optional[PortfolioData]:
        if not self._ready:                        # after a restart no route has ensured the schema yet: do it once (idempotent)
            try:
                await self.store.ensure_schema()
                self._ready = True
            except StoreError:
                return None                        # cannot tell who is native: the wrapper answers
        if await source_of(self.store, person) != "native":
            return None
        return await self.inner.load(person, today)


def install(app: Any, source: PortfolioSource, store: Optional[SwitchStore] = None,
            env: Optional[Mapping[str, str]] = None) -> Optional[SwitchStore]:
    """The ONE place a deployment wires the portfolio onto the app: the source AND its switch, so a source can never be put
    on without the gate. With the flag off nothing is installed."""
    if not portfolio_enabled(env):
        return None
    sw = store or switch_store_from_env(env)
    app.state.portfolio_source = source
    app.state.portfolio_switch = sw
    return sw


__all__ = ["SOURCES", "SwitchRefused", "SwitchStore", "MemorySwitchStore", "PgSwitchStore", "Eligibility", "GatedPortfolioSource",
           "source_of", "eligibility", "switch", "status", "portfolio_facts", "record_export", "install", "switch_store_from_env",
           "SCHEMA_SWITCH_FILE", "ROLLBACK_SWITCH_FILE", "STATEMENTS", "norm"]
