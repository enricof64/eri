# SPDX-License-Identifier: MPL-2.0
"""The code world joins projects (SPEC §55, design spaces-and-work §2.4, §3.1,
§9.1 PR 8; owner decisions 4, 8, 9).

* golden: what the ERI Code owner reads and causes in Personal is the same as
  on main (`golden_personal_code.json`, produced on main from
  `spaces_code_golden.py`), with the flag off AND on; regenerated once for the owner's per-surface
  sampling (`local_models`: Code plain top_p 0.95 instead of the old style's 0.8, no presence_penalty);
* access by space role in a work space: owners/admins, a member with the
  `code` flag, a project-scoped member in their code projects; nobody else;
* only a project's PRIMARY repo: catalog rows mapped by remote / code_path,
  a mirror-only folder is not the project's, a mirror is never a push target;
  the space's connection (a linked one) gives the token at use time;
* sessions shared with the project by default, private on request; leak
  tests both ways (personal ↔ work, project ↔ project);
* approvals and pushes go to the PERSON who drove the run, with the space;
* a person who leaves stops the running work (`space.member_gone`).
Fictional people only (alice, bob, carol, dave, erin)."""
import asyncio
import json
import os
import time
from pathlib import Path

import httpx
import pytest

import spaces_code_golden as cg
from conftest import bearer

