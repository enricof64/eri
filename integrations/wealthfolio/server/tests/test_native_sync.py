# SPDX-License-Identifier: MPL-2.0
"""SPEC §904: the sync job is idempotent, survives one bad bank and writes the freshness ledger."""
import asyncio
from datetime import date, datetime, timedelta, timezone

from native_fixtures import NOW, TODAY, tx

from finance_agent.native import service
from finance_agent.native.budget import MemoryLedger
from finance_agent.native.model import Connection, FeedAccount, FeedBalance, StoredAccount
from finance_agent.native.providers import BankFeedProvider, ConsentExpired, ConsentStart, ProviderError
from finance_agent.native.store import MemoryStore
from finance_agent.native.sync import SyncReport, health_cards, sync_all


def run(c):
    return asyncio.run(c)


class FakeProvider(BankFeedProvider):
    id = "fake"

    def __init__(self, rows=None, fail=None, balance=1500.0):
        self.rows, self.fail, self.balance, self.asked = rows or [], fail, balance, []

    async def institutions(self, country):
        return []

    async def start_consent(self, institution_id, country, redirect_url, state, valid_days):
        return ConsentStart(url="https://bank.example/consent", state=state, valid_until=NOW + timedelta(days=valid_days))

    async def complete_consent(self, code, person):
        c = Connection(id="sess-" + code, provider="fake", institution_id="XX:Example Bank",
                       institution_name="Example Bank", person=person, consent_expires_at=NOW + timedelta(days=90))
        return c, [FeedAccount(uid="u1", name="Current", mask="1234"), FeedAccount(uid="u2", name="Saver", kind="savings")]

    async def balances(self, connection, account_uid):
        if self.fail:
            raise self.fail
        return [FeedBalance(account_uid, self.balance, "EUR", TODAY)]

    async def transactions(self, connection, account_uid, since, until):
        self.asked.append((account_uid, since, until))
        if self.fail:
            raise self.fail
        return [t for t in self.rows if t.account_uid == account_uid and since <= t.booked_at <= until]


async def linked(store, provider):
    st = await service.start_link(store, provider, "carol", "XX:Example Bank", "XX", "https://eri.example/cb", ledger=MemoryLedger())
    conn, accs = await service.complete_link(store, provider, "carol", st.state, "c1")
    return conn, accs


def test_linking_a_bank_needs_the_state_it_started_and_belongs_to_that_person():
    async def go():
        st, p = MemoryStore(), FakeProvider()
        start = await service.start_link(st, p, "carol", "XX:Example Bank", "XX", "https://eri.example/cb", ledger=MemoryLedger())
        pending = [c.id for c in await st.connections("carol")]
        try:
            await service.complete_link(st, p, "mallory", start.state, "c1")
            other = "accepted"
        except ProviderError:
            other = "refused"
        try:
            await service.complete_link(st, p, "carol", "forged-state", "c1")
            forged = "accepted"
        except ProviderError:
            forged = "refused"
        conn, accs = await service.complete_link(st, p, "carol", start.state, "c1")
        return pending, other, forged, conn, accs, [c.id for c in await st.connections("carol")], await st.accounts("carol")
    pending, other, forged, conn, accs, after, stored = run(go())
    assert pending == ["pending:" + pending[0][8:]] and other == forged == "refused"
    assert after == ["sess-c1"] and [(a.source_uid, a.mask, a.institution) for a in stored] == [
        ("u1", "1234", "Example Bank"), ("u2", "", "Example Bank")]
    assert all(a.titolari == ("carol",) and a.id.startswith("acc-") for a in stored)


def test_first_sync_reads_90_days_and_a_second_one_changes_nothing():
    async def go():
        st, p = MemoryStore(), FakeProvider([tx("u1", date(2026, 10, 1), -10.0, "SHOP"), tx("u1", date(2026, 10, 1), -10.0, "SHOP"),
                                             tx("u1", date(2026, 7, 1), -99.0, "TOO OLD")])
        await linked(st, p)
        r1 = await sync_all(st, lambda pid: p, TODAY, now=NOW)
        r2 = await sync_all(st, lambda pid: p, TODAY, now=NOW)
        acc = next(a for a in await st.accounts("carol") if a.source_uid == "u1")
        rows = await st.transactions([acc.id], date(2026, 1, 1), TODAY)
        return r1, r2, p.asked, rows, acc, await st.health([acc.id])
    r1, r2, asked, rows, acc, health = run(go())
    assert (r1.inserted, r1.skipped, r2.inserted, r2.skipped) == (2, 0, 0, 2) and not r1.errors and not r1.expired
    assert asked[0][1] == TODAY - timedelta(days=90)                       # first pass: 90 days back
    assert asked[2][1] == date(2026, 10, 1) - timedelta(days=7)            # then the last day seen minus a week of overlap
    assert [r["amount"] for r in rows] == [-10.0, -10.0] and acc.balance == 1500.0 and not acc.manual
    assert health[0].state == "ok" and health[0].last_data_at == date(2026, 10, 1)


