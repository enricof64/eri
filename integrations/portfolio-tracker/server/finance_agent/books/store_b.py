# SPDX-License-Identifier: MPL-2.0
"""Slice B store: the category tree and the audit of classification runs. Memory and Postgres twins; EVERY method takes the person."""
from __future__ import annotations

import abc
import hashlib
import json
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..native.store import StoreError
from ..plan.pg import PgBase, stmt
from . import registry


@dataclass(frozen=True)
class Cat:
    name: str
    parent: Optional[str] = None
    kind: str = "expense"
    position: int = 0
    archived: bool = False


@dataclass(frozen=True)
class Run:
    id: int
    at: str
    engine: str
    days: int
    examined: int
    matched: int
    suggested: int
    model_calls: int


class CategoryStore(abc.ABC):
    @abc.abstractmethod
    async def ensure_schema(self) -> None: ...

    @abc.abstractmethod
    async def categories(self, person: str) -> List[Cat]: ...

    @abc.abstractmethod
    async def put(self, person: str, c: Cat) -> Cat:
        """Insert or replace the person's category of that name (names are unique ignoring case)."""

    @abc.abstractmethod
    async def add_run(self, person: str, engine: str, days: int, examined: int, matched: int, suggested: int, model_calls: int) -> int: ...

    @abc.abstractmethod
    async def last_run(self, person: str) -> Optional[Run]: ...

    @abc.abstractmethod
    async def replace_matches(self, person: str, run_id: int, rows: Sequence[Tuple[str, int, str]]) -> None:
        """Upsert the last application per movement: `(tx_id, rule_id, category)`."""

    @abc.abstractmethod
    async def match_counts(self, person: str) -> Dict[int, int]:
        """{rule id: movements it matched in the last runs}."""

    @abc.abstractmethod
    async def auto_put(self, person: str, tx_id: str, category: str, confidence: float, reason: str) -> None:
        """Remember that `category` was applied by the machine (state `applied`); replaces an older row of that movement."""

    @abc.abstractmethod
    async def autos(self, person: str, state: str = "applied") -> List[Dict[str, Any]]: ...

    @abc.abstractmethod
    async def auto_row(self, person: str, tx_id: str) -> Optional[Dict[str, Any]]: ...

    @abc.abstractmethod
    async def auto_set_state(self, person: str, tx_id: str, state: str) -> None: ...

    async def rev(self, person: str, names: Sequence[str] = ()) -> str:
        want = {n.lower() for n in names}
        rows = [[c.name, c.parent, c.archived, c.kind] for c in await self.categories(person) if not want or c.name.lower() in want or (c.parent or "").lower() in want]
        return hashlib.sha256(json.dumps([rows, sorted(want)]).encode()).hexdigest()[:16]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class MemoryCategories(CategoryStore):
    def __init__(self) -> None:
        self._cats: Dict[str, Dict[str, Cat]] = {}
        self._runs: Dict[str, List[Run]] = {}
        self._match: Dict[str, Dict[str, Tuple[int, str, int]]] = {}
        self._auto: Dict[str, Dict[str, Dict[str, Any]]] = {}
        self._n = 0

    async def ensure_schema(self) -> None:
        return None

    async def categories(self, person: str) -> List[Cat]:
        return sorted(self._cats.get(person, {}).values(), key=lambda c: (c.position, c.name.lower()))

    async def put(self, person: str, c: Cat) -> Cat:
        rows = self._cats.setdefault(person, {})
        for k in list(rows):
            if k.lower() == c.name.lower() and k != c.name:
                raise StoreError("a category of that name exists (names ignore case)")
        rows[c.name] = c
        return c

    async def add_run(self, person, engine, days, examined, matched, suggested, model_calls) -> int:
        self._n += 1
        self._runs.setdefault(person, []).append(Run(self._n, _now(), engine, days, examined, matched, suggested, model_calls))
        return self._n

    async def last_run(self, person: str) -> Optional[Run]:
        r = self._runs.get(person, [])
        return r[-1] if r else None

    async def replace_matches(self, person, run_id, rows) -> None:
        d = self._match.setdefault(person, {})
        for tx, rule, cat in rows:
            d[tx] = (rule, cat, run_id)

    async def match_counts(self, person: str) -> Dict[int, int]:
        out: Dict[int, int] = {}
        for rule, _c, _r in self._match.get(person, {}).values():
            out[rule] = out.get(rule, 0) + 1
        return out

    async def auto_put(self, person, tx_id, category, confidence, reason) -> None:
        self._auto.setdefault(person, {})[tx_id] = {"tx_id": tx_id, "category": category, "confidence": float(confidence),
                                                    "reason": reason[:200], "state": "applied", "at": _now()}

    async def autos(self, person, state="applied") -> List[Dict[str, Any]]:
        return [dict(v) for v in self._auto.get(person, {}).values() if v["state"] == state]

    async def auto_row(self, person, tx_id) -> Optional[Dict[str, Any]]:
        v = self._auto.get(person, {}).get(tx_id)
        return None if v is None else dict(v)

    async def auto_set_state(self, person, tx_id, state) -> None:
        if tx_id in self._auto.get(person, {}):
            self._auto[person][tx_id]["state"] = state


