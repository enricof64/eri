# SPDX-License-Identifier: MPL-2.0
"""B1 store (SPEC 943.4): transfer links, learned/person rules, external own accounts and the account flags, in two implementations of
one interface. EVERY method takes the person and filters on it: one person never sees another's links or rules (a test)."""
from __future__ import annotations

import abc
import hashlib
import json
from dataclasses import replace
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..native.store import StoreError
from . import registry
from .pg import PgBase, stmt
from .transfers import Rule
from .types import Link, default_role

STATUSES = ("auto", "confirmed", "rejected", "undone", "stale")


class LinkStore(abc.ABC):
    @abc.abstractmethod
    async def ensure_schema(self) -> None: ...

    @abc.abstractmethod
    async def links(self, person: str, statuses: Optional[Sequence[str]] = None) -> List[Link]: ...

    @abc.abstractmethod
    async def save_link(self, person: str, l: Link) -> Link:
        """Insert, or update the row of the same (out, in) pair (a remembered rejection/undo can become live again). A transaction
        already in ANOTHER live link makes it raise `StoreError` (the partial unique indexes)."""

    @abc.abstractmethod
    async def set_status(self, person: str, link_id: int, status: str, decided_by: str) -> Optional[Link]: ...

    @abc.abstractmethod
    async def rules(self, person: str) -> List[Rule]: ...

    @abc.abstractmethod
    async def add_rule(self, person: str, r: Dict[str, Any], origin: str = "learned") -> Rule: ...

    @abc.abstractmethod
    async def delete_rule(self, person: str, rule_id: int) -> bool: ...

    @abc.abstractmethod
    async def set_review_only(self, person: str, rule_id: int, on: bool) -> None: ...

    @abc.abstractmethod
    async def externals(self, person: str) -> List[Dict[str, Any]]: ...

    @abc.abstractmethod
    async def add_external(self, person: str, label: str, kind: str = "other", wealthfolio_account_id: Optional[str] = None) -> int: ...

    @abc.abstractmethod
    async def account_flags(self, person: str) -> Dict[str, Tuple[bool, str]]:
        """{account id: (is_card, liquidity_role or '')} of the person's native accounts (empty in wrapper mode)."""

    async def rev(self, person: str, txs: Sequence[str] = (), link_ids: Sequence[int] = (), rule_ids: Sequence[int] = (),
                  rule_pairs: Sequence[Tuple[str, str]] = ()) -> str:
        """A revision scoped to WHAT AN OP TOUCHES (943.11): the state of the links that involve the given movements or link ids and of the
        given rules. Unrelated matcher runs never move it."""
        ts, ls, rs = set(txs), set(link_ids), set(rule_ids)
        rows = [[l.id, l.status] for l in await self.links(person) if l.id in ls or l.out_tx in ts or (l.in_tx and l.in_tx in ts)]
        rules = [[r.id, r.review_only] for r in await self.rules(person) if r.id in rs or (r.account_a, r.account_b) in set(rule_pairs)]
        return hashlib.sha256(json.dumps([rows, rules, sorted(ts), sorted(ls), sorted(rs)]).encode()).hexdigest()[:16]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class MemoryLinks(LinkStore):
    def __init__(self) -> None:
        self._links: Dict[str, Dict[int, Link]] = {}
        self._rules: Dict[str, Dict[int, Rule]] = {}
        self._ext: Dict[str, List[Dict[str, Any]]] = {}
        self.flags: Dict[str, Dict[str, Tuple[bool, str]]] = {}
        self._n = 0

    async def ensure_schema(self) -> None:
        return None

    def _id(self) -> int:
        self._n += 1
        return self._n

    async def links(self, person: str, statuses: Optional[Sequence[str]] = None) -> List[Link]:
        return [l for l in sorted(self._links.get(person, {}).values(), key=lambda x: x.id) if statuses is None or l.status in statuses]

    async def save_link(self, person: str, l: Link) -> Link:
        rows = self._links.setdefault(person, {})
        same = next((x for x in rows.values() if x.out_tx == l.out_tx and x.in_tx == l.in_tx and l.in_tx is not None), None)
        if l.status in ("auto", "confirmed"):
            for x in rows.values():
                if not x.live or (same is not None and x.id == same.id):
                    continue
                if x.out_tx == l.out_tx or (l.in_tx is not None and x.in_tx == l.in_tx):
                    raise StoreError("a transaction is in at most one live link")
        now = _now()
        new = replace(l, id=same.id if same else self._id(), person=person, created_at=same.created_at if same else now, decided_at=now)
        rows[new.id] = new
        return new

    async def set_status(self, person: str, link_id: int, status: str, decided_by: str) -> Optional[Link]:
        rows = self._links.get(person, {})
        cur = rows.get(link_id)
        if cur is None:
            return None
        if status in ("auto", "confirmed"):
            for x in rows.values():
                if x.live and x.id != cur.id and (x.out_tx == cur.out_tx or (cur.in_tx and x.in_tx == cur.in_tx)):
                    raise StoreError("a transaction is in at most one live link")
        rows[link_id] = replace(cur, status=status, decided_by=decided_by, decided_at=_now())
        return rows[link_id]

    async def rules(self, person: str) -> List[Rule]:
        return [r for _, r in sorted(self._rules.get(person, {}).items())]

    async def add_rule(self, person: str, r: Dict[str, Any], origin: str = "learned") -> Rule:
        rid = self._id()
        rule = Rule(rid, str(r["account_a"]), str(r["account_b"]), str(r.get("text_pattern") or ""), r.get("amount_cents"),
                    str(r.get("cadence") or ""), str(r.get("kind") or "internal"), False)
        self._rules.setdefault(person, {})[rid] = rule
        return rule

    async def delete_rule(self, person: str, rule_id: int) -> bool:
        return self._rules.get(person, {}).pop(rule_id, None) is not None

    async def set_review_only(self, person: str, rule_id: int, on: bool) -> None:
        r = self._rules.get(person, {}).get(rule_id)
        if r is not None:
            self._rules[person][rule_id] = replace(r, review_only=on)

    async def externals(self, person: str) -> List[Dict[str, Any]]:
        return [dict(e) for e in self._ext.get(person, [])]

    async def add_external(self, person: str, label: str, kind: str = "other", wealthfolio_account_id: Optional[str] = None) -> int:
        cur = self._ext.setdefault(person, [])
        for e in cur:
            if e["label"] == label:
                return e["id"]
        eid = self._id()
        cur.append({"id": eid, "label": label, "kind": kind, "wealthfolio_account_id": wealthfolio_account_id})
        return eid

    async def account_flags(self, person: str) -> Dict[str, Tuple[bool, str]]:
        return dict(self.flags.get(person, {}))


