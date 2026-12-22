# SPDX-License-Identifier: MPL-2.0
"""SPEC §925 phase R2: the key file, the payload encryption, the redaction, `account_ref` and `RawSink` on the memory store
(the same contract the Postgres store implements; its SQL is checked in test_raw_schema.py). Invented data only."""
import asyncio
import json
import os
import stat
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from finance_agent.native import dedup, rawcrypto
from finance_agent.native.rawcrypto import RawLedgerUnavailable
from finance_agent.native.rawledger import (BatchSpec, MemoryRawStore, PgRawStore, RawInput, RawSink)

D1 = date(2026, 10, 12)
OWN_IBAN = "FR7600001000020000000000150"          # invented
MARKERS = ["ZZ-MARKER-COUNTERPARTY", "ZZ-MARKER-FREE-TEXT", "ZZ-MARKER-REGISTER"]


def run(c):
    return asyncio.run(c)


@pytest.fixture
def keyfile(tmp_path):
    p = tmp_path / "raw.key"
    rawcrypto.genkey(str(p))
    return str(p)


def sink(keyfile, store=None):
    env = {rawcrypto.KEY_FILE_ENV: keyfile}
    return RawSink(store or MemoryRawStore(), master=lambda: rawcrypto.load_master(env))


def inp(desc="Coffee House", amount=-3.5, day=D1, txn="t1", provider="enable_banking", ref="ar1_x", payload=None, **kw):
    return RawInput(dedup.Row(ref, day, amount, "EUR", desc, provider=provider, txn_id=txn), payload=payload, **kw)


# -- the key file -----------------------------------------------------------------------------------------------

def test_genkey_makes_a_0600_file_and_refuses_to_overwrite(tmp_path):
    p = tmp_path / "k"
    rawcrypto.genkey(str(p))
    assert stat.S_IMODE(os.stat(p).st_mode) == 0o600
    with pytest.raises(FileExistsError):
        rawcrypto.genkey(str(p))
    assert rawcrypto.load_master({rawcrypto.KEY_FILE_ENV: str(p)}).key_id


def test_no_key_file_stops_the_raw_ledger_with_a_clear_code_and_never_reads_anything_else(tmp_path, keyfile):
    for env, code in (({}, "raw_key_missing"), ({rawcrypto.KEY_FILE_ENV: str(tmp_path / "absent")}, "raw_key_missing")):
        with pytest.raises(RawLedgerUnavailable) as e:
            rawcrypto.load_master(env)
        assert e.value.code == code and rawcrypto.KEY_FILE_ENV in e.value.message
    bad = tmp_path / "bad"
    bad.write_text("short\n")
    os.chmod(bad, 0o600)
    with pytest.raises(RawLedgerUnavailable) as e:
        rawcrypto.load_master({rawcrypto.KEY_FILE_ENV: str(bad)})
    assert e.value.code == "raw_key_invalid"
    open_ = tmp_path / "open"
    open_.write_text(open(keyfile).read())
    os.chmod(open_, 0o644)
    with pytest.raises(RawLedgerUnavailable) as e:
        rawcrypto.load_master({rawcrypto.KEY_FILE_ENV: str(open_)})
    assert "0600" in e.value.message and str(open_) not in e.value.message


def test_sink_without_a_key_refuses_lazily_and_writes_nothing(tmp_path):
    store = MemoryRawStore()
    s = RawSink(store, master=lambda: rawcrypto.load_master({}))
    with pytest.raises(RawLedgerUnavailable) as e:
        run(s.append("alice", BatchSpec("enable_banking"), [inp()]))
    assert e.value.code == "raw_key_missing" and not store.records and not store.batches


def test_flag_off_never_touches_the_key_file_and_the_flag_needs_the_native_mode():
    assert rawcrypto.raw_enabled({}) is False
    assert rawcrypto.raw_enabled({"FINANCE_RAW_ENABLED": "1"}) is False               # native mode off too
    assert rawcrypto.raw_enabled({"FINANCE_RAW_ENABLED": "1", "FINANCE_NATIVE_ENABLED": "1"}) is True


