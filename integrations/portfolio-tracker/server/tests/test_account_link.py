# SPDX-License-Identifier: MPL-2.0
"""SPEC 1010.2: two holders connect the same shared account; the native layer links the two copies into ONE. Dry run, revert, no raw-ledger write, the
next sync does not undo it. Invented data only (Nova, Luna, Example Bank)."""
import asyncio
import json
import os
from datetime import date, timedelta

from native_fixtures import NOW, TODAY, tx

from finance_agent.native import account_link as AL, accounts_cli as C
from finance_agent.native.budget import MemoryLedger
from finance_agent.native.model import Connection, StoredAccount, with_fingerprints
from finance_agent.native.store import MemoryStore


def run(c):
    return asyncio.run(c)


def acc(i, person, mask="4321", inst="Example Bank", conn="", uid="", cur="EUR", kind="bank", active=True, titolari=None, tipo="personale"):
    return StoredAccount(id=i, person=person, name="Joint", kind=kind, currency=cur, tipo=tipo, titolari=titolari or (person,), connection_id=conn,
                         source_uid=uid, mask=mask, institution=inst, active=active)


def movements(n=8, start=date(2026, 9, 1)):
    return [(start + timedelta(days=3 * k), -(10.0 + k)) for k in range(n)]


async def world(shared=8, mask_b="4321", extra_b=0, older_b=0):
    st = MemoryStore()
    await st.save_connection(Connection(id="s-nova", provider="fake", institution_id="XX:Example Bank", institution_name="Example Bank", person="nova", last_ok_at=NOW))
    await st.save_connection(Connection(id="s-luna", provider="fake", institution_id="XX:Example Bank", institution_name="Example Bank", person="luna", last_ok_at=NOW))
    await st.save_account(acc("a-nova", "nova", conn="s-nova", uid="u1"))
    await st.save_account(acc("a-luna", "luna", mask=mask_b, conn="s-luna", uid="u9"))
    mv = movements(shared)
    await st.add_transactions("a-nova", "fake", with_fingerprints("a-nova", [tx("u1", d, a, "CARD EXAMPLEMART") for d, a in mv]))
    rb = [tx("u9", d, a, "CARD EXAMPLEMART") for d, a in mv] + [tx("u9", date(2026, 8, 1) - timedelta(days=k), -5.0 - k, "OLDER") for k in range(older_b)]
    rb += [tx("u9", date(2026, 11, 1) + timedelta(days=k), -3.0 - k, "NEWER") for k in range(extra_b)]
    await st.add_transactions("a-luna", "fake", with_fingerprints("a-luna", rb))
    return st


def go(st, *args, ledger=None):
    out = []
    code = run(C.run(list(args), store=st, ledger=ledger, out=out.append))
    return code, out


def test_detect_finds_the_pair_and_prints_only_counts_and_ids():
    st = run(world())
    code, out = go(st, "link-detect", "--person", "nova")
    assert code == 0 and any("tier=strong" in l and "a-luna" in l or "a-nova" in l for l in out)
    assert out[-1].startswith("1 candidate(s): strong=1 possible=0")
    assert not any("4321" in l or "Joint" in l or "10.0" in l for l in out)


def test_the_primary_is_the_account_with_the_longer_history():
    st = run(world(older_b=4))
    c = AL.find(run(st.accounts()), {a.id: run(st.transactions([a.id], date(2000, 1, 1), TODAY)) for a in run(st.accounts())}, {})
    assert (c[0].primary, c[0].alias, c[0].alias_older) == ("a-luna", "a-nova", 0)


