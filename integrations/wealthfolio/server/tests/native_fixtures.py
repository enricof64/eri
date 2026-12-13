# SPDX-License-Identifier: AGPL-3.0-only
"""Fictional data for the native mode tests (SPEC §904): people, banks and amounts are invented."""
from datetime import date, datetime, timedelta, timezone

from finance_agent.native.model import Connection, FeedTransaction, Health, StoredAccount, StoredGoal, with_fingerprints
from finance_agent.native.store import MemoryStore

TODAY = date(2026, 10, 12)
NOW = datetime(2026, 10, 12, 8, 0, tzinfo=timezone.utc)
CAROL = {"X-Brain-User": "carol", "X-Brain-Connectors": ""}      # no Wealthfolio: native mode on its own


def tx(uid, day, amount, desc, cp=""):
    return FeedTransaction(account_uid=uid, booked_at=day, amount=amount, description=desc, counterparty=cp)


async def seed(store: MemoryStore, person="carol") -> MemoryStore:
    conn = Connection(id="sess-1", provider="fake", institution_id="XX:Example Bank", institution_name="Example Bank",
                      person=person, consent_expires_at=NOW + timedelta(days=60), last_ok_at=NOW)
    await store.save_connection(conn)
    main = StoredAccount(id="acc-main", person=person, name="Main account", kind="bank", titolari=(person,),
                         connection_id="sess-1", source_uid="uid-main", mask="1234", institution="Example Bank",
                         balance=2000.0, balance_at=TODAY)
    sav = StoredAccount(id="acc-sav", person=person, name="Rainy day", kind="savings", titolari=(person,),
                        institution="Example Bank", balance=5000.0, balance_at=TODAY - timedelta(days=30), manual=True)
    inv = StoredAccount(id="acc-inv", person=person, name="Index fund", kind="investment", titolari=(person,),
                        balance=10500.0, balance_at=TODAY, manual=True)
    loan = StoredAccount(id="acc-loan", person=person, name="Home loan", kind="loan", titolari=(person,),
                         balance=-90000.0, balance_at=TODAY, manual=True)
    for a in (main, sav, inv, loan):
        await store.save_account(a)
    rows = []
    for m in (8, 9, 10):
        rows += [tx("uid-main", date(2026, m, 1), 3000.0, "SALARY ACME CORP"),
                 tx("uid-main", date(2026, m, 5), -950.0, "RENT AGENCY"),
                 tx("uid-main", date(2026, m, 7), -13.49, "STREAMING SERVICE MONTHLY"),
                 tx("uid-main", date(2026, m, 9), -82.30, "GROCERY MARKET"),
                 tx("uid-main", date(2026, m, 9), -82.30, "GROCERY MARKET"),      # two identical: both stay
                 tx("uid-main", date(2026, m, 15 if m < 10 else 10), -45.10, "CAFE")]
    await store.add_transactions("acc-main", "fake", with_fingerprints("acc-main", rows))
    inv_rows = [tx("acc-inv", date(2026, 1, 15), 8000.0, "DEPOSIT"), tx("acc-inv", date(2026, 6, 15), 2000.0, "DEPOSIT")]
    await store.add_transactions("acc-inv", "import:csv", with_fingerprints("acc-inv", inv_rows))
    await store.save_goal(StoredGoal(id="g1", person=person, name="Emergency fund", target=10000.0,
                                     target_date=date(2027, 6, 30), started=date(2026, 1, 1), account_ids=["acc-sav"]))
    await store.save_health(Health("acc-main", date(2026, 10, 10), NOW, NOW + timedelta(days=60), "ok", ""))
    return store
