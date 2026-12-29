# SPDX-License-Identifier: MPL-2.0
"""The native asset store (SPEC 922.2), two implementations of one interface (memory for the tests, Postgres for the service).

EVERY method takes the CALLER and filters on it: an asset is visible to its owners (`asset_owner` rows; a joint asset lists every holder)
and to nobody else, so one person never reads another's asset, valuation, link or rule (a test). Valuations are append-only (the only
change is `accepted` false -> true). Removing an asset removes its links, never a transaction."""
from __future__ import annotations

import abc
import hashlib
import json
from dataclasses import replace
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..native.store import StoreError
from ..plan.pg import PgBase, stmt
from .model import AssetRec, Line, Link, Owner, Rule, Terms, Valuation

SCHEMA_FILE = "schema_assets.sql"
ROLLBACK_FILE = "schema_assets_rollback.sql"


class AssetStore(abc.ABC):
    @abc.abstractmethod
    async def ensure_schema(self) -> None: ...
    @abc.abstractmethod
    async def assets(self, person: str) -> List[AssetRec]: ...
    @abc.abstractmethod
    async def save_asset(self, person: str, rec: AssetRec) -> AssetRec:
        """Insert or replace (fields and owners) an asset the caller owns, or a NEW id. Raises `StoreError` for somebody else's."""
    @abc.abstractmethod
    async def delete_asset(self, person: str, asset_id: str) -> bool: ...
    @abc.abstractmethod
    async def valuations(self, person: str, asset_id: str) -> List[Valuation]: ...
    @abc.abstractmethod
    async def add_valuation(self, person: str, v: Valuation) -> Valuation: ...
    @abc.abstractmethod
    async def accept_valuation(self, person: str, asset_id: str, valuation_id: int) -> bool: ...
    @abc.abstractmethod
    async def drop_pending(self, person: str, asset_id: str, valuation_id: int) -> bool:
        """Discard an estimate that was never accepted (the only delete a valuation allows)."""
    @abc.abstractmethod
    async def terms(self, person: str) -> Dict[str, Terms]: ...
    @abc.abstractmethod
    async def put_terms(self, person: str, t: Terms) -> None: ...
    @abc.abstractmethod
    async def put_insurance(self, person: str, account_id: str, steps: Sequence[Tuple[date, float]]) -> None:
        """Replace ALL the insurance steps (effective_from, monthly) of one loan of the caller; an empty list clears them. `terms()` returns them in `Terms.insurance`."""
    @abc.abstractmethod
    async def links(self, person: str, asset_id: Optional[str] = None, kind: Optional[str] = None) -> List[Link]: ...
    @abc.abstractmethod
    async def add_link(self, person: str, l: Link) -> Link:
        """Idempotent on (kind, asset, target). A transaction is linked to at most ONE asset (`StoreError` otherwise)."""
    @abc.abstractmethod
    async def set_confirmed(self, person: str, link_id: int, confirmed: bool) -> bool: ...
    @abc.abstractmethod
    async def delete_link(self, person: str, link_id: int) -> bool: ...
    @abc.abstractmethod
    async def rules(self, person: str, asset_id: Optional[str] = None) -> List[Rule]: ...
    @abc.abstractmethod
    async def add_rule(self, person: str, r: Rule) -> Rule: ...
    @abc.abstractmethod
    async def delete_rule(self, person: str, rule_id: int) -> bool: ...
    @abc.abstractmethod
    async def lines(self, person: str, asset_id: str) -> List[Line]:
        """The dated running-cost and income lines the person typed for ONE of their assets (SPEC 922.13), oldest first."""
    @abc.abstractmethod
    async def add_line(self, person: str, l: Line) -> Line: ...
    @abc.abstractmethod
    async def delete_line(self, person: str, asset_id: str, line_id: int) -> bool: ...
    @abc.abstractmethod
    async def val_settings(self, person: str, asset_id: str) -> List[Dict[str, Any]]: ...
    @abc.abstractmethod
    async def put_val_setting(self, person: str, asset_id: str, provider: str, enabled: bool, auto_accept: bool) -> None: ...
    @abc.abstractmethod
    async def val_result(self, asset_id: str, provider: str, ok: bool, error: str = "") -> None: ...

    @abc.abstractmethod
    async def household_assets(self, members: Sequence[str]) -> List[Dict[str, Any]]:
        """CO-OWNED assets whose owners are ALL household members (SPEC 922.3): `{id, name, category, currency, value_total, as_of, owners:
        [(person, share)]}`. The only read that is not filtered by the caller, and it returns nothing but this: no note, no document, no link."""

    @abc.abstractmethod
    async def provider_result(self, provider: str, ok: bool, error: str = "") -> None:
        """The health row of a valuation PROVIDER (global, not a person's data): state, last success, last error text (a class name, never a body)."""
    @abc.abstractmethod
    async def provider_health(self) -> List[Dict[str, Any]]: ...

    async def by_provider(self, person: str, provider: str, pid: str) -> Optional[AssetRec]:
        return next((a for a in await self.assets(person) if a.provider == provider and a.provider_asset_id == pid), None)

    async def asset(self, person: str, asset_id: str) -> Optional[AssetRec]:
        return next((a for a in await self.assets(person) if a.id == asset_id), None)

    async def rev(self, person: str, asset_id: str) -> str:
        """A revision of what a write on this asset touches: its fields, owners, valuations and links."""
        a = await self.asset(person, asset_id)
        if a is None:
            return "none"
        vs = [[v.id, v.accepted] for v in await self.valuations(person, asset_id)]
        ls = [[l.id, l.confirmed] for l in await self.links(person, asset_id)]
        ls += [["line", l.id] for l in await self.lines(person, asset_id)]
        body = [a.name, a.status, a.subtype, a.category, a.review_interval_days, a.rental, a.purchase, a.attributes,
                [[o.person, o.share_percent] for o in a.owners], vs, ls]
        return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class MemoryAssets(AssetStore):
    def __init__(self) -> None:
        self._a: Dict[str, AssetRec] = {}
        self._v: Dict[str, List[Valuation]] = {}
        self._t: Dict[str, Dict[str, Terms]] = {}
        self._ins: Dict[tuple, tuple] = {}
        self._l: Dict[int, Link] = {}
        self._link_asset_person: Dict[int, str] = {}
        self._r: Dict[int, Rule] = {}
        self._ln: Dict[int, Line] = {}
        self._s: Dict[tuple, Dict[str, Any]] = {}
        self._n = 0
        self.results: List[tuple] = []
        self._ph: Dict[str, Dict[str, Any]] = {}

    def _id(self) -> int:
        self._n += 1
        return self._n

    def _vis(self, person: str, asset_id: Optional[str]) -> Optional[AssetRec]:
        a = self._a.get(asset_id or "")
        return a if a and any(o.person == person for o in a.owners) else None

    async def ensure_schema(self) -> None:
        return None

    async def assets(self, person):
        return [replace(a) for a in sorted(self._a.values(), key=lambda x: x.id) if self._vis(person, a.id)]

    async def save_asset(self, person, rec):
        cur = self._a.get(rec.id)
        if cur is not None and not self._vis(person, rec.id):
            raise StoreError("not your asset")
        if not any(o.person == person for o in rec.owners):
            raise StoreError("the caller must be an owner")
        self._a[rec.id] = replace(rec)
        return replace(rec)

    async def delete_asset(self, person, asset_id):
        if not self._vis(person, asset_id):
            return False
        self._a.pop(asset_id)
        self._v.pop(asset_id, None)
        for lid in [k for k, l in self._l.items() if l.asset_id == asset_id]:
            self._l.pop(lid)
        for rid in [k for k, r in self._r.items() if r.asset_id == asset_id]:
            self._r.pop(rid)
        for lid in [k for k, l in self._ln.items() if l.asset_id == asset_id]:
            self._ln.pop(lid)
        return True

    async def valuations(self, person, asset_id):
        if not self._vis(person, asset_id):
            return []
        return sorted(self._v.get(asset_id, []), key=lambda v: (v.on_date, v.id))

    async def add_valuation(self, person, v):
        if not self._vis(person, v.asset_id):
            raise StoreError("not your asset")
        new = replace(v, id=self._id(), created_by=person)
        self._v.setdefault(v.asset_id, []).append(new)
        return new

    async def accept_valuation(self, person, asset_id, valuation_id):
        if not self._vis(person, asset_id):
            return False
        for i, v in enumerate(self._v.get(asset_id, [])):
            if v.id == valuation_id:
                self._v[asset_id][i] = replace(v, accepted=True)
                return True
        return False

    async def drop_pending(self, person, asset_id, valuation_id):
        if not self._vis(person, asset_id):
            return False
        rows = self._v.get(asset_id, [])
        keep = [v for v in rows if not (v.id == valuation_id and not v.accepted)]
        self._v[asset_id] = keep
        return len(keep) != len(rows)

    async def terms(self, person):
        return {k: replace(v, insurance=tuple(self._ins.get((person, k), ()))) for k, v in self._t.get(person, {}).items()}

    async def put_terms(self, person, t):
        self._t.setdefault(person, {})[t.account_id] = replace(t, person=person, insurance=())

    async def put_insurance(self, person, account_id, steps):
        if steps:
            self._ins[(person, account_id)] = tuple(sorted((d, float(v)) for d, v in steps))
        else:
            self._ins.pop((person, account_id), None)

    def _link_visible(self, person: str, l: Link) -> bool:
        return self._vis(person, l.asset_id) is not None if l.asset_id else self._link_asset_person.get(l.id) == person

    async def links(self, person, asset_id=None, kind=None):
        return [replace(l) for l in sorted(self._l.values(), key=lambda x: x.id)
                if self._link_visible(person, l) and (asset_id is None or l.asset_id == asset_id) and (kind is None or l.kind == kind)]

    async def add_link(self, person, l):
        if l.asset_id and not self._vis(person, l.asset_id):
            raise StoreError("not your asset")
        for x in self._l.values():
            if x.kind == l.kind and x.target_id == l.target_id and x.asset_id == l.asset_id:
                return replace(x)
            if l.kind == "transaction" and x.kind == "transaction" and x.target_id == l.target_id:
                raise StoreError("a transaction is linked to at most one asset")
        new = replace(l, id=self._id(), created_by=person)
        self._l[new.id] = new
        self._link_asset_person[new.id] = person
        return replace(new)

    async def set_confirmed(self, person, link_id, confirmed):
        l = self._l.get(link_id)
        if l is None or not self._link_visible(person, l):
            return False
        self._l[link_id] = replace(l, confirmed=confirmed)
        return True

    async def delete_link(self, person, link_id):
        l = self._l.get(link_id)
        if l is None or not self._link_visible(person, l):
            return False
        self._l.pop(link_id)
        return True

    async def rules(self, person, asset_id=None):
        return [replace(r) for r in sorted(self._r.values(), key=lambda x: x.id)
                if self._vis(person, r.asset_id) and (asset_id is None or r.asset_id == asset_id)]

    async def add_rule(self, person, r):
        if not self._vis(person, r.asset_id):
            raise StoreError("not your asset")
        new = replace(r, id=self._id(), person=person)
        self._r[new.id] = new
        return replace(new)

    async def delete_rule(self, person, rule_id):
        r = self._r.get(rule_id)
        if r is None or not self._vis(person, r.asset_id):
            return False
        self._r.pop(rule_id)
        return True

    async def lines(self, person, asset_id):
        return [replace(l) for l in sorted(self._ln.values(), key=lambda x: (x.on_date, x.id)) if l.asset_id == asset_id and self._vis(person, asset_id)]

    async def add_line(self, person, l):
        if not self._vis(person, l.asset_id):
            raise StoreError("not your asset")
        new = replace(l, id=self._id(), created_by=person)
        self._ln[new.id] = new
        return replace(new)

    async def delete_line(self, person, asset_id, line_id):
        l = self._ln.get(line_id)
        if l is None or l.asset_id != asset_id or not self._vis(person, asset_id):
            return False
        self._ln.pop(line_id)
        return True

    async def household_assets(self, members):
        from .service import current_valuation
        out = []
        for a in sorted(self._a.values(), key=lambda x: x.id):
            if len(a.owners) >= 2 and a.status == "held" and all(o.person in members for o in a.owners):
                cur, _ = current_valuation(self._v.get(a.id, []))
                out.append({"id": a.id, "name": a.name, "category": a.category, "currency": a.currency, "value_total": cur.amount if cur else None,
                            "as_of": cur.on_date if cur else None, "owners": [(o.person, o.share_percent) for o in a.owners]})
        return out

    async def provider_result(self, provider, ok, error=""):
        cur = self._ph.get(provider, {"provider": provider, "last_ok_at": None})
        self._ph[provider] = {"provider": provider, "state": "ok" if ok else "error", "last_ok_at": _now() if ok else cur["last_ok_at"],
                              "last_error": "" if ok else error[:120]}

    async def provider_health(self):
        return [dict(v) for _, v in sorted(self._ph.items())]

    async def val_settings(self, person, asset_id):
        if not self._vis(person, asset_id):
            return []
        return [dict(v) for (a, _), v in sorted(self._s.items()) if a == asset_id]

    async def put_val_setting(self, person, asset_id, provider, enabled, auto_accept):
        if not self._vis(person, asset_id):
            raise StoreError("not your asset")
        cur = self._s.get((asset_id, provider), {"provider": provider, "last_ok_at": None, "last_error": ""})
        self._s[(asset_id, provider)] = {**cur, "enabled": enabled, "auto_accept": auto_accept}

    async def val_result(self, asset_id, provider, ok, error=""):
        self.results.append((asset_id, provider, ok))
        cur = self._s.get((asset_id, provider))
        if cur is not None:
            cur["last_ok_at"] = _now() if ok else cur.get("last_ok_at")
            cur["last_error"] = "" if ok else error[:120]


