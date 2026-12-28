# SPDX-License-Identifier: MPL-2.0
"""Conversation grouping (ERI Mail M2a): the rules of threads.py, tricky threads, and arrival-order independence."""
import itertools
import random

import pytest

from _mailworld import World, env_
from assist.mailclient import threads as T


def groups(st):
    out = {}
    for r in st.meta.execute("SELECT mid, ckey FROM message"):
        out.setdefault(r["ckey"], set()).add(r["mid"])
    return {frozenset(v) for v in out.values()}


@pytest.fixture
def w(monkeypatch, tmp_path):
    w = World(monkeypatch, tmp_path, {"erin": [("box1", "owner@example.test")]})
    yield w
    w.close()


def test_subject_normalisation():
    assert T.norm_subject("Re: RE: Fwd: [list] Quarterly  report") == "quarterly report"
    assert T.norm_subject("AW: Angebot") == "angebot" and T.norm_subject("Re[2]: x") == "x"
    assert T.is_reply_subject("Re: x") and not T.is_reply_subject("Invoice")
    assert T.message_ids("<A@x> junk <b@x>", "<a@x>") == ["<a@x>", "<b@x>"]


def test_a_reply_chain_is_one_conversation_in_any_arrival_order(w):
    st = w.st("erin", "box1")
    msgs = [env_("i:1", minutes=0, subject="Plan"), env_("i:2", minutes=5, subject="Re: Plan", irt="<i-1@example.test>", refs=["<i-1@example.test>"]),
            env_("i:3", minutes=9, subject="Re: Plan", irt="<i-2@example.test>", refs=["<i-1@example.test>", "<i-2@example.test>"])]
    for order in itertools.permutations(msgs):
        st2 = type(st)("erin", "perm" + "".join(m.id[-1] for m in order), own=["owner@example.test"])
        for m in order:
            st2.upsert(m)
        assert groups(st2) == {frozenset({"i:1", "i:2", "i:3"})}, [m.id for m in order]
        n = st2.meta.execute("SELECT COUNT(*), MAX(n) FROM conv").fetchone()
        assert tuple(n) == (1, 3)
        st2.close()


def test_two_chains_joined_by_a_late_message_are_merged(w):
    st = w.st("erin", "box1")
    st.upsert(env_("i:a1", minutes=0, subject="Alpha"))
    st.upsert(env_("i:b1", minutes=1, subject="Beta"))
    assert len(groups(st)) == 2
    st.upsert(env_("i:j", minutes=2, subject="Re: both", irt="<i-a1@example.test>", refs=["<i-a1@example.test>", "<i-b1@example.test>"]))
    assert groups(st) == {frozenset({"i:a1", "i:b1", "i:j"})}
    assert st.meta.execute("SELECT COUNT(*) FROM conv").fetchone()[0] == 1
    assert st.meta.execute("SELECT COUNT(*) FROM conv_ctr").fetchone()[0] == 1


def test_a_gmail_thread_id_is_trusted_and_never_regrouped_by_headers(w):
    st = w.st("erin", "box1")
    st.upsert(env_("g:1", thread="T1", subject="One"))
    st.upsert(env_("g:2", thread="T2", subject="Two", irt="<g-1@example.test>", refs=["<g-1@example.test>"]))
    assert groups(st) == {frozenset({"g:1"}), frozenset({"g:2"})}


