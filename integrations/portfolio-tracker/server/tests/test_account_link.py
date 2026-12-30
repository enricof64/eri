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


def acc(i, person, mask="5826", inst="Example Bank", conn="", uid="", cur="EUR", kind="bank", active=True, titolari=None, tipo="personale"):
    return StoredAccount(id=i, person=person, name="Joint", kind=kind, currency=cur, tipo=tipo, titolari=titolari or (person,), connection_id=conn,
                         source_uid=uid, mask=mask, institution=inst, active=active)


def movements(n=8, start=date(2026, 9, 1)):
    return [(start + timedelta(days=3 * k), -(10.0 + k)) for k in range(n)]


async def world(shared=8, mask_b="5826", extra_b=0, older_b=0):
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


CONF = ["--confirm-primary", "a-nova", "--confirm-alias", "a-luna"]


def go(st, *args, ledger=None):
    out = []
    code = run(C.run(list(args), store=st, ledger=ledger, out=out.append))
    return code, out


def test_detect_finds_the_pair_and_prints_only_counts_and_ids():
    st = run(world())
    code, out = go(st, "link-detect", "--person", "nova")
    assert code == 0 and any("tier=strong" in l and "a-luna" in l or "a-nova" in l for l in out)
    assert out[-1].startswith("1 candidate(s): strong=1 possible=0")
    assert not any("5826" in l or "Joint" in l or "10.0" in l for l in out)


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
    code, out = go(st, "link", "--person", "nova", "--primary", "a-nova", "--alias", "a-luna", "--revert-file", rf, "--confirm-primary", "a-nova", "--confirm-alias", "a-luna", "--apply")
    assert code == 2 and "--accept-possible" in out[0] and not os.path.exists(rf)
    assert go(st, "link", "--person", "nova", "--primary", "a-nova", "--alias", "a-luna", "--revert-file", rf, "--accept-possible", "--confirm-primary", "a-nova", "--confirm-alias", "a-luna", "--apply")[0] == 0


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
    assert go(st, *base, *CONF, "--apply")[1][-1] == "applied"
    assert oct(os.stat(rf).st_mode & 0o777) == "0o600"
    accs = {a.id: a for a in run(st.accounts())}
    assert accs["a-nova"].tipo == "cointestato" and accs["a-nova"].titolari == ("luna", "nova") and accs["a-nova"].active
    assert accs["a-luna"].active is False and accs["a-luna"].tipo == "cointestato" and accs["a-luna"].titolari == ("luna", "nova")
    assert "nothing to change" in go(st, *base, *CONF, "--apply")[1][0]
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
        go(st, "link", "--person", "luna", "--primary", "a-nova", "--alias", "a-luna", "--revert-file", d + "/r.json", "--confirm-primary", "a-nova", "--confirm-alias", "a-luna", "--apply")
    seen = run(wiring.scopes_extra(st))
    assert list(seen) == ["a-nova"] and seen["a-nova"].titolari == ("luna", "nova") and seen["a-nova"].cointestato
    for who in ("nova", "luna"):
        mine = [a for a in run(st.accounts(who)) if a.active and a.kind == "bank"]
        assert [a.id for a in mine] == ["a-nova"]                                                   # counted once in a balance or a net worth


def test_history_that_would_be_hidden_needs_an_explicit_yes(tmp_path):
    st = run(world(older_b=4))
    rf = str(tmp_path / "r.json")
    code, out = go(st, "link", "--person", "nova", "--primary", "a-nova", "--alias", "a-luna", "--revert-file", rf, "--confirm-primary", "a-nova", "--confirm-alias", "a-luna", "--apply")
    assert code == 2 and "older" in out[0] and not os.path.exists(rf)
    assert go(st, "link", "--person", "nova", "--primary", "a-luna", "--alias", "a-nova", "--revert-file", rf, "--confirm-primary", "a-luna", "--confirm-alias", "a-nova", "--apply")[0] == 0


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
    assert code == 2 and "last four" in out[0]


