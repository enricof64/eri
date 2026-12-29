# SPDX-License-Identifier: MPL-2.0
"""Mail triage: synthetic messages only (example.com/.org, invented names)."""
import asyncio
import json
import os

import pytest

from assist import jobs, mail_triage as mt


def M(frm, subj="Hello", folder="all", cats=(), thrid="", **hd):
    h = {"from": frm, "subject": subj}
    h.update({k.replace("_", "-"): v for k, v in hd.items()})
    return mt.Msg(headers=h, categories=set(cats), folder=folder, thrid=thrid, uid="1")


REL = mt.Relations(contacts={mt.h("anna@example.org")}, replied_to={mt.h("bob@example.org")},
                   owner_threads={"T9"}, own=("me@example.com",))


def lab(m, rel=REL, fb=None):
    return mt.classify(m, rel, fb)


def test_layer1_bulk_headers_and_promo():
    v = lab(M("Shop <news@shop.example.com>", "Ultime ore: -30% su tutto", list_unsubscribe="<mailto:u@shop.example.com>"))
    assert (v.label, v.layer) == ("promo", 1)
    v = lab(M("Weekly <digest@blog.example.org>", "Issue 41", list_id="<w.blog.example.org>"))
    assert v.label == "newsletter"


def test_layer1_noreply_transactional_vs_notification():
    assert lab(M("Pay <noreply@pay.example.com>", "Your receipt for order 123")).label == "transactional"
    assert lab(M("App <no-reply@app.example.com>", "Someone liked your post")).label == "notification"


def test_gmail_categories():
    assert lab(M("A <a@x.example.com>", "hi", cats=["promotions"])).label == "promo"
    assert lab(M("A <a@x.example.com>", "hi", cats=["social"])).label == "notification"
    assert lab(M("A <a@x.example.com>", "Fattura n. 5", cats=["updates"])).label == "transactional"


def test_spam_signals():
    assert lab(M("x <x@evil.example.net>", folder="spam")).label == "spam"
    assert lab(M("x <x@evil.example.net>", x_spam_flag="YES")).label == "spam"
    assert lab(M("x <x@evil.example.net>", authentication_results="mx; dmarc=fail")).label == "spam"
    assert lab(M('"support@bank.example.com" <rnd@other.example.net>')).reason == "name_domain_mismatch"


def test_auto_submitted_is_notification():
    assert lab(M("Bot <bot@example.com>", auto_submitted="auto-generated")).label == "notification"


def test_layer2_people_beats_bulk_when_replied():
    v = lab(M("Bob <bob@example.org>", "Offerta", list_unsubscribe="<x>"))
    assert (v.label, v.layer) == ("people", 2)
    v = lab(M("Zed <zed@example.org>", "re: plan", thrid="T9"))
    assert v.reason == "thread_has_owner_message"
    assert lab(M("Anna <anna@example.org>", "dinner?")).reason == "known_contact"
    # a contact's own newsletter stays a newsletter
    assert lab(M("Anna <anna@example.org>", "News", list_unsubscribe="<x>")).label == "newsletter"


def test_known_sender_failing_auth_is_not_trusted():
    v = lab(M("Anna <anna@example.org>", authentication_results="dmarc=fail"))
    assert v.label == "spam" and v.confidence < 0.8


def test_unknown_and_own():
    assert lab(M("Carl <carl@example.net>", "Hi there")).label == "unknown"
    assert lab(M("Me <me@example.com>")).reason == "own_message"


def test_feedback_forever_and_precedence(tmp_path):
    fb = mt.Feedback(str(tmp_path / "fb.json"))
    fb.set("domain", "shop.example.com", "people")
    fb.set("sender", "news@shop.example.com", "spam")
    fb.save()
    fb2 = mt.Feedback(str(tmp_path / "fb.json"))
    assert "shop.example.com" not in open(tmp_path / "fb.json").read()   # hashes only
    assert lab(M("S <news@shop.example.com>", list_unsubscribe="<x>"), fb=fb2).label == "spam"
    assert lab(M("S <other@shop.example.com>", list_unsubscribe="<x>"), fb=fb2).label == "people"
    assert oct(os.stat(tmp_path / "fb.json").st_mode & 0o777) == "0o600"


def test_policy_read_only_everywhere():
    assert all(p["mailbox_write"] is False for p in mt.POLICY.values())
    assert mt.allowed("people", "brief") and not mt.allowed("newsletter", "brief")
    assert mt.POLICY["transactional"]["rag"] == "summary" and not mt.allowed("spam", "rag")
    assert [k for k, p in mt.POLICY.items() if p["contact_facts"]] == ["people"]


