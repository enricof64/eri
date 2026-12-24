# SPDX-License-Identifier: MPL-2.0
"""Store of slice B4 (SPEC 943.4, 943.8): merchant profiles, the person's aliases, the GLOBAL lookup cache and the promoted
`recurring_item`. Memory and Postgres. Person-scoped everywhere except the cache, which is keyed only by the normalised merchant name
and holds no person, amount, account or date."""
from __future__ import annotations

import abc
import json
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from typing import Any, Dict, List, Optional

from . import registry
from .pg import PgBase, stmt

KINDS = ("subscription", "utility", "retail", "food", "transport", "health", "insurance", "finance", "other")
STATES = ("candidate", "active", "paused", "ended", "dismissed")


@dataclass(frozen=True)
class Profile:
    id: int
    person: str
    name: str
    kind: str = "other"
    what_it_is: str = ""
    service_group: str = ""
    category: str = ""
    url: str = ""
    sources: tuple = ()                 # ({"title","url","fetched_at"},)
    origin: str = "person"
    confidence: float = 1.0


@dataclass(frozen=True)
class Alias:
    id: int
    person: str
    key: str
    merchant_id: int
    match: Dict[str, Any] = field(default_factory=dict)     # optional: account, min_cents, max_cents, direction
    origin: str = "person"
    created_at: str = ""


@dataclass(frozen=True)
class Item:
    sid: str
    person: str
    key: str
    account: str
    cadence: str
    direction: str = "out"
    state: str = "candidate"
    user_label: str = ""
    flags: Dict[str, Any] = field(default_factory=dict)     # e.g. {"cadence_hint": "monthly", "confirmed": true}
    origin: str = "detected"
    merchant_id: int = 0
    last_amount: float = 0.0
    first_seen: str = ""
    last_seen: str = ""
    next_due: str = ""
    confidence: float = 0.0
    trial_until: str = ""
    price_history: tuple = ()
    # CF4 (docs/dev/eri-finance-cashflow.md 14.2): what the annual detector and the person's edits settle, in their own columns (cents, ISO months and days)
    amount_low: Optional[int] = None
    amount_high: Optional[int] = None
    season_month: Optional[int] = None
    season_day: Optional[int] = None
    drift_bp: Optional[int] = None
    annualised: Optional[int] = None
    reserve_mode: str = "none"           # none | sinking | smoothed
    kind_signal: str = ""


class SubsStore(abc.ABC):
    @abc.abstractmethod
    async def ensure_schema(self) -> None: ...
    @abc.abstractmethod
    async def profiles(self, person: str) -> List[Profile]: ...
    @abc.abstractmethod
    async def add_profile(self, person: str, p: Dict[str, Any]) -> int: ...
    @abc.abstractmethod
    async def update_profile(self, person: str, profile_id: int, patch: Dict[str, Any]) -> bool: ...
    @abc.abstractmethod
    async def aliases(self, person: str) -> List[Alias]: ...
    @abc.abstractmethod
    async def add_alias(self, person: str, key: str, match: Dict[str, Any], merchant_id: int, origin: str = "person") -> int: ...
    @abc.abstractmethod
    async def delete_alias(self, person: str, alias_id: int) -> bool: ...
    @abc.abstractmethod
    async def items(self, person: str) -> List[Item]: ...
    @abc.abstractmethod
    async def put_item(self, person: str, item: Item) -> None: ...
    @abc.abstractmethod
    async def cache_get(self, key: str) -> Optional[Dict[str, Any]]: ...
    @abc.abstractmethod
    async def cache_put(self, key: str, result: Dict[str, Any], sources: List[Dict[str, Any]], fetched_at: datetime, expires_at: datetime) -> None: ...
    @abc.abstractmethod
    async def lookups_today(self, day: date) -> int: ...
    @abc.abstractmethod
    async def lookups_bump(self, day: date) -> None: ...


