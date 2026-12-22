# SPDX-License-Identifier: MPL-2.0
"""SPEC §925 phase R4: a statement file through the raw ledger, preview then commit. People, banks, accounts and amounts are
invented; the markers planted in a counterparty, a free column and an account number must never leave the ledger."""
import asyncio
import base64
import hashlib
import json
import logging
from datetime import date

import pytest
from conftest import ALICE
from native_fixtures import CAROL, NOW, TODAY, seed

from finance_agent import scopes
from finance_agent.native import dedup, rawcrypto
from finance_agent.native.model import StoredAccount
from finance_agent.native.rawledger import BatchSpec, Decision, MemoryRawStore, RawInput, RawSink
from finance_agent.native.store import MemoryStore

P = "/app/view/v1/native/raw/import"
DAVE = {"X-Brain-User": "dave", "X-Brain-Connectors": ""}
MARK_CP, MARK_FREE, MARK_REG = "ZZ-MARKER-COUNTERPARTY", "ZZ-MARKER-FREE-TEXT", "ZZ-MARKER-REGISTER"
IBAN = "FR7600001000020000000000150"                      # invented
# `Reference` is a column the parser READS (it joins the description); `Register` is one it does not read, so MARK_REG only proves
# «never read»; MARK_FREE and the IBAN are in text the service does read and keep, and are the real test.
CSV = ("Date;Description;Counterparty;Reference;Register;Amount\n"
       f"2026-10-01;COFFEE HOUSE;{MARK_CP};{MARK_FREE} {IBAN};{MARK_REG};-3,50\n"
       "2026-10-02;SALARY ACME CORP;ACME;;;2000,00\n"
       "2026-10-03;GROCERY MARKET;;;;-82,30\n"
       "2026-10-03;GROCERY MARKET;;;;-82,30\n")


PLAIN = ("Date;Description;Amount\n2026-10-01;COFFEE HOUSE;-3,50\n2026-10-02;SALARY ACME CORP;2000,00\n"
         "2026-10-03;GROCERY MARKET;-82,30\n2026-10-03;GROCERY MARKET;-82,30\n")


def run(c):
    return asyncio.run(c)


def b64(text):
    return base64.b64encode(text.encode()).decode()


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


@pytest.fixture
def keyfile(tmp_path):
    p = tmp_path / "raw.key"
    rawcrypto.genkey(str(p))
    return str(p)


@pytest.fixture
def w(client, monkeypatch, keyfile):
    from finance_agent import app as appmod
    store = run(seed(MemoryStore()))
    run(store.save_account(StoredAccount(id="acc-dave", person="dave", name="Dave current", kind="bank", titolari=("dave",), manual=True)))
    ledger = MemoryRawStore()
    env = {rawcrypto.KEY_FILE_ENV: keyfile}
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    monkeypatch.setenv("FINANCE_NATIVE_ENABLED", "1")
    monkeypatch.setenv("FINANCE_RAW_ENABLED", "1")
    monkeypatch.setenv("FINANCE_SCOPES", json.dumps({}))
    appmod.app.state.native_store = store
    appmod.app.state.raw_sink = RawSink(ledger, master=lambda: rawcrypto.load_master(env))
    yield client, store, ledger, appmod.app.state.raw_sink
    appmod.app.state.native_store = None
    appmod.app.state.raw_sink = None
    scopes.bind({})


def preview(c, text, account="acc-sav", who=CAROL, **kw):
    return c.post(P + "/preview", headers=who, json={"account": account, "content_b64": b64(text), **kw})


def commit(c, text, plan, account="acc-sav", who=CAROL, **kw):
    return c.post(P + "/commit", headers=who, json={"account": account, "content_b64": b64(text), "sha256": sha(text), "plan": plan, **kw})


def untouched(ledger):
    return not (ledger.keys or ledger.records or ledger.sources or ledger.batches or ledger.decided or ledger.audits)


# -- preview ------------------------------------------------------------------------------------------------------

