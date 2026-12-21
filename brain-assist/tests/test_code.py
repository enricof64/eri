# SPDX-License-Identifier: MPL-2.0
"""ERI Code in brain-assist (SPEC §25) with a fake code-runner.

The runner is an httpx MockTransport route (`fake.routes`), notifications are
recorded by a fake `notify`, approvals use the real store and endpoint.
"""
import asyncio
import json
import time

import httpx
import pytest

from assist import approvals, model_registry, notify
from assist.code import service as svc
from assist.history import service as history

from conftest import bearer

APP = bearer("sbmcp_app")


class FakeNotify:
    def __init__(self):
        self.sent = []

    async def __call__(self, user_id, payload, channel=None, *, category=None, source=None, app=None):
        self.sent.append({"user": user_id, "payload": payload, "category": category, "source": source})
        return notify.DeliveryResult(user_id=user_id, category=category or "job", requested="push",
                                     delivered=True, notification_id="n1")


class FakeRunner:
    def __init__(self, fake):
        self.calls = []
        self.events = []
        self.sessions = {}
        self.file_calls = []
        self.file_store = {}
        for method, path in (("GET", "/projects"), ("POST", "/sessions")):
            fake.routes[f"{method} runner{path}"] = self.handle
        self.fake = fake

    def route(self, method, path):
        self.fake.routes[f"{method} runner{path}"] = self.handle

    def handle(self, req: httpx.Request):
        body = None
        if req.content:
            try:
                body = json.loads(req.content)          # file uploads are raw bytes
            except ValueError:
                pass
        self.calls.append((req.method, req.url.path, body))
        assert req.headers["authorization"] == "Bearer rt"
        p = req.url.path
        if p == "/projects":
            return httpx.Response(200, json={"root": "/projects", "results": [
                {"path": "second-brain", "git": True, "kind": "repo", "branch": "main"}]})
        if p == "/sessions" and req.method == "POST":
            sid = body["id"]
            live = {"id": sid, "status": "queued", "mode": body["mode"], "branch": f"eri/code/x-{sid[:8]}",
                    "repo": body.get("path")}
            self.sessions[sid] = live
            for suffix, method in (("", "GET"), ("/message", "POST"), ("/abort", "POST"), ("/diff", "GET"),
                                   ("/check", "POST"), ("/compact", "POST"),
                                   ("/finish", "POST"), ("/events", "GET"), ("/files", "POST"), ("", "DELETE")):
                self.route(method, f"/sessions/{sid}{suffix}")
            return httpx.Response(200, json=live)
        sid = p.split("/")[2]
        if "/shared" in p:
            if p.endswith("/shared"):
                return httpx.Response(200, json={"files": []})
            data = self.file_store.get(p)
            if data is None:
                return httpx.Response(404, json={"error": {"code": "share.missing", "message": "no such shared file"}})
            return httpx.Response(200, content=data[0], headers={
                "content-type": data[1], "content-disposition": 'attachment; filename="app.apk"',
                "x-content-sha256": "abc", "x-runner-internal": "never forwarded"})
        if "/files" in p:
            self.file_calls.append({"method": req.method, "path": p,
                                    "name": req.headers.get("x-file-name"), "body": req.content})
            if req.method == "POST":
                if req.headers.get("x-file-name", "").startswith("."):
                    return httpx.Response(422, json={"error": {"code": "code.file_name", "message": "bad name"}})
                return httpx.Response(200, json={"ok": True, "name": req.headers.get("x-file-name"),
                                                "size": len(req.content)})
            data = self.file_store.get(p)
            if data is None:
                return httpx.Response(404, json={"error": {"code": "code.file_missing", "message": "missing"}})
            return httpx.Response(200, content=data[0], headers={"content-type": data[1]})
        if "/approvals/" in p:
            return httpx.Response(200, json={"ok": True})
        if p.endswith("/message"):
            return httpx.Response(200, json={"queued": False, "started": True})
        if p.endswith("/finish"):
            return httpx.Response(200, json={"action": body["action"], "branch": "eri/code/x",
                                             "commit": "abc", "pr_url": "https://github.com/o/r/pull/1"
                                             if body["action"] == "pr" else None})
        if p.endswith("/compact"):
            if sid in self.busy:
                return httpx.Response(409, json={"error": {"code": "session.busy", "message": "working"}})
            return httpx.Response(200, json={"started": True})
        if p.endswith("/check"):
            if not body_check(self, sid):
                return httpx.Response(422, json={"error": {"code": "check.none", "message": "no check"}})
            return httpx.Response(200, json={"ok": True, "rc": 0, "output": "3 passed"})
        if p.endswith("/diff"):
            return httpx.Response(200, json={"files": [{"path": "a.py"}], "diff": "+x"})
        if p.endswith("/events"):
            return httpx.Response(200, json={"seq": len(self.events), "events": self.events})
        if req.method == "DELETE":
            return httpx.Response(200, json={"deleted": True})
        return httpx.Response(200, json=self.sessions.get(sid, {}))

    no_check = set()
    busy = set()

    def allow_approval(self, sid, rid):
        self.route("POST", f"/sessions/{sid}/approvals/{rid}")


def body_check(runner, sid):
    return sid not in runner.no_check


@pytest.fixture
def code_env(fake, tmp_path, monkeypatch):
    kf = tmp_path / "approval.key"
    kf.write_text(bytes(range(32)).hex())
    import os
    os.chmod(kf, 0o600)
    for k, v in {"CODE_RUNNER_URL": "http://runner", "CODE_RUNNER_TOKEN": "rt", "CODE_OWNERS": "erin",
                 "CODE_STORE": str(tmp_path / "code.sqlite"), "CODE_WATCH": "0",
                 "CODE_PRIORITY_TOKEN": "prio", "OPS_APPROVER_TOKENS": "app-erin",
                 "OPS_APPROVALS_STORE": str(tmp_path / "approvals.sqlite"),
                 "OPS_APPROVAL_KEY_FILE": str(kf), "MODEL_REGISTRY_FILE": "",
                 "CODE_MODEL": "eri-nothink"}.items():  # the executor is named by the install, not a built-in
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("MODEL_PAID_USERS", raising=False)
    model_registry.reset()
    fake.add_token("sbmcp_app", "erin+family", ["erin", "family"], name="app-erin")
    fake.add_token("sbmcp_hermes", "erin+family", ["erin", "family"], name="hermes-erin")
    fake.add_token("sbmcp_all", "all", ["all"], name="app-erin")
    fake.add_token("sbmcp_cleo", "cleo+family", ["cleo", "family"], name="app-cleo")
    fn = FakeNotify()
    monkeypatch.setattr(notify, "notify", fn)
    # the end-of-session summary is written before the answer (no background
    # task racing the assertions on the history)
    monkeypatch.setattr(svc, "CLOSE_INLINE", True)
    r = FakeRunner(fake)
    yield {"runner": r, "notify": fn}
    model_registry.reset()