def test_a_sync_after_the_link_neither_restores_the_copy_nor_rewrites_the_holders(tmp_path):
    """The risk named by the design: the next sync run must not undo the link (it only reads accounts, it syncs the ACTIVE ones)."""
    from test_native_sync import FakeProvider
    from finance_agent.native.sync import sync_all
    st = run(world())
    go(st, "link", "--person", "nova", "--primary", "a-nova", "--alias", "a-luna", "--revert-file", str(tmp_path / "r.json"), "--confirm-primary", "a-nova", "--confirm-alias", "a-luna", "--apply")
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
    go(st, "link", "--person", "nova", "--primary", "a-nova", "--alias", "a-luna", "--revert-file", str(tmp_path / "r.json"), "--confirm-primary", "a-nova", "--confirm-alias", "a-luna", "--apply")
    a = {x.id: x for x in run(st.accounts())}["a-nova"]
    r = Resolver("nova", {a.id: Joint(tuple(sorted(a.titolari)), len(a.titolari) < 2)})
    assert r.my_percent(a.id, "", TODAY)[0] == 50 and Resolver("luna", {a.id: Joint(a.titolari)}).mine(a.id, "", TODAY, 1001) + r.mine(a.id, "", TODAY, 1001) == 1001


# ── hardening (spec 1010.2, evidence and revert) ─────────────────────────────────────────────────────────────────────────

async def two_banks(rows_a, rows_b, mask_a="5826", mask_b="5826", **kw):
    st = MemoryStore()
    await st.save_account(acc("a-nova", "nova", mask=mask_a, conn="s-nova", uid="u1", **kw))
    await st.save_account(acc("a-luna", "luna", mask=mask_b, conn="s-luna", uid="u9", **kw))
    await st.add_transactions("a-nova", "fake", with_fingerprints("a-nova", [tx("u1", d, a, t) for d, a, t in rows_a]))
    await st.add_transactions("a-luna", "fake", with_fingerprints("a-luna", [tx("u9", d, a, t) for d, a, t in rows_b]))
    return st


def rows_of(n, text="CARD EXAMPLEMART", start=date(2026, 9, 1)):
    return [(start + timedelta(days=3 * k), -(10.0 + k), text) for k in range(n)]


def test_unrelated_accounts_with_equal_last_four_and_three_equal_amounts_are_refused(tmp_path):
    st = run(two_banks(rows_of(3), rows_of(3, "DIFFERENT SHOP")))
    assert go(st, "link-detect", "--person", "nova")[1][-1].startswith("1 candidate(s): strong=0 possible=1")
    rf = str(tmp_path / "r.json")
    code, out = go(st, "link", "--person", "nova", "--primary", "a-nova", "--alias", "a-luna", "--revert-file", rf, *CONF, "--apply")
    assert code == 2 and "possible match" in out[0] and not os.path.exists(rf)
    # many equal amounts with other descriptions are still not strong
    st = run(two_banks(rows_of(9), rows_of(9, "DIFFERENT SHOP")))
    assert go(st, "link-detect", "--person", "nova")[1][-1].startswith("1 candidate(s): strong=0")


def test_five_identical_movements_are_not_enough_six_on_two_days_are(tmp_path):
    assert go(run(two_banks(rows_of(5), rows_of(5))), "link-detect", "--person", "nova")[1][-1].startswith("1 candidate(s): strong=0")
    assert go(run(two_banks(rows_of(6), rows_of(6))), "link-detect", "--person", "nova")[1][-1].startswith("1 candidate(s): strong=1")
    same_day = [(date(2026, 9, 1), -(10.0 + k), "CARD EXAMPLEMART") for k in range(8)]
    assert go(run(two_banks(same_day, same_day)), "link-detect", "--person", "nova")[1][-1].startswith("1 candidate(s): strong=0")


def test_a_placeholder_last_four_is_no_evidence():
    for m in ("0000", "1234", "4321", "abab", "x", ""):
        assert AL.meaningful_mask(m) == ""
    assert AL.meaningful_mask("5826") == "5826"
    st = run(two_banks(rows_of(8), rows_of(8), mask_a="0000", mask_b="0000"))
    assert go(st, "link-detect", "--person", "nova")[1][-1].startswith("1 candidate(s): strong=0")   # never strong on a placeholder


def test_different_currency_or_kind_or_the_same_person_says_why(tmp_path):
    rf = str(tmp_path / "r.json")
    args = ("link", "--person", "nova", "--primary", "a-nova", "--alias", "a-luna", "--revert-file", rf)
    st = run(world())
    run(st.save_account(acc("a-luna", "luna", mask="5826", conn="s-luna", uid="u9", cur="USD")))
    assert "currencies" in go(st, *args)[1][0]
    st = run(world())
    run(st.save_account(acc("a-luna", "luna", mask="5826", conn="s-luna", uid="u9", kind="savings")))
    assert "same kind" in go(st, *args)[1][0]
    st = run(world())
    run(st.save_account(acc("a-luna", "nova", mask="5826", conn="s-luna", uid="u9")))
    assert "same person" in go(st, *args)[1][0]


