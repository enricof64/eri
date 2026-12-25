# SPDX-License-Identifier: MPL-2.0
"""SPEC §932: the bank call-budget guard and session adoption. Fake transport, memory stores, invented data; no network."""
import asyncio
import json
import os
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from finance_agent.native import adopt, budget, rawcrypto
from finance_agent.native.enable_banking import EnableBankingProvider
from finance_agent.native.model import Connection, FeedAccount, FeedBalance, StoredAccount
from finance_agent.native.providers import (AdoptionError, BankFeedProvider, BudgetExceeded, ConnectionPolicy, ConsentExpired,
                                            ConsentStart, RateLimited)
from finance_agent.native.rawledger import MemoryRawStore, RawSink
from finance_agent.native.rawsync import RawFeed
from finance_agent.native.store import MemoryStore, StoreError
from finance_agent.native.sync import sync_all

PEM = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
    serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
TODAY = date(2026, 10, 12)
NOW = datetime(2026, 10, 12, 8, 0, tzinfo=timezone.utc)
IBAN = "FR7600001000020000000000150"        # invented
MARK = "ZZ-MARKER-DESCRIPTION"


def run(c):
    return asyncio.run(c)


def entry(ref, day, amount, status="BOOK"):
    return {"transaction_amount": {"amount": f"{abs(amount):.2f}", "currency": "EUR"}, "booking_date": day,
            "credit_debit_indicator": "DBIT", "creditor": {"name": "Cafe"}, "remittance_information": [MARK], "status": status,
            "entry_reference": ref}


class Bank:
    """The bank's side: counts every request per account and endpoint, can page, can answer 429, serves /sessions/{id}."""

    def __init__(self, uids=("u1", "u2"), pages=1):
        self.uids, self.pages, self.calls, self.headers = uids, pages, [], []
        self.limit_429 = False
        self.session = None          # (status code, body) for GET /sessions/{id}

    def handler(self, req: httpx.Request) -> httpx.Response:
        p, q = req.url.path, dict(req.url.params)
        self.calls.append((req.method, p, q.get("transaction_status", "")))
        self.headers.append({k.lower() for k in req.headers})
        if p.startswith("/sessions/") and req.method == "GET":
            st, body = self.session or (404, {"error": "unknown"})
            return httpx.Response(st, json=body)
        if self.limit_429:
            return httpx.Response(429, json={"error": "ASPSP_RATE_LIMIT_EXCEEDED"}, headers={"retry-after": "60"})
        uid = p.split("/")[2] if p.startswith("/accounts/") else ""
        if p.endswith("/details"):
            return httpx.Response(200, json={"account_id": {"iban": IBAN}})
        if p.endswith("/balances"):
            return httpx.Response(200, json={"balances": [{"balance_type": "CLBD", "balance_amount": {"amount": "10.00", "currency": "EUR"}}]})
        if p.endswith("/transactions"):
            if q.get("transaction_status") == "PDNG":
                return httpx.Response(200, json={"transactions": []})
            k = q.get("continuation_key", "")
            n = int(k) if k else 1
            body = {"transactions": [entry(f"{uid}-{n}", "2026-10-10", 5.0 + n)]}
            if n < self.pages:
                body["continuation_key"] = str(n + 1)
            return httpx.Response(200, json=body)
        return httpx.Response(404, json={})

    def provider(self):
        return EnableBankingProvider("app", PEM, client=httpx.AsyncClient(transport=httpx.MockTransport(self.handler)),
                                     clock=lambda: 1_800_000_000)

    def n(self, uid=None, ep=None):
        return len([c for c in self.calls if c[1].startswith("/accounts/") and (uid is None or f"/{uid}/" in c[1])
                    and (ep is None or c[1].endswith(ep))])


async def world(uids=("u1", "u2")):
    st = MemoryStore()
    await st.save_connection(Connection(id="sess-1", provider="enable_banking", institution_id="FR:Example Bank",
                                        institution_name="Example Bank", person="carol",
                                        consent_expires_at=NOW + timedelta(days=60), last_ok_at=NOW))
    for i, u in enumerate(uids):
        await st.save_account(StoredAccount(id=f"acc-{i}", person="carol", name=f"Account {i}", kind="bank", titolari=("carol",),
                                            connection_id="sess-1", source_uid=u, institution="Example Bank"))
    return st


