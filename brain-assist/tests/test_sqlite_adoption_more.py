# SPDX-License-Identifier: MPL-2.0
"""The second batch of stores moved onto the versioned runner (approvals, artifacts, calls, inbox, MCP servers, paid
models, schedules + system rows, shared tasks, mail client). A file written by the code from before the runner is
opened at EVERY historical level (each migration is one historical step: the file is built by running the first k
steps by hand, with `user_version` left at 0, like the old code did) and must come out at the latest version, with
its rows untouched and a second open a no-op."""
import os
import sqlite3

import pytest

from assist import calls, inbox, paid_models
from assist.approvals_pkg import store as approvals_store
from assist.artifacts import store as artifacts_store
from assist.mcp_client import store as mcp_store
from assist.schedules import store as sched_store, system_rows
from assist.tasks import shared as tasks_shared


def _ver(path):
    c = sqlite3.connect(path)
    try:
        return c.execute("PRAGMA user_version").fetchone()[0]
    finally:
        c.close()


def _shape(path):
    c = sqlite3.connect(path)
    try:
        return c.execute("SELECT type, name, sql FROM sqlite_master ORDER BY type, name").fetchall()
    finally:
        c.close()


def _legacy_file(path, migrations, k, seed=()):
    """What the pre-runner code left on disk after its first k historical steps: no version, rows present."""
    c = sqlite3.connect(path)
    c.row_factory = sqlite3.Row
    for m in migrations[:k]:
        if m.fn is not None:
            m.fn(c)
        else:
            from brain_core.sqlite_migrate import split_statements
            for s in split_statements(m.sql):
                c.execute(s)
    if k >= 1:
        for s, a in seed:
            c.execute(s, a)
    c.commit()
    c.close()
    assert _ver(path) == 0


def _rows(path, sql):
    c = sqlite3.connect(path)
    try:
        return c.execute(sql).fetchall()
    finally:
        c.close()


def _check(path, migrations, openers, probe_sql, probe_rows, seeded):
    for op in openers:
        op().close()
    assert _ver(path) == len(migrations)
    if seeded:
        assert _rows(path, probe_sql) == probe_rows
    shape = _shape(path)
    for op in openers:             # the second open changes nothing
        op().close()
    assert _shape(path) == shape and _ver(path) == len(migrations)


CASES = [
    ("approvals", approvals_store._MIGRATIONS, "OPS_APPROVALS_STORE",
     [("INSERT INTO approvals(id,owner,requester,channel,verb,arg,nonce,created,expires,status) "
       "VALUES ('a1','o','r','c','v','x','n',1,2,'pending')", ())],
     "SELECT id,owner,status FROM approvals", [("a1", "o", "pending")], approvals_store._db),
    ("calls", calls._MIGRATIONS, "CALLS_STORE",
     [("INSERT INTO calls(id,user_id,principal,filename,status,created) VALUES ('c1','u','{}','f.wav','done',1)", ())],
     "SELECT id,user_id,status FROM calls", [("c1", "u", "done")], calls._db),
    ("inbox", inbox._MIGRATIONS, "NOTIFY_INBOX_STORE",
     [("INSERT INTO notifications(id,user_id,category,title,created_at) VALUES ('n1','u','c','t',1)", ())],
     "SELECT id,user_id,title FROM notifications", [("n1", "u", "t")], inbox._db),
    ("mcp", mcp_store._MIGRATIONS, "MCP_STORE",
     [("INSERT INTO mcp_servers(id,owner,slug,name,url,created_at,updated_at) VALUES ('m1','o','s','n','http://x',1,2)", ())],
     "SELECT id,slug,url FROM mcp_servers", [("m1", "s", "http://x")], mcp_store._db),
    ("paid", paid_models._MIGRATIONS, "PAID_MODELS_STORE",
     [("INSERT INTO paid_providers(id,owner,kind,key_enc,monthly_budget,currency,created,updated) "
       "VALUES ('p1','o','k','enc',5,'EUR',1,2)", ()),
      ("INSERT INTO paid_usage(ts,user_id,model,source,input,output,amount,currency) VALUES (1,'u','m','chat',1,2,0.5,'EUR')", ())],
     "SELECT id,key_enc,monthly_budget FROM paid_providers", [("p1", "enc", 5.0)], paid_models._db),
    ("schedules", sched_store.MIGRATIONS, "SCHEDULES_STORE",
     [("INSERT INTO schedules(id,owner,name,prompt,spec,cron,principal,created_at,updated_at) "
       "VALUES ('s1','o','n','p','{}','0 8 * * *','{}',1,2)", ()),
      ("INSERT INTO system_rows(id,owner,job,slot,tz,created_at,updated_at) VALUES ('r1','o','j','s','UTC',1,2)", ())],
     "SELECT id,name,cron FROM schedules", [("s1", "n", "0 8 * * *")], sched_store._db),
    ("tasks_shared", tasks_shared._MIGRATIONS, "TASKS_SHARED_STORE",
     [("INSERT INTO task_notify_prefs(user_id,list_key,enabled,updated) VALUES ('u','l',1,1)", ()),
      ("INSERT INTO task_notify_events(list_key,list_name,recipient,actor,kind,title,at) VALUES ('l','n','r','a','added','t',1)", ())],
     "SELECT user_id,list_key,enabled FROM task_notify_prefs", [("u", "l", 1)], tasks_shared._db),
]