def _create(client, **kw):
    body = {"mode": "worktree", "path": "second-brain", "task": "Add a clamp() helper with a test", **kw}
    return client.post("/v1/code/sessions", json=body, headers=APP)


def test_access_rules(client, code_env, monkeypatch):
    assert client.get("/v1/code/projects", headers=bearer("sbmcp_cleo")).status_code == 403
    assert client.get("/v1/code/projects", headers=bearer("sbmcp_all")).status_code == 403
    assert client.get("/v1/code/projects", headers=APP).json()["results"][0]["path"] == "second-brain"
    monkeypatch.setenv("CODE_OWNERS", "")
    assert client.get("/v1/code/projects", headers=APP).status_code == 503


def test_models_and_registry(client, code_env):
    d = client.get("/v1/code/models", headers=APP).json()
    assert [m["id"] for m in d["results"]] == ["eri-nothink", "eri-high"]
    assert d["defaults"] == {"code_executor": "eri-nothink", "code_planner": "eri-high"}
    assert all(m["available"] and not m["paid"] for m in d["results"])
    chat = client.get("/v1/models/registry?use=chat", headers=bearer("sbmcp_cleo")).json()
    # SPEC §37.3.1: the deep model is «Automatico»'s thinking variant, chosen by
    # the Think toggle: not listed in the chat picker (Code still lists it)
    assert {m["id"] for m in chat["results"]} == {"eri-nothink"}


def test_create_worktree_session(client, code_env):
    r = _create(client, planner_model="eri-high")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["status"] == "queued" and d["branch"].startswith("eri/code/")
    method, path, body = code_env["runner"].calls[-1]
    assert (method, path) == ("POST", "/sessions")
    assert body["owner"] == "erin" and body["model"] == "eri-nothink" and body["planner_model"] == "eri-high"
    assert [m["id"] for m in body["models"]] == ["eri-nothink", "eri-high"]
    conv = history.store().get_conversation(d["conversation_id"])
    assert conv["category"] == "code" and conv["channel"] == "code"
    rows = client.get("/v1/history/conversations?category=code", headers=APP).json()["results"]
    assert [x["id"] for x in rows] == [d["conversation_id"]]
    assert rows[0]["code"]["session_id"] == d["id"] and rows[0]["code"]["mode"] == "worktree"
    assert rows[0]["code"]["path"]
    lst = client.get("/v1/code/sessions", headers=APP).json()["results"]
    assert [x["id"] for x in lst] == [d["id"]]
    # another user cannot see it
    assert client.get(f"/v1/code/sessions/{d['id']}", headers=bearer("sbmcp_cleo")).status_code == 403


def test_session_not_listed_when_conversation_trashed(client, code_env):
    """SPEC §74: a session whose chat is in the trash is not listed until restored."""
    # Create a session
    r = _create(client, planner_model="eri-high")
    assert r.status_code == 200, r.text
    d = r.json()
    cid = d["conversation_id"]
    sid = d["id"]

    # Verify session is listed
    lst = client.get("/v1/code/sessions", headers=APP).json()["results"]
    assert [x["id"] for x in lst] == [sid]

    # Trash the conversation using the history API
    del_r = client.delete(f"/v1/history/conversations/{cid}", headers=APP)
    assert del_r.status_code == 200

    # Session should no longer be listed (conversation is in trash)
    lst = client.get("/v1/code/sessions", headers=APP).json()["results"]
    assert [x["id"] for x in lst] == []

    # Restore the conversation
    restore_r = client.post(f"/v1/history/trash/{cid}/restore", headers=APP)
    assert restore_r.status_code == 200

    # Session should be listed again
    lst = client.get("/v1/code/sessions", headers=APP).json()["results"]
    assert [x["id"] for x in lst] == [sid]


@pytest.mark.parametrize("kw,code", [({"model": "gpt-4o"}, "code.model"),
                                     ({"mode": "new"}, "code.slug_required"),
                                     ({"mode": "worktree", "path": None}, "code.path_required")])
def test_create_validation(client, code_env, kw, code):
    r = _create(client, **kw)
    assert r.status_code == 422 and r.json()["error"]["code"] == code


def _approve(client, aid, decision="approve"):
    nonce = client.get(f"/v1/app/approvals/{aid}", headers=APP).json()["nonce"]
    return client.post(f"/v1/app/approvals/{aid}", json={"decision": decision, "nonce": nonce}, headers=APP)


