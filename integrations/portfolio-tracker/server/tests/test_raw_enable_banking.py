# SPDX-License-Identifier: MPL-2.0
"""SPEC §925 phase R3: the Enable Banking adapter feeds the raw ledger through the sync job. Fake transport, memory stores,
invented data. With the flag off (no `raw` argument) nothing changes: that is tested too."""
import asyncio
import json
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from finance_agent.native import rawcrypto
from finance_agent.native.enable_banking import EnableBankingProvider
from finance_agent.native.model import Connection, StoredAccount
from finance_agent.native.providers import BankFeedProvider, RawFeedRow
from finance_agent.native.rawledger import MemoryRawStore, RawSink
from finance_agent.native.rawsync import RawFeed
from finance_agent.native.store import MemoryStore
from finance_agent.native.sync import sync_all

PEM = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
    serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
TODAY = date(2026, 10, 12)
NOW = datetime(2026, 10, 12, 8, 0, tzinfo=timezone.utc)
OWN_IBAN = "FR7600001000020000000000150"            # invented
M = ["ZZ-MARKER-CREDITOR", "ZZ-MARKER-NOTE"]


def run(c):
    return asyncio.run(c)


def entry(ref, day, amount, name="Cafe", note="CARD CAFE", status="BOOK", dbit=True):
    t = {"transaction_amount": {"amount": f"{abs(amount):.2f}", "currency": "EUR"}, "booking_date": day,
         "credit_debit_indicator": "DBIT" if dbit else "CRDT", "creditor" if dbit else "debtor": {"name": name},
         "remittance_information": [note], "status": status}
    if ref:
        t["entry_reference"] = ref
    return t


class Bank:
    """What the bank says: booked and pending lists per account uid, editable between syncs."""

    def __init__(self):
        self.booked, self.pending, self.calls, self.iban = {}, {}, [], {"u1": OWN_IBAN, "u2": OWN_IBAN}
        self.no_details = False

    def handler(self, req: httpx.Request) -> httpx.Response:
        self.calls.append((req.url.path, dict(req.url.params)))
        p, q = req.url.path, dict(req.url.params)
        uid = p.split("/")[2] if p.startswith("/accounts/") else ""
        if p.endswith("/details"):
            if self.no_details:
                return httpx.Response(404, json={"error": "nope"})
            return httpx.Response(200, json={"account_id": {"iban": self.iban[uid]}})
        if p.endswith("/balances"):
            return httpx.Response(200, json={"balances": [{"balance_type": "CLBD", "balance_amount": {"amount": "10.00", "currency": "EUR"}}]})
        if p.endswith("/transactions"):
            lst = self.pending if q.get("transaction_status") == "PDNG" else self.booked
            return httpx.Response(200, json={"transactions": [t for t in lst.get(uid, []) if q["date_from"] <= t["booking_date"] <= q["date_to"]]})
        return httpx.Response(404, json={})

    def provider(self):
        return EnableBankingProvider("app", PEM, client=httpx.AsyncClient(transport=httpx.MockTransport(self.handler)), clock=lambda: 1_800_000_000)

    def tx_calls(self):
        return [c for c in self.calls if c[0].endswith("/transactions")]


async def world(uid="u1", acc_id="acc-1", person="carol"):
    st = MemoryStore()
    await st.save_connection(Connection(id="sess-1", provider="enable_banking", institution_id="FR:Example Bank", institution_name="Example Bank",
                                        person=person, consent_expires_at=NOW + timedelta(days=60), last_ok_at=NOW))
    await st.save_account(StoredAccount(id=acc_id, person=person, name="Main", kind="bank", titolari=(person,), connection_id="sess-1",
                                        source_uid=uid, mask="0150", institution="Example Bank"))
    return st


def feed(tmp_path):
    key = tmp_path / "k"
    if not key.exists():
        rawcrypto.genkey(str(key))
    env = {rawcrypto.KEY_FILE_ENV: str(key)}
    store = MemoryRawStore()
    return RawFeed(RawSink(store, master=lambda: rawcrypto.load_master(env))), store


async def sync(st, bank, raw=None, today=TODAY):
    p = bank.provider()
    return await sync_all(st, lambda _id: p, today, now=NOW, raw=raw)


# -- the adapter -------------------------------------------------------------------------------------------------