@pytest.mark.parametrize("name,migs,env,seed,probe_sql,probe_rows,opener", CASES, ids=[c[0] for c in CASES])
def test_every_historical_level_is_adopted(tmp_path, monkeypatch, name, migs, env, seed, probe_sql, probe_rows, opener):
    for k in range(len(migs) + 1):
        p = str(tmp_path / f"{name}-{k}.sqlite")
        monkeypatch.setenv(env, p)
        if name == "calls":
            monkeypatch.setenv("CALLS_RAW_STORE", str(tmp_path / f"raw-{k}.sqlite"))
            calls._MIGRATED.clear()
        _legacy_file(p, migs, k, seed)
        _check(p, migs, [opener], probe_sql, probe_rows, seeded=k >= 1)


def test_steps_are_idempotent_run_twice(tmp_path):
    """A pre-runner file may already have part of a step (an ALTER that was half-way): running it again is harmless."""
    for name, migs, *_ in CASES:
        p = str(tmp_path / f"{name}.sqlite")
        c = sqlite3.connect(p)
        for _ in range(2):
            for m in migs:
                if m.fn is not None:
                    m.fn(c)
                else:
                    from brain_core.sqlite_migrate import split_statements
                    for s in split_statements(m.sql):
                        c.execute(s)
        c.commit()
        c.close()


def test_system_rows_share_the_schedules_version(tmp_path, monkeypatch):
    p = str(tmp_path / "s.sqlite")
    monkeypatch.setenv("SCHEDULES_STORE", p)
    _legacy_file(p, sched_store.MIGRATIONS, 1, [("INSERT INTO system_rows(id,owner,job,slot,tz,created_at,updated_at) "
                                                 "VALUES ('r1','o','j','s','UTC',1,2)", ())])
    system_rows._db().close()          # the other module opens the file first
    assert _ver(p) == len(sched_store.MIGRATIONS)
    sched_store._db().close()
    assert _rows(p, "SELECT id FROM system_rows") == [("r1",)]
    assert {"delivery", "mail_to", "capability"} <= {r[1] for r in sqlite3.connect(p).execute("PRAGMA table_info(schedules)")}


def test_mcp_file_from_before_kind_and_oauth(tmp_path, monkeypatch):
    """The oldest MCP file: no `kind`/`spec_url`, no OAuth tables."""
    p = str(tmp_path / "mcp.sqlite")
    c = sqlite3.connect(p)
    c.execute("CREATE TABLE mcp_servers (id TEXT PRIMARY KEY, owner TEXT NOT NULL, slug TEXT NOT NULL UNIQUE, name TEXT NOT NULL, "
              "url TEXT NOT NULL, transport TEXT NOT NULL DEFAULT 'auto', detected_transport TEXT, auth_header TEXT, auth_enc TEXT, "
              "enabled INTEGER NOT NULL DEFAULT 1, offer_to_eri INTEGER NOT NULL DEFAULT 1, tool_allow TEXT NOT NULL DEFAULT '[]', "
              "tool_deny TEXT NOT NULL DEFAULT '[]', tool_settings TEXT NOT NULL DEFAULT '{}', timeout_s REAL NOT NULL DEFAULT 15, "
              "tools_cache TEXT NOT NULL DEFAULT '[]', tools_fetched_at REAL, server_info TEXT NOT NULL DEFAULT '{}', last_error TEXT, "
              "last_ok_at REAL, created_by TEXT, created_at REAL NOT NULL, updated_at REAL NOT NULL)")
    c.execute("INSERT INTO mcp_servers(id,owner,slug,name,url,auth_enc,created_at,updated_at) VALUES ('m','o','s','n','u','SECRET',1,2)")
    c.commit()
    c.close()
    monkeypatch.setenv("MCP_STORE", p)
    mcp_store._db().close()
    cols = {r[1] for r in sqlite3.connect(p).execute("PRAGMA table_info(mcp_servers)")}
    assert {"kind", "spec_url", "template", "space_id", "auth_type", "share_mode", "auth_file", "auth_file_prefix"} <= cols
    assert _rows(p, "SELECT auth_enc, kind FROM mcp_servers") == [("SECRET", "mcp")]
    assert _ver(p) == len(mcp_store._MIGRATIONS)


