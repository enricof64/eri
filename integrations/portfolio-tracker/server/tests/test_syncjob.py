# SPDX-License-Identifier: MPL-2.0
"""G4: the scheduled sync pass: due/not due, backoff, lock, consent alarms (14/7/3/1 + over), failure streak, per-person status
route and health. Fake provider, memory store, ledger and notifier; invented people (carol, dave); nothing reaches a bank."""
import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone

import pytest
from native_fixtures import CAROL, NOW, TODAY, seed

from finance_agent import scopes
from finance_agent.native import syncjob
from finance_agent.native.budget import MemoryLedger
from finance_agent.native.model import Connection, FeedTransaction, StoredAccount
from finance_agent.native.providers import BankFeedProvider, ProviderError
from finance_agent.native.store import MemoryStore

DAVE = {"X-Brain-User": "dave", "X-Brain-Connectors": ""}
CANARY = "ZX-CANARY-9931"          # an amount, a description and a bank error text: none may reach a log, a notice or a status


def run(c):
    return asyncio.run(c)


class Bank(BankFeedProvider):
    id = "fake"
    fail = None
    calls = 0

    async def institutions(self, country):
        return []

    async def start_consent(self, *a, **k):
        raise NotImplementedError

    async def complete_consent(self, *a, **k):
        raise NotImplementedError

    async def balances(self, connection, account_uid):
        return []

    async def transactions(self, connection, account_uid, since, until):
        Bank.calls += 1
        if Bank.fail:
            raise Bank.fail
        return [FeedTransaction(account_uid=account_uid, booked_at=TODAY, amount=-12.34, description=CANARY)]


class Notices:
    def __init__(self, ok=True):
        self.sent, self.ok = [], ok

    async def __call__(self, person, title, body):
        if self.ok:
            self.sent.append((person, title, body))
        return self.ok


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("FINANCE_NATIVE_ENABLED", "1")
    monkeypatch.setenv("FINANCE_NATIVE_USERS", "carol,dave")
    monkeypatch.delenv("FINANCE_SYNC_INTERVAL_HOURS", raising=False)
    Bank.fail, Bank.calls = None, 0


async def world(consent_days=60, dave=False):
    st = await seed(MemoryStore())
    c = (await st.connections("carol"))[0]
    c.consent_expires_at = NOW + timedelta(days=consent_days) if consent_days is not None else None
    await st.save_connection(c)
    if dave:
        await st.save_connection(Connection(id="sess-d", provider="fake", institution_id="XX:Bank D", institution_name="Bank D",
                                            person="dave", consent_expires_at=NOW + timedelta(days=60)))
        await st.save_account(StoredAccount(id="acc-d", person="dave", name="Dave main", titolari=("dave",), connection_id="sess-d",
                                            source_uid="uid-d", institution="Bank D"))
    return st


def passer(st, ss, ledger, n, now, **kw):
    kw.setdefault("is_native", lambda p: True)
    return syncjob.run_pass(st, ss, lambda pid: Bank(), TODAY, ledger=ledger, notifier=n, now=now, **kw)


def test_first_pass_syncs_every_due_connection_and_writes_status():
    async def go():
        st, ss, led, n = await world(dave=True), syncjob.MemorySyncStatus(), MemoryLedger(), Notices()
        rep = await passer(st, ss, led, n, NOW)
        return rep, await ss.rows(), await ss.last_pass()
    rep, rows, last = run(go())
    assert (rep.persons, rep.connections, rep.synced, rep.failed) == (2, 2, 2, 0)
    assert {r["person"] for r in rows} == {"carol", "dave"}
    r = next(x for x in rows if x["person"] == "carol")
    assert r["last_success_at"] == NOW and r["next_run_at"] == NOW + timedelta(hours=6) and r["failure_streak"] == 0
    assert last["finished_at"] == NOW and last["connections"] == 2


