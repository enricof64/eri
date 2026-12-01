# SPDX-License-Identifier: AGPL-3.0-only
"""Moving a project between spaces (SPEC §57): an in-memory double of
``project_move.PgMoveStore``, a minimal app with the real routers, and the
scenarios.

Like ``spaces_harness``, the SAME scenarios run offline (``test_project_move.py``,
``MemoryMoveStore``) and against real Postgres (``pg_move_check.py``, on a
throwaway copy of the production schema), which is what proves the SQL.

Memories are handled through a tiny adapter (`Mem`) so that the scenarios do
not care whether a memory is a dict here or a row of ``mem0_memories`` there.
"""
from __future__ import annotations

import copy
import itertools
from typing import Any, Callable, Dict, List, Mapping, Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from brain_core.auth.actor import Actor
from brain_core.scopes import ownership as own
from brain_core.scopes import spaces as sp

import project_move as mv_api
import projects as projects_api
import spaces as api
from spaces_harness import H


class MemoryMoveStore:
    """Same contract as PgMoveStore, over a MemorySpaceStore and a dict of
    memory payloads (id -> payload)."""

    def __init__(self, space_store, memories: Dict[str, Dict[str, Any]],
                 graph: Optional[Dict[str, str]] = None):
        self.ss = space_store
        self.memories = memories
        self.graph = graph if graph is not None else {}
        self.moves: Dict[str, Dict[str, Any]] = {}
        self._t = itertools.count(1)
        self.fail_apply = False

    @staticmethod
    def _tagged(p, slug):
        return p.get("project") == slug or (p.get("metadata") or {}).get("project") == slug

    @staticmethod
    def _labelled(p, slug):
        return isinstance(p.get("tags"), list) and slug in p["tags"]

    def memory_counts(self, slug, scopes):
        out: Dict[str, Dict[str, int]] = {}
        for p in self.memories.values():
            if p.get("user_id") not in scopes:
                continue
            if self._tagged(p, slug):
                k = mv_api.kind_of(p.get("type") or "memory")
            elif self._labelled(p, slug):
                k = "labels"
            else:
                continue
            out.setdefault(p["user_id"], {})[k] = out.get(p["user_id"], {}).get(k, 0) + 1
        return out

    def _open(self, pid):
        return next((m for m in self.moves.values() if m["project_id"] == pid
                     and m["status"] != mv_api.STATUS_DONE), None)

    def open_move(self, pid):
        m = self._open(pid)
        return copy.deepcopy(m) if m else None

    def last_done(self, pid):
        done = [m for m in self.moves.values() if m["project_id"] == pid
                and m["status"] == mv_api.STATUS_DONE]
        return copy.deepcopy(max(done, key=lambda m: m["finished_at"])) if done else None

    def get_move(self, mid):
        m = self.moves.get(mid)
        return copy.deepcopy(m) if m else None

    def list_moves(self, pid, limit=20):
        rows = sorted((m for m in self.moves.values() if m["project_id"] == pid),
                      key=lambda m: m["created_at"], reverse=True)
        return copy.deepcopy(rows[:limit])

    def begin(self, row):
        m = self._open(row["project_id"])
        if m:
            return copy.deepcopy(m)
        t = next(self._t)
        self.moves[row["id"]] = {**copy.deepcopy(dict(row)), "status": mv_api.STATUS_STARTED,
                                 "record": {}, "created_at": t, "updated_at": t,
                                 "finished_at": None}
        return copy.deepcopy(self.moves[row["id"]])

    def apply(self, mid, restore_members):
        m = self.moves[mid]
        if m["status"] != mv_api.STATUS_STARTED:
            return copy.deepcopy(m)
        if self.fail_apply:                        # a crash: nothing is written
            raise RuntimeError("simulated crash in apply")
        pid = m["project_id"]
        self.ss.projects[pid]["space_id"] = m["target_space_id"]
        dropped = [{"user_id": u, "role": r} for u, r in sorted(self.ss.pmembers.pop(pid, {}).items())]
        for x in restore_members:
            self.ss.pmembers.setdefault(pid, {})[x["user_id"]] = x["role"]
        ids = []
        for i, p in self.memories.items():
            if p.get("user_id") == m["source_scope"] and (self._tagged(p, m["slug"])
                                                         or self._labelled(p, m["slug"])):
                p["user_id"] = m["target_scope"]
                ids.append(i)
                if self.graph.get(i) == m["source_scope"]:
                    self.graph[i] = m["target_scope"]
        m["record"] = {**m["record"], "memory_ids": sorted(ids), "members_dropped": dropped,
                       "members_restored": [dict(x) for x in restore_members]}
        m["status"] = mv_api.STATUS_PG_DONE
        return copy.deepcopy(m)

    def cancel(self, mid):
        m = self.moves.get(mid)
        if not m or m["status"] != mv_api.STATUS_STARTED:
            return False
        del self.moves[mid]
        return True

    def finish(self, mid, assist):
        m = self.moves[mid]
        if m["status"] != mv_api.STATUS_PG_DONE:
            return copy.deepcopy(m)
        m["record"] = {**m["record"], "assist": dict(assist or {})}
        m["status"] = mv_api.STATUS_DONE
        m["finished_at"] = next(self._t)
        return copy.deepcopy(m)


