# SPDX-License-Identifier: MPL-2.0
"""Moving a project to another space — brain-assist (SPEC §57, design §3.7).

eri-brain-api's half (permissions, memories, the move record) is tested in
eri-brain-api/tests/test_project_move.py; here a small double of its internal route
keeps the same phases and statuses, and the SQLite stores are real:

* dry run: counts per kind, what blocks, a plan id; nothing written;
* commit: the chat folder, its chats, the project's ERI Code sessions and
  their chats, artifacts, ended follow-ups, schedules (principal rebuilt)
  change space; open memory episodes are closed;
* leak tests: after the move the personal lists no longer show them, the
  work space's members see the shared ones, a private one only its author;
* move back: every row byte-identical to before;
* a crash between the Postgres part and the SQLite part is finished by
  running the move again;
* fail-closed: an open code session, a colleague's chat moving into someone's
  personal space, a running turn, a stale plan;
* another person: 404 / 403 from eri-brain-api pass through; flag off → 404.
Fictional people only (alice, bob, carol, dave)."""
import json
import sqlite3
import time

import httpx
import pytest

from conftest import bearer

from assist import followups, project_move, spaces
from assist.artifacts import store as art_store
from assist.code import service as code_svc
from assist.history import service as history
from assist.schedules import store as sched_store

WS = "ws_01JABCDEFGHJKMNPQRSTVWXYZ0"
SC, AG = "w-7k2m9q4z", "w-7k2m9q4z-agents"
PID = "pr_01JAAAAAAAAAAAAAAAAAAAAAA1"
PERSONAL = "personal:alice"


def H(who, space=False):
    h = bearer(f"sbmcp_{who}")
    return {**h, "X-Brain-Space": WS} if space else h


class Mem0Move:
    """The internal move route of eri-brain-api, reduced to its contract."""

    def __init__(self):
        self.where = PERSONAL                 # the project's space
        self.moves = {}
        self.n = 0
        self.calls = []
        self.members = {"alice": "owner", "bob": "member"}

    def space(self, sid):
        if sid == PERSONAL:
            return {"id": PERSONAL, "kind": "personal", "name": "Personale", "scope_id": "alice",
                    "role": "owner"}
        return {"id": WS, "kind": "work", "name": "Lavoro", "scope_id": SC, "role": "owner"}

    def __call__(self, req):
        who = req.url.params.get("as_user")
        body = json.loads(req.content)
        self.calls.append((who, body["phase"]))
        if who not in ("alice", "bob"):
            return httpx.Response(404, json={"detail": "space not found"},
                                  headers={"X-Error-Code": "space.not_found"})
        if who == "bob":
            return httpx.Response(403, json={"detail": "owner or admin of both spaces"},
                                  headers={"X-Error-Code": "move.forbidden"})
        pending = next((m for m in self.moves.values() if m["status"] != "done"), None)
        if pending:
            src, dst = pending["source_space_id"], pending["target_space_id"]
        else:
            src, dst = self.where, body["target_space_id"]
        last = max((m for m in self.moves.values() if m["status"] == "done"),
                   key=lambda m: m["n"], default=None)
        pl = {"project": {"id": PID, "slug": "acme-care", "name": "Acme Care", "key": None,
                          "legacy_slug": "acme-care"},
              "links": [{"kind": "code_path", "ref": "acme-care"},
                        {"kind": "repo", "ref": "https://git.example/alice/acme-care.git"}],
              "source": self.space(src), "target": self.space(dst),
              "target_members": sorted(self.members) if dst == WS else ["alice"],
              "counts": {"memories": 3, "journal": 1, "coding_journal": 2, "labels": 1, "links": 2,
                         "repo_links": 1, "legacy_registry": 1, "project_members": 0, "left_behind": 1},
              "reverses": last["id"] if last and last["source_space_id"] == dst
              and last["target_space_id"] == src else None,
              "pending": dict(pending) if pending else None}
        ph = body["phase"]
        if ph == "plan":
            return httpx.Response(200, json=pl)
        if ph == "begin":
            if not pending:
                self.n += 1
                pending = {"id": f"mv_{self.n}", "n": self.n, "status": "started",
                           "source_space_id": src, "target_space_id": dst,
                           "options": body.get("options") or {}, "plan_id": body.get("plan_id"),
                           "reverse_of": pl["reverses"]}
                self.moves[pending["id"]] = pending
            return httpx.Response(200, json={**pl, "move": dict(pending)})
        mv = self.moves.get(body.get("move_id"))
        assert mv is not None and mv is pending
        if ph == "cancel":
            del self.moves[mv["id"]]
            return httpx.Response(200, json={**pl, "move": {**mv, "status": "cancelled"}})
        if ph == "apply":
            if mv["status"] == "started":
                mv["status"] = "pg_done"
                self.where = dst
        elif ph == "finish":
            assert mv["status"] == "pg_done"
            mv.update(status="done", finished_at=time.time(), assist=body.get("assist"))
        return httpx.Response(200, json={**pl, "move": dict(mv)})