# ── Postgres ────────────────────────────────────────────────────────────────

OWN = "asset_id IN (SELECT asset_id FROM finance.asset_owner WHERE person = %(person)s)"
SQL_ASSETS = stmt("SELECT a.id, a.scope, a.person AS creator, a.name, a.category, COALESCE(a.subtype, '') AS subtype, a.currency, a.status, "
                  "a.acquired_on, a.disposed_on, a.purchase, a.rental, a.attributes, a.review_interval_days, a.notes, "
                  "COALESCE(a.provider, '') AS provider, COALESCE(a.provider_asset_id, '') AS provider_asset_id, "
                  "(SELECT COALESCE(json_agg(json_build_object('person', o.person, 'share', o.share_percent::float8) ORDER BY o.person), '[]'::json) "
                  "FROM finance.asset_owner o WHERE o.asset_id = a.id) AS owners "
                  "FROM finance.asset a WHERE a.id IN (SELECT asset_id FROM finance.asset_owner WHERE person = %(person)s) ORDER BY a.id")
SQL_A_UPSERT = stmt("INSERT INTO finance.asset (id, scope, person, name, category, subtype, currency, status, acquired_on, disposed_on, purchase, "
                    "rental, attributes, review_interval_days, notes, provider, provider_asset_id) VALUES (%(id)s, %(scope)s, %(creator)s, %(name)s, "
                    "%(category)s, NULLIF(%(subtype)s, ''), %(currency)s, %(status)s, %(acquired_on)s, %(disposed_on)s, %(purchase)s::jsonb, "
                    "%(rental)s::jsonb, %(attributes)s::jsonb, %(review)s, %(notes)s, NULLIF(%(provider)s, ''), NULLIF(%(pid)s, '')) "
                    "ON CONFLICT (id) DO UPDATE SET name = EXCLUDED.name, category = EXCLUDED.category, subtype = EXCLUDED.subtype, "
                    "status = EXCLUDED.status, acquired_on = EXCLUDED.acquired_on, disposed_on = EXCLUDED.disposed_on, purchase = EXCLUDED.purchase, "
                    "rental = EXCLUDED.rental, attributes = EXCLUDED.attributes, review_interval_days = EXCLUDED.review_interval_days, "
                    "notes = EXCLUDED.notes WHERE finance.asset.id IN (SELECT asset_id FROM finance.asset_owner WHERE person = %(person)s)")