def test_the_adapter_returns_the_original_object_booked_and_pending_and_reads_the_account_number():
    bank = Bank()
    orig = entry("e1", "2026-10-02", -12.5, name=M[0], note=M[1])
    bank.booked["u1"] = [orig]
    bank.pending["u1"] = [entry("", "2026-10-03", -5.0, status="PDNG")]
    p = bank.provider()
    conn = Connection("sess-1", "enable_banking", "", "", "carol")
    rows = run(p.raw_transactions(conn, "u1", date(2026, 9, 1), TODAY))
    assert [(r.status, r.tx.amount, r.tx.uid) for r in rows] == [("booked", -12.5, "e1"), ("pending", -5.0, "")]
    assert rows[0].payload == orig and rows[0].payload is not orig or rows[0].payload == orig      # the bank's object, unchanged
    assert [c[1]["transaction_status"] for c in bank.tx_calls()] == ["BOOK", "PDNG"]
    assert run(p.account_number(conn, "u1")) == OWN_IBAN
    bank.no_details = True
    assert run(p.account_number(conn, "u1")) == ""
    assert p.id_stability == "session" and p.raw_version
    # the legacy call still returns booked rows only, unchanged
    assert [t.uid for t in run(p.transactions(conn, "u1", date(2026, 9, 1), TODAY))] == ["e1"]


def test_a_bank_that_cannot_list_pending_movements_does_not_stop_the_booked_pass():
    bank = Bank()
    bank.booked["u1"] = [entry("e1", "2026-10-02", -12.5)]
    orig = bank.handler

    def handler(req):
        if req.url.params.get("transaction_status") == "PDNG":
            return httpx.Response(400, json={"error": "unsupported"})
        return orig(req)
    p = EnableBankingProvider("app", PEM, client=httpx.AsyncClient(transport=httpx.MockTransport(handler)), clock=lambda: 1_800_000_000)
    rows = run(p.raw_transactions(Connection("s", "enable_banking", "", "", "carol"), "u1", date(2026, 9, 1), TODAY))
    assert [r.status for r in rows] == ["booked"]


# -- the sync job ------------------------------------------------------------------------------------------------

def test_flag_off_the_sync_is_exactly_what_it_was_and_the_ledger_is_never_touched(tmp_path):
    def feed_for(bank):
        bank.booked["u1"] = [entry("e1", "2026-10-02", -12.5), entry("e2", "2026-10-03", 3000.0, name="ACME", dbit=False)]
    b1, b2 = Bank(), Bank()
    feed_for(b1), feed_for(b2)

    async def go():
        a, b = await world(), await world()
        ra = await sync(a, b1)                                                                 # no `raw`: SPEC §904 path
        raw, store = feed(tmp_path)
        rb = await sync(b, b2, raw=raw)
        return a, b, ra, rb, store
    a, b, ra, rb, store = run(go())
    assert (ra.inserted, ra.errors) == (rb.inserted, rb.errors) == (2, [])
    assert run(a.transactions(["acc-1"], date(2026, 1, 1), TODAY)) == run(b.transactions(["acc-1"], date(2026, 1, 1), TODAY))
    assert [c[1].get("transaction_status") for c in b1.tx_calls()] == ["BOOK"] and not any(c[0].endswith("/details") for c in b1.calls)
    assert len(store.records) == 2 and ra.raw_inserted == 0 and rb.raw_inserted == 2


def test_the_second_sync_adds_nothing_downloads_once_per_account_and_overlaps_seven_days(tmp_path):
    bank = Bank()
    bank.booked["u1"] = [entry("e1", "2026-10-02", -12.5), entry("e2", "2026-10-09", -3.0, name="Bakery")]

    async def go():
        st, (raw, store) = await world(), feed(tmp_path)
        r1 = await sync(st, bank, raw)
        n1 = len(bank.tx_calls())
        r2 = await sync(st, bank, raw)
        return r1, r2, n1, store
    r1, r2, n1, store = run(go())
    assert r1.raw_inserted == 2 and r2.raw_inserted == 0 and r2.errors == []
    assert len(store.records) == 2 and len(store.sources) == 2
    assert n1 == 2                                                                               # one BOOK and one PDNG call, no second download
    first, second = bank.tx_calls()[0][1], bank.tx_calls()[2][1]
    assert first["date_from"] == (TODAY - timedelta(days=90)).isoformat()
    assert second["date_from"] == date(2026, 10, 2).isoformat()                                 # high water 10-09 minus 7 days