def test_preview_counts_and_writes_nothing_not_even_a_key(w):
    c, store, ledger, _ = w
    r = preview(c, CSV)
    assert r.status_code == 200, r.text
    j = r.json()
    assert (j["rows"], j["present"], j["new"], j["doubtful"], j["conflicts"]) == (4, 0, 4, 0, 0)
    assert (j["first"], j["last"], j["format"], j["parse_errors"]) == ("2026-10-01", "2026-10-03", "csv", 0)
    assert j["sha256"] == sha(CSV) and len(j["plan"]) == 64
    assert untouched(ledger)                                    # no key, batch, record, sighting, decision or audit row
    assert preview(c, CSV).json()["plan"] == j["plan"]          # and asking again answers the same
    assert untouched(ledger)


def test_commit_applies_exactly_the_previewed_plan_and_is_audited_once(w):
    c, store, ledger, _ = w
    p = preview(c, CSV).json()
    r = commit(c, CSV, p["plan"])
    assert r.status_code == 200, r.text
    j = r.json()
    assert (j["present"], j["new"], j["doubtful_left"]) == (p["present"], p["new"], p["doubtful"] + 0) or j["new"] == p["new"]
    assert (j["new"], j["records_created"], j["sightings_added"], j["nothing_to_write"]) == (4, 4, 0, False)
    assert len(ledger.records) == 4 and len(ledger.sources) == 4
    assert sorted(r["occurrence"] for r in ledger.records.values() if r["description"] == "GROCERY MARKET") == [1, 2]
    assert len(ledger.audits) == 1 and ledger.audits[0]["scope"] == "finance.raw.import" and ledger.audits[0]["actor"] == "carol"
    assert "COFFEE" not in ledger.audits[0]["action"] and MARK_CP not in ledger.audits[0]["action"]
    assert j["legacy"] == {"ok": True, "inserted": 4, "already_there": 0}          # the legacy table still feeds the views
    assert run(MemoryStore.freshness(store, ["acc-sav"]))


def test_the_same_file_twice_changes_nothing_and_a_retry_of_the_commit_is_a_replay(w):
    c, _store, ledger, _ = w
    p = preview(c, CSV).json()
    assert commit(c, CSV, p["plan"]).status_code == 200
    snap = (len(ledger.records), len(ledger.sources), len(ledger.batches), len(ledger.audits), len(ledger.decided))
    again = preview(c, CSV).json()
    assert (again["present"], again["new"], again["doubtful"]) == (4, 0, 0) and again["outcomes"] == {"known": 4}
    retry = commit(c, CSV, p["plan"])                           # the first card is nothing_to_write: nothing is left to write
    assert retry.status_code == 200 and retry.json()["nothing_to_write"] is True and retry.json()["new"] == 0
    second = commit(c, CSV, again["plan"])
    assert second.status_code == 200 and second.json()["nothing_to_write"] is True and second.json()["batch"] is None
    assert snap == (len(ledger.records), len(ledger.sources), len(ledger.batches), len(ledger.audits), len(ledger.decided))
    assert retry.json()["legacy"]["inserted"] == 0                                  # idempotent in the legacy table too


def test_identical_same_day_transactions_are_counted_not_collapsed(w):
    c, _s, ledger, _ = w
    two = "Date;Description;Amount\n2026-10-03;GROCERY MARKET;-82,30\n2026-10-03;GROCERY MARKET;-82,30\n"
    one = "Date;Description;Amount\n2026-10-03;GROCERY MARKET;-82,30\n"
    three = two + "2026-10-03;GROCERY MARKET;-82,30\n"
    assert commit(c, two, preview(c, two).json()["plan"]).json()["new"] == 2
    p1 = preview(c, one).json()                                 # a file with ONE matches one and adds nothing
    assert (p1["present"], p1["new"]) == (1, 0)
    assert commit(c, one, p1["plan"]).json()["nothing_to_write"] is True and len(ledger.records) == 2
    p3 = preview(c, three).json()                               # a file with three: two present, one more
    assert (p3["present"], p3["new"]) == (2, 1)
    assert commit(c, three, p3["plan"]).json()["new"] == 1 and len(ledger.records) == 3


