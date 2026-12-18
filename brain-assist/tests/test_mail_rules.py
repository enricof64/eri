# SPDX-License-Identifier: MPL-2.0
"""ERI Mail rules (SPEC §941.5B) and their provider compilers (slice 5): validation, deterministic evaluation, order and `stop`,
preview-before-enable, import/export, Sieve and Gmail-filter golden files, `CannotExpress`, and a Sieve round trip that leaves a
hand-written script untouched. Invented mail only."""
import base64
import os
import secrets
import time

import pytest

from assist.mailclient import rules as R, rules_compile as RC, store as S
from assist.mailclient import backend as B

GOLD = os.path.join(os.path.dirname(os.path.abspath(__file__)), "golden", "mail_rules")


def rule(**kw):
    d = {"name": "Newsletters", "when": {"all": [{"field": "sender_domain", "op": "is", "value": "news.example.test"},
                                                  {"field": "subject", "op": "contains", "value": "weekly"}]},
         "then": [{"action": "label", "target": "Newsletters"}, {"action": "archive"}, {"action": "mark_read"}], "stop": True}
    d.update(kw)
    return R.validate(d, rid="r1")


def item(frm="news@news.example.test", subject="Your weekly digest", **kw):
    d = {"id": "g:1", "from": {"name": "News", "addr": frm}, "to": ["owner@example.test"], "cc": [], "subject": subject, "snippet": "",
         "size": 1000, "attachments": [], "triage": {"label": "newsletter"}, "containers": ["INBOX"], "flags": [], "list_id": "<w.news.example.test>",
         "date": "2026-12-01T10:00:00+00:00"}
    d.update(kw)
    return d


# ── validation ───────────────────────────────────────────────────────────────

def test_a_new_rule_is_created_disabled():
    assert rule()["enabled"] is False
    assert R.validate({**rule(), "enabled": True}, rid="x")["enabled"] is False


@pytest.mark.parametrize("act", ["trash", "delete", "spam", "forward", "reply", "auto_reply", "notify", "route_to_agent"])
def test_destructive_and_sending_actions_are_refused(act):
    with pytest.raises(R.RuleError) as e:
        rule(then=[{"action": act, "target": "x"}])
    assert e.value.code == "mail.rule_action_refused"


def test_no_condition_reads_the_body_and_none_is_a_model():
    for f in ("body", "text", "llm", "sentiment"):
        with pytest.raises(R.RuleError) as e:
            rule(when={"field": f, "op": "contains", "value": "x"})
        assert e.value.code == "mail.rule_bad_condition"
    with pytest.raises(R.RuleError):
        rule(when={"field": "subject", "op": "regex", "value": "(a+)+$"})              # there is no regular expression


def test_limits_on_depth_and_leaves():
    deep = {"field": "subject", "op": "is", "value": "x"}
    for _ in range(6):
        deep = {"all": [deep]}
    with pytest.raises(R.RuleError):
        rule(when=deep)
    with pytest.raises(R.RuleError):
        rule(when={"any": [{"field": "subject", "op": "is", "value": str(i)} for i in range(21)]})
    with pytest.raises(R.RuleError):
        rule(then=[{"action": "snooze", "target": "400"}])


# ── evaluation ───────────────────────────────────────────────────────────────

def test_evaluation_is_deterministic_and_text_matches_are_plain():
    r = rule()
    assert R.matches(r["when"], item()) and not R.matches(r["when"], item(frm="x@other.example.test"))
    assert R.matches(rule(when={"field": "subject", "op": "glob", "value": "your * digest"})["when"], item())
    assert R.matches(rule(when={"field": "subject", "op": "glob", "value": "your ?eekly *"})["when"], item())
    assert not R.matches(rule(when={"field": "subject", "op": "glob", "value": "weekly"})["when"], item())
    assert R.matches(rule(when={"field": "triage", "op": "is", "value": "newsletter"})["when"], item())
    assert R.matches(rule(when={"field": "size", "op": "gt", "value": 500})["when"], item())
    assert R.matches(rule(when={"field": "sender", "op": "is", "value": "x@y.test", "not": True})["when"], item())


def test_glob_cannot_be_made_slow():
    pat = "*a" * 40 + "b"
    t0 = time.time()
    assert not R._glob(pat, "a" * 5000)
    assert time.time() - t0 < 2


def test_order_first_move_wins_labels_accumulate_and_stop_ends():
    a = dict(rule(when={"field": "sender_domain", "op": "is", "value": "news.example.test"}, then=[{"action": "move", "target": "A"}, {"action": "label", "target": "x"}], stop=False), enabled=True)
    b = dict(rule(when={"field": "triage", "op": "is", "value": "newsletter"}, then=[{"action": "move", "target": "B"}, {"action": "label", "target": "y"}], stop=False), enabled=True, id="r2")
    c = dict(rule(when={"field": "size", "op": "gt", "value": 1}, then=[{"action": "star"}], stop=False), enabled=True, id="r3")
    acts = [(rid, x["action"], x.get("target")) for rid, x in R.plan([a, b, c], item())]
    assert acts == [("r1", "move", "A"), ("r1", "label", "x"), ("r2", "label", "y"), ("r3", "star", None)]
    a["stop"] = True
    assert [x[0] for x in R.plan([a, b, c], item())] == ["r1", "r1"]
    assert R.plan([dict(a, enabled=False)], item()) == []


# ── the store of rules, preview before enable, import/export ──────────────────

