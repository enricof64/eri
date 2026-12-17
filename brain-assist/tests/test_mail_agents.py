# SPDX-License-Identifier: MPL-2.0
"""The agents' mailboxes, read only (SPEC §941.5F): what the ledger keeps, what it never keeps, who sees which agent, the timeline and its filters,
shadow rows, pending drafts, a hostile mail shown as text. Everything invented at example.test; the mail I/O and the model are the fakes of the
profile tests."""
import base64
import json
import os
import re
import secrets
import sqlite3

import pytest

from assist import mail_agent_ledger as L, himalaya, mail_profile_run as mr, mail_profiles as mp
from conftest import bearer
from test_mail_profile_run import AUTH, VERDICT, go, setup_profile, w  # noqa: F401 - the fake world of the profile tests and its fixture
from test_mail_autoreply_hardening import box  # noqa: F401 - the fake mailbox of the assistant's own address

MARK_SUBJECT, MARK_ADDR, MARK_BODY = "QUASARSUBJECT", "pulsaraddr@sender.example", "NEBULABODYWORDS"


@pytest.fixture
def world(request, monkeypatch, tmp_path):
    x = request.getfixturevalue("w")
    monkeypatch.setenv("MAIL_CLIENT_ENABLED", "1")
    monkeypatch.setenv("MAIL_AUTOREPLY_ACCOUNTS", "assistant")         # the one address a profile of these tests runs on
    monkeypatch.setenv("MAIL_AUTOREPLY_OWNER", "erin")
    monkeypatch.setenv("MAIL_PROFILES_OWNERS", "erin")
    monkeypatch.setenv("MAIL_AGENT_LEDGER", str(tmp_path / "ledger.sqlite"))
    monkeypatch.delenv("MAIL_STORE_KEY_FILE", raising=False)
    L.reset()
    return x


def keyfile(tmp_path, monkeypatch):
    p = tmp_path / "key"
    p.write_text(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode() + "\n")
    os.chmod(p, 0o600)
    monkeypatch.setenv("MAIL_STORE_KEY_FILE", str(p))


def rows(path=None):
    c = sqlite3.connect(path or L.path())
    c.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in c.execute("SELECT * FROM entry ORDER BY ts_last")]
    finally:
        c.close()


def start(wd, **kw):
    setup_profile(**kw)
    go(wd)                       # the baseline run on an empty mailbox


# ── what the ledger keeps ────────────────────────────────────────────────────

def test_a_live_reply_is_one_row_with_the_outcome_the_tools_and_no_mail_text(world, tmp_path, monkeypatch):
    keyfile(tmp_path, monkeypatch)
    start(world)
    world.add(1, subject=MARK_SUBJECT, frm=MARK_ADDR, body="NEBULABODYWORDS please help")
    world.script = [{"content": "", "tool_calls": [{"id": "1", "function": {"name": "repo_search", "arguments": json.dumps({"query": "widgets"})}},
                                                   {"id": "2", "function": {"name": "create_task", "arguments": "{}"}}]},
                    {"content": json.dumps(dict(VERDICT, summary="asks for help with widgets"))}]
    go(world)
    [r] = rows()
    assert r["outcome"] == "replied" and r["replied"] == 1 and r["agent"] == "profile:support" and r["source"] == "profile" and r["owner"] == "erin"
    assert json.loads(r["tools"]) == ["repo_search"] and r["tools_denied"] == 1 and r["from_domain"] == "sender.example" and r["shadow"] == 0
    e = L.get(r["key"])
    assert e["summary"] == "asks for help with widgets" and "Thanks, noted." in e["reply_text"]
    raw = open(L.path(), "rb").read()
    for marker in (MARK_SUBJECT, MARK_ADDR, MARK_BODY, "asks for help", "Thanks, noted"):
        assert marker.encode() not in raw, marker                      # no subject, address or body, and the agent's own texts are sealed


