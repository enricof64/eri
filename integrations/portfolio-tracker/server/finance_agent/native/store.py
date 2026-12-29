# SPDX-License-Identifier: MPL-2.0
"""The native store (SPEC §904): schema `finance`, two implementations of one interface.

`MemoryStore` serves the tests and offline demos; `PgStore` is Postgres through its OWN login role (the owner of
the `finance` schema, `sql/finance-native-role.sql`): it never uses, and refuses to run as, the role that
reads another database's `raw_transactions`. Only the vetted statements below are ever executed (bound
parameters only, no string building).

Rows come back in the SAME shape the bank feed's `raw_transactions` has (`provider`, `src_uid`,
`wealthfolio_account_id`, `transaction_id`, `date`, ...) so the views, the de-duplication and the transfer
pairing of `cashflow.py` read native data unchanged.
"""
from __future__ import annotations

from .. import pgslots

import abc
import copy
import os
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import json

from .model import Connection, FeedTransaction, HouseholdShare, Health, StoredAccount, StoredGoal


class StoreError(Exception):
    pass


class NativeStore(abc.ABC):
    @abc.abstractmethod
    async def ensure_schema(self) -> None: ...

    @abc.abstractmethod
    async def connections(self, person: Optional[str] = None) -> List[Connection]: ...

    @abc.abstractmethod
    async def save_connection(self, c: Connection) -> None: ...

    @abc.abstractmethod
    async def delete_connection(self, connection_id: str) -> None: ...

    @abc.abstractmethod
    async def accounts(self, person: Optional[str] = None) -> List[StoredAccount]: ...

    @abc.abstractmethod
    async def save_account(self, a: StoredAccount) -> None: ...

    @abc.abstractmethod
    async def set_balance(self, account_id: str, amount: float, as_of: Optional[date], manual: bool) -> None: ...

    @abc.abstractmethod
    async def add_transactions(self, account_id: str, source: str, rows: Sequence[FeedTransaction]) -> Tuple[int, int]:
        """Insert the movements that are not there yet. Returns (inserted, already_there)."""

    async def derived_twins(self, account_id: str, dal: date) -> List[Tuple[date, int, str]]:
        """(day, signed cents, folded text) of the rows the derive layer INSERTED (`raw:<id>` fingerprint) from `dal` on. The direct
        write uses it so that turning derive mode off never writes a second copy of a movement the ledger already put there.
        Best effort: a store without the derive columns answers []."""
        return []

    @abc.abstractmethod
    async def transactions(self, accounts: Sequence[str], dal: date, al: date) -> List[Dict[str, Any]]: ...

    @abc.abstractmethod
    async def freshness(self, accounts: Sequence[str]) -> List[Dict[str, Any]]: ...

    @abc.abstractmethod
    async def goals(self, person: str) -> List[StoredGoal]: ...

    @abc.abstractmethod
    async def save_goal(self, g: StoredGoal) -> None: ...

    @abc.abstractmethod
    async def health(self, accounts: Sequence[str]) -> List[Health]: ...

    @abc.abstractmethod
    async def save_health(self, h: Health) -> None: ...

    # ── household shares (SPEC §917) ────────────────────────────────────────
    @abc.abstractmethod
    async def household_shares(self, persons: Sequence[str]) -> List[HouseholdShare]: ...

    @abc.abstractmethod
    async def household_consent(self, person: str, include: bool) -> None:
        """Turn the person's sharing on or off. Off deletes the figures at once."""

    @abc.abstractmethod
    async def household_publish(self, share: HouseholdShare) -> None:
        """Store the person's figures; a person who has not consented is ignored (the statement is conditional)."""

    # ── the household's shared expenses (SPEC §920): ONE JSON document per household, optimistic version ─────────
    @abc.abstractmethod
    async def split_load(self, household_id: str) -> Tuple[Dict[str, Any], int]:
        """`(document, version)`; `({}, 0)` when the household never shared anything."""

    @abc.abstractmethod
    async def split_save(self, household_id: str, doc: Dict[str, Any], expected_version: int) -> bool:
        """Store `doc` if the stored version is still `expected_version`; False when somebody wrote in between."""


DERIVED_PREFIX = "raw:"                 # fingerprint namespace of derive.py (`raw:<raw_id>`)


def _twin_cents(amount: Any) -> int:
    from decimal import Decimal
    return int((Decimal(str(amount)) * 100).to_integral_value())