def test_the_subject_fallback_needs_a_reply_prefix_a_shared_correspondent_and_a_window(w):
    st = w.st("erin", "box1")
    st.upsert(env_("i:1", minutes=0, subject="Invoice 42", frm="Ann <ann@example.test>", mid=""))
    # a bare «Invoice 42» from a stranger never joins
    st.upsert(env_("i:2", minutes=10, subject="Invoice 42", frm="Bob <bob@example.test>", mid=""))
    # a reply from a stranger (no shared correspondent) does not join either
    st.upsert(env_("i:3", minutes=20, subject="Re: Invoice 42", frm="Carl <carl@example.test>", to=("dora@example.test",), mid=""))
    assert len(groups(st)) == 3
    # a reply from the first correspondent, inside the window: joins the FIRST message's conversation
    st.upsert(env_("i:4", minutes=30, subject="Re: Invoice 42", frm="Ann <ann@example.test>", mid=""))
    assert frozenset({"i:1", "i:4"}) in groups(st)
    # the same reply 40 days later is a new conversation
    st.upsert(env_("i:5", minutes=40 * 1440, subject="Re: Invoice 42", frm="Ann <ann@example.test>", mid=""))
    assert frozenset({"i:5"}) in groups(st)


def test_the_owner_reply_in_sent_joins_the_conversation_it_answers(w):
    st = w.st("erin", "box1")
    st.upsert(env_("i:1", minutes=0, subject="Question", frm="Ann <ann@example.test>"))
    st.upsert(env_("i:2", minutes=3, subject="Re: Question", frm="Owner <owner@example.test>", to=("ann@example.test",), containers=("SENT",),
                   irt="<i-1@example.test>", refs=["<i-1@example.test>"]))
    assert groups(st) == {frozenset({"i:1", "i:2"})}
    row = st.meta.execute("SELECT own_last, n FROM conv").fetchone()
    assert (row["own_last"], row["n"]) == (1, 2)               # the last word is the owner's: not «needs reply»


def test_property_random_forests_group_the_same_whatever_the_arrival_order(monkeypatch, tmp_path):
    rnd = random.Random(11)
    w = World(monkeypatch, tmp_path, {"erin": [("p0", "owner@example.test")]})
    try:
        for trial in range(25):
            n = rnd.randint(4, 14)
            msgs, parents = [], {}
            for i in range(n):
                par = rnd.randrange(i) if i and rnd.random() < 0.8 else None
                chain, p = [], par
                while p is not None:
                    chain.insert(0, f"<i-{p}@example.test>")
                    p = parents.get(p)
                parents[i] = par
                msgs.append(env_(f"i:{i}", minutes=i, subject=f"s{rnd.randrange(3)}", irt=(f"<i-{par}@example.test>" if par is not None else ""),
                                 refs=chain if rnd.random() < 0.7 else ([chain[-1]] if chain else [])))
            want = None
            for k in range(3):
                order = msgs[:]
                rnd.shuffle(order)
                st = type(w.st("erin", "p0"))("erin", f"t{trial}-{k}", own=["owner@example.test"])
                for m in order:
                    st.upsert(m)
                g = groups(st)
                assert sum(len(x) for x in g) == n
                want = want or g
                assert g == want, (trial, k)
                st.close()
            # and the reference: connected components of the parent forest
            comp = {}
            for i in range(n):
                r = i
                while parents[r] is not None:
                    r = parents[r]
                comp.setdefault(r, set()).add(f"i:{i}")
            assert want == {frozenset(v) for v in comp.values()}, trial
    finally:
        w.close()


def test_bcc_only_on_messages_the_person_sent():
    from assist.mailclient import backend as B, service as V
    box = type("Bx", (), {"address": "me@example.test", "acc": type("A", (), {"twin": None})(), "id": "work", "user": "u1"})()
    mine = B.Envelope(id="a", from_addr="me@example.test", to=["nova@example.test"], bcc=["Luna <luna@example.test>"])
    theirs = B.Envelope(id="b", from_addr="nova@example.test", to=["me@example.test"], bcc=["luna@example.test"])
    assert V.env_json(mine, box, verdict=("x", 0.0, "", 0)).get("bcc") == ["Luna <luna@example.test>"]
    assert "bcc" not in V.env_json(theirs, box, verdict=("x", 0.0, "", 0))
    assert "bcc" not in V.env_json(B.Envelope(id="c", from_addr="me@example.test"), box, verdict=("x", 0.0, "", 0))