# ── Postgres ────────────────────────────────────────────────────────────────────────────────────────────────────────────

_COLS = ("id, person, out_tx, in_tx, counterpart_account, kind, status, score::float8 AS score, reason, amount_cents, out_account, "
         "in_account, out_day, in_day, fee_cents, fx_rate::float8 AS fx_rate, fx_cost_cents, decided_by, created_at::text AS created_at, "
         "decided_at::text AS decided_at")
SQL_LINKS = stmt(f"SELECT {_COLS} FROM finance.transfer_link WHERE person = %(person)s ORDER BY id")
SQL_LINKS_BY = stmt(f"SELECT {_COLS} FROM finance.transfer_link WHERE person = %(person)s AND status = ANY(%(statuses)s) ORDER BY id")
SQL_UPSERT = stmt(
    "INSERT INTO finance.transfer_link (person, out_tx, in_tx, counterpart_account, kind, status, score, reason, amount_cents, out_account, "
    "in_account, out_day, in_day, fee_cents, fx_rate, fx_cost_cents, decided_by) VALUES (%(person)s, %(out_tx)s, %(in_tx)s, "
    "%(counterpart_account)s, %(kind)s, %(status)s, %(score)s, %(reason)s::jsonb, %(amount_cents)s, %(out_account)s, %(in_account)s, "
    "%(out_day)s, %(in_day)s, %(fee_cents)s, %(fx_rate)s, %(fx_cost_cents)s, %(decided_by)s) "
    "ON CONFLICT (person, out_tx, in_tx) WHERE in_tx IS NOT NULL DO UPDATE SET status = EXCLUDED.status, kind = EXCLUDED.kind, "
    "score = EXCLUDED.score, reason = EXCLUDED.reason, decided_by = EXCLUDED.decided_by, decided_at = now() "
    f"RETURNING {_COLS}")
SQL_INSERT_ONE_SIDED = stmt(SQL_UPSERT.split(" ON CONFLICT")[0] + f" RETURNING {_COLS}")
SQL_SET_STATUS = stmt(f"UPDATE finance.transfer_link SET status = %(status)s, decided_by = %(decided_by)s, decided_at = now() "
                      f"WHERE person = %(person)s AND id = %(id)s RETURNING {_COLS}")
SQL_RULES = stmt("SELECT id, account_a, account_b, text_pattern, amount_cents, cadence, kind, review_only FROM finance.transfer_rule "
                 "WHERE person = %(person)s ORDER BY id")
SQL_ADD_RULE = stmt("INSERT INTO finance.transfer_rule (person, account_a, account_b, text_pattern, amount_cents, cadence, kind, origin, "
                    "confirmed_n) VALUES (%(person)s, %(account_a)s, %(account_b)s, %(text_pattern)s, %(amount_cents)s, %(cadence)s, "
                    "%(kind)s, %(origin)s, %(confirmed_n)s) RETURNING id, account_a, account_b, text_pattern, amount_cents, cadence, kind, review_only")
SQL_DEL_RULE = stmt("DELETE FROM finance.transfer_rule WHERE person = %(person)s AND id = %(id)s RETURNING id")
SQL_REVIEW_ONLY = stmt("UPDATE finance.transfer_rule SET review_only = %(on)s WHERE person = %(person)s AND id = %(id)s")
SQL_EXT = stmt("SELECT id, label, kind, wealthfolio_account_id FROM finance.external_own_account WHERE person = %(person)s ORDER BY id")
SQL_ADD_EXT = stmt("INSERT INTO finance.external_own_account (person, label, kind, wealthfolio_account_id) VALUES (%(person)s, %(label)s, "
                   "%(kind)s, %(wf)s) ON CONFLICT (person, label) DO UPDATE SET kind = EXCLUDED.kind RETURNING id")
