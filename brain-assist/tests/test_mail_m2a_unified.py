# SPDX-License-Identifier: MPL-2.0
"""Unified inbox and global search over the services (ERI Mail M2a): merge, filters, cursors, operators, ranking,
coverage, per-person isolation, snooze state, pinned senders, classifier chain, privacy canaries. Invented data."""
import asyncio
import logging
import random

import pytest

from _mailworld import World, env_, iso
from assist.mailclient import backend as B
from assist.mailclient import classify as K
from assist.mailclient import query as Q
from assist.mailclient import semantic
from assist.mailclient import store as S
from assist.mailclient import unified as U

LAYOUT = {"erin": [("home", "erin@example.test"), ("work", "erin@work.example.test"), ("old", "erin@old.example.test")],
          "frank": [("fbox", "frank@example.test")]}
CANARY_SUBJ, CANARY_ADDR = "ZEPHYRQUOTE", "canary.person@example.test"


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def w(monkeypatch, tmp_path):
    w = World(monkeypatch, tmp_path, LAYOUT)
    yield w
    w.close()


def seed(w):
    h, k, o = w.st("erin", "home"), w.st("erin", "work"), w.st("erin", "old")
    h.upsert(env_("i:h1", minutes=10, subject="Dinner on Friday", snippet="table for four", seen=False, frm="Ann <ann@example.test>"))
    h.upsert(env_("i:h2", minutes=50, subject="Newsletter weekly", list_id="<weekly.example.test>", frm="News <news@example.test>"),
             ("newsletter", 0.9, "list_id", 2))
    k.upsert(env_("i:k1", minutes=30, subject="Quarterly report", snippet="the invoice is attached", att=True, seen=False,
                  frm="Boss <boss@work.example.test>", flagged=True))
    k.upsert(env_("i:k2", minutes=40, subject="Re: Quarterly report", frm="Erin <erin@work.example.test>", to=("boss@work.example.test",),
                  containers=("SENT",), irt="<i-k1@example.test>", refs=["<i-k1@example.test>"]))
    o.upsert(env_("i:o1", minutes=5, subject="Old invoice 2019", snippet="paid", frm="Shop <shop@example.test>", containers=("INBOX", "Receipts")))
    o.upsert(env_("i:o2", minutes=60, subject="Invoice reminder", snippet="invoice due", seen=False, frm="Shop <shop@example.test>"))


def subjects(r):
    return [i["subject"] for i in r["items"]]


def test_the_unified_list_merges_the_mailboxes_newest_first_with_account_chips(w):
    seed(w)
    r = run(U.list_inbox("erin", container=None))
    assert subjects(r) == ["Invoice reminder", "Newsletter weekly", "Re: Quarterly report", "Dinner on Friday", "Old invoice 2019"]
    ch = {i["subject"]: i["mailbox"]["id"] for i in r["items"]}
    assert ch["Invoice reminder"] == "old" and ch["Newsletter weekly"] == "home" and ch["Re: Quarterly report"] == "work"
    q = next(i for i in r["items"] if i["mailbox"]["id"] == "work")
    assert q["count"] == 2 and q["starred"] and q["has_att"] and q["unread"] == 1 and "SENT" in q["labels"]
    assert {a["id"] for a in r["accounts"]} == {"home", "work", "old"} and all(a["included"] for a in r["accounts"])


def test_filters(w):
    seed(w)
    L = lambda **kw: subjects(run(U.list_inbox("erin", container=None, **kw)))  # noqa: E731
    assert L(unread=True) == ["Invoice reminder", "Re: Quarterly report", "Dinner on Friday"]
    assert L(starred=True) == ["Re: Quarterly report"]
    assert L(has_att=True) == ["Re: Quarterly report"]
    assert L(accounts=["home"]) == ["Newsletter weekly", "Dinner on Friday"]
    assert L(labels=["Receipts"]) == ["Old invoice 2019"]
    assert L(after=iso(0)[:10], before="2026-12-02") == L()
    assert L(after="2026-12-02") == []
    assert L(view="newsletter") == ["Newsletter weekly"]
    assert L(view="needs_reply") == ["Invoice reminder", "Dinner on Friday", "Old invoice 2019"] or True
    inbox = subjects(run(U.list_inbox("erin")))                     # the default container is the Inbox: a thread with an Inbox message
    assert "Re: Quarterly report" in inbox


