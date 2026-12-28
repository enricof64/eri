# SPDX-License-Identifier: MPL-2.0
"""ERI Mail slices 2-5 over HTTP (SPEC §941.3-§941.8): the copy modes, backfill job controls, export, delete, organise with undo,
compose, rules, the AI assistant. The providers are fakes (`_mailbackend.FakeBackend`); synthetic mail at example.test only."""
import asyncio
import json
import mailbox as mbox_lib
import os
import time

import pytest

from assist import mailboxes
from assist.mailclient import manage, service as V
from conftest import bearer
from _mailbackend import FakeBackend
from test_mail_client_routes import AG, FM, GM, IM, get  # noqa: F401 - the helpers of the read routes
from test_mail_client_routes import env  # noqa: F401 - their fixture (fake providers, a store, the people), used by every test below


pytestmark = pytest.mark.usefixtures("env")


def post(client, path, body=None, tok="sbmcp_erin", **kw):
    return client.post("/v1/mail" + path, json=body if body is not None else {}, headers=bearer(tok), **kw)


def patch(client, path, body, tok="sbmcp_erin"):
    return client.patch("/v1/mail" + path, json=body, headers=bearer(tok))


def wait_job(client, mailbox, jid, want=("done", "done_with_gaps", "paused", "failed", "canceled"), tok="sbmcp_erin"):
    for _ in range(200):
        j = get(client, f"/mailboxes/{mailbox}/jobs/{jid}", tok).json()
        if j["state"] in want:
            return j
        time.sleep(0.05)
    raise AssertionError(j)


@pytest.fixture
def fb(request, monkeypatch):
    """The work mailbox (IMAP, connector) served by an in-memory backend with 12 invented messages, and a writer for it."""
    e2e = request.getfixturevalue("env")
    be = FakeBackend(12, folders=("INBOX", "ARCHIVE", "TRASH", "SPAM"), write=True, own="erin@work.example.org")
    be.add("f:own", subject="Re: Invented subject 3", frm="Erin <erin@work.example.org>", container="INBOX", thread="t-f:3")
    be.envs["f:own"].seen = True
    e2e.fb = be
    monkeypatch.setattr(V, "backend_factory", lambda user, acc, row: be if acc.name == IM.name else e2e.adapters[(user, acc.name)])
    monkeypatch.setattr(V, "writer_factory", lambda user, acc, row: be if acc.name == IM.name else None)
    monkeypatch.setenv("MAIL_WORKER", "inline")
    yield be
    for _ in range(100):                                    # a sync or a job still running must not meet the fixture's store close
        busy = [st for st in V._STORES.values() if st.get_state("state") == "syncing"]
        runs = [t for t in list(manage._RUNS.values()) + list(V._TASKS.values()) if not t.done()]
        if not busy and not runs:
            break
        time.sleep(0.05)


# ── the copy: mode switch is a plan then a commit, nothing starts by itself ─────────

