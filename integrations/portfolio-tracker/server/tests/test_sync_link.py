# SPDX-License-Identifier: MPL-2.0
"""Sync-time transfer linking (`plan.sync_link`): mirrored legs and one-sided transfers become stored links, never spending; ambiguous ones are left for
review, nothing is dropped, a repeated pass writes nothing, an unlink is respected. Invented accounts and names only."""
import asyncio
from datetime import date

from finance_agent.cashflow import Tx
from finance_agent.plan import filters, sync_link
from finance_agent.plan.settings import MemorySettings
from finance_agent.plan.store_links import MemoryLinks
from finance_agent.plan.types import PlanAccount, tx_ids

TODAY = date(2026, 12, 20)
NOVA, LUNA, JOINT = PlanAccount("nova", "Nova Bank"), PlanAccount("luna", "Luna Savings", "savings"), PlanAccount("joint", "Joint")
ACCTS = {a.id: a for a in (NOVA, LUNA, JOINT)}


def run(c):
    return asyncio.run(c)


def tx(day, amount, acct, desc="OPERATION", **kw):
    t = Tx(date.fromisoformat(day), amount, acct, desc, "test", **kw)
    return t


def link(rows, store=None, env=None, **kw):
    store = store or MemoryLinks()
    st = MemorySettings()
    rep = run(sync_link.link_person("alice", rows, ACCTS, store, TODAY, settings_store=st, env=env or {}, **kw))
    return rep, store, st


def test_mirrored_pair_is_linked_and_neither_spend_nor_income():
    rows = [tx("2026-12-10", -250.0, "nova"), tx("2026-12-11", 250.0, "luna"), tx("2026-12-12", -9.9, "nova", "SHOP")]
    rep, store, st = link(rows)
    assert (rep.pairs_linked, rep.review_pairs) == (1, 0)
    links = run(store.links("alice"))
    assert len(links) == 1 and links[0].status == "auto" and links[0].reason == (sync_link.PAIR_TAG,) and links[0].in_tx
    out = filters.exclude_transfers(rows, links, tx_ids(rows))
    assert [t.tipo for t in out[:2]] == ["trasferimento", "trasferimento"] and out[2].tipo == ""
    assert st.audits and st.audits[0][0] == "sync" and "pairs_linked=1" in st.audits[0][2]


def test_repeated_pass_is_a_no_op():
    rows = [tx("2026-12-10", -250.0, "nova"), tx("2026-12-11", 250.0, "luna")]
    _, store, _ = link(rows)
    rep2, _, st2 = link(rows, store)
    assert rep2.pairs_linked == 0 and len(run(store.links("alice"))) == 1 and not st2.audits


def test_ambiguous_candidates_are_not_linked_and_not_dropped():
    rows = [tx("2026-12-10", -100.0, "nova"), tx("2026-12-10", 100.0, "luna"), tx("2026-12-11", 100.0, "joint")]
    rep, store, _ = link(rows)
    assert (rep.pairs_linked, rep.review_pairs) == (0, 1) and run(store.links("alice")) == []


def test_transfer_plus_fee_two_against_three_legs_goes_to_review():
    rows = [tx("2026-12-10", -100.0, "nova"), tx("2026-12-10", -2.0, "nova", "FEE"), tx("2026-12-10", 100.0, "luna"), tx("2026-12-11", 100.0, "joint")]
    rep, store, _ = link(rows)
    assert rep.pairs_linked == 0 and rep.review_pairs == 1 and run(store.links("alice")) == []


def test_unlinked_pair_is_respected_on_the_next_pass():
    rows = [tx("2026-12-10", -250.0, "nova"), tx("2026-12-11", 250.0, "luna")]
    _, store, _ = link(rows)
    lk = run(store.links("alice"))[0]
    run(store.set_status("alice", lk.id, "undone", "person"))
    rep, _, _ = link(rows, store)
    assert rep.pairs_linked == 0 and run(store.links("alice", ("auto", "confirmed"))) == []


def test_different_currency_or_amount_is_not_a_pair():
    rows = [tx("2026-12-10", -250.0, "nova"), tx("2026-12-11", 250.01, "luna")]
    assert link(rows)[0].pairs_linked == 0