class MemorySubsStore(SubsStore):
    def __init__(self) -> None:
        self._p: Dict[str, Dict[int, Profile]] = {}
        self._a: Dict[str, Dict[int, Alias]] = {}
        self._i: Dict[str, Dict[str, Item]] = {}
        self._c: Dict[str, Dict[str, Any]] = {}
        self._d: Dict[date, int] = {}
        self._n = 1

    async def ensure_schema(self) -> None:
        return None

    def _id(self) -> int:
        i, self._n = self._n, self._n + 1
        return i

    async def profiles(self, person):
        return sorted(self._p.get(person, {}).values(), key=lambda p: p.id)

    async def add_profile(self, person, p) -> int:
        i = self._id()
        self._p.setdefault(person, {})[i] = Profile(i, person, **{**p, "sources": tuple(p.get("sources") or ())})
        return i

    async def update_profile(self, person, profile_id, patch) -> bool:
        cur = self._p.get(person, {}).get(profile_id)
        if cur is None:
            return False
        self._p[person][profile_id] = replace(cur, **patch)
        return True

    async def aliases(self, person):
        return sorted(self._a.get(person, {}).values(), key=lambda a: a.id)

    async def add_alias(self, person, key, match, merchant_id, origin="person") -> int:
        i = self._id()
        self._a.setdefault(person, {})[i] = Alias(i, person, key, merchant_id, dict(match), origin, datetime.utcnow().isoformat())
        return i

    async def delete_alias(self, person, alias_id) -> bool:
        return self._a.get(person, {}).pop(alias_id, None) is not None

    async def items(self, person):
        return list(self._i.get(person, {}).values())

    async def put_item(self, person, item) -> None:
        self._i.setdefault(person, {})[item.sid] = replace(item, person=person)

    async def cache_get(self, key):
        return dict(self._c[key]) if key in self._c else None

    async def cache_put(self, key, result, sources, fetched_at, expires_at) -> None:
        self._c[key] = {"result": dict(result), "sources": list(sources), "fetched_at": fetched_at, "expires_at": expires_at}

    async def lookups_today(self, day) -> int:
        return self._d.get(day, 0)

    async def lookups_bump(self, day) -> None:
        self._d[day] = self._d.get(day, 0) + 1


SQL_PROF = stmt("SELECT id, name, kind, what_it_is, COALESCE(service_group, '') AS service_group, COALESCE(category, '') AS category, "
                "COALESCE(url, '') AS url, sources, origin, confidence::float8 AS confidence FROM finance.merchant_profile "
                "WHERE person = %(person)s ORDER BY id")
SQL_PROF_ADD = stmt("INSERT INTO finance.merchant_profile (person, name, kind, what_it_is, service_group, category, url, sources, origin, "
                    "confidence) VALUES (%(person)s, %(name)s, %(kind)s, %(what_it_is)s, NULLIF(%(service_group)s, ''), NULLIF(%(category)s, ''), "
                    "NULLIF(%(url)s, ''), %(sources)s::jsonb, %(origin)s, %(confidence)s) RETURNING id")
SQL_PROF_UPD = stmt("UPDATE finance.merchant_profile SET name = %(name)s, kind = %(kind)s, what_it_is = %(what_it_is)s, "
                    "service_group = NULLIF(%(service_group)s, ''), category = NULLIF(%(category)s, '') WHERE id = %(id)s AND person = %(person)s")
SQL_AL = stmt("SELECT id, key, merchant_id, match, origin, created_at::text AS created_at FROM finance.merchant_alias WHERE person = %(person)s ORDER BY id")
SQL_AL_ADD = stmt("INSERT INTO finance.merchant_alias (person, key, match, merchant_id, origin) VALUES (%(person)s, %(key)s, %(match)s::jsonb, "
                  "%(mid)s, %(origin)s) RETURNING id")
SQL_AL_DEL = stmt("DELETE FROM finance.merchant_alias WHERE id = %(id)s AND person = %(person)s")
SQL_IT = stmt("SELECT sid, merchant_key, COALESCE(account_id, '') AS account_id, cadence, direction, state, user_label, flags, origin, "
              "COALESCE(merchant_id, 0) AS merchant_id, COALESCE(last_amount, 0)::float8 AS last_amount, COALESCE(first_seen::text, '') AS first_seen, "
              "COALESCE(last_seen::text, '') AS last_seen, COALESCE(next_due::text, '') AS next_due, COALESCE(confidence, 0)::float8 AS confidence, "
              "COALESCE(trial_until::text, '') AS trial_until, price_history, amount_low, amount_high, season_month, season_day, drift_bp, annualised, "
              "COALESCE(reserve_mode, 'none') AS reserve_mode, COALESCE(kind_signal, '') AS kind_signal "
              "FROM finance.recurring_item WHERE person = %(person)s AND sid IS NOT NULL")