def _wait(pred, timeout=3.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if pred():
            return True
        time.sleep(0.02)
    return False


def test_direct_mode_needs_phone_approval(client, code_env):
    r = _create(client, mode="direct", path="notes")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["status"] == "pending_approval"
    assert not any(c[1] == "/sessions" for c in code_env["runner"].calls)       # nothing started yet
    push = code_env["notify"].sent[-1]["payload"]
    assert push["approval"]["text"].startswith("Code:") and "notes" in push["title"]
    assert _approve(client, d["approval_id"]).status_code == 200
    assert _wait(lambda: any(c[1] == "/sessions" for c in code_env["runner"].calls))
    started = [c for c in code_env["runner"].calls if c[1] == "/sessions"][0][2]
    assert started["mode"] == "direct" and started["id"] == d["id"]


def test_direct_mode_denied(client, code_env):
    d = _create(client, mode="direct", path="notes").json()
    assert _approve(client, d["approval_id"], "deny").status_code == 200
    assert svc.row(d["id"])["status"] == "denied"
    assert client.post(f"/v1/code/sessions/{d['id']}/message", json={"text": "go"},
                       headers=APP).status_code == 409


@pytest.mark.parametrize("decision", ["approve", "deny"])
def test_tool_approval_roundtrip(client, code_env, decision):
    d = _create(client).json()
    sid = d["id"]
    rid = "f" * 32
    code_env["runner"].allow_approval(sid, rid)
    ev = {"seq": 7, "type": "approval_pending", "request_id": rid, "reason": "package install",
          "tool": "bash", "args": "pip install requests"}
    asyncio.run(svc.handle(sid, ev))
    aid = json.loads(svc.row(sid)["approvals"])[rid]
    push = code_env["notify"].sent[-1]
    assert push["payload"]["type"] == "approval" and push["source"] == "eri-code"
    assert "pip install requests" in push["payload"]["body"]
    # the same decision through the Code endpoint (runner request id)
    nonce = client.get(f"/v1/app/approvals/{aid}", headers=APP).json()["nonce"]
    r = client.post(f"/v1/code/sessions/{sid}/approvals/{rid}", json={"decision": decision, "nonce": nonce},
                    headers=APP)
    assert r.status_code == 200, r.text
    assert _wait(lambda: any("/approvals/" in c[1] for c in code_env["runner"].calls))
    call = [c for c in code_env["runner"].calls if "/approvals/" in c[1]][0]
    assert call[2]["approved"] is (decision == "approve")
    # single use
    r = client.post(f"/v1/code/sessions/{sid}/approvals/{rid}", json={"decision": "approve", "nonce": nonce},
                    headers=APP)
    assert r.status_code == 409


def test_host_write_approval_carries_the_diff(client, code_env):
    """SPEC §27: a host_write's `args` is a multi-line diff; the short label
    keeps the first line (the path), the push body carries the whole diff."""
    d = _create(client).json()
    sid, rid = d["id"], "d" * 32
    code_env["runner"].allow_approval(sid, rid)
    diff = "/etc/app.conf\n+1 -1 lines:\n@@ -1,2 +1,2 @@\n a=1\n-b=2\n+b=3"
    asyncio.run(svc.handle(sid, {"seq": 3, "type": "approval_pending", "request_id": rid,
                                 "reason": "write a file on the server: /etc/app.conf",
                                 "tool": "host_write", "args": diff}))
    aid = json.loads(svc.row(sid)["approvals"])[rid]
    body = code_env["notify"].sent[-1]["payload"]["body"]
    assert "-b=2\n+b=3" in body
    text = client.get(f"/v1/app/approvals/{aid}", headers=APP).json()["text"]
    assert text.endswith(": /etc/app.conf") and "b=3" not in text


def test_hermes_token_cannot_approve(client, code_env):
    d = _create(client).json()
    rid = "e" * 32
    code_env["runner"].allow_approval(d["id"], rid)
    asyncio.run(svc.handle(d["id"], {"seq": 1, "type": "approval_pending", "request_id": rid,
                                     "reason": "network tool", "tool": "bash", "args": "curl x"}))
    r = client.post(f"/v1/code/sessions/{d['id']}/approvals/{rid}", json={"decision": "approve", "nonce": "0" * 32},
                    headers=bearer("sbmcp_hermes"))
    assert r.status_code == 403


def test_done_goes_to_history_and_notifies(client, code_env):
    d = _create(client).json()
    sid = d["id"]
    events = [{"seq": 1, "type": "user_message", "text": "x"},
              {"seq": 2, "type": "step", "step": {"id": "c1", "kind": "tool", "name": "bash",
                                                  "args": "pytest -q", "status": "running"}},
              {"seq": 3, "type": "step", "step": {"id": "c1", "kind": "tool", "name": "bash",
                                                  "args": "pytest -q", "status": "ok", "ms": 900}},
              {"seq": 4, "type": "done", "status": "ok", "text": "Fatto: aggiunto clamp() e il test.",
               "files": [{"path": "a.py", "added": 3, "removed": 0, "status": "modified"}],
               "usage": {"llm_calls": 4}}]
    stops = [asyncio.run(svc.handle(sid, e)) for e in events]
    assert stops == [False, False, False, True]
    msgs = history.store().execute("SELECT role, content, meta FROM messages WHERE conversation_id=? "
                                   "ORDER BY seq", (d["conversation_id"],))
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    meta = msgs[-1]["meta"] if isinstance(msgs[-1]["meta"], dict) else json.loads(msgs[-1]["meta"])
    assert meta["steps"] == [{"id": "c1", "kind": "tool", "name": "bash", "args": "pytest -q",
                              "status": "ok", "ms": 900}]
    assert meta["code"]["files"][0]["path"] == "a.py"
    n = code_env["notify"].sent[-1]
    assert n["payload"]["deep_link"] == f"brain://code/{sid}" and "a.py" in n["payload"]["body"]
    assert svc.row(sid)["status"] == "idle"


def test_done_with_client_attached_does_not_notify(client, code_env):
    d = _create(client).json()
    svc.ATTACHED[d["id"]] = 1
    try:
        before = len(code_env["notify"].sent)
        asyncio.run(svc.handle(d["id"], {"seq": 1, "type": "done", "status": "ok", "text": "ok"}))
        assert len(code_env["notify"].sent) == before
    finally:
        svc.ATTACHED.clear()


def test_message_diff_abort_events_finish(client, code_env):
    d = _create(client).json()
    sid = d["id"]
    code_env["runner"].events = [{"seq": 1, "type": "created"}]
    assert client.post(f"/v1/code/sessions/{sid}/message", json={"text": "also add docs"},
                       headers=APP).json()["started"] is True
    assert client.get(f"/v1/code/sessions/{sid}/diff", headers=APP).json()["files"] == [{"path": "a.py"}]
    assert client.get(f"/v1/code/sessions/{sid}/events?wait=0", headers=APP).json()["events"][0]["type"] == "created"
    client.post(f"/v1/code/sessions/{sid}/abort", headers=APP)
    out = client.post(f"/v1/code/sessions/{sid}/finish", json={"action": "keep"}, headers=APP).json()
    assert out["commit"] == "abc" and svc.row(sid)["status"] == "finished"
    msgs = history.store().execute("SELECT role FROM messages WHERE conversation_id=? ORDER BY seq",
                                   (d["conversation_id"],))
    # task, follow-up, the finish note, the end-of-session summary (§25.14)
    assert [m["role"] for m in msgs] == ["user", "user", "assistant", "assistant"]


def test_pr_needs_phone_approval(client, code_env):
    d = _create(client).json()
    sid = d["id"]
    code_env["runner"].sessions[sid]["mode"] = "worktree"
    r = client.post(f"/v1/code/sessions/{sid}/finish", json={"action": "pr"}, headers=APP).json()
    assert r["status"] == "approval_pending"
    assert not any(c[1].endswith("/finish") for c in code_env["runner"].calls)
    assert _approve(client, r["approval_id"]).status_code == 200
    assert _wait(lambda: svc.row(sid)["status"] == "finished")
    fin = [c for c in code_env["runner"].calls if c[1].endswith("/finish")][0]
    assert fin[2]["action"] == "pr"
    assert svc.row(sid)["pr_url"] == "https://github.com/o/r/pull/1"


def test_check_endpoint(client, code_env):
    d = _create(client, check="pytest -q").json()
    sid = d["id"]
    # a running session cannot run its check
    assert client.post(f"/v1/code/sessions/{sid}/check", headers=APP).status_code == 409
    svc.update(sid, status="idle")
    out = client.post(f"/v1/code/sessions/{sid}/check", headers=APP)
    assert out.status_code == 200 and out.json() == {"ok": True, "rc": 0, "output": "3 passed"}
    code_env["runner"].no_check.add(sid)
    r = client.post(f"/v1/code/sessions/{sid}/check", headers=APP)
    assert r.status_code == 422 and r.json()["error"]["code"] == "code.check_none"
    assert client.post(f"/v1/code/sessions/{sid}/check", headers=bearer("sbmcp_cleo")).status_code == 403


def test_session_level_approvals_are_listed_and_survive_done(client, code_env, monkeypatch):
    d = _create(client, mode="direct", path="notes").json()
    assert d["approvals"] == {"start": d["approval_id"]}
    w = _create(client).json()
    code_env["runner"].sessions[w["id"]]["mode"] = "worktree"
    pr = client.post(f"/v1/code/sessions/{w['id']}/finish", json={"action": "pr"}, headers=APP).json()
    got = client.get(f"/v1/code/sessions/{w['id']}", headers=APP).json()
    assert got["approvals"]["pr"] == pr["approval_id"]
    cancelled = []
    monkeypatch.setattr(approvals, "cancel", lambda aid, reason: cancelled.append(aid) or True)
    asyncio.run(svc.handle(w["id"], {"seq": 9, "type": "done", "status": "ok", "text": "ok"}))
    assert pr["approval_id"] not in cancelled


def test_events_stream_forwards_keepalive(client, code_env, monkeypatch):
    d = _create(client).json()

    async def fake_events(sid, after, keepalive=False):
        assert keepalive and after == 3
        yield {}
        yield {"seq": 4, "type": "status", "status": "idle"}

    monkeypatch.setattr(svc, "runner_events", fake_events)
    body = client.get(f"/v1/code/sessions/{d['id']}/events?after=3", headers=APP).text
    assert body == ': open\n\n: ping\n\nid: 4\ndata: {"seq": 4, "type": "status", "status": "idle"}\n\n'


def test_live_fields_include_check_and_repo(client, code_env):
    d = _create(client, check="pytest -q").json()
    code_env["runner"].sessions[d["id"]].update({"check": "pytest -q", "repo": "second-brain"})
    got = client.get(f"/v1/code/sessions/{d['id']}", headers=APP).json()
    assert got["check"] == "pytest -q" and got["repo"] == "second-brain"


def test_long_task_is_forwarded_whole(client, code_env):
    task = ("Aggiungi slugify(s): minuscole, trattini, accenti tolti («Perché sì» → «perche-si»).\n"
            + "\n".join(f"- passo {i}: casi limite ✓ ü ß 漢字" for i in range(30))
            + "\nPoi: pip install python-slugify (solo per confronto)")
    assert len(task) > 500
    d = _create(client, task=task).json()
    body = [c for c in code_env["runner"].calls if c[1] == "/sessions"][-1][2]
    assert body["task"] == task                                # the prompt, never the title
    assert len(body["title"]) <= 80 and body["title"] == task.splitlines()[0][:80]
    conv = history.store().execute("SELECT content FROM messages WHERE conversation_id=? ORDER BY seq",
                                   (d["conversation_id"],))
    assert conv[0]["content"] == task


def test_priority_endpoint(client, code_env):
    assert client.get("/v1/code/internal/priority").status_code == 401
    assert client.get("/v1/code/internal/priority", headers=bearer("wrong")).status_code == 401
    assert client.get("/v1/code/internal/priority", headers=bearer("prio")).json() == {"interactive": 0}


# ── registry validation ─────────────────────────────────────────────────────

def _doc(**extra):
    d = {"providers": [{"id": "litellm", "kind": "litellm"}],
         "models": [{"id": "eri-nothink", "provider": "litellm", "uses": ["chat", "code"]}]}
    d.update(extra)
    return d


@pytest.mark.parametrize("doc,msg", [
    ({"providers": [{"id": "x", "kind": "anthropic", "api_key": "sk-plain"}], "models": []}, "plaintext"),
    ({"providers": [{"id": "x", "kind": "weird"}], "models": []}, "kind must be"),
    ({"providers": [{"id": "x", "kind": "openai_compatible"}], "models": []}, "base_url is required"),
    ({"providers": [{"id": "x", "kind": "openai", "base_url": "http://plain"}], "models": []}, "https"),
    (_doc(models=[{"id": "m", "provider": "nope"}]), "unknown provider"),
    (_doc(models=[{"id": "m", "provider": "litellm", "paid": True}]), "paid model needs"),
    (_doc(models=[{"id": "m", "provider": "litellm", "uses": ["video"]}]), "uses"),
    (_doc(defaults={"code_executor": "missing"}), "unknown model"),
    (_doc(models=[{"id": "Bad Id", "provider": "litellm"}]), "model id invalid"),
])
def test_registry_rejects(doc, msg):
    with pytest.raises(model_registry.RegistryError, match=msg):
        model_registry.parse(doc)


def test_direct_provider_disabled_without_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_KEY", raising=False)
    reg, warns = model_registry.parse({
        "providers": [{"id": "anthropic", "kind": "anthropic", "enabled": True, "api_key_env": "ANTHROPIC_KEY"}],
        "models": [{"id": "anthropic/sonnet", "provider": "anthropic", "cost": {"input_per_mtok": 3}}]})
    assert not reg.providers["anthropic"].enabled and "no usable key" in warns[0]
    monkeypatch.setenv("ANTHROPIC_KEY", "x")
    reg, warns = model_registry.parse({
        "providers": [{"id": "anthropic", "kind": "anthropic", "enabled": True, "api_key_env": "ANTHROPIC_KEY"}],
        "models": [{"id": "anthropic/sonnet", "provider": "anthropic", "uses": ["chat", "code"],
                    "cost": {"input_per_mtok": 3}}]})
    m = reg.models["anthropic/sonnet"]
    assert m.paid and reg.providers["anthropic"].enabled and not warns
    assert model_registry.available(m, reg, "code") == (False, "provider not wired yet")


def test_example_file_and_paid_visibility(monkeypatch):
    import os
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "model-registry.example.json")
    with open(path) as f:
        reg, warns = model_registry.parse(json.load(f))
    assert not reg.providers["anthropic"].enabled
    doc = json.load(open(path))
    doc["models"][2]["enabled"] = True                       # the paid LiteLLM model
    reg, _ = model_registry.parse(doc)
    monkeypatch.setenv("CODE_OWNERS", "erin")
    monkeypatch.delenv("MODEL_PAID_USERS", raising=False)
    ids = lambda u: [m["id"] for m in model_registry.visible(u, "code", reg)]  # noqa: E731
    assert "cloud-sonnet" in ids("erin") and "cloud-sonnet" not in ids("cleo")
    row = [m for m in model_registry.visible("erin", "code", reg) if m["id"] == "cloud-sonnet"][0]
    assert row["available"] and row["cost"]["output_per_mtok"] == 15.0 and row["cost_note"]


