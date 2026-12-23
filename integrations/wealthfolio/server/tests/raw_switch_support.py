# SPDX-License-Identifier: MPL-2.0
"""Helpers shared by the raw-ledger provider-switch and migration tests. Invented data only."""
import asyncio
import dataclasses
from datetime import date, timedelta

from finance_agent.native import dedup, rawcrypto
from finance_agent.native.enable_banking import EnableBankingProvider
from finance_agent.native.powens import PowensProvider
from finance_agent.native.rawledger import MemoryRawStore, RawInput, RawSink

PERSON = "carol"
OWN_NUMBER = "FR7600001000020000000000150"      # invented


def run(c):
    return asyncio.run(c)


def make_sink(tmp_path, store=None):
    key = tmp_path / "raw.key"
    if not key.exists():
        rawcrypto.genkey(str(key))
    env = {rawcrypto.KEY_FILE_ENV: str(key)}
    return RawSink(store or MemoryRawStore(), master=lambda: rawcrypto.load_master(env))


# -- two providers' formats (golden fixtures): the same invented movements as each provider's adapter reads them -----------

def eb_entry(ref, day, amount, text, party=""):
    debit = amount < 0
    e = {"entry_reference": ref, "booking_date": day, "value_date": day, "status": "BOOK",
         "transaction_amount": {"amount": f"{abs(amount):.2f}", "currency": "EUR"},
         "credit_debit_indicator": "DBIT" if debit else "CRDT", "remittance_information": [text]}
    e["creditor" if debit else "debtor"] = {"name": party}
    return e


def pw_entry(tid, day, amount, text, party=""):
    return {"id": tid, "date": day, "rdate": day, "value": amount, "original_wording": text, "simplified_wording": text,
            "counterparty": party, "coming": False, "active": True}


def eb_inputs(ref, entries, uid="eb-acct-1"):
    out = []
    for e in entries:
        t = EnableBankingProvider._tx(uid, e)
        out.append(_input(ref, t, e, "enable_banking", "eb-1", uid))
    return out


def pw_inputs(ref, entries, uid="pw-acct-9"):
    out = []
    for e in entries:
        t = PowensProvider._tx(uid, e)
        out.append(_input(ref, t, e, "powens", "pw-1", uid))
    return out


def _input(ref, t, payload, provider, version, uid):
    row = dedup.Row(account_ref=ref, booked_at=t.booked_at, amount=t.amount, currency=t.currency,
                    description=t.description or t.counterparty, provider=provider, txn_id=t.uid or "", status="booked",
                    id_stability="session" if t.uid else dedup.NONE)
    return RawInput(row=row, payload=payload, counterparty=t.counterparty, provider_account_uid=uid, adapter_version=version)


def records_of(store, person=PERSON):
    """(day, cents, occurrence, sighting count) of every record: what a duplicate would change. No text."""
    out = []
    for r in store.records.values():
        if r["person"] == person:
            n = sum(1 for s in store.sources if s["raw_id"] == r["id"])
            out.append((r["account_ref"], r["booked_at"], r["cents"], r["occurrence"], n))
    return sorted(out)


def snapshot(store):
    import copy
    return copy.deepcopy((store.keys, store.records, store.sources, store.batches, store.decided, store.audits, store.refmap))