@pytest.fixture
def world(fake, monkeypatch, tmp_path):
    for k, f in (("SCHEDULES_STORE", "schedules"), ("FOLLOWUPS_STORE", "followups"),
                 ("OPS_APPROVALS_STORE", "approvals"), ("ARTIFACTS_STORE", "artifacts"),
                 ("CODE_STORE", "code"), ("PROJECT_MOVES_STORE", "moves")):
        monkeypatch.setenv(k, str(tmp_path / f"{f}.sqlite"))
    monkeypatch.setenv("SPACES_ENABLED", "1")
    spaces.reset_cache()
    for u in ("alice", "bob", "carol", "dave"):
        fake.add_token(f"sbmcp_{u}", u, [u], name=f"app-{u}")
    fake.users = [{"user_id": u, "display_name": u.title(), "kind": "human", "is_admin": u == "alice"}
                  for u in ("alice", "bob", "carol", "dave")] + [
        {"user_id": SC, "display_name": "Lavoro", "kind": "work"},
        {"user_id": AG, "display_name": "Lavoro agents", "kind": "agent", "owner_id": SC}]
    m = Mem0Move()
    for sid in (PERSONAL, WS):
        fake.routes[f"POST mem0/v1/internal/spaces/{sid}/projects/{PID}/move"] = m

    def ctx(req):
        u = req.url.params.get("as_user")
        if u not in m.members:
            return httpx.Response(404, json={"detail": "space not found"})
        return httpx.Response(200, json={
            "personal": False, "role": m.members[u], "project_scope": "all", "projects": ["acme-care"],
            "project_ids": [PID] if m.where == WS else [],
            "space": {"id": WS, "kind": "work", "scope_id": SC, "agent_scope": AG, "name": "Lavoro",
                      "instructions": "", "status": "active"},
            "readable": [SC, AG], "writable": [SC, AG]})
    fake.routes[f"GET mem0/v1/internal/spaces/{WS}/context"] = ctx
    fake.routes[f"GET mem0/v1/internal/spaces/{WS}/projects"] = lambda r: httpx.Response(
        200, json={"projects": [{"id": PID, "slug": "acme-care", "name": "Acme Care"}]} if m.where == WS
        else {"projects": []})
    return m


# ── seed: a personal project with a bit of everything ────────────────────────