def test_calls_file_with_transcripts_inside_is_moved_not_lost(tmp_path, monkeypatch):
    """The oldest calls file kept the transcript inside `calls`: it still moves to the raw file, once."""
    p, raw = str(tmp_path / "calls.sqlite"), str(tmp_path / "raw.sqlite")
    c = sqlite3.connect(p)
    c.execute(calls._SCHEMA)
    c.execute("ALTER TABLE calls ADD COLUMN transcript TEXT")
    c.execute("INSERT INTO calls(id,user_id,principal,filename,status,created,transcript) VALUES ('c','u','{}','f','done',1,'hello there')")
    c.commit()
    c.close()
    monkeypatch.setenv("CALLS_STORE", p)
    monkeypatch.setenv("CALLS_RAW_STORE", raw)
    calls._MIGRATED.clear()
    calls._db().close()
    assert _rows(p, "SELECT transcript, transcript_chars FROM calls") == [(None, 11)]
    assert _rows(raw, "SELECT call_id, transcript FROM call_transcripts") == [("c", "hello there")]
    assert _ver(p) == len(calls._MIGRATIONS) and _ver(raw) == len(calls._RAW_MIGRATIONS)
    assert _rows(raw, "SELECT call_id, user_id FROM call_transcripts") == [("c", "u")]    # moved with its owner


def test_calls_raw_store_adopted(tmp_path, monkeypatch):
    raw = str(tmp_path / "raw.sqlite")
    c = sqlite3.connect(raw)
    c.execute(calls._RAW_SCHEMA)
    c.execute("INSERT INTO call_transcripts VALUES ('c','t',1)")
    c.commit()
    c.close()
    monkeypatch.setenv("CALLS_RAW_STORE", raw)
    calls._raw().close()
    assert _ver(raw) == len(calls._RAW_MIGRATIONS) and _rows(raw, "SELECT * FROM call_transcripts") == [("c", "t", 1.0, None)]


def test_artifact_store_at_every_level(tmp_path):
    for k in range(len(artifacts_store.MIGRATIONS) + 1):
        p = str(tmp_path / f"a{k}.sqlite")
        _legacy_file(p, artifacts_store.MIGRATIONS, k,
                     [("INSERT INTO artifacts(id,conversation_id,owner,type,title,latest_version,created_at,updated_at) "
                       "VALUES ('x','c','o','code','t',1,1,2)", ()),
                      ("INSERT INTO artifact_versions(artifact_id,version,type,title,content,size,created_at) "
                       "VALUES ('x',1,'code','t','body',4,1)", ())])
        artifacts_store.ArtifactStore(p)
        artifacts_store.ArtifactStore(p)
        assert _ver(p) == len(artifacts_store.MIGRATIONS)
        if k >= 1:
            assert _rows(p, "SELECT content FROM artifact_versions") == [("body",)]
            assert _rows(p, "SELECT COUNT(*) FROM artifacts WHERE space_id IS NULL") == [(1,)]


def test_mail_store_file_without_a_version(tmp_path, monkeypatch):
    import base64
    import secrets
    from assist.mailclient import store as S
    key = tmp_path / "key"
    key.write_text("# t\n" + base64.urlsafe_b64encode(secrets.token_bytes(32)).decode() + "\n")
    os.chmod(key, 0o600)
    monkeypatch.setenv("MAIL_STORE_ALLOW_ROOTFS", "1")
    monkeypatch.setenv("MAIL_STORE_MIN_FREE_GB", "0")
    monkeypatch.setenv("MAIL_STORE_KEY_FILE", str(key))
    monkeypatch.setenv("MAIL_STORE_DIR", str(tmp_path / "store"))
    s = S.MailStore("p", "m")
    s.meta.execute("INSERT INTO state(k,v) VALUES ('uidvalidity','7')")
    s.meta.commit()
    meta = os.path.join(s.dir, "meta.db")
    assert _ver(meta) == len(S._MIGRATIONS)
    s.close()
    c = sqlite3.connect(meta)                       # a file as the old code left it: same tables, no version
    c.execute("PRAGMA user_version = 0")
    c.close()
    S.MailStore("p", "m").close()
    assert _ver(meta) == len(S._MIGRATIONS)
    # the rows the old code left are kept as they were; a fresh store also records `fts_rcpt=1` (its search index has the
    # recipients column from the start, ERI Mail M2a), which is state, not data to preserve or lose
    assert ("uidvalidity", "7") in _rows(meta, "SELECT k, v FROM state")
