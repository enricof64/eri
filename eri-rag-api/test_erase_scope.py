# SPDX-License-Identifier: MPL-2.0
"""Audit P-1: the RAG half of an erasure. Service token only, dry run by default, one scope, idempotent."""
import pytest

import test_isolation as ti
from test_isolation import CALLERS, srv  # noqa: F401  (the autouse `world` fixture comes with the import)
from test_isolation import world  # noqa: F401


class _Cur(ti.Cur):
    def fetchone(self):
        return (4,)


class _Conn(ti.Conn):
    def cursor(self, cursor_factory=None):
        return _Cur(self)


@pytest.fixture
def conn(monkeypatch):
    c = _Conn()
    monkeypatch.setattr(srv, "get_conn", lambda: c)
    return c


@pytest.fixture
def client():
    from fastapi.testclient import TestClient
    return TestClient(srv.app, raise_server_exceptions=False)


def _deletes(c):
    return [" ".join(q.split()) for q, _ in c.executed if q.lstrip().startswith("DELETE")]


def test_dry_run_is_the_default(client, conn):
    r = client.post("/v1/admin/erase-scope", headers=CALLERS["service-all"], json={"user_id": "bob"})
    assert r.status_code == 200, r.text
    assert r.json()["dry_run"] is True and r.json()["removed"] == 16       # 4 tables x 4 invented rows
    assert not _deletes(conn)


def test_live_removes_chunks_jobs_candidates_and_tombstones_of_that_scope_only(client, conn):
    r = client.post("/v1/admin/erase-scope", headers=CALLERS["service-all"], json={"user_id": "bob", "dry_run": False})
    assert r.status_code == 200, r.text
    d = _deletes(conn)
    assert len(d) == 4 and all("DELETE FROM" in q for q in d)
    assert any("eri_rag" in q for q in d) and any("ingest_tombstones" in q for q in d)
    assert all(p[-1] == "bob" for q, p in conn.executed if q.lstrip().startswith("DELETE"))


def test_a_project_erase_only_touches_that_projects_chunks(client, conn):
    client.post("/v1/admin/erase-scope", headers=CALLERS["service-all"],
                json={"user_id": "bob", "dry_run": False, "project": "apollo"})
    d = _deletes(conn)
    assert len(d) == 1 and "payload->>'project' = %s" in d[0]


@pytest.mark.parametrize("who", ["bob-token", "alice-token", "oidc-bob", "no-token"])
def test_not_for_people(client, conn, who):
    r = client.post("/v1/admin/erase-scope", headers=CALLERS[who], json={"user_id": "bob", "dry_run": False})
    assert r.status_code in (401, 403)
    assert not _deletes(conn)


def test_a_non_identifier_is_refused(client, conn):
    r = client.post("/v1/admin/erase-scope", headers=CALLERS["service-all"], json={"user_id": "bob'; --", "dry_run": False})
    assert r.status_code == 422 and not _deletes(conn)


def test_export_scope_is_service_only_and_leaves_the_embedding_out(client, conn, monkeypatch):
    rows = [{"doc_id": "d1", "source": "notes", "text": "invented", "user_id": "bob"}]

    class Cx(_Cur):
        def fetchall(self):
            return [(rows[0],)]
    class Cn(_Conn):
        def cursor(self, cursor_factory=None):
            return Cx(self)
    c = Cn()
    monkeypatch.setattr(srv, "get_conn", lambda: c)
    ok = client.post("/v1/admin/export-scope", headers=CALLERS["service-all"], json={"user_id": "bob"})
    assert ok.status_code == 200 and ok.json()["rows"] == rows and ok.json()["next"] is None
    assert not any("embedding" in q.split("FROM")[0] for q, _ in c.executed)
    assert client.post("/v1/admin/export-scope", headers=CALLERS["bob-token"], json={"user_id": "bob"}).status_code in (401, 403)


# ── purge ONE source (a frozen copy of a service that is gone) ───────────────

def test_purge_source_is_a_dry_run_by_default_and_counts(client, conn):
    r = client.post("/v1/admin/purge-source", headers=CALLERS["service-all"], json={"source": "legacy"})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["dry_run"] is True and d["source"] == "legacy" and not _deletes(conn)
    assert d["counts"]["chunks"] == 4 and d["counts"]["documents"] == 4 and d["counts"]["queued_jobs"] == 4
    assert d["counts"]["status_rows"] == 4 and d["removed"] == 12


def test_purge_source_live_deletes_only_that_source_and_keeps_the_tombstones(client, conn):
    r = client.post("/v1/admin/purge-source", headers=CALLERS["service-all"], json={"source": "legacy", "dry_run": False})
    assert r.status_code == 200, r.text
    d = _deletes(conn)
    assert len(d) == 3 and any("eri_rag" in q for q in d) and any("ingest_jobs" in q for q in d)
    assert any("ingest_source_status" in q for q in d)
    assert not any("ingest_tombstones" in q for q in d)
    assert all(p[0] == "legacy" for q, p in conn.executed if q.lstrip().startswith("DELETE"))


def test_purge_source_for_one_user_leaves_the_source_status(client, conn):
    client.post("/v1/admin/purge-source", headers=CALLERS["service-all"], json={"source": "legacy", "user_id": "bob", "dry_run": False})
    d = _deletes(conn)
    assert len(d) == 2 and not any("ingest_source_status" in q for q in d)
    assert all("payload->>'user_id' = %s" in q for q in d)


@pytest.mark.parametrize("who", ["bob-token", "alice-token", "oidc-bob", "no-token"])
def test_purge_source_is_not_for_people(client, conn, who):
    r = client.post("/v1/admin/purge-source", headers=CALLERS[who], json={"source": "legacy", "dry_run": False})
    assert r.status_code in (401, 403) and not _deletes(conn)


@pytest.mark.parametrize("bad", ["", "a b", "x'; --", "../x", "UPPER space"])
def test_purge_source_refuses_a_source_that_is_not_an_identifier(client, conn, bad):
    r = client.post("/v1/admin/purge-source", headers=CALLERS["service-all"], json={"source": bad, "dry_run": False})
    assert r.status_code == 422 and not _deletes(conn)
