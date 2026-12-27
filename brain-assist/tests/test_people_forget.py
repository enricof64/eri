# SPDX-License-Identifier: MPL-2.0
"""The assistant's part of "forget this person": the address decisions in the people-ingest store and every copy of the contacts
backup. Invented data."""
import json
import os

import pytest

from assist import contacts_backup as cb
from assist import internal
from assist.people_ingest import store

H = {"Authorization": "Bearer int-tok"}


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setenv("PEOPLE_INGEST_STORE", str(tmp_path / "ingest.sqlite"))
    monkeypatch.setenv("CONTACTS_BACKUP_DIR", str(tmp_path / "bk"))
    monkeypatch.setenv("JOBS_STATE", str(tmp_path / "jobs.json"))
    monkeypatch.setenv("INTERNAL_TOKEN", "int-tok")
    internal.reset_state()
    store.reset()
    yield


def _seed():
    store.upsert_candidate("erin", "mail", "h-nova", "n***@example.org", "many", [7, 9], "2026-12-20", 3)
    store.upsert_candidate("erin", "mail", "h-luna", "l***@example.org", "many", [9], "2026-12-21", 2)
    store.upsert_candidate("erin", "mail", "h-other", "o***@example.org", "many", [7], "2026-12-22", 1)
    ids = {r["key_hash"]: r["id"] for r in store._run("SELECT id, key_hash FROM candidates", (), many=True)}
    store.link("erin", ids["h-nova"], 7)
    store.link("erin", ids["h-luna"], 9)
    store.set_summary("erin", "mail:2026-12-20:h-nova", "2026-12-20", "ih", "nh", "ok")
    store.set_summary("erin", "mail:2026-12-21:h-luna", "2026-12-21", "ih", "nh", "ok")


def test_a_dry_run_counts_and_changes_nothing():
    _seed()
    c = store.forget_person("erin", 7)
    assert c == {"links": 1, "candidates": 1, "summaries": 1, "suggestions": 2}
    assert store.links("erin") == {"h-nova": 7, "h-luna": 9}


def test_forgetting_a_person_removes_their_links_candidates_summaries_and_suggestions_only():
    _seed()
    c = store.forget_person("erin", 7, dry_run=False)
    assert c["links"] == 1 and c["candidates"] == 1 and c["summaries"] == 1
    assert store.links("erin") == {"h-luna": 9}
    assert store.summary("erin", "mail:2026-12-20:h-nova") is None and store.summary("erin", "mail:2026-12-21:h-luna")
    left = {r["key_hash"]: json.loads(r["suggested"]) for r in store._run("SELECT key_hash, suggested FROM candidates", (), many=True)}
    assert "h-nova" not in left and left["h-other"] == [] and left["h-luna"] == [9]
    assert store.forget_person("erin", 7, dry_run=False) == {"links": 0, "candidates": 0, "summaries": 0, "suggestions": 0}


def test_another_persons_rows_are_not_touched():
    _seed()
    store.upsert_candidate("kim", "mail", "h-nova", "n***@example.org", "many", [7], "2026-12-20", 1)
    store.forget_person("erin", 7, dry_run=False)
    assert store._run("SELECT user_id FROM candidates WHERE key_hash='h-nova'", (), many=True) == [{"user_id": "kim"}]


def _files(tmp_path, n=2):
    f = tmp_path / "bk" / "erin"
    f.mkdir(parents=True)
    for name in ("contacts-erin-2026-12-26.vcf", "contacts-erin-2026-12-26.csv", "contacts-erin-latest.vcf", "contacts-erin-latest.csv"):
        (f / name).write_text("x")
    other = tmp_path / "bk" / "kim"
    other.mkdir()
    (other / "contacts-kim-latest.vcf").write_text("x")
    return f


def test_every_copy_of_the_backup_goes_and_nobody_elses(tmp_path):
    f = _files(tmp_path)
    assert cb.forget_files("erin", dry_run=True) == {"files": 4} and len(list(f.iterdir())) == 4
    assert cb.forget_files("erin", dry_run=False) == {"files": 4}
    assert list(f.iterdir()) == [] and (tmp_path / "bk" / "kim" / "contacts-kim-latest.vcf").exists()
    assert cb.forget_files("erin", dry_run=False) == {"files": 0}
    assert cb.forget_files("../kim", dry_run=False) == {"files": 0}


def test_the_internal_route_is_service_only_and_counts(tmp_path, client):
    _seed()
    _files(tmp_path)
    body = {"user_id": "erin", "person_id": 7}
    assert client.post("/v1/internal/people/forget", json=body).status_code in (401, 503)
    d = client.post("/v1/internal/people/forget", json=body, headers=H).json()
    assert d["dry_run"] is True and d["counts"]["links"] == 1 and d["counts"]["backup_files"] == 4
    assert store.links("erin")["h-nova"] == 7
    d = client.post("/v1/internal/people/forget", json={**body, "dry_run": False}, headers=H).json()
    assert d["counts"]["links"] == 1 and "h-nova" not in store.links("erin")
    assert not list((tmp_path / "bk" / "erin").iterdir())