def test_encrypted_key_uses_mcp_secret(monkeypatch):
    from assist.mcp_client import crypto
    monkeypatch.setenv("MCP_SECRET_KEY", "p" * 40)
    tok = crypto.encrypt("sk-live")
    reg, warns = model_registry.parse({
        "providers": [{"id": "or", "kind": "openrouter", "enabled": True, "api_key_enc": tok}],
        "models": []})
    assert reg.providers["or"].enabled and not warns
    monkeypatch.setenv("MCP_SECRET_KEY", "q" * 40)                # rotated key: unusable -> disabled
    reg, warns = model_registry.parse({
        "providers": [{"id": "or", "kind": "openrouter", "enabled": True, "api_key_enc": tok}],
        "models": []})
    assert not reg.providers["or"].enabled


# ── empty sessions: enter first, write after (SPEC §28.5) ───────────────────

def test_session_without_task_is_ready_and_the_first_message_gets_the_context(client, code_env, monkeypatch):
    from assist.code import memory
    asked = []

    async def ctx(owner, mode, path, task, sid="", graph_repo=""):
        asked.append((mode, path, task, graph_repo))
        return "## Project notes\nhello", {"doc": True}

    monkeypatch.setattr(memory, "context_block", ctx)
    r = _create(client, task="")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["awaiting_first_message"] is True and d["title"] == "second-brain"
    _, _, body = code_env["runner"].calls[-1]
    assert body["task"] == "" and body["title"] == "" and body["context"] == ""
    assert asked == []                                     # nothing computed before the task exists
    conv = history.store().get_conversation(d["conversation_id"])
    assert conv["message_count"] == 0 and conv["title"] == "second-brain"

    sid = d["id"]
    client.post(f"/v1/code/sessions/{sid}/message", json={"text": "Aggiungi clamp() con un test"}, headers=APP)
    _, path, body = code_env["runner"].calls[-1]
    assert path.endswith("/message") and body["context"].startswith("## Project notes")
    assert body["context_info"] == {"doc": True}
    assert asked == [("worktree", "second-brain", "Aggiungi clamp() con un test", "second-brain")]
    row = svc.row(sid)
    assert row["title"] == "Aggiungi clamp() con un test" and not row["first_context"]
    conv = history.store().get_conversation(d["conversation_id"])
    assert conv["title"] == "Aggiungi clamp() con un test"
    assert client.get(f"/v1/code/sessions/{sid}", headers=APP).json()["awaiting_first_message"] is False

    # later messages carry no context
    client.post(f"/v1/code/sessions/{sid}/message", json={"text": "e la doc"}, headers=APP)
    assert "context" not in code_env["runner"].calls[-1][2] and len(asked) == 1


