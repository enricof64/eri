#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""The project-move scenarios (SPEC §57) against REAL Postgres, through
PgSpaceStore and PgMoveStore.

Not a pytest module (the offline suite stubs psycopg2). Like pg_spaces_check.py
it runs on a throwaway copy of the production schema with 0006 applied, never
against a live database, and refuses any database not called `rehearsal`:

    REHEARSAL_CHECK='docker run --rm --memory 1g --network container:$REHEARSAL_CONTAINER \\
        -v "$PWD":/src -w /src -e DSN="$REHEARSAL_DSN_INNER" <image with fastapi+psycopg2> \\
        python mem0-api/tests/pg_move_check.py' \\
    scripts/db-migration-rehearsal.sh 0006_spaces

It proves what the in-memory double cannot: the jsonb SQL that picks a
project's memories (project key, nested metadata, labels, a `tags` that is not
an array), that only `payload.user_id` changes (text, vector and every other
key byte-identical, checked with md5), that `apply` is one transaction (a
failure half-way writes nothing), and the partial unique index.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
for p in (HERE, HERE.parent, HERE.parent.parent / "packages"):
    sys.path.insert(0, str(p))

import psycopg2  # noqa: E402
from psycopg2.extras import Json  # noqa: E402

import move_harness as mh  # noqa: E402
import project_move as mv_api  # noqa: E402
import spaces as api  # noqa: E402
import spaces_harness as hx  # noqa: E402

DSN = os.environ["DSN"]


def conn():
    return psycopg2.connect(DSN)


def sql(q, args=(), fetch=True):
    c = conn()
    try:
        with c.cursor() as cur:
            cur.execute(q, args)
            out = cur.fetchall() if fetch and cur.description else None
        c.commit()
        return out
    finally:
        c.close()


class AuditedStore(api.PgSpaceStore):
    @property
    def audit_(self):
        return [{"space_id": r[0], "action": r[1]}
                for r in sql("SELECT space_id, action FROM brain_space_audit ORDER BY id")]


class CrashableMoveStore(mv_api.PgMoveStore):
    """`fail_apply = True` installs a trigger that makes the graph-cache
    UPDATE of `apply` fail — AFTER the memories were updated in the same
    transaction — so the check sees whether anything survives the rollback."""

    @property
    def fail_apply(self):
        return bool(sql("SELECT 1 FROM pg_trigger WHERE tgname='pgcheck_crash'"))

    @fail_apply.setter
    def fail_apply(self, on):
        if on:
            sql("CREATE OR REPLACE FUNCTION pgcheck_crash() RETURNS trigger AS $$ BEGIN "
                "RAISE EXCEPTION 'simulated crash'; END $$ LANGUAGE plpgsql", fetch=False)
            sql("CREATE TRIGGER pgcheck_crash BEFORE UPDATE ON mem_graph_cache "
                "FOR EACH ROW EXECUTE FUNCTION pgcheck_crash()", fetch=False)
        else:
            sql("DROP TRIGGER IF EXISTS pgcheck_crash ON mem_graph_cache", fetch=False)

    def apply(self, move_id, restore_members):
        try:
            return super().apply(move_id, restore_members)
        except psycopg2.Error as e:
            raise RuntimeError(f"apply failed: {type(e).__name__}")


