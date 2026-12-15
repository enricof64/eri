# SPDX-License-Identifier: MPL-2.0
"""Sistema → Aggiornamenti: GET /v1/system/updates è solo per amministratori e
legge lo snapshot scritto dall'host (scripts/container_updates.py)."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from conftest import CALLERS

URL = "/v1/system/updates"


def _snap(**over):
    s = {
        "schema": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "summary": {"total": 2, "da_aggiornare": 1},
        "containers": [
            {"name": "vikunja", "project": "vikunja", "image": "vikunja/vikunja:latest",
             "status": "aggiornamento_disponibile"},
            {"name": "eri-brain-api", "project": "second_brain", "status": "fissata_aggiornata"},
        ],
        "errors": [],
    }
    s.update(over)
    return s


@pytest.fixture
def snapfile(tmp_path, monkeypatch):
    p = tmp_path / "containers.json"
    monkeypatch.setenv("SYSTEM_UPDATES_FILE", str(p))
    return p


@pytest.mark.parametrize("who", ["oidc-alice", "admin-token"])
def test_admin_reads_snapshot(client, snapfile, who):
    snapfile.write_text(json.dumps(_snap()))
    r = client.get(URL, headers=CALLERS[who])
    assert r.status_code == 200
    d = r.json()
    assert d["status"] == "ok" and d["stale"] is False
    assert [c["name"] for c in d["containers"]] == ["vikunja", "eri-brain-api"]
    assert d["summary"]["da_aggiornare"] == 1


@pytest.mark.parametrize("who", ["oidc-bob", "bob-token", "alice-token", "service-all"])
def test_non_admin_is_refused(client, snapfile, who):
    """Nomi e versioni dei servizi sono interni: nemmeno il conteggio trapela."""
    snapfile.write_text(json.dumps(_snap()))
    r = client.get(URL, headers=CALLERS[who])
    assert r.status_code == 403
    assert "vikunja" not in r.text


def test_no_credentials_is_refused(client, snapfile):
    snapfile.write_text(json.dumps(_snap()))
    assert client.get(URL, headers=CALLERS["no-token"]).status_code in (401, 403)


def test_missing_snapshot_is_a_friendly_empty_state(client, snapfile):
    r = client.get(URL, headers=CALLERS["oidc-alice"])
    assert r.status_code == 200
    assert r.json()["status"] == "missing"
    assert r.json()["containers"] == []


def test_invalid_snapshot(client, snapfile):
    snapfile.write_text("{not json")
    d = client.get(URL, headers=CALLERS["oidc-alice"]).json()
    assert d["status"] == "invalid" and d["containers"] == []
    snapfile.write_text(json.dumps({"containers": "nope"}))
    assert client.get(URL, headers=CALLERS["oidc-alice"]).json()["status"] == "invalid"


def test_old_snapshot_is_flagged_stale(client, snapfile):
    old = (datetime.now(timezone.utc) - timedelta(hours=30)).isoformat()
    snapfile.write_text(json.dumps(_snap(generated_at=old)))
    d = client.get(URL, headers=CALLERS["oidc-alice"]).json()
    assert d["status"] == "ok" and d["stale"] is True and d["age_s"] >= 30 * 3600 - 5


# ── /v1/system/paths: host paths declared by the install, never hard-coded ───
PATHS = "/v1/system/paths"


def test_paths_unset_by_default(client, monkeypatch):
    for k in ("BRAIN_INSTALL_DIR", "BRAIN_COMPOSE_DIR", "BRAIN_MARKDOWN_DIR"):
        monkeypatch.delenv(k, raising=False)
    r = client.get(PATHS, headers=CALLERS["oidc-alice"])
    assert r.status_code == 200
    assert r.json() == {"install_dir": "", "compose_dir": "", "markdown_dir": ""}


def test_paths_from_env(client, monkeypatch):
    monkeypatch.setenv("BRAIN_INSTALL_DIR", "/srv/second-brain")
    monkeypatch.setenv("BRAIN_COMPOSE_DIR", "/srv/compose/second_brain/")
    monkeypatch.delenv("BRAIN_MARKDOWN_DIR", raising=False)
    d = client.get(PATHS, headers=CALLERS["admin-token"]).json()
    assert d == {"install_dir": "/srv/second-brain/", "compose_dir": "/srv/compose/second_brain/",
                 "markdown_dir": "/srv/second-brain/markdown/"}
    monkeypatch.setenv("BRAIN_MARKDOWN_DIR", "/data/md")
    assert client.get(PATHS, headers=CALLERS["admin-token"]).json()["markdown_dir"] == "/data/md/"


@pytest.mark.parametrize("who", ["oidc-bob", "bob-token", "alice-token", "service-all"])
def test_paths_admin_only(client, monkeypatch, who):
    monkeypatch.setenv("BRAIN_INSTALL_DIR", "/srv/second-brain")
    r = client.get(PATHS, headers=CALLERS[who])
    assert r.status_code == 403 and "/srv/second-brain" not in r.text
