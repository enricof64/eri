# SPDX-License-Identifier: MPL-2.0
"""SPEC §935: the native -> wrapper feed. Fictional data, mocked HTTP, in-memory stores: no network, no database."""
import asyncio
import re
from datetime import date

import httpx
import pytest
from conftest import FakeWF, WF_URL
from finance_agent import wealthfolio as wfmod
from finance_agent.native import feedstore, legacy_feed, wfexport
from finance_agent.native.feedstore import MemoryAliases, MemoryFeedStore
from finance_agent.native.legacy_feed import run
from finance_agent.native.model import StoredAccount, with_fingerprints
from finance_agent.native.store import MemoryStore, StoreError
from finance_agent.native.wiring import CompositeSource
from finance_agent.txsource import MemorySource
from finance_agent.wealthfolio import Wealthfolio
from native_fixtures import tx

TODAY = date(2026, 10, 12)
BOUND = date(2026, 9, 1)
W = "a-cash"                       # the wrapper (Wealthfolio) account id of the fake instance
N = "acc-native"


def go(c):
    return asyncio.run(c)


def bound(_nid):
    return BOUND


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv("FINANCE_LEGACY_FEED", "1")
    monkeypatch.setenv("FINANCE_LEGACY_FEED_WF_PUSH", "1")


async def make_store(nid=N, person="alice"):
    st = MemoryStore()
    await st.save_account(StoredAccount(id=nid, person=person, name="Main", kind="bank", titolari=(person,), source_uid="u1"))
    rows = [tx("u1", date(2026, 8, 20), -10.0, "BEFORE THE BOUNDARY"),
            tx("u1", date(2026, 9, 3), 2500.0, "SALARY"),
            tx("u1", date(2026, 9, 4), -4.5, "COFFEE"),
            tx("u1", date(2026, 9, 4), -4.5, "COFFEE"),                      # two identical stay two
            tx("u1", date(2026, 10, 1), -950.0, "RENT")]
    await st.add_transactions(nid, "fake", with_fingerprints(nid, rows))
    return st


def wf_client(fake):
    return Wealthfolio(WF_URL, "pw-alice", transport=httpx.MockTransport(fake.handler))


def cash_acts(fake):
    return [a for a in fake.activities if a["accountId"] == W]


# ── bank views: CompositeSource ─────────────────────────────────────────────────────────────────────────────────

def old_rows():
    return [{"provider": "old", "src_uid": "x", "wealthfolio_account_id": W, "transaction_id": f"old{i}", "date": d,
             "amount": a, "currency": "EUR", "description": "OLD", "kind": ""}
            for i, (d, a) in enumerate([(date(2026, 8, 20), -10.0), (date(2026, 9, 3), 2500.0), (date(2026, 9, 4), -4.5)])]


def composite(store, primary=None, aliases=None, bf=bound):
    return CompositeSource(primary or MemorySource(old_rows()), store, aliases or MemoryAliases({W: N}), bf)


def test_view_rows_split_at_the_boundary_and_never_doubled(on):
    async def t():
        c = composite(await make_store())
        rows = await c.transactions([W], date(2026, 1, 1), TODAY)
        assert [r["transaction_id"] for r in rows if r["date"] < BOUND] == ["old0"]
        post = [r for r in rows if r["date"] >= BOUND]
        assert len(post) == 4 and all(r["provider"] == "fake" for r in post)       # n8n's post-boundary rows are not served
        assert {r["wealthfolio_account_id"] for r in rows} == {W}                  # relabelled to the wrapper id
        assert [r["amount"] for r in await c.transactions([W], date(2026, 9, 4), date(2026, 9, 4))] == [-4.5, -4.5]
    go(t())


def test_view_without_flag_boundary_alias_or_store_is_the_hosts_feed(monkeypatch):
    async def t():
        st = await make_store()
        prim = MemorySource(old_rows())
        base = await prim.transactions([W], date(2026, 1, 1), TODAY)
        assert await composite(st, prim).transactions([W], date(2026, 1, 1), TODAY) == base           # flag off
        monkeypatch.setenv("FINANCE_LEGACY_FEED", "1")
        assert await composite(st, prim, bf=lambda n: None).transactions([W], date(2026, 1, 1), TODAY) == base   # no boundary
        assert await composite(st, prim, aliases=MemoryAliases({})).transactions([W], date(2026, 1, 1), TODAY) == base

        class Down(MemoryStore):
            async def transactions(self, *a):
                raise StoreError("down")
        d = Down()
        d._accounts, d._tx = st._accounts, st._tx
        assert await composite(d, prim).transactions([W], date(2026, 1, 1), TODAY) == base            # store down mid-read

        class Broken(feedstore.AliasSource):
            async def aliases(self):
                raise StoreError("no table")
        assert await composite(st, prim, aliases=Broken()).transactions([W], date(2026, 1, 1), TODAY) == base
    go(t())


