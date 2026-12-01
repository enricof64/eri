# SPDX-License-Identifier: AGPL-3.0-only
"""scripts/migrate-projects-to-spaces.py (SPEC §51): the legacy project registry
copied into the primary user's personal space. Offline: the cursor is a double
answering the script's queries; the real SQL runs on Postgres in the
rehearsal check (mem0-api/tests/pg_spaces_check.py)."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location(
    "migrate_projects", ROOT / "scripts" / "migrate-projects-to-spaces.py")
mp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mp)

LEGACY = [
    # slug, name, description, forgejo_url, github_url, status, siyuan_doc_id
    ("acme", "Acme", None, "https://forge.example/o/acme", "https://github.com/o/acme", "active", "doc1"),
    ("notes", "Notes", "d", None, None, "done", None),
    ("Bad Slug", "Bad", None, None, None, "active", None),
    ("leaky", "Leaky", None, "https://user:tok@forge.example/o/l", None, "active", None),
]


class Cur:
    def __init__(self, copied=(), primary="alice", space=True, tables=True):
        self.copied, self.primary, self.space, self.tables = list(copied), primary, space, tables
        self.executed, self.rows = [], []

    def execute(self, sql, params=None):
        s = " ".join(sql.split())
        self.executed.append((s, params))
        if "to_regclass" in s:
            self.rows = [(self.tables,)]
        elif s.startswith("SELECT user_id FROM brain_users"):
            self.rows = [(self.primary,)] if self.primary else []
        elif s.startswith("SELECT 1 FROM brain_spaces"):
            self.rows = [(1,)] if self.space else []
        elif s.startswith("SELECT legacy_slug, slug FROM brain_projects"):
            self.rows = [(c, c) for c in self.copied]
        elif s.startswith("SELECT slug, name"):
            self.rows = list(LEGACY)
        else:
            self.rows = []

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return list(self.rows)


def test_plan_targets_the_primary_personal_space(tmp_path):
    (tmp_path / "graphs").mkdir()
    (tmp_path / "graphs" / "acme.json").write_text("{}")
    (tmp_path / "code" / "notes").mkdir(parents=True)
    cur = Cur()
    space, todo, skipped = mp.plan(cur, None, tmp_path / "graphs", tmp_path / "code")
    assert space == "personal:alice"
    by = {t["row"]["slug"]: t for t in todo}
    assert set(by) == {"acme", "notes", "leaky"}
    assert ("Bad Slug", "invalid slug") in skipped
    acme = by["acme"]
    assert acme["row"]["legacy_slug"] == "acme" and acme["row"]["space_id"] == space
    kinds = sorted((lk["kind"], lk["ref"]) for lk in acme["links"])
    assert kinds == [("graph_repo", "acme"), ("journal_slug", "acme"),
                     ("repo", "https://forge.example/o/acme"), ("repo", "https://github.com/o/acme"),
                     ("siyuan_doc", "doc1")]
    assert {lk["meta"].get("provider") for lk in acme["links"] if lk["kind"] == "repo"} == \
        {"github", "forgejo"}
    assert all(lk["role"] is None for lk in acme["links"])       # roles: PR 5, owner confirms
    assert by["notes"]["row"]["status"] == "archived"
    assert ("code_path", "notes") in {(lk["kind"], lk["ref"]) for lk in by["notes"]["links"]}
    # a URL carrying credentials never becomes a link
    assert [lk["kind"] for lk in by["leaky"]["links"]] == ["journal_slug"]
    assert not any(s.startswith("INSERT") for s, _ in cur.executed)   # plan is read-only


def test_idempotent_and_refusals():
    _s, todo, skipped = mp.plan(Cur(copied=["acme", "notes", "leaky"]), None, None, None)
    assert todo == [] and ("acme", "copied") in skipped
    with pytest.raises(RuntimeError):
        mp.plan(Cur(tables=False), None, None, None)
    with pytest.raises(RuntimeError):
        mp.plan(Cur(primary=None), None, None, None)
    with pytest.raises(RuntimeError):
        mp.plan(Cur(space=False), None, None, None)
    assert mp.plan(Cur(), "bob", None, None)[0] == "personal:bob"


def test_apply_writes_projects_then_links():
    cur = Cur()
    _s, todo, _sk = mp.plan(cur, None, None, None)
    cur.executed.clear()
    mp.apply(cur, todo)
    ins = [p for s, p in cur.executed if s.startswith("INSERT INTO brain_projects")]
    links = [p for s, p in cur.executed if s.startswith("INSERT INTO brain_project_links")]
    assert len(ins) == 3 and len(links) == sum(len(t["links"]) for t in todo)
    assert all(json.loads(p[3]) is not None for p in links)


def test_dry_run_is_read_only(monkeypatch, capsys):
    class Conn:
        def __init__(self):
            self.cur, self.committed = Cur(), False

        def cursor(self):
            c = self.cur

            class Ctx:
                def __enter__(self_):
                    return c

                def __exit__(self_, *a):
                    return False
            return Ctx()

        def commit(self):
            self.committed = True

        def rollback(self):
            pass

        def close(self):
            pass
    conn = Conn()
    import types
    monkeypatch.setitem(__import__("sys").modules, "psycopg2",
                        types.SimpleNamespace(connect=lambda dsn: conn))
    assert mp.main(["--database-url", "postgresql://fake/db"]) == 0
    out = capsys.readouterr().out
    assert "DRY RUN" in out and "Acme" not in out          # names only with --show-names
    assert conn.cur.executed[0][0] == "SET TRANSACTION READ ONLY"
    assert not conn.committed and not any(s.startswith("INSERT") for s, _ in conn.cur.executed)
    conn2 = Conn()
    monkeypatch.setitem(__import__("sys").modules, "psycopg2",
                        types.SimpleNamespace(connect=lambda dsn: conn2))
    assert mp.main(["--database-url", "postgresql://fake/db", "--commit"]) == 0
    assert conn2.committed and any(s.startswith("INSERT") for s, _ in conn2.cur.executed)