SQL_FLAGS = stmt("SELECT id, is_card, liquidity_role FROM finance.account WHERE person = %(person)s")


def _link(r: Dict[str, Any]) -> Link:
    reason = r["reason"] if isinstance(r["reason"], list) else json.loads(r["reason"] or "[]")
    return Link(id=int(r["id"]), person=r["person"], out_tx=r["out_tx"], in_tx=r["in_tx"], counterpart_account=r["counterpart_account"],
                kind=r["kind"], status=r["status"], score=float(r["score"]), reason=tuple(reason), amount_cents=int(r["amount_cents"]),
                out_account=r["out_account"], in_account=r["in_account"], out_day=r["out_day"], in_day=r["in_day"],
                fee_cents=int(r["fee_cents"]), fx_rate=r["fx_rate"], fx_cost_cents=int(r["fx_cost_cents"]), decided_by=r["decided_by"],
                created_at=r["created_at"], decided_at=r["decided_at"])


def _rule(r: Dict[str, Any]) -> Rule:
    return Rule(int(r["id"]), r["account_a"], r["account_b"], r["text_pattern"] or "", r["amount_cents"], r["cadence"] or "",
                r["kind"], bool(r["review_only"]))


class PgLinks(PgBase, LinkStore):
    schema_files = ("schema_plan_b1.sql",)

    async def links(self, person: str, statuses: Optional[Sequence[str]] = None) -> List[Link]:
        if statuses is None:
            rows = await self._run([(SQL_LINKS, {"person": person})], fetch=True)
        else:
            rows = await self._run([(SQL_LINKS_BY, {"person": person, "statuses": list(statuses)})], fetch=True)
        return [_link(r) for r in rows]

    async def save_link(self, person: str, l: Link) -> Link:
        d = {"person": person, "out_tx": l.out_tx, "in_tx": l.in_tx, "counterpart_account": l.counterpart_account, "kind": l.kind,
             "status": l.status, "score": l.score, "reason": json.dumps(list(l.reason)), "amount_cents": l.amount_cents,
             "out_account": l.out_account, "in_account": l.in_account, "out_day": l.out_day, "in_day": l.in_day,
             "fee_cents": l.fee_cents, "fx_rate": l.fx_rate, "fx_cost_cents": l.fx_cost_cents, "decided_by": l.decided_by}
        rows = await self._run([(SQL_UPSERT if l.in_tx is not None else SQL_INSERT_ONE_SIDED, d)], fetch=True)
        return _link(rows[0])

    async def set_status(self, person: str, link_id: int, status: str, decided_by: str) -> Optional[Link]:
        rows = await self._run([(SQL_SET_STATUS, {"person": person, "id": link_id, "status": status, "decided_by": decided_by})], fetch=True)
        return _link(rows[0]) if rows else None

    async def rules(self, person: str) -> List[Rule]:
        return [_rule(r) for r in await self._run([(SQL_RULES, {"person": person})], fetch=True)]

    async def add_rule(self, person: str, r: Dict[str, Any], origin: str = "learned") -> Rule:
        rows = await self._run([(SQL_ADD_RULE, {"person": person, "account_a": r["account_a"], "account_b": r["account_b"],
                                                "text_pattern": r.get("text_pattern") or None, "amount_cents": r.get("amount_cents"),
                                                "cadence": r.get("cadence") or None, "kind": r.get("kind") or "internal",
                                                "origin": origin, "confirmed_n": int(r.get("confirmed_n") or 0)})], fetch=True)
        return _rule(rows[0])

    async def delete_rule(self, person: str, rule_id: int) -> bool:
        return bool(await self._run([(SQL_DEL_RULE, {"person": person, "id": rule_id})], fetch=True))

    async def set_review_only(self, person: str, rule_id: int, on: bool) -> None:
        await self._run([(SQL_REVIEW_ONLY, {"person": person, "id": rule_id, "on": on})])

    async def externals(self, person: str) -> List[Dict[str, Any]]:
        return [dict(r) for r in await self._run([(SQL_EXT, {"person": person})], fetch=True)]

    async def add_external(self, person: str, label: str, kind: str = "other", wealthfolio_account_id: Optional[str] = None) -> int:
        rows = await self._run([(SQL_ADD_EXT, {"person": person, "label": label, "kind": kind, "wf": wealthfolio_account_id})], fetch=True)
        return int(rows[0]["id"])

    async def account_flags(self, person: str) -> Dict[str, Tuple[bool, str]]:
        return {r["id"]: (bool(r["is_card"]), r["liquidity_role"] or "") for r in await self._run([(SQL_FLAGS, {"person": person})], fetch=True)}


registry.register_store("links", PgLinks)