def test_clone_session_without_task_is_titled_after_the_repo(client, code_env, monkeypatch):
    from assist.code import forges
    monkeypatch.setattr(forges, "get", lambda owner, cid: {"id": cid})
    monkeypatch.setattr(forges, "forge_for", lambda conn, o, n, *a: {"provider": "github", "owner": o, "repo": n})
    r = client.post("/v1/code/sessions", headers=APP, json={
        "mode": "clone", "connection_id": "c1", "repo_owner": "erin", "repo_name": "tool", "task": ""})
    assert r.status_code == 200, r.text
    assert r.json()["title"] == "erin/tool" and r.json()["awaiting_first_message"] is True


def test_a_session_with_a_task_still_starts_at_once(client, code_env):
    d = _create(client).json()
    assert d["awaiting_first_message"] is False
    assert code_env["runner"].calls[-1][2]["task"].startswith("Add a clamp()")


def test_compact_now_owner_only_and_passthrough(client, code_env, monkeypatch):
    d = _create(client).json()
    sid = d["id"]
    runner = code_env["runner"]
    # the ring's last value comes with the session (persisted by the runner)
    runner.sessions[sid]["context_usage"] = {"used": 84000, "window": 200000, "percent": 42.0,
                                             "threshold": 183616, "estimated": False, "compactions": 1}
    got = client.get(f"/v1/code/sessions/{sid}", headers=APP).json()
    assert got["context_usage"]["used"] == 84000 and got["context_usage"]["compactions"] == 1
    assert client.post(f"/v1/code/sessions/{sid}/compact", headers=APP).json() == {"started": True}
    assert [c for c in runner.calls if c[1] == f"/sessions/{sid}/compact"][0][0] == "POST"
    # the runner's refusal reaches the client with its code
    runner.busy.add(sid)
    r = client.post(f"/v1/code/sessions/{sid}/compact", headers=APP)
    assert r.status_code == 409 and r.json()["error"]["code"] == "session.busy"
    # not a Code owner: 403; another Code owner, not this session's: 404
    calls = len(runner.calls)
    assert client.post(f"/v1/code/sessions/{sid}/compact", headers=bearer("sbmcp_cleo")).status_code == 403
    monkeypatch.setenv("CODE_OWNERS", "erin,cleo")
    r = client.post(f"/v1/code/sessions/{sid}/compact", headers=bearer("sbmcp_cleo"))
    assert r.status_code == 404 and r.json()["error"]["code"] == "code.not_found"
    assert len(runner.calls) == calls          # never reached the runner
    # a closed session: refused before the runner
    svc.update(sid, status="finished")
    assert client.post(f"/v1/code/sessions/{sid}/compact", headers=APP).status_code == 409
    assert len(runner.calls) == calls


def test_compaction_steps_survive_sanitize():
    ev = [{"type": "user_message", "text": "x"},
          {"type": "step", "step": {"id": "compaction-9", "kind": "compaction", "reason": "threshold",
                                    "status": "running"}},
          {"type": "step", "step": {"id": "compaction-9", "kind": "compaction", "reason": "threshold",
                                    "status": "ok", "before": 120000, "after": 30000}}]
    assert svc.steps_of(ev) == [{"id": "compaction-9", "kind": "compaction", "reason": "threshold",
                                 "status": "ok", "before": 120000, "after": 30000}]