def test_one_sided_transfer_by_hint_is_linked():
    env = {"FINANCE_OWN_ACCOUNT_HINTS": "Old Savings=EX00 1234 5678|old savings"}
    rows = [tx("2026-12-10", -300.0, "nova", "TRANSFER TO EX001234 5678 OLD SAVINGS"), tx("2026-12-11", -12.0, "nova", "CAFE")]
    rep, store, st = link(rows, env=env)
    assert (rep.one_sided_linked, rep.pairs_linked) == (1, 0)
    lk = run(store.links("alice"))[0]
    assert lk.in_tx is None and lk.kind == "external_own" and lk.counterpart_account.startswith("ext:") and lk.reason == (sync_link.HINT_TAG,)
    out = filters.exclude_transfers(rows, [lk], tx_ids(rows))
    assert out[0].tipo == "trasferimento" and out[1].tipo == ""
    assert run(store.externals("alice"))[0]["label"] == "Old Savings"
    rep2, _, _ = link(rows, store, env=env)                     # repeated pass: nothing new, no second external row
    assert rep2.one_sided_linked == 0 and len(run(store.links("alice"))) == 1 and len(run(store.externals("alice"))) == 1


def test_description_naming_two_own_accounts_goes_to_review():
    env = {"FINANCE_OWN_ACCOUNT_HINTS": "Old Savings=oldsav|old savings;Spare Pot=sparepot"}
    rows = [tx("2026-12-10", -300.0, "nova", "OLD SAVINGS AND SPAREPOT")]
    rep, store, _ = link(rows, env=env)
    assert rep.one_sided_linked == 0 and rep.review_one_sided == 1 and run(store.links("alice")) == []


def test_short_hints_are_ignored_and_other_persons_hints_too():
    env = {"FINANCE_OWN_ACCOUNT_HINTS": "Tiny=ab1;bob/Zeta Pot=qqqq9999"}
    assert sync_link.parse_hints("alice", env) == {}
    assert sync_link.parse_hints("bob", {"FINANCE_OWN_ACCOUNT_HINTS": "bob/Zeta Pot=qqqq9999"}) == {"Zeta Pot": ("QQQQ9999",)}


def test_a_pair_leg_is_not_also_a_one_sided_link():
    env = {"FINANCE_OWN_ACCOUNT_HINTS": "Old Savings=oldsav"}
    rows = [tx("2026-12-10", -250.0, "nova", "TO OLDSAV"), tx("2026-12-11", 250.0, "luna")]
    rep, store, _ = link(rows, env=env)
    assert (rep.pairs_linked, rep.one_sided_linked) == (1, 0) and run(store.links("alice"))[0].in_tx


def test_dry_run_writes_nothing_and_switch():
    rows = [tx("2026-12-10", -250.0, "nova"), tx("2026-12-11", 250.0, "luna")]
    rep, store, st = link(rows, apply=False)
    assert rep.pairs_linked == 1 and run(store.links("alice")) == [] and not st.audits
    assert sync_link.enabled({}) and not sync_link.enabled({"FINANCE_SYNC_LINK_TRANSFERS": "off"})


def test_fee_rows_and_empty_input():
    assert link([])[0].pairs_linked == 0
    rows = [tx("2026-12-10", -250.0, "nova"), tx("2026-12-11", 250.0, "luna"), Tx(date(2026, 12, 10), -1.0, "nova", "Bank fee", "plan:fee")]
    assert link(rows)[0].pairs_linked == 1


def test_transfers_view_lists_one_sided_ambiguous_rows():
    from finance_agent.plan import read_transfers
    from finance_agent.plan.settings import PlanSetting
    store = MemoryLinks()
    run(store.add_external("alice", "Old Savings", "other"))
    run(store.add_external("alice", "Spare Pot", "other"))
    rows = [tx("2026-12-10", -300.0, "nova", "OLD SAVINGS AND SPARE POT"), tx("2026-12-10", -5.0, "nova", "CAFE")]
    v = run(read_transfers.transfers_view("alice", rows, ACCTS, store, PlanSetting(person="alice"), TODAY))
    assert v["counts"]["one_sided_review"] == 1 and len(v["one_sided_review"]) == 1 and v["one_sided_review"][0]["accounts"] == ["Old Savings", "Spare Pot"]


def test_link_all_is_off_without_the_flags(monkeypatch, capsys):
    from finance_agent.plan import run as plan_run
    monkeypatch.delenv("FINANCE_PLAN_TRANSFERS", raising=False)
    assert run(plan_run.link_all()) == 0 and "off" in capsys.readouterr().out
