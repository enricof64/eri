# SPDX-License-Identifier: MPL-2.0
"""Support for the native portfolio store tests (SPEC 942, slice P3). Invented people, tickers, accounts and amounts only.

`FakePg` is a fake psycopg: every vetted statement of `native/portfolio/store.py` has a handler here that works on plain
Python tables, so the Postgres store runs the SAME behaviour tests as the memory twin without a database. It checks what the
SQL would check (ownership, ON CONFLICT, filters on the person) and hands back rows the way psycopg's dict rows look
(Decimals, dates, jsonb as text). It proves the store's statements, parameters and row mapping; it does NOT prove the SQL text
runs on a real PostgreSQL (the PR says so).
"""
import sys
import types
from datetime import date, datetime, timezone
from decimal import Decimal

from finance_agent.native.model import StoredAccount
from finance_agent.native.portfolio import store as PS
from finance_agent.native.portfolio.store import MemoryPortfolioStore, PgPortfolioStore

TODAY = date(2026, 12, 15)
AT = datetime(2026, 12, 15, 9, 0, tzinfo=timezone.utc)


def run(c):
    import asyncio
    return asyncio.run(c)


class _Cur:
    def __init__(self, db):
        self.db, self.rows, self.rowcount = db, [], 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def execute(self, sql, params=None):
        self.db.executed.append((sql, params))
        h = self.db.handlers.get(sql)
        if h is None:
            if sql == PS.SCHEMA_PORTFOLIO_FILE.read_text(encoding="utf-8"):
                self.rows, self.rowcount = [], 0
                self.db.schema_runs += 1
                return
            if sql == PS.SCHEMA_SCALE_FILE.read_text(encoding="utf-8"):          # the additive column that follows the base schema
                self.rows, self.rowcount = [], 0
                return
            if sql == PS.SCHEMA_CLASS_FILE.read_text(encoding="utf-8"):          # the additive column: who chose kind / asset class
                self.rows, self.rowcount = [], 0
                return
            if sql == PS.SCHEMA_MATCH_FILE.read_text(encoding="utf-8"):          # the additive table of the manual lot matches
                self.rows, self.rowcount = [], 0
                return
            raise AssertionError("statement without a handler: " + sql[:80])
        res = h(params or {})
        self.rows, self.rowcount = res if isinstance(res, tuple) else (res, len(res))

    async def fetchone(self):
        return self.rows[0] if self.rows else None

    async def fetchall(self):
        return list(self.rows)


class _Conn:
    def __init__(self, db):
        self.db = db

    def cursor(self):
        return _Cur(self.db)

    async def commit(self):
        self.db.commits += 1

    async def rollback(self):
        self.db.rollbacks += 1

    async def close(self):
        pass