def test_without_a_store_key_the_two_texts_are_not_kept_and_the_row_says_so(world):
    start(world)
    world.add(1)
    go(world)
    [r] = rows()
    assert r["summary"] is None and r["reply"] is None and r["outcome"] == "replied"
    e = L.get(r["key"])
    assert e["texts_kept"] is False and e["summary"] == "" and e["reply_text"] == ""


def test_a_dry_run_seen_twice_is_one_shadow_row_and_the_live_run_replaces_it(world, monkeypatch):
    start(world)                                                       # live, the baseline run on an empty mailbox: the state exists now
    monkeypatch.setenv("MAIL_AUTOREPLY_MODE", "dry_run")
    world.add(1)
    go(world)
    go(world)
    [r] = rows()
    assert r["shadow"] == 1 and r["outcome"] == "shadow" and "reply" in json.loads(r["would"])
    assert not world.sent                                              # a dry run sends nothing
    monkeypatch.setenv("MAIL_AUTOREPLY_MODE", "live")
    go(world)
    [live] = rows()
    assert live["key"] == r["key"] and live["shadow"] == 0 and live["outcome"] == "replied" and len(world.sent) == 1     # the same row, now what really happened


def test_switching_from_dry_run_to_live_keeps_what_the_dry_run_would_have_done(world, monkeypatch):
    """The default is a dry run, and the first LIVE run only marks the backlog (baseline): that mark must not erase the dry run's record."""
    monkeypatch.setenv("MAIL_AUTOREPLY_MODE", "dry_run")
    setup_profile()
    world.add(1)
    go(world)
    go(world)
    [r] = rows()
    assert r["outcome"] == "shadow"
    st = mr._state_path()
    if os.path.exists(st):
        os.remove(st)
    monkeypatch.setenv("MAIL_AUTOREPLY_MODE", "live")
    go(world)                                                              # the baseline run: it marks mail 1, it does not answer it
    assert not world.sent
    [after] = rows()
    assert after["key"] == r["key"] and after["outcome"] == "shadow" and after["shadow"] == 1 and "reply" in json.loads(after["would"])
    from assist.mailclient import agents as AG
    sc = AG.Scope("erin", False, True)
    assert [i["id"] for i in AG.timeline(sc, ["profile:support"])["items"]] == [r["key"]]


def test_a_live_row_is_never_overwritten_by_a_later_dry_run(world, monkeypatch):
    start(world)
    world.add(1)
    go(world)
    assert rows()[0]["outcome"] == "replied"
    n = L.record_items("profile", "erin", "assistant", [{"lk": rows()[0]["key"], "profile": "support", "would_reply_to": "x@y.example"}], shadow=True)
    assert n == 0 and rows()[0]["outcome"] == "replied"


def test_a_draft_waits_for_approval_and_approving_it_changes_what_the_timeline_says(world):
    start(world, reply_mode="draft")
    world.add(1)
    go(world)
    [r] = rows()
    assert r["outcome"] == "drafted" and r["draft_id"].startswith("d")
    from assist.mailclient import agents as AG
    pend = {d["id"]: d for d in mr.list_drafts()}
    assert AG._draft_state(r["draft_id"], pend, mp.audit_tail(50)) == "pending"
    mr.reject_draft("erin", r["draft_id"])
    assert AG._draft_state(r["draft_id"], {d["id"]: d for d in mr.list_drafts()}, mp.audit_tail(50)) == "rejected"


def test_a_discard_a_deferral_and_a_failed_send_are_recorded_with_their_reason(world):
    start(world)
    world.add(1, ar=None)                                              # no authentication: discarded
    world.add(2, auto_submitted="auto-replied")
    go(world)
    outs = {x["outcome"] for x in rows()}
    assert "discarded" in outs
    assert all(x["reason"] for x in rows() if x["outcome"] == "discarded")
    bad = {"lk": "f" * 24, "action": "send_failed", "error": "smtp refused erin@example.test: 550", "id": "9", "from_domain": "x.example", "kind": "message"}
    L.record_items("profile", "erin", "assistant", [bad], shadow=False)
    e = L.get("f" * 24)
    assert e["outcome"] == "failed" and "erin@example.test" not in e["error"] and "[address]" in e["error"]