def seed():
    st = history.store()
    now = time.time()
    folder = st.create_project("alice", "Acme Care", brain_project_id=PID)
    other = st.create_project("alice", "Casa")
    ids = {"folder": folder["id"], "other_folder": other["id"]}
    for key, pid in (("c1", folder["id"]), ("c2", folder["id"]), ("home", other["id"]),
                     ("loose", None)):
        c = st.create_conversation("alice", "chat", title=key, project_id=pid)
        st.add_message(c["id"], "user", f"text of {key}", None)
        ids[key] = c["id"]
    code_conv = st.create_conversation("alice", "code", title="session", category="code")
    ids["code_conv"] = code_conv["id"]
    st.execute("INSERT INTO memory_episodes (id, conversation_id, user_id, channel, from_seq, created, "
               "last, status) VALUES ('ep1', ?, 'alice', 'chat', 1, ?, ?, 'open')", (ids["c1"], now, now))
    c = code_svc._db()
    with c:
        for sid, path, status, conv in (("s1", "acme-care", "finished", ids["code_conv"]),
                                        ("s2", "elsewhere", "idle", None)):
            c.execute("INSERT INTO code_sessions (id, owner, principal, conversation_id, mode, path, status, "
                      "created, updated) VALUES (?,?,?,?,?,?,?,?,?)",
                      (sid, "alice", "{}", conv, "worktree", path, status, now, now))
    c.close()
    a = art_store.store()._conn()
    with a:
        a.execute("INSERT INTO artifacts (id, conversation_id, owner, type, title, latest_version, "
                  "created_at, updated_at) VALUES ('art1', ?, 'alice', 'markdown', 'Doc', 1, ?, ?)",
                  (ids["c1"], now, now))
    a.close()
    f = followups.store()._conn()
    with f:
        f.execute("INSERT INTO followups (id, owner, conversation_id, check_text, max_runs, state, principal, "
                  "created_at, updated_at) VALUES ('f1', 'alice', ?, 'check', 3, 'done', '{}', ?, ?)",
                  (ids["c2"], now, now))
    f.close()
    s = sched_store._db()
    with s:
        s.execute("INSERT INTO schedules (id, owner, name, prompt, spec, cron, conversation_id, enabled, "
                  "principal, created_at, updated_at) VALUES ('sch1', 'alice', 'n', 'p', 'daily', '0 8 * * *', "
                  "?, 0, ?, ?, ?)", (ids["c1"], json.dumps({"user_id": "alice", "scopes": ["alice"],
                                                            "token_name": "schedule:sch1"}), now, now))
    s.close()
    return ids


def snapshot():
    """Every row the move may touch, as stored."""
    out = {}
    conns = project_move._conns()
    for store, table in (("history", "projects"), ("history", "conversations"),
                         ("history", "memory_episodes"), ("code", "code_sessions"),
                         ("artifacts", "artifacts"), ("followups", "followups"),
                         ("schedules", "schedules")):
        out[(store, table)] = sorted(
            (json.dumps(r, sort_keys=True, default=str)
             for r in project_move._q(conns, store, f"SELECT * FROM {table}")))
    return out


def url(sid=PERSONAL):
    return f"/v1/spaces/{sid}/projects/{PID}/move"


def preview(client, who="alice", sid=PERSONAL, target=WS, **kw):
    return client.post(url(sid), headers=H(who), json={"target_space_id": target, "dry_run": True, **kw})


def commit(client, plan, who="alice", sid=PERSONAL, target=WS, **kw):
    return client.post(url(sid), headers=H(who), json={"target_space_id": target, "dry_run": False,
                                                       "plan_id": plan, **kw})


def convs(client, who, space):
    r = client.get("/v1/history/conversations?limit=100", headers=H(who, space))
    assert r.status_code == 200, r.text
    return {c["id"]: c for c in r.json()["results"]}


# ── tests ────────────────────────────────────────────────────────────────────

def test_dry_run_counts_and_writes_nothing(client, world):
    ids = seed()
    before = snapshot()
    r = preview(client)
    assert r.status_code == 200, r.text
    d = r.json()
    n = d["counts"]
    assert (n["chat_folders"], n["chats"], n["code_sessions"], n["artifacts"], n["followups"],
            n["schedules"], n["memory_episodes_closed"]) == (1, 3, 1, 1, 1, 1, 1), n
    assert n["chats_private"] == 3 and n["chats_shared"] == 0         # private by default
    assert n["memories"] == 3 and n["coding_journal"] == 2 and n["labels"] == 1
    assert n["agent_memory_sessions"] is None                          # not reachable here
    assert d["blockers"] == {} and d["plan_id"].startswith("pl_")
    assert preview(client, share_chats=True).json()["counts"]["chats_shared"] == 3
    assert snapshot() == before
    assert all(ph == "plan" for _, ph in world.calls)
    assert ids