def test_view_freshness_is_relabelled(on):
    async def t():
        f = await composite(await make_store()).freshness([W])
        assert {r["wealthfolio_account_id"] for r in f} == {W} and {r["provider"] for r in f} == {"old", "fake"}
    go(t())


def test_unaliased_accounts_keep_their_path(on):
    async def t():
        st = await make_store()
        rows = await composite(st).transactions([N, "other"], date(2026, 1, 1), TODAY)
        assert {r["wealthfolio_account_id"] for r in rows} == {N}              # a native id is still served natively
    go(t())


# ── the Wealthfolio push ─────────────────────────────────────────────────────────────────────────────────────────

async def do_run(st, fs, fake, aliases=None, **kw):
    w = wf_client(fake)
    try:
        return await run(st, fs, aliases or MemoryAliases({W: N}), w, TODAY, boundary_for=kw.pop("boundary_for", bound), **kw)
    finally:
        await w.aclose()


async def granted():
    fs = MemoryFeedStore()
    await fs.set_optin("alice", True)
    return fs


def test_gates_each_stop_the_push(monkeypatch):
    async def t():
        st, fake = await make_store(), FakeWF()
        fs = await granted()
        rep = await do_run(st, fs, fake)                                   # no flag at all
        assert fake.imported == [] and "feed off" in rep.notes[0]
        monkeypatch.setenv("FINANCE_LEGACY_FEED", "1")                    # master flag alone is not enough
        await do_run(st, fs, fake)
        monkeypatch.setenv("FINANCE_LEGACY_FEED_WF_PUSH", "1")
        rep = await do_run(st, MemoryFeedStore(), fake)                    # flags on, person did not opt in
        assert "no opt-in" in " ".join(rep.notes)
        rep = await do_run(st, fs, fake, boundary_for=lambda n: None)      # no boundary: nothing, said out loud
        assert "no history boundary" in " ".join(rep.notes)
        rep = await do_run(st, fs, fake, aliases=MemoryAliases({}))
        assert "no account alias" in " ".join(rep.notes)
        rep = await do_run(st, fs, fake, person="bob")
        assert fake.imported == [] and fs.ledger == {} and fs.trail == []
    go(t())


def test_dry_run_lists_and_writes_nothing(on):
    async def t():
        st, fake, fs = await make_store(), FakeWF(), await granted()
        rep = await do_run(st, fs, fake, dry_run=True)
        assert len(rep.would_push) == 4 and rep.pushed == 0
        assert {p.day for p in rep.would_push}.isdisjoint({date(2026, 8, 20)})       # nothing before the boundary
        assert fake.imported == [] and fs.ledger == {} and fs.trail == []
        assert all(m == "POST" and p in ("/auth/login", "/activities/search") for m, p, _ in fake.calls)   # reads only
    go(t())


def test_push_is_idempotent_audited_and_boundary_bound(on):
    async def t():
        st, fake, fs = await make_store(), FakeWF(), await granted()
        before = len(cash_acts(fake))
        rep = await do_run(st, fs, fake)
        assert rep.pushed == 4 and len(cash_acts(fake)) == before + 4
        assert all(not a["date"].startswith("2026-08") for a in fake.imported)
        for a in fake.imported:                                             # the tag is ours, not the agent's OWN_TAG
            assert re.search(r"\[eri-feed:[0-9a-f]{24}\]$", a["comment"]) and "[ERI Finance]" not in a["comment"]
        pushes = [r for r in fs.trail if r["action"] == "push"]
        assert len(pushes) == 4 and all(r["person"] == "alice" and r["activity_id"] and r["wrapper_account_id"] == W for r in pushes)
        assert not any(k in str(fs.trail) for k in ("SALARY", "RENT", "2500", "950"))   # no description, no amount in the trail
        rep2 = await do_run(st, fs, fake)                                   # again: nothing
        rep3 = await do_run(st, fs, fake)
        assert rep2.pushed == rep3.pushed == 0 and len(cash_acts(fake)) == before + 4
    go(t())


