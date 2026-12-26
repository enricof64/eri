# SPDX-License-Identifier: MPL-2.0
"""Tables that used to exist only because a service created them at start-up (migration 0044), on a real Postgres.

What it proves, with the SQL the services run:

* a migrated database has every one of them, with the columns the code reads;
* the services' own `ensure_*` helpers are no-ops on that schema (they do not alter it);
* a database where a helper had already created the table (an installation from before 0044) upgrades
  without losing a row, and a second run changes nothing;
* the statements with real constraints (the one-open-move-per-project index, the cascade of transformation
  results, the single-use impersonation session, the audit write) behave on real rows.
"""
from __future__ import annotations

import sys
import time

import pytest

from conftest import ROOT, dsn_env, migrate_up

for _p in (ROOT / "eri-brain-api", ROOT / "packages"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

psycopg2 = pytest.importorskip("psycopg2")

EXPECTED = {
    "brain_admin_audit": {"id", "at", "actor", "via", "target", "action", "detail"},
    "brain_impersonation": {"id", "token_hash", "admin", "target", "started_at", "last_seen",
                            "hard_expires_at", "ended_at", "end_reason"},
    "brain_transformations": {"slug", "name", "description", "prompt", "output_kind", "enabled",
                              "created_at", "updated_at"},
    "brain_transformation_results": {"id", "slug", "doc_id", "output", "model", "created_at"},
    "app_pairing": {"code_hash", "token_id", "sealed", "name", "label", "created_by", "created_at",
                    "expires_at", "used_at"},
    "brain_project_moves": {"id", "project_id", "slug", "source_space_id", "target_space_id", "source_scope",
                            "target_scope", "actor", "status", "reverse_of", "plan_id", "options", "counts",
                            "record", "created_at", "updated_at", "finished_at"},
}


def _run(dsn, sql, args=(), fetch=False):
    c = psycopg2.connect(dsn)
    try:
        with c.cursor() as cur:
            cur.execute(sql, args)
            rows = cur.fetchall() if fetch else None
        c.commit()
        return rows
    finally:
        c.close()


def _columns(dsn, table):
    rows = _run(dsn, "SELECT column_name FROM information_schema.columns WHERE table_schema='public' "
                     "AND table_name=%s", (table,), fetch=True)
    return {r[0] for r in rows}


@pytest.fixture
def env(migrated_db):
    return migrated_db


def _service(dsn, code):
    """Run `code` in a fresh interpreter that has the service modules and a connection to `dsn`.

    The service modules read their configuration and open pooled connections when first used; doing that
    inside this process would leave state behind for the other modules of this leg (pooled connections to a
    database that is dropped after the test)."""
    import json
    import os
    import subprocess
    prelude = (
        "import sys, json\n"
        f"sys.path[:0] = {[str(ROOT / 'eri-brain-api'), str(ROOT / 'shared'), str(ROOT / 'packages'), str(ROOT / 'tests-realdb')]!r}\n"
        "import brainapi_harness\nbrainapi_harness._stub_mem0()\n")
    env_ = {**os.environ, **dsn_env(dsn), "BRAIN_WARMUP": "0", "BRAIN_PG_POOL_MAX": "0"}
    r = subprocess.run([sys.executable, "-c", prelude + code], capture_output=True, text=True, env=env_, timeout=120)
    assert r.returncode == 0, r.stderr[-1500:]
    return json.loads(r.stdout.strip().splitlines()[-1])


@pytest.mark.parametrize("table", sorted(EXPECTED))
def test_migrated_database_has_the_table_with_the_columns_the_code_reads(migrated_db, table):
    assert _columns(migrated_db, table) == EXPECTED[table]


def test_the_services_helpers_do_not_change_the_migrated_schema(env):
    before = {t: sorted(_columns(env, t)) for t in EXPECTED}
    _service(env, """
import project_move
from brain_api import audit, transformations
from brain_api.store import get_pg_conn
from brain_core.auth import impersonation
audit._ensure_audit_table()
transformations._ensure_transformations_tables()
c = get_pg_conn()
with c, c.cursor() as cur:
    for stmt in project_move.MOVES_DDL:
        cur.execute(stmt)
    cur.execute(impersonation.DDL)
c.close()
print(json.dumps(1))
""")
    assert {t: sorted(_columns(env, t)) for t in EXPECTED} == before


def test_a_database_with_the_helper_made_tables_upgrades_without_losing_rows(empty_db):
    # an installation from before 0044: the tables exist (made by the helpers) and hold data, the
    # versioned history does not know about them
    import migrate
    from conftest import MIGRATIONS_DIR
    migs = migrate.discover_migrations(MIGRATIONS_DIR)
    c = psycopg2.connect(empty_db)
    try:
        migrate.upgrade(c, [m for m in migs if m.number < 44], log=lambda *_: None)
    finally:
        c.close()
    _run(empty_db, "CREATE TABLE brain_admin_audit (id BIGSERIAL PRIMARY KEY, at TIMESTAMPTZ NOT NULL DEFAULT now(), "
                   "actor TEXT NOT NULL, via TEXT NOT NULL DEFAULT '', target TEXT NOT NULL, action TEXT NOT NULL, "
                   "detail JSONB NOT NULL DEFAULT '{}')")
    _run(empty_db, "INSERT INTO brain_admin_audit(actor,target,action) VALUES ('alice','bob','view')")
    migrate_up(empty_db)
    assert _run(empty_db, "SELECT actor, target, action FROM brain_admin_audit", fetch=True) == [("alice", "bob", "view")]
    for t in EXPECTED:
        assert _columns(empty_db, t) == EXPECTED[t]
    migrate_up(empty_db)           # a second run is a no-op
    assert _run(empty_db, "SELECT count(*) FROM schema_migrations WHERE version='0044_adopt_ensure_tables'",
                fetch=True) == [(1,)]


def test_audit_write_and_read_use_the_real_table(env):
    rows = _service(env, """
from brain_api import audit
audit._audit_raw("Alice", "Bob", "impersonation.start", {"session": "s1"})
print(json.dumps([[r["actor"], r["via"], r["action"], r["detail"]] for r in audit._audit_rows("WHERE target=%s", ("bob",), 10)]))
""")
    assert rows == [["alice", "impersonation", "impersonation.start", {"session": "s1"}]]


def test_an_impersonation_session_expires_once_and_writes_one_end_row(env):
    from brain_core.auth import impersonation as imp
    tok = imp.new_token()
    now = time.time()
    _run(env, "INSERT INTO brain_impersonation(id, token_hash, admin, target, started_at, last_seen, hard_expires_at) "
              "VALUES ('s1',%s,'alice','bob',%s,%s,%s)", (imp.hash_token(tok), now, now, now + 10 * imp.IDLE_TTL_S))
    c = psycopg2.connect(env)
    try:
        assert imp.verify_session(c, tok, "alice", now=now + 1)["target"] == "bob"
        assert imp.verify_session(c, tok, "mallory", now=now + 1) is None          # another admin's token
        late = now + imp.IDLE_TTL_S + 5
        assert imp.verify_session(c, tok, "alice", now=late) is None               # idle: closed here
        assert imp.verify_session(c, tok, "alice", now=late + 1) is None           # and stays closed
    finally:
        c.close()
    assert _run(env, "SELECT count(*) FROM brain_admin_audit WHERE action='impersonation.end'", fetch=True) == [(1,)]
    assert _run(env, "SELECT end_reason FROM brain_impersonation WHERE id='s1'", fetch=True) == [("idle",)]


def test_one_unfinished_move_per_project_and_results_follow_their_transformation(env):
    ins = ("INSERT INTO brain_project_moves(id, project_id, slug, source_space_id, target_space_id, source_scope, "
           "target_scope, actor, status) VALUES (%s,'p1','demo','a','b','alice','team','alice',%s)")
    _run(env, ins, ("m1", "started"))
    with pytest.raises(psycopg2.errors.UniqueViolation):
        _run(env, ins, ("m2", "started"))
    _run(env, "UPDATE brain_project_moves SET status='done', finished_at=now() WHERE id='m1'")
    _run(env, ins, ("m2", "started"))                      # the first one is finished: a new one may begin

    _run(env, "INSERT INTO brain_transformations(slug, name, prompt) VALUES ('sum','Summary','Summarise {text}')")
    _run(env, "INSERT INTO brain_transformation_results(slug, doc_id, output) VALUES ('sum','d1','x')")
    with pytest.raises(psycopg2.errors.UniqueViolation):
        _run(env, "INSERT INTO brain_transformation_results(slug, doc_id, output) VALUES ('sum','d1','y')")
    _run(env, "DELETE FROM brain_transformations WHERE slug='sum'")
    assert _run(env, "SELECT count(*) FROM brain_transformation_results", fetch=True) == [(0,)]
