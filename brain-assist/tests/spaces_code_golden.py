# SPDX-License-Identifier: MPL-2.0
"""What the ERI Code owner reads and causes in the Personal space, for the
golden test of SPEC §55 (design §9.1 PR 8: «ERI Code in Personal behaves
exactly as today», with the flag off and on).

Uses only APIs that existed before spaces PR 8, so the same code runs on main
to produce `golden_personal_code.json` and on the branch to compare with it:

    build(client, fake, monkeypatch, tmp_path) -> world
    snapshot(client, world) -> {name: normalized value}

It records the API answers (catalog, projects, sessions, connections,
capabilities, models), what code-runner receives (create, message, finish,
the PR's forge object with the token masked), the conversation, the phone
approvals and the pushes. Volatile values (ids, timestamps) are replaced by
placeholders. Fictional people only (alice).
"""
from __future__ import annotations

import asyncio
import json
import os
import time
from typing import Any, Dict, List

import httpx

from assist import approvals, model_registry, notify

import spaces_stores_golden as sg

A = {"Authorization": "Bearer sbmcp_calice"}
SECRET = "s" * 40
WEB = {"X-Brain-Proxy-Secret": SECRET, "X-Forwarded-Email": "alice@example.org"}
GH_TOKEN = "github_pat_GOLDEN000000000000000000000000000"


class Spy:
    def __init__(self):
        self.sent: List[Dict[str, Any]] = []

    async def __call__(self, user_id, payload, channel=None, **kw):
        self.sent.append({"user_id": user_id, "payload": payload,
                          **{k: v for k, v in kw.items() if v is not None}})
        return notify.DeliveryResult(user_id=user_id, category=kw.get("category") or "job",
                                     requested="push", delivered=True, notification_id="n1")


class Runner:
    """A fake code-runner recording every call."""

    def __init__(self, fake):
        self.calls: List[Any] = []
        self.fake = fake
        fake.routes["GET runner/projects"] = self.handle
        fake.routes["POST runner/sessions"] = self.handle

    def handle(self, req: httpx.Request):
        body = json.loads(req.content) if req.content else None
        self.calls.append([req.method, req.url.path, dict(req.url.params), body])
        p = req.url.path
        if p == "/projects":
            row = {"path": "app", "git": True, "kind": "repo", "branch": "main"}
            if req.url.params.get("details") == "true":
                row["remotes"] = [{"name": "origin", "url": "https://github.test/alice/app.git"}]
            return httpx.Response(200, json={"root": "/projects", "results": [row]})
        if p == "/sessions" and req.method == "POST":
            sid = body["id"]
            for suffix, m in (("", "GET"), ("/message", "POST"), ("/finish", "POST"),
                              ("/approvals/r1", "POST"), ("/abort", "POST")):
                self.fake.routes[f"{m} runner/sessions/{sid}{suffix}"] = self.handle
            return httpx.Response(200, json={"id": sid, "status": "queued", "mode": body["mode"],
                                             "branch": "eri/code/golden"})
        if p.endswith("/message"):
            return httpx.Response(200, json={"queued": False, "started": True})
        if p.endswith("/finish"):
            return httpx.Response(200, json={"action": body["action"], "branch": "eri/code/golden",
                                             "commit": "abc1234",
                                             "pr_url": "https://github.test/alice/app/pull/1"
                                             if body["action"] == "pr" else None})
        if "/approvals/" in p or p.endswith("/abort"):
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(200, json={"id": p.split("/")[2], "status": "idle", "mode": "worktree",
                                         "branch": "eri/code/golden",
                                         "remotes": [{"name": "origin",
                                                      "url": "https://github.test/alice/app.git"}]})


