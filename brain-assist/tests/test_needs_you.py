# SPDX-License-Identifier: MPL-2.0
"""SPEC §421: «Needs you» («Serve a te»), the one card per person computed on read from existing signals.

Fictional people: erin (owner of the install, see conftest) and cleo (a second member, no admin rights). The
security test is the scoping matrix: cleo never sees an owner/admin item or anything of erin's."""
import asyncio
import json
import threading
import time

import pytest

from assist import approvals, jobs, needs_you, notify
from assist.agents import service as agent_service
from assist.auth import Principal
from assist.history import service as history
from assist.mcp_client import store as mcp_store
from assist.proactive import store as pro_store
from assist.schedules import store as sch_store
from conftest import bearer

ERIN = Principal("erin", ("erin", "family"), "app-erin", "erin+family", display_name="Erin")
CLEO = Principal("cleo", ("cleo", "family"), "app-cleo", "cleo+family", display_name="Cleo")
NOW = time.time()


@pytest.fixture
def env(fake, tmp_path, monkeypatch):
    for k, f in (("OPS_APPROVALS_STORE", "approvals"), ("AGENTS_STORE", "agents"), ("SCHEDULES_STORE", "schedules"),
                 ("MCP_STORE", "mcp"), ("PROACTIVE_STORE", "proactive"), ("CHAT_HISTORY_STORE", "history")):
        monkeypatch.setenv(k, str(tmp_path / f"{f}.sqlite"))
    monkeypatch.setenv("OPS_APPROVER_TOKENS", "app-erin,app-cleo")
    for k in ("OPS_OWNERS", "MCP_OWNERS", "MAIL_OWNERS", "NEEDS_YOU_MAX_ITEMS", "NEEDS_YOU_BRIEF", "NEEDS_YOU_PUSH"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("NEEDS_YOU_ENABLED", "1")
    monkeypatch.setenv("ASSIST_LANG", "en")
    fake.users = [{"user_id": "erin", "display_name": "Erin", "kind": "human", "is_admin": True, "memberships": []},
                  {"user_id": "cleo", "display_name": "Cleo", "kind": "human", "memberships": []}]
    fake.add_token("sbmcp_erin", "erin", ["erin"], name="app-erin")
    fake.add_token("sbmcp_cleo", "cleo", ["cleo"], name="app-cleo")
    fake.add_token("sbmcp_all", "all", ["all"], name="svc")

    async def executor(row):
        return True, "Done", "{}"
    monkeypatch.setitem(approvals.EXECUTORS, "mcp", executor)

    async def quiet(*a, **k):
        return notify.DeliveryResult(user_id="x", category="job", requested="push", delivered=True, notification_id="n")
    monkeypatch.setattr(notify, "notify", quiet)
    needs_you._SEEN.clear()
    needs_you._PUSHED.clear()
    from assist import integrations                       # the real list reads the registry and the Code store

    async def no_integrations(user_id=None, p=None):
        return {"items": []}
    monkeypatch.setattr(integrations, "list_integrations", no_integrations)
    approvals._BATCH_CALLS.clear()
    return {"tmp": tmp_path}


def ask_approval(p, label, i=0, conv="c1"):
    payload = {"server_id": "s1", "tool": "t", "args": {"i": i}}
    return asyncio.run(approvals.create_custom(p, {"conversation_id": conv}, None, "mcp", "mcp", f"srv.t{i}", label,
                                               payload, "title", "body", "mcp", params={"i": i}))["row"]


def proposal(owner, label, person=None, space=None):
    return agent_service.store().add_proposal({"agent_id": "ag1", "owner": owner, "space_id": space,
                                               "person": person or owner, "server_id": "s", "tool": "t",
                                               "args": "{}", "label": label, "run_id": "r", "created": NOW - 60})


def schedule(owner, name, status="failed", at=None, **kw):
    return sch_store.insert({"owner": owner, "name": name, "prompt": "p", "spec": "{}", "cron": "0 8 * * *",
                             "principal": owner, "enabled": 1, "last_status": status,
                             "last_run_at": NOW - 3600 if at is None else at, **kw})


def server(owner, name, slug, error="mcp.blocked: the SSE endpoint points to another origin", **kw):
    return mcp_store.insert({"owner": owner, "slug": slug, "name": name, "url": "https://x.example/mcp",
                             "last_error": error, **kw})


def draft(uid, title, state="pending", kind="reply"):
    ev, _ = pro_store.ingest(uid, "mail", f"k-{title}", title, "", status="queued", now=NOW - 120)
    pro_store.finish(ev["id"], "done", "ok", action={"kind": kind, "state": state}, now=NOW - 100)
    return ev


def view(p, **kw):
    return asyncio.run(needs_you.view(p, now=NOW, **kw))


def ids(v):
    return {i["id"] for i in v["items"]}


# ── flag, shape, empty ──────────────────────────────────────────────────────

def test_flag_off_is_a_404_and_the_brief_wording_is_untouched(client, env, monkeypatch):
    monkeypatch.delenv("NEEDS_YOU_ENABLED")
    r = client.get("/v1/app/needs-you", headers=bearer("sbmcp_erin"))
    assert r.status_code == 404 and r.json()["error"]["code"] == "needs_you.disabled"
    monkeypatch.setenv("NEEDS_YOU_BRIEF", "1")          # the brief flag alone does nothing without the master one
    assert not needs_you.brief_enabled() and not needs_you.push_enabled()
    assert jobs._briefing_fallback({"agenda": ["09:00 Dentist"]}) == "Agenda: 09:00 Dentist"
    assert jobs._briefing_fallback({}) == "Niente in agenda oggi."


def test_empty_card_is_null_and_never_posted(client, env):
    r = client.get("/v1/app/needs-you", headers=bearer("sbmcp_erin"))
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["count"] == 0 and d["items"] == [] and d["card"] is None and d["degraded"] == []


def test_service_token_is_refused_and_lang_is_validated(client, env):
    assert client.get("/v1/app/needs-you", headers=bearer("sbmcp_all")).status_code == 403
    assert client.get("/v1/app/needs-you?lang=xx", headers=bearer("sbmcp_erin")).status_code == 422
    assert client.get("/v1/app/needs-you").status_code in (401, 403)


def test_route_returns_the_items_in_the_contract_shape(client, env):
    row = ask_approval(ERIN, "Delete the calendar event «Dentist»")
    d = client.get("/v1/app/needs-you?lang=it", headers=bearer("sbmcp_erin")).json()
    assert d["count"] == 1 and d["degraded"] == [] and "card" not in d
    it = d["items"][0]
    assert it == {"id": f"ap:{row['id']}", "kind": "approval", "title": "Delete the calendar event «Dentist»",
                  "since": it["since"], "action": {"type": "open", "target": "approvals", "id": row["id"]},
                  "severity": "normal"}
    assert it["since"] > 0 and d["generated_at"] > 0


# ── every signal, for the person who owns it ────────────────────────────────

def test_each_signal_for_the_owner(env):
    ap = ask_approval(ERIN, "Send the report")
    pr = proposal("erin", "create 2 drafts")
    fr = schedule("erin", "Weekly report")
    cn = server("erin", "Analytics", "analytics")
    dr = draft("erin", "Reply to the landlord")
    d1 = pro_store.ingest("erin", "mail", "d1", "Newsletter", "", status="digest", now=NOW - 50)[0]
    pro_store.ingest("erin", "mail", "d2", "Receipt", "", status="digest", now=NOW - 40)
    v = view(ERIN, lg="en")
    assert v["degraded"] == []
    got = {i["id"]: i for i in v["items"]}
    assert set(got) == {f"ap:{ap['id']}", f"pr:{pr['id']}", f"fr:{fr['id']}", f"cn:{cn['id']}", f"dr:{dr['id']}",
                        f"dg:{time.strftime('%Y-%m-%d', time.localtime(NOW))}"}
    assert got[f"fr:{fr['id']}"]["title"] == "Scheduled task failed: Weekly report"
    assert got[f"fr:{fr['id']}"]["severity"] == "warning"
    assert got[f"cn:{cn['id']}"]["title"] == "«Analytics» is blocked: check its address or permissions"
    assert got[f"pr:{pr['id']}"]["title"] == "agent asks: create 2 drafts"
    assert got[f"dr:{dr['id']}"]["title"] == "Draft waiting: Reply to the landlord"
    assert [i["title"] for i in v["items"] if i["kind"] == "digest"] == ["2 things to know from today's digest"]
    assert v["count"] == 6 and d1


def test_titles_follow_the_language(env):
    schedule("erin", "Report")
    assert view(ERIN, lg="it")["items"][0]["title"] == "Attività non riuscita: Report"
    assert view(ERIN, lg="fr")["items"][0]["title"] == "Tâche planifiée en échec : Report"


def test_a_resolved_source_leaves_the_card(env):
    s = schedule("erin", "Report")
    p = proposal("erin", "x")
    assert view(ERIN)["count"] == 2
    sch_store.update(s["id"], {"last_status": "ok"}, touch=False)         # the next run succeeded
    agent_service.store().claim_proposal(p["id"], "rejected", "erin")     # decided
    assert view(ERIN)["count"] == 0
    schedule("erin", "Old failure", at=NOW - 2 * 86400)                    # older than a day: not news
    schedule("erin", "Switched off", enabled=0)
    assert view(ERIN)["count"] == 0


def test_connector_signals(env):
    server("erin", "Fine", "fine", error=None)
    server("erin", "Timeout", "slow", error="mcp.timeout: the server did not answer")    # transient: not for you
    server("erin", "Off", "off", enabled=0)
    server("erin", "Bad key", "badkey", error="mcp.rpc_error: HTTP 401 unauthorized")
    reauth = server("erin", "Mail", "mail", error=None, auth_type="oauth")
    mcp_store.oauth_put(reauth["id"], {"status": "needs_reauth"})
    titles = sorted(i["title"] for i in view(ERIN, lg="en")["items"])
    assert titles == ["«Bad key» needs to be reconnected", "«Mail» needs to be reconnected"]


def _ask_msg(st, cid, text, age, parent=None):
    return st.add_message(cid, "assistant", "", parent, meta={"ask": {"questions": [
        {"title": "T", "question": text, "options": [{"label": "May"}]}]}}, created_at=NOW - age)


def test_ask_card_appears_after_the_grace_until_it_is_answered(env):
    st = history.store()
    c = st.create_conversation("erin", "app", title="Trip", created_at=NOW - 4 * 3600)
    u = st.add_message(c["id"], "user", "Plan a trip", None, created_at=NOW - 4 * 3600)
    a = _ask_msg(st, c["id"], "Which month do you prefer?", 3 * 3600, u["id"])
    v = view(ERIN, lg="en")
    assert [i["kind"] for i in v["items"]] == ["ask"] and v["degraded"] == []
    it = v["items"][0]
    assert it["title"] == "ERI has been waiting for your answer in «Trip» for 3 h: Which month do you prefer?"
    assert it["action"] == {"type": "open", "target": "conversation", "id": c["id"]}
    assert it["id"] == f"ak:{c['id']}" and abs(it["since"] - int(NOW - 3 * 3600)) <= 1
    assert view(ERIN, lg="en")["count"] == 1                                 # a re-read does not duplicate
    assert "da 3 h" in view(ERIN, lg="it")["items"][0]["title"]
    st.add_message(c["id"], "user", "May", a["id"])                         # answered: the branch no longer ends on it
    assert view(ERIN)["count"] == 0


def test_ask_card_not_yet_waiting_old_archived_and_other_people(env):
    st = history.store()
    fresh = st.create_conversation("erin", "app", title="Fresh")
    _ask_msg(st, fresh["id"], "just asked", 60)                              # inside the grace: still a live card
    old = st.create_conversation("erin", "app", title="Old", created_at=NOW - 20 * 86400)
    _ask_msg(st, old["id"], "q", 20 * 86400)                                 # beyond the window
    other = st.create_conversation("cleo", "app", title="Cleo")
    _ask_msg(st, other["id"], "cleo question", 7200)
    got = [i["title"] for i in view(ERIN, lg="en")["items"]]
    assert not any("just asked" in x or "cleo question" in x or "«Old»" in x for x in got)
    assert [i["title"] for i in view(CLEO, lg="en")["items"]] == [
        "ERI has been waiting for your answer in «Cleo» for 2 h: cleo question"]


def test_two_unanswered_conversations_are_two_items_oldest_first(env):
    st = history.store()
    for name, age in (("A", 5 * 3600), ("B", 2 * 3600)):
        c = st.create_conversation("erin", "app", title=name)
        _ask_msg(st, c["id"], f"q{name}", age)
    v = view(ERIN, lg="en")
    assert [i["title"].split("«")[1][0] for i in v["items"]] == ["A", "B"] and v["count"] == 2


def test_ask_secret_in_question_is_redacted(env):
    st = history.store()
    c = st.create_conversation("erin", "app", title="K")
    _ask_msg(st, c["id"], "use password=hunter2 now?", 7200)
    assert "hunter2" not in view(ERIN, lg="en")["items"][0]["title"]


def test_digest_is_one_line_and_only_the_undigested_of_today(env):
    ev = pro_store.ingest("erin", "mail", "d", "A", "", status="digest", now=NOW - 10)[0]
    assert view(ERIN, lg="en")["items"][0]["title"] == "1 thing to know from today's digest"
    pro_store.mark_digested([ev["id"]], NOW)                                # sent: gone
    assert view(ERIN)["count"] == 0


# ── scoping: the key security test ──────────────────────────────────────────

def test_scoping_matrix_a_second_member_never_sees_admin_or_other_items(env):
    # erin's own, plus things that only the install's owner may manage
    ask_approval(ERIN, "erin approval")
    proposal("erin", "erin proposal")
    schedule("erin", "erin report")
    server("erin", "Erin connector", "ec")
    draft("erin", "erin draft")
    # cleo's own approval and proposal and draft and failed schedule...
    mine_ap = ask_approval(CLEO, "cleo approval", i=7)
    mine_pr = proposal("cleo", "cleo proposal")
    mine_fr = schedule("cleo", "cleo report")
    mine_dr = draft("cleo", "cleo draft")
    # ...and an owner-only server action and a connector row that point at her but need admin rights to manage
    approvals._write(
        "INSERT INTO approvals (id, owner, requester, channel, verb, arg, nonce, status, created, expires, kind) "
        "VALUES ('a' || hex(randomblob(15)), 'cleo', 'x', 'app', 'restart', 'jellyfin', 'n', 'pending', ?, ?, 'ops')",
        (NOW, NOW + 600))
    server("cleo", "Cleo connector", "cc")
    v = view(CLEO, lg="en")
    assert ids(v) == {f"ap:{mine_ap['id']}", f"pr:{mine_pr['id']}", f"fr:{mine_fr['id']}", f"dr:{mine_dr['id']}"}
    assert all("erin" not in i["title"] for i in v["items"])
    assert not [i for i in v["items"] if i["kind"] == "connector"]
    # and erin does not see cleo's
    ev = view(ERIN, lg="en")
    assert not [i for i in ev["items"] if "cleo" in i["title"]]
    kinds = {i["kind"] for i in ev["items"]}
    assert {"approval", "agent_proposal", "failed_run", "connector", "draft"} <= kinds


def test_a_non_approver_token_sees_no_approvals_at_all(env, monkeypatch):
    ask_approval(CLEO, "cleo approval")
    monkeypatch.setenv("OPS_APPROVER_TOKENS", "app-erin")           # cleo's token is not an approver device
    assert view(CLEO)["count"] == 0


def test_work_space_principal_sees_only_its_own_space(env):
    from assist import spaces
    sp = type("Sp", (), {"id": "ws_1", "name": "Studio"})()
    wp = Principal("ws_1", ("ws_1",), "app-erin", "ws_1", speaker="erin", space=sp)
    assert spaces.space_id(wp) == "ws_1"
    proposal("ws_1", "space proposal", person="erin", space="ws_1")
    proposal("ws_1", "someone else's", person="cleo", space="ws_1")
    proposal("erin", "personal proposal")
    schedule("ws_1", "space job", space_id="ws_1", run_as="erin")
    schedule("erin", "personal job")
    draft("erin", "personal draft")
    v = view(wp, lg="en")
    assert sorted(i["title"] for i in v["items"]) == ["Scheduled task failed: space job",
                                                      "agent asks: space proposal"]


# ── robustness ──────────────────────────────────────────────────────────────

def test_a_failing_source_is_reported_not_swallowed(env, monkeypatch):
    schedule("erin", "Report")

    def boom(sc):
        raise RuntimeError("store unreadable")
    monkeypatch.setitem(needs_you.COLLECTORS, "connectors", boom)
    v = view(ERIN)
    assert v["degraded"] == ["connectors"] and [i["kind"] for i in v["items"]] == ["failed_run"]
    assert v["count"] == 1                                            # never «nothing waiting» for the dead source


def test_a_slow_source_is_cut_at_its_budget(env, monkeypatch):
    schedule("erin", "Report")
    # The slow source blocks on an event nobody sets until collect() has answered: if the budget did not cut
    # it, collect() would sit here for the whole timeout and report no degraded source. No wall-clock bound.
    release = threading.Event()

    def slow(sc):
        release.wait(10)
        return []
    monkeypatch.setattr(needs_you, "SOURCE_BUDGET_S", 0.05)
    # only the slow source is cut: the others are fakes, so a slow CI disk cannot time them out too
    monkeypatch.setattr(needs_you, "COLLECTORS", {"ask": slow, "schedules": lambda sc: [
        needs_you._item("failed_run", "s1", "Scheduled task failed: Report", NOW, "schedule", severity="warning")]})

    async def go():
        try:
            facts = await needs_you.collect(ERIN, now=NOW)
            return needs_you.build(facts, NOW), release.is_set()
        finally:
            release.set()                    # let the worker thread go
    v, released = asyncio.run(go())
    assert v["degraded"] == ["ask"] and v["count"] == 1 and not released   # answered at the budget, source still blocked


def test_cap_stable_ids_dedup_and_true_count(monkeypatch):
    facts = {"items": [{"id": f"fr:{i}", "kind": "failed_run", "title": str(i), "since": i, "severity": "warning",
                        "action": {"type": "open", "target": "schedule", "id": str(i)}} for i in range(20)]
             + [{"id": "fr:3", "kind": "failed_run", "title": "dup", "since": 3, "severity": "warning",
                 "action": {}}], "degraded": ["b", "a"]}
    monkeypatch.delenv("NEEDS_YOU_MAX_ITEMS", raising=False)
    v = needs_you.build(facts, NOW)
    assert v["count"] == 20 and len(v["items"]) == 12 and v["degraded"] == ["a", "b"]
    assert [i["id"] for i in v["items"]][:3] == ["fr:0", "fr:1", "fr:2"]
    monkeypatch.setenv("NEEDS_YOU_MAX_ITEMS", "5")
    assert len(needs_you.build(facts, NOW)["items"]) == 5
    monkeypatch.setenv("NEEDS_YOU_MAX_ITEMS", "99")                    # only ever lowered
    assert len(needs_you.build(facts, NOW)["items"]) == 12
    monkeypatch.setenv("NEEDS_YOU_MAX_ITEMS", "nope")
    assert len(needs_you.build(facts, NOW)["items"]) == 12
    empty = needs_you.build({"items": [], "degraded": []}, NOW)
    assert empty["count"] == 0 and empty["items"] == [] and empty["card"] is None


def test_order_puts_what_blocks_first():
    mk = lambda k, i, s: {"id": f"{needs_you.PREFIX[k]}:{i}", "kind": k, "title": k, "since": s,
                          "action": {}, "severity": "normal"}
    v = needs_you.build({"items": [mk("digest", "d", 1), mk("draft", "x", 1), mk("agent_proposal", "p", 1),
                                   mk("connector", "c", 1), mk("failed_run", "f", 1), mk("ask", "a", 1),
                                   mk("approval", "z", 9), mk("approval", "y", 2)], "degraded": []}, NOW)
    assert [i["id"] for i in v["items"]] == ["ap:y", "ap:z", "ak:a", "fr:f", "cn:c", "pr:p", "dr:x", "dg:d"]


def test_titles_are_clean_and_hide_credentials(env):
    long = "Send « " + "x" * 300 + " » with Bearer abcdef0123456789abcdef0123456789 and sk-ABCDEFGH12345678"
    ask_approval(ERIN, long)
    schedule("erin", "Job password=hunter2 token: s3cr3t")
    for it in view(ERIN)["items"]:
        assert len(it["title"]) <= 160
        assert "Bearer abcdef" not in it["title"] and "sk-ABC" not in it["title"]
        assert "hunter2" not in it["title"] and "s3cr3t" not in it["title"]
    assert needs_you.clean("a\n\n  b\tc") == "a b c"


# ── brief ───────────────────────────────────────────────────────────────────

def _brief(client, monkeypatch, fake, tmp_path):
    import test_jobs as tj
    tj._register(tmp_path)
    tj._ntfy(fake)
    tj._today(fake)
    tj._at(monkeypatch, "09:00")
    fake.llm_reply("brief")
    r = client.post("/v1/internal/jobs/briefing", headers=tj.H, json={"dry_run": True})
    assert r.status_code == 200, r.text
    return r.json()["users"]["erin"]


def test_brief_has_the_section_only_when_on_and_non_empty(client, fake, env, tmp_path, monkeypatch):
    monkeypatch.setenv("INTERNAL_TOKEN", "int-tok")
    monkeypatch.setenv("NOTIFY_PREFS_STORE", str(tmp_path / "prefs.json"))
    monkeypatch.setenv("JOBS_STATE", str(tmp_path / "jobs.json"))
    monkeypatch.setenv("PUSH_STORE", str(tmp_path / "push.json"))
    ask_approval(ERIN, "Send the report")
    # flag off (NEEDS_YOU_BRIEF unset): the facts are exactly as before and the prompt is untouched
    off = _brief(client, monkeypatch, fake, tmp_path)
    assert "serve_a_te" not in off["facts"] and "waiting for you" not in fake.llm_requests[-1]["messages"][0]["content"]
    assert "Serve a te" not in off["full"]
    # on, with something waiting
    monkeypatch.setenv("NEEDS_YOU_BRIEF", "1")
    on = _brief(client, monkeypatch, fake, tmp_path)
    assert on["facts"]["serve_a_te"] == ["Send the report"]
    assert "waiting for you" in fake.llm_requests[-1]["messages"][0]["content"]
    assert "⏳ **Serve a te**\n- Send the report\n\n_Rispondimi" in on["full"]
    # on, nothing waiting: no key, no section, no prompt line
    approvals._write("UPDATE approvals SET status='denied'")
    none = _brief(client, monkeypatch, fake, tmp_path)
    assert "serve_a_te" not in none["facts"] and "Serve a te" not in none["full"]
    assert "waiting for you" not in fake.llm_requests[-1]["messages"][0]["content"]


def test_brief_fallback_and_block_helpers():
    assert jobs._briefing_fallback({"serve_a_te": ["A", "B"]}) == "Serve a te: A; B"
    assert jobs._briefing_fallback({"agenda": ["x"], "serve_a_te": ["A"]}) == "Agenda: x\nServe a te: A"
    assert jobs._with_waiting("**T**\n\n- x\n\n_Rispondimi qui_", ["A"]) == \
        "**T**\n\n- x\n\n⏳ **Serve a te**\n- A\n\n_Rispondimi qui_"
    assert jobs._with_waiting("**T**", ["A"]) == "**T**\n\n⏳ **Serve a te**\n- A"


# ── push ────────────────────────────────────────────────────────────────────

def test_push_only_on_a_zero_to_some_transition(env, monkeypatch):
    sent = []

    async def rec(uid, payload, channel=None, **kw):
        sent.append((uid, payload["title"], kw.get("category")))
        return notify.DeliveryResult(user_id=uid, category="alert", requested="push", delivered=True, notification_id="n")
    monkeypatch.setattr(notify, "notify", rec)
    monkeypatch.setenv("NEEDS_YOU_PUSH", "1")

    def read():
        v = view(ERIN, lg="en")
        return asyncio.run(needs_you.maybe_push(ERIN, v))
    schedule("erin", "Early")
    assert read() is False and sent == []                      # first sight after a restart only records the state
    assert read() is False                                     # still waiting: no repeat
    sch_store.update(sch_store.rows("SELECT id FROM schedules")[0]["id"], {"last_status": "ok"}, touch=False)
    assert read() is False                                     # back to zero
    schedule("erin", "Late")
    assert read() is True and sent == [("erin", "Scheduled task failed: Late", "alert")]
    assert read() is False and len(sent) == 1
    # an item that is not approval / failed / blocked never pushes
    sch_store.write("DELETE FROM schedules")
    assert read() is False
    proposal("erin", "only a proposal")
    assert read() is False and len(sent) == 1
    # flag off = never
    monkeypatch.delenv("NEEDS_YOU_PUSH")
    schedule("erin", "Again")
    assert read() is False and len(sent) == 1


def test_push_never_for_a_work_space_principal(env, monkeypatch):
    sp = type("Sp", (), {"id": "ws_1", "name": "Studio"})()
    wp = Principal("ws_1", ("ws_1",), "app-erin", "ws_1", speaker="erin", space=sp)
    monkeypatch.setenv("NEEDS_YOU_PUSH", "1")
    assert asyncio.run(needs_you.maybe_push(wp, {"count": 1, "items": [{"kind": "approval", "title": "x"}]})) is False


# ── an approval raised in a chat opens that chat (2026-11-26) ───────────────

def _items(client, tok="sbmcp_erin"):
    return {i["id"]: i for i in client.get("/v1/app/needs-you", headers=bearer(tok)).json()["items"]}


def test_an_approval_from_a_visible_conversation_opens_that_conversation(client, env):
    c = history.store().create_conversation("erin", "app", title="Films")
    row = ask_approval(ERIN, "Add the movie", conv=c["id"])
    it = _items(client)[f"ap:{row['id']}"]
    assert it["action"] == {"type": "open", "target": "conversation", "id": c["id"]}
    assert it["id"] == f"ap:{row['id']}" and it["kind"] == "approval"


def test_an_approval_without_a_conversation_keeps_the_approvals_target(client, env):
    row = ask_approval(ERIN, "Add the movie", conv="")
    assert _items(client)[f"ap:{row['id']}"]["action"] == {"type": "open", "target": "approvals", "id": row["id"]}


def test_an_unknown_or_foreign_conversation_is_never_named(client, env):
    foreign = history.store().create_conversation("cleo", "app", title="Cleo private")
    ghost = ask_approval(ERIN, "Ghost", i=1, conv="no-such-conversation")
    other = ask_approval(ERIN, "Foreign", i=2, conv=foreign["id"])
    its = _items(client)
    for row in (ghost, other):
        assert its[f"ap:{row['id']}"]["action"]["target"] == "approvals"
    assert foreign["id"] not in str(its)


def test_an_approval_in_an_archived_conversation_still_opens_it(client, env):
    st = history.store()
    c = st.create_conversation("erin", "app", title="Old")
    st.update_conversation(c["id"], {"archived": 1})
    assert not st.list_conversations("erin", ids=[c["id"]])        # archived: hidden from the default list
    row = ask_approval(ERIN, "Still waiting", conv=c["id"])
    assert _items(client)[f"ap:{row['id']}"]["action"]["id"] == c["id"]


# ── more sources: crew gates, Code sessions, bank consent, own integrations (2026-12-29) ──────────────────

def test_a_crew_gate_lists_for_its_owner_only_and_leaves_when_answered(env, monkeypatch):
    from assist import bgtasks
    from assist.crews import gate
    monkeypatch.setenv("CREWS", "1")
    monkeypatch.setenv("BGTASKS_STORE", str(env["tmp"] / "bg.sqlite"))
    row = bgtasks.insert_followed(ERIN, "ship it", bgtasks.ORIGIN_CREW, "running", None, {})
    key = (row["id"], "reviewer")
    gate._INFO[key] = {"slot": "reviewer", "since": NOW - 30, "crew_id": "c1", "crew_name": "Nova crew"}
    try:
        mine = view(ERIN)["items"]
        assert [i["kind"] for i in mine] == ["crew_gate"]
        assert mine[0]["id"] == f"cg:{row['id']}:reviewer"
        assert mine[0]["title"] == "Nova crew: reviewer is waiting for your review"
        assert mine[0]["action"] == {"type": "open", "target": "crew_run", "id": row["id"]}
        assert view(CLEO)["items"] == []                       # someone else's run is never listed
        monkeypatch.delenv("CREWS")
        assert view(ERIN)["items"] == []                       # crews off: no source
        monkeypatch.setenv("CREWS", "1")
    finally:
        gate._INFO.pop(key, None)
    assert view(ERIN)["items"] == []                           # answered or timed out: gone


def test_a_code_session_waiting_for_approval_lists_its_chat(env, monkeypatch):
    from assist.code import session_store
    monkeypatch.setenv("CODE_STORE", str(env["tmp"] / "code.sqlite"))
    assert view(ERIN)["items"] == [] and not (env["tmp"] / "code.sqlite").exists()   # looking never creates the store
    conv = history.store().create_conversation("erin", "app", title="Nova chat")["id"]
    session_store.insert("s1", ERIN, "direct", "/work/nova", "Fix the Nova importer", "m", None, "waiting_approval", conv)
    session_store.insert("s2", ERIN, "direct", "/work/luna", "Running one", "m", None, "running", None)
    session_store.insert("s3", CLEO, "direct", "/work/luna", "Cleo's session", "m", None, "waiting_approval", None)
    it = view(ERIN)["items"]
    assert [(i["kind"], i["id"]) for i in it] == [("code_waiting", "cw:s1")]
    assert it[0]["title"] == "Code session waiting for your approval: Fix the Nova importer"
    assert it[0]["action"]["target"] == "conversation" and it[0]["action"]["id"] == conv
    assert [i["id"] for i in view(CLEO)["items"]] == ["cw:s3"]
    assert view(CLEO)["items"][0]["action"] == {"type": "open", "target": "code_session", "id": "s3"}


def test_bank_consent_expiring_and_expired_only(env, monkeypatch):
    from assist.finance import view as fview
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    calls = []

    async def fake_call(p, path, params, **kw):
        calls.append(path)
        return {"connections": [
            {"ref": "aaaaaaaaaaaa", "bank": "Nova Bank", "consent": {"state": "expiring", "days_left": 5}},
            {"ref": "bbbbbbbbbbbb", "bank": "Luna Credit", "consent": {"state": "expired"}},
            {"ref": "cccccccccccc", "bank": "Fine Bank", "consent": {"state": "ok"}},
            {"ref": "dddddddddddd", "bank": "No state"}]}
    monkeypatch.setattr(fview, "_call", fake_call)
    v = view(ERIN, lg="en")
    got = {i["id"]: i for i in v["items"]}
    assert set(got) == {"bk:aaaaaaaaaaaa", "bk:bbbbbbbbbbbb"} and calls == ["native/connections"]
    assert got["bk:aaaaaaaaaaaa"]["title"] == "The consent for «Nova Bank» is about to expire"
    assert got["bk:bbbbbbbbbbbb"]["title"].endswith("has expired: link the bank again")
    assert got["bk:aaaaaaaaaaaa"]["action"]["target"] == "finance"
    monkeypatch.delenv("FINANCE_VIEW_ENABLED")
    assert view(ERIN)["items"] == []                            # finance off: no source, no call
    # a failing read says so, never «nothing waiting»
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")

    async def boom(*a, **k):
        raise RuntimeError("down")
    monkeypatch.setattr(fview, "_call", boom)
    assert view(ERIN)["degraded"] == ["bank"]


def test_own_integrations_needing_action_become_connector_items(env, monkeypatch):
    from assist import integrations

    async def fake_list(user_id=None, p=None):
        def it(id, name, kind, state, reason):
            return {"id": id, "name": name, "kind": kind, "state": state, "reason": reason}
        return {"items": [it("google", "Nova calendars", "personal", "needs_action", "needs_reauth"),
                          it("forge:3", "Luna forge token", "personal", "needs_action", "token_failed"),
                          it("notes", "Notes import", "personal", "needs_action", "ingest_error"),
                          it("paperless", "Server thing", "server", "needs_action", "missing_fields"),
                          it("tool:x", "A tool", "tool_server", "needs_action", "tool_error"),
                          it("github_connect", "GitHub", "personal", "connected", "registry")]}
    monkeypatch.setattr(integrations, "list_integrations", fake_list)
    it = {i["id"]: i for i in view(ERIN)["items"]}
    assert set(it) == {"cn:i-google", "cn:i-forge:3", "cn:i-notes"}
    assert all(i["kind"] == "connector" and i["severity"] == "warning" for i in it.values())
    assert it["cn:i-google"]["title"] == "«Nova calendars» needs to be reconnected"
    assert it["cn:i-notes"]["title"] == "«Notes import» is not updating: check the connection"


def test_push_rate_limit_per_item_for_a_day(env, monkeypatch):
    sent = []

    async def rec(uid, payload, channel=None, **kw):
        sent.append(payload["title"])
        return notify.DeliveryResult(user_id=uid, category="alert", requested="push", delivered=True, notification_id="n")
    monkeypatch.setattr(notify, "notify", rec)
    monkeypatch.setenv("NEEDS_YOU_PUSH", "1")
    needs_you._PUSHED.clear()
    bank = {"count": 1, "items": [{"id": "bk:aaaaaaaaaaaa", "kind": "bank_consent", "title": "Bank consent"}]}
    crew = {"count": 1, "items": [{"id": "cg:1:x", "kind": "crew_gate", "title": "Crew gate"}]}
    nothing = {"count": 0, "items": []}

    def run(v):
        return asyncio.run(needs_you.maybe_push(ERIN, v))
    assert run(nothing) is False                                # first sight records zero
    assert run(bank) is True and sent == ["Bank consent"]
    assert run(nothing) is False
    assert run(bank) is False and len(sent) == 1                # flapped back within a day: not again
    assert run(nothing) is False
    needs_you._PUSHED[("erin", "bk:aaaaaaaaaaaa")] -= 2 * needs_you.DAY
    assert run(bank) is True and len(sent) == 2                 # a day later it may
    assert run(nothing) is False
    assert run(crew) is False and len(sent) == 2                # crew gates and Code sessions notify at the source