def test_only_finance_stops_the_rest_of_the_service_keeps_answering(monkeypatch, tmp_path):
    from finance_agent.app import app
    monkeypatch.setenv("FINANCE_NATIVE_ENABLED", "1")
    monkeypatch.setenv("FINANCE_RAW_ENABLED", "1")
    monkeypatch.setenv(rawcrypto.KEY_FILE_ENV, str(tmp_path / "missing"))

    async def needs_the_ledger():
        await RawSink(MemoryRawStore()).append("alice", BatchSpec("enable_banking"), [inp()])

    app.add_api_route("/__raw_probe", needs_the_ledger, include_in_schema=False)
    try:
        c = TestClient(app)
        assert c.get("/health").json()["ok"] == "yes"                                   # the process is up
        r = c.get("/__raw_probe")
        assert r.status_code == 503 and r.json()["code"] == "raw_key_missing"
        assert str(tmp_path) not in r.text and "traceback" not in r.text.lower()
    finally:
        app.router.routes[:] = [x for x in app.router.routes if getattr(x, "path", "") != "/__raw_probe"]


# -- payload crypto ---------------------------------------------------------------------------------------------

def test_payload_round_trip_ciphertext_differs_each_time_but_the_hash_does_not(keyfile):
    m = rawcrypto.load_master({rawcrypto.KEY_FILE_ENV: keyfile})
    wrapped, data, salt = rawcrypto.new_person_keys(m, "alice")
    assert rawcrypto.unwrap(m, "alice", wrapped, m.key_id) == data
    obj = {"b": 1, "a": {"name": MARKERS[0]}}
    ctx = dict(person="alice", account_ref="ar1_x", provider="p", txn_id="t", status="booked", sha=rawcrypto.payload_sha256(obj))
    a, b = (rawcrypto.encrypt_payload(data, obj, **ctx) for _ in range(2))
    assert a != b and MARKERS[0].encode() not in a
    assert rawcrypto.payload_sha256({"a": {"name": MARKERS[0]}, "b": 1}) == ctx["sha"]       # key order never matters
    assert rawcrypto.decrypt_payload(data, a, **ctx) == obj
    for k, v in (("person", "bob"), ("account_ref", "ar1_y"), ("provider", "q"), ("txn_id", "u"), ("status", "pending")):
        with pytest.raises(RawLedgerUnavailable):
            rawcrypto.decrypt_payload(data, a, **{**ctx, k: v})                          # bound to its sighting
    with pytest.raises(RawLedgerUnavailable):
        rawcrypto.unwrap(m, "bob", wrapped, m.key_id)                                    # and the data key to its person


def test_another_key_file_is_named_as_such_and_the_neutral_data_keeps_working(tmp_path, keyfile):
    store = MemoryRawStore()
    run(sink(keyfile, store).append("alice", BatchSpec("enable_banking"), [inp(payload={"x": 1})]))
    other = tmp_path / "other"
    rawcrypto.genkey(str(other))
    with pytest.raises(RawLedgerUnavailable) as e:
        run(sink(str(other), store).read_payloads("alice", 1))
    assert e.value.code == "raw_key_invalid" and "original file" in e.value.message
    # the neutral columns are readable without any key, and the account_ref salt is not derived from the key file
    assert store.records[1]["description"] == "Coffee House" and store.keys["alice"][2]


def test_redaction_cuts_the_persons_own_number_to_four_characters_and_records_the_path():
    payload = {"account": {"iban": OWN_IBAN, "name": "Main"}, "remittance": [f"transfer from {OWN_IBAN[:4]} {OWN_IBAN[4:8]} {OWN_IBAN[8:]}"],
               "creditor": {"iban": "DE89370400440532013000"}}
    out, paths = rawcrypto.redact_own_numbers(payload, [OWN_IBAN])
    assert out["account"]["iban"] == "0150" and out["remittance"][0] == "transfer from 0150"
    assert out["creditor"]["iban"] == "DE89370400440532013000"                           # counterparties stay: rules need them
    assert sorted(paths) == ["$.account.iban", "$.remittance[0]"] and payload["account"]["iban"] == OWN_IBAN
    assert OWN_IBAN not in json.dumps(out)