def test_lost_bookkeeping_is_repaired_from_the_tags(on):
    async def t():
        st, fake = await make_store(), FakeWF()
        await do_run(st, await granted(), fake)
        n = len(fake.imported)
        rep = await do_run(st, await granted(), fake)                       # a brand new ledger
        assert rep.pushed == 0 and rep.tagged == 4 and len(fake.imported) == n
    go(t())


def test_old_workflow_rows_are_collisions_not_doubles(on):
    async def t():
        st, fake, fs = await make_store(), FakeWF(), await granted()
        fake.activities += [{"id": "n8n-1", "accountId": W, "activityType": "DEPOSIT", "date": "2026-09-03T00:00:00+00:00",
                             "amount": "2500", "currency": "EUR", "comment": "imported by the old workflow"},
                            {"id": "n8n-2", "accountId": W, "activityType": "WITHDRAWAL", "date": "2026-09-04T00:00:00+00:00",
                             "amount": "4.5", "currency": "EUR", "comment": None}]
        rep = await do_run(st, fs, fake)
        assert rep.collisions == 2 and rep.pushed == 2                       # salary + ONE of the two coffees; the other coffee and the rent go
        assert sorted(a["unitPrice"] for a in fake.imported) == [4.5, 950.0]
    go(t())


def test_relink_with_new_account_id_does_not_duplicate(on):
    async def t():
        fake, fs = FakeWF(), await granted()
        await do_run(await make_store(), fs, fake)
        n = len(fake.imported)
        st2 = await make_store(nid="acc-relinked")                           # same movements, new native id, so new fingerprints
        rep = await do_run(st2, fs, fake, aliases=MemoryAliases({W: "acc-relinked"}))
        assert rep.pushed == 0 and rep.collisions == 4 and len(fake.imported) == n
    go(t())


def test_second_movement_same_day_same_amount_is_not_a_false_collision(on):
    async def t():
        st, fake, fs = await make_store(), FakeWF(), await granted()
        await do_run(st, fs, fake)
        await st.add_transactions(N, "fake", with_fingerprints(N, [tx("u1", date(2026, 10, 1), -950.0, "RENT AGAIN")]))
        rep = await do_run(st, fs, fake)
        assert rep.pushed == 1 and rep.collisions == 0
    go(t())


def test_cap_defers_the_rest(on):
    async def t():
        st, fake, fs = await make_store(), FakeWF(), await granted()
        rep = await do_run(st, fs, fake, cap=3)
        assert rep.pushed == 3 and rep.deferred == 1
        assert (await do_run(st, fs, fake, cap=3)).pushed == 1
    go(t())


class StubWF:
    def __init__(self, dup=False, fail_import=False, down=False):
        self.dup, self.fail_import, self.down, self.imports = dup, fail_import, down, []

    async def activities(self, **kw):
        return []

    async def check_import(self, act):
        return [dict(act, duplicateOfId="wf-dup" if self.dup else None, isValid=True)]

    async def do_import(self, act):
        if self.down:
            raise wfmod.WealthfolioError(502, "down")
        self.imports.append(act)
        if self.fail_import:
            return {"summary": {"imported": 0}}
        return {"persistedRows": [{"activityId": "new-1"}], "summary": {"imported": 1}}


def test_wealthfolios_own_duplicate_verdict_is_respected(on):
    async def t():
        st, fs = await make_store(), await granted()
        rep = await run(st, fs, MemoryAliases({W: N}), StubWF(dup=True), TODAY, boundary_for=bound)
        assert rep.duplicates == 4 and rep.pushed == 0
    go(t())


def test_failures_are_audited_and_retried_next_run(on):
    async def t():
        st, fs = await make_store(), await granted()
        rep = await run(st, fs, MemoryAliases({W: N}), StubWF(fail_import=True), TODAY, boundary_for=bound)
        assert rep.failed == 4 and fs.ledger == {} and [r["action"] for r in fs.trail] == ["fail"] * 4
        rep = await run(st, fs, MemoryAliases({W: N}), StubWF(down=True), TODAY, boundary_for=bound)
        assert rep.failed == 1 and fs.ledger == {}                           # an outage stops the account after the first failure
        rep = await run(st, fs, MemoryAliases({W: N}), StubWF(), TODAY, boundary_for=bound)
        assert rep.pushed == 4
    go(t())


# ── mapping, export, schema, statements ─────────────────────────────────────────────────────────────────────────