def test_move_leak_and_back(client, world):
    ids = seed()
    before = snapshot()
    personal_before = convs(client, "alice", False)
    assert {ids["c1"], ids["c2"], ids["home"]} <= set(personal_before)
    plan = preview(client, share_chats=False).json()["plan_id"]
    r = commit(client, plan)
    assert r.status_code == 200, r.text
    assert r.json()["move"]["status"] == "done"
    assert [ph for _, ph in world.calls][-4:] == ["plan", "begin", "apply", "finish"]

    # Personal no longer lists the moved chats; the rest stays
    mine = convs(client, "alice", False)
    assert not {ids["c1"], ids["c2"], ids["code_conv"]} & set(mine)
    assert {ids["home"], ids["loose"]} <= set(mine)
    # in the work space: alice (the author) sees them, private
    work = convs(client, "alice", True)
    assert {ids["c1"], ids["c2"]} <= set(work)
    assert work[ids["c1"]]["visibility"] == "private" and work[ids["c1"]]["author"] == "alice"
    # bob, a member, does not see a private chat …
    assert not {ids["c1"], ids["c2"]} & set(convs(client, "bob", True))
    # … and never anything of alice's personal space
    assert not {ids["home"], ids["loose"]} & set(convs(client, "bob", True))
    # dave, not a member, is refused the space
    assert client.get("/v1/history/conversations", headers=H("dave", True)).status_code == 404
    # the rows: owner = the work scope, the person in `author`
    st = history.store()
    c1 = st.get_conversation(ids["c1"])
    assert (c1["owner"], c1["space_id"], c1["author"]) == (SC, WS, "alice")
    code_conv = st.get_conversation(ids["code_conv"])
    assert code_conv["project_id"] == ids["folder"]                 # a work session's chat is filed
    s1 = code_svc.row("s1")
    assert (s1["owner"], s1["space_id"], s1["project_id"], s1["author"]) == (SC, WS, PID, "alice")
    assert code_svc.row("s2")["owner"] == "alice"                    # another project's session stays
    sch = sched_store.rows("SELECT * FROM schedules WHERE id='sch1'")[0]
    assert (sch["owner"], sch["space_id"], sch["run_as"], sch["project_id"]) == (SC, WS, "alice", PID)
    p = sch["principal"] if isinstance(sch["principal"], dict) else json.loads(sch["principal"])
    assert (p["user_id"], p["space_id"], p["speaker"]) == (SC, WS, "alice")
    assert st.one("SELECT status FROM memory_episodes WHERE id='ep1'")["status"] == "moved"
    assert world.moves["mv_1"]["assist"]["chats"] == 3

    # back home: the very same rows, except the closed memory episode
    plan = preview(client, sid=WS, target=PERSONAL).json()
    assert plan["reverses"] == "mv_1"
    r = commit(client, plan["plan_id"], sid=WS, target=PERSONAL)
    assert r.status_code == 200, r.text
    after = snapshot()
    for key in before:
        if key == ("history", "memory_episodes"):
            continue
        assert after[key] == before[key], key
    assert set(convs(client, "alice", False)) == set(personal_before)


def test_shared_chats_reach_the_members(client, world):
    ids = seed()
    plan = preview(client, share_chats=True).json()["plan_id"]
    assert commit(client, plan, share_chats=True).status_code == 200
    seen = convs(client, "bob", True)
    assert {ids["c1"], ids["c2"]} <= set(seen)
    assert seen[ids["c1"]]["visibility"] == "project"


def test_resume_after_a_crash_between_the_two_halves(client, world, monkeypatch):
    ids = seed()
    plan = preview(client).json()["plan_id"]
    real = project_move.apply_rows

    def crash(rows, conns=None):
        raise RuntimeError("power cut")
    monkeypatch.setattr(project_move, "apply_rows", crash)
    with pytest.raises(RuntimeError):
        commit(client, plan)
    assert world.moves["mv_1"]["status"] == "pg_done"
    assert history.store().get_conversation(ids["c1"])["owner"] == "alice"   # SQLite untouched
    # the preview shows the pending move; running it again finishes it
    d = preview(client).json()
    assert d["pending"]["id"] == "mv_1"
    monkeypatch.setattr(project_move, "apply_rows", real)
    r = commit(client, None)
    assert r.status_code == 200, r.text
    assert world.moves["mv_1"]["status"] == "done" and len(world.moves) == 1
    assert history.store().get_conversation(ids["c1"])["owner"] == SC
    # and once more: nothing pending, nothing changes
    snap = snapshot()
    assert preview(client, sid=WS, target=PERSONAL).json()["pending"] is None
    assert snapshot() == snap