SQL_IT_PUT = stmt("INSERT INTO finance.recurring_item (scope, person, sid, merchant_key, account_id, cadence, direction, expected_amount, last_amount, "
                  "next_due, confidence, state, user_label, flags, origin, merchant_id, first_seen, last_seen, trial_until, price_history, amount_low, amount_high, "
                  "season_month, season_day, drift_bp, annualised, reserve_mode, kind_signal, updated_at) "
                  "VALUES (%(scope)s, %(person)s, %(sid)s, %(key)s, %(account)s, %(cadence)s, %(direction)s, %(amount)s, %(amount)s, "
                  "NULLIF(%(next_due)s, '')::date, %(confidence)s, %(state)s, %(label)s, %(flags)s::jsonb, %(origin)s, NULLIF(%(mid)s, 0), "
                  "NULLIF(%(first)s, '')::date, NULLIF(%(last)s, '')::date, NULLIF(%(trial)s, '')::date, %(ph)s::jsonb, %(low)s, %(high)s, %(smonth)s, "
                  "%(sday)s, %(drift)s, %(annual)s, %(rmode)s, NULLIF(%(ksig)s, ''), now()) "
                  "ON CONFLICT (person, sid) WHERE sid IS NOT NULL DO UPDATE SET state = EXCLUDED.state, user_label = EXCLUDED.user_label, "
                  "flags = EXCLUDED.flags, origin = EXCLUDED.origin, merchant_id = EXCLUDED.merchant_id, last_amount = EXCLUDED.last_amount, "
                  "expected_amount = EXCLUDED.expected_amount, next_due = EXCLUDED.next_due, confidence = EXCLUDED.confidence, "
                  "first_seen = EXCLUDED.first_seen, last_seen = EXCLUDED.last_seen, trial_until = EXCLUDED.trial_until, "
                  "price_history = EXCLUDED.price_history, amount_low = EXCLUDED.amount_low, amount_high = EXCLUDED.amount_high, "
                  "season_month = EXCLUDED.season_month, season_day = EXCLUDED.season_day, drift_bp = EXCLUDED.drift_bp, annualised = EXCLUDED.annualised, "
                  "reserve_mode = EXCLUDED.reserve_mode, kind_signal = EXCLUDED.kind_signal, updated_at = now()")
SQL_C_GET = stmt("SELECT result, sources, fetched_at, expires_at FROM finance.merchant_lookup_cache WHERE key = %(key)s")
SQL_C_PUT = stmt("INSERT INTO finance.merchant_lookup_cache (key, result, sources, fetched_at, expires_at) VALUES (%(key)s, %(result)s::jsonb, "
                 "%(sources)s::jsonb, %(fetched)s, %(expires)s) ON CONFLICT (key) DO UPDATE SET result = EXCLUDED.result, "
                 "sources = EXCLUDED.sources, fetched_at = EXCLUDED.fetched_at, expires_at = EXCLUDED.expires_at")
SQL_D_GET = stmt("SELECT n FROM finance.merchant_lookup_day WHERE day = %(day)s")
SQL_D_BUMP = stmt("INSERT INTO finance.merchant_lookup_day (day, n) VALUES (%(day)s, 1) ON CONFLICT (day) DO UPDATE SET n = finance.merchant_lookup_day.n + 1")


def _j(v: Any) -> Any:
    return json.loads(v) if isinstance(v, str) else v


