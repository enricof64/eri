# SPDX-License-Identifier: MPL-2.0
"""Orchestrated erasure (audit P-1, P-17): dry run by default, exact-id confirmation, admin only, derived layers
first and the raw rows last, an unreachable service keeps the raw rows, nothing destructive on a path it should
not touch, and a coverage test so a new table with a user_id cannot be forgotten."""
import os
import re
from pathlib import Path

import pytest

from conftest import CALLERS, FAKE_DB, srv
from brain_api import erase as E

ADMIN = CALLERS["oidc-alice"]
MEMBER = CALLERS["oidc-bob"]
SERVICE = CALLERS["service-all"]


def _stmts():
    return [" ".join(q.split()) for q, _ in FAKE_DB.executed]


def _deletes():
    return [q for q in _stmts() if q.startswith("DELETE") or q.startswith("UPDATE brain_users")]


@pytest.fixture
def world(monkeypatch):
    """bob is deactivated in the table; the other services answer (or not) as the test says."""
    calls = []

    def handler(sql, params):
        s = " ".join(sql.split())
        if s.startswith("SELECT active FROM brain_users"):
            return [(False,)]
        return None
    FAKE_DB.handler = handler
    monkeypatch.setitem(srv._REG_CACHE["users"], "bob", {**srv._REG_CACHE["users"]["bob"], "active": False})

    def fake_call(base, path, headers, body, who):
        calls.append((path, body))
        return {"removed": 3, "counts": {}}
    monkeypatch.setattr(E, "_call", fake_call)
    monkeypatch.setattr(E, "_assist_token", lambda: "tok")
    return calls


