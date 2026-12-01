# SPDX-License-Identifier: AGPL-3.0-only
"""The actor field in work-space code sessions (SPEC §55, S2 implementation).

Tests that:
* work sessions send the person (actor) to the runner, not just the space owner
* runner 403 full-access-owner errors are mapped to the client's code.full_access_owner
* a work-space member without full-access privileges gets 403 when the runner forbids it
"""
import asyncio
import json
import time

import httpx
import pytest

from conftest import bearer
from assist import model_registry, notify, spaces
from assist.code import forges

# Constants from test_spaces_code.py
WS = "ws_01JABCDEFGHJKMNPQRSTVWXYZ0"
SC, AG = "w-7k2m9q4z", "w-7k2m9q4z-agents"
P1, P2, P3 = ("pr_01JAAAAAAAAAAAAAAAAAAAAAA1", "pr_01JAAAAAAAAAAAAAAAAAAAAAA2",
              "pr_01JAAAAAAAAAAAAAAAAAAAAAA3")
GH = "https://github.test"
GH_TOKEN = "github_pat_SPACES0000000000000000000000000000"
PROJECTS = [
    {"id": P1, "slug": "acme", "name": "Acme", "links": [
        {"kind": "repo", "ref": f"{GH}/acme/app", "role": "primary", "mirror_of": None, "meta": {}},
        {"kind": "repo", "ref": "https://forge.internal/acme/app", "role": "mirror",
         "mirror_of": f"{GH}/acme/app", "meta": {"provider": "forgejo"}}]},
    {"id": P2, "slug": "beta", "name": "Beta", "links": [
        {"kind": "repo", "ref": f"{GH}/beta/svc", "role": None, "mirror_of": None, "meta": {}}]},
    {"id": P3, "slug": "docs", "name": "Docs", "links": []},
]
MEMBERS = {"alice": ("owner", "all", [], True, []),
           "bob": ("member", "all", [], True, []),
           "carol": ("member", "selected", [P1, P2], True, [P1]),
           "dave": ("member", "all", [], False, [])}
FOLDERS = [
    {"path": "app", "git": True, "kind": "repo", "branch": "main",
     "remotes": [{"name": "origin", "url": f"{GH}/acme/app.git"},
                 {"name": "backup", "url": "https://forge.internal/acme/app.git"}]},
    {"path": "app-mirror", "git": True, "kind": "repo", "branch": "main",
     "remotes": [{"name": "origin", "url": "https://forge.internal/acme/app.git"}]},
    {"path": "svc", "git": True, "kind": "repo", "branch": "main",
     "remotes": [{"name": "origin", "url": "git@github.test:beta/svc.git"}]},
    {"path": "diary", "git": True, "kind": "repo", "branch": "main",
     "remotes": [{"name": "origin", "url": f"{GH}/alice/diary.git"}]},
]


def H(who, space=True):
    h = bearer(f"sbmcp_{who}")
    return {**h, "X-Brain-Space": WS} if space else h


class Runner:
    def __init__(self, fake):
        self.fake = fake
        self.calls = []
        self.live = {}
        fake.routes["GET runner/projects"] = self.handle
        fake.routes["POST runner/sessions"] = self.handle

    def of(self, method, suffix=""):
        return [c for c in self.calls if c[0] == method and c[1].endswith(suffix)]

    def handle(self, req):
        body = json.loads(req.content) if req.content else None
        self.calls.append((req.method, req.url.path, body))
        p = req.url.path
        if p == "/projects":
            return httpx.Response(200, json={"root": "/projects", "results": json.loads(json.dumps(FOLDERS))})
        if p == "/sessions" and req.method == "POST":
            sid = body["id"]
            path = body.get("path") or (body.get("clone") or {}).get("name")
            folder = next((f for f in FOLDERS if f["path"] == path), {"remotes": []})
            self.live[sid] = {"id": sid, "status": "queued", "mode": "worktree", "branch": f"eri/code/{sid[:6]}",
                              "remotes": folder["remotes"]}
            for suffix, m in (("", "GET"), ("/message", "POST"), ("/finish", "POST"), ("/abort", "POST"),
                              ("/approvals/r1", "POST"), ("", "DELETE")):
                self.fake.routes[f"{m} runner/sessions/{sid}{suffix}"] = self.handle
            return httpx.Response(200, json=self.live[sid])
        sid = p.split("/")[2]
        if p.endswith("/message"):
            return httpx.Response(200, json={"queued": False, "started": True})
        if p.endswith("/finish"):
            return httpx.Response(200, json={"action": body["action"], "branch": "eri/code/x", "commit": "abc",
                                             "pr_url": f"{GH}/acme/app/pull/7" if body["action"] == "pr" else None})
        if "/approvals/" in p or p.endswith("/abort") or req.method == "DELETE":
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(200, json=self.live.get(sid, {}))