def _twin_text(text: str) -> str:
    """The ledger's own normalised description (`dedup.norm_desc`): the key the raw ledger matched the movement on, so a bank that
    words a line a little differently from the history import (or adds a date or a card mask) is still the same movement."""
    from . import dedup
    return dedup.norm_desc(text or "")


async def drop_derived_twins(store: "NativeStore", account_id: str, rows: Sequence[FeedTransaction],
                             held: Optional[List[FeedTransaction]] = None) -> List[FeedTransaction]:
    """The rows of a direct write that are NOT already in the store as a derived (`raw:<id>`) copy. Canonical key: day, signed cents,
    the ledger's normalised text, as a multiset: two identical coffees against one derived copy leave one to write. A row whose text is
    only SIMILAR (the ledger's «ask» band, same day and amount, one derived copy left over) is the ledger's `doubtful` case: it is not
    copied silently, it goes to `held` (when given) for a person to decide. `rows` carry their fingerprints already."""
    from . import dedup
    rows = list(rows)
    if not rows:
        return rows
    twins = Counter(await store.derived_twins(account_id, min(t.booked_at for t in rows)))
    if not twins:
        return rows
    have = {r["transaction_id"] for r in await store.transactions([account_id], min(t.booked_at for t in rows), max(t.booked_at for t in rows))}
    key = lambda t: (t.booked_at, _twin_cents(round(t.amount, 2)), _twin_text(t.description or t.counterparty))  # noqa: E731
    fresh = [t for t in rows if t.fingerprint not in have]          # its own copy stored: the store ignores it, and it must not use up a twin
    claimed: set = set()
    for t in fresh:                                                  # strict tier first: a similar line never takes an exact line's twin
        k = key(t)
        if twins.get(k, 0) > 0:
            twins[k] -= 1
            claimed.add(id(t))
    for t in fresh:
        if id(t) in claimed:
            continue
        day, cents, text = key(t)
        best = max(((dedup.similarity(text, k[2]), k) for k, n in twins.items() if n > 0 and k[0] == day and k[1] == cents),
                   default=None, key=lambda x: x[0])
        if best and best[0] >= dedup.ASK_SCORE and held is not None:
            twins[best[1]] -= 1
            claimed.add(id(t))
            held.append(t)
    return [t for t in rows if id(t) not in claimed]


def raw_row(account_id: str, source: str, t: FeedTransaction) -> Dict[str, Any]:
    return {"provider": source, "src_uid": t.account_uid, "wealthfolio_account_id": account_id,
            "transaction_id": t.fingerprint, "date": t.booked_at, "amount": round(t.amount, 2),
            "currency": t.currency, "description": t.description or t.counterparty, "kind": t.kind}


# ── memory ──────────────────────────────────────────────────────────────────