def test_upload_files_proxy(client, code_env):
    runner = code_env["runner"]
    sid = _create(client).json()["id"]
    # raw bytes + the name header go to the runner, its answer comes back
    r = client.post(f"/v1/code/sessions/{sid}/files",
                    headers={**APP, "X-File-Name": "bug.png"}, content=b"PNGDATA")
    assert r.status_code == 200, r.text
    assert r.json() == {"ok": True, "name": "bug.png", "size": 7}
    call = runner.file_calls[-1]
    assert (call["method"], call["path"]) == ("POST", f"/sessions/{sid}/files")
    assert call["name"] == "bug.png" and call["body"] == b"PNGDATA"
    # the file comes back with the runner's content-type (the phone's image)
    runner.route("GET", f"/sessions/{sid}/files/bug.png")
    runner.file_store[f"/sessions/{sid}/files/bug.png"] = (b"PNGDATA", "image/png")
    r = client.get(f"/v1/code/sessions/{sid}/files/bug.png", headers=APP)
    assert r.status_code == 200 and r.content == b"PNGDATA"
    assert r.headers["content-type"] == "image/png"
    # a missing file: the runner's 404, with its code
    runner.route("GET", f"/sessions/{sid}/files/nope.png")
    r = client.get(f"/v1/code/sessions/{sid}/files/nope.png", headers=APP)
    assert r.status_code == 404 and r.json()["error"]["code"] == "code.file_missing"


def test_upload_guards(client, code_env):
    runner = code_env["runner"]
    sid = _create(client).json()["id"]
    n = len(runner.file_calls)
    # not a Code owner: 403, and it never reaches the runner
    r = client.post(f"/v1/code/sessions/{sid}/files",
                    headers={**bearer("sbmcp_cleo"), "X-File-Name": "a.png"}, content=b"x")
    assert r.status_code == 403
    assert len(runner.file_calls) == n
    # a session waiting for approval, and a closed one: refused before the runner
    for st in ("pending_approval", "finished"):
        svc.update(sid, status=st)
        r = client.post(f"/v1/code/sessions/{sid}/files",
                        headers={**APP, "X-File-Name": "a.png"}, content=b"x")
        assert r.status_code == 409 and r.json()["error"]["code"] == "code.state"
    assert len(runner.file_calls) == n


def test_message_with_attachments(client, code_env):
    runner = code_env["runner"]
    d = _create(client)
    sid = d.json()["id"]
    r = client.post(f"/v1/code/sessions/{sid}/message",
                    json={"text": "Fix this", "attachments": ["bug.png"]}, headers=APP)
    assert r.status_code == 200, r.text
    call = [c for c in runner.calls if c[1] == f"/sessions/{sid}/message"][0]
    assert call[2]["attachments"] == ["bug.png"]
    # no attachments: the body is exactly the old one (the golden holds)
    r = client.post(f"/v1/code/sessions/{sid}/message", json={"text": "And more"}, headers=APP)
    assert r.status_code == 200, r.text
    call = [c for c in runner.calls if c[1] == f"/sessions/{sid}/message"][-1]
    assert "attachments" not in call[2]
    # the attachment lands in the history's attachments table, not the message meta
    st = history.store()
    cid = d.json()["conversation_id"]
    um = [m for m in st.all_messages(cid) if m["role"] == "user" and m["content"] == "Fix this"]
    assert len(um) == 1 and um[0]["meta"].get("attachments") is None
    atts = st.attachments_for([m["id"] for m in um])
    assert [a["name"] for a in atts[um[0]["id"]]] == ["bug.png"]
    assert atts[um[0]["id"]][0]["kind"] == "image" and atts[um[0]["id"]][0]["mime"] == "image/png"


def test_public_passes_the_live_activity_and_access_regime():
    """SPEC §90: the live activity line and the banner's access regime come
    from the runner as they are (the runner sends `activity` only while active)."""
    row = {"id": "s1", "status": "running", "approvals": "{}"}
    live = {"status": "running", "full_access": True,
            "activity": {"phase": "generating", "elapsed_ms": 1200, "llm": {"tps": 31.5}}}
    out = svc.public(row, live)
    assert out["full_access"] is True and out["activity"]["llm"]["tps"] == 31.5
    assert "activity" not in svc.public(row) and "full_access" not in svc.public(row)


# ── Code screen (SSE view=1) and inline approvals (SPEC §26.3) ───────────────


@pytest.fixture(autouse=True)
def _no_code_viewers():
    yield
    svc.VIEWERS.clear()


def test_tool_approval_with_code_screen_open_is_not_pushed(client, code_env):
    """An approval shown on the Code screen (SSE with view=1) does not get
    pushed to the phone when the screen is open."""
    from assist.auth import Principal as AuthPrincipal

    d = _create(client).json()
    sid = d["id"]
    rid = "f" * 32
    code_env["runner"].allow_approval(sid, rid)

    # Add a viewer to the Code session
    p = AuthPrincipal("erin", ("erin", "family"), "app-erin", "erin+family")
    svc.add_viewer(sid, p)

    # Create the approval
    ev = {"seq": 7, "type": "approval_pending", "request_id": rid, "reason": "package install",
          "tool": "bash", "args": "pip install requests"}
    asyncio.run(svc.handle(sid, ev))

    aid = json.loads(svc.row(sid)["approvals"])[rid]

    # No push should be sent because the screen is open
    approval_notifies = [n for n in code_env["notify"].sent if n["payload"].get("type") == "approval"]
    assert len(approval_notifies) == 0, "Push sent while Code screen is open"

    # Check that inline was set and not pushed
    r = approvals.get(aid)
    assert r["inline"] == 1
    assert not r.get("pushed")

    # Cleanup
    svc.VIEWERS.clear()