def build_move_client(store, mstore, get_registry: Callable[[], Mapping[str, Any]],
                      env: Optional[Dict[str, str]] = None,
                      ticket_count: Optional[Callable[[str], int]] = None) -> TestClient:
    """The spaces, projects and move routers. `X-Test-User` is the caller of
    the public routes; the internal move route needs `X-Test-Service: 1`."""
    env = {"SPACES_ENABLED": "1"} if env is None else env

    def any_actor(request: Request) -> Actor:
        if request.headers.get("X-Test-Service") == "1":
            return Actor(user_id="svc", is_admin=True, via="service", scopes=["all"])
        uid = (request.headers.get("X-Test-User") or "").strip().lower()
        d = (get_registry().get("users") or {}).get(uid)
        if not d or not d.get("active"):
            raise HTTPException(401, "unknown test user")
        return Actor(user_id=uid, is_admin=bool(d.get("is_admin")), via="oidc", scopes=[uid])

    def admin_only(request: Request) -> Actor:
        act = any_actor(request)
        if not act.is_admin:
            raise HTTPException(403, "administrator privileges required")
        return act

    def require_service(request: Request) -> Actor:
        if request.headers.get("X-Test-Service") != "1":
            raise HTTPException(403, "service credential required")
        return any_actor(request)

    app = FastAPI()
    spaces_router = api.make_router(
        get_store=lambda: store, any_actor=any_actor, admin_only=admin_only,
        get_registry=get_registry, refresh=lambda: None, list_memories=lambda s, n: [], env=env,
        require_service=require_service)
    app.include_router(spaces_router)
    app.include_router(projects_api.make_router(
        get_store=lambda: store, any_actor=any_actor, get_registry=get_registry,
        spaces_router=spaces_router, refresh=lambda: None, require_service=require_service))
    app.include_router(mv_api.make_router(
        get_store=lambda: store, get_move_store=lambda: mstore, get_registry=get_registry,
        spaces_router=spaces_router, require_service=require_service, ticket_count=ticket_count))
    return TestClient(app, raise_server_exceptions=True)


SVC = {"X-Test-Service": "1"}


def move(c: TestClient, sid: str, pid: str, who: str, **body):
    return c.post(f"/v1/internal/spaces/{sid}/projects/{pid}/move", params={"as_user": who},
                  headers=SVC, json=body)