class MemoryStore(NativeStore):
    def __init__(self) -> None:
        self._connections: Dict[str, Connection] = {}
        self._accounts: Dict[str, StoredAccount] = {}
        self._tx: Dict[str, Dict[str, Dict[str, Any]]] = {}        # account -> fingerprint -> row
        self._goals: Dict[str, StoredGoal] = {}
        self._health: Dict[str, Health] = {}
        self._shares: Dict[str, HouseholdShare] = {}
        self._split: Dict[str, Tuple[Dict[str, Any], int]] = {}
        self.schema_ensured = 0

    async def ensure_schema(self) -> None:
        self.schema_ensured += 1

    async def connections(self, person: Optional[str] = None) -> List[Connection]:
        return [c for c in self._connections.values() if person is None or c.person == person]

    async def save_connection(self, c: Connection) -> None:
        self._connections[c.id] = c

    async def delete_connection(self, connection_id: str) -> None:
        self._connections.pop(connection_id, None)

    async def accounts(self, person: Optional[str] = None) -> List[StoredAccount]:
        return [a for a in self._accounts.values()
                if person is None or a.person == person or person.lower() in {t.lower() for t in a.titolari}]

    async def save_account(self, a: StoredAccount) -> None:
        self._accounts[a.id] = a

    async def set_balance(self, account_id: str, amount: float, as_of: Optional[date], manual: bool) -> None:
        a = self._accounts.get(account_id)
        if a is None:
            raise StoreError("unknown account")
        a.balance, a.balance_at, a.manual = round(amount, 2), as_of, manual

    async def derived_twins(self, account_id: str, dal: date) -> List[Tuple[date, int, str]]:
        return [(r["date"], _twin_cents(r["amount"]), _twin_text(r["description"])) for fp, r in self._tx.get(account_id, {}).items()
                if fp.startswith(DERIVED_PREFIX) and r["date"] >= dal]

    async def add_transactions(self, account_id: str, source: str, rows: Sequence[FeedTransaction]) -> Tuple[int, int]:
        if account_id not in self._accounts:
            raise StoreError("unknown account")
        book = self._tx.setdefault(account_id, {})
        new = dup = 0
        for t in rows:
            if not t.fingerprint:
                raise StoreError("a movement without fingerprint")
            if t.fingerprint in book:
                dup += 1
                continue
            book[t.fingerprint] = raw_row(account_id, source, t)
            new += 1
        return new, dup

    async def transactions(self, accounts: Sequence[str], dal: date, al: date) -> List[Dict[str, Any]]:
        out = [dict(r) for a in accounts for r in self._tx.get(a, {}).values() if dal <= r["date"] <= al]
        return sorted(out, key=lambda r: (r["date"], r["transaction_id"]))

    async def freshness(self, accounts: Sequence[str]) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for a in accounts:
            groups: Dict[tuple, Dict[str, Any]] = {}
            for r in self._tx.get(a, {}).values():
                g = groups.setdefault((r["provider"], r["src_uid"]), {
                    "wealthfolio_account_id": a, "provider": r["provider"], "src_uid": r["src_uid"], "n": 0,
                    "first": r["date"], "last": r["date"], "imported": None})
                g["n"] += 1
                g["first"], g["last"] = min(g["first"], r["date"]), max(g["last"], r["date"])
            out.extend(groups.values())
        return out

    async def goals(self, person: str) -> List[StoredGoal]:
        return [g for g in self._goals.values() if g.person == person]

    async def save_goal(self, g: StoredGoal) -> None:
        self._goals[g.id] = g

    async def health(self, accounts: Sequence[str]) -> List[Health]:
        return [self._health[a] for a in accounts if a in self._health]

    async def save_health(self, h: Health) -> None:
        self._health[h.account_id] = h

    async def household_shares(self, persons: Sequence[str]) -> List[HouseholdShare]:
        return [copy.deepcopy(self._shares[p]) for p in persons if p in self._shares]

    async def household_consent(self, person: str, include: bool) -> None:
        self._shares[person] = HouseholdShare(person=person, include=bool(include))      # on or off: figures start over

    async def household_publish(self, share: HouseholdShare) -> None:
        cur = self._shares.get(share.person)
        if cur is None or not cur.include:
            return
        share.include = True
        self._shares[share.person] = copy.deepcopy(share)

    async def split_load(self, household_id: str) -> Tuple[Dict[str, Any], int]:
        doc, v = self._split.get(household_id, ({}, 0))
        return copy.deepcopy(doc), v

    async def split_save(self, household_id: str, doc: Dict[str, Any], expected_version: int) -> bool:
        if self._split.get(household_id, ({}, 0))[1] != expected_version:
            return False
        self._split[household_id] = (copy.deepcopy(doc), expected_version + 1)
        return True


# ── Postgres ────────────────────────────────────────────────────────────────

SQL_CONNECTIONS = ("SELECT id, person, provider, institution_id, institution_name, consent_expires_at, state, "
                   "last_ok_at, last_error FROM finance.connection WHERE (%(person)s::text IS NULL OR person = %(person)s) "
                   "ORDER BY created_at, id")
SQL_SAVE_CONNECTION = (
    "INSERT INTO finance.connection (id, person, provider, institution_id, institution_name, consent_expires_at, "
    "state, last_ok_at, last_error) VALUES (%(id)s, %(person)s, %(provider)s, %(institution_id)s, %(institution_name)s, "
    "%(consent_expires_at)s, %(state)s, %(last_ok_at)s, %(last_error)s) ON CONFLICT (id) DO UPDATE SET "
    "institution_id = EXCLUDED.institution_id, institution_name = EXCLUDED.institution_name, "
    "consent_expires_at = EXCLUDED.consent_expires_at, state = EXCLUDED.state, last_ok_at = EXCLUDED.last_ok_at, "
    "last_error = EXCLUDED.last_error")