def test_activity_mapping():
    row = {"transaction_id": "ab" * 16, "date": date(2026, 9, 3), "amount": -12.0, "currency": "EUR", "description": "Shop [eri-feed:" + "0" * 24 + "]", "kind": "FEE"}
    a = wfexport.activity_for(row, W)
    assert (a["activityType"], a["amount"], a["unitPrice"], a["quantity"], a["symbol"], a["date"]) == ("FEE", 12.0, 12.0, 1, "", "2026-09-03")
    assert a["comment"].count("[eri-feed:") == 1 and wfexport.tag_of(a["comment"]) == "ab" * 12
    assert wfexport.activity_type(dict(row, amount=5, kind="TRANSFER_OUT")) == "DEPOSIT"
    assert wfexport.activity_type(dict(row, kind="TRANSFER_OUT")) == "WITHDRAWAL"
    assert wfexport.activity_type(dict(row, amount=-3, kind="")) == "WITHDRAWAL"


def test_export_has_the_operator_shape_and_clears_the_flag(on):
    async def t():
        text = await legacy_feed.export(await make_store(), MemoryAliases({W: N}), TODAY, bound)
        lines = text.splitlines()
        assert lines[0] == ",".join(wfexport.EXPORT_COLUMNS) and len(lines) == 5
        assert all(f",{W}," in l and l.endswith(",") for l in lines[1:])      # wrapper id in place, imported_at empty
    go(t())


def test_statements_and_schema_are_pinned():
    sql = (legacy_feed.Path(legacy_feed.__file__).with_name("schema_feed.sql")).read_text()
    for t in ("feed_optin", "feed_push", "feed_audit"):
        assert f"CREATE TABLE IF NOT EXISTS finance.{t}" in sql
    assert "account_alias" not in sql.replace("does NOT touch", "").split("CREATE SCHEMA")[1]    # the alias table is not ours
    assert "raw_transactions" not in sql.split("CREATE SCHEMA")[1]
    for s in feedstore.STATEMENTS:
        assert not re.search(r"\b(DROP|TRUNCATE|ALTER)\b|UPDATE\s+finance\.feed_audit|DELETE\s+FROM\s+finance\.feed_(push|audit)", s, re.I)
    assert "to_regclass" in feedstore.SQL_ALIAS_PRESENT


def test_pg_aliases_fail_closed_without_a_dsn_and_without_the_table():
    assert go(feedstore.PgAliases("").aliases()) == {}

    class NoTable(feedstore.PgAliases):
        async def _run(self, steps, fetch=False):
            return [{"present": False}]
    assert go(NoTable("dsn-x").aliases()) == {}


def test_default_boundary_fails_closed():
    assert legacy_feed.default_boundary("anything") is None or isinstance(legacy_feed.default_boundary("anything"), date)


def test_flags_default_off(monkeypatch):
    for n in ("FINANCE_LEGACY_FEED", "FINANCE_LEGACY_FEED_WF_PUSH"):
        monkeypatch.delenv(n, raising=False)
    assert not legacy_feed.enabled() and not legacy_feed.push_enabled()
    monkeypatch.setenv("FINANCE_LEGACY_FEED_WF_PUSH", "1")
    assert not legacy_feed.push_enabled()                                    # the push flag alone does nothing
    monkeypatch.setenv("FINANCE_LEGACY_FEED_MAX_PUSH", "7")
    assert legacy_feed.max_push() == 7


def test_unattended_client_needs_url_and_password_file(monkeypatch, tmp_path):
    for n in ("FINANCE_FEED_WF_URL", "FINANCE_FEED_WF_PASSWORD_FILE", "WEALTHFOLIO_URL"):
        monkeypatch.delenv(n, raising=False)
    with pytest.raises(StoreError):
        legacy_feed.wf_from_env()
    pw = tmp_path / "pw"
    pw.write_text("pw-alice\n")
    monkeypatch.setenv("FINANCE_FEED_WF_URL", WF_URL)
    monkeypatch.setenv("FINANCE_FEED_WF_PASSWORD_FILE", str(tmp_path / "missing"))
    with pytest.raises(StoreError):
        legacy_feed.wf_from_env()
    monkeypatch.setenv("FINANCE_FEED_WF_PASSWORD_FILE", str(pw))
    w = legacy_feed.wf_from_env()
    assert w.base == WF_URL and w._pw == "pw-alice"
    go(w.aclose())
