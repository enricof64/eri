# SPDX-License-Identifier: MPL-2.0
# ruff: noqa: F811  (the `world` fixture is imported from the read-only mailbox tests and used as an argument)
"""«What the agent did» for the messages of an agent's mailbox: the structured decision record in the ledger (code, short reason, spam verdict,
trust), the conversation grouping of the read-only adapter and the read-only audit routes. Invented data only."""
import pytest

from assist import mail_agent_ledger as L
from assist.mailclient.adapters.himalaya_agent import _fid
from test_mail_agent_readonly import AG, get, world  # noqa: F401 - the fake world of the read-only mailbox tests


@pytest.fixture(autouse=True)
def ledger(monkeypatch, tmp_path):
    monkeypatch.setenv("MAIL_AGENT_LEDGER", str(tmp_path / "ledger.sqlite"))
    monkeypatch.delenv("MAIL_STORE_KEY_FILE", raising=False)
    L.reset()
    yield
    L.reset()


def rec(ref, **item):
    base = {"id": ref, "lk": L.key("assistant", "k" + ref), "from_domain": "example.org", "via": "autoreply"}
    base.update(item)
    L.record_items("assistant", "erin", "assistant", [base], shadow=False)


# ── the decision record ──────────────────────────────────────────────────────

def test_a_reply_is_recorded_as_replied_with_a_code_and_no_mail_text():
    d = L.decision_of({"kind": "message", "replied": True, "reply_text": "SECRET"}, "replied", False)
    assert d["decision"] == "replied" and d["spam"] == "clean" and d["reason_code"] == "replied"
    assert "SECRET" not in repr(d)


@pytest.mark.parametrize("reason,code,decision", [
    ("spam (LLM)", "spam", "ignored"), ("generata automaticamente", "automated", "ignored"), ("SPF/DKIM/DMARC falliti", "sender_unverified", "ignored"),
    ("mittente in lista di blocco", "blocked_sender", "ignored"), ("profile ambiguous", "held_for_review", "escalated"),
    ("discussione già risposta di recente", "recently_answered", "ignored"), ("something odd", "other", "ignored")])
def test_a_set_aside_mail_says_why(reason, code, decision):
    d = L.decision_of({"reason": reason, "action": "skip"}, "discarded", False)
    assert (d["reason_code"], d["decision"]) == (code, decision) and d["reason_human"]


def test_a_mail_with_no_action_says_no_question_and_a_dry_run_says_would():
    assert L.decision_of({}, "received", False)["reason_code"] == "no_question"
    assert L.decision_of({"would_reply_to": "x"}, "shadow", True)["decision"] == "would"


def test_an_old_ledger_file_gets_the_new_columns(tmp_path, monkeypatch):
    import sqlite3
    p = tmp_path / "old.sqlite"
    c = sqlite3.connect(p)
    c.executescript(L._SCHEMA)
    c.commit()
    c.close()
    monkeypatch.setenv("MAIL_AGENT_LEDGER", str(p))
    L.reset()
    rec("7", kind="message", replied=True)
    assert L.by_ref("assistant", ["7"])["7"]["decision"] == "replied"


# ── the conversation of an agent's mailbox ───────────────────────────────────

def test_the_agent_mailbox_groups_a_mail_with_the_reply_it_got(client, world):
    items = get(client, "/mailboxes/assistant/messages").json()["items"]
    q = next(i for i in items if i["subject"] == "Quarterly question")
    t = get(client, f"/mailboxes/assistant/threads/{q['thread_id']}").json()
    assert [m["subject"] for m in t["messages"]] == ["Quarterly question", "Re: Quarterly question"]
    assert next(i for i in items if i["subject"] == "Second")["thread_id"] != q["thread_id"]


# ── the audit routes ─────────────────────────────────────────────────────────

def test_the_thread_audit_shows_the_decision_and_links_the_sent_reply(client, world):
    rec("7", kind="message", replied=True, summary="Anna asks about the quarter.", reply_text="Here is my answer.")
    items = get(client, "/mailboxes/assistant/messages").json()["items"]
    q = next(i for i in items if i["subject"] == "Quarterly question")
    a = get(client, f"/mailboxes/assistant/threads/{q['thread_id']}/agent-audit").json()["audit"][q["id"]]
    assert a["handled"] and a["decision"] == "replied" and a["spam"] == "clean" and a["trust"] == "unknown"
    assert a["reply_id"] == f"h.{_fid('Sent Items')}.3"
    one = get(client, f"/mailboxes/assistant/messages/{q['id']}/agent-audit").json()["audit"]
    assert one["decision"] == "replied"


def test_an_ignored_mail_still_says_why_and_an_unseen_one_says_so(client, world):
    rec("8", reason="generata automaticamente", action="skip")
    items = get(client, "/mailboxes/assistant/messages").json()["items"]
    sec = next(i for i in items if i["subject"] == "Second")
    a = get(client, f"/mailboxes/assistant/messages/{sec['id']}/agent-audit").json()["audit"]
    assert a["decision"] == "ignored" and a["reason_code"] == "automated" and a["reason"]
    q = next(i for i in items if i["subject"] == "Quarterly question")
    u = get(client, f"/mailboxes/assistant/messages/{q['id']}/agent-audit").json()["audit"]
    assert u["handled"] is False and u["reason_code"] == "not_processed"


def test_the_audit_is_read_only_and_never_carries_the_address_or_subject(client, world):
    rec("7", kind="message", replied=True)
    items = get(client, "/mailboxes/assistant/messages").json()["items"]
    q = next(i for i in items if i["subject"] == "Quarterly question")
    body = get(client, f"/mailboxes/assistant/threads/{q['thread_id']}/agent-audit").text
    assert "anna@example.org" not in body and "Quarterly" not in body
    assert not any(c[:2] in (("message", "move"), ("message", "send")) for c in world)
    assert client.post(f"/v1/mail/mailboxes/assistant/messages/{q['id']}/agent-audit", headers={"Authorization": "Bearer sbmcp_erin"}, json={}).status_code >= 400


def test_another_person_gets_no_audit(client, world, fake):
    fake.users.append({"user_id": "mia", "display_name": "Mia", "kind": "human"})
    fake.add_token("sbmcp_mia", "mia", ["mia"], name="app-mia")
    assert get(client, "/mailboxes/assistant/threads/hs.0123456789abcd/agent-audit", "sbmcp_mia").status_code in (403, 404)


def test_the_list_audit_is_compact_and_has_no_texts(client, world):
    rec("7", kind="message", replied=True, summary="Anna asks about the quarter.", reply_text="Here is my answer.")
    rec("8", reason="spam (LLM)", action="skip")
    a = get(client, "/mailboxes/assistant/agent-audit").json()["audit"]
    by = {v["decision"]: v for v in a.values()}
    assert set(by) == {"replied", "ignored"} and by["ignored"]["reason_code"] == "spam" and by["ignored"]["spam"] == "spam"
    assert all("summary" not in v and "answered" not in v for v in a.values())