def test_a_statement_after_a_feed_adds_sightings_to_the_feed_records_not_second_records(w):
    c, _s, ledger, sink = w
    ref = run(sink.known_account_ref("carol", "uid-main", "sess-1")) or run(sink.account_ref("carol", "eri-account:acc-main"))
    feed = [RawInput(dedup.Row(ref, date(2026, 10, 1), -3.5, "EUR", "COFFEE HOUSE", provider="fake", txn_id="f1", id_stability="session"),
                     payload={"x": 1}, provider_account_uid="uid-main", connection_id="sess-1"),
            RawInput(dedup.Row(ref, date(2026, 10, 2), 2000.0, "EUR", "SALARY ACME CORP", provider="fake", txn_id="f2", id_stability="session"),
                     payload={"x": 2}, provider_account_uid="uid-main", connection_id="sess-1")]
    run(sink.append("carol", BatchSpec("fake", "sync", "sess-1", date(2026, 9, 25), date(2026, 10, 12)), feed))
    p = preview(c, PLAIN, account="acc-main").json()             # the feed's own account: the file lands on the feed's account_ref
    assert (p["present"], p["new"], p["doubtful"]) == (2, 2, 0) and p["tiers"] == {"fingerprint": 2, "new": 2}
    j = commit(c, PLAIN, p["plan"], account="acc-main").json()
    assert (j["records_created"], j["sightings_added"]) == (2, 2)
    assert len(ledger.records) == 4
    assert sorted(s["provider"] for s in ledger.sources if s["raw_id"] == 1) == ["fake", "import:csv"]


def test_a_surplus_twin_is_doubtful_only_on_a_day_a_complete_feed_window_covered(w):
    c, _s, ledger, sink = w
    ref = run(sink.known_account_ref("carol", "uid-main", "sess-1")) or run(sink.account_ref("carol", "eri-account:acc-main"))
    one = [RawInput(dedup.Row(ref, date(2026, 10, 3), -82.3, "EUR", "GROCERY MARKET", provider="fake", txn_id="g1", id_stability="session"),
                    payload={"g": 1}, provider_account_uid="uid-main", connection_id="sess-1")]
    run(sink.append("carol", BatchSpec("fake", "sync", "sess-1", date(2026, 10, 1), date(2026, 10, 10)), one))
    two = "Date;Description;Amount\n2026-10-03;GROCERY MARKET;-82,30\n2026-10-03;GROCERY MARKET;-82,30\n"
    p = preview(c, two, account="acc-main").json()
    assert (p["present"], p["new"], p["doubtful"]) == (1, 0, 1) and p["feed_coverage_known"] is True     # the feed listed that day once
    other = "Date;Description;Amount\n2026-11-20;GROCERY MARKET;-82,30\n2026-11-20;GROCERY MARKET;-82,30\n"   # no feed window there
    assert preview(c, other, account="acc-main").json()["new"] == 2


GOLDEN_FEED = dict(day=date(2026, 10, 12), desc="GROCERY MARKET NORD", amount=-20.0)
GOLDEN_FILE = "Date;Description;Amount\n2026-10-13;GROCERY MARKET;-20,00\n"


def _doubtful_setup(w):
    c, _s, ledger, sink = w
    ref = run(sink.account_ref("carol", "eri-account:acc-sav"))
    feed = RawInput(dedup.Row(ref, GOLDEN_FEED["day"], GOLDEN_FEED["amount"], "EUR", GOLDEN_FEED["desc"], provider="fake", txn_id="n1",
                              id_stability="session"), payload={"n": 1})
    run(sink.append("carol", BatchSpec("fake", "sync"), [feed]))
    return c, ledger


