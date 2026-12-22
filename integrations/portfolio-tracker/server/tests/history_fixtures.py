# SPDX-License-Identifier: MPL-2.0
"""Invented legacy rows for the history import tests (SPEC §934): no real person, bank, account or movement."""
from datetime import date

from finance_agent.native.model import StoredAccount
from finance_agent.native.rawdb import LegacyRow
from finance_agent.native.store import MemoryStore

BOUNDARY = date(2026, 7, 1)
SECRET_WORDS = ("ZEBRA CAFE", "QUOKKA RENT", "WOMBAT PAYROLL")      # invented descriptions: must never appear in a report


def lrow(acct, day, cents, tid, desc="ZEBRA CAFE", provider="bankfeed", kind="", ref="", raw=True, src="uid-1"):
    return LegacyRow(provider=provider, src_uid=src, account=acct, transaction_id=tid, day=day, cents=cents, currency="EUR",
                     description=desc, kind=kind, entry_ref=ref, has_raw=raw)


def legacy_rows():
    return [
        lrow("L-1", date(2026, 5, 2), -1250, "t1", "ZEBRA CAFE", ref="e1"),
        lrow("L-1", date(2026, 5, 2), -1250, "t2", "ZEBRA CAFE", ref="e2"),                 # identical twin: both stay
        lrow("L-1", date(2026, 5, 31), 250000, "t3", "WOMBAT PAYROLL", raw=False),
        lrow("L-1", date(2026, 6, 15), 80000, "t4", "QUOKKA RENT", provider="wealthfolio_backfill", kind="WITHDRAWAL"),   # positive + kind
        lrow("L-1", date(2026, 6, 20), 0, "t5", "TRADE", kind="BUY"),                         # not cash flow
        lrow("L-1", date(2026, 6, 21), -300, "t6", "ZEBRA CAFE"),
        lrow("L-1", date(2026, 6, 21), -999, "t6", "QUOKKA RENT"),                            # same id twice: doubtful
        lrow("L-1", date(2026, 6, 22), -450, "", "ZEBRA CAFE"),                               # no id
        lrow("L-1", date(2026, 7, 1), -700, "t7", "ZEBRA CAFE"),                              # ON the boundary: native side
        lrow("L-1", date(2026, 7, 5), -800, "t8", "ZEBRA CAFE"),
        lrow("L-2", date(2026, 6, 1), -100, "t1", "ZEBRA CAFE"),                              # same (provider, id) on another account
        lrow("L-9", date(2026, 6, 1), -100, "t9", "ZEBRA CAFE"),                              # an account nobody mapped
    ]


async def native_store(person="carol"):
    store = MemoryStore()
    for aid, name in (("acc-1", "Main"), ("acc-2", "Other")):
        await store.save_account(StoredAccount(id=aid, person=person, name=name, titolari=(person,)))
    return store