def test_retention_and_the_row_cap(world, monkeypatch):
    now = 1_800_000_000.0
    L.record_items("profile", "erin", "a", [{"lk": "%024x" % i, "profile": "support", "id": str(i), "action": "handled", "replied": True} for i in range(5)], shadow=False, now=now - 40 * 86400)
    assert L.purge(now=now) == 5 and rows() == []
    monkeypatch.setenv("MAIL_AGENT_LEDGER_MAX", "100")
    L.record_items("profile", "erin", "a", [{"lk": "%024x" % i, "profile": "support", "id": str(i), "action": "handled", "replied": True} for i in range(130)], shadow=False, now=now)
    assert len(rows()) == 100


def test_the_trigger_writes_a_row_for_an_agents_own_address(world, monkeypatch):
    from assist.agents import mail_trigger as mt
    monkeypatch.setattr("assist.agents.triggers.mail_enabled", lambda: True)
    hook = {"id": "hk1", "agent_id": "ag_1", "owner": "erin", "kind": "mail", "enabled": True, "allow": ["@sender.example"], "address": "agent+x@example.test", "fields": []}
    out = mt.accept(hook, {"from": "Bob <bob@sender.example>", "to": "agent+x@example.test", "message-id": "<t1@sender.example>"}, "hi", now=1_800_000_000.0)
    assert out["status"] == "refused"
    [r] = rows()
    assert r["agent"] == "agent:ag_1" and r["source"] == "agent" and r["owner"] == "erin" and r["outcome"] == "discarded" and r["from_domain"] == "sender.example"


def test_the_assistants_own_address_and_the_owner_intake_leave_rows_too(request, monkeypatch, tmp_path):
    b = request.getfixturevalue("box")
    monkeypatch.setenv("MAIL_AGENT_LEDGER", str(tmp_path / "ledger.sqlite"))
    monkeypatch.setenv("MAIL_AUTOREPLY_OWNER", "erin")
    L.reset()
    from test_mail_autoreply_hardening import go as go_assistant
    b.baseline()
    b.add(1, frm="u1@sender.example", subject=MARK_SUBJECT)
    go_assistant()
    [r] = [x for x in rows() if x["outcome"] != "baseline"]
    assert r["source"] == "assistant" and r["agent"] == "assistant:eri" and r["owner"] == "erin" and r["outcome"] == "replied" and r["from_domain"] == "sender.example"
    assert MARK_SUBJECT.encode() not in open(L.path(), "rb").read()
    n = L.record_items("profile", "erin", "eri", [{"lk": "b" * 24, "id": "7", "via": "intake", "kind": "document", "action": "intake", "filed": {"filed": 2}, "replied": True,
                                                   "from_domain": "alice.example"}], shadow=False)
    e = L.get("b" * 24)
    assert n == 1 and e["agent"] == "intake:eri" and e["outcome"] == "filed" and e["filed"] == {"filed": 2}
    p = L.record_items("profile", "erin", "eri", [{"lk": "c" * 24, "id": "8", "via": "intake", "kind": "order", "action": "intake", "proposed": "created", "replied": True}], shadow=False)
    assert L.get("c" * 24)["outcome"] == "proposed" and p == 1


# ── who sees what, over HTTP ─────────────────────────────────────────────────

@pytest.fixture
def http(world, client, fake):
    fake.users = [{"user_id": "erin", "display_name": "Erin", "kind": "human"}, {"user_id": "frank", "display_name": "Frank", "kind": "human"},
                  {"user_id": "amy", "display_name": "Amy", "kind": "human", "is_admin": True}, {"user_id": "bot", "display_name": "Bot", "kind": "agent"}]
    for tok, uid, name in (("sbmcp_erin", "erin", "app-erin-phone"), ("sbmcp_frank", "frank", "app-frank-phone"), ("sbmcp_amy", "amy", "app-amy-phone"),
                           ("sbmcp_bot", "bot", "app-bot-phone")):
        fake.add_token(tok, uid, [uid], name=name)
    fake.add_token("sbmcp_all", "erin", ["all"], name="service")
    fake.add_token("sbmcp_x_pi", "erin", ["erin"], name="pi")
    return client