def test_pending_then_booked_with_a_new_reference_is_one_record_and_the_legacy_store_sees_only_booked(tmp_path):
    bank = Bank()
    bank.pending["u1"] = [entry("", "2026-10-09", -120.0, name="Hotel", note="HOTEL EXAMPLE pre-authorisation", status="PDNG")]

    async def go():
        st, (raw, store) = await world(), feed(tmp_path)
        await sync(st, bank, raw)
        assert run_state(store) == ["pending"]
        bank.pending["u1"] = []
        bank.booked["u1"] = [entry("e77", "2026-10-11", -120.0, name="Hotel", note="HOTEL EXAMPLE")]
        r = await sync(st, bank, raw, today=TODAY + timedelta(days=1))
        return st, store, r
    def run_state(store):
        return sorted({"booked" if any(s["status"] == "booked" for s in store.sources if s["raw_id"] == r["id"]) else "pending"
                       for r in store.records.values()})
    st, store, r = run(go())
    assert len(store.records) == 1 and run_state(store) == ["booked"] and r.raw_inserted == 0
    assert [t["amount"] for t in run(st.transactions(["acc-1"], date(2026, 1, 1), TODAY + timedelta(days=2)))] == [-120.0]


def test_a_relink_with_a_new_account_uid_and_new_references_adds_no_record(tmp_path):
    bank = Bank()
    bank.booked["u1"] = [entry("e1", "2026-10-02", -12.5), entry("e2", "2026-10-09", -3.0, name="Bakery")]
    # after the re-link the bank reissues both the account uid and the references of the same movements
    bank.booked["u2"] = [entry("zz9", "2026-10-02", -12.5), entry("zz8", "2026-10-09", -3.0, name="Bakery")]

    async def go():
        raw, store = feed(tmp_path)
        s1 = await world("u1", "acc-1")
        await sync(s1, bank, raw)
        s2 = await world("u2", "acc-2")                               # a different ERI account row: same bank account number
        r = await sync(s2, bank, raw)
        return store, r
    store, r = run(go())
    assert len(store.records) == 2 and r.raw_inserted == 0 and len({x["account_ref"] for x in store.records.values()}) == 1
    assert len(store.sources) == 4                                    # the new references are further sightings of the same two records


def test_without_an_account_number_the_ref_comes_from_the_eri_account_and_stays_stable(tmp_path):
    bank = Bank()
    bank.no_details = True
    bank.booked["u1"] = [entry("e1", "2026-10-02", -12.5)]

    async def go():
        st, (raw, store) = await world(), feed(tmp_path)
        await sync(st, bank, raw)
        await sync(st, bank, raw)
        return store
    store = run(go())
    assert len(store.records) == 1 and list(store.records.values())[0]["account_ref"].startswith("ar1_")


def test_a_failing_ledger_never_stops_the_legacy_sync(tmp_path):
    bank = Bank()
    bank.booked["u1"] = [entry("e1", "2026-10-02", -12.5)]

    async def go():
        st = await world()
        store = MemoryRawStore()
        raw = RawFeed(RawSink(store, master=lambda: rawcrypto.load_master({})))           # no key file
        return st, store, await sync(st, bank, raw)
    st, store, r = run(go())
    assert r.inserted == 1 and r.raw_inserted == 0 and "raw ledger: raw_key_missing" in r.errors[0]
    assert not store.records and run(st.transactions(["acc-1"], date(2026, 1, 1), TODAY))


def test_an_adapter_that_does_not_return_the_original_object_is_not_written_to_the_ledger(tmp_path):
    class Plain(BankFeedProvider):
        id = "plain"

        async def institutions(self, c): return []
        async def start_consent(self, *a, **k): raise NotImplementedError
        async def complete_consent(self, *a, **k): raise NotImplementedError
        async def balances(self, connection, account_uid): return []

        async def transactions(self, connection, account_uid, since, until):
            from native_fixtures import tx
            return [tx("u1", date(2026, 10, 2), -1.0, "X")]

    async def go():
        st, (raw, store) = await world(), feed(tmp_path)
        p = Plain()
        r = await sync_all(st, lambda _i: p, TODAY, now=NOW, raw=raw)
        return r, store
    r, store = run(go())
    assert r.inserted == 1 and not store.records and r.errors == []