def test_account_ref_is_a_salted_hash_of_the_full_number_stable_across_formats_and_per_person():
    a, b = b"s" * 16, b"t" * 16
    r = rawcrypto.account_ref(a, OWN_IBAN)
    assert r == rawcrypto.account_ref(a, "FR76 0000 1000 0200 0000 0000 150") and r != rawcrypto.account_ref(b, OWN_IBAN)
    assert OWN_IBAN not in r and r.startswith("ar1_")
    with pytest.raises(ValueError):
        rawcrypto.account_ref(a, " ")


# -- RawSink ----------------------------------------------------------------------------------------------------

def test_append_is_idempotent_and_the_same_payload_encrypted_twice_is_one_sighting(keyfile):
    s = sink(keyfile)
    payload = {"id": "t1", "creditor": MARKERS[0], "note": MARKERS[1]}
    first = run(s.append("alice", BatchSpec("enable_banking"), [inp(payload=payload)]))
    assert first.counts["new"] == 1 and first.stats == {"records_created": 1, "sightings_added": 0}
    again = run(s.append("alice", BatchSpec("enable_banking"), [inp(payload=dict(reversed(list(payload.items()))))]))
    assert again.counts["new"] == 0 and again.counts["present"] == 1 and again.stats == {"records_created": 0, "sightings_added": 0}
    st = s.store
    assert len(st.records) == 1 and len(st.sources) == 1 and len(st.batches) == 2           # a batch row even when nothing is new
    assert MARKERS[0].encode() not in st.sources[0]["payload"]
    assert run(s.read_payloads("alice", 1))[0]["payload"] == payload


def test_a_changed_payload_is_a_new_sighting_and_the_first_is_untouched(keyfile):
    s = sink(keyfile)
    run(s.append("alice", BatchSpec("enable_banking"), [inp(payload={"v": 1})]))
    first_blob = s.store.sources[0]["payload"]
    r = run(s.append("alice", BatchSpec("enable_banking"), [inp(payload={"v": 2})]))
    assert r.stats == {"records_created": 0, "sightings_added": 1} and len(s.store.records) == 1
    assert s.store.sources[0]["payload"] == first_blob and len(s.store.sources) == 2
    assert [p["payload"] for p in run(s.read_payloads("alice", 1))] == [{"v": 1}, {"v": 2}]


def test_feed_then_csv_then_a_second_provider_accumulate_sightings_of_one_record(keyfile):
    s = sink(keyfile)
    run(s.append("alice", BatchSpec("enable_banking"), [inp(payload={"a": 1})]))
    run(s.append("alice", BatchSpec("import:csv", kind="file"), [inp("coffee house", txn="", provider="import:csv", payload={"line": "x"})]))
    run(s.append("alice", BatchSpec("other_bank_api"), [inp("COFFEE HOUSE", txn="zz", provider="other_bank_api")]))
    assert len(s.store.records) == 1 and sorted(x["provider"] for x in s.store.sources) == ["enable_banking", "import:csv", "other_bank_api"]
    again = run(s.append("alice", BatchSpec("import:csv", kind="file"), [inp("coffee house", txn="", provider="import:csv", payload={"line": "x"})]))
    assert again.counts["new"] == 0 and again.stats["sightings_added"] == 0


def test_identical_legitimate_transactions_in_one_batch_get_occurrences_and_the_same_id_twice_is_one(keyfile):
    s = sink(keyfile)
    r = run(s.append("alice", BatchSpec("enable_banking"), [inp(txn="a"), inp(txn="b"), inp(txn="b")]))
    assert r.counts["new"] == 2 and r.counts["total"] == 3 and sorted(x["occurrence"] for x in s.store.records.values()) == [1, 2]
    assert len(s.store.sources) == 2