def test_full_auto_switch_approval_inline_on_code_screen(client, code_env, fake):
    """A switch to Full-auto asked from the Code screen: the /mode answer carries the approval id, the session stores it under `full_auto` (the key the app decides by), and with the screen open it is inline, not pushed (SPEC §26.3)."""
    from assist.auth import Principal as AuthPrincipal

    # Create a session
    d = _create(client).json()
    sid = d["id"]

    # Fake the runner mode endpoint
    mode_calls = []

    def mode_handler(req: httpx.Request):
        body = json.loads(req.content)
        mode_calls.append(body)
        if body.get("dry_run"):
            # Dry run: return success
            return httpx.Response(200, json={"code_mode": "semi_auto", "changed": True})
        else:
            # Real switch: would return full_auto
            return httpx.Response(200, json={"code_mode": "full_auto", "changed": True})

    fake.routes[f"POST runner/sessions/{sid}/mode"] = mode_handler

    # Add a viewer (Code screen is open)
    p = AuthPrincipal("erin", ("erin", "family"), "app-erin", "erin+family")
    svc.add_viewer(sid, p)

    # Request full_auto mode
    r = client.post(f"/v1/code/sessions/{sid}/mode", headers=APP, json={"code_mode": "full_auto", "confirmed": True})
    assert r.status_code == 200, r.text
    resp_data = r.json()
    assert resp_data["status"] == "approval_pending"
    aid = resp_data.get("approval_id")
    assert aid, "approval_id should be present"

    # Verify runner received dry_run call (and only that)
    assert len(mode_calls) == 1, f"Expected 1 dry_run call, got {len(mode_calls)}"
    assert mode_calls[0].get("dry_run") is True
    assert mode_calls[0].get("code_mode") == "full_auto"

    # Verify the approval is stored in session under 'full_auto' key
    row = svc.row(sid)
    approvals_map = json.loads(row.get("approvals") or "{}")
    assert "full_auto" in approvals_map, f"Expected 'full_auto' key in approvals, got {list(approvals_map.keys())}"
    assert approvals_map["full_auto"] == aid

    # Check the approval record
    approval_row = approvals.get(aid)
    assert approval_row is not None, f"Approval {aid} not found"
    assert approval_row["kind"] == "code"
    assert approval_row["status"] == "pending"
    assert approval_row.get("inline") == 1, "Approval should be marked inline"
    assert not approval_row.get("pushed"), "Approval should not be pushed when screen is open"

    # Check the payload contains the action
    payload = json.loads(approval_row.get("payload") or "{}")
    assert payload.get("action") == "full_auto"
    assert payload.get("session_id") == sid

    # No approval push should be sent because screen is open
    approval_notifies = [n for n in code_env["notify"].sent if n["payload"].get("type") == "approval"]
    assert len(approval_notifies) == 0, f"Expected 0 approval pushes (screen is open), got {len(approval_notifies)}"

    # Verify the app can find the approval by the key
    # The app uses the key "full_auto" to look up the approval id, then decides it
    app_aid = approvals_map.get("full_auto")
    assert app_aid == aid
    # Try to access via the key endpoint (should not be 404)
    r = client.post(f"/v1/code/sessions/{sid}/approvals/full_auto",
                    headers=APP, json={"decision": "deny", "nonce": "0" * 32})
    # We expect either success or a "wrong nonce" error, not 404
    assert r.status_code != 404, f"Expected non-404, got {r.status_code}: {r.text}"

    # Verify wrong key returns 404
    r = client.post(f"/v1/code/sessions/{sid}/approvals/nope",
                    headers=APP, json={"decision": "deny", "nonce": "0" * 32})
    assert r.status_code == 404, f"Expected 404 for wrong key, got {r.status_code}"

    # Cleanup
    svc.VIEWERS.clear()


def test_tool_approval_screen_closed_is_pushed_once(client, code_env):
    """An approval created without a viewer is pushed to the phone."""
    d = _create(client).json()
    sid = d["id"]
    rid = "e" * 32
    code_env["runner"].allow_approval(sid, rid)

    # Create the approval without a viewer
    ev = {"seq": 7, "type": "approval_pending", "request_id": rid, "reason": "package install",
          "tool": "bash", "args": "pip install requests"}
    asyncio.run(svc.handle(sid, ev))

    aid = json.loads(svc.row(sid)["approvals"])[rid]

    # A push should be sent
    approval_notifies = [n for n in code_env["notify"].sent if n["payload"].get("type") == "approval"]
    assert len(approval_notifies) == 1, f"Expected 1 approval push, got {len(approval_notifies)}"
    assert approval_notifies[0]["payload"]["approval"]["id"] == aid

    # Cleanup
    svc.VIEWERS.clear()


def test_code_screen_left_pushes_pending_once(client, code_env, monkeypatch):
    """When a Code screen closes (drop_viewer called), pending approvals shown
    only on that screen are pushed to the phone, once."""
    from assist.auth import Principal as AuthPrincipal

    d = _create(client).json()
    sid = d["id"]
    rid = "d" * 32
    code_env["runner"].allow_approval(sid, rid)

    # Add a viewer and create an approval
    p = AuthPrincipal("erin", ("erin", "family"), "app-erin", "erin+family")
    svc.add_viewer(sid, p)

    ev = {"seq": 7, "type": "approval_pending", "request_id": rid, "reason": "tool call",
          "tool": "bash", "args": "pip install x"}
    asyncio.run(svc.handle(sid, ev))

    aid = json.loads(svc.row(sid)["approvals"])[rid]

    # No push yet (screen is open)
    approval_notifies_before = [n for n in code_env["notify"].sent if n["payload"].get("type") == "approval"]
    assert len(approval_notifies_before) == 0

    # Drop the viewer (the deferred async function won't run in sync test context)
    svc.drop_viewer(sid, p)

    # Directly call the async function to simulate the deferred execution
    asyncio.run(approvals.code_viewer_gone(sid))

    # Now a push should be sent
    approval_notifies_after = [n for n in code_env["notify"].sent if n["payload"].get("type") == "approval"]
    assert len(approval_notifies_after) == 1, f"Expected 1 approval push after drop, got {len(approval_notifies_after)}"
    assert approval_notifies_after[0]["payload"]["approval"]["id"] == aid

    # Call again: should not push again (already pushed)
    old_len = len(code_env["notify"].sent)
    asyncio.run(approvals.code_viewer_gone(sid))
    assert len(code_env["notify"].sent) == old_len, "Pushed twice"

    # Cleanup
    svc.VIEWERS.clear()


def test_decided_on_code_screen_no_outcome_push(client, code_env):
    """When an approval is decided on the Code screen (SSE with view=1), no
    outcome push is sent because the Code client reads it on approval_resolved."""
    from assist.auth import Principal as AuthPrincipal

    d = _create(client).json()
    sid = d["id"]
    rid = "c" * 32
    code_env["runner"].allow_approval(sid, rid)

    # Add a viewer and create an approval
    p = AuthPrincipal("erin", ("erin", "family"), "app-erin", "erin+family")
    svc.add_viewer(sid, p)

    ev = {"seq": 7, "type": "approval_pending", "request_id": rid, "reason": "test",
          "tool": "bash", "args": "x"}
    asyncio.run(svc.handle(sid, ev))

    aid = json.loads(svc.row(sid)["approvals"])[rid]

    # Decide via Code endpoint
    nonce = client.get(f"/v1/app/approvals/{aid}", headers=APP).json()["nonce"]
    r = client.post(f"/v1/code/sessions/{sid}/approvals/{rid}", json={"decision": "approve", "nonce": nonce},
                    headers=APP)
    assert r.status_code == 200, r.text

    # Wait for the runner call
    _wait(lambda: any("/approvals/" in c[1] for c in code_env["runner"].calls))

    # The approval decision itself may trigger outcomes, but NOT a push (shown on screen)
    outcome_pushes = [n for n in code_env["notify"].sent if n["payload"].get("type") == "approval_result"]
    assert len(outcome_pushes) == 0, "Outcome push sent while Code screen is open"

    # Cleanup
    svc.VIEWERS.clear()