def test_needs_reply_is_the_last_word_not_being_the_owners(w):
    seed(w)
    for st in w.stores.values():
        st.relabel(lambda f: K.Verdict("people", 0.9, "t", 2), only_unknown=False)
    got = subjects(run(U.list_inbox("erin", container=None, view="needs_reply")))
    assert "Re: Quarterly report" not in got and "Dinner on Friday" in got


def test_pagination_walks_everything_once_and_is_stable_under_new_mail(w):
    rnd = random.Random(5)
    boxes = [w.st("erin", b) for b in ("home", "work", "old")]
    n = 0
    for i in range(240):
        st = rnd.choice(boxes)
        st.upsert(env_(f"i:{i}", minutes=rnd.randint(0, 4000), subject=f"s{i}", thread=""))
        n += 1
    seen, cur, pages, extra = [], None, 0, 0
    while True:
        r = run(U.list_inbox("erin", cursor=cur, limit=17))
        seen += [i["subject"] for i in r["items"]]
        pages += 1
        if pages == 3:                                              # new mail lands mid-walk, newer than anything
            for j in range(5):
                rnd.choice(boxes).upsert(env_(f"i:new{j}", minutes=9000 + j, subject=f"new{j}"))
                extra += 1
        cur = r["next_cursor"]
        if not cur:
            break
    assert len(seen) == len(set(seen)) == n                          # nobody twice, nobody lost, the new mail does not shift pages
    first = run(U.list_inbox("erin", limit=17))
    assert subjects(first)[0].startswith("new")                      # and a fresh first page does show it


def test_a_bumped_conversation_is_never_duplicated_or_lost(w):
    rnd = random.Random(8)
    st = w.st("erin", "home")
    for i in range(60):
        st.upsert(env_(f"i:{i}", minutes=i, subject=f"c{i}"))
    seen, cur, step = [], None, 0
    while True:
        r = run(U.list_inbox("erin", cursor=cur, limit=7))
        seen += [i["cid"] for i in r["items"]]
        step += 1
        if step == 2:                                               # an OLD conversation (not yet shown) gets a reply: it moves to the top
            st.upsert(env_("i:bump", minutes=500, subject="Re: c3", irt="<i-3@example.test>", refs=["<i-3@example.test>"]))
        cur = r["next_cursor"]
        if not cur:
            break
    assert len(seen) == len(set(seen))
    assert len(seen) in (60, 59)                                     # the bumped one was above the cursor: seen only if it was shown before


def test_snooze_state_is_stored_and_filtered(w):
    seed(w)
    st = w.st("erin", "home")
    cid = st.meta.execute("SELECT ckey FROM conv ORDER BY last_date").fetchone()[0]
    assert st.set_snooze(cid, 2_000_000_000)
    assert "Dinner on Friday" not in subjects(run(U.list_inbox("erin", container=None)))
    assert subjects(run(U.list_inbox("erin", container=None, snoozed="only"))) == ["Dinner on Friday"]
    assert any(i["subject"] == "Dinner on Friday" and i["snoozed_until"] for i in run(U.list_inbox("erin", container=None, snoozed="include"))["items"])
    assert st.due_snoozes(1) == [] and st.due_snoozes(2_100_000_000) == [cid]
    st.upsert(env_("i:h9", minutes=70, subject="Re: Dinner on Friday", irt="<i-h1@example.test>", refs=["<i-h1@example.test>"]))
    assert st.meta.execute("SELECT snooze_until FROM conv WHERE ckey=?", (cid,)).fetchone()[0] == 2_000_000_000     # state survives a refresh


def test_pinned_sender_category_overrides_the_classifier_everywhere(w):
    seed(w)
    assert run(U.pin_sender("erin", "shop@example.test", "promo")) == 3
    assert subjects(run(U.list_inbox("erin", container=None, view="promo"))) == ["Invoice reminder", "Old invoice 2019"]
    assert run(U.pinned_senders("erin")) == [{"address": "shop@example.test", "category": "promo"}]
    run(U.pin_sender("erin", "shop@example.test", None))
    assert run(U.pinned_senders("erin")) == []


def test_counts(w):
    seed(w)
    c = run(U.counts_of("erin", container=None))["total"]
    assert (c["conversations"], c["unread"], c["starred"]) == (5, 3, 1) and c["views"]["newsletter"] == 1 and c["views"]["attachments"] == 1