def test_a_doubtful_pair_is_shown_side_by_side_and_decided_once_and_remembered(w):
    c, ledger = _doubtful_setup(w)
    p = preview(c, GOLDEN_FILE, detail=True).json()
    assert (p["present"], p["new"], p["doubtful"]) == (0, 0, 1)
    assert p["doubtful_rows"][0]["key"] == p["rows"][0]["key"]
    row = p["rows"][0]
    assert row["outcome"] == "doubtful" and row["description"] == "GROCERY MARKET" and row["category_guess"]
    cand = row["candidates"][0]
    assert (cand["date"], cand["amount"], cand["description"]) == ("2026-10-12", "-20.00", "GROCERY MARKET NORD")
    assert commit(c, GOLDEN_FILE, p["plan"]).json()["doubtful_left"] == 1       # undecided: nothing is written, nothing is lost
    assert len(ledger.records) == 1 and not ledger.decided
    dec = [{"incoming_key": row["key"], "raw_id": cand["raw_id"], "decision": "same"}]
    p2 = preview(c, GOLDEN_FILE, decisions=dec).json()
    assert (p2["present"], p2["new"], p2["doubtful"]) == (1, 0, 0)
    j = commit(c, GOLDEN_FILE, p2["plan"], decisions=dec).json()
    assert (j["decided"], j["sightings_added"], j["records_created"]) == (1, 1, 0) and len(ledger.records) == 1
    assert len(ledger.decided) == 1 and ledger.decided[0]["decision"] == "same" and ledger.decided[0]["by"] == "carol"
    assert "decided=1" in ledger.audits[-1]["action"]
    assert preview(c, GOLDEN_FILE).json()["outcomes"] == {"known": 1}              # the answer is remembered: never asked again


def test_a_different_decision_makes_a_new_record_and_is_remembered(w):
    c, ledger = _doubtful_setup(w)
    row = preview(c, GOLDEN_FILE, detail=True).json()["rows"][0]
    dec = [{"incoming_key": row["key"], "raw_id": row["candidates"][0]["raw_id"], "decision": "different"}]
    p = preview(c, GOLDEN_FILE, decisions=dec).json()
    assert (p["new"], p["doubtful"]) == (1, 0)
    assert commit(c, GOLDEN_FILE, p["plan"], decisions=dec).json()["records_created"] == 1 and len(ledger.records) == 2
    assert preview(c, GOLDEN_FILE).json()["outcomes"] == {"known": 1}


def test_a_decision_about_a_pair_nobody_asked_is_refused_and_writes_nothing(w):
    c, ledger = _doubtful_setup(w)
    row = preview(c, GOLDEN_FILE, detail=True).json()["rows"][0]
    for bad in ({"incoming_key": row["key"], "raw_id": 999, "decision": "same"},
                {"incoming_key": "import:csv|nope", "raw_id": row["candidates"][0]["raw_id"], "decision": "same"}):
        assert preview(c, GOLDEN_FILE, decisions=[bad]).status_code == 422
        assert commit(c, GOLDEN_FILE, "0" * 64, decisions=[bad]).status_code == 422
    assert preview(c, GOLDEN_FILE, decisions=[{"incoming_key": "k", "raw_id": 1, "decision": "maybe"}]).status_code == 422
    assert len(ledger.records) == 1 and not ledger.decided and not ledger.audits


def test_a_ledger_that_moved_since_the_preview_refuses_the_commit_and_writes_nothing(w):
    c, _s, ledger, sink = w
    p = preview(c, PLAIN).json()
    ref = run(sink.account_ref("carol", "eri-account:acc-sav"))
    run(sink.append("carol", BatchSpec("fake", "sync"), [RawInput(dedup.Row(
        ref, date(2026, 10, 1), -3.5, "EUR", "COFFEE HOUSE", provider="fake", txn_id="z", id_stability="session"), payload={"z": 1})]))
    before = (len(ledger.records), len(ledger.sources), len(ledger.batches), len(ledger.audits))
    r = commit(c, PLAIN, p["plan"])
    assert r.status_code == 409 and "ledger changed" in r.json()["detail"]
    assert before == (len(ledger.records), len(ledger.sources), len(ledger.batches), len(ledger.audits))
    assert commit(c, PLAIN, preview(c, PLAIN).json()["plan"]).status_code == 200      # a fresh preview commits