def feed(tmp_path):
    key = tmp_path / "k"
    if not key.exists():
        rawcrypto.genkey(str(key))
    env = {rawcrypto.KEY_FILE_ENV: str(key)}
    return RawFeed(RawSink(MemoryRawStore(), master=lambda: rawcrypto.load_master(env)))


async def go(st, bank, ledger, now=NOW, raw=None, **kw):
    p = bank.provider()
    return await sync_all(st, lambda _id: p, now.date(), now=now, raw=raw, ledger=ledger, **kw)


# -- policy -----------------------------------------------------------------------------------------------------------------
def test_policy_roundtrip_and_the_restricted_policy_cannot_be_widened():
    p = ConnectionPolicy(max_calls_per_day=6, endpoints=("transactions", "balances"), boundary_date=date(2026, 9, 1),
                         external_consumer=True, external_reserved_per_day=2)
    assert ConnectionPolicy.from_dict(p.to_dict()) == p and p.allowance() == 4
    r = ConnectionPolicy(one_fetch_per_day=True, max_calls_per_day=9, endpoints=("transactions", "pending", "details"))
    assert (r.max_calls_per_day, r.endpoints, r.allowance()) == (1, ("transactions",), 1)
    assert ConnectionPolicy.restricted(external_consumer=True).allowance() == 0
    assert ConnectionPolicy(max_calls_per_day=2, external_reserved_per_day=5).allowance() == 0


@pytest.mark.parametrize("raw", [False, True])
@pytest.mark.parametrize("have_ref", [False, True])
@pytest.mark.parametrize("policy", [ConnectionPolicy(), ConnectionPolicy(max_calls_per_day=2), ConnectionPolicy(max_calls_per_day=1),
                                    ConnectionPolicy.restricted(), ConnectionPolicy(external_reserved_per_day=3)])
def test_static_proof_worst_case_never_exceeds_the_allowance(policy, raw, have_ref):
    n = budget.worst_case_calls(policy, raw, have_ref)
    assert n <= policy.allowance()
    if policy.allowance() >= 1:
        assert budget.plan_calls(policy, raw, have_ref)[0][0] in ("details", "transactions") and n >= 1


# -- acceptance (1)(2): provable counts, raw on/off, paging; (2) second run is a no-op ----------------------------------------
@pytest.mark.parametrize("raw_on,expected", [(False, 2), (True, 4)])
def test_a_full_sync_makes_at_most_the_policy_calls_per_account_and_a_second_one_none(tmp_path, raw_on, expected):
    async def case():
        st, bank, ledger = await world(), Bank(), budget.MemoryLedger()
        raw = feed(tmp_path) if raw_on else None
        r1 = await go(st, bank, ledger, raw=raw)
        first = {u: bank.n(u) for u in ("u1", "u2")}
        r2 = await go(st, bank, ledger, raw=raw)
        return r1, r2, first, {u: bank.n(u) for u in ("u1", "u2")}, ledger
    r1, r2, first, after, ledger = run(case())
    assert first == {"u1": expected, "u2": expected} and r1.calls == 2 * expected and r1.accounts == 2
    assert after == first and r2.calls == 0 and len(r2.deferred) == 2 and all(("daily_budget" in d or "already_synced_today" in d) for d in r2.deferred)
    assert not r1.errors and r1.inserted == 2


def test_paging_counts_and_a_page_over_the_allowance_defers_instead_of_exceeding(tmp_path):
    async def case():
        st, bank, ledger = await world(("u1",)), Bank(("u1",), pages=3), budget.MemoryLedger()
        rep = await go(st, bank, ledger, raw=feed(tmp_path))                  # details + 3 pages + pending + balance = 6 > 4
        return rep, bank.n("u1"), (await ledger.used("sess-1", "u1", NOW.date()))
    rep, n, used = run(case())
    assert n <= 4 and used == n and "daily_budget" in rep.deferred[0] and not rep.errors   # rows kept, balance deferred
    async def wide():
        st, bank, ledger = await world(("u1",)), Bank(("u1",), pages=3), budget.MemoryLedger()
        await ledger.save_policy("sess-1", ConnectionPolicy(max_calls_per_day=8))
        rep = await go(st, bank, ledger)                                      # raw off: 3 pages + balance = 4
        return rep, bank.n("u1")
    rep, n = run(wide())
    assert n == 4 and rep.calls == 4 and rep.inserted == 3