SQL_O_ADD = stmt("INSERT INTO finance.asset_owner (asset_id, person, share_percent) SELECT %(id)s::text, %(owner)s::text, %(share)s::numeric WHERE "
                 "NOT EXISTS (SELECT 1 FROM finance.asset_owner WHERE asset_id = %(id)s) OR EXISTS "
                 "(SELECT 1 FROM finance.asset_owner WHERE asset_id = %(id)s AND person = %(person)s) "
                 "ON CONFLICT (asset_id, person) DO UPDATE SET share_percent = EXCLUDED.share_percent")
SQL_O_PRUNE = stmt("DELETE FROM finance.asset_owner WHERE asset_id = %(id)s AND person <> ALL(%(keep)s) AND asset_id IN "
                   "(SELECT asset_id FROM finance.asset_owner WHERE person = %(person)s)")
SQL_A_DEL = stmt("DELETE FROM finance.asset WHERE id = %(id)s AND id IN (SELECT asset_id FROM finance.asset_owner WHERE person = %(person)s)")
SQL_V = stmt("SELECT v.id, v.asset_id, v.on_date, v.amount::float8 AS amount, v.currency, v.source, v.kind, v.accepted, v.note, "
             "v.range_low::float8 AS low, v.range_high::float8 AS high, v.method, v.created_by FROM finance.asset_valuation v "
             "WHERE v.asset_id = %(id)s AND v.asset_id IN (SELECT asset_id FROM finance.asset_owner WHERE person = %(person)s) ORDER BY v.on_date, v.id")