def test_blocked_moves_are_refused_and_nothing_moves(client, world):
    ids = seed()
    code_svc.update("s2", path="acme-care")                     # an OPEN session of the project
    before = snapshot()
    d = preview(client).json()
    assert d["blockers"] == {"code_open": 1}
    r = commit(client, d["plan_id"])
    assert r.status_code == 409 and r.headers["X-Error-Code"] == "move.blocked", r.text
    assert r.json()["move"]["blockers"]["code_open"] == 1
    assert snapshot() == before and not world.moves
    code_svc.update("s2", status="discarded")
    history.store().set_turn_status(ids["c2"], "alice", "t1", "streaming")
    d = preview(client).json()
    assert d["blockers"] == {"running_turns": 1}
    history.store().set_turn_status(ids["c2"], "alice", "t1", "done")
    # a stale plan id: a chat was added to the project after the preview
    d = preview(client).json()
    history.store().create_conversation("alice", "chat", title="late", project_id=ids["folder"])
    r = commit(client, d["plan_id"])
    assert r.status_code == 409 and r.headers["X-Error-Code"] == "move.plan_changed", r.text
    assert commit(client, preview(client).json()["plan_id"]).status_code == 200


@pytest.fixture
def runner(world, fake, monkeypatch):
    """A fake code-runner for `s2`'s `/finish`, so `close_idle` (SPEC §129)
    can be exercised without a real runner."""
    monkeypatch.setenv("CODE_RUNNER_URL", "http://runner")
    monkeypatch.setenv("CODE_RUNNER_TOKEN", "rt")
    monkeypatch.setattr(code_svc, "CLOSE_INLINE", True)
    calls = []

    def finish(req):
        calls.append((req.url.path, json.loads(req.content)))
        return httpx.Response(200, json={"action": "keep", "branch": "eri/code/x", "commit": "abc"})
    fake.routes["POST runner/sessions/s2/finish"] = finish
    fake.routes["GET runner/sessions/s2"] = lambda r: httpx.Response(200, json={"id": "s2"})
    return calls


def test_idle_session_listed_and_close_idle_unblocks(client, world, runner):
    ids = seed()
    code_svc.update("s2", path="acme-care", title="stray idle")   # idle, of the project
    d = preview(client).json()
    assert d["blockers"] == {"code_open": 1}
    assert d["code_open_sessions"] == [{"id": "s2", "title": "stray idle", "status": "idle",
                                        "closeable": True}]
    r = commit(client, d["plan_id"])
    assert r.status_code == 409 and r.headers["X-Error-Code"] == "move.blocked", r.text
    assert r.json()["move"]["code_open_sessions"][0]["id"] == "s2"
    assert not runner                                             # not called without close_idle

    r = commit(client, d["plan_id"], close_idle=True)
    assert r.status_code == 200, r.text
    assert r.json()["move"]["status"] == "done"
    assert runner == [("/sessions/s2/finish", {"action": "keep", "message": "", "keep_worktree": True})]
    s2 = code_svc.row("s2")
    assert s2["status"] == "finished" and s2["owner"] == SC         # closed AND moved
    assert preview(client, sid=WS, target=PERSONAL).json()["blockers"] == {}


def test_error_session_closes_like_idle(client, world, runner):
    ids = seed()
    code_svc.update("s2", path="acme-care", status="error", title="broke")
    d = preview(client).json()
    assert d["code_open_sessions"] == [{"id": "s2", "title": "broke", "status": "error",
                                        "closeable": True}]
    r = commit(client, d["plan_id"], close_idle=True)
    assert r.status_code == 200, r.text
    assert code_svc.row("s2")["status"] == "finished"
    assert runner[0][1]["keep_worktree"] is True


def test_running_session_still_blocks_even_with_close_idle(client, world, runner):
    ids = seed()
    code_svc.update("s2", path="acme-care", status="running", title="busy")
    d = preview(client).json()
    assert d["code_open_sessions"] == [{"id": "s2", "title": "busy", "status": "running",
                                        "closeable": False}]
    r = commit(client, d["plan_id"], close_idle=True)
    assert r.status_code == 409 and r.headers["X-Error-Code"] == "move.blocked", r.text
    assert not runner                                              # never called for a running session
    assert code_svc.row("s2")["status"] == "running"