def get(client, path, tok="sbmcp_erin", **kw):
    return client.get("/v1/mail" + path, headers=bearer(tok), **kw)


def one_reply(world, **kw):
    start(world, **kw)
    world.add(1, subject=MARK_SUBJECT, frm=MARK_ADDR, body="plain text body")
    go(world)
    return rows()[0]["key"]


def test_the_owner_sees_the_agent_and_its_timeline_others_get_404_tokens_403(world, http):
    key = one_reply(world)
    a = get(http, "/agents").json()
    assert [x["id"] for x in a["agents"]] == ["profile:support"] and a["agents"][0]["counts"] == {"replied": 1}
    t = get(http, "/agents/profile:support/timeline").json()
    assert [i["id"] for i in t["items"]] == [key] and t["items"][0]["outcome"] == "replied"
    assert get(http, f"/agents/profile:support/entries/{key}").status_code == 200
    # another person: no agents, and an agent id or an entry id of someone else is a 404 that looks like none
    assert get(http, "/agents", "sbmcp_frank").status_code == 404
    assert get(http, "/agents", "sbmcp_frank").json()["error"]["code"] == "mail.no_agents"
    assert get(http, "/agents/profile:support/timeline", "sbmcp_frank").status_code == 404
    assert get(http, f"/agents/profile:support/entries/{key}", "sbmcp_frank").status_code == 404
    # an administrator sees it; an agent user, a service token and an MCP client token never do
    assert get(http, f"/agents/profile:support/entries/{key}", "sbmcp_amy").status_code == 200
    for tok in ("sbmcp_bot", "sbmcp_all", "sbmcp_x_pi"):
        for path in ("/agents", "/agents/profile:support/timeline", f"/agents/profile:support/entries/{key}"):
            r = get(http, path, tok)
            assert r.status_code == 403 and r.json()["error"]["code"] == "mail.person_only", (tok, path)
    assert get(http, f"/agents/profile:other/entries/{key}").status_code == 404           # the entry of another agent id


def test_a_profile_owner_who_is_not_the_job_owner_sees_profile_mailboxes_but_not_the_assistants(world, http, monkeypatch):
    monkeypatch.setenv("MAIL_PROFILES_OWNERS", "erin,frank")
    one_reply(world)
    assert [x["id"] for x in get(http, "/agents", "sbmcp_frank").json()["agents"]] == ["profile:support"]
    L.record_items("assistant", "erin", "assistant", [{"lk": "a" * 24, "id": "5", "action": "replied", "replied": True, "from_domain": "x.example"}], shadow=False)
    assert "a" * 24 not in {i["id"] for i in get(http, "/agents/profile:support/timeline", "sbmcp_frank").json()["items"]}
    assert get(http, f"/agents/assistant:assistant/timeline", "sbmcp_frank").status_code == 404
    assert get(http, f"/agents/assistant:assistant/entries/{'a' * 24}", "sbmcp_frank").status_code == 404
    # the document intake of a person is theirs: a profile owner does not see it, the person and an administrator do
    L.record_items("profile", "erin", "assistant", [{"lk": "d" * 24, "via": "intake", "kind": "document", "action": "intake", "filed": {"filed": 1}, "from_domain": "alice.example"}], shadow=False)
    assert get(http, f"/agents/intake:assistant/entries/{'d' * 24}", "sbmcp_frank").status_code == 404
    assert "intake:assistant" not in [x["id"] for x in get(http, "/agents", "sbmcp_frank").json()["agents"]]
    assert get(http, f"/agents/intake:assistant/entries/{'d' * 24}", "sbmcp_erin").status_code == 200
    assert get(http, f"/agents/intake:assistant/entries/{'d' * 24}", "sbmcp_amy").status_code == 200