@pytest.fixture
def st(tmp_path, monkeypatch):
    p = tmp_path / "key"
    p.write_text(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode() + "\n")
    os.chmod(p, 0o600)
    monkeypatch.setenv("MAIL_STORE_ALLOW_ROOTFS", "1")
    monkeypatch.setenv("MAIL_STORE_MIN_FREE_GB", "0")
    monkeypatch.setenv("MAIL_STORE_KEY_FILE", str(p))
    monkeypatch.setenv("MAIL_STORE_DIR", str(tmp_path / "s"))
    s = S.MailStore("erin", "box")
    yield s
    s.close()


def test_enabling_needs_a_preview_of_the_current_text(st):
    R.save(st, rule())
    with pytest.raises(R.RuleError) as e:
        R.set_enabled(st, "r1", True)
    assert e.value.code == "mail.rule_preview_needed"
    R.mark_previewed(st, R.get(st, "r1"))
    assert R.set_enabled(st, "r1", True)["enabled"] is True
    edited = R.replace(st, "r1", {**rule(), "name": "Edited", "then": [{"action": "star"}]})     # an edit disables it again
    assert edited["enabled"] is False and edited["previewed"] is False


def test_preview_counts_by_action_and_marks_what_needs_organising():
    items = [item(), item(frm="a@news.example.test", subject="weekly news"), item(frm="x@other.example.test")]
    out = R.preview_items(rule(), items, writes=False)
    assert out["would_touch"] == 2 and out["by_action"] == {"label": 2, "archive": 2, "mark_read": 2}
    assert out["needs_organise"] == ["archive", "mark_read"] and len(out["sample"]) == 2
    assert R.preview_items(rule(), items, writes=True)["needs_organise"] == []


def test_export_and_import_preview_then_commit_disabled(st):
    R.save(st, rule())
    doc = R.export(st)
    assert doc["format"] == "eri.mail.rules/v1" and "enabled" not in doc["rules"][0] and "id" in doc["rules"][0]
    plan = R.import_plan(st, doc)
    assert plan["would_replace"] == ["Newsletters"] and plan["would_create"] == [] and plan["conflicts"] == []
    bad = dict(doc, rules=doc["rules"] + [{"name": "Bad", "when": {"field": "subject", "op": "is", "value": "x"}, "then": [{"action": "trash"}]}])
    assert R.import_plan(st, bad)["conflicts"][0]["code"] == "mail.rule_action_refused"
    R.import_commit(st, plan["_rules"])
    assert R.get(st, "r1")["enabled"] is False
    with pytest.raises(R.RuleError):
        R.import_plan(st, {"format": "other"})


def test_reorder_needs_every_rule_once(st):
    R.save(st, rule())
    R.save(st, R.validate({**rule(), "name": "Two"}, rid="r2"))
    assert [r["id"] for r in R.reorder(st, ["r2", "r1"])] == ["r2", "r1"]
    with pytest.raises(R.RuleError):
        R.reorder(st, ["r1"])


# ── compilers ────────────────────────────────────────────────────────────────

def test_sieve_golden():
    c = RC.compile_sieve(rule(then=[{"action": "label", "target": "Newsletters"}, {"action": "move", "target": "Lists"}, {"action": "mark_read"}]))
    assert c.requires == ["fileinto", "imap4flags"]
    assert c.text == open(os.path.join(GOLD, "newsletters.sieve"), encoding="utf-8").read()


def test_gmail_golden():
    import json
    c = RC.compile_gmail(rule(when={"all": [{"field": "sender_domain", "op": "is", "value": "news.example.test"},
                                              {"any": [{"field": "subject", "op": "contains", "value": "weekly"}, {"field": "list_id", "op": "contains", "value": "news.example.test"}]},
                                              {"field": "size", "op": "gt", "value": 5000000}]},
                              then=[{"action": "label", "target": "Newsletters"}, {"action": "archive"}, {"action": "mark_read"}]))
    assert c.warnings == ["gmail_filters_have_no_stop_and_no_order"]
    assert json.loads(c.text) == json.load(open(os.path.join(GOLD, "newsletters.gmail.json"), encoding="utf-8"))


@pytest.mark.parametrize("dialect", ["sieve", "gmail"])
def test_what_a_provider_cannot_express_is_said_not_dropped(dialect):
    r = rule(when={"all": [{"field": "triage", "op": "is", "value": "newsletter"}, {"field": "age_days", "op": "gt", "value": 30}]},
             then=[{"action": "snooze", "target": "3"}])
    with pytest.raises(RC.CannotExpress) as e:
        RC.compile_rule(r, dialect)
    assert {x["field"] for x in e.value.reasons} == {"triage", "age_days", "snooze"}


HAND = '''require ["fileinto"];
# my own filter: keep this exactly
if header :contains "subject" "invoice" {
    fileinto "Invoices";  # note the "quote" and {brace}
}
'''


def test_sieve_merge_leaves_a_hand_written_script_untouched_and_round_trips():
    merged = RC.merge_script(HAND, [rule()])
    assert merged.startswith('require ["imap4flags"];\n' + HAND.rstrip("\n").split("\n")[0]) or HAND in merged
    assert HAND.split("\n", 1)[1] in merged                                  # everything the person wrote is still there, byte for byte
    again = RC.merge_script(merged, [rule()])
    assert again == merged                                                   # idempotent
    changed = RC.merge_script(merged, [rule(then=[{"action": "star"}])])
    assert "Flagged" in RC.managed_region(changed) and "Seen" not in RC.managed_region(changed) and HAND.split("\n", 1)[1] in changed
    assert RC.merge_script(merged, [])[: merged.index(RC.BEGIN)] == merged[: merged.index(RC.BEGIN)]


def test_an_unreadable_or_damaged_script_is_not_overwritten():
    for bad in ('if true { fileinto "x";', 'fileinto "unterminated;', "# x\n" + RC.BEGIN + "\nno end\n"):
        with pytest.raises(RC.ScriptUnparseable):
            RC.merge_script(bad, [rule()])