SQL_V_ADD = stmt("INSERT INTO finance.asset_valuation (asset_id, on_date, amount, currency, source, kind, accepted, note, range_low, range_high, "
                 "method, created_by) SELECT %(id)s::text, %(on_date)s::date, %(amount)s::numeric, %(currency)s::text, %(source)s::text, %(kind)s::text, "
                 "%(accepted)s::boolean, %(note)s::text, %(low)s::numeric, %(high)s::numeric, %(method)s::text, %(person)s::text WHERE %(id)s IN (SELECT asset_id FROM finance.asset_owner WHERE person = %(person)s) RETURNING id")
SQL_V_ACC = stmt("UPDATE finance.asset_valuation SET accepted = true WHERE id = %(vid)s AND asset_id = %(id)s AND asset_id IN "
                 "(SELECT asset_id FROM finance.asset_owner WHERE person = %(person)s) RETURNING id")
SQL_V_DROP = stmt("DELETE FROM finance.asset_valuation WHERE id = %(vid)s AND asset_id = %(id)s AND accepted = false AND asset_id IN "
                  "(SELECT asset_id FROM finance.asset_owner WHERE person = %(person)s) RETURNING id")
SQL_T = stmt("SELECT account_id, principal_initial::float8 AS pi, principal_residual::float8 AS pr, residual_as_of, rate_annual::float8 AS rate, "
             "COALESCE(rate_kind, '') AS rate_kind, instalment::float8 AS instalment, COALESCE(instalment_every, '') AS every, maturity_date, "
             "next_due, source FROM finance.liability_terms WHERE person = %(person)s ORDER BY account_id")