from assist import approvals, model_registry, notify, spaces
from assist.auth import Principal
from assist.code import forges
from assist.code import service as svc
from assist.history import service as history
from assist.mcp_client import crypto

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
#: who: (role, project_scope, project ids, code flag, code project ids)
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
    kf = tmp_path / "approval.key"
    kf.write_text(bytes(range(32)).hex())
    import os
    os.chmod(kf, 0o600)
    for k, v in {"CODE_RUNNER_URL": "http://runner", "CODE_RUNNER_TOKEN": "rt", "CODE_OWNERS": "alice",
                 "CODE_STORE": str(tmp_path / "code.sqlite"), "CODE_WATCH": "0",
                 "OPS_APPROVER_TOKENS": "app-alice,app-bob,app-carol,app-dave",
                 "OPS_APPROVALS_STORE": str(tmp_path / "approvals.sqlite"),
                 "NOTIFY_INBOX_STORE": str(tmp_path / "notifications.sqlite"),
                 "OPS_APPROVAL_KEY_FILE": str(kf), "MODEL_REGISTRY_FILE": "", "CODE_MODEL": "eri-nothink", "MCP_SECRET_KEY": "k" * 40,
                 "CODE_GITHUB_API": "https://api.github.test", "CODE_GITHUB_WEB": GH,
                 "CODE_FORGE_HOSTS": "forge.internal", "CODE_MEMORY": "0", "SPACES_ENABLED": "1"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("MCP_SECRET_KEY_FILE", raising=False)
    monkeypatch.delenv("MODEL_PAID_USERS", raising=False)
    model_registry.reset()
    spaces.reset_cache()
    monkeypatch.setattr(svc, "CLOSE_INLINE", True)
    for u in ("alice", "bob", "carol", "dave", "erin"):
        fake.add_token(f"sbmcp_{u}", u, [u], name=f"app-{u}")
    fake.add_token("sbmcp_bobcron", "bob", ["bob"], name="cron-bob")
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
    # alice's saved GitHub connection, linked to the space (SPEC §54.7)
    now = time.time()
    forges._q("INSERT INTO code_connections (id, owner, provider, label, base_url, public_url, token_enc, "
              "token_hint, login, check_json, created, updated) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
              ("c0nn0a11ce01", "alice", "github", "Mio", "", "", crypto.encrypt(GH_TOKEN), "github…",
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


def _principal(who, space=True):
    p = Principal(user_id=who, scopes=(who,), token_name=f"app-{who}", declared_scope=who,
                  display_name=who.capitalize())
    return asyncio.run(spaces.apply(p, WS)) if space else p


# ── golden: ERI Code in Personal is exactly main's ───────────────────────────

@pytest.mark.parametrize("on", [False, True])
def test_personal_code_identical_to_main(client, fake, monkeypatch, tmp_path, on):
    spaces.reset_cache()
    if on:
        monkeypatch.setenv("SPACES_ENABLED", "1")
    else:
        monkeypatch.delenv("SPACES_ENABLED", raising=False)
    w = cg.build(client, fake, monkeypatch, tmp_path)
    path = Path(__file__).with_name("golden_personal_code.json")
    snap = cg.snapshot(client, w)
    if os.getenv("REGEN_GOLDEN") == "1" and not on:
        # an intended change of what ERI Code in Personal sees: rewrite the golden
        path.write_text(json.dumps(snap, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
    assert snap == json.loads(path.read_text())


# ── who may use ERI Code in a work space ─────────────────────────────────────

def test_access_by_space_role(client, world):
    assert _ok(client.get("/v1/code/catalog", headers=H("alice")))["space_id"] == WS     # owner, by role
    assert _ok(client.get("/v1/code/catalog", headers=H("bob")))["space_id"] == WS       # member + flag
    r = client.get("/v1/code/catalog", headers=H("dave"))                                # member, no flag
    assert r.status_code == 403 and "code.space_forbidden" in r.text
    assert client.get("/v1/code/catalog", headers=H("erin")).status_code == 404          # not a member
    r = client.get("/v1/code/catalog", headers={**bearer("sbmcp_bobcron"), "X-Brain-Space": WS})
    assert r.status_code == 403 and "code.client_forbidden" in r.text                    # not bob's app
    # bob is not a Code owner: nothing in his personal space
    assert client.get("/v1/code/catalog", headers=H("bob", False)).status_code == 403
    # install-wide maintenance stays personal
    assert client.get("/v1/code/maintenance", headers=H("alice")).status_code == 409


def test_catalog_only_primary_repos_of_code_projects(client, world):
    cat = _ok(client.get("/v1/code/catalog", headers=H("bob")))
    rows = {r["path"]: r for r in cat["projects"]}
    # the mirror-only folder and the personal repo are not the space's
    assert set(rows) == {"app", "svc"}
    assert rows["app"]["project_id"] == P1 and rows["svc"]["project_id"] == P2
    # push targets: the primary only (never the Forgejo mirror), through the space's link
    assert [(t["remote"], t["connection_id"]) for t in rows["app"]["push_targets"]] == [("origin", "c0nn0115e001")]
    assert rows["app"]["project"]["primary"]["url"] == f"{GH}/acme/app"
    assert [c["id"] for c in cat["connections"]] == ["c0nn0115e001"] and GH_TOKEN not in json.dumps(cat)
    sp = {p["id"]: p for p in cat["space_projects"]}
    assert set(sp) == {P1, P2} and sp[P1]["local"] and sp[P2]["primary"]["confirmed"] is False   # docs: no repo
    # a project-scoped member sees only the projects where they have ERI Code
    cat = _ok(client.get("/v1/code/catalog", headers=H("carol")))
    assert [r["path"] for r in cat["projects"]] == ["app"]
    assert [p["id"] for p in cat["space_projects"]] == [P1]
    # the same in /projects; connections and capabilities are the space's
    assert [r["path"] for r in _ok(client.get("/v1/code/projects", headers=H("bob")))["results"]] == ["app", "svc"]
    conns = _ok(client.get("/v1/code/connections", headers=H("bob")))
    assert [c["id"] for c in conns["connections"]] == ["c0nn0115e001"] and conns["can_manage"] is False
    caps = _ok(client.get("/v1/code/capabilities", headers=H("bob")))
    assert caps["providers"]["github"]["usable"] and list(caps["finish_actions"]) == ["worktree"]


def test_session_opens_on_the_primary_only(client, world, fake):
    s = _ok(_new(client))
    assert s["space_id"] == WS and s["project_id"] == P1 and s["author"] == "bob"
    assert s["visibility"] == "project" and s["can_manage"] is True
    create = world["runner"].of("POST", "/sessions")[0][2]
    assert create["owner"] == SC                                   # the space owns it, as every work row
    assert create["meta"]["space_id"] == WS and create["meta"]["project_id"] == P1
    # a folder that is only the mirror, a personal repo, a project without a repo: refused
    assert "code.project_required" in _new(client, path="app-mirror").text
    assert "code.project_required" in _new(client, path="diary").text
    assert "code.not_primary" in _new(client, path="app-mirror", project_id=P1).text
    assert _new(client, path="svc", project_id=P3).status_code == 404
    # no new repositories in a work space; in-place edits only for owners/admins
    assert "code.mode_work" in _new(client, mode="direct").text
    d = _ok(_new(client, "alice", mode="direct"))
    assert d["project_id"] == P1
    assert d["mode"] == "direct" and d["status"] == "pending_approval"    # starts after the phone approval
    assert "code.mode_work" in _new(client, mode="new", slug="x").text
    # carol (project-scoped) may code in Acme, not in Beta
    assert _new(client, "carol").status_code == 200
    assert _new(client, "carol", path="svc").status_code == 422
    assert _new(client, "carol", path="svc", project_id=P2).status_code == 404
    # `visibility` alone is refused in the personal space
    assert "code.work_only" in client.post("/v1/code/sessions", headers=H("alice", False), json={
        "mode": "worktree", "path": "app", "task": "x", "visibility": "private"}).text
    # SPEC §128: a `project_id` names its space, so the session opens there without the header
    from assist import project_spaces
    project_spaces.reset()
    fake.routes["GET mem0/v1/internal/spaces"] = lambda req: httpx.Response(200, json={
        "spaces": [{"id": WS, "kind": "work", "name": "Lavoro", "status": "active"}]})
    fake.routes["GET mem0/v1/internal/spaces/personal:alice/projects"] = \
        lambda req: httpx.Response(200, json={"projects": []})
    s2 = _ok(client.post("/v1/code/sessions", headers=H("alice", False), json={
        "mode": "worktree", "path": "app", "task": "x", "project_id": P1}))
    assert s2["space_id"] == WS and s2["project_id"] == P1 and s2["author"] == "alice"
    project_spaces.reset()


def test_clone_through_the_space_connection(client, world):
    body = {"mode": "clone", "connection_id": "c0nn0115e001", "repo_owner": "acme", "repo_name": "app",
            "task": "x"}
    assert "code.project_required" in client.post("/v1/code/sessions", headers=H("bob"), json=body).text
    s = _ok(client.post("/v1/code/sessions", headers=H("bob"), json={**body, "project_id": P1}))
    clone = world["runner"].of("POST", "/sessions")[-1][2]["clone"]
    assert clone["forge"]["token"] == GH_TOKEN                     # read from alice's row, at use time
    assert s["project_id"] == P1
    # another repository than the primary, or the personal connection: refused
    r = client.post("/v1/code/sessions", headers=H("bob"),
                    json={**body, "project_id": P1, "repo_name": "other"})
    assert r.status_code == 422 and "code.not_primary" in r.text
    r = client.post("/v1/code/sessions", headers=H("bob"),
                    json={**body, "project_id": P1, "connection_id": "c0nn0a11ce01"})
    assert r.status_code == 404


def test_leaks_both_ways(client, world):
    work = _ok(_new(client, "alice"))
    personal = _ok(client.post("/v1/code/sessions", headers=H("alice", False),
                               json={"mode": "worktree", "path": "diary", "task": "Personal"}))
    assert "space_id" not in personal
    assert [s["id"] for s in _ok(client.get("/v1/code/sessions", headers=H("alice", False)))["results"]] \
        == [personal["id"]]
    assert [s["id"] for s in _ok(client.get("/v1/code/sessions", headers=H("alice")))["results"]] == [work["id"]]
    assert client.get(f"/v1/code/sessions/{work['id']}", headers=H("alice", False)).status_code == 404
    assert client.get(f"/v1/code/sessions/{personal['id']}", headers=H("alice")).status_code == 404
    assert client.get(f"/v1/code/sessions/{personal['id']}", headers=H("bob")).status_code == 404
    # the conversations follow: the work one is the project's, never in Personal
    pconvs = [c["id"] for c in _ok(client.get("/v1/history/conversations", headers=H("alice", False)))["results"]]
    assert personal["conversation_id"] in pconvs and work["conversation_id"] not in pconvs
    conv = history.store().get_conversation(work["conversation_id"])
    assert conv["space_id"] == WS and conv["author"] == "alice" and conv["visibility"] == "project"
    folder = history.store().get_project(conv["project_id"])
    assert folder["brain_project_id"] == P1 and folder["space_id"] == WS and folder["name"] == "Acme"
    # a non-member sees nothing
    assert client.get(f"/v1/code/sessions/{work['id']}", headers=H("erin")).status_code == 404


def test_project_sessions_are_shared_private_ones_are_not(client, world):
    shared = _ok(_new(client, "alice"))
    private = _ok(_new(client, "alice", visibility="private"))
    beta = _ok(_new(client, "alice", path="svc"))
    ids = lambda who: {s["id"] for s in _ok(client.get("/v1/code/sessions", headers=H(who)))["results"]}  # noqa: E731
    assert ids("alice") == {shared["id"], private["id"], beta["id"]}
    assert ids("bob") == {shared["id"], beta["id"]}
    assert ids("carol") == {shared["id"]}                         # Acme only (Beta: no ERI Code there)
    assert client.get(f"/v1/code/sessions/{private['id']}", headers=H("bob")).status_code == 404
    assert client.get(f"/v1/code/sessions/{beta['id']}", headers=H("carol")).status_code == 404
    # bob continues the shared session: he drives the next run
    _ok(client.post(f"/v1/code/sessions/{shared['id']}/message", headers=H("bob"), json={"text": "and tests"}))
    assert svc.row(shared["id"])["driver"] == "bob"
    # the private chat is its author's too
    bob_convs = [c["id"] for c in _ok(client.get("/v1/history/conversations", headers=H("bob")))["results"]]
    assert shared["conversation_id"] in bob_convs and private["conversation_id"] not in bob_convs
    # only the author or an admin rearranges: bob can neither delete nor hide alice's session
    assert client.delete(f"/v1/code/sessions/{shared['id']}", headers=H("bob")).status_code == 403
    assert client.patch(f"/v1/code/sessions/{shared['id']}", headers=H("bob"),
                        json={"visibility": "private"}).status_code == 403
    out = _ok(client.patch(f"/v1/code/sessions/{shared['id']}", headers=H("alice"),
                           json={"visibility": "private"}))
    assert out["visibility"] == "private"
    assert history.store().get_conversation(shared["conversation_id"])["visibility"] == "private"
    assert client.get(f"/v1/code/sessions/{shared['id']}", headers=H("bob")).status_code == 404
    assert client.patch(f"/v1/code/sessions/{shared['id']}", headers=H("alice", False),
                        json={"visibility": "private"}).status_code == 404


def test_approvals_and_pushes_go_to_the_person(client, world):
    s = _ok(_new(client, "alice"))
    _ok(client.post(f"/v1/code/sessions/{s['id']}/message", headers=H("bob"), json={"text": "go on"}))
    asyncio.run(svc.handle(s["id"], {"type": "approval_pending", "request_id": "r1", "reason": "bash",
                                     "args": "make test", "seq": 1}))
    a = approvals.get(json.loads(svc.row(s["id"])["approvals"])["r1"])
    assert a["space_id"] == WS and a["requested_by"] == "bob" and a["owner"] == SC
    asyncio.run(svc.handle(s["id"], {"type": "done", "seq": 2, "status": "ok", "text": "fatto"}))
    done = [n for n in world["notify"].sent if n.get("category") == "job"]
    assert [(n["user_id"], n["space"]["id"]) for n in done] == [("bob", WS)]
    assert all(n["user_id"] != SC for n in world["notify"].sent)
    # the draft PR: the primary, through the space's link; alice's token read at use time
    pr = _ok(client.post(f"/v1/code/sessions/{s['id']}/finish", headers=H("bob"),
                         json={"action": "pr"}))
    assert pr["target"]["connection_id"] == "c0nn0115e001" and pr["target"]["remote"] == "origin"
    assert GH_TOKEN not in json.dumps(pr)
    ok, msg, url = asyncio.run(svc.execute_approved(approvals.get(pr["approval_id"])))
    assert ok and url.endswith("/pull/7")
    fin = world["runner"].of("POST", "/finish")[-1][2]
    assert fin["forge"]["token"] == GH_TOKEN and fin["forge"]["repo"] == "app"
    # a mirror remote is never a target
    assert client.post(f"/v1/code/sessions/{s['id']}/finish", headers=H("bob"),
                       json={"action": "pr", "remote": "backup"}).status_code in (409, 422)


def test_member_gone_stops_running_work(client, world):
    s = _ok(_new(client, "bob"))
    world["gone"].add("bob")
    spaces.reset_cache()
    asyncio.run(svc.handle(s["id"], {"type": "approval_pending", "request_id": "r1", "reason": "bash",
                                     "args": "rm -rf build", "seq": 1}))
    calls = [(c[0], c[1]) for c in world["runner"].calls]
    assert ("POST", f"/sessions/{s['id']}/approvals/r1") in calls          # denied, not left waiting
    assert ("POST", f"/sessions/{s['id']}/abort") in calls
    assert "r1" not in json.loads(svc.row(s["id"])["approvals"])           # no approval for a leaver
    msgs = [m["content"] for m in history.store().execute(
        "SELECT content FROM messages WHERE conversation_id=?", (s["conversation_id"],))]
    assert any("bob" in m and ("spazio" in m or "space" in m) for m in msgs)
    # no push for the leaver; a queued follow-up of theirs does not run
    before = len(world["notify"].sent)
    stop = asyncio.run(svc.handle(s["id"], {"type": "done", "seq": 2, "status": "ok", "text": "x", "more": True}))
    assert stop is True and len(world["notify"].sent) == before
    # another project member resumes it: the next run is theirs
    _ok(client.post(f"/v1/code/sessions/{s['id']}/resume", headers=H("alice"), json={"text": "continua"}))
    assert svc.row(s["id"])["driver"] == "alice"


def test_member_gone_at_watcher_start(client, world, monkeypatch):
    s = _ok(_new(client, "bob"))
    svc.update(s["id"], status="running")
    world["gone"].add("bob")
    spaces.reset_cache()

    async def no_events(sid, after, keepalive=False):
        raise AssertionError("the watcher must stop before following the run")
        yield {}  # pragma: no cover
    monkeypatch.setattr(svc, "runner_events", no_events)
    asyncio.run(svc._watch(s["id"]))
    assert svc.row(s["id"])["status"] == "idle"
    assert ("POST", f"/sessions/{s['id']}/abort") in [(c[0], c[1]) for c in world["runner"].calls]


def test_code_permission_lost_stops_like_leaving(client, world, monkeypatch):
    s = _ok(_new(client, "carol"))
    monkeypatch.setitem(MEMBERS, "carol", ("member", "selected", [P1, P2], True, [P2]))
    spaces.reset_cache()
    assert client.get(f"/v1/code/sessions/{s['id']}", headers=H("carol")).status_code == 404
    with pytest.raises(Exception) as e:
        asyncio.run(svc.acting(svc.row(s["id"])))
    assert getattr(e.value, "code", "") == "code.permission_gone"


def test_work_skills_and_journal(client, world, monkeypatch):
    from assist import skills
    seen = []
    monkeypatch.setattr(skills, "for_code", lambda user, work=False: seen.append((user, work)) or [])
    _ok(_new(client, "bob"))
    assert seen == [("bob", True)]
    posted = []

    def journal(req):
        posted.append(json.loads(req.content))
        return httpx.Response(200, json={"ok": True})
    world["runner"].fake.routes["POST mem0/v1/sessions/"] = journal
    monkeypatch.setenv("CODE_MEMORY", "1")
    shared = _ok(_new(client, "bob"))
    private = _ok(_new(client, "bob", visibility="private"))
    for s in (shared, private):
        _ok(client.post(f"/v1/code/sessions/{s['id']}/finish", headers=H("bob"), json={"action": "keep"}))
    # the space's journal, keyed by the project; a private session writes none
    assert [(j["user_id"], j["project"], j["session_id"]) for j in posted] == [(SC, "acme", shared["id"])]


# ── files the agent shared (SPEC §137): the session's own visibility ────────

def test_shared_files_follow_the_session_visibility(client, world, fake):
    s = _ok(_new(client, "bob"))
    private = _ok(_new(client, "bob", visibility="private"))
    for sid in (s["id"], private["id"]):
        fake.routes[f"GET runner/sessions/{sid}/shared/0123456789ab"] = lambda req: httpx.Response(
            200, content=b"APK", headers={"content-type": "application/vnd.android.package-archive",
                                          "content-disposition": 'attachment; filename="a.apk"'})
    url = f"/v1/code/sessions/{s['id']}/shared/0123456789ab"
    # a project session: bob and alice (members with Code); with the header or a plain link's ?space=
    assert client.get(url, headers=H("bob")).content == b"APK"
    r = client.get(url + f"?space={WS}", headers=H("alice", False))
    assert r.status_code == 200 and r.content == b"APK"
    # without naming the space it is not a personal session: 404
    assert client.get(url, headers=H("alice", False)).status_code == 404
    # not a member / no Code flag: refused
    assert client.get(url + f"?space={WS}", headers=H("erin", False)).status_code == 404
    assert client.get(url, headers=H("dave")).status_code == 403
    # a private session: its author only
    purl = f"/v1/code/sessions/{private['id']}/shared/0123456789ab"
    assert client.get(purl, headers=H("bob")).status_code == 200
    assert client.get(purl, headers=H("alice")).status_code == 404
    assert client.get(purl + f"?space={WS}", headers=H("alice", False)).status_code == 404


def test_server_tools_on_request_in_a_space(client, world, fake):
    """SPEC §143: the runner learns who drives the session and their role; the
    host-access request carries the role to the dry run and to the approval."""
    s = _ok(_new(client, "alice"))
    sid = s["id"]
    meta = world["runner"].of("POST", "/sessions")[-1][2]["meta"]
    assert meta["viewer"] == "alice" and meta["space_manager"] is True
    _ok(client.post(f"/v1/code/sessions/{sid}/message", headers=H("bob"), json={"text": "go on"}))
    msg = world["runner"].of("POST", "/message")[-1][2]
    assert msg["driver"] == "bob" and msg["driver_manager"] is False
    calls = []

    def host_access(req):
        body = json.loads(req.content)
        calls.append(body)
        if body.get("dry_run") and not body.get("manager"):
            return httpx.Response(403, json={"error": {"code": "host.forbidden", "message": "owner or admin"}})
        return httpx.Response(200, json={"host_access": {"state": "on" if body.get("approval_id") else "off"}})

    fake.routes[f"POST runner/sessions/{sid}/host-access"] = host_access
    r = client.post(f"/v1/code/sessions/{sid}/host-access", headers=H("bob"), json={"enable": True})
    assert r.status_code == 403 and r.json()["error"]["code"] == "code.host_forbidden"
    assert calls[-1]["by"] == "bob" and calls[-1]["manager"] is False
    out = _ok(client.post(f"/v1/code/sessions/{sid}/host-access", headers=H("alice"),
                          json={"enable": True, "reason": "deploy"}))
    assert out["status"] == "approval_pending"
    assert svc.row(sid)["driver"] == "alice"          # the host actions' approvals reach alice
    ok, _msg, _ = asyncio.run(svc.execute_approved(approvals.get(out["approval_id"])))
    assert ok and calls[-1]["manager"] is True and calls[-1]["by"] == "alice" and calls[-1]["approval_id"]