SQL_DELETE_CONNECTION = "DELETE FROM finance.connection WHERE id = %(id)s"
SQL_ACCOUNTS = ("SELECT id, person, name, kind, currency, tipo, titolari, coalesce(connection_id, '') AS connection_id, "
                "source_uid, mask, institution, balance, balance_at, manual, active FROM finance.account "
                "WHERE (%(person)s::text IS NULL OR person = %(person)s OR lower(%(person)s) = ANY(titolari)) "
                "ORDER BY created_at, id")
SQL_SAVE_ACCOUNT = (
    "INSERT INTO finance.account (id, person, name, kind, currency, tipo, titolari, connection_id, source_uid, mask, "
    "institution, balance, balance_at, manual, active) VALUES (%(id)s, %(person)s, %(name)s, %(kind)s, %(currency)s, "
    "%(tipo)s, %(titolari)s, %(connection_id)s, %(source_uid)s, %(mask)s, %(institution)s, %(balance)s, %(balance_at)s, "
    "%(manual)s, %(active)s) ON CONFLICT (id) DO UPDATE SET name = EXCLUDED.name, kind = EXCLUDED.kind, "
    "currency = EXCLUDED.currency, tipo = EXCLUDED.tipo, titolari = EXCLUDED.titolari, mask = EXCLUDED.mask, "
    "institution = EXCLUDED.institution, active = EXCLUDED.active")
SQL_SET_BALANCE = ("UPDATE finance.account SET balance = %(amount)s, balance_at = %(as_of)s, manual = %(manual)s "
                   "WHERE id = %(id)s")
SQL_ADD_TX = (
    "INSERT INTO finance.transaction (account_id, booked_at, amount, currency, counterparty, description, kind, source, "
    "source_uid, fingerprint) VALUES (%(account_id)s, %(booked_at)s, %(amount)s, %(currency)s, %(counterparty)s, "
    "%(description)s, %(kind)s, %(source)s, %(source_uid)s, %(fingerprint)s) ON CONFLICT (account_id, fingerprint) DO NOTHING")
SQL_DERIVED_TWINS = (
    "SELECT booked_at AS day, amount, coalesce(nullif(description, ''), counterparty) AS text FROM finance.transaction "
    "WHERE account_id = %(account_id)s AND booked_at >= %(dal)s AND fingerprint LIKE 'raw:%%'")
SQL_TRANSACTIONS = (
    "SELECT source AS provider, source_uid AS src_uid, account_id AS wealthfolio_account_id, fingerprint AS transaction_id, "
    "booked_at AS date, amount, currency, coalesce(nullif(description, ''), counterparty) AS description, kind "
    "FROM finance.transaction WHERE account_id = ANY(%(accounts)s) AND booked_at >= %(dal)s AND booked_at <= %(al)s "
    "ORDER BY booked_at, fingerprint")
SQL_FRESHNESS = (
    "SELECT account_id AS wealthfolio_account_id, source AS provider, source_uid AS src_uid, count(*) AS n, "
    "min(booked_at) AS first, max(booked_at) AS last, max(imported_at) AS imported FROM finance.transaction "
    "WHERE account_id = ANY(%(accounts)s) GROUP BY 1, 2, 3 ORDER BY 1, 5")
SQL_GOALS = ("SELECT g.id, g.person, g.name, g.target_amount, g.target_date, g.started_at, g.achieved, "
             "coalesce(array_agg(a.account_id) FILTER (WHERE a.account_id IS NOT NULL), '{}') AS account_ids "
             "FROM finance.goal g LEFT JOIN finance.goal_account a ON a.goal_id = g.id WHERE g.person = %(person)s "
             "GROUP BY g.id ORDER BY g.id")
SQL_SAVE_GOAL = (
    "INSERT INTO finance.goal (id, scope, person, name, target_amount, target_date, started_at, achieved) VALUES "
    "(%(id)s, %(scope)s, %(person)s, %(name)s, %(target)s, %(target_date)s, %(started)s, %(achieved)s) "
    "ON CONFLICT (id) DO UPDATE SET name = EXCLUDED.name, target_amount = EXCLUDED.target_amount, "
    "target_date = EXCLUDED.target_date, started_at = EXCLUDED.started_at, achieved = EXCLUDED.achieved")
