# SPDX-License-Identifier: MPL-2.0
"""Store of slice B3 (SPEC 943.4): rules, suggestions, the person's category overlay and the corrections history. Memory and Postgres.
Every method takes the PERSON and filters on it: somebody else's rules and overrides are invisible."""
from __future__ import annotations

import abc
import json
from dataclasses import replace
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional, Sequence

from ..native.store import StoreError
from . import registry
from .categoriser import Correction, Suggestion
from .pg import PgBase, stmt
from .rules import Rule


class RuleStore(abc.ABC):
    @abc.abstractmethod
    async def ensure_schema(self) -> None: ...
    @abc.abstractmethod
    async def rules(self, person: str) -> List[Rule]: ...
    @abc.abstractmethod
    async def add_rule(self, person: str, category: str, conditions: Dict[str, Any], priority: int, origin: str, mode: str) -> int: ...
    @abc.abstractmethod
    async def update_rule(self, person: str, rule_id: int, patch: Dict[str, Any]) -> bool: ...
    @abc.abstractmethod
    async def delete_rule(self, person: str, rule_id: int) -> bool: ...
    @abc.abstractmethod
    async def bump(self, person: str, rule_id: int, n: int, day: date) -> None: ...
    @abc.abstractmethod
    async def overrides(self, person: str) -> Dict[str, str]: ...
    @abc.abstractmethod
    async def set_override(self, person: str, tx_id: str, category: Optional[str]) -> None: ...
    @abc.abstractmethod
    async def corrections(self, person: str) -> List[Correction]: ...
    @abc.abstractmethod
    async def add_correction(self, person: str, key: str, category: str, at: datetime) -> None: ...
    @abc.abstractmethod
    async def suggestions(self, person: str, state: str = "open") -> List[Dict[str, Any]]: ...
    @abc.abstractmethod
    async def put_suggestion(self, person: str, tx_id: str, s: Suggestion, model: str = "") -> None: ...
    @abc.abstractmethod
    async def set_suggestion_state(self, person: str, tx_id: str, state: str) -> None: ...


PATCHABLE = ("category", "conditions", "priority", "enabled", "mode", "origin")


class MemoryRuleStore(RuleStore):
    def __init__(self) -> None:
        self._rules: Dict[str, Dict[int, Rule]] = {}
        self._next = 1
        self._over: Dict[str, Dict[str, str]] = {}
        self._corr: Dict[str, List[Correction]] = {}
        self._sugg: Dict[str, Dict[str, Dict[str, Any]]] = {}

    async def ensure_schema(self) -> None:
        return None

    async def rules(self, person: str) -> List[Rule]:
        return sorted(self._rules.get(person, {}).values(), key=lambda r: r.id)

    async def add_rule(self, person, category, conditions, priority, origin, mode) -> int:
        i, self._next = self._next, self._next + 1
        self._rules.setdefault(person, {})[i] = Rule(i, person, category, conditions, priority, origin, mode)
        return i

    async def update_rule(self, person, rule_id, patch) -> bool:
        r = self._rules.get(person, {}).get(rule_id)
        if r is None:
            return False
        self._rules[person][rule_id] = replace(r, **{k: v for k, v in patch.items() if k in PATCHABLE})
        return True

    async def delete_rule(self, person, rule_id) -> bool:
        return self._rules.get(person, {}).pop(rule_id, None) is not None

    async def bump(self, person, rule_id, n, day) -> None:
        r = self._rules.get(person, {}).get(rule_id)
        if r is not None:
            self._rules[person][rule_id] = replace(r, hits=r.hits + n, last_hit=day.isoformat())

    async def overrides(self, person) -> Dict[str, str]:
        return dict(self._over.get(person, {}))

    async def set_override(self, person, tx_id, category) -> None:
        d = self._over.setdefault(person, {})
        if category is None:
            d.pop(tx_id, None)
        else:
            d[tx_id] = category

    async def corrections(self, person) -> List[Correction]:
        return list(self._corr.get(person, []))

    async def add_correction(self, person, key, category, at) -> None:
        self._corr.setdefault(person, []).append(Correction(key, category, at))

    async def suggestions(self, person, state="open") -> List[Dict[str, Any]]:
        return [dict(v) for v in self._sugg.get(person, {}).values() if v["state"] == state]

    async def put_suggestion(self, person, tx_id, s, model="") -> None:
        self._sugg.setdefault(person, {})[tx_id] = {"tx_id": tx_id, "key": s.key, "category": s.category, "confidence": s.confidence,
                                                    "rationale": s.rationale[:200], "state": "open", "model": model}

    async def set_suggestion_state(self, person, tx_id, state) -> None:
        if tx_id in self._sugg.get(person, {}):
            self._sugg[person][tx_id]["state"] = state


SQL_RULES = stmt("SELECT id, person, category, priority, origin, mode, enabled, hits, last_hit::text AS last_hit, conditions, pattern "
                 "FROM finance.category_rule WHERE person = %(person)s ORDER BY id")
SQL_ADD = stmt("INSERT INTO finance.category_rule (scope, person, pattern, category, priority, conditions, origin, mode) "
               "VALUES (%(scope)s, %(person)s, '', %(category)s, %(priority)s, %(conditions)s::jsonb, %(origin)s, %(mode)s) RETURNING id")
SQL_UPD = stmt("UPDATE finance.category_rule SET category = %(category)s, conditions = %(conditions)s::jsonb, priority = %(priority)s, "
               "enabled = %(enabled)s, mode = %(mode)s, origin = %(origin)s WHERE id = %(id)s AND person = %(person)s")