def test_not_due_is_skipped_force_overrides_and_the_guard_keeps_it_idempotent():
    async def go():
        st, ss, led, n = await world(), syncjob.MemorySyncStatus(), MemoryLedger(), Notices()
        await passer(st, ss, led, n, NOW)
        first = Bank.calls
        again = await passer(st, ss, led, n, NOW + timedelta(hours=1))
        forced = await passer(st, ss, led, n, NOW + timedelta(hours=2), force=True)
        return first, again, forced, Bank.calls, await ss.get("sess-1")
    first, again, forced, calls, row = run(go())
    assert again.skipped_not_due == 1 and again.synced == 0
    assert calls == first                                         # forced run: the call guard made no second bank call the same day
    assert forced.failed == 0 and row["failure_streak"] == 0


def test_failure_backs_off_exponentially_up_to_the_cap_and_recovers():
    async def go():
        st, ss, led, n = await world(), syncjob.MemorySyncStatus(), MemoryLedger(), Notices()
        Bank.fail = ProviderError("bank said " + CANARY)
        t, nexts = NOW, []
        for _ in range(7):
            await passer(st, ss, led, n, t, force=True)
            r = await ss.get("sess-1")
            nexts.append(r["next_run_at"] - t)
            t = t + timedelta(days=1)                              # a new day each time: the guard allows a new call
        Bank.fail = None
        await passer(st, ss, led, n, t)
        return nexts, await ss.get("sess-1")
    nexts, row = run(go())
    assert nexts[:4] == [timedelta(hours=h) for h in (6, 12, 24, 24)] and max(nexts) == timedelta(hours=24)
    assert row["failure_streak"] == 0 and row["last_error_class"] == "" and row["last_result"] == "ok"


def test_lock_allows_one_pass_at_a_time():
    async def go():
        ss = syncjob.MemorySyncStatus()
        async with ss.lock() as a:
            async with ss.lock() as b:
                inner = b
            held = a
        async with ss.lock() as again:
            pass
        return held, inner, again
    assert run(go()) == (True, False, True)


@pytest.mark.parametrize("days,expect", [(20, 0), (14, 1), (9, 1), (7, 1), (3, 1), (1, 1)])
def test_consent_alarm_thresholds(days, expect):
    async def go():
        st, ss, led, n = await world(consent_days=days), syncjob.MemorySyncStatus(), MemoryLedger(), Notices()
        await passer(st, ss, led, n, NOW)
        return n.sent
    sent = run(go())
    assert len(sent) == expect
    if expect:
        person, title, body = sent[0]
        assert person == "carol" and "Example Bank" in body
        assert not any(ch.isdigit() and "€" in body for ch in body) and "€" not in body


def test_each_threshold_alarms_once_and_a_renewed_consent_rearms():
    async def go():
        st, ss, led, n = await world(consent_days=14), syncjob.MemorySyncStatus(), MemoryLedger(), Notices()
        await passer(st, ss, led, n, NOW)
        await passer(st, ss, led, n, NOW + timedelta(hours=7))                     # same threshold: nothing new
        c14 = len(n.sent)
        for d in (7, 3, 1):                                                         # 6.x days left, 2.x, 0.x -> ceil 7, 3, 1
            await passer(st, ss, led, n, NOW + timedelta(days=14 - d))
        c_all = len(n.sent)
        conn = (await st.connections("carol"))[0]
        conn.consent_expires_at = NOW + timedelta(days=200)                         # renewed: a new end date
        await st.save_connection(conn)
        await passer(st, ss, led, n, NOW + timedelta(days=30))
        later = (await st.connections("carol"))[0]
        later.consent_expires_at = NOW + timedelta(days=30, hours=20)               # ends again soon
        await st.save_connection(later)
        await passer(st, ss, led, n, NOW + timedelta(days=30, hours=1))
        return c14, c_all, len(n.sent)
    c14, c_all, final = run(go())
    assert (c14, c_all) == (1, 4) and final == 5