SQL_CLEAR_GOAL_ACCOUNTS = "DELETE FROM finance.goal_account WHERE goal_id = %(id)s"
SQL_ADD_GOAL_ACCOUNT = ("INSERT INTO finance.goal_account (goal_id, account_id) VALUES (%(id)s, %(account_id)s) "
                        "ON CONFLICT DO NOTHING")
SQL_HEALTH = ("SELECT account_id, last_data_at, last_ok_at, consent_expires_at, state, note FROM finance.data_health "
              "WHERE account_id = ANY(%(accounts)s)")
SQL_SAVE_HEALTH = (
    "INSERT INTO finance.data_health (account_id, last_data_at, last_ok_at, consent_expires_at, state, note) VALUES "
    "(%(account_id)s, %(last_data_at)s, %(last_ok_at)s, %(consent_expires_at)s, %(state)s, %(note)s) "
    "ON CONFLICT (account_id) DO UPDATE SET last_data_at = EXCLUDED.last_data_at, last_ok_at = EXCLUDED.last_ok_at, "
    "consent_expires_at = EXCLUDED.consent_expires_at, state = EXCLUDED.state, note = EXCLUDED.note")
SQL_SHARES = ("SELECT person, include_assets, as_of, currency, assets, liabilities, financial, joint "
              "FROM finance.household_share WHERE person = ANY(%(persons)s)")
SQL_SHARE_CONSENT = (
    "INSERT INTO finance.household_share (person, include_assets) VALUES (%(person)s, %(include)s) "
    "ON CONFLICT (person) DO UPDATE SET include_assets = EXCLUDED.include_assets, as_of = NULL, assets = 0, "
    "liabilities = 0, financial = 0, joint = '[]'::jsonb, updated_at = now()")
SQL_SHARE_PUBLISH = (
    "UPDATE finance.household_share SET as_of = %(as_of)s, currency = %(currency)s, assets = %(assets)s, "
    "liabilities = %(liabilities)s, financial = %(financial)s, joint = %(joint)s::jsonb, updated_at = now() "
    "WHERE person = %(person)s AND include_assets")
SQL_SPLIT_GET = "SELECT doc, version FROM finance.household_split WHERE household_id = %(hid)s"
SQL_SPLIT_FIRST = ("INSERT INTO finance.household_split (household_id, doc, version) VALUES (%(hid)s, %(doc)s::jsonb, 1) "
                   "ON CONFLICT (household_id) DO NOTHING RETURNING version")
SQL_SPLIT_PUT = ("UPDATE finance.household_split SET doc = %(doc)s::jsonb, version = version + 1, updated_at = now() "
                 "WHERE household_id = %(hid)s AND version = %(expected)s RETURNING version")
SQL_ROLE_CHECK = ("SELECT r.rolsuper, has_schema_privilege(current_user, 'finance', 'CREATE') AS can_create FROM pg_roles r "
                  "WHERE r.rolname = current_user")
SCHEMA_FILE = Path(__file__).with_name("schema.sql")
STATEMENTS = (SQL_CONNECTIONS, SQL_SAVE_CONNECTION, SQL_DELETE_CONNECTION, SQL_ACCOUNTS, SQL_SAVE_ACCOUNT, SQL_SET_BALANCE, SQL_ADD_TX,
              SQL_DERIVED_TWINS, SQL_TRANSACTIONS, SQL_FRESHNESS, SQL_GOALS, SQL_SAVE_GOAL, SQL_CLEAR_GOAL_ACCOUNTS, SQL_ADD_GOAL_ACCOUNT,
              SQL_HEALTH, SQL_SAVE_HEALTH, SQL_SHARES, SQL_SHARE_CONSENT, SQL_SHARE_PUBLISH,
              SQL_SPLIT_GET, SQL_SPLIT_FIRST, SQL_SPLIT_PUT)


def portfolio_schema_files(env: Optional[Dict[str, str]] = None) -> List[Path]:
    """The portfolio schema files (SPEC 942, applied in this order, each idempotent), or none while `FINANCE_PORTFOLIO_ENABLED` (which
    needs `FINANCE_NATIVE_ENABLED`) is off: with the flag off `ensure_schema` runs exactly the statements it always ran. Imported here
    because the portfolio package imports this module."""
    from .portfolio.store import SCHEMA_PORTFOLIO_FILE, SCHEMA_SCALE_FILE, portfolio_enabled
    from .portfolio.switch import SCHEMA_SWITCH_FILE
    return [SCHEMA_PORTFOLIO_FILE, SCHEMA_SCALE_FILE, SCHEMA_SWITCH_FILE] if portfolio_enabled(env) else []