def test_the_assistants_own_address_and_the_intake_are_reachable_by_their_owner(world, http, monkeypatch):
    """`assistant` is nine letters: an id pattern that stops at eight would 404 on the very owner (a test that only checks the others cannot see it)."""
    monkeypatch.setenv("MAIL_PROFILES_OWNERS", "erin,frank")
    L.record_items("assistant", "erin", "assistant", [{"lk": "a" * 24, "id": "5", "action": "replied", "replied": True, "from_domain": "x.example"}], shadow=False)
    L.record_items("profile", "erin", "assistant", [{"lk": "b" * 24, "via": "intake", "person": "erin", "kind": "document", "action": "intake", "filed": {"filed": 1}}], shadow=False)
    ids = [x["id"] for x in get(http, "/agents").json()["agents"]]
    assert "assistant:assistant" in ids and "intake:assistant" in ids
    for agent, key in (("assistant:assistant", "a" * 24), ("intake:assistant", "b" * 24)):
        t = get(http, f"/agents/{agent}/timeline")
        assert t.status_code == 200 and [i["id"] for i in t.json()["items"]] == [key], agent
        assert get(http, f"/agents/{agent}/entries/{key}").status_code == 200, agent


def test_the_document_intake_belongs_to_the_person_who_forwarded_not_to_the_job_owner(world, http, monkeypatch):
    """Two people forward documents to the same address: each sees only their own rows and counts, whoever the job runs for."""
    monkeypatch.setenv("MAIL_PROFILES_OWNERS", "erin,frank")
    L.record_items("profile", "erin", "assistant", [{"lk": "1" * 24, "via": "intake", "person": "erin", "kind": "document", "action": "intake", "filed": {"filed": 1}}], shadow=False)
    L.record_items("profile", "erin", "assistant", [{"lk": "2" * 24, "via": "intake", "person": "frank", "kind": "order", "action": "intake", "proposed": "created", "approval": "ap_1"}], shadow=False)
    assert {r["key"]: r["owner"] for r in rows()} == {"1" * 24: "erin", "2" * 24: "frank"}
    e = get(http, "/agents").json()["agents"]
    assert next(a for a in e if a["id"] == "intake:assistant")["counts"] == {"filed": 1}
    assert [i["id"] for i in get(http, "/agents/intake:assistant/timeline").json()["items"]] == ["1" * 24]
    assert get(http, "/agents/intake:assistant/entries/" + "2" * 24).status_code == 404            # frank's order is not erin's to read
    f = get(http, "/agents", "sbmcp_frank").json()["agents"]
    assert next(a for a in f if a["id"] == "intake:assistant")["counts"] == {"proposed": 1}
    assert [i["id"] for i in get(http, "/agents/intake:assistant/timeline", "sbmcp_frank").json()["items"]] == ["2" * 24]
    assert get(http, "/agents/intake:assistant/entries/" + "1" * 24, "sbmcp_frank").status_code == 404
    amy = get(http, "/agents", "sbmcp_amy").json()["agents"]
    assert next(a for a in amy if a["id"] == "intake:assistant")["counts"] == {"filed": 1, "proposed": 1}     # an administrator sees both


def test_a_proposal_is_pending_while_its_approval_card_is(world, http, monkeypatch):
    from assist.approvals_pkg import store as astore
    L.record_items("profile", "erin", "assistant", [{"lk": "3" * 24, "via": "intake", "person": "erin", "kind": "order", "action": "intake", "proposed": "created", "approval": "ap_9"}], shadow=False)
    states = {"v": "pending"}
    monkeypatch.setattr(astore, "get", lambda aid: {"id": aid, "status": states["v"]})
    t = get(http, "/agents/intake:assistant/timeline", params={"outcome": "pending"}).json()["items"]
    assert [i["id"] for i in t] == ["3" * 24] and t[0]["proposal"] == {"state": "pending"}
    states["v"] = "executed"
    assert get(http, "/agents/intake:assistant/timeline", params={"outcome": "pending"}).json()["items"] == []
    assert get(http, "/agents/intake:assistant/entries/" + "3" * 24).json()["proposal"]["state"] == "executed"