def test_a_commit_for_another_file_or_a_made_up_plan_is_refused(w):
    c, _s, ledger, _ = w
    p = preview(c, CSV).json()
    other = CSV.replace("-3,50", "-3,60")
    r = c.post(P + "/commit", headers=CAROL, json={"account": "acc-sav", "content_b64": b64(other), "sha256": p["sha256"], "plan": p["plan"]})
    assert r.status_code == 409 and "not the one that was approved" in r.json()["detail"]
    assert commit(c, CSV, "f" * 64).status_code == 409
    assert commit(c, CSV, "nothex").status_code == 422
    assert not ledger.records


def test_a_failed_commit_leaves_the_ledger_as_it_was(w, monkeypatch):
    c, _s, ledger, sink = w
    p = preview(c, CSV).json()
    orig = type(ledger).session

    from finance_agent.native import rawledger as RL

    async def boom(self, *a, **k):
        raise RuntimeError("disk full")
    monkeypatch.setattr(RL.MemorySession, "audit", boom)         # the last step of the transaction fails
    with pytest.raises(RuntimeError):
        commit(c, CSV, p["plan"])
    assert not ledger.records and not ledger.sources and not ledger.audits and not ledger.decided


# -- who may do it ------------------------------------------------------------------------------------------------

def test_another_persons_account_is_a_404_for_both_routes_and_nothing_is_written(w):
    c, _s, ledger, _ = w
    assert preview(c, CSV, account="acc-dave").status_code == 404
    assert commit(c, CSV, "0" * 64, account="acc-dave").status_code == 404
    assert preview(c, CSV, account="acc-nope").status_code == 404
    assert preview(c, CSV, account="acc-sav", who=DAVE).status_code == 404           # and the other way round
    assert untouched(ledger)
    assert preview(c, CSV, account="acc-dave", who=DAVE).status_code == 200          # his own works


def test_a_co_holder_of_a_joint_account_imports_into_their_own_ledger_and_a_stranger_cannot(w):
    c, store, ledger, _ = w
    run(store.save_account(StoredAccount(id="acc-joint", person="carol", name="Joint", kind="bank", tipo="cointestato",
                                         titolari=("carol", "dave"), manual=True)))
    mine = preview(c, CSV, account="acc-joint", who=DAVE)            # same rule as the older statement route: holders are in
    assert mine.status_code == 200 and mine.json()["new"] == 4
    assert commit(c, CSV, mine.json()["plan"], account="acc-joint", who=DAVE).json()["new"] == 4
    assert {r["person"] for r in ledger.records.values()} == {"dave"}                 # the ledger is per person: carol's has nothing
    assert preview(c, CSV, account="acc-joint").json()["new"] == 4                    # for her it is still all new
    assert preview(c, CSV, account="acc-joint", who={"X-Brain-User": "erin", "X-Brain-Connectors": ""}).status_code == 404


def test_a_body_cannot_name_another_person(w):
    c, *_ = w
    r = c.post(P + "/preview", headers=CAROL, json={"account": "acc-sav", "content_b64": b64(CSV), "person": "dave"})
    assert r.status_code == 422


def test_a_wrapper_mode_person_has_no_raw_copy(w, monkeypatch):
    c, _s, ledger, _ = w
    monkeypatch.setenv("FINANCE_NATIVE_USERS", "somebody-else")
    assert preview(c, CSV, who=ALICE).status_code == 404 and untouched(ledger)      # alice has a wrapper and is not listed


def test_off_unless_every_flag_is_on(w, monkeypatch):
    c, *_ = w
    monkeypatch.setenv("FINANCE_RAW_ENABLED", "")
    assert preview(c, CSV).status_code == 404 and commit(c, CSV, "0" * 64).status_code == 404
    monkeypatch.setenv("FINANCE_RAW_ENABLED", "1")
    monkeypatch.setenv("FINANCE_NATIVE_ENABLED", "")
    assert preview(c, CSV).status_code == 404
    monkeypatch.setenv("FINANCE_NATIVE_ENABLED", "1")
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "")
    assert preview(c, CSV).status_code == 404