def test_different_last_four_or_institution_or_currency_or_the_same_person_is_never_a_candidate():
    for kw in ({"mask_b": "9999"},):
        st = run(world(**kw))
        assert go(st, "link-detect", "--person", "nova")[1][-1].startswith("0 candidate(s)")
    st = run(world())
    run(st.save_account(acc("a-luna", "luna", conn="s-luna", uid="u9", cur="USD")))
    assert go(st, "link-detect", "--person", "nova")[1][-1].startswith("0 candidate(s)")
    st = run(world())
    run(st.save_account(acc("a-luna", "luna", conn="s-luna", uid="u9", inst="Other Bank")))
    assert go(st, "link-detect", "--person", "nova")[1][-1].startswith("0 candidate(s)")
    st = run(world())
    run(st.save_account(acc("a-luna", "nova", conn="s-luna", uid="u9")))
    assert go(st, "link-detect", "--person", "nova")[1][-1].startswith("0 candidate(s)")


def test_a_matching_last_four_without_movements_to_compare_is_only_possible_and_needs_the_flag(tmp_path):
    st = run(world(shared=1))
    assert go(st, "link-detect", "--person", "nova")[1][-1].startswith("1 candidate(s): strong=0 possible=1")
    rf = str(tmp_path / "r.json")
    code, out = go(st, "link", "--person", "nova", "--primary", "a-nova", "--alias", "a-luna", "--revert-file", rf, "--apply")
    assert code == 2 and "--accept-possible" in out[0] and not os.path.exists(rf)
    assert go(st, "link", "--person", "nova", "--primary", "a-nova", "--alias", "a-luna", "--revert-file", rf, "--accept-possible", "--apply")[0] == 0


def test_the_bank_identification_hash_alone_is_strong_evidence():
    async def go2():
        st = MemoryStore()
        await st.save_account(acc("a-nova", "nova", mask="", conn="c1", uid="u1"))
        await st.save_account(acc("a-luna", "luna", mask="", conn="c2", uid="u2"))
        led = MemoryLedger()
        from finance_agent.native.budget import KIND_IDENT
        await led.save_account_ref("c1", "u1", KIND_IDENT, "hash-1")
        await led.save_account_ref("c2", "u2", KIND_IDENT, "hash-1")
        return st, led
    st, led = run(go2())
    assert go(st, "link-detect", "--person", "nova", ledger=led)[1][-1].startswith("1 candidate(s): strong=1")
    assert go(st, "link-detect", "--person", "nova")[1][-1].startswith("0 candidate(s)")


def test_dry_run_changes_nothing_apply_links_revert_restores_and_a_second_apply_is_idempotent(tmp_path):
    st = run(world())
    rf = str(tmp_path / "r.json")
    base = ["link", "--person", "nova", "--primary", "a-nova", "--alias", "a-luna", "--revert-file", rf]
    before = run(st.accounts())
    code, out = go(st, *base)
    assert code == 0 and "dry run" in out[0] and not os.path.exists(rf) and run(st.accounts()) == before
    assert go(st, *base, "--apply")[1][-1] == "applied"
    assert oct(os.stat(rf).st_mode & 0o777) == "0o600"
    accs = {a.id: a for a in run(st.accounts())}
    assert accs["a-nova"].tipo == "cointestato" and accs["a-nova"].titolari == ("luna", "nova") and accs["a-nova"].active
    assert accs["a-luna"].active is False and accs["a-luna"].tipo == "cointestato" and accs["a-luna"].titolari == ("luna", "nova")
    assert "nothing to change" in go(st, *base, "--apply")[1][0]
    d = json.load(open(rf))
    assert d["kind"] == "account_link" and d["before"]["a-nova"]["tipo"] == "personale"
    assert go(st, "link-revert", "--person", "nova", "--revert-file", rf)[1][0].endswith("(dry run: add --apply)")
    assert go(st, "link-revert", "--person", "nova", "--revert-file", rf, "--apply")[1][-1] == "restored"
    assert run(st.accounts()) == before
    assert go(st, "link-revert", "--person", "luna", "--revert-file", rf)[0] == 2                   # another person's file


