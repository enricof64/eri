# SPDX-License-Identifier: MPL-2.0
"""SPEC §850.7: voice test sessions are stored per user, capped, typed, expiring, deletable, erasable."""
from __future__ import annotations

import os
import time

from conftest import bearer
from assist import erase
from assist.voice import testfiles as voice_test

WAV = b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\x00" * 40
NAME = "voce-20261208-203000.wav"
LOG = "voce-20261208-203000.log.txt"


def _tok(fake, uid="erin", token="sbmcp_vt"):
    fake.add_token(token, uid, [uid, "family"])
    return bearer(token)


def _up(client, h, name, body, **kw):
    return client.post("/v1/app/voice-test/files", content=body, headers={**h, "X-File-Name": name}, **kw)


def test_requires_auth(client):
    assert client.post("/v1/app/voice-test/files", content=WAV, headers={"X-File-Name": NAME}).status_code == 401
    assert client.get("/v1/app/voice-test/files").status_code == 401


def test_upload_list_delete_roundtrip(client, fake, monkeypatch, tmp_path):
    monkeypatch.setenv("VOICE_TEST_DIR", str(tmp_path))
    h = _tok(fake)
    r = _up(client, h, NAME, WAV)
    assert r.status_code == 200 and r.json()["bytes"] == len(WAV)
    assert _up(client, h, LOG, "+0ms turn 1 score=0.71\n".encode()).status_code == 200
    assert (tmp_path / "erin" / NAME).is_file()
    assert oct((tmp_path / "erin" / NAME).stat().st_mode & 0o777) == "0o600"
    files = client.get("/v1/app/voice-test/files", headers=h).json()["files"]
    assert sorted(f["name"] for f in files) == sorted([NAME, LOG])
    assert client.delete(f"/v1/app/voice-test/files/{NAME}", headers=h).status_code == 200
    assert not (tmp_path / "erin" / NAME).exists()
    assert client.delete(f"/v1/app/voice-test/files/{NAME}", headers=h).status_code == 404
    assert client.delete("/v1/app/voice-test/files", headers=h).json()["deleted"] == 1
    assert client.get("/v1/app/voice-test/files", headers=h).json()["files"] == []


def test_only_the_safe_names_are_accepted(client, fake, monkeypatch, tmp_path):
    monkeypatch.setenv("VOICE_TEST_DIR", str(tmp_path / "vt"))
    h = _tok(fake)
    for bad in ("../x.wav", "voce-20261208-203000.mp3", "voce-1.wav", "a/b.wav", "", "voce-20261208-203000.wav/..",
                "voce-20261208-203000.log.txt.part", "VOCE-20261208-203000.wav"):
        assert _up(client, h, bad, WAV).status_code == 422, bad
    assert not (tmp_path / "vt").exists() or list((tmp_path / "vt").rglob("*")) == []


def test_content_must_match_the_name(client, fake, monkeypatch, tmp_path):
    monkeypatch.setenv("VOICE_TEST_DIR", str(tmp_path))
    h = _tok(fake)
    assert _up(client, h, NAME, b"MZ\x90\x00 not a wav at all").status_code == 422
    assert _up(client, h, NAME, b"").status_code == 422
    assert _up(client, h, LOG, b"\xff\xfe\x00\x01binary").status_code == 422
    assert list((tmp_path / "erin").glob("*")) == []          # no half file left behind


def test_size_cap_is_enforced_while_streaming(client, fake, monkeypatch, tmp_path):
    monkeypatch.setenv("VOICE_TEST_DIR", str(tmp_path))
    monkeypatch.setenv("VOICE_TEST_MAX_MB", "1")
    h = _tok(fake)
    big = WAV + b"\x00" * (1024 * 1024)
    assert _up(client, h, NAME, big).status_code == 413
    assert list((tmp_path / "erin").glob("*")) == []
    assert _up(client, h, NAME, WAV + b"\x00" * 1000).status_code == 200


def test_users_are_separate(client, fake, monkeypatch, tmp_path):
    monkeypatch.setenv("VOICE_TEST_DIR", str(tmp_path))
    a = _tok(fake, "erin", "sbmcp_a")
    b = _tok(fake, "casey", "sbmcp_b")
    assert _up(client, a, NAME, WAV).status_code == 200
    assert client.get("/v1/app/voice-test/files", headers=b).json()["files"] == []
    assert client.delete(f"/v1/app/voice-test/files/{NAME}", headers=b).status_code == 404
    assert (tmp_path / "erin" / NAME).is_file()


def test_retention_deletes_old_files_only(monkeypatch, tmp_path):
    monkeypatch.setenv("VOICE_TEST_DIR", str(tmp_path))
    monkeypatch.setenv("VOICE_TEST_RETENTION_DAYS", "30")
    d = tmp_path / "erin"
    d.mkdir()
    old, new, other = d / NAME, d / "voce-20261208-210000.wav", d / "notes.txt"
    for f in (old, new, other):
        f.write_bytes(WAV)
    t = time.time()
    os.utime(old, (t - 31 * 86400, t - 31 * 86400))
    os.utime(other, (t - 90 * 86400, t - 90 * 86400))
    assert voice_test.purge() == 1
    assert not old.exists() and new.exists() and other.exists()     # a stranger file is never touched


def test_upload_runs_the_purge(client, fake, monkeypatch, tmp_path):
    monkeypatch.setenv("VOICE_TEST_DIR", str(tmp_path))
    d = tmp_path / "casey"
    d.mkdir()
    old = d / "voce-20260101-000000.wav"
    old.write_bytes(WAV)
    t = time.time()
    os.utime(old, (t - 40 * 86400, t - 40 * 86400))
    assert _up(client, _tok(fake), NAME, WAV).status_code == 200
    assert not old.exists()


def test_erase_removes_the_folder(monkeypatch, tmp_path):
    monkeypatch.setenv("VOICE_TEST_DIR", str(tmp_path))
    (tmp_path / "erin").mkdir()
    (tmp_path / "erin" / NAME).write_bytes(WAV)
    (tmp_path / "casey").mkdir()
    (tmp_path / "casey" / NAME).write_bytes(WAV)
    assert voice_test.erase_user_files(["erin"], dry_run=True) == 1
    assert (tmp_path / "erin" / NAME).exists()
    assert voice_test.erase_user_files(["erin", "../etc"], dry_run=False) == 1
    assert not (tmp_path / "erin").exists() and (tmp_path / "casey" / NAME).exists()


def test_nothing_here_touches_the_brain():
    src = open(voice_test.__file__, encoding="utf-8").read()
    for word in ("mem0", "rag", "ingest", "remember", "orchestrator", "memory"):
        assert f"import {word}" not in src and f"from .{word}" not in src