def full_move(c: TestClient, sid: str, pid: str, who: str, target: str,
              assist: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """begin → apply → finish, as brain-assist runs them."""
    r = move(c, sid, pid, who, target_space_id=target, phase="begin", options={"share_chats": False})
    assert r.status_code == 200, r.text
    mid = r.json()["move"]["id"]
    r = move(c, sid, pid, who, target_space_id=target, phase="apply", move_id=mid)
    assert r.status_code == 200, r.text
    r = move(c, sid, pid, who, target_space_id=target, phase="finish", move_id=mid,
             assist=assist or {"chats": 2})
    assert r.status_code == 200, r.text
    return r.json()


def code(r) -> str:
    return r.headers.get("X-Error-Code") or ""


class Mem:
    """What the scenarios need of the memory store."""

    def __init__(self, add: Callable[[str, Dict[str, Any]], str],
                 scopes: Callable[[], Dict[str, str]]):
        self.add = add            # (memory id hint, payload) -> id
        self.scopes = scopes      # () -> {id: user_id}


def seed_memories(mem: Mem, owner: str, slug: str, other_slug: str = "zeta") -> Dict[str, str]:
    """A project's memories of every kind, plus what must never move."""
    ids = {}
    for key, payload in (
            ("tagged", {"user_id": owner, "data": "fact", "project": slug}),
            ("nested", {"user_id": owner, "data": "old writer", "metadata": {"project": slug}}),
            ("journal", {"user_id": owner, "data": "day", "project": slug, "type": "journal"}),
            ("coding", {"user_id": owner, "data": "[Coding session] x", "project": slug,
                        "type": "coding_session", "tags": ["coding"]}),
            ("superseded", {"user_id": owner, "data": "old value", "project": slug,
                            "tags": ["superseded"]}),
            ("label", {"user_id": owner, "data": "labelled", "tags": [slug, "misc"]}),
            ("family", {"user_id": "family", "data": "household", "project": slug}),
            ("untagged", {"user_id": owner, "data": "private life"}),
            ("other", {"user_id": owner, "data": "other project", "project": other_slug}),
            ("tags_not_list", {"user_id": owner, "data": "odd", "tags": slug})):
        ids[key] = mem.add(key, payload)
    return ids


# ── Scenarios ───────────────────────────────────────────────────────────────

def scenario_permissions(c, store, ws: str, pid: str, slug: str) -> None:
    """Only an owner/admin of BOTH spaces; nobody else learns anything."""
    body = {"target_space_id": ws, "phase": "plan"}
    # bob is a plain member of the work space and owns his personal space,
    # but the project is alice's: the personal space of alice is not his
    r = move(c, "personal:alice", pid, "bob", **body)
    assert r.status_code == 404 and code(r) == "space.not_found", r.text
    # carol is not a member of the work space at all
    r = move(c, "personal:carol", pid, "carol", **body)
    assert r.status_code == 404, r.text
    # a plain member of the target cannot import into it
    store.upsert_member(ws, "bob", "member", "all", "alice")
    r = move(c, f"personal:bob", pid, "bob", **body)
    assert r.status_code == 403 and code(r) == "move.forbidden", r.text
    # the target may be the mover's own personal space only
    r = move(c, "personal:alice", pid, "alice", target_space_id="personal:bob", phase="plan")
    assert r.status_code == 404, r.text
    r = move(c, "personal:alice", pid, "alice", target_space_id="personal:alice", phase="plan")
    assert r.status_code == 422 and code(r) == "move.same_space", r.text
    r = move(c, "personal:alice", pid, "alice", target_space_id="ws_nope", phase="plan")
    assert r.status_code == 404, r.text
    # the service credential is required; a person's own call is refused
    r = c.post(f"/v1/internal/spaces/personal:alice/projects/{pid}/move",
               params={"as_user": "alice"}, headers=H("alice"), json=body)
    assert r.status_code == 403, r.text
    r = move(c, "personal:alice", pid, "assistant", **body)
    assert r.status_code == 422 and code(r) == "move.bad_person", r.text
    r = move(c, "personal:alice", pid, "alice", target_space_id=ws, phase="explode")
    assert r.status_code == 422, r.text


def scenario_move_and_back(c, store, mstore, mem: Mem, ws: str, ws_scope: str, pid: str,
                           slug: str, registry: Callable[[], Mapping[str, Any]]) -> None:
    ids = seed_memories(mem, "alice", slug)
    before = mem.scopes()
    r = move(c, "personal:alice", pid, "alice", target_space_id=ws, phase="plan")
    assert r.status_code == 200, r.text
    pl = r.json()
    n = pl["counts"]
    assert (n["memories"], n["journal"], n["coding_journal"], n["labels"]) == (3, 1, 1, 1), n
    assert n["left_behind"] == 1                      # the household's memory never moves
    assert pl["source"]["kind"] == "personal" and pl["target"]["id"] == ws
    assert pl["target_members"] == ["alice", "bob"] or "alice" in pl["target_members"]
    assert pl["pending"] is None and pl["reverses"] is None

    out = full_move(c, "personal:alice", pid, "alice", ws)
    first = out["move"]["id"]
    assert out["move"]["status"] == "done"
    after = mem.scopes()
    moved = {ids[k] for k in ("tagged", "nested", "journal", "coding", "superseded", "label")}
    assert set(out["move"]["record"]["memory_ids"]) == moved
    for k, i in ids.items():
        want = ws_scope if i in moved else before[i]
        assert after[i] == want, (k, after[i], want)
    # the project is now the work space's
    assert store.get_project(ws, pid) and not store.get_project("personal:alice", pid)

    # leak test on the authority (the resolver): Personal no longer reads them,
    # a member of the work space does
    reg = registry()
    # Personal = the person and their household groups; a work scope is
    # never among them (merge_scopes skips `work`, SPEC §46)
    personal = {"alice", *((reg.get("groups") or {}).get("alice") or [])} - set(sp.space_scope_ids(reg))
    active = sp.resolve_active_space(reg, person="bob", requested=ws, enabled=True)
    work = set(active.readable)
    assert not {i for i in moved if after[i] in personal}
    assert {i for i in moved if after[i] in work} == moved
    assert not {i for i, s in after.items() if i not in moved and s in work}

    # audited on both sides, names and counts only
    acts = {(e["space_id"] if "space_id" in e else None, e["action"]) for e in _audit(store)}
    assert (ws, "project.move.in") in acts and ("personal:alice", "project.move.out") in acts

    # a finished move is not pending: running it again starts a NEW move
    r = move(c, ws, pid, "alice", target_space_id="personal:alice", phase="plan")
    assert r.status_code == 200 and r.json()["reverses"] == first, r.text

    # and back: identical data
    back = full_move(c, ws, pid, "alice", "personal:alice")
    assert back["move"]["reverse_of"] == first
    assert mem.scopes() == before
    assert store.get_project("personal:alice", pid) and not store.get_project(ws, pid)


def _audit(store) -> List[Dict[str, Any]]:
    rows = getattr(store, "audit_", None)
    if rows is not None:
        return rows
    return store.all_audit()          # the Postgres check provides this


def scenario_resume(c, store, mstore, mem: Mem, ws: str, ws_scope: str, pid: str, slug: str) -> None:
    """A crash after `begin`, or during `apply`, is resumed by running the
    same move again; a move to ANOTHER space waits for it."""
    ids = seed_memories(mem, "alice", slug)
    before = mem.scopes()
    r = move(c, "personal:alice", pid, "alice", target_space_id=ws, phase="begin")
    mid = r.json()["move"]["id"]
    # crash: nothing else ran. The plan now shows the pending move …
    pl = move(c, "personal:alice", pid, "alice", target_space_id=ws, phase="plan").json()
    assert pl["pending"]["id"] == mid and pl["pending"]["status"] == "started"
    # … another target must wait for it
    r = move(c, "personal:alice", pid, "alice", target_space_id="ws_01JZZZZZZZZZZZZZZZZZZZZZZZ",
             phase="plan")
    assert r.status_code == 409 and code(r) == "move.in_progress", r.text
    # finishing before applying is refused
    r = move(c, "personal:alice", pid, "alice", target_space_id=ws, phase="finish", move_id=mid)
    assert r.status_code == 409 and code(r) == "move.not_applied", r.text
    # a crash INSIDE apply writes nothing (one transaction)
    if hasattr(mstore, "fail_apply"):
        mstore.fail_apply = True
        try:
            move(c, "personal:alice", pid, "alice", target_space_id=ws, phase="apply", move_id=mid)
        except RuntimeError:
            pass
        mstore.fail_apply = False
        assert mem.scopes() == before
    # cancel: only while nothing was applied
    r = move(c, "personal:alice", pid, "alice", target_space_id=ws, phase="cancel", move_id=mid)
    assert r.status_code == 200 and r.json()["move"]["status"] == "cancelled", r.text
    assert move(c, "personal:alice", pid, "alice", target_space_id=ws,
                phase="plan").json()["pending"] is None
    mid = move(c, "personal:alice", pid, "alice", target_space_id=ws, phase="begin").json()["move"]["id"]
    # re-run: begin hands back the same record, apply and finish complete it
    r = move(c, "personal:alice", pid, "alice", target_space_id=ws, phase="begin")
    assert r.json()["move"]["id"] == mid
    r = move(c, "personal:alice", pid, "alice", target_space_id=ws, phase="apply", move_id=mid)
    assert r.json()["move"]["status"] == "pg_done"
    # crash after apply: the plan (from the old path) still finds it, and
    # applying twice changes nothing
    snap = mem.scopes()
    r = move(c, "personal:alice", pid, "alice", target_space_id=ws, phase="apply", move_id=mid)
    assert r.status_code == 200 and mem.scopes() == snap
    r = move(c, "personal:alice", pid, "alice", target_space_id=ws, phase="cancel", move_id=mid)
    assert r.status_code == 409 and code(r) == "move.not_cancellable", r.text
    r = move(c, "personal:alice", pid, "alice", target_space_id=ws, phase="finish", move_id=mid)
    assert r.json()["move"]["status"] == "done"
    assert all(mem.scopes()[ids[k]] == ws_scope for k in ("tagged", "label", "coding"))
    # a stale id is refused
    r = move(c, ws, pid, "alice", target_space_id="personal:alice", phase="apply", move_id=mid)
    assert r.status_code == 409 and code(r) == "move.not_pending", r.text
    full_move(c, ws, pid, "alice", "personal:alice")
    assert mem.scopes() == before


def scenario_conflicts_and_members(c, store, ws: str, ws_scope: str, pid: str, slug: str,
                                   add_project: Callable[[str, str, str], None]) -> None:
    """A slug or key already used in the target refuses the move; the
    project members of a work source are dropped and come back with it."""
    other = "pr_01JCONFLICTCONFLICTCONFLIC"
    add_project(ws, other, slug)
    r = move(c, "personal:alice", pid, "alice", target_space_id=ws, phase="plan")
    assert r.status_code == 409 and code(r) == "project.slug_taken", r.text
    store.delete_project(other)
    full_move(c, "personal:alice", pid, "alice", ws)
    store.upsert_member(ws, "carol", "member", "selected", "alice", {pid: "member"})
    assert store.project_members(pid) == {"carol": "member"}
    out = full_move(c, ws, pid, "alice", "personal:alice")
    assert out["move"]["record"]["members_dropped"] == [{"user_id": "carol", "role": "member"}]
    assert store.project_members(pid) == {}
    out = full_move(c, "personal:alice", pid, "alice", ws)
    assert store.project_members(pid) == {"carol": "member"}
    assert out["move"]["record"]["members_restored"] == [{"user_id": "carol", "role": "member"}]
    r = c.get(f"/v1/internal/spaces/{ws}/projects/{pid}/moves", params={"as_user": "alice"},
              headers=SVC)
    assert r.status_code == 200, r.text
    newest = r.json()["moves"][:3]          # newest first; earlier scenarios may have moved it too
    assert [m["target_space_id"] for m in newest] == [ws, "personal:alice", ws], newest
    assert newest[0]["reverse_of"] == newest[1]["id"]
    r = c.get(f"/v1/internal/spaces/{ws}/projects/{pid}/moves", params={"as_user": "carol"},
              headers=SVC)
    assert r.status_code == 403, r.text
    full_move(c, ws, pid, "alice", "personal:alice")


def scenario_legacy_paused(c, store, ws: str, pid: str, slug: str) -> None:
    """A moved project keeps its legacy slug (the way back) but edits in the
    work space never reach the personal legacy registry."""
    full_move(c, "personal:alice", pid, "alice", ws)
    before = store.legacy_row(slug)
    r = c.patch(f"/v1/spaces/{ws}/projects/{pid}", headers=H("alice"),
                json={"name": "Renamed at work", "description": "work only"})
    assert r.status_code == 200, r.text
    assert store.legacy_row(slug) == before
    full_move(c, ws, pid, "alice", "personal:alice")
    r = c.patch(f"/v1/spaces/personal:alice/projects/{pid}", headers=H("alice"),
                json={"description": "home again"})
    assert r.status_code == 200, r.text
    assert (store.legacy_row(slug) or {}).get("description") == "home again"
    _ = own  # (ownership rules are what `as_person` applies)