SQL_T_PUT = stmt("INSERT INTO finance.liability_terms (account_id, person, principal_initial, principal_residual, residual_as_of, rate_annual, "
                 "rate_kind, instalment, instalment_every, maturity_date, next_due, source) VALUES (%(account)s, %(person)s, %(pi)s, %(pr)s, %(asof)s, "
                 "%(rate)s, NULLIF(%(rate_kind)s, ''), %(instalment)s, NULLIF(%(every)s, ''), %(maturity)s, %(next_due)s, %(source)s) "
                 "ON CONFLICT (account_id) DO UPDATE SET principal_initial = EXCLUDED.principal_initial, principal_residual = EXCLUDED.principal_residual, "
                 "residual_as_of = EXCLUDED.residual_as_of, rate_annual = EXCLUDED.rate_annual, rate_kind = EXCLUDED.rate_kind, "
                 "instalment = EXCLUDED.instalment, instalment_every = EXCLUDED.instalment_every, maturity_date = EXCLUDED.maturity_date, "
                 "next_due = EXCLUDED.next_due, source = EXCLUDED.source WHERE finance.liability_terms.person = %(person)s")
SQL_INS = stmt("SELECT account_id, effective_from, monthly::float8 AS monthly FROM finance.liability_insurance WHERE person = %(person)s ORDER BY account_id, effective_from")
SQL_INS_DEL = stmt("DELETE FROM finance.liability_insurance WHERE person = %(person)s AND account_id = %(account)s")
SQL_INS_ADD = stmt("INSERT INTO finance.liability_insurance (account_id, person, effective_from, monthly) VALUES (%(account)s, %(person)s, %(on)s, %(monthly)s)")
SQL_L = stmt("SELECT l.id, l.kind, COALESCE(l.asset_id, '') AS asset_id, l.target_id, COALESCE(l.role, '') AS role, l.allocation_percent::float8 AS alloc, "
             "COALESCE(l.cost_kind, '') AS cost_kind, l.origin, l.confirmed, COALESCE(l.created_by, '') AS created_by FROM finance.asset_link l "
             "WHERE (l.asset_id IN (SELECT asset_id FROM finance.asset_owner WHERE person = %(person)s) OR (l.asset_id IS NULL AND l.created_by = %(person)s)) "
             "AND (%(asset)s = '' OR l.asset_id = %(asset)s) AND (%(kind)s = '' OR l.kind = %(kind)s) ORDER BY l.id")
SQL_L_ADD = stmt("INSERT INTO finance.asset_link (kind, asset_id, target_id, role, allocation_percent, cost_kind, origin, confirmed, created_by) "
                 "SELECT %(kind)s::text, NULLIF(%(asset)s::text, ''), %(target)s::text, %(role)s::text, %(alloc)s::numeric, %(cost_kind)s::text, "
                 "%(origin)s::text, %(confirmed)s::boolean, %(person)s::text "
                 "WHERE %(asset)s = '' OR %(asset)s IN (SELECT asset_id FROM finance.asset_owner WHERE person = %(person)s) ON CONFLICT DO NOTHING")
SQL_L_CONF = stmt("UPDATE finance.asset_link SET confirmed = %(confirmed)s WHERE id = %(id)s AND (asset_id IN "
                  "(SELECT asset_id FROM finance.asset_owner WHERE person = %(person)s) OR (asset_id IS NULL AND created_by = %(person)s)) RETURNING id")
SQL_L_DEL = stmt("DELETE FROM finance.asset_link WHERE id = %(id)s AND (asset_id IN (SELECT asset_id FROM finance.asset_owner WHERE person = %(person)s) "
                 "OR (asset_id IS NULL AND created_by = %(person)s)) RETURNING id")
SQL_R = stmt("SELECT id, asset_id, person, match, cost_kind, enabled FROM finance.asset_rule WHERE asset_id IN "
             "(SELECT asset_id FROM finance.asset_owner WHERE person = %(person)s) AND (%(asset)s = '' OR asset_id = %(asset)s) ORDER BY id")
SQL_R_ADD = stmt("INSERT INTO finance.asset_rule (asset_id, person, match, cost_kind, enabled) SELECT %(asset)s::text, %(person)s::text, %(match)s::jsonb, %(cost_kind)s::text, "
                 "%(enabled)s::boolean WHERE %(asset)s IN (SELECT asset_id FROM finance.asset_owner WHERE person = %(person)s) RETURNING id")
SQL_R_DEL = stmt("DELETE FROM finance.asset_rule WHERE id = %(id)s AND asset_id IN (SELECT asset_id FROM finance.asset_owner WHERE person = %(person)s) RETURNING id")
SQL_LN = stmt("SELECT id, asset_id, section, kind, amount::float8 AS amount, on_date, until, COALESCE(every, '') AS every, note, created_by FROM finance.asset_line "
              "WHERE asset_id = %(id)s AND asset_id IN (SELECT asset_id FROM finance.asset_owner WHERE person = %(person)s) ORDER BY on_date, id")