def test_non_approver_viewer_still_pushes(client, code_env, monkeypatch):
    """An approval on a Code screen with a viewer who cannot approve still
    gets pushed to the phone."""
    from assist.auth import Principal as AuthPrincipal

    d = _create(client).json()
    sid = d["id"]
    rid = "b" * 32
    code_env["runner"].allow_approval(sid, rid)

    # Add a viewer who cannot approve (hermes token)
    p = AuthPrincipal("erin", ("erin", "family"), "hermes-erin", "erin+family")
    svc.add_viewer(sid, p)

    # Create the approval
    ev = {"seq": 7, "type": "approval_pending", "request_id": rid, "reason": "test",
          "tool": "bash", "args": "x"}
    asyncio.run(svc.handle(sid, ev))

    aid = json.loads(svc.row(sid)["approvals"])[rid]

    # A push SHOULD be sent because the viewer cannot approve
    approval_notifies = [n for n in code_env["notify"].sent if n["payload"].get("type") == "approval"]
    assert len(approval_notifies) == 1, f"Expected 1 approval push (non-approver), got {len(approval_notifies)}"

    # Cleanup
    svc.VIEWERS.clear()


# ── files the agent shared (SPEC §137) ──────────────────────────────────────

def test_shared_files_proxy_streams_and_keeps_headers(client, code_env):
    runner = code_env["runner"]
    sid = _create(client).json()["id"]
    data = bytes(range(256)) * 4096          # 1 MB
    fid = "0123456789ab"
    runner.route("GET", f"/sessions/{sid}/shared")
    runner.route("GET", f"/sessions/{sid}/shared/{fid}")
    runner.route("GET", f"/sessions/{sid}/shared/ba9876543210")
    runner.file_store[f"/sessions/{sid}/shared/{fid}"] = (data, "application/vnd.android.package-archive")
    r = client.get(f"/v1/code/sessions/{sid}/shared/{fid}", headers=APP)
    assert r.status_code == 200 and r.content == data
    assert r.headers["content-type"] == "application/vnd.android.package-archive"
    assert r.headers["content-disposition"] == 'attachment; filename="app.apk"'
    assert r.headers["x-content-sha256"] == "abc"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert "x-runner-internal" not in r.headers
    # the list comes from the runner as it is
    assert client.get(f"/v1/code/sessions/{sid}/shared", headers=APP).json() == {"files": []}
    # unknown file: the runner's 404 and code; a malformed id never reaches it
    r = client.get(f"/v1/code/sessions/{sid}/shared/ba9876543210", headers=APP)
    assert r.status_code == 404 and r.json()["error"]["code"] == "share.missing"
    n = len(runner.calls)
    assert client.get(f"/v1/code/sessions/{sid}/shared/..%2Findex", headers=APP).status_code == 404
    assert len(runner.calls) == n


def test_shared_files_of_another_users_session_are_404(client, code_env, monkeypatch):
    runner = code_env["runner"]
    monkeypatch.setenv("CODE_OWNERS", "erin,cleo")
    sid = _create(client).json()["id"]
    n = len(runner.calls)
    for path in (f"/v1/code/sessions/{sid}/shared", f"/v1/code/sessions/{sid}/shared/0123456789ab"):
        r = client.get(path, headers=bearer("sbmcp_cleo"))
        assert r.status_code == 404 and r.json()["error"]["code"] == "code.not_found"
    assert len(runner.calls) == n             # never reached the runner
    # not a Code owner at all: 403
    monkeypatch.setenv("CODE_OWNERS", "erin")
    assert client.get(f"/v1/code/sessions/{sid}/shared", headers=bearer("sbmcp_cleo")).status_code == 403


def test_shared_file_card_is_stored_with_the_steps():
    card = {"id": "share-0123456789ab", "kind": "shared_file", "name": "app.apk", "file_id": "0123456789ab",
            "session": "c0ffee00c0ffee00",
            "size": 12345678, "mime": "application/vnd.android.package-archive", "note": "debug build",
            "text": "app.apk · 11.8 MB", "status": "ok", "path": "app/build/app.apk"}
    tools = [{"type": "step", "step": {"id": f"t{i}", "kind": "tool", "name": "bash", "status": "ok"}}
             for i in range(60)]
    ev = [{"type": "user_message", "text": "build it"}, *tools, {"type": "step", "step": card},
          {"type": "step", "step": {"id": "share-bad", "kind": "shared_file", "name": "x", "file_id": "../x"}}]
    steps = svc.steps_of(ev)
    shared = [s for s in steps if s["kind"] == "shared_file"]
    # kept past the 40-step cap, without the workspace path; a malformed one is dropped
    assert shared == [{k: v for k, v in card.items() if k != "path"}]
    assert len([s for s in steps if s["kind"] == "tool"]) == 40


# ── project secrets: the person's card for a Code session (design 2026-11-17 §13.2) ─────────────────────────────────

SECRET_CANARY = "canary-value-for-the-code-card-test"


def test_project_secret_card_reaches_the_runner_only_for_the_owner_and_never_echoes(client, code_env, monkeypatch, fake):
    monkeypatch.setenv("SECRET_CARD", "1")
    fake.add_token("sbmcp_phone", "erin+family", ["erin", "family"], name="app-erin-phone")      # a device the person signed in on
    PHONE = bearer("sbmcp_phone")
    sid = _create(client).json()["id"]
    rid = "ab" * 16
    seen = []

    def secret_route(req):
        seen.append(json.loads(req.content))
        return httpx.Response(200, json={"ok": True})
    fake_routes = code_env["runner"].fake.routes
    fake_routes[f"POST runner/sessions/{sid}/secrets/{rid}"] = secret_route
    path = f"/v1/code/sessions/{sid}/secrets/{rid}"
    ok = client.post(path, json={"value": SECRET_CANARY}, headers=PHONE)
    assert ok.status_code == 200 and SECRET_CANARY not in ok.text
    assert seen == [{"value": SECRET_CANARY, "cancel": False}]                      # to the runner, nowhere else
    assert client.post(path, json={"cancel": True}, headers=PHONE).status_code == 200
    assert client.post(path, content=SECRET_CANARY, headers=PHONE).status_code == 422
    assert client.post(f"/v1/code/sessions/{sid}/secrets/zz", json={"value": SECRET_CANARY}, headers=PHONE).status_code == 404
    # not a token an agent holds, not another person, nothing without the flag
    assert client.post(path, json={"value": SECRET_CANARY}, headers=bearer("sbmcp_hermes")).status_code == 403
    assert client.post(path, json={"value": SECRET_CANARY}, headers=bearer("sbmcp_cleo")).status_code in (403, 404)
    monkeypatch.setenv("SECRET_CARD", "")
    assert client.post(path, json={"value": SECRET_CANARY}, headers=PHONE).status_code == 404
    assert len(seen) == 2 and SECRET_CANARY not in json.dumps([s for s in seen if s.get("cancel")])