def test_markers_and_the_own_number_stay_out_of_everything_but_the_ciphertext(tmp_path):
    bank = Bank()
    t = entry("e1", "2026-10-02", -12.5, name=M[0], note="CARD CAFE")
    t["debtor_account"] = {"iban": OWN_IBAN}
    t["merchant_category_code"] = M[1]                           # a field no neutral column carries: payload only
    bank.booked["u1"] = [t]

    async def go():
        st, (raw, store) = await world(), feed(tmp_path)
        r = await sync(st, bank, raw)
        return r, store, raw
    r, store, raw = run(go())
    visible = json.dumps({"report": vars(r), "records": store.records,
                          "sources": [{k: v for k, v in s.items() if k != "payload"} for s in store.sources]}, default=str)
    assert M[1] not in visible and OWN_IBAN not in visible and OWN_IBAN.encode() not in store.sources[0]["payload"]
    assert M[0] in visible                                    # the counterparty and the description are neutral columns, by design (§925.1)
    assert store.sources[0]["redacted"] == ["$.debtor_account.iban"]
    assert run(raw.sink.read_payloads("carol", 1))[0]["payload"]["debtor_account"] == {"iban": "0150"}


def test_a_late_identical_booking_is_a_new_record_not_a_question(tmp_path):
    bank = Bank()
    bank.booked["u1"] = [entry("e1", "2026-10-09", -3.5, name="Cafe"), entry("e2", "2026-10-09", -3.5, name="Cafe")]

    async def go():
        st, (raw, store) = await world(), feed(tmp_path)
        await sync(st, bank, raw)
        bank.booked["u1"].append(entry("e3", "2026-10-09", -3.5, name="Cafe"))              # the bank books a third one late
        r = await sync(st, bank, raw)
        return store, r
    store, r = run(go())
    assert len(store.records) == 3 and r.raw_inserted == 1 and r.raw_doubtful == 0
    assert sorted(x["occurrence"] for x in store.records.values()) == [1, 2, 3]


def test_a_feed_row_returned_in_another_order_does_not_pair_with_the_wrong_record(tmp_path):
    bank = Bank()
    bank.booked["u1"] = [entry("e1", "2026-10-09", -3.5), entry("e2", "2026-10-09", -3.5)]

    async def go():
        st, (raw, store) = await world(), feed(tmp_path)
        await sync(st, bank, raw)
        bank.booked["u1"].reverse()
        await sync(st, bank, raw)
        return store
    store = run(go())
    assert len(store.records) == 2 and len(store.sources) == 2                                # no crossed sightings


def test_even_an_unexpected_error_in_the_ledger_leaves_the_legacy_sync_whole(tmp_path):
    bank = Bank()
    bank.booked["u1"] = [entry("e1", "2026-10-02", -12.5)]

    class Broken(RawFeed):
        async def append(self, *a, **k):
            raise KeyError("ZZ-MARKER-SECRET-ROW")

    async def go():
        st = await world()
        raw, _ = feed(tmp_path)
        b = Broken(raw.sink)
        return st, await sync(st, bank, b)
    st, r = run(go())
    assert r.inserted == 1 and r.errors == ["raw ledger: error_KeyError"] and "ZZ-MARKER" not in repr(r.errors)
    assert run(st.transactions(["acc-1"], date(2026, 1, 1), TODAY))


def test_a_bank_that_ignores_the_status_filter_does_not_turn_booked_rows_into_pending_ones_or_double_them():
    bank = Bank()
    both = [entry("e1", "2026-10-02", -12.5), entry("", "2026-10-03", -5.0, status="PDNG")]
    orig = bank.handler

    def handler(req):
        if req.url.path.endswith("/transactions"):
            return httpx.Response(200, json={"transactions": both})            # the same list for BOOK and PDNG
        return orig(req)
    p = EnableBankingProvider("app", PEM, client=httpx.AsyncClient(transport=httpx.MockTransport(handler)), clock=lambda: 1_800_000_000)
    rows = run(p.raw_transactions(Connection("s", "enable_banking", "", "", "carol"), "u1", date(2026, 9, 1), TODAY))
    assert [(r.status, r.tx.amount) for r in rows] == [("booked", -12.5), ("pending", -5.0)]