CONN_OPTIONS = "-c statement_timeout=30000 -c idle_in_transaction_session_timeout=30000"


def dsn_from_env(env: Optional[Dict[str, str]] = None) -> str:
    env = os.environ if env is None else env
    path = (env.get("FINANCE_NATIVE_PG_DSN_FILE") or "").strip()
    if path:
        try:
            with open(path, encoding="utf-8") as fh:
                return fh.read().strip()
        except OSError:
            return ""
    return (env.get("FINANCE_NATIVE_PG_DSN") or "").strip()


def plan_schema_files(env: Optional[Dict[str, str]] = None) -> List[Path]:
    """The plan schema files (SPEC 943.4, one per slice, each additive and idempotent), or none while `FINANCE_PLAN_ENABLED` (which needs
    the native store and the view) is off: with the flag off `ensure_schema` runs exactly the statements it always ran."""
    from ..plan import flags
    base = Path(__file__).with_name("schema.sql").parent
    names = ("schema_plan_b1.sql", "schema_plan_b2.sql", "schema_plan_b3.sql", "schema_plan_b4.sql", "schema_plan_cf0.sql", "schema_plan_cf1.sql", "schema_plan_cf1b.sql", "schema_plan_cf3.sql", "schema_plan_cf4.sql", "schema_plan_cf5.sql", "schema_plan_cf13.sql", "schema_plan_cf5b.sql", "schema_plan_cf7.sql", "schema_plan_cf14.sql", "schema_plan_cf14b.sql", "schema_plan_cf16.sql", "schema_plan_income_review.sql")
    return [base / n for n in names if (base / n).exists()] if flags.master(env) else []