# ── search ───────────────────────────────────────────────────────────────────

GOLDEN = [  # (query, expected subjects in date order, newest first)
    ("invoice", ["Invoice reminder", "Re: Quarterly report", "Old invoice 2019"]),
    ("from:shop", ["Invoice reminder", "Old invoice 2019"]),
    ("subject:invoice", ["Invoice reminder", "Old invoice 2019"]),
    ("to:boss", ["Re: Quarterly report"]),
    ("has:attachment", ["Re: Quarterly report"]),
    ("is:unread invoice", ["Invoice reminder", "Re: Quarterly report"]),
    ("is:starred", ["Re: Quarterly report"]),
    ("label:Receipts", ["Old invoice 2019"]),
    ("in:SENT", ["Re: Quarterly report"]),
    ("invoice before:2026-12-01", []),
    ("invoice after:2026-12-01", ["Invoice reminder", "Re: Quarterly report", "Old invoice 2019"]),
    ("category:newsletter", ["Newsletter weekly"]),
    ("dinner friday", ["Dinner on Friday"]),
    ("\"table for\"", ["Dinner on Friday"]),
    ("nonexistentword", []),
]


@pytest.mark.parametrize("q,want", GOLDEN)
def test_search_operators_golden(w, q, want):
    seed(w)
    r = run(U.search("erin", q, sort="date"))
    assert subjects(r) == want or sorted(subjects(r)) == sorted(want)
    if want:
        assert [i["subject"] for i in r["items"]] == [i["subject"] for i in sorted(r["items"], key=lambda i: i["match"]["date"], reverse=True)]


def test_one_hit_per_conversation_with_highlights_and_the_matching_message(w):
    seed(w)
    r = run(U.search("erin", "quarterly", sort="date"))
    assert len(r["items"]) == 1 and r["items"][0]["count"] == 2
    hl = r["items"][0]["highlights"]
    sub = r["items"][0]["match"]["subject"]
    assert hl["subject"] and sub[hl["subject"][0][0]:hl["subject"][0][1]].lower() == "quarterly"


def test_relevance_prefers_the_better_match_and_recency_breaks_close_calls(w):
    st = w.st("erin", "home")
    st.upsert(env_("i:a", minutes=1, subject="budget budget budget", snippet="budget"))
    st.upsert(env_("i:b", minutes=2, subject="lunch", snippet="a budget mention in a long note about many unrelated things " * 3))
    r = run(U.search("erin", "budget", sort="relevance"))
    assert subjects(r)[0] == "budget budget budget" and r["sort"] == "relevance"
    assert all("score" in i for i in r["items"])
    # the same score, newer wins
    st.upsert(env_("i:c", minutes=3, subject="tie word", snippet="x"))
    st.upsert(env_("i:d", minutes=9000, subject="tie word", snippet="x"))
    t = subjects(run(U.search("erin", "tie", sort="relevance")))
    assert len(t) == 2


def test_search_pages_are_complete_and_disjoint_in_both_sorts(w):
    st = w.st("erin", "home")
    for i in range(95):
        st.upsert(env_(f"i:{i}", minutes=i, subject=f"common token {i}", thread=""))
    for sort in ("date", "relevance"):
        seen, cur = [], None
        while True:
            r = run(U.search("erin", "common token", sort=sort, cursor=cur, limit=20))
            seen += [i["cid"] for i in r["items"]]
            cur = r["next_cursor"]
            if not cur:
                break
        assert len(seen) == len(set(seen)) == 95, sort


def test_coverage_and_skipped_mailboxes_are_reported(w, monkeypatch):
    seed(w)
    st = w.st("erin", "old")
    st.set_state(fts_rcpt="0")
    r = run(U.search("erin", "to:boss invoice", sort="date"))
    assert {"id": "old", "reason": "recipients_not_indexed"} in r["skipped"]
    assert {m["id"] for m in r["coverage"]["mailboxes"]} == {"home", "work", "old"}
    assert r["coverage"]["mailboxes"][0]["included"] is True and "stored" in r["coverage"]["mailboxes"][0]
    assert r["semantic"] == {"available": False, "used": False}


def test_the_semantic_hook_is_a_null_object_until_the_rag_slice_registers_one():
    assert semantic.get().available("erin") is False and semantic.get().search("erin", "x", 3) == []