def test_a_missed_pass_sends_only_the_smallest_threshold_crossed():
    async def go():
        st, ss, led, n = await world(consent_days=2), syncjob.MemorySyncStatus(), MemoryLedger(), Notices()
        await passer(st, ss, led, n, NOW)
        return n.sent
    sent = run(go())
    assert len(sent) == 1 and "2 days" in sent[0][2]


def test_expired_consent_alarms_once_and_does_not_double_with_the_streak():
    async def go():
        st, ss, led, n = await world(consent_days=-1), syncjob.MemorySyncStatus(), MemoryLedger(), Notices()
        for i in range(4):
            await passer(st, ss, led, n, NOW + timedelta(days=i), force=True)
        return n.sent, await ss.get("sess-1")
    sent, row = run(go())
    assert [t for _, t, _ in sent] == ["Bank consent over"] and row["last_error_class"] == "consent_expired"


def test_failure_streak_alarm_once_per_streak_with_no_bank_text():
    async def go():
        st, ss, led, n = await world(), syncjob.MemorySyncStatus(), MemoryLedger(), Notices()
        Bank.fail = ProviderError("upstream " + CANARY)
        for i in range(5):
            await passer(st, ss, led, n, NOW + timedelta(days=i), force=True)
        return n.sent
    sent = run(go())
    assert len(sent) == 1 and sent[0][1] == "Bank sync failing" and "provider_error" in sent[0][2] and CANARY not in sent[0][2]


def test_undelivered_alarm_is_retried_next_pass_and_a_crashing_notifier_stops_nothing():
    async def go():
        st, ss, led = await world(consent_days=3), syncjob.MemorySyncStatus(), MemoryLedger()
        down = Notices(ok=False)
        r1 = await passer(st, ss, led, down, NOW)
        up = Notices()
        r2 = await passer(st, ss, led, up, NOW + timedelta(hours=7))

        async def boom(*a):
            raise RuntimeError("x")
        st2, ss2 = await world(consent_days=3), syncjob.MemorySyncStatus()
        r3 = await passer(st2, ss2, MemoryLedger(), boom, NOW)
        return r1, r2, up.sent, r3
    r1, r2, sent, r3 = run(go())
    assert r1.alarms_pending == 1 and r1.alarms_sent == 0 and r2.alarms_sent == 1 and len(sent) == 1
    assert r3.synced == 1 and r3.alarms_pending == 1


def test_dry_run_plans_and_writes_nothing():
    async def go():
        st, ss, led, n = await world(consent_days=2), syncjob.MemorySyncStatus(), MemoryLedger(), Notices()
        rep = await passer(st, ss, led, n, NOW, dry_run=True)
        return rep, await ss.rows(), await ss.last_pass(), n.sent
    rep, rows, last, sent = run(go())
    assert len(rep.planned) == 1 and rows == [] and last is None and sent == [] and Bank.calls == 0


def test_wrapper_people_are_not_synced():
    async def go():
        st, ss, led, n = await world(dave=True), syncjob.MemorySyncStatus(), MemoryLedger(), Notices()
        rep = await passer(st, ss, led, n, NOW, is_native=lambda p: p == "carol")
        return rep, [r["person"] for r in await ss.rows()]
    rep, people = run(go())
    assert people == ["carol"] and rep.persons == 1


def test_logs_carry_no_amount_description_bank_text_or_names(caplog):
    caplog.set_level(logging.INFO)

    async def go():
        st, ss, led, n = await world(consent_days=3), syncjob.MemorySyncStatus(), MemoryLedger(), Notices()
        await passer(st, ss, led, n, NOW)
        Bank.fail = ProviderError("boom " + CANARY)
        await passer(st, ss, led, n, NOW + timedelta(days=1), force=True)
    run(go())
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert text and CANARY not in text and "12.34" not in text
    assert "carol" not in text and "Example Bank" not in text and "sess-1" not in text