def test_only_a_profile_owner_is_told_they_may_decide_on_a_draft(world, http, monkeypatch):
    start(world, reply_mode="draft")
    world.add(1)
    go(world)
    key = rows()[0]["key"]
    assert get(http, f"/agents/profile:support/entries/{key}").json()["can_decide"] is True
    assert get(http, f"/agents/profile:support/entries/{key}", "sbmcp_amy").json()["can_decide"] is False        # an administrator, not a profile owner


def test_no_agent_mail_no_screen_and_the_flag_off_is_404(world, http, monkeypatch):
    monkeypatch.delenv("MAIL_AUTOREPLY_ACCOUNTS")                      # no address of the assistant, no profile, nothing in the ledger
    assert get(http, "/agents").status_code == 404 and get(http, "/agents").json()["error"]["code"] == "mail.no_agents"
    monkeypatch.delenv("MAIL_CLIENT_ENABLED")
    assert get(http, "/agents").json()["error"]["code"] == "mail.disabled"


def test_the_timeline_filters_by_outcome_pages_and_lists_pending_drafts(world, http):
    start(world, reply_mode="draft")
    for i in (1, 2, 3):
        world.add(i)
    go(world)
    t = get(http, "/agents/profile:support/timeline", params={"outcome": "pending"}).json()
    assert len(t["items"]) == 3 and all(i["pending"] and i["draft"]["state"] == "pending" for i in t["items"])
    d = t["items"][0]["id"]
    draft_id = L.get(d)["draft_id"]
    mr.reject_draft("erin", draft_id)
    assert len(get(http, "/agents/profile:support/timeline", params={"outcome": "pending"}).json()["items"]) == 2
    assert get(http, "/agents/profile:support/timeline", params={"outcome": "replied"}).json()["items"] == []
    assert get(http, "/agents/profile:support/timeline", params={"outcome": "bogus"}).status_code == 404
    p1 = get(http, "/agents/profile:support/timeline", params={"limit": 2}).json()
    p2 = get(http, "/agents/profile:support/timeline", params={"limit": 2, "before": p1["next_before"]}).json()
    assert len(p1["items"]) == 2 and not {i["id"] for i in p1["items"]} & {i["id"] for i in p2["items"]}


def test_an_entry_shows_the_mail_as_text_only_and_a_hostile_one_stays_inert(world, http, tmp_path, monkeypatch):
    keyfile(tmp_path, monkeypatch)
    start(world)
    evil = ('<script>alert(1)</script><img src="http://tracker.example.net/p.gif"> click https://evil.example.net/login?x=1 now '
            "\u202eevil\u202c \x07bell")
    world.add(1, subject="<b>Hi</b> http://t.example.net/x", frm=MARK_ADDR, body=evil)
    go(world)
    key = rows()[0]["key"]
    d = get(http, f"/agents/profile:support/entries/{key}").json()
    m = d["message"]
    assert m["available"] is True and "[link: evil.example.net]" in m["text"] and "https://" not in m["text"] and "http://" not in m["subject"]
    assert "\u202e" not in m["text"] and "\x07" not in m["text"]
    assert d["texts_kept"] is True and d["summary"] == "wants help" and "<html" not in json.dumps(d).lower()
    assert "html" not in m and not any(k in m for k in ("html", "images", "links"))


def test_a_message_that_is_gone_still_has_its_row(world, http):
    key = one_reply(world)
    world.mails.clear()

    async def gone(acc, mid, **k):
        raise himalaya.MailError("not found")
    import assist.himalaya as H
    H.read_message = gone
    d = get(http, f"/agents/profile:support/entries/{key}").json()
    assert d["message"] == {"available": False, "gone": True} and d["outcome"] == "replied"


def test_the_agents_view_adds_no_write_route():
    from assist.mailclient import routes_agents
    verbs = {m for r in routes_agents.router.routes for m in r.methods}
    assert verbs == {"GET"}
    src = open(routes_agents.__file__, encoding="utf-8").read()
    assert not re.search(r"\.(post|put|patch|delete)\(", src)