SQL_LN_ADD = stmt("INSERT INTO finance.asset_line (asset_id, section, kind, amount, on_date, until, every, note, created_by) SELECT %(id)s::text, %(section)s::text, "
                  "%(kind)s::text, %(amount)s::numeric, %(on_date)s::date, %(until)s::date, NULLIF(%(every)s::text, ''), %(note)s::text, %(person)s::text "
                  "WHERE %(id)s IN (SELECT asset_id FROM finance.asset_owner WHERE person = %(person)s) RETURNING id")
SQL_LN_DEL = stmt("DELETE FROM finance.asset_line WHERE id = %(lid)s AND asset_id = %(id)s AND asset_id IN (SELECT asset_id FROM finance.asset_owner WHERE person = %(person)s) RETURNING id")
SQL_HH = stmt("SELECT a.id, a.name, a.category, a.currency, "
              "(SELECT v.amount::float8 FROM finance.asset_valuation v WHERE v.asset_id = a.id AND v.accepted ORDER BY v.on_date DESC, v.id DESC LIMIT 1) AS value_total, "
              "(SELECT v.on_date FROM finance.asset_valuation v WHERE v.asset_id = a.id AND v.accepted ORDER BY v.on_date DESC, v.id DESC LIMIT 1) AS as_of, "
              "(SELECT json_agg(json_build_object('person', o.person, 'share', o.share_percent::float8)) FROM finance.asset_owner o WHERE o.asset_id = a.id) AS owners "
              "FROM finance.asset a WHERE a.status = 'held' AND (SELECT count(*) FROM finance.asset_owner o WHERE o.asset_id = a.id) >= 2 "
              "AND NOT EXISTS (SELECT 1 FROM finance.asset_owner o WHERE o.asset_id = a.id AND o.person <> ALL(%(members)s)) "
              "AND EXISTS (SELECT 1 FROM finance.asset_owner o WHERE o.asset_id = a.id AND o.person = ANY(%(members)s)) ORDER BY a.id")
SQL_S = stmt("SELECT provider, enabled, auto_accept, last_ok_at::text AS last_ok_at, COALESCE(last_error, '') AS last_error FROM finance.valuation_setting "
             "WHERE asset_id = %(id)s AND asset_id IN (SELECT asset_id FROM finance.asset_owner WHERE person = %(person)s) ORDER BY provider")
SQL_S_PUT = stmt("INSERT INTO finance.valuation_setting (asset_id, provider, enabled, auto_accept) SELECT %(id)s::text, %(provider)s::text, %(enabled)s::boolean, %(auto)s::boolean "
                 "WHERE %(id)s IN (SELECT asset_id FROM finance.asset_owner WHERE person = %(person)s) "
                 "ON CONFLICT (asset_id, provider) DO UPDATE SET enabled = EXCLUDED.enabled, auto_accept = EXCLUDED.auto_accept RETURNING asset_id")
SQL_S_RES = stmt("UPDATE finance.valuation_setting SET last_ok_at = CASE WHEN %(ok)s THEN now() ELSE last_ok_at END, "
                 "last_error = CASE WHEN %(ok)s THEN '' ELSE %(error)s END WHERE asset_id = %(id)s AND provider = %(provider)s")
SQL_PH_PUT = stmt("INSERT INTO finance.provider_health (provider, state, last_ok_at, checked_at, last_error) VALUES (%(provider)s, CASE WHEN %(ok)s THEN 'ok' ELSE 'error' END, "
                  "CASE WHEN %(ok)s THEN now() END, now(), CASE WHEN %(ok)s THEN '' ELSE %(error)s END) ON CONFLICT (provider) DO UPDATE SET state = EXCLUDED.state, "
                  "last_ok_at = COALESCE(EXCLUDED.last_ok_at, finance.provider_health.last_ok_at), checked_at = now(), last_error = EXCLUDED.last_error")
SQL_PH = stmt("SELECT provider, state, last_ok_at::text AS last_ok_at, COALESCE(last_error, '') AS last_error FROM finance.provider_health ORDER BY provider")
SQL_AUDIT = stmt("INSERT INTO finance.valuation_audit (asset_id, provider, ok) VALUES (%(id)s, %(provider)s, %(ok)s)")


def _j(v: Any) -> Any:
    return json.loads(v) if isinstance(v, str) else v