SQL_DEL = stmt("DELETE FROM finance.category_rule WHERE id = %(id)s AND person = %(person)s")
SQL_BUMP = stmt("UPDATE finance.category_rule SET hits = hits + %(n)s, last_hit = %(day)s WHERE id = %(id)s AND person = %(person)s")
SQL_OVER = stmt("SELECT tx_id, category FROM finance.category_override WHERE person = %(person)s")
SQL_OVER_SET = stmt("INSERT INTO finance.category_override (person, tx_id, category) VALUES (%(person)s, %(tx)s, %(category)s) "
                    "ON CONFLICT (person, tx_id) DO UPDATE SET category = EXCLUDED.category, at = now()")
SQL_OVER_DEL = stmt("DELETE FROM finance.category_override WHERE person = %(person)s AND tx_id = %(tx)s")
SQL_CORR = stmt("SELECT merchant_key, category, at FROM finance.category_correction WHERE person = %(person)s ORDER BY at")
SQL_CORR_ADD = stmt("INSERT INTO finance.category_correction (person, merchant_key, category, at) VALUES (%(person)s, %(key)s, %(category)s, %(at)s)")
SQL_SUGG = stmt("SELECT tx_id, merchant_key, category, confidence::float8 AS confidence, rationale, state, model FROM finance.category_suggestion "
                "WHERE person = %(person)s AND state = %(state)s ORDER BY created_at")
SQL_SUGG_PUT = stmt("INSERT INTO finance.category_suggestion (person, tx_id, merchant_key, category, confidence, model, rationale) "
                    "VALUES (%(person)s, %(tx)s, %(key)s, %(category)s, %(confidence)s, %(model)s, %(rationale)s) "
                    "ON CONFLICT (person, tx_id) DO UPDATE SET category = EXCLUDED.category, confidence = EXCLUDED.confidence, "
                    "rationale = EXCLUDED.rationale, state = 'open', model = EXCLUDED.model")
SQL_SUGG_STATE = stmt("UPDATE finance.category_suggestion SET state = %(state)s WHERE person = %(person)s AND tx_id = %(tx)s")


class PgRuleStore(PgBase, RuleStore):
    schema_files = ("schema_plan_b3.sql",)

    async def rules(self, person: str) -> List[Rule]:
        out = []
        for r in await self._run([(SQL_RULES, {"person": person})], fetch=True):
            cond = r["conditions"]
            if isinstance(cond, str):
                cond = json.loads(cond)
            if not cond:                                            # a legacy row: a contains-match on `pattern`
                from .rules import from_pattern
                cond = from_pattern(r["pattern"] or "")
            out.append(Rule(r["id"], person, r["category"], cond, r["priority"], r["origin"], r["mode"], r["enabled"], r["hits"], r["last_hit"] or ""))
        return out

    async def add_rule(self, person, category, conditions, priority, origin, mode) -> int:
        rows = await self._run([(SQL_ADD, {"scope": f"person:{person}", "person": person, "category": category, "priority": priority,
                                           "conditions": json.dumps(conditions), "origin": origin, "mode": mode})], fetch=True)
        return int(rows[0]["id"])

    async def update_rule(self, person, rule_id, patch) -> bool:
        cur = next((r for r in await self.rules(person) if r.id == rule_id), None)
        if cur is None:
            return False
        new = replace(cur, **{k: v for k, v in patch.items() if k in PATCHABLE})
        await self._run([(SQL_UPD, {"id": rule_id, "person": person, "category": new.category, "conditions": json.dumps(new.conditions),
                                    "priority": new.priority, "enabled": new.enabled, "mode": new.mode, "origin": new.origin})])
        return True

    async def delete_rule(self, person, rule_id) -> bool:
        had = any(r.id == rule_id for r in await self.rules(person))
        await self._run([(SQL_DEL, {"id": rule_id, "person": person})])
        return had

    async def bump(self, person, rule_id, n, day) -> None:
        await self._run([(SQL_BUMP, {"id": rule_id, "person": person, "n": n, "day": day})])

    async def overrides(self, person) -> Dict[str, str]:
        return {r["tx_id"]: r["category"] for r in await self._run([(SQL_OVER, {"person": person})], fetch=True)}

    async def set_override(self, person, tx_id, category) -> None:
        if category is None:
            await self._run([(SQL_OVER_DEL, {"person": person, "tx": tx_id})])
        else:
            await self._run([(SQL_OVER_SET, {"person": person, "tx": tx_id, "category": category})])

    async def corrections(self, person) -> List[Correction]:
        return [Correction(r["merchant_key"], r["category"], r["at"]) for r in await self._run([(SQL_CORR, {"person": person})], fetch=True)]

    async def add_correction(self, person, key, category, at) -> None:
        await self._run([(SQL_CORR_ADD, {"person": person, "key": key, "category": category, "at": at})])

    async def suggestions(self, person, state="open") -> List[Dict[str, Any]]:
        return [{"tx_id": r["tx_id"], "key": r["merchant_key"], "category": r["category"], "confidence": r["confidence"],
                 "rationale": r["rationale"], "state": r["state"], "model": r["model"]}
                for r in await self._run([(SQL_SUGG, {"person": person, "state": state})], fetch=True)]

    async def put_suggestion(self, person, tx_id, s, model="") -> None:
        await self._run([(SQL_SUGG_PUT, {"person": person, "tx": tx_id, "key": s.key, "category": s.category, "confidence": s.confidence,
                                         "model": model[:60], "rationale": s.rationale[:200]})])

    async def set_suggestion_state(self, person, tx_id, state) -> None:
        await self._run([(SQL_SUGG_STATE, {"person": person, "tx": tx_id, "state": state})])


registry.register_store("rules", PgRuleStore)