def test_no_key_file_stops_the_ledger_with_a_code_and_nothing_else(w, tmp_path):
    from finance_agent import app as appmod
    c, _s, ledger, _ = w
    appmod.app.state.raw_sink = RawSink(ledger, master=lambda: rawcrypto.load_master({}))
    r = preview(c, CSV)
    assert r.status_code == 503 and r.json()["code"] == "raw_key_missing" and untouched(ledger)
    assert c.post("/app/view/v1/native/statement/check?account=acc-sav", headers=CAROL, content=CSV.encode()).status_code == 200


def test_the_old_statement_routes_are_untouched(w):
    c, _s, ledger, _ = w
    r = c.post("/app/view/v1/native/statement?account=acc-sav&sha256=" + sha(CSV), headers=CAROL, content=CSV.encode())
    assert r.status_code == 200 and r.json()["inserted"] == 4 and untouched(ledger)


# -- inputs -------------------------------------------------------------------------------------------------------

def test_bad_input_is_refused_before_anything_is_planned(w):
    c, _s, ledger, _ = w
    assert c.post(P + "/preview", headers=CAROL, json={"account": "acc-sav", "content_b64": "!!!not base64"}).status_code == 422
    assert preview(c, "Date;Description;Amount\n").status_code == 422                 # no rows
    assert preview(c, "nothing like a statement at all", format="csv").status_code == 422
    assert preview(c, CSV, format="pdf").status_code == 422
    assert untouched(ledger)


OFX = ("OFXHEADER:100\n<OFX><BANKMSGSRSV1><STMTTRNRS><STMTRS><CURDEF>EUR<BANKTRANLIST>\n"
       "<STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20261001<TRNAMT>-3.50<FITID>F-100<NAME>COFFEE HOUSE<MEMO>card</STMTTRN>\n"
       "<STMTTRN><TRNTYPE>CREDIT<DTPOSTED>20261002<TRNAMT>2000.00<FITID>F-101<NAME>SALARY ACME CORP</STMTTRN>\n"
       "</BANKTRANLIST></STMTRS></STMTTRNRS></BANKMSGSRSV1></OFX>\n")


def test_an_ofx_id_is_trusted_a_reordered_file_adds_nothing_and_a_csv_overlap_asks(w):
    c, _s, ledger, _ = w
    p = preview(c, OFX).json()
    assert p["format"] == "ofx" and p["new"] == 2
    assert commit(c, OFX, p["plan"]).json()["new"] == 2
    first, second = OFX.split("<STMTTRN>")[1:3]
    reordered = OFX.replace("<STMTTRN>" + first + "<STMTTRN>" + second, "<STMTTRN>" + second + "<STMTTRN>" + first)
    assert reordered != OFX and preview(c, reordered).json()["outcomes"] == {"known": 2}
    assert preview(c, OFX).json()["outcomes"] == {"known": 2}
    overlap = "Date;Description;Amount\n2026-10-01;COFFEE HOUSE;-3,50\n2026-10-05;NEW SHOP;-9,00\n"
    po = preview(c, overlap).json()      # the bank's own text is «COFFEE HOUSE card»: a file that lacks the memo is a question, not a silent merge
    assert (po["present"], po["new"], po["doubtful"]) == (0, 1, 1)
    assert len(ledger.records) == 2


def test_a_date_format_or_description_change_between_files_is_still_the_same_transaction(w):
    c, _s, ledger, _ = w
    a = "Date;Description;Amount\n01/10/2026;Coffee  House;-3,50\n"
    b = "Date;Description;Amount\n2026-10-01;COFFEE HOUSE;-3.50\n"
    assert commit(c, a, preview(c, a).json()["plan"]).json()["new"] == 1
    pb = preview(c, b).json()
    assert (pb["present"], pb["new"]) == (1, 0) and len(ledger.records) == 1