class FakePg:
    """State and handlers. `superuser=True` makes the role check fail."""

    def __init__(self):
        self.executed, self.commits, self.rollbacks, self.schema_runs = [], 0, 0, 0
        self.superuser = False
        self.native_accounts = {}                      # id -> (person, kind)
        self.t = {k: [] for k in ("portfolio_account", "instrument", "alias", "unres", "activity", "split", "price", "fx",
                                  "coverage", "setting", "lot", "disposal", "position", "snapshot", "match")}
        self.handlers = self._handlers()

    # helpers
    def _find(self, table, **kw):
        return [r for r in self.t[table] if all(r.get(k) == v for k, v in kw.items())]

    def _handlers(self):
        P, t = PS, self.t
        d = {}

        def role(p):
            return [{"rolsuper": self.superuser}]
        d[P.SQL_ROLE_CHECK] = role

        def save_account(p):
            own = self.native_accounts.get(p["account_id"])
            cur = self._find("portfolio_account", account_id=p["account_id"])
            if cur:
                if cur[0]["person"] != p["person"]:
                    return []
                cur[0].update({k: p[k] for k in ("base_currency", "cost_basis_method", "tracking", "cash_managed", "tax_wrapper", "opened_on")})
                return [{"account_id": p["account_id"]}]
            if own != (p["person"], "investment"):
                return []
            t["portfolio_account"].append({**{k: p[k] for k in ("account_id", "person", "base_currency", "cost_basis_method", "tracking",
                                                                "cash_managed", "tax_wrapper", "opened_on")}, "dirty_from": None})
            return [{"account_id": p["account_id"]}]
        d[P.SQL_SAVE_ACCOUNT] = save_account
        d[P.SQL_ACCOUNT] = lambda p: sorted((dict(r) for r in t["portfolio_account"] if r["person"] == p["person"]
                                              and (p["account_id"] is None or r["account_id"] == p["account_id"])),
                                             key=lambda r: r["account_id"])

        def mark(p):
            r = self._find("portfolio_account", account_id=p["account_id"], person=p["person"])
            if not r:
                return []
            r[0]["dirty_from"] = p["day"] if r[0]["dirty_from"] is None else min(r[0]["dirty_from"], p["day"])
            return [{"account_id": p["account_id"]}]
        d[P.SQL_MARK_DIRTY] = mark

        def clear(p):
            for r in self._find("portfolio_account", account_id=p["account_id"], person=p["person"]):
                r["dirty_from"] = None
            return ([], 1)
        d[P.SQL_CLEAR_DIRTY] = clear

        def save_inst(p):
            cur = self._find("instrument", id=p["id"])
            if cur and cur[0]["person"] != p["person"]:
                return []
            row = dict(p)
            if cur:
                cur[0].update(row)
            else:
                t["instrument"].append(row)
            return [{"id": p["id"]}]
        d[P.SQL_SAVE_INSTRUMENT] = save_inst
        d[P.SQL_INSTRUMENTS] = lambda p: sorted((dict(r) for r in t["instrument"] if r["person"] == p["person"]
                                                 and (p["id"] is None or r["id"] == p["id"])), key=lambda r: r["id"])

        def add_alias(p):
            if not self._find("instrument", id=p["instrument_id"], person=p["person"]):
                return ([], 0)
            if any(all(r[k] == p[k] for k in ("person", "scheme", "value", "exchange_mic")) for r in t["alias"]):
                return ([], 0)
            t["alias"].append(dict(p))
            return ([], 1)
        d[P.SQL_ADD_ALIAS] = add_alias
        d[P.SQL_FIND_ALIAS] = lambda p: [{"instrument_id": r["instrument_id"]} for r in t["alias"]
                                         if all(r[k] == p[k] for k in ("person", "scheme", "value", "exchange_mic"))]
        d[P.SQL_ALIASES] = lambda p: sorted(({"scheme": r["scheme"], "value": r["value"], "exchange_mic": r["exchange_mic"]}
                                             for r in t["alias"] if r["person"] == p["person"] and r["instrument_id"] == p["instrument_id"]),
                                            key=lambda r: (r["scheme"], r["value"], r["exchange_mic"]))

        def save_unres(p):
            t["unres"][:] = [r for r in t["unres"] if not all(r[k] == p[k] for k in ("person", "scheme", "value", "exchange_mic"))]
            t["unres"].append(dict(p))
            return ([], 1)
        d[P.SQL_SAVE_UNRESOLVED] = save_unres
        d[P.SQL_UNRESOLVED] = lambda p: [dict(r) for r in t["unres"] if r["person"] == p["person"]]

        def clear_unres(p):
            n = len(t["unres"])
            t["unres"][:] = [r for r in t["unres"] if not all(r[k] == p[k] for k in ("person", "scheme", "value", "exchange_mic"))]
            return ([], n - len(t["unres"]))
        d[P.SQL_CLEAR_UNRESOLVED] = clear_unres

        def add_act(p):
            if not self._find("portfolio_account", account_id=p["account_id"], person=p["person"]):
                return ([], 0)
            if any(r["account_id"] == p["account_id"] and r["fingerprint"] == p["fingerprint"] for r in t["activity"]):
                return ([], 0)
            if any(r["id"] == p["id"] for r in t["activity"]):
                raise RuntimeError("duplicate key")
            t["activity"].append(dict(p))
            return ([], 1)
        d[P.SQL_ADD_ACTIVITY] = add_act

        def acts(p):
            rows = [r for r in t["activity"] if r["person"] == p["person"] and (p["accounts"] is None or r["account_id"] in p["accounts"])
                    and (p["until"] is None or r["day"] <= p["until"])]
            return sorted((dict(r) for r in rows), key=lambda r: (r["account_id"], r["day"], r["seq"], r["id"]))
        d[P.SQL_ACTIVITIES] = acts
        d[P.SQL_ACTIVITY] = lambda p: [dict(r) for r in t["activity"] if r["person"] == p["person"] and r["id"] == p["id"]]

        def void(p):
            r = [x for x in t["activity"] if x["person"] == p["person"] and x["id"] == p["id"]]
            if not r:
                return []
            r[0]["voided_at"] = r[0]["voided_at"] or AT
            return [{"account_id": r[0]["account_id"], "day": r[0]["day"]}]
        d[P.SQL_VOID] = void

        def unvoid(p):
            r = [x for x in t["activity"] if x["person"] == p["person"] and x["id"] == p["id"] and x["voided_at"] is not None]
            if not r:
                return []
            r[0]["voided_at"] = None
            return [{"account_id": r[0]["account_id"], "day": r[0]["day"]}]
        d[P.SQL_UNVOID] = unvoid

        def add_split(p):
            t["split"][:] = [r for r in t["split"] if not (r["person"] == p["person"] and r["instrument_id"] == p["instrument_id"] and r["day"] == p["day"])]
            t["split"].append(dict(p))
            return ([], 1)
        d[P.SQL_ADD_SPLIT] = add_split
        d[P.SQL_SPLITS] = lambda p: sorted((dict(r) for r in t["split"] if r["person"] == p["person"]
                                            and (p["instruments"] is None or r["instrument_id"] in p["instruments"])),
                                           key=lambda r: (r["instrument_id"], r["day"]))

        def put_price(p):
            t["price"][:] = [r for r in t["price"] if not all(r[k] == p[k] for k in ("person", "listing", "day", "source"))]
            t["price"].append(dict(p))
            return ([], 1)
        d[P.SQL_PUT_PRICE] = put_price
        d[P.SQL_PRICES] = lambda p: sorted((dict(r) for r in t["price"] if r["listing"] == p["listing"] and p["start"] <= r["day"] <= p["end"]
                                           and r["person"] in ("", p["person"])), key=lambda r: (r["day"], r["kind"] != "manual", r["source"]))

        def before(p):
            rows = [r for r in t["price"] if r["listing"] == p["listing"] and r["day"] < p["day"] and r["person"] in ("", p["person"])]
            rows.sort(key=lambda r: (r["day"], r["kind"] == "manual"), reverse=True)
            return [dict(rows[0])] if rows else []
        d[P.SQL_PRICE_BEFORE] = before

        def put_fx(p):
            t["fx"][:] = [r for r in t["fx"] if not all(r[k] == p[k] for k in ("person", "base", "quote", "day", "source"))]
            t["fx"].append(dict(p))
            return ([], 1)
        d[P.SQL_PUT_FX] = put_fx
        d[P.SQL_FX] = lambda p: sorted((dict(r) for r in t["fx"] if (r["base"], r["quote"]) == (p["base"], p["quote"])
                                        and p["start"] <= r["day"] <= p["end"] and r["person"] in ("", p["person"])), key=lambda r: (r["day"], r["source"]))

        def add_cov(p):
            t["coverage"][:] = [r for r in t["coverage"] if not (r["key"], r["from_day"], r["to_day"]) == (p["key"], p["from_day"], p["to_day"])]
            t["coverage"].append(dict(p))
            return ([], 1)
        d[P.SQL_ADD_COVERAGE] = add_cov
        d[P.SQL_COVERAGE] = lambda p: sorted((dict(r) for r in t["coverage"] if r["key"] == p["key"]), key=lambda r: (r["from_day"], r["to_day"]))
        d[P.SQL_LISTING_HOLDERS] = lambda p: [{"id": r["id"]} for r in t["instrument"] if r["listing"] == p["listing"] and r["id"] != p["id"]]
        d[P.SQL_PRICE_ANY] = lambda p: [{"day": r["day"]} for r in t["price"] if r["listing"] == p["listing"] and r["person"] in ("", p["person"])][:1]
        d[P.SQL_COVERAGE_ANY] = lambda p: [{"from_day": r["from_day"]} for r in t["coverage"] if r["key"] == p["key"]][:1]

        def move_prices(p):
            rows = [r for r in t["price"] if r["listing"] == p["old"] and r["person"] in ("", p["person"])]
            for r in rows:
                r["listing"] = p["new"]
            return [{"day": r["day"]} for r in rows]
        d[P.SQL_MOVE_PRICES] = move_prices

        def move_cov(p):
            rows = [r for r in t["coverage"] if r["key"] == p["old"]]
            for r in rows:
                r["key"] = p["new"]
            return [{"from_day": r["from_day"]} for r in rows]
        d[P.SQL_MOVE_COVERAGE] = move_cov

        def move_alias(p):
            rows = [r for r in t["alias"] if r["person"] == p["person"] and r["instrument_id"] == p["id"] and r["scheme"] == "ticker"
                    and r["exchange_mic"] == p["old_mic"]
                    and not any(a["person"] == p["person"] and a["scheme"] == "ticker" and a["value"] == r["value"]
                                and a["exchange_mic"] == p["new_mic"] for a in t["alias"])]
            for r in rows:
                r["exchange_mic"] = p["new_mic"]
            return [{"value": r["value"]} for r in rows]
        d[P.SQL_MOVE_ALIAS] = move_alias

        def drop_alias(p):
            n = len(t["alias"])
            t["alias"][:] = [r for r in t["alias"] if not (r["person"] == p["person"] and r["instrument_id"] == p["id"]
                                                         and r["scheme"] == "ticker" and r["exchange_mic"] == p["old_mic"])]
            return ([], n - len(t["alias"]))
        d[P.SQL_DROP_ALIAS] = drop_alias
        d[P.SQL_SETTINGS] = lambda p: sorted((dict(r) for r in t["setting"]), key=lambda r: (r["scope"], r["key"]))

        def clear_set(p):
            t["setting"].clear()
            return ([], 1)
        d[P.SQL_CLEAR_SETTINGS] = clear_set

        def put_set(p):
            t["setting"].append(dict(p))
            return ([], 1)
        d[P.SQL_PUT_SETTING] = put_set

        for sql, table, key in ((P.SQL_DEL_LOTS, "lot", None), (P.SQL_DEL_DISPOSALS, "disposal", None),
                                (P.SQL_DEL_POSITIONS, "position", "day"), (P.SQL_DEL_SNAPSHOTS, "snapshot", "day")):
            def dele(p, table=table, key=key):
                n = len(t[table])
                t[table][:] = [r for r in t[table] if not (r["account_id"] == p["account_id"] and (key is None or p["from_day"] is None or r[key] >= p["from_day"]))]
                return ([], n - len(t[table]))
            d[sql] = dele
        for sql, table in ((P.SQL_PUT_LOT, "lot"), (P.SQL_PUT_DISPOSAL, "disposal"), (P.SQL_PUT_POSITION, "position"), (P.SQL_PUT_SNAPSHOT, "snapshot")):
            def put(p, table=table):
                t[table].append(dict(p))
                return ([], 1)
            d[sql] = put
        d[P.SQL_LOTS] = lambda p: sorted((dict(r) for r in t["lot"] if r["account_id"] == p["account_id"] and (not p["open_only"] or r["quantity_open"] != 0)),
                                         key=lambda r: (r["opened_on"], r["id"]))
        d[P.SQL_DISPOSALS] = lambda p: sorted((dict(r) for r in t["disposal"] if r["account_id"] == p["account_id"]), key=lambda r: (r["day"], r["id"]))
        d[P.SQL_POSITIONS] = lambda p: sorted((dict(r) for r in t["position"] if r["account_id"] == p["account_id"]
                                               and (p["start"] is None or r["day"] >= p["start"]) and (p["end"] is None or r["day"] <= p["end"])),
                                              key=lambda r: (r["day"], r["instrument_id"]))
        d[P.SQL_SNAPSHOTS] = lambda p: sorted((dict(r) for r in t["snapshot"] if r["account_id"] == p["account_id"]
                                               and (p["start"] is None or r["day"] >= p["start"]) and (p["end"] is None or r["day"] <= p["end"])),
                                              key=lambda r: r["day"])

        # manual lot matches (3.2.1): the same two caps as the statement, in Python
        d[P.SQL_MATCH_LOCK] = lambda p: [{"pg_advisory_xact_lock": None}]
        d[P.SQL_MATCH_LIST] = lambda p: sorted((dict(r) for r in t["match"] if r["person"] == p["person"]
                                                and (p["account_id"] is None or r["account_id"] == p["account_id"])
                                                and (p["states"] is None or r["state"] in p["states"])), key=lambda r: r["id"])

        def match_put(p):
            if not self._find("portfolio_account", account_id=p["account_id"], person=p["person"]):
                return []
            live = [r for r in t["match"] if r["person"] == p["person"] and r["state"] == "confirmed"]
            same = next((r for r in t["match"] if (r["person"], r["sell_root"], r["lot_root"], r["lot_opened_on"]) ==
                         (p["person"], p["sell_root"], p["lot_root"], p["lot_opened_on"])), None)
            on_sale = sum((r["units"] for r in live if r["sell_root"] == p["sell_root"] and r is not same), Decimal(0))
            on_lot = sum((r["units"] for r in live if r["lot_root"] == p["lot_root"] and r["lot_opened_on"] == p["lot_opened_on"] and r is not same), Decimal(0))
            if on_sale + p["units"] > p["sale_units"] or on_lot + p["units"] > p["lot_units"]:
                return []
            row = {"person": p["person"], "account_id": p["account_id"], "sell_root": p["sell_root"], "lot_root": p["lot_root"],
                   "lot_opened_on": p["lot_opened_on"], "units": p["units"], "sale_day": p["sale_day"], "state": "confirmed",
                   "decided_by": "person", "created_at": AT, "decided_at": AT}
            if same is not None:
                same.update(row)
                return [dict(same)]
            row["id"] = len(t["match"]) + 1
            t["match"].append(row)
            return [dict(row)]
        d[P.SQL_MATCH_PUT] = match_put

        def match_undo(p):
            r = [x for x in t["match"] if x["person"] == p["person"] and x["id"] == p["id"]]
            if not r:
                return []
            r[0]["state"] = "undone"
            return [dict(r[0])]
        d[P.SQL_MATCH_UNDO] = match_undo
        return d

    def install(self, monkeypatch):
        db = self
        mod = types.ModuleType("psycopg")

        class AC:
            @staticmethod
            async def connect(dsn, **kw):
                return _Conn(db)
        mod.AsyncConnection = AC
        rows = types.ModuleType("psycopg.rows")
        rows.dict_row = object()
        monkeypatch.setitem(sys.modules, "psycopg", mod)
        monkeypatch.setitem(sys.modules, "psycopg.rows", rows)


class Backend:
    """One store under test plus how to give a person an investment account."""

    def __init__(self, name, store, native=None, pg=None):
        self.name, self.store, self.native, self.pg = name, store, native, pg

    async def account(self, person, account_id, **kw):
        if self.native is not None:
            await self.native.save_account(StoredAccount(id=account_id, person=person, name="Brokerage", kind="investment", titolari=(person,)))
        else:
            self.pg.native_accounts[account_id] = (person, "investment")
        a = PS.PortfolioAccount(account_id, person, **kw)
        await self.store.save_account(a)
        return a


def make_backend(name, monkeypatch):
    if name == "memory":
        from finance_agent.native.store import MemoryStore
        n = MemoryStore()
        return Backend(name, MemoryPortfolioStore(n), native=n)
    pg = FakePg()
    pg.install(monkeypatch)
    return Backend(name, PgPortfolioStore("postgresql://fake"), pg=pg)


def D(x):
    return Decimal(str(x))