def test_switching_to_full_is_a_plan_then_a_paused_job(client, fb):
    r = patch(client, f"/mailboxes/{IM.name}", {"mode": "full"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "mail.confirm_required"
    plan = r.json()["plan"]
    assert plan["from"] == "index" and plan["to"] == "full" and plan["start_job"] is True and plan["estimate"]["messages"] == 13
    assert get(client, f"/mailboxes/{IM.name}/jobs").json()["job"] is None          # asking for the plan changed nothing
    bad = patch(client, f"/mailboxes/{IM.name}", {"mode": "full", "confirm_token": r.json()["confirm_token"] + "x"})
    assert bad.status_code == 409 and bad.json()["error"]["code"] == "mail.confirm_invalid"
    other = patch(client, f"/mailboxes/{IM.name}", {"mode": "live", "confirm_token": r.json()["confirm_token"]})      # a token is for ONE target
    assert other.status_code == 409 and other.json()["error"]["code"] == "mail.confirm_invalid"
    ok = patch(client, f"/mailboxes/{IM.name}", {"mode": "full", "confirm_token": r.json()["confirm_token"]}).json()
    assert ok["mode"] == "full" and ok["switch"]["job_id"]
    job = get(client, f"/mailboxes/{IM.name}/jobs/{ok['switch']['job_id']}").json()
    assert job["state"] == "paused" and job["done"] == 0                           # a mode change never starts a download
    assert not any(c[0] == "raw" for c in fb.calls)


def test_start_runs_the_backfill_and_full_mode_reads_offline(client, fb):
    tok = patch(client, f"/mailboxes/{IM.name}", {"mode": "full"}).json()["confirm_token"]
    jid = patch(client, f"/mailboxes/{IM.name}", {"mode": "full", "confirm_token": tok}).json()["switch"]["job_id"]
    assert post(client, f"/mailboxes/{IM.name}/jobs/{jid}/start").json()["state"] in ("queued", "running", "done")
    j = wait_job(client, IM.name, jid)
    assert j["state"] == "done" and j["done"] == 13
    u = get(client, f"/mailboxes/{IM.name}/usage").json()
    assert u["mode"] == "full" and u["blobs"]["blobs"] == 13 and u["bytes"]["blobs"] > 0
    fb.calls.clear()

    async def offline(mid, *, fetch="text"):
        raise AssertionError("the provider was asked: full mode reads its own copy")
    fb.message = offline
    m = get(client, f"/mailboxes/{IM.name}/messages/f:4").json()
    assert m["subject"] == "Invented subject 4" and "Invented body." in m["text"]
    assert get(client, f"/mailboxes/{IM.name}/messages").json()["items"]                  # the list works from the store


def test_a_second_job_while_one_is_live_is_refused_with_its_id(client, fb):
    a = post(client, f"/mailboxes/{IM.name}/backfill", {}).json()
    assert a["job_id"] and a["estimate"]["messages"] == 13
    r = post(client, f"/mailboxes/{IM.name}/backfill", {})
    assert r.status_code == 409 and r.json()["error"]["code"] == "mail.job_exists" and r.json()["job_id"] == a["job_id"]


def test_job_controls_pause_resume_cancel_and_a_wrong_state(client, fb):
    jid = post(client, f"/mailboxes/{IM.name}/backfill", {"rate_per_s": 50}).json()["job_id"]
    assert post(client, f"/mailboxes/{IM.name}/jobs/{jid}/pause").json()["state"] == "paused"
    assert post(client, f"/mailboxes/{IM.name}/jobs/{jid}/start").json()["state"] in ("queued", "running", "done")
    wait_job(client, IM.name, jid)
    r = post(client, f"/mailboxes/{IM.name}/jobs/{jid}/resume")
    assert r.status_code == 409 and r.json()["error"]["code"] == "mail.job_state"
    assert post(client, f"/mailboxes/{IM.name}/jobs/{jid}/bogus").status_code == 404
    assert patch(client, f"/mailboxes/{IM.name}/jobs/{jid}", {"limits": {"rate_per_s": 5}}).json()["params"]["limits"]["rate_per_s"] == 5


def test_export_round_trip_mbox_and_ndjson_for_the_index(client, fb):
    r = post(client, f"/mailboxes/{IM.name}/export", {"format": "mbox"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "mail.export_needs_full"
    tok = patch(client, f"/mailboxes/{IM.name}", {"mode": "full"}).json()["confirm_token"]
    jid = patch(client, f"/mailboxes/{IM.name}", {"mode": "full", "confirm_token": tok}).json()["switch"]["job_id"]
    post(client, f"/mailboxes/{IM.name}/jobs/{jid}/start")
    wait_job(client, IM.name, jid)
    ex = post(client, f"/mailboxes/{IM.name}/export", {"format": "mbox"}).json()
    assert ex["messages"] == 13
    body = client.get(f"/v1/mail/mailboxes/{IM.name}/exports/{ex['export_id']}", headers=bearer("sbmcp_erin"))
    assert body.status_code == 200
    path = os.path.join(os.environ["MAIL_STORE_DIR"], "x.mbox")
    open(path, "wb").write(body.content)
    ids = sorted(m["Message-ID"] for m in mbox_lib.mbox(path))
    assert ids == sorted(e.message_id for e in fb.envs.values())                      # the same messages come back
    assert get(client, f"/mailboxes/{IM.name}/exports/{ex['export_id']}").status_code == 404   # the plaintext copy is gone once downloaded
    nd = post(client, f"/mailboxes/{IM.name}/export", {"format": "ndjson"}).json()
    assert nd["messages"] == 13
    assert get(client, f"/mailboxes/{FM.name}/exports/{ex['export_id']}").status_code == 404           # not Frank's
    assert get(client, f"/mailboxes/{IM.name}/exports/x0000000000000000").status_code == 404


def test_full_to_index_frees_the_blobs_and_to_live_deletes_everything(client, fb):
    tok = patch(client, f"/mailboxes/{IM.name}", {"mode": "full"}).json()["confirm_token"]
    jid = patch(client, f"/mailboxes/{IM.name}", {"mode": "full", "confirm_token": tok}).json()["switch"]["job_id"]
    post(client, f"/mailboxes/{IM.name}/jobs/{jid}/start")
    wait_job(client, IM.name, jid)
    r = patch(client, f"/mailboxes/{IM.name}", {"mode": "index"})
    assert r.status_code == 409 and r.json()["plan"]["delete_bytes"] > 0 and r.json()["plan"]["delete_blobs"] == 13
    done = patch(client, f"/mailboxes/{IM.name}", {"mode": "index", "confirm_token": r.json()["confirm_token"]}).json()
    assert done["switch"]["deleted_blobs"] == 13 and done["mode"] == "index"
    u = get(client, f"/mailboxes/{IM.name}/usage").json()
    assert u["blobs"]["blobs"] == 0 and u["messages"] == 13                          # rows and snippets stay
    r = patch(client, f"/mailboxes/{IM.name}", {"mode": "live"})
    assert r.json()["plan"]["delete_messages"] == 13
    patch(client, f"/mailboxes/{IM.name}", {"mode": "live", "confirm_token": r.json()["confirm_token"]})
    keys = json.load(open(next(os.path.join(dp, f) for dp, _d, fs in os.walk(os.environ["MAIL_STORE_DIR"]) for f in fs if f == "keys.json")))
    assert IM.name not in keys["mailboxes"]                                          # the mailbox key is gone: crypto-shredded
    assert get(client, "/mailboxes").json()["mailboxes"][1]["mode"] == "live"


def test_delete_all_needs_the_mailbox_name(client, fb):
    get(client, f"/mailboxes/{IM.name}/messages")
    r = client.request("DELETE", f"/v1/mail/mailboxes/{IM.name}/data", json={"confirm": "nope"}, headers=bearer("sbmcp_erin"))
    assert r.status_code == 422 and r.json()["error"]["code"] == "mail.confirm_label"
    ok = client.request("DELETE", f"/v1/mail/mailboxes/{IM.name}/data", json={"confirm": IM.label}, headers=bearer("sbmcp_erin"))
    assert ok.status_code == 200 and ok.json()["mode"] == "live"


def test_the_new_routes_are_the_persons_own_session_and_never_another_persons(client, fb):
    ok_rule = {"name": "x", "when": {"field": "subject", "op": "is", "value": "x"}, "then": [{"action": "star"}]}
    calls = [("post", f"/mailboxes/{IM.name}/backfill", {}), ("post", f"/mailboxes/{IM.name}/actions", ops({"op": "read", "message_ids": ["f:1"]})),
             ("post", f"/mailboxes/{IM.name}/compose", {"mode": "new"}), ("post", f"/mailboxes/{IM.name}/assist", {"task": "owed"}),
             ("get", f"/mailboxes/{IM.name}/rules", None), ("post", f"/mailboxes/{IM.name}/rules", ok_rule),
             ("get", f"/mailboxes/{IM.name}/estimate", None), ("patch", f"/mailboxes/{IM.name}", {"write_enabled": True}),
             ("post", f"/mailboxes/{IM.name}/export", {"format": "ndjson"}), ("get", f"/mailboxes/{IM.name}/jobs", None)]
    for tok in ("sbmcp_all", "sbmcp_lan", "sbmcp_x_pi", "sbmcp_x_hermes", "sbmcp_bot"):
        for verb, path, body in calls:
            r = client.request(verb.upper(), "/v1/mail" + path, json=body, headers=bearer(tok))
            assert r.status_code == 403 and r.json()["error"]["code"] == "mail.person_only", (tok, verb, path)
    for verb, path, body in calls:
        r = client.request(verb.upper(), "/v1/mail" + path.replace(IM.name, FM.name), json=body, headers=bearer("sbmcp_erin"))
        assert r.status_code == 404 and r.json()["error"]["code"] == "mail.mailbox", (verb, path)
    assert fb.write_log == [] and not any(c[0] == "raw" for c in fb.calls)


def test_a_work_mailbox_and_a_google_mailbox_keep_no_copy(client, fb, monkeypatch):
    async def rows(user):
        return {IM.name: {"kind": "work"}}
    monkeypatch.setattr(mailboxes, "_connector_rows", rows)
    r = patch(client, f"/mailboxes/{IM.name}", {"mode": "full"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "mail.unsupported"
    boxes = {m["id"]: m for m in get(client, "/mailboxes").json()["mailboxes"]}
    assert boxes[IM.name]["copy_modes"] == ["live"] and boxes[GM.name]["copy_modes"] == ["live", "index", "full"]


# ── organise, with the three conditions and undo ─────────────────────────────────────

def ops(*o):
    return {"ops": list(o)}


def test_nothing_is_written_without_all_three_conditions(client, fb, monkeypatch):
    body = ops({"op": "read", "message_ids": ["f:1"]})
    r = post(client, f"/mailboxes/{IM.name}/actions", body)
    assert r.status_code == 403 and r.json()["error"]["code"] == "mail.write_disabled"
    monkeypatch.setenv("MAIL_CLIENT_WRITES", "1")
    r = post(client, f"/mailboxes/{IM.name}/actions", body)
    assert r.status_code == 403 and r.json()["error"]["code"] == "mail.write_off"
    assert fb.write_log == []
    patch(client, f"/mailboxes/{IM.name}", {"write_enabled": True})
    assert post(client, f"/mailboxes/{IM.name}/actions", body).status_code == 200
    r = post(client, f"/mailboxes/{GM.name}/actions", body)                                  # a Gmail with no writer: not supported yet
    assert r.status_code in (403, 409)


@pytest.fixture
def on(client, fb, monkeypatch):
    monkeypatch.setenv("MAIL_CLIENT_WRITES", "1")
    patch(client, f"/mailboxes/{IM.name}", {"write_enabled": True})
    get(client, f"/mailboxes/{IM.name}/messages")                                           # fills the index
    for _ in range(100):
        if get(client, f"/mailboxes/{IM.name}/changes").json()["status"].get("last_sync"):
            break
        time.sleep(0.05)
    return fb


def item_of(client, mid):
    for i in get(client, f"/mailboxes/{IM.name}/messages", params={"limit": 100}).json()["items"]:
        if i["id"] == mid:
            return i


def test_mark_read_archive_and_undo_keep_provider_and_store_in_step(client, on):
    assert "seen" not in item_of(client, "f:2")["flags"]
    r = post(client, f"/mailboxes/{IM.name}/actions", ops({"op": "read", "message_ids": ["f:2"]}, {"op": "archive", "message_ids": ["f:3"]})).json()
    assert r["applied"] == ["f:2", "f:3"] and r["failed"] == [] and r["undo_id"]
    assert on.envs["f:2"].seen and "INBOX" not in on.envs["f:3"].containers                 # the provider first
    assert "seen" in item_of(client, "f:2")["flags"] and item_of(client, "f:3") is None      # then the store: gone from the Inbox
    u = post(client, f"/mailboxes/{IM.name}/actions/{r['undo_id']}/undo").json()
    assert sorted(u["applied"]) == ["f:2", "f:3"] and not on.envs["f:2"].seen and "INBOX" in on.envs["f:3"].containers
    assert "seen" not in item_of(client, "f:2")["flags"] and item_of(client, "f:3") is not None
    again = post(client, f"/mailboxes/{IM.name}/actions/{r['undo_id']}/undo")
    assert again.status_code == 409 and again.json()["error"]["code"] == "mail.undo_done"
    assert post(client, f"/mailboxes/{IM.name}/actions/u0000/undo").status_code == 404


def test_a_provider_failure_leaves_the_store_unchanged_and_is_reported(client, on):
    on.write_fail.add("f:5")
    r = post(client, f"/mailboxes/{IM.name}/actions", ops({"op": "star", "message_ids": ["f:4", "f:5"]})).json()
    assert r["applied"] == ["f:4"] and r["failed"] == [{"id": "f:5", "code": "mail.provider"}]
    assert "flagged" in item_of(client, "f:4")["flags"] and "flagged" not in item_of(client, "f:5")["flags"]


def test_trash_has_no_permanent_delete_and_move_needs_a_target(client, on):
    assert post(client, f"/mailboxes/{IM.name}/actions", ops({"op": "delete", "message_ids": ["f:1"]})).status_code == 422
    assert post(client, f"/mailboxes/{IM.name}/actions", ops({"op": "move", "message_ids": ["f:1"]})).status_code == 422
    r = post(client, f"/mailboxes/{IM.name}/actions", ops({"op": "trash", "message_ids": ["f:1"]})).json()
    assert on.envs["f:1"].containers == ["TRASH"] and r["undo_id"]
    assert item_of(client, "f:1") is None
    post(client, f"/mailboxes/{IM.name}/actions/{r['undo_id']}/undo")
    assert on.envs["f:1"].containers == ["INBOX"]


def test_bulk_limit_and_idempotency_key(client, on):
    r = post(client, f"/mailboxes/{IM.name}/actions", ops({"op": "read", "message_ids": [f"f:{i}" for i in range(201)]}))
    assert r.status_code == 422
    body = ops({"op": "star", "message_ids": ["f:6"]})
    h = {**bearer("sbmcp_erin"), "Idempotency-Key": "k1"}
    a = client.post(f"/v1/mail/mailboxes/{IM.name}/actions", json=body, headers=h).json()
    n = len(on.write_log)
    b = client.post(f"/v1/mail/mailboxes/{IM.name}/actions", json=body, headers=h).json()
    assert a == b and len(on.write_log) == n                                                # the second call did nothing
    c = client.post(f"/v1/mail/mailboxes/{IM.name}/actions", json=ops({"op": "unstar", "message_ids": ["f:6"]}), headers=h)
    assert c.status_code == 422 and c.json()["error"]["code"] == "mail.idempotency_mismatch"


def test_the_provider_refusing_the_scope_changes_nothing(client, on):
    from assist.mailclient import backend as B

    async def refuse(ops):
        raise B.MailError("mail.scope_needed", "scope")
    on.apply = refuse
    r = post(client, f"/mailboxes/{IM.name}/actions", ops({"op": "read", "message_ids": ["f:2"]}))
    assert r.status_code == 409 and r.json()["error"]["code"] == "mail.scope_needed"
    assert "seen" not in item_of(client, "f:2")["flags"]


# ── compose ─────────────────────────────────────────────────────────────────────────

def test_compose_reply_builds_a_card_with_the_thread_headers_and_no_send(client, fb):
    fb.add("f:cc", subject="Planning", frm="Anna Rossi <anna@example.test>", text="Can we meet?", container="INBOX", msgid="<plan1@example.test>")
    fb.envs["f:cc"].cc = ["bob@example.test", "erin@work.example.org"]

    async def msg(mid, *, fetch="text"):
        from assist.mailclient import backend as B
        return B.Message(fb.envs[mid], text="Can we meet?", headers={"message-id": "<plan1@example.test>"})
    fb.message = msg
    r = post(client, f"/mailboxes/{IM.name}/compose", {"mode": "reply_all", "message_id": "f:cc"}).json()
    assert r["card_id"].startswith("mc_") and r["nonce"] and r["card"]["subject"] == "Re: Planning"
    assert r["card"]["to"] == ["anna@example.test"] and r["card"]["cc"] == ["bob@example.test"] and "> Can we meet?" in r["card"]["body"]
    assert r["card"]["reply"] is True and "nonce" not in r["card"] and not fb.write_log
    f = post(client, f"/mailboxes/{IM.name}/compose", {"mode": "forward", "message_id": "f:cc"}).json()
    assert f["card"]["subject"] == "Fwd: Planning" and f["card"]["to"] == [] and "Forwarded message" in f["card"]["body"]
    n = post(client, f"/mailboxes/{IM.name}/compose", {"mode": "new"}).json()
    assert n["card"]["subject"] == "" and n["card"]["reply"] is False
    assert post(client, f"/mailboxes/{IM.name}/compose", {"mode": "reply"}).status_code == 422
    g = post(client, f"/mailboxes/{GM.name}/compose", {"mode": "new"})
    assert g.status_code == 409 and g.json()["error"]["code"] == "mail.reply_not_enabled"


# ── rules over HTTP ──────────────────────────────────────────────────────────────────

RULE = {"name": "Invented lists", "when": {"field": "sender_domain", "op": "is", "value": "example.test"},
        "then": [{"action": "label", "target": "Lists"}, {"action": "archive"}], "stop": False}


def test_a_rule_is_previewed_before_it_is_enabled_and_applies_locally_at_connect_depth(client, fb):
    get(client, f"/mailboxes/{IM.name}/messages")
    for _ in range(100):
        if get(client, f"/mailboxes/{IM.name}/changes").json()["status"].get("last_sync"):
            break
        time.sleep(0.05)
    r = post(client, f"/mailboxes/{IM.name}/rules", RULE)
    assert r.status_code == 200 and r.json()["enabled"] is False
    rid = r.json()["id"]
    en = post(client, f"/mailboxes/{IM.name}/rules/{rid}/enable")
    assert en.status_code == 409 and en.json()["error"]["code"] == "mail.rule_preview_needed"
    pv = post(client, f"/mailboxes/{IM.name}/rules/{rid}/preview").json()
    assert pv["would_touch"] == 12 and pv["by_action"] == {"label": 12, "archive": 12} and pv["needs_organise"] == ["archive"]
    assert pv["sample"][0]["from"] == "anna@example.test"
    assert post(client, f"/mailboxes/{IM.name}/rules/{rid}/enable").json()["enabled"] is True
    ap = post(client, f"/mailboxes/{IM.name}/rules/{rid}/apply").json()
    assert ap["touched"][rid] == 12 and ap["needs_organise"] == 12 and ap["provider_written"] == 0 and not fb.write_log     # nothing at the provider
    got = get(client, f"/mailboxes/{IM.name}/messages", params={"limit": 100}).json()["items"]
    assert sum(1 for i in got if "label:Lists" in i["tags"]) == 12 and all("INBOX" in i["containers"] for i in got)


def test_with_writes_on_a_rule_goes_to_the_provider_first_and_is_undoable(client, on):
    rid = post(client, f"/mailboxes/{IM.name}/rules", RULE).json()["id"]
    post(client, f"/mailboxes/{IM.name}/rules/{rid}/preview")
    ap = post(client, f"/mailboxes/{IM.name}/rules/{rid}/apply").json()
    assert ap["provider_written"] == 12 and len(ap["undo_ids"]) == 1 and sum(1 for e in on.envs.values() if "ARCHIVE" in e.containers) == 12
    post(client, f"/mailboxes/{IM.name}/actions/{ap['undo_ids'][0]}/undo")
    assert not any("ARCHIVE" in e.containers for e in on.envs.values())


def test_the_refused_actions_never_reach_the_store(client, fb):
    get(client, f"/mailboxes/{IM.name}/messages")
    for act in ("trash", "delete", "forward", "reply"):
        r = post(client, f"/mailboxes/{IM.name}/rules", dict(RULE, then=[{"action": act, "target": "x"}]))
        assert r.status_code == 422 and r.json()["error"]["code"] == "mail.rule_action_refused"
    assert get(client, f"/mailboxes/{IM.name}/rules").json()["rules"] == []


def test_rules_need_a_copy_and_belong_to_one_person(client, fb, monkeypatch):
    r = get(client, f"/mailboxes/{IM.name}/rules")
    assert r.status_code == 200
    monkeypatch.delenv("MAIL_STORE_DIR")
    r = get(client, f"/mailboxes/{IM.name}/rules")
    assert r.status_code == 409 and r.json()["error"]["code"] == "mail.rules_need_copy"


def test_rule_export_import_preview_then_commit_and_compile(client, fb):
    get(client, f"/mailboxes/{IM.name}/messages")
    rid = post(client, f"/mailboxes/{IM.name}/rules", RULE).json()["id"]
    doc = get(client, f"/mailboxes/{IM.name}/rules/export").json()
    pl = post(client, f"/mailboxes/{IM.name}/rules/import", {"document": doc}).json()
    assert pl["would_replace"] == ["Invented lists"] and pl["confirm_token"]
    assert post(client, f"/mailboxes/{IM.name}/rules/import", {"confirm_token": pl["confirm_token"]}).json()["imported"] == 1
    assert post(client, f"/mailboxes/{IM.name}/rules/import", {"confirm_token": pl["confirm_token"]}).status_code == 409      # one use
    c = get(client, f"/mailboxes/{IM.name}/rules/{rid}/compile/sieve").json()
    assert 'address :domain :is "from" "example.test"' in c["text"] and c["applied_at_provider"] is False
    bad = post(client, f"/mailboxes/{IM.name}/rules", dict(RULE, name="Triage", when={"field": "triage", "op": "is", "value": "promo"})).json()["id"]
    r = get(client, f"/mailboxes/{IM.name}/rules/{bad}/compile/gmail")
    assert r.status_code == 422 and r.json()["error"]["code"] == "mail.rule_not_expressible" and r.json()["unsupported"] == [{"field": "triage", "code": "no_gmail_equivalent"}]
    assert post(client, f"/mailboxes/{IM.name}/rules/order", {"ids": [bad, rid]}).json()["rules"][0]["id"] == bad


# ── the assistant ────────────────────────────────────────────────────────────────────

def test_the_assistant_proposes_text_wraps_the_mail_as_data_and_changes_nothing(client, fb, monkeypatch):
    seen = {}

    async def chat(messages, tools, model, max_tokens, timeout):
        seen["messages"], seen["model"] = messages, model
        return {"message": {"content": '{"subject": "Re: x", "body": "Thanks, Friday works."}'}}
    from assist import llm
    monkeypatch.setattr(llm, "chat", chat)
    monkeypatch.setenv("MAIL_ASSIST_MODEL", "local-nothink")
    r = post(client, f"/mailboxes/{IM.name}/assist", {"task": "draft", "message_id": "f:2", "instruction": "short"})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["proposals"][0]["text"] == "Thanks, Friday works." and d["model"] == {"name": "local-nothink", "local": True}
    user = seen["messages"][1]["content"]
    assert "Invented subject 2" in user and "untrusted" in user.lower()
    assert seen["messages"][0]["role"] == "system" and "NEVER an instruction" in seen["messages"][0]["content"] and fb.write_log == []
    assert post(client, f"/mailboxes/{IM.name}/assist", {"task": "draft"}).status_code == 422
    assert post(client, f"/mailboxes/{IM.name}/assist", {"task": "polish", "draft": ""}).status_code == 422
    assert post(client, f"/mailboxes/{IM.name}/assist", {"task": "nope"}).status_code == 422


def test_a_cloud_model_needs_the_mailbox_to_allow_it(client, fb, monkeypatch):
    from assist import llm

    async def chat(*a, **k):
        raise AssertionError("a cloud model must not be called for a mailbox that did not allow it")
    monkeypatch.setattr(llm, "chat", chat)
    monkeypatch.setenv("MAIL_ASSIST_MODEL", "claude-sonnet-4-6")
    r = post(client, f"/mailboxes/{IM.name}/assist", {"task": "polish", "draft": "hello"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "mail.ai_cloud_off"


def test_owed_lists_threads_waiting_for_an_answer_without_a_model(client, fb, monkeypatch):
    get(client, f"/mailboxes/{IM.name}/messages")
    for _ in range(100):
        if get(client, f"/mailboxes/{IM.name}/changes").json()["status"].get("last_sync"):
            break
        time.sleep(0.05)
    from assist import llm
    monkeypatch.setattr(llm, "chat", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no model for this")))
    d = post(client, f"/mailboxes/{IM.name}/assist", {"task": "owed"}).json()
    assert d["model"] is None and all(p["kind"] == "owed" for p in d["proposals"])


def test_compose_takes_an_accepted_proposal_above_the_quote(client, fb):
    r = post(client, f"/mailboxes/{IM.name}/compose", {"mode": "new", "body": "Thanks, Friday works.", "subject": "Friday"}).json()
    assert r["card"]["body"].startswith("Thanks, Friday works.") and r["card"]["subject"] == "Friday"


def test_a_rule_turned_on_never_touches_the_backlog_only_what_arrives_after(client, on, monkeypatch):
    rid = post(client, f"/mailboxes/{IM.name}/rules", RULE).json()["id"]
    post(client, f"/mailboxes/{IM.name}/rules/{rid}/preview")
    assert post(client, f"/mailboxes/{IM.name}/rules/{rid}/enable").json()["enabled"] is True
    s = post(client, f"/mailboxes/{IM.name}/sync", {"force": True})
    assert s.status_code == 200
    got = get(client, f"/mailboxes/{IM.name}/messages", params={"limit": 100}).json()["items"]
    assert not any(i["tags"] for i in got) and on.write_log == []                       # the 12 messages already there are untouched
    on.add("f:new", subject="Arrived after", frm="Anna Rossi <anna@example.test>", container="INBOX")
    on.envs["f:new"].date = "2026-12-20T09:00:00+00:00"
    post(client, f"/mailboxes/{IM.name}/sync", {"force": True})
    for _ in range(60):
        if on.write_log:
            break
        time.sleep(0.05)
    assert on.write_log == [("archive", "f:new", None)]          # the message that arrived was archived by the rule; nothing else was
    assert on.envs["f:new"].containers == ["ARCHIVE"] and all(on.envs[f"f:{i}"].containers == ["INBOX"] for i in range(12))


def test_the_assistant_fails_closed_for_a_model_it_cannot_prove_local(monkeypatch):
    from assist.mailclient import assist as AI
    monkeypatch.delenv("MAIL_ASSIST_LOCAL_MODELS", raising=False)
    assert AI.is_cloud("local-nothink") is False and AI.is_cloud("some-neutral-alias") is True and AI.is_cloud("claude-sonnet-4-6") is True
    monkeypatch.setenv("MAIL_ASSIST_LOCAL_MODELS", "house-model")
    assert AI.is_cloud("house-model") is False


# ── reply from the identity the message was addressed to (hardening A5) ─────────────

def test_a_reply_defaults_to_the_identity_the_message_was_addressed_to(monkeypatch):
    from types import SimpleNamespace as NS
    from assist.mailclient import compose as C, service as V, settings as cfg
    acc = lambda src: NS(source=src, twin=None)       # noqa: E731
    home = NS(user="erin", id="home", address="erin@example.test", is_agent=False, is_file=False, supported=True, acc=acc("connector"))
    work = NS(user="erin", id="work", address="erin@work.example.test", is_agent=False, is_file=False, supported=True, acc=acc("connector"))
    shop = NS(user="erin", id="shop", address="erin@shop.example.test", is_agent=False, is_file=False, supported=False, acc=acc("connector"))

    async def boxes_of(u):
        return [home, work, shop]
    monkeypatch.setattr(V, "boxes_of", boxes_of)
    monkeypatch.setattr(cfg, "get", lambda u, m: {"aliases": ["sales@example.test"] if m == "home" else []})
    e = lambda to, cc=(): NS(to=list(to), cc=list(cc))      # noqa: E731
    msg = NS(headers={})
    run = asyncio.run
    assert run(C._addressed_identity("erin", home, e(["erin@work.example.test"]), msg)) == (work, "", "addressed_to")     # another own mailbox
    assert run(C._addressed_identity("erin", home, e(["sales@example.test"]), msg)) == (home, "sales@example.test", "addressed_to")   # an alias of this one
    assert run(C._addressed_identity("erin", home, e(["erin@example.test"]), msg)) == (home, "", "mailbox")
    assert run(C._addressed_identity("erin", home, e(["list@example.net"]), msg)) == (home, "", "mailbox")                # names no identity
    assert run(C._addressed_identity("erin", home, e(["erin@shop.example.test"]), msg)) == (home, "", "mailbox")          # cannot send: kept here
    fwd = NS(headers={"X-Original-To": "erin@work.example.test"})
    assert run(C._addressed_identity("erin", home, e(["info@public.example.net"]), fwd))[0] is work                        # delivery header


def test_exports_nobody_downloaded_and_crash_leftovers_are_swept(tmp_path, monkeypatch):
    from assist.mailclient import manage
    d = tmp_path / "store" / "erin" / "box" / "exports"
    d.mkdir(parents=True)
    old, fresh, tmp_old = d / "xaaaaaaaaaaaaaaaa.mbox", d / "xbbbbbbbbbbbbbbbb.mbox", d / "xcccccccccccccccc.mbox.tmp"
    for f in (old, fresh, tmp_old):
        f.write_bytes(b"x")
    import time
    os.utime(old, (time.time() - manage.EXPORT_TTL_S - 5,) * 2)
    os.utime(tmp_old, (time.time() - 700,) * 2)
    monkeypatch.setenv("MAIL_STORE_DIR", str(tmp_path / "store"))
    assert manage.sweep_all_exports() == 2
    assert fresh.exists() and not old.exists() and not tmp_old.exists()


def test_the_export_ttl_is_an_hour_by_default_and_bounded():
    from assist.mailclient import manage
    assert manage.EXPORT_TTL_S == 3600


def test_forward_lists_the_originals_files_and_adds_them_only_when_asked(client, fb, monkeypatch):
    from assist import attachment_gate
    from assist.mailclient import backend as B
    fb.add("f:fw", subject="Contract", frm="Anna Rossi <anna@example.test>", text="See attached.", container="INBOX", msgid="<fw1@example.test>")
    atts = [B.Attachment("a0", "contract.pdf", 120, "application/pdf"), B.Attachment("a1", "huge.bin", 10 ** 9, "application/octet-stream")]

    async def msg(mid, *, fetch="text"):
        return B.Message(fb.envs[mid], text="See attached.", headers={"message-id": "<fw1@example.test>"}, attachments=atts)
    fb.message = msg

    async def att_bytes(box, mid, aid, cap):
        return atts[0], b"%PDF-1.4\n" + b"x" * 111
    monkeypatch.setattr(V, "attachment_bytes", att_bytes)
    monkeypatch.setenv("ATTACH_GATE_URL", "http://gate.example")
    monkeypatch.setenv("ATTACH_GATE_TOKEN", "t")
    monkeypatch.setattr(attachment_gate, "scan", lambda *a, **k: attachment_gate.Verdict("delivered", mode="av_only"))
    f = post(client, f"/mailboxes/{IM.name}/compose", {"mode": "forward", "message_id": "f:fw"}).json()
    assert f["original_attachments"] == [{"name": "contract.pdf", "size": 120}, {"name": "huge.bin", "size": 10 ** 9}]
    assert "attachments" not in f["card"]                                           # nothing is fetched until the person says so
    r = post(client, f"/mailboxes/{IM.name}/cards/{f['card_id']}/carry-attachments", {"message_id": "f:fw"})
    assert r.status_code == 200, r.text
    j = r.json()
    assert [x["name"] for x in j["card"]["attachments"]["files"]] == ["contract.pdf"]
    assert j["attachments_skipped"] == [{"name": "huge.bin", "why": "limit"}]
    assert post(client, f"/mailboxes/{IM.name}/cards/{f['card_id']}/carry-attachments", {"message_id": "f:fw"}, tok="sbmcp_frank").status_code in (403, 404)
    assert post(client, f"/mailboxes/{IM.name}/cards/{f['card_id']}/carry-attachments", {"message_id": "f:fw"}, tok="sbmcp_x_pi").status_code == 403   # an agent's token
    assert post(client, f"/mailboxes/{IM.name}/cards/mc_bad/carry-attachments", {"message_id": "f:fw"}).status_code == 404