def test_health_reports_never_ran_ok_stale_and_overdue():
    async def go():
        st, ss, led, n = await world(), syncjob.MemorySyncStatus(), MemoryLedger(), Notices()
        h0 = await syncjob.health(st, ss, NOW)
        await passer(st, ss, led, n, NOW)
        h1 = await syncjob.health(st, ss, NOW + timedelta(hours=1))
        h2 = await syncjob.health(st, ss, NOW + timedelta(hours=20))
        empty = await syncjob.health(MemoryStore(), syncjob.MemorySyncStatus(), NOW)
        return h0, h1, h2, empty
    h0, h1, h2, empty = run(go())
    assert h0["reason"] == "never_ran" and not h0["ok"]
    assert h1["ok"] and h1["overdue"] == 0
    assert not h2["ok"] and h2["reason"] == "pass_stale"
    assert empty["ok"] and empty["reason"] == "no_connections"


def test_consent_days_left_rounds_up():
    assert syncjob.days_left(NOW + timedelta(hours=1), NOW) == 1
    assert syncjob.days_left(NOW + timedelta(days=7), NOW) == 7
    assert syncjob.days_left(NOW - timedelta(hours=1), NOW) == 0 and syncjob.days_left(None, NOW) is None


# ── the per-person routes ──────────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def w(client, monkeypatch):
    from finance_agent import app as appmod
    st = run(world(dave=True))
    ss = syncjob.MemorySyncStatus()
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    monkeypatch.setenv("FINANCE_SCOPES", json.dumps({}))
    appmod.app.state.native_store, appmod.app.state.sync_status = st, ss
    appmod.app.state.clock = lambda: NOW
    run(passer(st, ss, MemoryLedger(), Notices(), NOW))
    yield client
    for k in ("native_store", "sync_status", "clock"):
        setattr(appmod.app.state, k, None)
    scopes.bind({})


P = "/app/view/v1/native/sync"


def test_status_route_is_per_person_and_opaque(w):
    d = w.get(P + "/status", headers=CAROL).json()
    assert len(d["connections"]) == 1
    c = d["connections"][0]
    assert c["bank"] == "Example Bank" and c["last_result"] == "ok" and c["consent_days_left"] == 60
    assert c["failure_streak"] == 0 and c["next_run_at"].startswith("2026-10-12T14:00")
    blob = json.dumps(d)
    assert "sess-1" not in blob and "uid-main" not in blob and "Bank D" not in blob
    other = w.get(P + "/status", headers=DAVE).json()["connections"]
    assert [x["bank"] for x in other] == ["Bank D"]


def test_health_route_and_the_hidden_openapi(w):
    h = w.get(P + "/health", headers=CAROL).json()
    assert h["ok"] and h["connections"] == 1 and set(h) == {"ok", "reason", "last_pass_at", "connections", "overdue", "failing"}
    assert not any("/sync/status" in p for p in w.get("/openapi.json").json()["paths"])


def test_routes_need_the_view_flag_and_the_native_store(client, monkeypatch):
    monkeypatch.delenv("FINANCE_VIEW_ENABLED", raising=False)
    assert client.get(P + "/status", headers=CAROL).status_code == 404


def test_assist_notifier_uses_the_scoped_route_with_its_own_secret(tmp_path, monkeypatch):
    """The finance agent must call ONLY the notify-only route, with the secret from its token file (never the internal token route)."""
    import httpx
    tok = tmp_path / "tok"
    tok.write_text("route-secret\n")
    seen = []

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, headers=None, json=None):
            seen.append((url, headers, json))
            return httpx.Response(200)
    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    n = syncjob.AssistNotifier.from_env({"FINANCE_NOTIFY_URL": "http://assist.example.org:8790/", "FINANCE_NOTIFY_TOKEN_FILE": str(tok)})
    assert run(n("carol", "Bank sync failing", "provider_error")) is True
    url, headers, payload = seen[0]
    assert url == "http://assist.example.org:8790/v1/internal/finance-notify"
    assert headers == {"Authorization": "Bearer route-secret"}
    assert payload["user_id"] == "carol" and payload["severity"] == "warning"