class PgSubsStore(PgBase, SubsStore):
    schema_files = ("schema_plan_b4.sql", "schema_plan_cf4.sql")

    async def profiles(self, person):
        return [Profile(r["id"], person, r["name"], r["kind"], r["what_it_is"], r["service_group"], r["category"], r["url"],
                        tuple(_j(r["sources"]) or ()), r["origin"], r["confidence"])
                for r in await self._run([(SQL_PROF, {"person": person})], fetch=True)]

    async def add_profile(self, person, p) -> int:
        d = {"service_group": "", "category": "", "url": "", "what_it_is": "", "kind": "other", "origin": "person", "confidence": 1.0, **p}
        d.update(person=person, sources=json.dumps(list(p.get("sources") or ())))
        return int((await self._run([(SQL_PROF_ADD, d)], fetch=True))[0]["id"])

    async def update_profile(self, person, profile_id, patch) -> bool:
        cur = next((x for x in await self.profiles(person) if x.id == profile_id), None)
        if cur is None:
            return False
        n = replace(cur, **patch)
        await self._run([(SQL_PROF_UPD, {"id": profile_id, "person": person, "name": n.name, "kind": n.kind, "what_it_is": n.what_it_is,
                                         "service_group": n.service_group, "category": n.category})])
        return True

    async def aliases(self, person):
        return [Alias(r["id"], person, r["key"], r["merchant_id"], _j(r["match"]) or {}, r["origin"], r["created_at"])
                for r in await self._run([(SQL_AL, {"person": person})], fetch=True)]

    async def add_alias(self, person, key, match, merchant_id, origin="person") -> int:
        return int((await self._run([(SQL_AL_ADD, {"person": person, "key": key, "match": json.dumps(match), "mid": merchant_id,
                                                   "origin": origin})], fetch=True))[0]["id"])

    async def delete_alias(self, person, alias_id) -> bool:
        had = any(a.id == alias_id for a in await self.aliases(person))
        await self._run([(SQL_AL_DEL, {"id": alias_id, "person": person})])
        return had

    async def items(self, person):
        return [Item(r["sid"], person, r["merchant_key"], r["account_id"], r["cadence"], r["direction"], r["state"], r["user_label"],
                     _j(r["flags"]) or {}, r["origin"], r["merchant_id"], r["last_amount"], r["first_seen"], r["last_seen"], r["next_due"],
                     r["confidence"], r["trial_until"], tuple(_j(r["price_history"]) or ()), r["amount_low"], r["amount_high"], r["season_month"], r["season_day"],
                     r["drift_bp"], r["annualised"], r["reserve_mode"], r["kind_signal"])
                for r in await self._run([(SQL_IT, {"person": person})], fetch=True)]

    async def put_item(self, person, item) -> None:
        await self._run([(SQL_IT_PUT, {"scope": f"person:{person}", "person": person, "sid": item.sid, "key": item.key, "account": item.account,
                                       "cadence": item.cadence or "unknown", "direction": item.direction, "amount": item.last_amount,
                                       "next_due": item.next_due, "confidence": min(0.999, item.confidence), "state": item.state,
                                       "label": item.user_label, "flags": json.dumps(item.flags), "origin": item.origin,
                                       "mid": item.merchant_id, "first": item.first_seen, "last": item.last_seen, "trial": item.trial_until,
                                       "ph": json.dumps(list(item.price_history)), "low": item.amount_low, "high": item.amount_high, "smonth": item.season_month,
                                       "sday": item.season_day, "drift": item.drift_bp, "annual": item.annualised, "rmode": item.reserve_mode or "none",
                                       "ksig": item.kind_signal})])

    async def cache_get(self, key):
        rows = await self._run([(SQL_C_GET, {"key": key})], fetch=True)
        if not rows:
            return None
        r = rows[0]
        return {"result": _j(r["result"]), "sources": _j(r["sources"]), "fetched_at": r["fetched_at"], "expires_at": r["expires_at"]}

    async def cache_put(self, key, result, sources, fetched_at, expires_at) -> None:
        await self._run([(SQL_C_PUT, {"key": key, "result": json.dumps(result), "sources": json.dumps(sources), "fetched": fetched_at,
                                      "expires": expires_at})])

    async def lookups_today(self, day) -> int:
        rows = await self._run([(SQL_D_GET, {"day": day})], fetch=True)
        return int(rows[0]["n"]) if rows else 0

    async def lookups_bump(self, day) -> None:
        await self._run([(SQL_D_BUMP, {"day": day})])


registry.register_store("subs", PgSubsStore)