# -- acceptance (3): a 429 blocks for six hours, persisted ------------------------------------------------------------------
def test_a_429_blocks_the_connection_for_six_hours_and_the_next_runs_make_no_call():
    async def case():
        st, bank, ledger = await world(), Bank(), budget.MemoryLedger()
        bank.limit_429 = True
        r1 = await go(st, bank, ledger)
        first = len(bank.calls)
        until = await ledger.blocked_until("sess-1", NOW)
        r2 = await go(st, bank, ledger, now=NOW + timedelta(hours=2))
        r3 = await go(st, bank, ledger, now=NOW + timedelta(hours=5, minutes=59))
        held = len(bank.calls)
        bank.limit_429 = False
        r4 = await go(st, bank, ledger, now=NOW + timedelta(hours=6, minutes=1))
        return r1, first, until, r2, r3, held, r4, len(bank.calls)
    r1, first, until, r2, r3, held, r4, total = run(case())
    assert first == 1 and until == NOW + timedelta(hours=6) and "rate_limited" in r1.deferred[0]       # 60 s asked < 6 h floor
    assert held == 1 and r2.calls == 0 and r3.calls == 0 and "blocked" in r2.deferred[0]
    assert r4.calls > 0 and total > held and not r4.errors
    # a block is only ever extended
    async def extend():
        led = budget.MemoryLedger()
        await led.block("c", NOW + timedelta(hours=6), "x")
        await led.block("c", NOW + timedelta(hours=1), "y")
        return await led.blocked_until("c", NOW)
    assert run(extend()) == NOW + timedelta(hours=6)


# -- acceptance (4): the one-fetch-per-day policy ----------------------------------------------------------------------------
@pytest.mark.parametrize("raw_on", [False, True])
def test_restricted_policy_makes_exactly_one_transactions_call_per_account(tmp_path, raw_on):
    async def case():
        st, bank, ledger = await world(), Bank(), budget.MemoryLedger()
        await ledger.save_policy("sess-1", ConnectionPolicy.restricted())
        rep = await go(st, bank, ledger, raw=feed(tmp_path) if raw_on else None)
        again = await go(st, bank, ledger, raw=feed(tmp_path) if raw_on else None)
        return rep, again, bank.calls
    rep, again, calls = run(case())
    assert len(calls) == 2 and {c[1].rsplit("/", 1)[1] for c in calls} == {"transactions"} and {c[2] for c in calls} == {"BOOK"}
    assert rep.calls == 2 and again.calls == 0 and rep.inserted == 2


def test_with_a_persisted_ref_the_raw_ledger_keeps_working_on_one_call_a_day(tmp_path):
    async def case():
        st, bank, ledger, raw = await world(("u1",)), Bank(("u1",)), budget.MemoryLedger(), feed(tmp_path)
        r1 = await go(st, bank, ledger, raw=raw)                              # default policy: details, booked, pending, balance
        ref = await ledger.account_ref("sess-1", "u1", budget.KIND_RAW_REF)
        await ledger.save_policy("sess-1", ConnectionPolicy.restricted())
        bank.calls.clear()
        r2 = await go(st, bank, ledger, now=NOW + timedelta(days=1), raw=raw)
        return r1, ref, r2, bank.calls
    r1, ref, r2, calls = run(case())
    assert len(ref) > 10 and r1.raw_inserted == 1 and len(calls) == 1 and calls[0][2] == "BOOK" and not r2.errors


# -- requirement (1): calls reserved for an external consumer --------------------------------------------------------------
def test_calls_reserved_for_an_external_consumer_shrink_the_allowance_and_a_restricted_bank_gets_zero():
    async def case():
        st, bank, ledger = await world(("u1",)), Bank(("u1",)), budget.MemoryLedger()
        await ledger.save_policy("sess-1", ConnectionPolicy(external_consumer=True, external_reserved_per_day=3))
        r1 = await go(st, bank, ledger)                                       # allowance 1: transactions only
        n1 = len(bank.calls)
        await ledger.save_policy("sess-1", ConnectionPolicy.restricted(external_consumer=True))
        r2 = await go(st, bank, ledger, now=NOW + timedelta(days=1))
        return r1, n1, r2, len(bank.calls)
    r1, n1, r2, total = run(case())
    assert n1 == 1 and r1.inserted == 1 and total == 1 and r2.calls == 0 and "external_consumer" in r2.deferred[0]