def build(client, fake, monkeypatch, tmp_path) -> Dict[str, Any]:
    kf = tmp_path / "approval.key"
    kf.write_text(bytes(range(32)).hex())
    os.chmod(kf, 0o600)
    for k, v in {"CODE_RUNNER_URL": "http://runner", "CODE_RUNNER_TOKEN": "rt", "CODE_OWNERS": "alice",
                 "CODE_STORE": str(tmp_path / "code.sqlite"), "CODE_WATCH": "0",
                 "OPS_APPROVER_TOKENS": "app-alice",
                 "OPS_APPROVALS_STORE": str(tmp_path / "approvals.sqlite"),
                 "NOTIFY_INBOX_STORE": str(tmp_path / "notifications.sqlite"),
                 "OPS_APPROVAL_KEY_FILE": str(kf), "MODEL_REGISTRY_FILE": "", "CODE_MODEL": "eri-nothink",
                 "ASSIST_PROXY_SECRET": SECRET, "MCP_SECRET_KEY": "k" * 40,
                 "CODE_GITHUB_API": "https://api.github.test",
                 "CODE_GITHUB_WEB": "https://github.test", "CODE_MEMORY": "0"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("MCP_SECRET_KEY_FILE", raising=False)
    monkeypatch.delenv("MODEL_PAID_USERS", raising=False)
    model_registry.reset()
    from assist.code import service as svc
    monkeypatch.setattr(svc, "CLOSE_INLINE", True)
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human", "is_admin": True}]
    fake.add_token("sbmcp_calice", "alice", ["alice"], name="app-alice")
    fake.routes["GET mem0/v1/users/by-email/alice@example.org"] = lambda req: httpx.Response(
        200, json={"user_id": "alice", "scopes": ["alice"]})
    fake.routes["GET api.github.test/user"] = lambda req: httpx.Response(
        200, json={"login": "alice-gh"}, headers={"x-oauth-scopes": "repo"})
    spy = Spy()
    monkeypatch.setattr(notify, "notify", spy)
    return {"runner": Runner(fake), "notify": spy}


def _mask_forge(calls: List[Any]) -> List[Any]:
    out = []
    for c in calls:
        c = json.loads(json.dumps(c))
        body = c[3] if isinstance(c[3], dict) else None
        if body and isinstance(body.get("forge"), dict) and body["forge"].get("token"):
            body["forge"]["token"] = "<token>" if body["forge"]["token"] == GH_TOKEN else "<WRONG>"
        out.append(c)
    return out


def snapshot(client, world) -> Dict[str, Any]:
    from assist.code import service as svc
    out: Dict[str, Any] = {}

    def call(name, method, path, h=A, **kw):
        r = client.request(method, path, headers=h, **kw)
        out[name] = {"status": r.status_code, "body": r.json()}
        return r.json()

    conn = call("connections.create", "POST", "/v1/code/connections", WEB,
                json={"provider": "github", "token": GH_TOKEN, "label": "Mio"})
    call("connections", "GET", "/v1/code/connections")
    call("capabilities", "GET", "/v1/code/capabilities")
    call("models", "GET", "/v1/code/models")
    call("projects", "GET", "/v1/code/projects?details=true")
    call("catalog", "GET", "/v1/code/catalog")
    s = call("sessions.create", "POST", "/v1/code/sessions",
             json={"mode": "worktree", "path": "app", "task": "Add a clamp() helper"})
    sid = s["id"]
    empty = call("sessions.create_empty", "POST", "/v1/code/sessions",
                 json={"mode": "worktree", "path": "app"})
    call("sessions.message", "POST", f"/v1/code/sessions/{empty['id']}/message",
         json={"text": "Rename foo to bar"})
    call("sessions", "GET", "/v1/code/sessions")
    call("session", "GET", f"/v1/code/sessions/{sid}")
    # the watcher's events: a tool approval, then the end of the run
    asyncio.run(svc.handle(sid, {"type": "approval_pending", "request_id": "r1", "reason": "bash",
                                 "args": "rm -rf build", "seq": 1}))
    asyncio.run(svc.handle(sid, {"type": "step", "seq": 2, "step": {"id": "1", "kind": "tool",
                                                                       "name": "edit", "status": "ok"}}))
    asyncio.run(svc.handle(sid, {"type": "done", "seq": 3, "status": "ok", "text": "Done: clamp() added.",
                                 "files": [{"path": "a.py", "added": 3, "removed": 0, "status": "M"}],
                                 "elapsed_s": 75, "usage": {"llm_calls": 4}}))
    call("approvals", "GET", "/v1/app/approvals")
    pr = call("finish.pr", "POST", f"/v1/code/sessions/{sid}/finish",
              json={"action": "pr", "connection_id": conn["id"]})
    a = approvals.get(pr["approval_id"])
    res = asyncio.run(svc.execute_approved(a))
    out["finish.pr.executed"] = list(res)
    call("finish.keep", "POST", f"/v1/code/sessions/{empty['id']}/finish", json={"action": "keep"})
    call("sessions.after", "GET", "/v1/code/sessions")
    conv = call("conversation", "GET", f"/v1/history/conversations/{s['conversation_id']}")
    del conv
    out["runner"] = _mask_forge(world["runner"].calls)
    out["pushes"] = world["notify"].sent
    cols = ("id, owner, principal, conversation_id, mode, path, title, status, approvals, pr_url, "
            "branch, summary, session_mode, first_context, space_id, project_id, ticket_id")
    out["rows"] = [{**r, "principal": json.loads(r["principal"])}
                   for r in svc._q(f"SELECT {cols} FROM code_sessions ORDER BY title, created")]
    return sg.normalize(out)


def write(path: str, data: Dict[str, Any]) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, sort_keys=True, ensure_ascii=False)
        f.write("\n")


__all__ = ["build", "snapshot", "write", "time"]