def test_a_different_amount_is_never_fuzzy_matched(w):
    c, _s, ledger, _ = w
    a = "Date;Description;Amount\n2026-10-01;COFFEE HOUSE;-3,50\n"
    b = "Date;Description;Amount\n2026-10-01;COFFEE HOUSE;-3,51\n"
    commit(c, a, preview(c, a).json()["plan"])
    assert preview(c, b).json()["new"] == 1


# -- privacy ------------------------------------------------------------------------------------------------------

def test_markers_never_appear_in_a_default_response_a_log_the_audit_trail_or_a_refusal(w, caplog):
    c, _s, ledger, sink = w
    caplog.set_level(logging.DEBUG)
    j = preview(c, CSV).json()
    bodies = [preview(c, CSV).text, commit(c, CSV, j["plan"]).text, commit(c, CSV, j["plan"]).text,        # the commit and its retry
              preview(c, CSV + "garbage line\n").text, commit(c, CSV, "f" * 64).text,                       # a 409
              preview(c, CSV, decisions=[{"incoming_key": "k", "raw_id": 1, "decision": "same"}]).text,       # a 422
              c.post(P + "/preview", headers=CAROL, json={"account": "acc-sav", "content_b64": b64(CSV), "x": 1}).text]
    blob = "\n".join(bodies + [r.getMessage() for r in caplog.records] + [json.dumps(ledger.audits)])
    for m in (MARK_CP, MARK_FREE, MARK_REG, IBAN, "COFFEE HOUSE"):
        assert m not in blob                                         # counts, dates and a digest: no text at all by default
    for s in ledger.sources:                                         # at rest the payload is ciphertext
        assert s["payload"] and MARK_CP.encode() not in s["payload"] and MARK_FREE.encode() not in s["payload"]


def test_detail_shows_the_description_to_the_owner_but_never_the_counterparty_or_a_full_account_number(w):
    c, *_ = w
    t = preview(c, CSV, detail=True).text
    assert "COFFEE HOUSE" in t and MARK_FREE in t                    # the description the owner's own file carries
    assert MARK_CP not in t and MARK_REG not in t and IBAN not in t  # not the counterparty column, not an unread one, not the number
    assert json.loads(t)["rows"][0]["description"].endswith("\u20260150")           # the number is cut to its last four characters


def test_a_failed_preview_error_names_a_code_not_a_row(w):
    c, *_ = w
    r = preview(c, "Date;Description;Amount\nnot a date;COFFEE HOUSE " + MARK_FREE + ";abc\n")
    assert r.status_code == 422 and MARK_FREE not in r.text and "COFFEE" not in r.text


# -- the library --------------------------------------------------------------------------------------------------

def test_sink_preview_is_read_only_and_commit_equals_preview(keyfile):
    store = MemoryRawStore()
    sink = RawSink(store, master=lambda: rawcrypto.load_master({rawcrypto.KEY_FILE_ENV: keyfile}))
    ins = [RawInput(dedup.Row("r1", date(2026, 10, d), -d, "EUR", f"SHOP {d}", provider="import:csv", id_stability="none")) for d in (1, 2, 3)]
    ip = run(sink.preview("alice", ins, bind="b"))
    assert ip.counts["new"] == 3 and not store.keys and not store.records and not store.batches
    res = run(sink.commit("alice", BatchSpec("import:csv", "file", file_sha256="f" * 64), ins, expect=ip.digest, bind="b", actor="alice"))
    assert res.counts == ip.counts and res.stats["records_created"] == 3 and len(store.audits) == 1
    with pytest.raises(ValueError):
        run(sink.commit("alice", BatchSpec("x", "sync"), ins, expect=ip.digest))
    assert run(sink.preview("bob", ins, bind="b")).counts["new"] == 3                # another person's ledger is empty to them
    assert Decision("k", 1, "same").decision == "same"
