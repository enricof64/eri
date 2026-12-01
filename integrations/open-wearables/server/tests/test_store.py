# SPDX-License-Identifier: AGPL-3.0-only
"""The per-person encrypted store: nothing readable on disk, nothing
movable between people."""
import base64
import os
import sqlite3

import pytest

from health_agent import store


@pytest.fixture
def env(tmp_path, monkeypatch):
    k = tmp_path / "k"
    k.write_text(base64.urlsafe_b64encode(os.urandom(32)).decode())
    monkeypatch.setenv("HEALTH_MASTER_KEY_FILE", str(k))
    monkeypatch.setenv("HEALTH_DATA_DIR", str(tmp_path / "d"))
    return tmp_path


def test_encrypted_at_rest_and_per_person_file(env):
    a = store.open_store("alice")
    rid = a.add("esame", {"nome": "Ferritina", "valore": 18, "nota": "SEGRETISSIMO"})
    raw = (env / "d" / "persone" / "alice.sqlite").read_bytes()
    assert b"Ferritina" not in raw and b"SEGRETISSIMO" not in raw
    assert oct((env / "d" / "persone" / "alice.sqlite").stat().st_mode & 0o777) == "0o600"
    assert oct((env / "d" / "persone").stat().st_mode & 0o777) == "0o700"
    assert a.get("esame", rid)["valore"] == 18
    b = store.open_store("bob")
    assert b.list("esame") == []


def test_blob_copied_to_another_person_does_not_decrypt(env):
    a = store.open_store("alice")
    rid = a.add("farmaco", {"nome": "X"})
    blob = sqlite3.connect(str(a.path)).execute("SELECT blob FROM records WHERE id=?", (rid,)).fetchone()[0]
    b = store.open_store("bob")
    db = sqlite3.connect(str(b.path))
    db.execute("INSERT INTO records VALUES (?,?,?,?)", (rid, "farmaco", 0, blob))
    db.commit()
    assert b.list("farmaco") == []                     # AAD binds person, kind and id
    db.execute("INSERT INTO records VALUES (?,?,?,?)", ("other", "farmaco", 0, a._seal("farmaco", rid, {"x": 1})))
    db.commit()
    assert b.list("farmaco") == []


def test_wrong_master_key_reads_nothing(env, monkeypatch):
    a = store.open_store("alice")
    a.add("esame", {"v": 1})
    k2 = env / "k2"
    k2.write_text(base64.urlsafe_b64encode(os.urandom(32)).decode())
    monkeypatch.setenv("HEALTH_MASTER_KEY_FILE", str(k2))
    assert store.open_store("alice").list("esame") == []


def test_fail_closed(env, monkeypatch):
    monkeypatch.delenv("HEALTH_MASTER_KEY_FILE")
    with pytest.raises(store.StoreUnavailable):
        store.open_store("alice")
    monkeypatch.setenv("HEALTH_MASTER_KEY", "short")
    with pytest.raises(store.StoreUnavailable):
        store.open_store("alice")
    with pytest.raises(store.StoreUnavailable):
        store.UserStore("../etc")


def test_delete(env):
    a = store.open_store("alice")
    rid = a.add("esame", {"v": 1})
    assert a.delete("esame", [rid]) == 1 and a.list("esame") == []
