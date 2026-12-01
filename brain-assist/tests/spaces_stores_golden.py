# SPDX-License-Identifier: AGPL-3.0-only
"""What a person with only the Personal space reads from every brain-assist
store, for the golden test of SPEC §54 («existing rows all appear in
Personal», design §9.1 PR 7; zero change with the flag off and on).

Uses only APIs that existed before spaces PR 7, so the same code runs on main
to produce `golden_personal_stores.json` and on the branch to compare with it:

    build_world(client, fake, monkeypatch, tmp_path) -> None
    snapshot(client) -> {name: normalized response}

Volatile values (ids, timestamps) are replaced by stable placeholders; lists
are sorted by their content, so the comparison is about shape and data only.
Fictional people only (alice, bob, the shared account `home`).
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Any, Dict, List

from assist import bgtasks, inbox, notify
from assist.artifacts.store import store as artifact_store
from assist.auth import Principal

A = {"Authorization": "Bearer sbmcp_galice"}
B = {"Authorization": "Bearer sbmcp_gbob"}

#: keys whose values change from run to run
VOLATILE = {"created", "created_at", "updated", "updated_at", "last_used_at", "next_run",
            "next_run_local", "started", "finished", "decided_at", "expires", "expires_in",
            "server_now", "read_at", "last_updated_at", "tools_fetched_at", "last_ok_at",
            "scheduled_for", "next_before", "last_run_at", "checked", "running", "timings", "at",
            "exported_at"}
_HEX = re.compile(r"(?:art_|fu_)?[0-9a-f]{12,32}")


class _Notify:
    async def __call__(self, user_id, payload, channel=None, **kw):
        return notify.DeliveryResult(user_id=user_id, category=kw.get("category") or "job",
                                     requested="push", delivered=True, notification_id="n1")


def build_world(client, fake, monkeypatch, tmp_path) -> None:
    for k, f in (("AGENTS_STORE", "agents"), ("MCP_STORE", "mcp"), ("SCHEDULES_STORE", "schedules"),
                 ("FOLLOWUPS_STORE", "followups"), ("BG_STORE", "bg"),
                 ("NOTIFY_INBOX_STORE", "notifications"), ("OPS_APPROVALS_STORE", "approvals"),
                 ("ARTIFACTS_STORE", "artifacts"), ("CODE_STORE", "code")):
        monkeypatch.setenv(k, str(tmp_path / f"{f}.sqlite"))
    monkeypatch.setenv("OPS_APPROVER_TOKENS", "app-galice")
    monkeypatch.setenv("SCHEDULES_TZ", "Europe/Paris")
    monkeypatch.setattr(notify, "notify", _Notify())
    fake.add_token("sbmcp_galice", "alice+home", ["alice", "home"], name="app-galice")
    fake.add_token("sbmcp_gbob", "bob", ["bob"], name="app-gbob")
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human", "is_admin": True,
                   "memberships": ["home"]},
                  {"user_id": "bob", "display_name": "Bob", "kind": "human"},
                  {"user_id": "home", "display_name": "Casa", "kind": "shared"}]

    def ok(r, code=(200, 201)):
        assert r.status_code in code, r.text
        return r.json()

    p1 = ok(client.post("/v1/history/projects", headers=A, json={"name": "Lavori di casa"}))["id"]
    p2 = ok(client.post("/v1/history/projects", headers=A, json={"name": "Spesa", "owner": "home"}))["id"]
    fake.llm_reply("risposta uno")
    first = ok(client.post("/v1/assist", headers=A, json={"text": "prima domanda"}))
    cid = first["conversation_id"]
    time.sleep(0.01)
    ok(client.post("/v1/history/conversations", headers=A,
                   json={"title": "Nel progetto", "project_id": p1}))
    time.sleep(0.01)
    ok(client.post("/v1/history/conversations", headers=A, json={"title": "Di casa", "project_id": p2}))
    fake.llm_reply("risposta per bob")
    ok(client.post("/v1/assist", headers=B, json={"text": "domanda di bob"}))
    ok(client.post("/v1/agents", headers=A, json={"name": "Cuoco", "instructions": "Cucina."}))
    ok(client.post("/v1/agents", headers=A, json={"name": "Pubblico", "visibility": "everyone"}))
    ok(client.post("/v1/agents", headers=B, json={"name": "Di Bob", "visibility": "everyone"}))
    from assist.mcp_client import store as mcp_store
    mcp_store.insert({"owner": "alice", "slug": "notes", "name": "Notes", "url": "https://mcp.example/mcp",
                      "created_by": "alice"})
    ok(client.post("/v1/schedules", headers=A, json={
        "name": "Ogni mattina", "prompt": "riassumi la giornata",
        "schedule": {"kind": "cron", "cron": "0 8 * * *"}}))
    alice = Principal(user_id="alice", scopes=("alice", "home"), token_name="app-galice",
                      declared_scope="alice+home", display_name="Alice")
    bgtasks.enqueue(alice, "cerca i prezzi", conversation_id=cid)
    inbox.record("alice", "job", "Un avviso", "il corpo", "brain://chat/" + cid, "test")
    inbox.record("bob", "job", "Di Bob", "x", None, "test")
    from assist import approvals
    asyncio.run(approvals.create_custom(alice, {"channel": "app", "conversation_id": cid}, None, "mcp",
                                        "mcp", "notes", "Crea una nota", {"server_id": "x"},
                                        "ERI vuole creare una nota", "Approva?", "test"))
    artifact_store().create(cid, "alice", "markdown", "Nota", "# ciao")
    from assist import followups
    followups.store().create(owner="alice", conversation_id=cid, check_text="ricontrolla il prezzo",
                             max_runs=1, next_run=time.time() + 600, principal={"user_id": "alice"})
    from assist.code import forges
    from assist.code import service as code_svc
    now = time.time()
    forges._q("INSERT INTO code_connections (id, owner, provider, label, base_url, public_url, "
              "token_enc, token_hint, login, check_json, created, updated) "
              "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
              ("c0nnect10n01", "alice", "github", "Mio", "", "", "x", "ghp_…", "alice-gh",
               '{"ok": true}', now, now))
    code_svc.insert("5e55i0n00001", alice, "worktree", "/code/app", "Sessione", "eri-code", None,
                    "idle", cid)


def snapshot(client) -> Dict[str, Any]:
    from assist.code import forges
    from assist.code import service as code_svc
    out: Dict[str, Any] = {}

    def get(name, path, h=A):
        r = client.get(path, headers=h)
        out[name] = {"status": r.status_code, "body": r.json()}

    get("history.conversations", "/v1/history/conversations")
    get("history.conversations.mine", "/v1/history/conversations?scope=mine")
    get("history.conversations.bob", "/v1/history/conversations", B)
    get("history.projects", "/v1/history/projects")
    get("history.categories", "/v1/history/categories")
    convs = client.get("/v1/history/conversations", headers=A).json()["results"]
    first = next(c for c in convs if c["title"] == "prima domanda")
    get("history.conversation", f"/v1/history/conversations/{first['id']}")
    get("history.export", "/v1/history/export")
    get("agents.alice", "/v1/agents")
    get("agents.bob", "/v1/agents", B)
    get("mcp.servers", "/v1/mcp/servers")
    get("schedules", "/v1/schedules")
    get("bg", "/v1/app/tasks-bg")
    get("notifications", "/v1/app/notifications")
    get("notifications.unread", "/v1/app/notifications/unread-count")
    get("approvals", "/v1/app/approvals")
    get("approvals.conversation", f"/v1/history/conversations/{first['id']}/approvals")
    get("artifacts", "/v1/artifacts")
    get("followups", "/v1/followups")
    out["code.connections"] = [forges.public(r) for r in forges.rows("alice")]
    out["code.sessions"] = [code_svc.public(r) for r in code_svc.list_rows("alice")]
    return normalize(out)


def normalize(obj: Any) -> Any:
    """Mask timestamps, then sort lists by content, then number the ids in
    the order they now appear."""
    masked = _mask(obj)
    ids: Dict[str, str] = {}

    def sub(m: "re.Match[str]") -> str:
        return ids.setdefault(m.group(0), f"<id{len(ids)}>")
    text = _HEX.sub(sub, json.dumps(masked, sort_keys=True, ensure_ascii=False))
    return json.loads(text)


def _mask(o: Any) -> Any:
    if isinstance(o, dict):
        return {k: ("<ts>" if k in VOLATILE and v is not None else _mask(v)) for k, v in o.items()}
    if isinstance(o, list):
        items: List[Any] = [_mask(x) for x in o]
        return sorted(items, key=lambda x: _HEX.sub("<id>", json.dumps(x, sort_keys=True,
                                                                         ensure_ascii=False)))
    return o