class PgStore(NativeStore):
    """Postgres through psycopg 3 (imported lazily: the tests never need it)."""

    def __init__(self, dsn: str):
        self.dsn = dsn
        self._checked = False

    async def _connect(self):
        if not self.dsn:
            raise StoreError("FINANCE_NATIVE_PG_DSN is not set: the native store is not available")
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError as e:  # pragma: no cover - in requirements.txt
            raise StoreError("psycopg is missing") from e
        try:
            return await pgslots.connect(self.dsn, options=CONN_OPTIONS, connect_timeout=8,
                                                         row_factory=dict_row)
        except Exception as e:  # noqa: BLE001 - never echo the DSN
            raise StoreError(f"the native store is not reachable ({type(e).__name__})") from None

    async def _run(self, steps: Sequence[Tuple[str, Any]], fetch: bool = False) -> List[Dict[str, Any]]:
        """Run vetted statements in ONE transaction. `steps` = (statement, params or list of params)."""
        for sql, _ in steps:
            if sql not in STATEMENTS:
                raise StoreError("statement not allowed")
        conn = await self._connect()
        try:
            async with conn.cursor() as cur:
                if not self._checked:
                    await cur.execute(SQL_ROLE_CHECK)
                    row = await cur.fetchone() or {}
                    if row.get("rolsuper"):
                        raise StoreError("the native store role is a superuser: refused (sql/finance-native-role.sql)")
                    self._checked = True
                rows: List[Dict[str, Any]] = []
                for sql, params in steps:
                    if isinstance(params, list):
                        for p in params:
                            await cur.execute(sql, p)
                    else:
                        await cur.execute(sql, params)
                    if fetch:
                        rows = list(await cur.fetchall())
            await conn.commit()
            return rows
        except StoreError:
            await conn.rollback()
            raise
        except Exception as e:  # noqa: BLE001
            await conn.rollback()
            raise StoreError(f"native store query failed ({type(e).__name__})") from None
        finally:
            await conn.close()

    async def ensure_schema(self) -> None:
        conn = await self._connect()
        try:
            async with conn.cursor() as cur:
                await cur.execute(SCHEMA_FILE.read_text(encoding="utf-8"))
                for extra in plan_schema_files():                  # SPEC 943: only with FINANCE_PLAN_ENABLED, after the base schema
                    await cur.execute(extra.read_text(encoding="utf-8"))
                for extra in portfolio_schema_files():           # SPEC 942: only with FINANCE_PORTFOLIO_ENABLED, after the base schema
                    await cur.execute(extra.read_text(encoding="utf-8"))
            await conn.commit()
        except Exception as e:  # noqa: BLE001
            await conn.rollback()
            raise StoreError(f"could not create the finance schema ({type(e).__name__})") from None
        finally:
            await conn.close()

    async def connections(self, person: Optional[str] = None) -> List[Connection]:
        rows = await self._run([(SQL_CONNECTIONS, {"person": person})], fetch=True)
        return [Connection(id=r["id"], provider=r["provider"], institution_id=r["institution_id"],
                           institution_name=r["institution_name"], person=r["person"],
                           consent_expires_at=r["consent_expires_at"], state=r["state"], last_ok_at=r["last_ok_at"],
                           last_error=r["last_error"]) for r in rows]

    async def save_connection(self, c: Connection) -> None:
        await self._run([(SQL_SAVE_CONNECTION, {
            "id": c.id, "person": c.person, "provider": c.provider, "institution_id": c.institution_id,
            "institution_name": c.institution_name, "consent_expires_at": c.consent_expires_at, "state": c.state,
            "last_ok_at": c.last_ok_at, "last_error": c.last_error})])

    async def delete_connection(self, connection_id: str) -> None:
        await self._run([(SQL_DELETE_CONNECTION, {"id": connection_id})])

    async def accounts(self, person: Optional[str] = None) -> List[StoredAccount]:
        rows = await self._run([(SQL_ACCOUNTS, {"person": person})], fetch=True)
        return [StoredAccount(id=r["id"], person=r["person"], name=r["name"], kind=r["kind"], currency=r["currency"].strip(),
                              tipo=r["tipo"], titolari=tuple(r["titolari"] or ()), connection_id=r["connection_id"],
                              source_uid=r["source_uid"], mask=r["mask"], institution=r["institution"],
                              balance=None if r["balance"] is None else float(r["balance"]), balance_at=r["balance_at"],
                              manual=r["manual"], active=r["active"]) for r in rows]

    async def save_account(self, a: StoredAccount) -> None:
        await self._run([(SQL_SAVE_ACCOUNT, {
            "id": a.id, "person": a.person, "name": a.name, "kind": a.kind, "currency": a.currency, "tipo": a.tipo,
            "titolari": [t.lower() for t in a.titolari], "connection_id": a.connection_id or None,
            "source_uid": a.source_uid, "mask": a.mask, "institution": a.institution, "balance": a.balance,
            "balance_at": a.balance_at, "manual": a.manual, "active": a.active})])

    async def set_balance(self, account_id: str, amount: float, as_of: Optional[date], manual: bool) -> None:
        await self._run([(SQL_SET_BALANCE, {"id": account_id, "amount": round(amount, 2), "as_of": as_of,
                                            "manual": manual})])

    async def derived_twins(self, account_id: str, dal: date) -> List[Tuple[date, int, str]]:
        try:
            rs = await self._run([(SQL_DERIVED_TWINS, {"account_id": account_id, "dal": dal})], fetch=True)
        except StoreError:
            return []
        return [(r["day"], _twin_cents(r["amount"]), _twin_text(r["text"])) for r in rs]

    async def add_transactions(self, account_id: str, source: str, rows: Sequence[FeedTransaction]) -> Tuple[int, int]:
        if not rows:
            return 0, 0
        conn = await self._connect()
        new = 0
        try:
            async with conn.cursor() as cur:
                for t in rows:
                    if not t.fingerprint:
                        raise StoreError("a movement without fingerprint")
                    await cur.execute(SQL_ADD_TX, {
                        "account_id": account_id, "booked_at": t.booked_at, "amount": round(t.amount, 2),
                        "currency": t.currency, "counterparty": t.counterparty, "description": t.description,
                        "kind": t.kind, "source": source, "source_uid": t.account_uid, "fingerprint": t.fingerprint})
                    new += cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0
            await conn.commit()
        except StoreError:
            await conn.rollback()
            raise
        except Exception as e:  # noqa: BLE001
            await conn.rollback()
            raise StoreError(f"native store insert failed ({type(e).__name__})") from None
        finally:
            await conn.close()
        return new, len(rows) - new

    async def transactions(self, accounts: Sequence[str], dal: date, al: date) -> List[Dict[str, Any]]:
        if not accounts:
            return []
        rows = await self._run([(SQL_TRANSACTIONS, {"accounts": list(accounts), "dal": dal, "al": al})], fetch=True)
        for r in rows:
            r["amount"] = float(r["amount"])
        return rows

    async def freshness(self, accounts: Sequence[str]) -> List[Dict[str, Any]]:
        if not accounts:
            return []
        return await self._run([(SQL_FRESHNESS, {"accounts": list(accounts)})], fetch=True)

    async def goals(self, person: str) -> List[StoredGoal]:
        rows = await self._run([(SQL_GOALS, {"person": person})], fetch=True)
        return [StoredGoal(id=r["id"], person=r["person"], name=r["name"], target=float(r["target_amount"]),
                           target_date=r["target_date"], started=r["started_at"], achieved=r["achieved"],
                           account_ids=list(r["account_ids"] or [])) for r in rows]

    async def save_goal(self, g: StoredGoal) -> None:
        steps: List[Tuple[str, Any]] = [
            (SQL_SAVE_GOAL, {"id": g.id, "scope": "person:" + g.person, "person": g.person, "name": g.name,
                             "target": g.target, "target_date": g.target_date, "started": g.started,
                             "achieved": g.achieved}),
            (SQL_CLEAR_GOAL_ACCOUNTS, {"id": g.id})]
        if g.account_ids:
            steps.append((SQL_ADD_GOAL_ACCOUNT, [{"id": g.id, "account_id": a} for a in g.account_ids]))
        await self._run(steps)

    async def health(self, accounts: Sequence[str]) -> List[Health]:
        if not accounts:
            return []
        rows = await self._run([(SQL_HEALTH, {"accounts": list(accounts)})], fetch=True)
        return [Health(account_id=r["account_id"], last_data_at=r["last_data_at"], last_ok_at=r["last_ok_at"],
                       consent_expires_at=r["consent_expires_at"], state=r["state"], note=r["note"]) for r in rows]

    async def save_health(self, h: Health) -> None:
        await self._run([(SQL_SAVE_HEALTH, {"account_id": h.account_id, "last_data_at": h.last_data_at,
                                            "last_ok_at": h.last_ok_at, "consent_expires_at": h.consent_expires_at,
                                            "state": h.state, "note": h.note})])

    async def household_shares(self, persons: Sequence[str]) -> List[HouseholdShare]:
        if not persons:
            return []
        rows = await self._run([(SQL_SHARES, {"persons": list(persons)})], fetch=True)
        out = []
        for r in rows:
            joint = r["joint"]
            out.append(HouseholdShare(person=r["person"], include=bool(r["include_assets"]), as_of=r["as_of"],
                                      currency=str(r["currency"]).strip(), assets=float(r["assets"]),
                                      liabilities=float(r["liabilities"]), financial=float(r["financial"]),
                                      joint=json.loads(joint) if isinstance(joint, str) else list(joint or [])))
        return out

    async def household_consent(self, person: str, include: bool) -> None:
        await self._run([(SQL_SHARE_CONSENT, {"person": person, "include": bool(include)})])

    async def household_publish(self, share: HouseholdShare) -> None:
        await self._run([(SQL_SHARE_PUBLISH, {
            "person": share.person, "as_of": share.as_of, "currency": share.currency[:3], "assets": round(share.assets, 2),
            "liabilities": round(share.liabilities, 2), "financial": round(share.financial, 2),
            "joint": json.dumps(share.joint)})])

    async def split_load(self, household_id: str) -> Tuple[Dict[str, Any], int]:
        rows = await self._run([(SQL_SPLIT_GET, {"hid": household_id})], fetch=True)
        if not rows:
            return {}, 0
        d = rows[0]["doc"]
        return (json.loads(d) if isinstance(d, str) else dict(d or {})), int(rows[0]["version"])

    async def split_save(self, household_id: str, doc: Dict[str, Any], expected_version: int) -> bool:
        body = json.dumps(doc, ensure_ascii=False, sort_keys=True)
        if expected_version == 0:
            rows = await self._run([(SQL_SPLIT_FIRST, {"hid": household_id, "doc": body})], fetch=True)
        else:
            rows = await self._run([(SQL_SPLIT_PUT, {"hid": household_id, "doc": body, "expected": expected_version})], fetch=True)
        return bool(rows)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)