def main() -> int:
    if sql("SELECT current_database()")[0][0] != "rehearsal":
        print("refusing: not the rehearsal database")
        return 2
    sql("INSERT INTO brain_users(user_id, display_name, kind) VALUES ('carol','Carol','human') "
        "ON CONFLICT DO NOTHING", fetch=False)
    sql("CREATE TABLE IF NOT EXISTS mem_graph_cache (memory_id text PRIMARY KEY, user_id text, "
        "content_hash text, entities jsonb, relations jsonb, updated_at timestamptz DEFAULT now())",
        fetch=False)
    store = AuditedStore(conn)
    mstore = CrashableMoveStore(conn)
    for u in ("alice", "bob", "carol"):
        store.ensure_personal(u)
    groups = {}
    for uid, gid in sql("SELECT user_id, shared_id FROM brain_user_groups"):
        groups.setdefault(uid, []).append(gid)

    def registry():
        users = {r[0]: {"display_name": r[1], "kind": r[2], "active": r[3], "is_admin": r[4],
                        "is_primary": r[5], "owner_id": r[6], "account_type": r[7], "emails": []}
                 for r in sql("SELECT user_id, display_name, kind, active, is_admin, is_primary, "
                              "owner_id, account_type FROM brain_users")}
        return {"users": users, "primary": "alice", "grants": [], "groups": groups,
                **store.snapshot()}

    c = mh.build_move_client(store, mstore, registry)
    r = c.post("/v1/spaces", headers=hx.H("alice"), json={"name": "Lavoro"})
    assert r.status_code == 201, r.text
    ws = r.json()["id"]
    ws_scope = store.get_space(ws)["scope_id"]
    store.upsert_member(ws, "bob", "member", "all", "alice")
    r = c.post("/v1/spaces/personal:alice/projects", headers=hx.H("alice"),
               json={"name": "Acme Care", "slug": "pgcheck-acme", "key": "PGACME"})
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    mine = []

    def add(hint, payload):
        mid = sql("INSERT INTO mem0_memories(id, vector, payload) VALUES (gen_random_uuid(), NULL, %s) "
                  "RETURNING id::text", (Json(payload),))[0][0]
        sql("INSERT INTO mem_graph_cache(memory_id, user_id) VALUES (%s,%s)", (mid, payload["user_id"]),
            fetch=False)
        mine.append(mid)
        return mid

    def scopes():
        return {i: s for i, s in sql("SELECT id::text, payload->>'user_id' FROM mem0_memories "
                                     "WHERE id::text = ANY(%s)", (mine,))}

    def digest(ids=None):
        """Every memory (or those `ids`) but its `user_id`: text, vector and
        every other key."""
        where, args = ("WHERE id::text = ANY(%s)", (list(ids),)) if ids is not None else ("", ())
        return sql("SELECT md5(string_agg(id::text || (payload - 'user_id')::text || "
                   f"coalesce(vector::text, ''), '|' ORDER BY id)), count(*) FROM mem0_memories {where}",
                   args)[0]

    mem = mh.Mem(add, scopes)
    others = digest()
    mh.scenario_permissions(c, store, ws, pid, "pgcheck-acme")
    print("ok: permissions (owner/admin of both spaces, 404 for strangers)")
    mh.scenario_move_and_back(c, store, mstore, mem, ws, ws_scope, pid, "pgcheck-acme", registry)
    gc = dict(sql("SELECT memory_id, user_id FROM mem_graph_cache WHERE memory_id = ANY(%s)", (mine,)))
    assert gc == scopes(), "graph cache follows the memories"
    print("ok: move and back, leak test on the resolver, audit on both sides, graph cache")
    seen = [i for (i,) in sql("SELECT id::text FROM mem0_memories")]
    before = digest(seen)
    mh.scenario_resume(c, store, mstore, mem, ws, ws_scope, pid, "pgcheck-acme")
    assert digest(seen) == before
    assert not mstore.fail_apply
    print("ok: a crash inside apply writes nothing (one transaction); resume; cancel")
    mh.scenario_conflicts_and_members(c, store, ws, ws_scope, pid, "pgcheck-acme",
                                      lambda s, p, slug: sql(
                                          "INSERT INTO brain_projects(id, space_id, slug, name) "
                                          "VALUES (%s,%s,%s,%s)", (p, s, slug, slug), fetch=False))
    print("ok: slug conflict, project members dropped and restored")
    mh.scenario_legacy_paused(c, store, ws, pid, "pgcheck-acme")
    print("ok: the legacy registry is not written from a work space")
    # only user_id ever changed; the check's rows aside, the table is as found
    assert digest()[1] == others[1] + len(mine)
    try:
        sql("INSERT INTO brain_project_moves (id, project_id, slug, source_space_id, target_space_id, "
            "source_scope, target_scope, actor, status) VALUES "
            "('mv_a','p','s','a','b','x','y','alice','started'), "
            "('mv_b','p','s','a','b','x','y','alice','started')", fetch=False)
        raise AssertionError("two unfinished moves of one project")
    except psycopg2.IntegrityError:
        pass
    print("ok: one unfinished move per project (partial unique index)")
    sql("DELETE FROM mem0_memories WHERE id::text = ANY(%s)", (mine,), fetch=False)
    print("pg_move_check: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