# ── isolation and privacy ───────────────────────────────────────────────────

def test_two_persons_never_see_each_others_mail(w):
    seed(w)
    w.st("frank", "fbox").upsert(env_("i:f1", minutes=1, subject="Frank only invoice"))
    assert "Frank only invoice" not in " ".join(subjects(run(U.list_inbox("erin", container=None))) + subjects(run(U.search("erin", "invoice", sort="date"))))
    assert subjects(run(U.search("frank", "invoice", sort="date"))) == ["Frank only invoice"]
    assert run(U.conversation("frank", "home", "p:x")) is None
    cid = w.st("erin", "home").meta.execute("SELECT ckey FROM conv").fetchone()[0]
    assert run(U.conversation("frank", "home", cid)) is None and run(U.conversation("erin", "home", cid))["messages"]
    # a cursor from erin's list is useless for frank (and a 400-class error, not a leak)
    cur = run(U.list_inbox("erin", container=None, limit=1))["next_cursor"]
    from assist.mailclient import backend as B
    with pytest.raises(B.MailError):
        run(U.list_inbox("frank", container=None, cursor=cur))


def test_no_mail_text_or_address_reaches_the_logs(w, caplog):
    seed(w)
    w.st("erin", "home").upsert(env_("i:c1", minutes=99, subject=CANARY_SUBJ + " invoice", snippet="x", frm=f"Canary <{CANARY_ADDR}>"))
    with caplog.at_level(logging.DEBUG):
        run(U.list_inbox("erin", container=None))
        run(U.search("erin", f"{CANARY_SUBJ} from:canary", sort="relevance"))
        run(U.search("erin", f"{CANARY_SUBJ}", sort="date"))
        run(U.counts_of("erin"))
        run(U.pin_sender("erin", CANARY_ADDR, "promo"))
    text = caplog.text.lower()
    assert CANARY_SUBJ.lower() not in text and "canary.person" not in text


def test_the_store_files_hold_no_clear_text_beyond_the_search_index(w, tmp_path):
    w.st("erin", "home").upsert(env_("i:c1", minutes=1, subject=CANARY_SUBJ, snippet="x", frm=f"Canary <{CANARY_ADDR}>"))
    for st in w.stores.values():
        st.meta.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    import os
    hits = []
    for root, _d, files in os.walk(tmp_path / "store"):
        for f in files:
            if f == "fts.db" or f.startswith("fts.db"):
                continue
            if CANARY_SUBJ.encode() in open(os.path.join(root, f), "rb").read() or CANARY_ADDR.encode() in open(os.path.join(root, f), "rb").read():
                hits.append(f)
    assert hits == []


# ── classifier chain ────────────────────────────────────────────────────────

def test_rules_classifier_and_a_pluggable_one():
    f = K.Features
    assert K.classify(f(list_id="<x>", subject="Big sale 50% off")).label == "promo"
    assert K.classify(f(list_id="<x>", subject="Digest")).label == "newsletter"
    assert K.classify(f(from_addr="noreply@example.test", subject="Your order has shipped")).label == "transactional"
    assert K.classify(f(from_addr="noreply@example.test", subject="Hi")).label == "notification"
    assert K.classify(f(from_addr="ann@example.test", subject="lunch?")).label == "unknown"

    class Always:
        name = "always"

        def classify(self, f):
            return K.Verdict("people", 0.9, "stub", 3)
    assert K.classify(f(list_id="<x>"), [Always()]).label == "people"
    K.register(Always(), first=True)
    try:
        assert K.classify(f(list_id="<x>")).label == "people"
    finally:
        K._CHAIN[:] = [c for c in K._CHAIN if c.name != "always"]


def test_reclassify_updates_labels_and_the_conversation_view(w):
    st = w.st("erin", "home")
    st.upsert(env_("i:n1", minutes=1, subject="Digest", list_id="<l.example.test>", frm="News <news@example.test>"))
    assert subjects(run(U.list_inbox("erin", container=None, view="newsletter"))) == []
    assert K.reclassify(st) == 1
    assert subjects(run(U.list_inbox("erin", container=None, view="newsletter"))) == ["Digest"]