def test_the_link_leaves_each_holder_one_account_and_each_sees_it():
    from finance_agent.native import wiring
    st = run(world())
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        go(st, "link", "--person", "luna", "--primary", "a-nova", "--alias", "a-luna", "--revert-file", d + "/r.json", "--apply")
    seen = run(wiring.scopes_extra(st))
    assert list(seen) == ["a-nova"] and seen["a-nova"].titolari == ("luna", "nova") and seen["a-nova"].cointestato
    for who in ("nova", "luna"):
        mine = [a for a in run(st.accounts(who)) if a.active and a.kind == "bank"]
        assert [a.id for a in mine] == ["a-nova"]                                                   # counted once in a balance or a net worth


def test_history_that_would_be_hidden_needs_an_explicit_yes(tmp_path):
    st = run(world(older_b=4))
    rf = str(tmp_path / "r.json")
    code, out = go(st, "link", "--person", "nova", "--primary", "a-nova", "--alias", "a-luna", "--revert-file", rf, "--apply")
    assert code == 2 and "older" in out[0] and not os.path.exists(rf)
    assert go(st, "link", "--person", "nova", "--primary", "a-luna", "--alias", "a-nova", "--revert-file", rf, "--apply")[0] == 0


def test_refusals(tmp_path):
    st = run(world())
    rf = str(tmp_path / "r.json")
    assert go(st, "link", "--person", "zed", "--primary", "a-nova", "--alias", "a-luna", "--revert-file", rf)[0] == 2           # not yours
    assert go(st, "link", "--person", "nova", "--primary", "a-nova", "--alias", "a-nova", "--revert-file", rf)[0] == 2
    assert go(st, "link", "--person", "nova", "--primary", "a-nova", "--revert-file", rf)[0] == 2                                  # needs both
    run(st.save_account(acc("a-x", "nova", mask="1111", conn="s-nova", uid="u3")))
    assert go(st, "link", "--person", "nova", "--primary", "a-nova", "--alias", "a-x", "--revert-file", rf)[0] == 2              # same person
    run(st.save_account(acc("a-y", "luna", mask="2222", conn="s-luna", uid="u4")))
    code, out = go(st, "link", "--person", "nova", "--primary", "a-nova", "--alias", "a-y", "--revert-file", rf)
    assert code == 2 and "nothing in the data" in out[0]


def test_a_sync_after_the_link_neither_restores_the_copy_nor_rewrites_the_holders(tmp_path):
    """The risk named by the design: the next sync run must not undo the link (it only reads accounts, it syncs the ACTIVE ones)."""
    from test_native_sync import FakeProvider
    from finance_agent.native.sync import sync_all
    st = run(world())
    go(st, "link", "--person", "nova", "--primary", "a-nova", "--alias", "a-luna", "--revert-file", str(tmp_path / "r.json"), "--apply")
    p = FakeProvider()
    p.rows = []
    run(sync_all(st, lambda pid: p, TODAY, now=NOW))
    run(sync_all(st, lambda pid: p, TODAY, now=NOW))
    accs = {a.id: a for a in run(st.accounts())}
    assert accs["a-luna"].active is False and accs["a-nova"].titolari == ("luna", "nova") and accs["a-nova"].tipo == "cointestato"
    assert any(a == "u1" for a, *_ in p.asked) and not any(a == "u9" for a, *_ in p.asked)             # the live copy is synced, the archived one is no longer asked


def test_the_joint_default_is_an_equal_share_for_both_holders_after_the_link(tmp_path):
    from finance_agent.books.attribution import Resolver
    from finance_agent.books.ctx import Joint
    st = run(world())
    go(st, "link", "--person", "nova", "--primary", "a-nova", "--alias", "a-luna", "--revert-file", str(tmp_path / "r.json"), "--apply")
    a = {x.id: x for x in run(st.accounts())}["a-nova"]
    r = Resolver("nova", {a.id: Joint(tuple(sorted(a.titolari)), len(a.titolari) < 2)})
    assert r.my_percent(a.id, "", TODAY)[0] == 50 and Resolver("luna", {a.id: Joint(a.titolari)}).mine(a.id, "", TODAY, 1001) + r.mine(a.id, "", TODAY, 1001) == 1001