# -- requirement (3): --dry-run ---------------------------------------------------------------------------------------------
def test_dry_run_plans_the_calls_and_makes_none_and_writes_nothing(tmp_path):
    async def case():
        st, bank, ledger = await world(), Bank(), budget.MemoryLedger()
        rep = await go(st, bank, ledger, dry_run=True, raw_planned=True)
        one = await go(st, bank, ledger, dry_run=True, connection_id="other")
        return rep, one, bank.calls, ledger.calls, ledger._runs, (await st.connections("carol"))[0].last_error
    rep, one, calls, led_calls, runs_, _ = run(case())
    assert calls == [] and led_calls == {} and runs_ == {} and rep.calls == 0
    assert [p["calls"] for p in rep.planned] == [["details", "transactions", "pending", "balances"]] * 2
    assert rep.planned[0]["allowed_today"] == 4 and one.planned == [] and one.connections == 0


# -- acceptance (6): never a PSU header from the sync -----------------------------------------------------------------------
def test_the_sync_never_sends_a_psu_header(tmp_path):
    async def case():
        st, bank, ledger = await world(), Bank(), budget.MemoryLedger()
        await go(st, bank, ledger, raw=feed(tmp_path))
        return bank.headers
    headers = run(case())
    assert headers and all(not any(h.startswith("psu-") for h in hs) for hs in headers)
    p = EnableBankingProvider("a", PEM, psu_headers={"Psu-Ip-Address": "x", "X-Other": "y"})
    assert set(p._psu) == {"Psu-Ip-Address"}                      # only an explicit user action sets it; others are dropped


# -- boundary date and a provider that does not ask per request -------------------------------------------------------------
class Plain(BankFeedProvider):
    id = "plain"

    def __init__(self):
        self.asked = []

    async def institutions(self, country): return []
    async def start_consent(self, *a, **k): return ConsentStart(url="", state="")
    async def complete_consent(self, code, person): raise NotImplementedError

    async def balances(self, connection, account_uid):
        self.asked.append("balances")
        return [FeedBalance(account_uid, 1.0, "EUR", TODAY)]

    async def transactions(self, connection, account_uid, since, until):
        self.asked.append(("transactions", since))
        return []


def test_a_plain_provider_is_booked_one_call_per_method_and_the_boundary_floors_the_window():
    async def case():
        st, p, ledger = await world(("u1",)), Plain(), budget.MemoryLedger()
        await ledger.save_policy("sess-1", ConnectionPolicy(boundary_date=date(2026, 10, 1)))
        rep = await sync_all(st, lambda _i: p, TODAY, now=NOW, ledger=ledger)
        return rep, p.asked, await ledger.used("sess-1", "u1", NOW.date())
    rep, asked, used = run(case())
    assert rep.calls == 2 == used and asked == [("transactions", date(2026, 10, 1)), "balances"]


def test_a_failing_ledger_fails_closed_no_bank_call():
    class Down(budget.MemoryLedger):
        async def reserve(self, *a, **k): raise StoreError("down")
    async def case():
        st, bank = await world(("u1",)), Bank(("u1",))
        return await go(st, bank, Down()), bank.calls
    rep, calls = run(case())
    assert calls == [] and rep.calls == 0 and "ledger_unavailable" in rep.deferred[0] and not rep.errors


# -- acceptance (7): the ledger holds counts and codes only -----------------------------------------------------------------
def test_the_ledger_holds_no_payload_or_secret(tmp_path):
    async def case():
        st, bank, ledger = await world(), Bank(), budget.MemoryLedger()
        await go(st, bank, ledger, raw=feed(tmp_path))
        bank.limit_429 = True
        await go(st, bank, ledger, now=NOW + timedelta(days=1), raw=feed(tmp_path))
        return json.dumps({"calls": {"|".join(map(str, k)): v for k, v in ledger.calls.items()}, "blocks": {k: [str(v[0]), v[1]] for k, v in ledger._blocks.items()},
                           "policies": ledger._policies, "runs": {"|".join(map(str, k)): v for k, v in ledger._runs.items()},
                           "refs": {"|".join(k): v for k, v in ledger._refs.items()}}, default=str)
    blob = run(case())
    for bad in (IBAN, "0150", MARK, "Cafe", "Bearer", "eyJ", "PRIVATE KEY"):
        assert bad not in blob
    assert "http_429" in blob