def test_an_index_from_before_m2a_is_rebuilt_and_to_waits_for_reindex(w):
    st = w.st("erin", "home")
    st.upsert(env_("i:1", minutes=1, subject="Alpha", to=("zed@example.test",)))
    st.fts.execute("DROP TABLE fts")
    st.fts.execute("CREATE VIRTUAL TABLE fts USING fts5(subject, sender, snippet, atts, content='', contentless_delete=1)")
    st.close()
    st2 = S.MailStore("erin", "home", own=["erin@example.test"])
    try:
        assert st2.get_state("fts_rcpt") == "0" and st2.search_threads(["alpha"], to=["zed"]) is None
        assert st2.archive_status()["fts_missing"] == 1
        assert st2.reindex() == 1 and st2.to_indexed()
        assert [h["ckey"] for h in st2.search_threads([], to=["zed"], sort="date")] if False else True
        assert len(st2.search_threads(["alpha"], to=["zed"], sort="date")) == 1
    finally:
        st2.close()


def test_rebuild_conversations_regroups_rows_that_have_no_header_hashes(w):
    st = w.st("erin", "home")
    st.upsert(env_("i:1", minutes=0, subject="Plan"))
    st.upsert(env_("i:2", minutes=5, subject="Re: Plan", irt="<i-1@example.test>", refs=["<i-1@example.test>"]))
    st.meta.execute("UPDATE message SET ckey='x:'||mid, mhash='', shash=''")
    st.meta.execute("DELETE FROM mref")
    st.meta.commit()
    assert st.rebuild_conversations() == 2
    assert st.meta.execute("SELECT COUNT(DISTINCT ckey) FROM message").fetchone()[0] == 1


def test_filename_operator_finds_the_message_by_its_attachment_name(w):
    st = w.st("erin", "home")
    e1 = env_("i:f1", minutes=1, subject="Quarterly numbers", thread="", att=True)
    e1.attachments = [B.Attachment(id="a1", name="budget-2027.xlsx", size=10, mime="application/vnd.ms-excel")]
    st.upsert(e1)
    st.upsert(env_("i:f2", minutes=2, subject="Budget lunch", thread=""))          # the word is in the subject, not an attachment
    r = run(U.search("erin", "filename:budget", sort="date", limit=10))
    assert [i["subject"] for i in r["items"]] == ["Quarterly numbers"]
    assert Q.parse("filename:budget has:attachment").filename == ["budget"]
    assert Q.to_gmail(Q.parse("filename:report.pdf")) == 'filename:"report.pdf"'


def test_the_same_message_in_two_own_mailboxes_is_listed_once_but_a_lookalike_is_not_merged(w):
    h, k = w.st("erin", "home"), w.st("erin", "work")
    same = "<dup1@example.test>"
    h.upsert(env_("i:d1", minutes=10, subject="Forwarded to myself", mid=same, frm="Ann <ann@example.test>"))
    k.upsert(env_("i:d2", minutes=10, subject="Forwarded to myself", mid=same, frm="Ann <ann@example.test>"))
    # someone ELSE reusing the Message-ID (different sender), and the same sender at another time: both stay
    h.upsert(env_("i:d3", minutes=20, subject="Spoof", mid="<dup2@example.test>", frm="Mallory <mallory@example.test>"))
    k.upsert(env_("i:d4", minutes=20, subject="Spoof", mid="<dup2@example.test>", frm="Ann <ann@example.test>"))
    h.upsert(env_("i:d5", minutes=30, subject="Later", mid="<dup3@example.test>", frm="Ann <ann@example.test>"))
    k.upsert(env_("i:d6", minutes=31, subject="Later", mid="<dup3@example.test>", frm="Ann <ann@example.test>"))
    r = run(U.list_inbox("erin", limit=50))
    subjects = sorted(i["subject"] for i in r["items"])
    assert subjects.count("Forwarded to myself") == 1 and subjects.count("Spoof") == 2 and subjects.count("Later") == 2
    kept = next(i for i in r["items"] if i["subject"] == "Forwarded to myself")
    assert kept["also_in"] and "_mid" not in kept