class Spy:
    def __init__(self):
        self.sent = []

    async def __call__(self, user_id, payload, channel=None, **kw):
        self.sent.append({"user_id": user_id, "payload": payload, **kw})
        return notify.DeliveryResult(user_id=user_id, category=kw.get("category") or "job",
                                     requested="push", delivered=True, notification_id="n1")


@pytest.fixture
def world(fake, monkeypatch, tmp_path):
    """Set up a work space world with alice as owner, bob/carol/dave as members."""
    kf = tmp_path / "approval.key"
    kf.write_text(bytes(range(32)).hex())
    import os
    os.chmod(kf, 0o600)
    for k, v in {"CODE_RUNNER_URL": "http://runner", "CODE_RUNNER_TOKEN": "rt", "CODE_OWNERS": "alice",
                 "CODE_STORE": str(tmp_path / "code.sqlite"), "CODE_WATCH": "0",
                 "OPS_APPROVER_TOKENS": "app-alice,app-bob,app-carol,app-dave",
                 "OPS_APPROVALS_STORE": str(tmp_path / "approvals.sqlite"),
                 "NOTIFY_INBOX_STORE": str(tmp_path / "notifications.sqlite"),
                 "OPS_APPROVAL_KEY_FILE": str(kf), "MODEL_REGISTRY_FILE": "", "MCP_SECRET_KEY": "k" * 40,
                 "CODE_GITHUB_API": "https://api.github.test", "CODE_GITHUB_WEB": GH,
                 "CODE_FORGE_HOSTS": "forge.internal", "CODE_MEMORY": "0", "SPACES_ENABLED": "1"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("MCP_SECRET_KEY_FILE", raising=False)
    monkeypatch.delenv("MODEL_PAID_USERS", raising=False)
    model_registry.reset()
    spaces.reset_cache()
    from assist.code import service as svc
    monkeypatch.setattr(svc, "CLOSE_INLINE", True)
    for u in ("alice", "bob", "carol", "dave", "erin"):
        fake.add_token(f"sbmcp_{u}", u, [u], name=f"app-{u}")
    fake.users = [{"user_id": u, "display_name": u.capitalize(), "kind": "human", "is_admin": u == "alice"}
                  for u in ("alice", "bob", "carol", "dave", "erin")] + [
        {"user_id": SC, "display_name": "Lavoro", "kind": "work"},
        {"user_id": AG, "display_name": "Lavoro agents", "kind": "agent", "owner_id": SC}]
    state = {"gone": set()}

    def ctx(req):
        u = req.url.params.get("as_user")
        if u in state["gone"] or u not in MEMBERS:
            return httpx.Response(404, json={"detail": "space not found"})
        role, scope, pids, code, code_pids = MEMBERS[u]
        return httpx.Response(200, json={
            "personal": False, "role": role, "project_scope": scope,
            "projects": [p["slug"] for p in PROJECTS if p["id"] in pids], "project_ids": pids,
            "code": code, "code_project_ids": code_pids,
            "space": {"id": WS, "kind": "work", "scope_id": SC, "agent_scope": AG, "name": "Lavoro",
                      "instructions": "", "status": "active"},
            "readable": [SC, AG], "writable": [SC, AG]})

    def projects(req):
        u = req.url.params.get("as_user")
        if u not in MEMBERS or u in state["gone"]:
            return httpx.Response(404, json={"detail": "space not found"})
        pids = MEMBERS[u][2]
        return httpx.Response(200, json={"projects": [p for p in PROJECTS if not pids or p["id"] in pids]})

    fake.routes[f"GET mem0/v1/internal/spaces/{WS}/context"] = ctx
    fake.routes[f"GET mem0/v1/internal/spaces/{WS}/projects"] = projects
    spy = Spy()
    monkeypatch.setattr(notify, "notify", spy)
    # alice's saved GitHub connection, linked to the space
    now = time.time()
    forges._q("INSERT INTO code_connections (id, owner, provider, label, base_url, public_url, token_enc, "
              "token_hint, login, check_json, created, updated) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
              ("c0nn0a11ce01", "alice", "github", "Mio", "", "", forges.crypto.encrypt(GH_TOKEN), "github…",
               "alice-gh", '{"ok": true}', now, now))
    forges._q("INSERT INTO code_connections (id, owner, provider, label, base_url, public_url, token_enc, "
              "token_hint, login, check_json, created, updated, space_id, linked_from, linked_by) "
              "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
              ("c0nn0115e001", SC, "github", "Mio", "", "", "", "github…", "alice-gh", '{"ok": true}',
               now, now, WS, "c0nn0a11ce01", "alice"))
    state.update(runner=Runner(fake), notify=spy)
    return state


def _ok(r, code=(200, 201)):
    assert r.status_code in code, r.text
    return r.json()


def _new(client, who="bob", **kw):
    body = {"mode": "worktree", "path": "app", "task": "Fix the login bug", **kw}
    return client.post("/v1/code/sessions", headers=H(who), json=body)


def test_work_session_sends_actor_to_runner(client, world):
    """alice (owner/full-access) creates a work worktree session: runner receives
    owner=w-scope and actor=alice."""
    s = _ok(_new(client, "alice"))
    assert s["space_id"] == WS and s["project_id"] == P1
    create = world["runner"].of("POST", "/sessions")[0][2]
    assert create["owner"] == SC                  # the space owns it
    assert create["actor"] == "alice"             # the person acting


def test_runner_403_full_access_owner_mapped_to_code_error(client, world):
    """Runner answers 403 full_access_owner; API maps it to code.full_access_owner."""
    original_handle = world["runner"].handle

    def runner_403(req):
        if req.method == "POST" and req.url.path == "/sessions":
            return httpx.Response(403, json={
                "error": {
                    "code": "runner.full_access_owner",
                    "message": "full access is only available to profile 'alice'"
                }
            })
        return original_handle(req)

    world["runner"].fake.routes["POST runner/sessions"] = runner_403

    r = client.post("/v1/code/sessions",
                    headers=H("bob"),
                    json={"mode": "worktree", "path": "app", "task": "Fix the bug", "project_id": P1})
    assert r.status_code == 403
    data = r.json()
    assert data.get("error", {}).get("code") == "code.full_access_owner"
    assert "alice" in data.get("error", {}).get("message", "")


def test_runner_403_forbidden_mapped_to_code_error(client, world):
    """Runner answers 403 forbidden; API maps it to code.full_access_owner."""
    original_handle = world["runner"].handle

    def runner_403(req):
        if req.method == "POST" and req.url.path == "/sessions":
            return httpx.Response(403, json={
                "error": {
                    "code": "forbidden",
                    "message": "access denied"
                }
            })
        return original_handle(req)

    world["runner"].fake.routes["POST runner/sessions"] = runner_403

    r = client.post("/v1/code/sessions",
                    headers=H("bob"),
                    json={"mode": "worktree", "path": "app", "task": "Fix the bug", "project_id": P1})
    assert r.status_code == 403
    data = r.json()
    assert data.get("error", {}).get("code") == "code.full_access_owner"