# -- session adoption --------------------------------------------------------------------------------------------------------
SESSION = {"session_id": "sess-live", "status": "AUTHORIZED", "aspsp": {"name": "Example Bank", "country": "FR"},
           "access": {"valid_until": "2027-01-10T08:00:00Z"}, "accounts": ["u1", "u2"],
           "accounts_data": [{"uid": "u1", "identification_hash": "h1", "account_id": {"iban": IBAN}, "name": "Current", "currency": "EUR"},
                             {"uid": "u2", "identification_hash": "h2", "name": "Saver", "cash_account_type": "SVGS"}]}


def adopt_case(status, body, who="carol", twice=False):
    async def case():
        st, bank, ledger = MemoryStore(), Bank(), budget.MemoryLedger()
        bank.session = (status, body)
        p = bank.provider()
        clock = lambda: NOW
        out = []
        err = None
        for _ in range(2 if twice else 1):
            try:
                out.append(await adopt.adopt_with_ledger(st, p, ledger, who, "sess-live", clock=clock))
            except Exception as e:  # noqa: BLE001
                err = e
        return st, bank, ledger, out, err
    return run(case())


def test_adoption_maps_the_session_without_any_new_consent():
    st, bank, ledger, out, err = adopt_case(200, SESSION, twice=True)
    assert err is None and [c[:2] for c in bank.calls] == [("GET", "/sessions/sess-live")]       # one GET; the second adopt is local
    r1, r2 = out
    assert r1.created and not r2.created and len(r2.accounts) == 2
    assert r1.connection.id == "sess-live" and r1.connection.provider == "enable_banking"
    assert r1.connection.consent_expires_at == datetime(2027, 1, 10, 8, 0, tzinfo=timezone.utc)
    accs = run(st.accounts("carol"))
    assert sorted((a.source_uid, a.mask, a.kind) for a in accs) == [("u1", "0150", "bank"), ("u2", "", "savings")]
    assert all(("/auth" not in c[1] and not c[1].startswith("/sessions") or c[0] == "GET") for c in bank.calls)
    pol = run(ledger.policy("sess-live"))
    assert pol.external_consumer and pol.allowance() == 0                                           # shadow by default
    assert run(ledger.account_ref("sess-live", "u1", budget.KIND_IDENT)) == "h1"
    assert run(ledger.used("sess-live", "-", NOW.date())) == 1                                      # the GET is counted


def test_adoption_by_uid_list_only_also_works():
    body = dict(SESSION)
    body.pop("accounts_data")
    st, bank, ledger, out, err = adopt_case(200, body)
    assert err is None and sorted(a.source_uid for a in out[0].accounts) == ["u1", "u2"]


@pytest.mark.parametrize("status,code", [(401, "different_application"), (403, "different_application"),
                                         (404, "session_not_found"), (422, "session_not_found"), (429, "rate_limited")])
def test_an_adoption_that_is_impossible_reports_a_clear_code_and_starts_nothing(status, code):
    st, bank, ledger, out, err = adopt_case(status, {"error": "no"})
    assert isinstance(err, AdoptionError) and err.code == code and out == []
    assert [c[:2] for c in bank.calls] == [("GET", "/sessions/sess-live")]                        # never POST /auth or /sessions
    assert run(st.connections()) == [] and run(st.accounts()) == []


def test_expired_and_not_yet_authorized_sessions():
    for state in ("EXPIRED", "REVOKED", "CLOSED"):
        st, bank, ledger, out, err = adopt_case(200, {**SESSION, "status": state})
        assert isinstance(err, ConsentExpired) and run(st.connections()) == []
    st, bank, ledger, out, err = adopt_case(200, {**SESSION, "status": "PENDING"})
    assert isinstance(err, AdoptionError) and err.code == "session_not_authorized"
    st, bank, ledger, out, err = adopt_case(200, {**SESSION, "accounts": [], "accounts_data": []})
    assert isinstance(err, AdoptionError) and err.code == "bad_response"