SQL_CATS = stmt("SELECT name, parent, kind, position, archived FROM finance.category WHERE person = %(person)s ORDER BY position, lower(name)")
SQL_PUT = stmt("INSERT INTO finance.category (person, name, parent, kind, position, archived) VALUES (%(person)s, %(name)s, %(parent)s, %(kind)s, "
               "%(position)s, %(archived)s) ON CONFLICT (person, name) DO UPDATE SET parent = EXCLUDED.parent, kind = EXCLUDED.kind, "
               "position = EXCLUDED.position, archived = EXCLUDED.archived")
SQL_RUN = stmt("INSERT INTO finance.classification_run (person, engine, days, examined, matched, suggested, model_calls) VALUES (%(person)s, %(engine)s, "
               "%(days)s, %(examined)s, %(matched)s, %(suggested)s, %(model_calls)s) RETURNING id")
SQL_LAST = stmt("SELECT id, at::text AS at, engine, days, examined, matched, suggested, model_calls FROM finance.classification_run "
                "WHERE person = %(person)s ORDER BY id DESC LIMIT 1")
SQL_MATCH = stmt("INSERT INTO finance.rule_match (person, tx_id, rule_id, category, run_id) VALUES (%(person)s, %(tx)s, %(rule)s, %(category)s, %(run)s) "
                 "ON CONFLICT (person, tx_id) DO UPDATE SET rule_id = EXCLUDED.rule_id, category = EXCLUDED.category, run_id = EXCLUDED.run_id")
SQL_COUNTS = stmt("SELECT rule_id, count(*)::int AS n FROM finance.rule_match WHERE person = %(person)s GROUP BY rule_id")
SQL_AUTO_PUT = stmt("INSERT INTO finance.category_auto (person, tx_id, category, confidence, reason) VALUES (%(person)s, %(tx)s, %(category)s, "
                    "%(confidence)s, %(reason)s) ON CONFLICT (person, tx_id) DO UPDATE SET category = EXCLUDED.category, "
                    "confidence = EXCLUDED.confidence, reason = EXCLUDED.reason, state = 'applied', applied_at = now()")
SQL_AUTOS = stmt("SELECT tx_id, category, confidence::float8 AS confidence, reason, state, applied_at::text AS at FROM finance.category_auto "
                 "WHERE person = %(person)s AND state = %(state)s ORDER BY applied_at, tx_id")
SQL_AUTO_ROW = stmt("SELECT tx_id, category, confidence::float8 AS confidence, reason, state, applied_at::text AS at FROM finance.category_auto "
                    "WHERE person = %(person)s AND tx_id = %(tx)s")
SQL_AUTO_STATE = stmt("UPDATE finance.category_auto SET state = %(state)s WHERE person = %(person)s AND tx_id = %(tx)s")


class PgCategories(PgBase, CategoryStore):
    schema_files = ("schema_books_b.sql", "schema_books_learn.sql")

    async def categories(self, person: str) -> List[Cat]:
        return [Cat(r["name"], r["parent"], r["kind"], int(r["position"]), bool(r["archived"]))
                for r in await self._run([(SQL_CATS, {"person": person})], fetch=True)]

    async def put(self, person: str, c: Cat) -> Cat:
        try:
            await self._run([(SQL_PUT, {"person": person, "name": c.name, "parent": c.parent, "kind": c.kind, "position": c.position,
                                        "archived": c.archived})])
        except StoreError:
            raise StoreError("a category of that name exists (names ignore case)") from None
        return c

    async def add_run(self, person, engine, days, examined, matched, suggested, model_calls) -> int:
        rows = await self._run([(SQL_RUN, {"person": person, "engine": engine, "days": days, "examined": examined, "matched": matched,
                                           "suggested": suggested, "model_calls": model_calls})], fetch=True)
        return int(rows[0]["id"])

    async def last_run(self, person: str) -> Optional[Run]:
        rows = await self._run([(SQL_LAST, {"person": person})], fetch=True)
        r = rows[0] if rows else None
        return None if r is None else Run(int(r["id"]), r["at"], r["engine"], int(r["days"]), int(r["examined"]), int(r["matched"]),
                                           int(r["suggested"]), int(r["model_calls"]))

    async def replace_matches(self, person, run_id, rows) -> None:
        if rows:
            await self._run([(SQL_MATCH, {"person": person, "tx": t, "rule": r, "category": c, "run": run_id}) for t, r, c in rows])

    async def match_counts(self, person: str) -> Dict[int, int]:
        return {int(r["rule_id"]): int(r["n"]) for r in await self._run([(SQL_COUNTS, {"person": person})], fetch=True)}

    async def auto_put(self, person, tx_id, category, confidence, reason) -> None:
        await self._run([(SQL_AUTO_PUT, {"person": person, "tx": tx_id, "category": category, "confidence": confidence, "reason": reason[:200]})])

    async def autos(self, person, state="applied") -> List[Dict[str, Any]]:
        return [dict(r) for r in await self._run([(SQL_AUTOS, {"person": person, "state": state})], fetch=True)]

    async def auto_row(self, person, tx_id) -> Optional[Dict[str, Any]]:
        rows = await self._run([(SQL_AUTO_ROW, {"person": person, "tx": tx_id})], fetch=True)
        return dict(rows[0]) if rows else None

    async def auto_set_state(self, person, tx_id, state) -> None:
        await self._run([(SQL_AUTO_STATE, {"person": person, "tx": tx_id, "state": state})])


registry.register_store("categories", PgCategories)