def test_dry_run_is_the_default_and_changes_nothing(client, world):
    r = client.post("/v1/admin/erase", headers=ADMIN, json={"kind": "user", "id": "bob"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["mode"] == "dry_run" and body["status"] == "dry_run"
    assert {"memories", "graph_cache", "rag_documents", "assist_stores", "registry"} <= set(body["layers"])
    assert not _deletes()                                      # nothing was deleted
    assert all(c[1]["dry_run"] is True for c in world)         # and the other services were asked to only count
    assert any("backup" in n.lower() or "dump" in n.lower() for n in body["not_erased"])


def test_confirm_must_be_the_exact_id(client, world):
    r = client.post("/v1/admin/erase", headers=ADMIN, json={"kind": "user", "id": "bob", "confirm": "true"})
    assert r.status_code == 422 and r.headers.get("X-Error-Code") == "erase.confirm_mismatch"
    assert not _deletes()


def test_admin_only_and_never_a_service_token_or_a_member(client, world):
    for who in (MEMBER, SERVICE, CALLERS["alice-token"], CALLERS["no-token"]):
        r = client.post("/v1/admin/erase", headers=who, json={"kind": "user", "id": "bob", "confirm": "bob"})
        assert r.status_code in (401, 403), (who, r.status_code)
    assert not _deletes()


def test_live_erase_order_derived_first_raw_last(client, world):
    r = client.post("/v1/admin/erase", headers=ADMIN, json={"kind": "user", "id": "bob", "confirm": "bob"})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "erased"
    order = [q for q in _deletes()]
    idx = lambda needle: next(i for i, q in enumerate(order) if needle in q)
    assert idx("DELETE FROM mem_graph_cache") < idx("DELETE FROM mem0_memories")
    assert idx("DELETE FROM capture_events") < idx("DELETE FROM mem0_memories")
    assert idx("DELETE FROM mem0_memories") < idx("UPDATE brain_users")            # the tombstone is last
    paths = [c[0] for c in world]
    assert "/v1/admin/erase-scope" in paths and "/v1/internal/erase" in paths
    assert any(not c[1]["dry_run"] for c in world)
    audit = [p for q, p in FAKE_DB.executed if "INSERT INTO brain_admin_audit" in " ".join(q.split())]
    actions = [a[3] for a in audit]
    assert actions[-2:] == ["erase.begin", "erase.done"]
    assert "diabet" not in repr(audit)                                              # counts and names, nothing else


def test_an_unreachable_service_does_not_keep_the_memories_but_holds_the_tombstone(client, world, monkeypatch):
    def down(base, path, headers, body, who):
        if body.get("dry_run") is False and "erase-scope" in path:
            raise E.Unreachable("the document index unreachable (ConnectError)")
        return {"removed": 1}
    monkeypatch.setattr(E, "_call", down)
    r = client.post("/v1/admin/erase", headers=ADMIN, json={"kind": "user", "id": "bob", "confirm": "bob"})
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "partial" and "rag_documents" in body["failed"]
    assert any("DELETE FROM mem0_memories" in q for q in _deletes())               # a down neighbour does not keep the memories
    assert not any(q.startswith("UPDATE brain_users") for q in _deletes())          # the tombstone waits: the request can be repeated


def test_an_active_person_is_refused_and_so_are_the_protected_ones(client, world):
    FAKE_DB.handler = lambda sql, params: ([(True,)] if " ".join(sql.split()).startswith("SELECT active") else None)
    r = client.post("/v1/admin/erase", headers=ADMIN, json={"kind": "user", "id": "bob", "confirm": "bob"})
    assert r.status_code == 409 and r.headers.get("X-Error-Code") == "erase.still_active"
    for target, code in (("alice", "erase.primary"), ("family", "erase.not_a_person"), ("helper", "erase.not_a_person"),
                         ("nobody", "erase.unknown")):
        r = client.post("/v1/admin/erase", headers=ADMIN, json={"kind": "user", "id": target, "confirm": target})
        assert r.headers.get("X-Error-Code") == code, (target, r.text)


def test_deactivating_still_deactivates_only(client, world):
    FAKE_DB.executed.clear()
    r = client.delete("/v1/users/bob", headers=ADMIN)
    assert r.status_code == 200 and r.json()["status"] == "deactivated"
    assert not any("mem0_memories" in q and q.startswith("DELETE") for q in _stmts())


def test_project_erase_touches_only_tagged_memories(client, world):
    r = client.post("/v1/admin/erase", headers=ADMIN, json={"kind": "project", "id": "apollo", "scope": "family",
                                                             "confirm": "apollo"})
    assert r.status_code == 200, r.text
    dels = _deletes()
    mem = [q for q in dels if q.startswith("DELETE FROM mem0_memories")]
    assert len(mem) == 1 and "payload->>'project' = %s" in mem[0]
    assert not any("brain_users" in q for q in dels) and not any("capture_events" in q for q in dels)


def test_kuzu_paths_cannot_escape(tmp_path, monkeypatch):
    from brain_api import graph as g
    base = tmp_path / "graphs"
    base.mkdir()
    (base / "bob").mkdir()
    (base / "bob" / "data").write_text("x")
    outside = tmp_path / "keep"
    outside.mkdir()
    monkeypatch.setattr(g, "KUZU_BASE", str(base))
    monkeypatch.setattr(g, "SNAP_DIR", str(tmp_path / "snap"))
    for bad in ("", ".", "..", "../keep", "/", "a/b"):
        assert E._safe_child(str(base), bad) is None, bad
    assert E._safe_child(str(base), "bob") == str(base / "bob")
    (base / "link").symlink_to(outside)
    assert E._safe_child(str(base), "link") is None
    t = E.Target("user", "bob", ["bob", ""], person="bob")      # even a registry that hands over an empty scope
    layer = next(l for l in E.layers() if l.name == "graph_files")
    assert layer.count(t) == 1 and layer.erase(t) == 1
    assert not (base / "bob").exists() and outside.exists() and base.exists()


def test_coverage_every_table_with_a_user_column_is_a_layer_or_excluded():
    """A migration that adds a table keyed by `user_id` fails here until it is erased (or excluded, with a reason)."""
    root = Path(__file__).resolve().parents[2]
    mig = root / "packages" / "brain_core" / "db" / "migrations"
    layer_sql = Path(E.__file__).read_text()
    found = {}
    for f in sorted(mig.glob("*.sql")):
        for m in re.finditer(r"CREATE TABLE IF NOT EXISTS\s+(\w+)\s*\((.*?)\n\);", f.read_text(), re.S):
            if re.search(r"^\s*user_id\s", m.group(2), re.M):
                found[m.group(1)] = f.name
    assert found
    missing = [t for t in found if t not in layer_sql]
    assert not missing, f"tables with a user_id that no erase layer or EXCLUDED entry mentions: {missing}"
    for t, why in E.EXCLUDED.items():
        assert why


def test_deleting_a_space_purges_its_memories_and_its_agent_scope(client, world, monkeypatch):
    rep = E.erase_deleted_space("w1")
    assert rep["status"] == "erased" and rep["target"]["scopes"] == ["w1", "w1-agents"]
    mem = [(q, p) for q, p in FAKE_DB.executed if " ".join(q.split()).startswith("DELETE FROM mem0_memories")]
    assert mem and mem[0][1][0] == ["w1", "w1-agents"]


def test_the_space_delete_route_calls_the_purge():
    src = (Path(__file__).resolve().parents[1] / "spaces.py").read_text()
    assert "erase_deleted_space" in src and "data_purge" in src


def test_a_person_cannot_be_erased_while_acting_as_somebody_else():
    from brain_core.auth import impersonation as imp
    assert imp._ALWAYS_DENIED.search("/v1/admin/erase")


def test_the_mem0_history_layer_never_reports_rows_it_did_not_delete(client, world, monkeypatch):
    """FakeMemory has no `db`: the layer must say it could not clear the log, and count nothing for it."""
    r = client.post("/v1/admin/erase", headers=ADMIN, json={"kind": "user", "id": "bob", "confirm": "bob"})
    body = r.json()
    assert body["layers"]["memory_history"] == 0 and body["status"] == "erased"
    assert any("change log" in n and "history" in n for n in body["not_erased"])
    import types
    deleted = []

    class Conn:
        def execute(self, sql, args):
            deleted.append(args[0])
            return types.SimpleNamespace(rowcount=2)

        def commit(self):
            pass
    monkeypatch.setattr(srv.memory, "db", types.SimpleNamespace(connection=Conn(), _lock=None), raising=False)
    monkeypatch.setattr(E, "_memory_ids", lambda t: ["a", "b"])
    layer = next(l for l in E.layers() if l.name == "memory_history")
    assert layer.erase(E.Target("user", "bob", ["bob"])) == 4 and deleted == ["a", "b"]    # real rowcounts


def test_an_erased_id_cannot_be_reactivated_or_edited(client, world):
    def handler(sql, params):
        s = " ".join(sql.split())
        if s.startswith("SELECT 1 FROM brain_settings WHERE key"):
            return [(1,)] if params[0] == "erased:bob" else []
        if s.startswith("SELECT active FROM brain_users"):
            return [(False,)]
        return None
    FAKE_DB.handler = handler
    r = client.patch("/v1/users/bob", headers=ADMIN, json={"active": True})
    assert r.status_code == 409 and r.headers.get("X-Error-Code") == "user.erased"
    assert client.post("/v1/users/", headers=ADMIN, json={"user_id": "bob", "display_name": "X"}).status_code == 409


def test_a_personal_space_is_erased_with_its_projects_tickets_and_wiki(client, world):
    client.post("/v1/admin/erase", headers=ADMIN, json={"kind": "user", "id": "bob", "confirm": "bob"})
    dels = [(" ".join(q.split()), p) for q, p in FAKE_DB.executed if q.lstrip().startswith("DELETE")]
    tables = [q.split()[2] for q, _ in dels]
    for need in ("brain_tickets", "brain_projects", "wiki_pages", "wiki_wikis", "brain_spaces", "brain_project_docs"):
        assert need in tables, need
    assert tables.index("brain_tickets") < tables.index("brain_projects") < tables.index("brain_spaces") < tables.index("mem0_memories")
    sp = [p for q, p in dels if q.startswith("DELETE FROM brain_spaces")]
    assert sp and sp[0][0] == ["personal:bob"]


def test_me_export_is_for_a_signed_in_person_not_for_the_lan_or_a_client_token(client, world):
    assert client.get("/v1/me/export", headers=CALLERS["alice-token"]).status_code == 403      # an MCP token (a client)
    assert client.get("/v1/me/export", headers=CALLERS["no-token"]).status_code in (401, 403)


def test_a_partial_space_erase_can_be_repeated_for_a_deactivated_work_scope(client, world, monkeypatch):
    users = dict(srv._REG_CACHE["users"])
    users["w-abc12345"] = {"user_id": "w-abc12345", "display_name": "Proj", "kind": "work", "emails": [],
                           "is_primary": False, "persona_prompt": None, "active": False, "is_admin": False}
    users["w-abc12345-agents"] = {"user_id": "w-abc12345-agents", "display_name": "A", "kind": "agent", "emails": [],
                                  "is_primary": False, "persona_prompt": None, "active": False, "is_admin": False}
    monkeypatch.setitem(srv._REG_CACHE, "users", users)
    r = client.post("/v1/admin/erase", headers=ADMIN, json={"kind": "space", "id": "w-abc12345",
                                                             "space_id": "ws_01TESTTESTTESTTESTTESTTEST",
                                                             "confirm": "w-abc12345"})
    assert r.status_code == 200, r.text
    assert r.json()["target"]["scopes"] == ["w-abc12345", "w-abc12345-agents"] and r.json()["status"] == "erased"
    wiki = [p for q, p in FAKE_DB.executed if " ".join(q.split()).startswith("DELETE FROM wiki_pages")]
    assert wiki and wiki[0][0] == ["ws_01TESTTESTTESTTESTTESTTEST"]


def test_deleting_a_space_with_brain_assist_down_still_removes_its_memories(client, world, monkeypatch):
    def down(base, path, headers, body, who):
        raise E.Unreachable("brain-assist unreachable (ConnectError)")
    monkeypatch.setattr(E, "_call", down)
    rep = E.erase_deleted_space("w1", "alice", "ws_01TESTTESTTESTTESTTESTTEST")
    assert rep["status"] == "partial" and set(rep["failed"]) == {"rag_documents", "assist_stores"}
    assert any(" ".join(q.split()).startswith("DELETE FROM mem0_memories") for q, _ in FAKE_DB.executed)
    audit = [p for q, p in FAKE_DB.executed if "INSERT INTO brain_admin_audit" in " ".join(q.split())]
    assert audit[0][0] == "alice" and audit[-1][3] == "erase.partial"            # the actor who deleted the space


def test_space_id_cannot_point_at_a_personal_space_or_another_scopes_space(client, world, monkeypatch):
    users = dict(srv._REG_CACHE["users"])
    users["w-abc12345"] = {"user_id": "w-abc12345", "display_name": "P", "kind": "work", "emails": [], "is_primary": False,
                           "persona_prompt": None, "active": False, "is_admin": False}
    monkeypatch.setitem(srv._REG_CACHE, "users", users)
    for bad in ("personal:alice", "ws_short", "ws_01TESTTESTTESTTESTTESTTEST'; --"):
        r = client.post("/v1/admin/erase", headers=ADMIN, json={"kind": "space", "id": "w-abc12345", "space_id": bad,
                                                                 "confirm": "w-abc12345"})
        assert r.status_code == 422 and r.headers.get("X-Error-Code") == "erase.space_id", bad
    assert not any(" ".join(q.split()).startswith("DELETE FROM brain_spaces") for q, _ in FAKE_DB.executed)
    monkeypatch.setattr(E, "_space_ids_of_row", lambda sid: "some-other-scope")
    r = client.post("/v1/admin/erase", headers=ADMIN, json={"kind": "space", "id": "w-abc12345",
                                                             "space_id": "ws_01TESTTESTTESTTESTTESTTEST", "confirm": "w-abc12345"})
    assert r.status_code == 422 and r.headers.get("X-Error-Code") == "erase.space_mismatch"


def test_every_table_and_column_of_the_erase_sql_exists_in_the_migrations():
    """The SQL only ever ran against a fake cursor here: check statically that each table it names is created by a
    migration and that each column of its WHERE clause is a column of THAT table (a typo would make every live erase
    `partial` for ever)."""
    root = Path(__file__).resolve().parents[2]
    ddl = "\n".join(f.read_text() for f in sorted((root / "packages" / "brain_core" / "db" / "migrations").glob("*.sql")))
    blocks = {m.group(1): m.group(2) for m in re.finditer(
        r"CREATE TABLE IF NOT EXISTS\s+(\w+)\s*\((.*?)\)\s*;", ddl, re.S)}
    plain = [(l.name, tb, w) for l in E.layers() for tb, w in l.stmts]
    assert len(plain) >= 20
    for layer, table, where in plain:
        assert table in blocks, f"{layer}: table {table} is created by no migration"
        outer = re.sub(r"\(SELECT .*?\)", "", where)                       # the sub-select names another table's columns
        for col in re.findall(r"\b([a-z_]+)\s*(?:=|IN\b)", outer):
            if col in ("key",) and table == "brain_settings":
                continue
            assert re.search(rf"^\s*{col}\s", blocks[table], re.M), f"{layer}: {table} has no column {col}"
        for sub_table, sub_col in re.findall(r"FROM (\w+) WHERE (\w+) =", where):
            assert re.search(rf"^\s*{sub_col}\s", blocks[sub_table], re.M), f"{layer}: {sub_table} has no column {sub_col}"


def test_erase_completes_and_writes_the_tombstone_when_assist_is_not_installed(client, world, monkeypatch):
    monkeypatch.setenv("ASSIST_URL", "")                    # module off: nothing to reach, nothing failed
    monkeypatch.setattr(E, "_assist_token", lambda: "")
    r = client.post("/v1/admin/erase", headers=ADMIN, json={"kind": "user", "id": "bob", "confirm": "bob"})
    body = r.json()
    assert body["status"] == "erased" and body["failed"] == {}
    assert "assist_stores" in body["skipped"] and body["layers"]["assist_stores"] == 0
    assert "/v1/internal/erase" not in [c[0] for c in world]
    assert any("UPDATE brain_users" in q for q in _deletes())               # the registry tombstone was written
    assert any("UPDATE brain_users" in q and "assistant_name = NULL" in q for q in _deletes())    # and the chosen name goes


def test_eri_modules_without_assist_skips_it_and_a_listed_assist_still_runs(client, world, monkeypatch):
    monkeypatch.setenv("ERI_MODULES", "memory,rag")
    monkeypatch.setattr(E, "_assist_token", lambda: "")          # no token: nothing reaches an assistant
    body = client.post("/v1/admin/erase", headers=ADMIN, json={"kind": "user", "id": "bob", "confirm": "bob"}).json()
    assert body["status"] == "erased" and "assist_stores" in body["skipped"]
    monkeypatch.setenv("ERI_MODULES", "memory,assist")
    monkeypatch.setattr(E, "_assist_token", lambda: "tok")
    body = client.post("/v1/admin/erase", headers=ADMIN, json={"kind": "user", "id": "bob", "confirm": "bob"}).json()
    assert "assist_stores" not in body["skipped"] and "/v1/internal/erase" in [c[0] for c in world]


def test_assist_configured_but_down_is_still_partial_and_holds_the_tombstone(client, world, monkeypatch):
    monkeypatch.setenv("ASSIST_URL", "http://brain-assist:8000")
    def down(base, path, headers, body, who):
        if who == "brain-assist":
            raise E.Unreachable("brain-assist unreachable (ConnectError)")
        return {"removed": 1}
    monkeypatch.setattr(E, "_call", down)
    body = client.post("/v1/admin/erase", headers=ADMIN, json={"kind": "user", "id": "bob", "confirm": "bob"}).json()
    assert body["status"] == "partial" and "assist_stores" in body["failed"] and "assist_stores" not in body["skipped"]
    assert not any("UPDATE brain_users" in q for q in _deletes())


def test_a_list_without_assist_never_skips_the_layer_when_the_assistant_is_configured(client, world, monkeypatch):
    """`ERI_MODULES=finance` on an essential install names no `assist`, but brain-assist holds chats and has a token."""
    monkeypatch.setenv("ERI_MODULES", "finance")
    body = client.post("/v1/admin/erase", headers=ADMIN, json={"kind": "user", "id": "bob", "confirm": "bob"}).json()
    assert "assist_stores" not in body["skipped"] and "/v1/internal/erase" in [c[0] for c in world]


# ── purge one source from the document index ─────────────────────────────────

@pytest.fixture
def rag(monkeypatch):
    calls = []

    def fake_call(base, path, headers, body, who):
        calls.append((path, body))
        return {"counts": {"chunks": 653, "documents": 120}, "removed": 653}
    monkeypatch.setattr(E, "_call", fake_call)
    return calls


def _audit():
    return [p for q, p in FAKE_DB.executed if "INSERT INTO brain_admin_audit" in " ".join(q.split())]


def test_purge_source_is_a_dry_run_unless_the_source_name_is_confirmed(client, rag):
    r = client.post("/v1/admin/rag/purge-source", headers=ADMIN, json={"source": "legacy"})
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["mode"] == "dry_run" and b["removed"] == 653 and b["counts"]["documents"] == 120
    assert rag == [("/v1/admin/purge-source", {"source": "legacy", "user_id": "", "dry_run": True})]
    assert any("markdown" in n for n in b["not_removed"])           # the mirror folder is the owner's step, said every time
    r = client.post("/v1/admin/rag/purge-source", headers=ADMIN, json={"source": "legacy", "confirm": "legacy"})
    assert r.json()["mode"] == "live" and rag[-1][1]["dry_run"] is False
    acts = [row[3] for row in _audit()]
    assert acts == ["rag.purge_source.dry_run", "rag.purge_source.begin", "rag.purge_source.done"]
    assert "653" in repr(_audit()[-1]) and "title" not in repr(_audit())


def test_purge_source_refuses_a_wrong_confirmation_and_everybody_but_an_admin(client, rag):
    r = client.post("/v1/admin/rag/purge-source", headers=ADMIN, json={"source": "legacy", "confirm": "other"})
    assert r.status_code == 422 and not rag
    for who in (MEMBER, SERVICE, CALLERS["no-token"]):
        assert client.post("/v1/admin/rag/purge-source", headers=who, json={"source": "legacy", "confirm": "legacy"}).status_code in (401, 403)
    assert not rag
    for bad in ("../x", "a b", "X'; --"):
        assert client.post("/v1/admin/rag/purge-source", headers=ADMIN, json={"source": bad}).status_code == 422


def test_purge_source_says_so_when_the_index_is_down(client, monkeypatch):
    def down(*a, **k):
        raise E.Unreachable("the document index unreachable (ConnectError)")
    monkeypatch.setattr(E, "_call", down)
    r = client.post("/v1/admin/rag/purge-source", headers=ADMIN, json={"source": "legacy", "confirm": "legacy"})
    assert r.status_code == 502
    assert _audit()[-1][3] == "rag.purge_source.failed"


def test_the_cli_counts_by_default_and_needs_the_exact_name_to_remove(rag, capsys):
    from brain_api import admin_cli
    assert admin_cli._run(["rag-purge-source", "legacy"]) == 0
    assert '"mode": "dry_run"' in capsys.readouterr().out and rag[-1][1]["dry_run"] is True
    assert admin_cli._run(["rag-purge-source", "legacy", "--apply"]) == 2
    assert admin_cli._run(["rag-purge-source", "legacy", "--apply", "--confirm", "nope"]) == 2
    assert len(rag) == 1
    assert admin_cli._run(["rag-purge-source", "legacy", "--user", "bob", "--apply", "--confirm", "legacy"]) == 0
    assert rag[-1][1] == {"source": "legacy", "user_id": "bob", "dry_run": False}

# ── eri-pim: contacts, calendars, the timeline of people ─────────────────────

@pytest.fixture
def pim(monkeypatch):
    """eri-pim is configured and answers; every call is recorded."""
    from brain_api import pim_client as P
    seen = []

    def fake(act, method, path, *, params=None, body=None):
        seen.append((method, path, body, act))
        return {"dry_run": body["dry_run"], "counts": {"people": 4, "notes": 9}, "removed": 13, "mirror": "written"}
    monkeypatch.setenv("ERI_PIM_ACTOR_SECRET", "x" * 40)
    monkeypatch.setattr(P, "call_sync", fake)
    return seen


def test_the_pim_layer_counts_in_a_dry_run_and_erases_in_a_live_run(client, world, pim):
    r = client.post("/v1/admin/erase", headers=ADMIN, json={"kind": "user", "id": "bob"})
    assert r.json()["layers"]["pim_contacts"] == 13 and not _deletes()
    assert pim[0][1] == "/v1/pim/admin/erase-scope" and pim[0][2]["dry_run"] is True and pim[0][2]["scopes"][0] == "bob"
    r = client.post("/v1/admin/erase", headers=ADMIN, json={"kind": "user", "id": "bob", "confirm": "bob"})
    body = r.json()
    assert body["status"] == "erased" and body["layers"]["pim_contacts"] == 13
    assert pim[-1][2]["dry_run"] is False and pim[-1][2]["scopes"] == pim[0][2]["scopes"]
    assert pim[-1][3].service is True and pim[-1][3].is_admin is False       # the credential between containers, not an admin
    rows = [p for q, p in FAKE_DB.executed if "INSERT INTO brain_admin_audit" in " ".join(q.split())]
    assert rows and "pim_contacts" in repr(rows[-1])


def test_a_person_erase_also_covers_a_space_scope_and_its_agents(client, world, pim):
    client.post("/v1/admin/erase", headers=ADMIN, json={"kind": "user", "id": "bob", "confirm": "bob"})
    assert pim and all(c[1] == "/v1/pim/admin/erase-scope" for c in pim)


def test_eri_pim_down_is_partial_and_holds_the_tombstone(client, world, monkeypatch):
    from fastapi import HTTPException

    from brain_api import pim_client as P

    def down(act, method, path, *, params=None, body=None):
        if body["dry_run"] is False:
            raise HTTPException(502, "eri-pim unreachable (ConnectError)")
        return {"removed": 1}
    monkeypatch.setenv("ERI_PIM_ACTOR_SECRET", "x" * 40)
    monkeypatch.setattr(P, "call_sync", down)
    r = client.post("/v1/admin/erase", headers=ADMIN, json={"kind": "user", "id": "bob", "confirm": "bob"})
    body = r.json()
    assert body["status"] == "partial" and "pim_contacts" in body["failed"]
    assert any("DELETE FROM mem0_memories" in q for q in _deletes())            # the other layers still ran
    assert not any(q.startswith("UPDATE brain_users") for q in _deletes())      # and the request can be repeated


def test_eri_pim_not_configured_or_switched_off_is_a_skip_that_is_said(client, world, monkeypatch):
    from fastapi import HTTPException

    from brain_api import pim_client as P
    monkeypatch.delenv("ERI_PIM_ACTOR_SECRET", raising=False)
    body = client.post("/v1/admin/erase", headers=ADMIN, json={"kind": "user", "id": "bob", "confirm": "bob"}).json()
    assert body["status"] == "erased" and body["skipped"]["pim_contacts"] == E.PIM_ABSENT
    monkeypatch.setenv("ERI_PIM_ACTOR_SECRET", "x" * 40)

    def off(*a, **k):
        raise HTTPException(404, "pim.disabled")
    monkeypatch.setattr(P, "call_sync", off)
    body = client.post("/v1/admin/erase", headers=ADMIN, json={"kind": "user", "id": "bob", "confirm": "bob"}).json()
    assert body["skipped"]["pim_contacts"] == E.PIM_OFF and body["status"] == "erased"
    assert E.PIM_OFF in body["not_erased"]


def test_the_not_erased_text_no_longer_sends_contacts_to_the_old_crm():
    text = " ".join(E.NOT_ERASED_BASE).lower()
    assert "monica contacts and notes" not in text and "eri-pim" in text


def test_coverage_every_table_of_schema_pim_is_erased_or_excluded():
    """The user_id coverage test cannot see `owner_scope` or `person_id`: this one reads schema `pim` itself."""
    root = Path(__file__).resolve().parents[2]
    found = set()
    for f in sorted((root / "packages" / "brain_core" / "db" / "migrations").glob("*.sql")):
        found |= set(re.findall(r"CREATE TABLE IF NOT EXISTS\s+pim\.(\w+)", f.read_text()))
    assert "person" in found and "card" in found
    missing = sorted(found - set(E.PIM_ERASED) - set(E.PIM_EXCLUDED))
    assert not missing, f"tables of schema pim that neither PIM_ERASED nor PIM_EXCLUDED names: {missing}"
    assert not (set(E.PIM_ERASED) & set(E.PIM_EXCLUDED))
    assert all(E.PIM_ERASED.values()) and all(E.PIM_EXCLUDED.values())
    stale = sorted((set(E.PIM_ERASED) | set(E.PIM_EXCLUDED)) - found)
    assert not stale, f"named but not in any migration: {stale}"