class PgAssets(PgBase, AssetStore):
    schema_files = (SCHEMA_FILE, "schema_liability_insurance.sql")

    async def assets(self, person):
        out = []
        for r in await self._run([(SQL_ASSETS, {"person": person})], fetch=True):
            out.append(AssetRec(id=r["id"], scope=r["scope"], person=r["creator"], name=r["name"], category=r["category"],
                                currency=r["currency"].strip(), status=r["status"], subtype=r["subtype"] or None, acquired_on=r["acquired_on"],
                                disposed_on=r["disposed_on"], purchase=_j(r["purchase"]), rental=_j(r["rental"]),
                                attributes=_j(r["attributes"]) or {}, review_interval_days=r["review_interval_days"], notes=r["notes"],
                                provider=r["provider"] or None, provider_asset_id=r["provider_asset_id"] or None,
                                owners=tuple(Owner(o["person"], float(o["share"])) for o in (_j(r["owners"]) or []))))
        return out

    async def save_asset(self, person, rec):
        if not any(o.person == person for o in rec.owners):
            raise StoreError("the caller must be an owner")
        d = {"person": person, "id": rec.id, "scope": rec.scope, "creator": rec.person, "name": rec.name, "category": rec.category,
             "subtype": rec.subtype or "", "currency": rec.currency, "status": rec.status, "acquired_on": rec.acquired_on,
             "disposed_on": rec.disposed_on, "purchase": json.dumps(rec.purchase) if rec.purchase is not None else None,
             "rental": json.dumps(rec.rental) if rec.rental is not None else None, "attributes": json.dumps(rec.attributes or {}),
             "review": rec.review_interval_days, "notes": rec.notes, "provider": rec.provider or "", "pid": rec.provider_asset_id or ""}
        steps: List[Any] = [(SQL_A_UPSERT, d)]
        # the caller's own row goes first: the guard of SQL_O_ADD lets a write in only for a NEW asset or for an owner of it, so a
        # clash with somebody else's id cannot add rows to it
        owners = sorted(rec.owners, key=lambda o: o.person != person)
        steps += [(SQL_O_ADD, {"id": rec.id, "person": person, "owner": o.person, "share": o.share_percent}) for o in owners]
        steps.append((SQL_O_PRUNE, {"id": rec.id, "person": person, "keep": [o.person for o in owners]}))
        await self._run(steps)
        if await self.asset(person, rec.id) is None:                # every guarded statement was a no-op: the id is somebody else's
            raise StoreError("not your asset")
        return rec

    async def delete_asset(self, person, asset_id):
        had = await self.asset(person, asset_id) is not None
        await self._run([(SQL_A_DEL, {"id": asset_id, "person": person})])
        return had

    async def valuations(self, person, asset_id):
        return [Valuation(asset_id=r["asset_id"], on_date=r["on_date"], amount=r["amount"], currency=r["currency"].strip(), source=r["source"],
                          kind=r["kind"], accepted=r["accepted"], note=r["note"], low=r["low"], high=r["high"], method=r["method"],
                          created_by=r["created_by"], id=r["id"])
                for r in await self._run([(SQL_V, {"id": asset_id, "person": person})], fetch=True)]

    async def add_valuation(self, person, v):
        rows = await self._run([(SQL_V_ADD, {"person": person, "id": v.asset_id, "on_date": v.on_date, "amount": v.amount, "currency": v.currency,
                                             "source": v.source, "kind": v.kind, "accepted": v.accepted, "note": v.note, "low": v.low,
                                             "high": v.high, "method": v.method})], fetch=True)
        if not rows:
            raise StoreError("not your asset")
        return replace(v, id=int(rows[0]["id"]), created_by=person)

    async def accept_valuation(self, person, asset_id, valuation_id):
        return bool(await self._run([(SQL_V_ACC, {"person": person, "id": asset_id, "vid": valuation_id})], fetch=True))

    async def drop_pending(self, person, asset_id, valuation_id):
        return bool(await self._run([(SQL_V_DROP, {"person": person, "id": asset_id, "vid": valuation_id})], fetch=True))

    async def terms(self, person):
        ins: Dict[str, List[Tuple[date, float]]] = {}
        try:                                                  # a server whose schema predates the insurance table simply has none
            for r in await self._run([(SQL_INS, {"person": person})], fetch=True):
                ins.setdefault(r["account_id"], []).append((r["effective_from"], float(r["monthly"])))
        except StoreError:
            ins = {}
        return {r["account_id"]: Terms(r["account_id"], person, r["pi"], r["pr"], r["residual_as_of"], r["rate"], r["rate_kind"] or None,
                                       r["instalment"], r["every"] or None, r["maturity_date"], r["next_due"], r["source"], tuple(ins.get(r["account_id"], ())))
                for r in await self._run([(SQL_T, {"person": person})], fetch=True)}

    async def put_insurance(self, person, account_id, steps):
        await self._run([(SQL_INS_DEL, {"person": person, "account": account_id})]
                        + [(SQL_INS_ADD, {"person": person, "account": account_id, "on": d, "monthly": v}) for d, v in sorted(steps)])

    async def put_terms(self, person, t):
        await self._run([(SQL_T_PUT, {"person": person, "account": t.account_id, "pi": t.principal_initial, "pr": t.principal_residual,
                                      "asof": t.residual_as_of, "rate": t.rate_annual, "rate_kind": t.rate_kind or "", "instalment": t.instalment,
                                      "every": t.instalment_every or "", "maturity": t.maturity_date, "next_due": t.next_due, "source": t.source})])

    async def links(self, person, asset_id=None, kind=None):
        return [Link(kind=r["kind"], target_id=r["target_id"], asset_id=r["asset_id"] or None, role=r["role"], allocation_percent=r["alloc"],
                     cost_kind=r["cost_kind"], origin=r["origin"], confirmed=r["confirmed"], created_by=r["created_by"], id=r["id"])
                for r in await self._run([(SQL_L, {"person": person, "asset": asset_id or "", "kind": kind or ""})], fetch=True)]

    async def add_link(self, person, l):
        for x in await self.links(person, l.asset_id, l.kind):
            if x.target_id == l.target_id:
                return x
        await self._run([(SQL_L_ADD, {"person": person, "kind": l.kind, "asset": l.asset_id or "", "target": l.target_id, "role": l.role,
                                      "alloc": l.allocation_percent, "cost_kind": l.cost_kind, "origin": l.origin, "confirmed": l.confirmed})])
        got = [x for x in await self.links(person, l.asset_id, l.kind) if x.target_id == l.target_id]
        if not got:
            raise StoreError("the link was not stored (not your asset, or the movement is linked to another asset)")
        return got[0]

    async def set_confirmed(self, person, link_id, confirmed):
        return bool(await self._run([(SQL_L_CONF, {"person": person, "id": link_id, "confirmed": confirmed})], fetch=True))

    async def delete_link(self, person, link_id):
        return bool(await self._run([(SQL_L_DEL, {"person": person, "id": link_id})], fetch=True))

    async def rules(self, person, asset_id=None):
        return [Rule(r["asset_id"], r["person"], _j(r["match"]) or {}, r["cost_kind"], r["enabled"], r["id"])
                for r in await self._run([(SQL_R, {"person": person, "asset": asset_id or ""})], fetch=True)]

    async def add_rule(self, person, r):
        rows = await self._run([(SQL_R_ADD, {"person": person, "asset": r.asset_id, "match": json.dumps(r.match), "cost_kind": r.cost_kind,
                                             "enabled": r.enabled})], fetch=True)
        if not rows:
            raise StoreError("not your asset")
        return replace(r, id=int(rows[0]["id"]), person=person)

    async def delete_rule(self, person, rule_id):
        return bool(await self._run([(SQL_R_DEL, {"person": person, "id": rule_id})], fetch=True))

    async def lines(self, person, asset_id):
        return [Line(r["asset_id"], r["section"], r["kind"], r["amount"], r["on_date"], r["until"], r["every"] or None, r["note"], r["created_by"], r["id"])
                for r in await self._run([(SQL_LN, {"id": asset_id, "person": person})], fetch=True)]

    async def add_line(self, person, l):
        rows = await self._run([(SQL_LN_ADD, {"person": person, "id": l.asset_id, "section": l.section, "kind": l.kind, "amount": l.amount, "on_date": l.on_date,
                                              "until": l.until, "every": l.every or "", "note": l.note})], fetch=True)
        if not rows:
            raise StoreError("not your asset")
        return replace(l, id=int(rows[0]["id"]), created_by=person)

    async def delete_line(self, person, asset_id, line_id):
        return bool(await self._run([(SQL_LN_DEL, {"person": person, "id": asset_id, "lid": line_id})], fetch=True))

    async def household_assets(self, members):
        return [{"id": r["id"], "name": r["name"], "category": r["category"], "currency": r["currency"].strip(), "value_total": r["value_total"],
                 "as_of": r["as_of"], "owners": [(o["person"], float(o["share"])) for o in (_j(r["owners"]) or [])]}
                for r in await self._run([(SQL_HH, {"members": list(members)})], fetch=True)]

    async def provider_result(self, provider, ok, error=""):
        await self._run([(SQL_PH_PUT, {"provider": provider, "ok": ok, "error": error[:120]})])

    async def provider_health(self):
        return [dict(r) for r in await self._run([(SQL_PH, {})], fetch=True)]

    async def val_settings(self, person, asset_id):
        return [dict(r) for r in await self._run([(SQL_S, {"person": person, "id": asset_id})], fetch=True)]

    async def put_val_setting(self, person, asset_id, provider, enabled, auto_accept):
        if not await self._run([(SQL_S_PUT, {"person": person, "id": asset_id, "provider": provider, "enabled": enabled, "auto": auto_accept})], fetch=True):
            raise StoreError("not your asset")

    async def val_result(self, asset_id, provider, ok, error=""):
        await self._run([(SQL_S_RES, {"id": asset_id, "provider": provider, "ok": ok, "error": error[:120]}),
                         (SQL_AUDIT, {"id": asset_id, "provider": provider, "ok": ok})])