def test_apply_needs_both_ids_typed_back(tmp_path):
    st = run(world())
    rf = str(tmp_path / "r.json")
    base = ["link", "--person", "nova", "--primary", "a-nova", "--alias", "a-luna", "--revert-file", rf, "--apply"]
    for extra in ([], ["--confirm-primary", "a-nova"], ["--confirm-primary", "a-nova", "--confirm-alias", "a-nova"], ["--confirm-primary", "a-luna", "--confirm-alias", "a-nova"]):
        code, out = go(st, *base, *extra)
        assert code == 2 and "type both account ids" in out[-1] and not os.path.exists(rf)
    assert go(st, *base, *CONF)[0] == 0


def test_dry_run_names_both_holders(tmp_path):
    st = run(world())
    out = go(st, "link", "--person", "nova", "--primary", "a-nova", "--alias", "a-luna", "--revert-file", str(tmp_path / "r.json"))[1]
    assert "nova + luna" in out[0]


def _applied(tmp_path):
    st = run(world())
    rf = str(tmp_path / "r.json")
    assert go(st, "link", "--person", "nova", "--primary", "a-nova", "--alias", "a-luna", "--revert-file", rf, *CONF, "--apply")[0] == 0
    return st, rf


def test_revert_after_a_later_edit_is_refused_unless_forced(tmp_path):
    st, rf = _applied(tmp_path)
    from dataclasses import replace
    a = {x.id: x for x in run(st.accounts())}["a-luna"]
    run(st.save_account(replace(a, active=True)))                                                  # someone re-activated the copy
    code, out = go(st, "link-revert", "--person", "nova", "--revert-file", rf, "--apply")
    assert code == 2 and "changed since the link" in out[0] and "a-luna:active" in out[0] and "--force" in out[0]
    assert {x.id: x for x in run(st.accounts())}["a-nova"].tipo == "cointestato"                  # nothing was restored
    assert go(st, "link-revert", "--person", "nova", "--revert-file", rf, "--apply", "--force")[1][-1] == "restored"
    assert {x.id: x for x in run(st.accounts())}["a-nova"].tipo == "personale"


def test_revert_after_a_holder_or_owner_change_is_refused(tmp_path):
    st, rf = _applied(tmp_path)
    from dataclasses import replace
    a = {x.id: x for x in run(st.accounts())}["a-nova"]
    run(st.save_account(replace(a, titolari=("luna", "nova", "zed"))))
    assert go(st, "link-revert", "--person", "nova", "--revert-file", rf, "--apply")[0] == 2


def test_revert_file_never_overwrites_follows_a_link_or_lives_in_an_open_folder(tmp_path):
    st = run(world())
    link_args = lambda rf: ("link", "--person", "nova", "--primary", "a-nova", "--alias", "a-luna", "--revert-file", rf, *CONF, "--apply")  # noqa: E731
    existing = tmp_path / "old.json"
    existing.write_text("keep")
    code, out = go(st, *link_args(str(existing)))
    assert code == 2 and "already exists" in out[-1] and existing.read_text() == "keep"
    victim = tmp_path / "victim.txt"
    victim.write_text("keep")
    sym = tmp_path / "sym.json"
    os.symlink(victim, sym)
    code, out = go(st, *link_args(str(sym)))
    assert code == 2 and victim.read_text() == "keep"
    assert {x.id: x for x in run(st.accounts())}["a-nova"].tipo == "personale"                     # nothing was linked
    with __import__("pytest").raises(OSError):
        AL.write_new_private_file(str(sym), "x")                                                   # O_NOFOLLOW even without the pre-check
    open_dir = tmp_path / "open"
    open_dir.mkdir()
    os.chmod(open_dir, 0o777)
    code, out = go(st, *link_args(str(open_dir / "r.json")))
    assert code == 2 and "folder" in out[-1] and not (open_dir / "r.json").exists()


def test_the_revert_file_holds_ids_and_account_fields_only_and_is_private(tmp_path):
    st, rf = _applied(tmp_path)
    assert oct(os.stat(rf).st_mode & 0o777) == "0o600"
    d = json.load(open(rf))
    assert set(d) == {"kind", "person", "primary", "alias", "before", "after"}
    assert all(set(v) == {"tipo", "titolari", "active", "owner"} for side in (d["before"], d["after"]) for v in side.values())
    txt = open(rf).read()
    assert "EXAMPLEMART" not in txt and "5826" not in txt
    os.chmod(rf, 0o644)                                                                            # a readable-by-others file is not trusted either
    assert go(st, "link-revert", "--person", "nova", "--revert-file", rf)[0] == 2