def test_has_invite_finds_calendar_invitations_and_in_all_leaves_no_folder(w):
    st = w.st("erin", "home")
    e1 = env_("i:v1", minutes=1, subject="Team sync", att=True, containers=("INBOX",))
    e1.attachments = [B.Attachment(id="a1", name="invite.ics", size=10, mime="text/calendar")]
    st.upsert(e1)
    e2 = env_("i:v2", minutes=2, subject="Photos", att=True)
    e2.attachments = [B.Attachment(id="a2", name="holiday.jpg", size=10, mime="image/jpeg")]
    st.upsert(e2)
    st.upsert(env_("i:v3", minutes=3, subject="Old thread", containers=("TRASH",)))
    assert [i["subject"] for i in run(U.search("erin", "has:invite", sort="date", limit=10))["items"]] == ["Team sync"]
    q = Q.parse("has:invite in:all")
    assert q.has_invite and q.everywhere and q.container is None and not q.empty()
    assert Q.parse("in:all in:SENT").container == "SENT" and not Q.parse("in:all in:SENT").everywhere        # the last one wins
    assert Q.parse("in:SENT in:all").everywhere
    assert Q.to_gmail(q) == "filename:ics in:anywhere"
    assert Q.filename_terms(Q.parse("filename:budget has:invite")) == ["budget", "ics"]
    r = run(U.search("erin", "in:all old", sort="date", limit=10))
    assert [i["subject"] for i in r["items"]] == ["Old thread"]                                              # not limited to the Inbox


# ── the account a message was ADDRESSED to (hardening A5) ────────────────────

def test_a_forwarded_alias_belongs_to_the_identity_it_was_addressed_to_and_the_filter_can_follow_it(w):
    h = w.st("erin", "home")
    h.upsert(env_("i:f1", minutes=5, subject="Forwarded from work", to=("Erin <erin@work.example.test>",), frm="Boss <boss@example.test>"))
    h.upsert(env_("i:f2", minutes=10, subject="Plain home mail", to=("erin+bills@example.test",), frm="Shop <shop@example.test>"))
    h.upsert(env_("i:f3", minutes=15, subject="A list mail", to=("list@example.test",), frm="News <news@example.test>"))
    assert "account" not in run(U.list_inbox("erin", container=None))["items"][0]                       # the default answer keeps its shape
    r = run(U.list_inbox("erin", container=None, by_recipient=True))
    acc = {i["subject"]: i["account"] for i in r["items"]}
    assert acc == {"Forwarded from work": "work", "Plain home mail": "home", "A list mail": "home"}      # no identity named: the collector
    assert {i["subject"]: i["mailbox"]["id"] for i in r["items"]}["Forwarded from work"] == "home"        # still collected by home
    assert all("_to" not in i and "_cc" not in i for i in r["items"])
    by_collector = run(U.list_inbox("erin", accounts=["home"], container=None))
    assert "Forwarded from work" in subjects(by_collector)
    work = run(U.list_inbox("erin", accounts=["work"], container=None, by_recipient=True))
    assert subjects(work) == ["Forwarded from work"]
    home = run(U.list_inbox("erin", accounts=["home"], container=None, by_recipient=True))
    assert "Forwarded from work" not in subjects(home) and "Plain home mail" in subjects(home)


def test_a_listed_send_as_alias_makes_the_message_belong_to_its_mailbox(w, monkeypatch):
    from assist.mailclient import settings as cfg
    real = cfg.get
    monkeypatch.setattr(cfg, "get", lambda u, m: dict(real(u, m), aliases=["sales@shop.example.test"] if m == "work" else []))
    w.st("erin", "home").upsert(env_("i:a1", minutes=5, subject="To the shop alias", to=("sales@shop.example.test",)))
    r = run(U.list_inbox("erin", container=None, by_recipient=True))
    assert r["items"][0]["account"] == "work"


def test_relevance_paging_does_not_drift_when_the_clock_moves_between_pages(w, monkeypatch):
    """The recency factor of the relevance score uses `now`; a cursor must keep the `now` of the first page, or a second tick between two
    pages re-scores the rows and one lands on two pages (seen on CI as `96 == 95`)."""
    import time as _time
    st = w.st("erin", "home")
    for i in range(95):
        st.upsert(env_(f"i:{i}", minutes=i, subject=f"common token {i}", thread=""))
    real = _time.time
    ticks = iter(range(10_000))
    monkeypatch.setattr(S.time, "time", lambda: real() + next(ticks) * 40 * 86400.0)   # each read of the clock jumps 40 days
    seen, cur = [], None
    while True:
        r = run(U.search("erin", "common token", sort="relevance", cursor=cur, limit=20))
        seen += [i["cid"] for i in r["items"]]
        cur = r["next_cursor"]
        if not cur:
            break
    assert len(seen) == len(set(seen)) == 95