class FakeImap:
    LIST = [b'(\\HasNoChildren) "/" "INBOX"', b'(\\All \\HasNoChildren) "/" "[Gmail]/Tutti i messaggi"',
            b'(\\Sent \\HasNoChildren) "/" "[Gmail]/Posta inviata"', b'(\\Junk \\HasNoChildren) "/" "[Gmail]/Spam"']

    def __init__(self):
        self.log = []

    def list(self):
        return "OK", self.LIST

    def select(self, mailbox, readonly=False):
        assert readonly is True
        self.log.append(("SELECT", mailbox))
        self.cur = mailbox
        return "OK", [b"1"]

    def uid(self, cmd, *a):
        self.log.append((cmd, a))
        assert cmd in ("SEARCH", "FETCH")
        if cmd == "SEARCH":
            if "X-GM-RAW" in a:
                return "OK", [b"1" if "promotions" in a[-1] else b""]
            return "OK", [b"1 2"]
        spec = a[1]
        if "TO CC" in spec:
            return "OK", [(b"1 (UID 1 X-GM-THRID 77 BODY[HEADER.FIELDS (TO CC)] {10}", b"To: bob@example.org\r\n\r\n")]
        if "TEXT" in spec:
            return "OK", [(b"2 (UID 2 BODY[TEXT] {5}", b"hello")]
        out = []
        for uid, frm in ((1, "Shop <n@shop.example.com>"), (2, "Carl <carl@example.net>")):
            out.append((f"{uid} (UID {uid} X-GM-THRID {uid} X-GM-LABELS () BODY[HEADER.FIELDS (...)] {{9}}".encode(),
                        f"From: {frm}\r\nSubject: Sale -50%\r\n\r\n".encode()))
        return "OK", out

    def store(self, *a):
        raise AssertionError("STORE called")


def test_scan_is_read_only_and_aggregates():
    c = FakeImap()
    rows, folders, sc = mt.run_scan(c, days=60, own=("me@example.com",), contacts=set(), sleep=lambda s: None)
    assert folders["spam"] == "[Gmail]/Spam" and folders["all"] == "[Gmail]/Tutti i messaggi"
    assert {x[0] for x in c.log} <= {"SELECT", "SEARCH", "FETCH"}
    agg = mt.aggregate(rows, 0)
    assert agg["total"] == 4 and "example" not in json.dumps(agg).replace("example.net", "").replace("example.com", "")


def test_readonly_wrapper_refuses_writes():
    ro = mt.ReadOnlyImap(FakeImap())
    for cmd in ("STORE", "COPY", "MOVE", "EXPUNGE", "APPEND"):
        with pytest.raises(mt.ReadOnlyViolation):
            ro.uid(cmd, "1", "+FLAGS", "(\\Seen)")
    with pytest.raises(mt.ReadOnlyViolation):
        ro.select("INBOX", readonly=False)
    with pytest.raises(mt.ReadOnlyViolation):
        ro.uid("FETCH", "1", "(BODY[])")
    with pytest.raises(mt.ReadOnlyViolation):
        ro.uid("FETCH", "1", "(RFC822)")
    with pytest.raises(mt.ReadOnlyViolation):
        ro.append("x")
    ro.uid("FETCH", "1", "(UID BODY.PEEK[TEXT]<0.2400>)")


def test_layer3_local_only_cache_and_cap():
    rows = [(M("A <a@x.example.net>", f"Invoice {i}"), mt.Verdict("unknown", 0, "no_signal", 1)) for i in range(5)]
    for i, (m, _) in enumerate(rows):
        m.uid = str(i)
    calls = []

    async def fake(addr, name, subj, snip):
        calls.append(subj)
        return mt.Verdict("transactional", 0.8, "llm:ok", 3)
    cache = {}
    n = asyncio.run(mt.settle_unknowns(rows, lambda u: {x: "t" for x in u}, cache, cap=10, judge_fn=fake))
    assert n == 1 and all(v.label == "transactional" and v.layer == 3 for _, v in rows)   # one sender+pattern, one call
    rows2 = [(M(f"B <b{i}@y.example.net>", "Word"), mt.Verdict("unknown", 0, "x", 1)) for i in range(5)]
    for i, (m, _) in enumerate(rows2):
        m.uid = str(i)
    n = asyncio.run(mt.settle_unknowns(rows2, lambda u: {}, {}, cap=2, judge_fn=fake))
    assert n == 2


def test_judge_refuses_non_local_model():
    with pytest.raises(PermissionError):
        asyncio.run(mt.judge("a@example.com", "", "s", "t", model="claude-sonnet-4-6"))
    assert mt.parse_verdict('{"label":"promo","confidence":0.99,"reason":"ads"}').confidence == 0.85
    assert mt.parse_verdict("nonsense") is None