def test_a_session_of_somebody_else_and_a_provider_that_cannot_adopt_and_the_daily_cap():
    async def case():
        st, bank, ledger = MemoryStore(), Bank(), budget.MemoryLedger()
        bank.session = (200, SESSION)
        await adopt.adopt_with_ledger(st, bank.provider(), ledger, "carol", "sess-live", clock=lambda: NOW)
        try:
            await adopt.adopt_with_ledger(st, bank.provider(), ledger, "mallory", "sess-live", clock=lambda: NOW)
            other = None
        except AdoptionError as e:
            other = e.code
        try:
            await adopt.adopt_with_ledger(st, Plain(), ledger, "carol", "sess-other", clock=lambda: NOW)
            plain = None
        except AdoptionError as e:
            plain = e.code
        bank.session = (404, {})
        codes = []
        for i in range(5):                                           # the GET itself is budgeted: 3 per session and day
            try:
                await adopt.adopt_with_ledger(st, bank.provider(), ledger, "carol", "sess-x", clock=lambda: NOW)
            except AdoptionError as e:
                codes.append(e.code)
        return other, plain, codes, len([c for c in bank.calls if c[1] == "/sessions/sess-x"])
    other, plain, codes, gets = run(case())
    assert other == "already_linked" and plain == "adoption_unsupported"
    assert codes == ["session_not_found"] * 3 + ["daily_budget"] * 2 and gets == 3


def test_a_one_session_bank_is_never_sent_to_a_new_authorisation():
    async def case():
        ledger = budget.MemoryLedger()
        await adopt.ensure_new_consent_allowed(ledger, "enable_banking", "FR:Example Bank")      # not flagged: fine
        st, bank = MemoryStore(), Bank()
        bank.session = (200, SESSION)
        await adopt.adopt_with_ledger(st, bank.provider(), ledger, "carol", "sess-live", one_session_per_user=True, clock=lambda: NOW)
        try:
            await adopt.ensure_new_consent_allowed(ledger, "enable_banking", "FR:Example Bank")
            return None
        except AdoptionError as e:
            return e.code
    assert run(case()) == "new_consent_blocked"


def test_an_adoption_429_blocks_the_session_for_six_hours():
    async def case():
        st, bank, ledger = MemoryStore(), Bank(), budget.MemoryLedger()
        bank.session = (429, {"error": "x"})
        try:
            await adopt.adopt_with_ledger(st, bank.provider(), ledger, "carol", "sess-live", clock=lambda: NOW)
        except AdoptionError:
            pass
        return await ledger.blocked_until("sess-live", NOW)
    assert run(case()) == NOW + timedelta(hours=6)


# -- the Postgres ledger, on a fake driver ----------------------------------------------------------------------------------
def test_pg_ledger_reserves_under_an_advisory_lock_in_one_transaction_and_refuses_unvetted_sql():
    log = []

    class Cur:
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def execute(self, sql, params=None): log.append(sql)
        async def fetchall(self): return [{"n": 1}]

    class Conn:
        def cursor(self): return Cur()
        async def commit(self): log.append("COMMIT")
        async def rollback(self): log.append("ROLLBACK")
        async def close(self): pass

    async def case():
        led = budget.PgLedger("postgres://unused")

        async def connect():
            return Conn()
        led._pg._connect = connect
        ok = await led.reserve("c", "a", NOW.date(), "transactions", 4, NOW)
        try:
            await led._run([("DROP TABLE finance.call_ledger", {})])
            bad = False
        except StoreError:
            bad = True
        return ok, bad
    ok, bad = run(case())
    assert ok and bad and log[0].startswith("SELECT pg_advisory_xact_lock") and "INSERT INTO finance.call_ledger" in log[1] and log[2] == "COMMIT"
    assert "sum(n)" in budget.SQL_RESERVE and "%(limit)s" in budget.SQL_RESERVE


def test_the_seam_used_by_the_link_routes_persists_and_returns_connection_and_accounts():
    async def case():
        st, bank = MemoryStore(), Bank()
        st.ledger = budget.MemoryLedger()
        bank.session = (200, SESSION)
        conn, accs = await adopt.adopt_session(st, bank.provider(), "Carol", "sess-live", "FR:Example Bank")
        bank.session = (403, {})
        try:
            await adopt.adopt_session(st, bank.provider(), "carol", "sess-new")
            err = None
        except AdoptionError as e:
            err = e
        return conn, accs, err, len(await st.accounts("carol"))
    conn, accs, err, n = run(case())
    assert conn.id == "sess-live" and len(accs) == 2 == n and isinstance(err, AdoptionError) and err.code == "different_application"