def test_close_idle_runner_failure_leaves_it_blocking(client, world, runner, fake):
    ids = seed()
    code_svc.update("s2", path="acme-care", title="flaky")
    fake.routes["POST runner/sessions/s2/finish"] = lambda r: httpx.Response(
        502, json={"error": {"code": "code.runner_error", "message": "down"}})
    d = preview(client).json()
    r = commit(client, d["plan_id"], close_idle=True)
    assert r.status_code == 409 and r.headers["X-Error-Code"] == "move.blocked", r.text
    assert code_svc.row("s2")["status"] == "idle"                   # not marked finished


def test_close_idle_closes_nothing_when_closing_is_not_enough(client, world, runner):
    ids = seed()
    code_svc.update("s2", path="acme-care", title="stray idle")
    d = preview(client).json()
    # a stale preview: nothing is closed (the session still blocks)
    history.store().create_conversation("alice", "chat", title="late", project_id=ids["folder"])
    r = commit(client, d["plan_id"], close_idle=True)
    assert r.status_code == 409 and r.headers["X-Error-Code"] == "move.blocked", r.text
    assert not runner
    # another blocker besides the idle session: still nothing closed
    history.store().set_turn_status(ids["c2"], "alice", "t1", "streaming")
    d = preview(client).json()
    assert set(d["blockers"]) == {"code_open", "running_turns"}
    r = commit(client, d["plan_id"], close_idle=True)
    assert r.status_code == 409 and r.headers["X-Error-Code"] == "move.blocked", r.text
    assert not runner and code_svc.row("s2")["status"] == "idle"


def test_a_colleagues_chat_never_goes_into_a_personal_space(client, world):
    ids = seed()
    assert commit(client, preview(client, share_chats=True).json()["plan_id"],
                  share_chats=True).status_code == 200
    # bob writes a chat in the project, in the work space
    folder = ids["folder"]
    st = history.store()
    st.create_conversation(SC, "chat", title="bob's", project_id=folder, space_id=WS, author="bob",
                           visibility="project")
    d = preview(client, sid=WS, target=PERSONAL).json()
    assert d["blockers"] == {"foreign_content": 1}
    r = commit(client, d["plan_id"], sid=WS, target=PERSONAL)
    assert r.status_code == 409 and r.headers["X-Error-Code"] == "move.blocked"
    assert st.get_conversation(ids["c1"])["owner"] == SC              # nothing moved


def test_other_people_and_the_flag(client, world, monkeypatch):
    seed()
    r = preview(client, who="dave")
    assert r.status_code == 404 and r.headers["X-Error-Code"] == "space.not_found", r.text
    r = preview(client, who="bob")
    assert r.status_code == 403 and r.headers["X-Error-Code"] == "move.forbidden", r.text
    r = client.post(url(), json={"target_space_id": WS})
    assert r.status_code == 401
    monkeypatch.setenv("SPACES_ENABLED", "0")
    r = preview(client)
    assert r.status_code == 404 and r.json()["error"]["code"] == "spaces.disabled"


def test_names_of_a_personal_code_session():
    pl = {"project": {"slug": "acme-care"}, "links": [
        {"kind": "code_path", "ref": "clients/acme"}, {"kind": "graph_repo", "ref": "acme-graph"},
        {"kind": "repo", "ref": "git@git.example:alice/acme-api.git"}]}
    names = project_move._names(pl)
    assert {"acme-care", "clients/acme", "acme", "acme-graph", "acme-api"} <= names
    ok = project_move._session_matches
    assert ok({"path": "acme-api"}, names, set())
    assert ok({"path": "/clients/acme/"}, names, set())
    assert ok({"path": "x", "first_context": json.dumps({"graph_repo": "acme-graph"})}, names, set())
    assert ok({"path": "x", "conversation_id": "c9"}, names, {"c9"})
    assert not ok({"path": "acme-care-old"}, names, set())
    assert not ok({"path": "x", "first_context": "not json"}, names, set())
    _ = sqlite3