def test_two_people_never_see_each_others_ledger_or_keys(keyfile):
    s = sink(keyfile)
    run(s.append("alice", BatchSpec("enable_banking"), [inp(payload={"k": MARKERS[2]})]))
    r = run(s.append("bob", BatchSpec("enable_banking"), [inp(payload={"k": "bob's"})]))
    assert r.counts["new"] == 1 and len(s.store.records) == 2                          # the same row for bob is a new record
    assert run(s.read_payloads("bob", 1)) == []                                        # record 1 is alice's
    assert s.store.keys["alice"][1] != s.store.keys["bob"][1]


def test_a_failed_append_leaves_nothing_behind(keyfile):
    s = sink(keyfile)
    run(s.append("alice", BatchSpec("enable_banking"), [inp(txn="a")]))
    before = len(s.store.records), len(s.store.sources), len(s.store.batches)

    class Boom(dict):
        pass
    bad = inp(txn="c", payload={"x": object()})                                       # not JSON-able: fails mid-way
    with pytest.raises(TypeError):
        run(s.append("alice", BatchSpec("enable_banking"), [inp(txn="b"), bad]))
    assert (len(s.store.records), len(s.store.sources), len(s.store.batches)) == before


def test_own_account_number_is_redacted_before_the_hash_and_the_storage(keyfile):
    s = sink(keyfile)
    ref = run(s.account_ref("alice", OWN_IBAN))
    run(s.append("alice", BatchSpec("enable_banking"), [inp(ref=ref, payload={"debtorAccount": {"iban": OWN_IBAN}}, own_numbers=(OWN_IBAN,))]))
    assert s.store.sources[0]["redacted"] == ["$.debtorAccount.iban"]
    assert run(s.read_payloads("alice", 1))[0]["payload"] == {"debtorAccount": {"iban": "0150"}}
    blob = json.dumps({k: str(v) for k, v in s.store.sources[0].items() if k != "payload"}) + str(s.store.records)
    assert OWN_IBAN not in blob and ref in blob


def test_markers_planted_in_a_payload_never_appear_outside_the_ciphertext(keyfile, caplog):
    s = sink(keyfile)
    payload = {"creditor": MARKERS[0], "remittanceInformation": [MARKERS[1]], "bankRegister": MARKERS[2], "acct": OWN_IBAN}
    with caplog.at_level("DEBUG"):
        r = run(s.append("alice", BatchSpec("enable_banking"), [inp("Coffee House", payload=payload, own_numbers=(OWN_IBAN,))]))
    everything = json.dumps({"result": [r.batch_id, r.counts, r.stats], "records": s.store.records, "batches": s.store.batches,
                             "log": caplog.text}, default=str)
    srcs = [{k: v for k, v in x.items() if k != "payload"} for x in s.store.sources]
    everything += json.dumps(srcs, default=str)
    for m in MARKERS + [OWN_IBAN]:
        assert m not in everything
        assert m.encode() not in s.store.sources[0]["payload"]


def test_postgres_statements_are_a_fixed_list_and_no_ledger_row_is_updated_or_deleted():
    from finance_agent.native import rawledger as R
    import re
    for sql in R.STATEMENTS:
        head = sql.strip().split()[0].upper()
        assert head in ("SELECT", "INSERT", "UPDATE"), sql
        if head == "UPDATE":
            assert sql.startswith("UPDATE finance.raw_batch ")                               # bookkeeping only
        assert not re.search(r"\b(DELETE|TRUNCATE|DROP)\b", sql.upper())
    session = R.PgSession(object(), "alice")
    with pytest.raises(R.StoreError):
        run(session.run("DELETE FROM finance.raw_source", {}))
    assert PgRawStore("").dsn == ""