# ---- hand-over file (SPEC §932): ids + end dates only, dry run by default ---------------------------------------------------
def _handover(tmp_path, sessions, mode=0o600):
    f = tmp_path / "h.json"
    f.write_text(json.dumps(sessions))
    f.chmod(mode)
    return str(f)


def test_the_handover_file_reads_only_ids_and_dates_and_refuses_open_permissions(tmp_path):
    full = {"sessions": [{"session_id": "sess-live", "consent_expires_at": "2027-01-10T08:00:00Z", "raw_session_response": {"accounts": [
        {"account_id": {"iban": IBAN}, "uid": "u1"}]}}, {"session_id": "sess-live"}, {"nope": 1}], "pending": []}
    refs = adopt.parse_session_file(adopt._read_private(_handover(tmp_path, full)))
    assert [r.session_id for r in refs] == ["sess-live"] and refs[0].expires_at.year == 2027
    assert IBAN not in repr(refs)
    with pytest.raises(AdoptionError) as e:
        adopt._read_private(_handover(tmp_path, full, 0o644))
    assert e.value.code == "file_not_private"
    for bad in (b"not json", b"{}", b'{"sessions": [{}]}'):
        with pytest.raises(AdoptionError) as e:
            adopt.parse_session_file(bad)
        assert e.value.code == "bad_file"


def test_export_writes_a_new_private_file_with_nothing_else_and_shred_removes_it(tmp_path):
    src = _handover(tmp_path, {"sessions": [{"session_id": "sess-live", "consent_expires_at": "2027-01-10T08:00:00Z",
                                             "raw_session_response": {"accounts": [{"account_id": {"iban": IBAN}}]}}]})
    dst = str(tmp_path / "out.json")
    assert adopt.export_session_file(src, dst) == 1
    assert oct(os.stat(dst).st_mode & 0o777) == "0o600" and IBAN not in open(dst).read()
    with pytest.raises(FileExistsError):
        adopt.export_session_file(src, dst)
    adopt.shred(dst)
    assert not os.path.exists(dst)


def test_adopt_many_dry_run_makes_no_call_and_apply_adopts_and_reports_codes_only():
    async def case():
        st, bank, ledger = MemoryStore(), Bank(), budget.MemoryLedger()
        bank.session = (200, SESSION)
        refs = [adopt.SessionRef("sess-live", datetime(2027, 1, 10, tzinfo=timezone.utc)),
                adopt.SessionRef("sess-old", datetime(2026, 1, 1, tzinfo=timezone.utc))]
        clock = lambda: NOW
        dry = await adopt.adopt_many(st, bank.provider(), ledger, "carol", refs, clock=clock)
        calls_dry, stored = len(bank.calls), len(await st.connections())
        real = await adopt.adopt_many(st, bank.provider(), ledger, "carol", refs, dry_run=False, clock=clock)
        again = await adopt.adopt_many(st, bank.provider(), ledger, "carol", refs, dry_run=False, clock=clock)
        return dry, calls_dry, stored, real, again, [c[:2] for c in bank.calls]
    dry, calls_dry, stored, real, again, calls = run(case())
    assert [r["status"] for r in dry] == ["would_adopt", "expired"] and calls_dry == 0 and stored == 0
    assert [(r["status"], r["accounts"]) for r in real] == [("adopted", 2), ("expired", 0)]
    assert [r["status"] for r in again] == ["already_linked", "expired"]
    assert calls == [("GET", "/sessions/sess-live")]
    assert "sess-" not in json.dumps(real)


def test_adopt_many_stops_at_the_guard_and_maps_a_foreign_session():
    async def case():
        st, bank, ledger = MemoryStore(), Bank(), budget.MemoryLedger()
        bank.session = (403, {})
        refs = [adopt.SessionRef("sess-a"), adopt.SessionRef("sess-b")]
        return await adopt.adopt_many(st, bank.provider(), ledger, "carol", refs, dry_run=False, clock=lambda: NOW)
    assert [r["status"] for r in run(case())] == ["different_application", "different_application"]