def test_review_file_private_and_corrections(tmp_path):
    rows = [(M("Shop <n@shop.example.com>", "Sale"), mt.Verdict("promo", 0.8, "x", 1))]
    p = str(tmp_path / "d" / "review.jsonl")
    mt.write_review(p, rows)
    assert oct(os.stat(p).st_mode & 0o777) == "0o600"
    r = json.loads(open(p).read())
    r["correct"], r["scope"] = "people", "domain"
    open(p, "w").write(json.dumps(r) + "\n")
    fb = mt.Feedback(str(tmp_path / "fb.json"))
    assert mt.apply_corrections(p, fb) == 1
    assert lab(M("X <z@shop.example.com>"), fb=fb).label == "people"


def test_hand_sample_deterministic():
    rows = [(M("a@example.com"), mt.Verdict("unknown", 0, "x", 1)) for _ in range(100)]
    assert [id(x) for x in mt.hand_sample(rows)] == [id(x) for x in mt.hand_sample(rows)]


def test_job_off_by_default(monkeypatch):
    monkeypatch.delenv("MAIL_TRIAGE_MODE", raising=False)
    out = asyncio.run(jobs.run("mail-triage", {}))
    assert out["status"] == "ok" and "off" in out["detail"]
    monkeypatch.setenv("MAIL_TRIAGE_MODE", "live")      # there is no live mode
    assert mt.mode() == "off"


def test_judge_default_is_the_installs_own_background_model(monkeypatch):
    import asyncio
    from assist import llm
    monkeypatch.delenv("MAIL_TRIAGE_MODEL", raising=False)
    monkeypatch.setenv("LLM_MODEL", "my-model")
    monkeypatch.delenv("BATCH_MODEL", raising=False)
    monkeypatch.delenv("FAST_MODEL", raising=False)
    monkeypatch.delenv("LLM_MODEL_FAST", raising=False)
    from assist import config as cfg
    cfg.reset()
    seen = {}

    async def fake_chat(messages, tools, model, *a, **kw):
        seen["model"] = model
        raise RuntimeError("stop")
    monkeypatch.setattr(llm, "chat", fake_chat)
    with pytest.raises(RuntimeError):
        asyncio.run(mt.judge("a@example.com", "", "s", "t"))
    assert seen["model"] == "my-model"
    cfg.reset()


def test_stack_endpoint_names_are_the_last_fallback(monkeypatch):
    from assist import config as cfg
    for k in ("LLM_BASE_URL", "LITELLM_BASE", "LLM_API_KEY", "LITELLM_KEY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("ERI_STACK_LLM_BASE_URL", "http://gw:1/v1/")
    monkeypatch.setenv("ERI_STACK_LLM_KEY", "k1")
    cfg.reset()
    assert (cfg.settings().litellm_base, cfg.settings().litellm_key) == ("http://gw:1/v1", "k1")
    monkeypatch.setenv("LITELLM_BASE", "http://mine/v1")
    cfg.reset()
    assert cfg.settings().litellm_base == "http://mine/v1"
    cfg.reset()


def test_service_notification_with_list_id_is_not_a_newsletter():
    """A CI service mails its own events with a List-Id: that is a notification, not an editorial newsletter."""
    v = lab(M("Octo <noreply@ci.example.org>", "[nova/luna] Run failed: workflow run #12", list_id="<luna.nova.ci.example.org>",
              list_unsubscribe="<https://ci.example.org/u>"))
    assert v.label == "notification"
    v = lab(M("Octo <notifications@ci.example.org>", "[nova/luna] Pipeline passed", list_id="<luna.nova.ci.example.org>"))
    assert v.label == "notification"
    # a real newsletter from a no-reply address with promo words or a news-ish sender stays what it was
    assert lab(M("Weekly <digest@blog.example.org>", "Issue 41", list_id="<w.blog.example.org>")).label == "newsletter"
    assert lab(M("Shop <noreply@shop.example.com>", "-30% sale", list_id="<s.shop.example.com>")).label == "promo"


def test_rules_classifier_service_list_id():
    from assist.mailclient import classify as K
    v = K.RulesClassifier().classify(K.Features(from_addr="noreply@ci.example.org", subject="[nova/luna] workflow run failed", list_id="<x.ci.example.org>"))
    assert v.label == "notification"
    v = K.RulesClassifier().classify(K.Features(from_addr="digest@blog.example.org", subject="Issue 41", list_id="<w.blog.example.org>"))
    assert v.label == "newsletter"