def test_late_booked_movements_inside_the_overlap_are_picked_up():
    async def go():
        st, p = MemoryStore(), FakeProvider([tx("u1", date(2026, 10, 1), -10.0, "SHOP")])
        await linked(st, p)
        await sync_all(st, lambda pid: p, TODAY, now=NOW)
        p.rows.append(tx("u1", date(2026, 9, 28), -7.0, "LATE BOOKED"))          # the bank books it a few days late
        r = await sync_all(st, lambda pid: p, TODAY, now=NOW)
        return r
    assert run(go()).inserted == 1


def test_an_expired_consent_is_recorded_without_calling_the_bank():
    async def go():
        st, p = MemoryStore(), FakeProvider()
        conn, _ = await linked(st, p)
        conn.consent_expires_at = NOW - timedelta(days=1)
        await st.save_connection(conn)
        p.asked.clear()
        rep = await sync_all(st, lambda pid: p, TODAY, now=NOW)
        accs = await st.accounts("carol")
        return rep, p.asked, (await st.connections("carol"))[0], await st.health([a.id for a in accs]), accs
    rep, asked, conn, health, accs = run(go())
    assert rep.expired == ["Example Bank"] and asked == [] and conn.state == "expired"
    assert {h.state for h in health} == {"expired"}


def _answered(status):
    e = ProviderError(f"Enable Banking answered {status}")
    e.status = status
    return e


def test_a_bank_that_fails_is_marked_in_error_and_the_other_connections_still_sync():
    async def go():
        st = MemoryStore()
        bad, good = FakeProvider(fail=_answered(500)), FakeProvider([tx("u1", date(2026, 10, 1), -1.0, "X")])
        await linked(st, bad)
        # a second connection of another person, with its own provider
        c2 = Connection(id="sess-2", provider="good", institution_id="", institution_name="Other Bank", person="dave",
                        consent_expires_at=NOW + timedelta(days=30))
        await st.save_connection(c2)
        await st.save_account(StoredAccount(id="acc-d", person="dave", name="D", connection_id="sess-2", source_uid="u1",
                                            titolari=("dave",)))
        rep = await sync_all(st, lambda pid: bad if pid == "fake" else good, TODAY, now=NOW)
        return rep, {c.id: c for c in await st.connections()}, await st.transactions(["acc-d"], date(2026, 1, 1), TODAY)
    rep, conns, rows = run(go())
    assert rep.errors == ["Example Bank: provider_error:500"] and conns["sess-c1"].state == "error" and conns["sess-c1"].last_error == "provider_error:500"
    assert conns["sess-2"].state == "ok" and len(rows) == 1


def test_an_unknown_provider_is_reported_and_does_not_stop_the_job():
    async def go():
        st = MemoryStore()
        await st.save_connection(Connection(id="s", provider="nope", institution_id="", institution_name="B", person="carol"))
        def pf(pid):
            raise ProviderError("unknown provider")
        return await sync_all(st, pf, TODAY, now=NOW)
    assert run(go()).errors == ["nope: unknown provider"]


def test_the_expired_error_class_is_what_the_provider_raises_for_a_lapsed_consent():
    async def go():
        st, p = MemoryStore(), FakeProvider(fail=ConsentExpired("over"))
        await linked(st, p)
        return await sync_all(st, lambda pid: p, TODAY, now=NOW), (await st.connections("carol"))[0]
    rep, conn = run(go())
    assert rep.expired == ["Example Bank"] and conn.state == "expired" and not rep.errors


def test_attention_cards_say_when_a_consent_is_ending_or_over_or_the_feed_failed():
    async def go():
        st, p = MemoryStore(), FakeProvider()
        conn, accs = await linked(st, p)
        out = {}
        for label, delta in (("later", 60), ("soon", 10), ("very soon", 2), ("over", -1)):
            conn.consent_expires_at = NOW + timedelta(days=delta)
            await st.save_connection(conn)
            from finance_agent.native.model import Health
            for a in accs:
                await st.save_health(Health(a.id, None, NOW, conn.consent_expires_at, "ok", ""))
            out[label] = [(c.kind, c.severity, c.detail) for c in await health_cards(st, "carol", TODAY, NOW)]
        for a in accs:
            await st.save_health(Health(a.id, None, NOW, None, "error", "the last sync failed"))
        out["error"] = [(c.kind, c.severity, c.detail) for c in await health_cards(st, "carol", TODAY, NOW)]
        return out
    out = run(go())
    assert out["later"] == []
    assert out["soon"] == [("consent_expiring", "warn", "the consent ends in 10 days (2026-10-22)")]
    assert out["very soon"][0][1] == "alert" and out["over"] == [("consent_expiring", "alert", "the consent is over: link the bank again")]
    assert out["error"] == [("frozen_account", "warn", "the last sync failed")]
