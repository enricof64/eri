# SPDX-License-Identifier: MPL-2.0
"""Earcon packs (SPEC §41): who sees them, the per-person flag, safe file serving."""
import json

import pytest

from conftest import bearer

H_ALICE = bearer("sbmcp_alice")
H_BOB = bearer("sbmcp_bob")
H_SVC = bearer("sbmcp_svc")


@pytest.fixture
def people(fake, tmp_path, monkeypatch):
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    fake.add_token("sbmcp_bob", "bob", ["bob"], name="app-bob")
    fake.add_token("sbmcp_svc", "all", ["all"], name="integration")
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human"},
                  {"user_id": "bob", "display_name": "Bob", "kind": "human"}]
    monkeypatch.setenv("EARCONS_PREFS_STORE", str(tmp_path / "earcons_prefs.json"))
    monkeypatch.setenv("EARCONS_USERS", "alice")
    return fake


def make_pack(tmp_path, monkeypatch, events=None, files=("hi.mp3", "ok.mp3", "done.wav")):
    d = tmp_path / "pack"
    d.mkdir()
    for f in files:
        (d / f).write_bytes(b"ID3" + f.encode() * 10)
    (d / "secret.txt").write_text("not a cue")
    events = events if events is not None else {
        "greet": ["hi.mp3"], "ack": ["ok.mp3", "ok.mp3"], "done": "done.wav",
        "error": ["missing.mp3"], "bogus": ["hi.mp3"],
    }
    (d / "earcons.json").write_text(json.dumps({"name": "Test cues", "events": events}))
    monkeypatch.setenv("EARCONS_DIR", str(d))
    return d


def test_off_without_dir(client, people, monkeypatch):
    monkeypatch.delenv("EARCONS_DIR", raising=False)
    r = client.get("/v1/app/earcons", headers=H_ALICE)
    assert r.status_code == 200
    assert r.json() == {"available": False, "enabled": False, "pack": None}
    assert client.put("/v1/app/earcons/prefs", json={"enabled": True}, headers=H_ALICE).status_code == 404
    assert client.get("/v1/app/earcons/files/hi.mp3", headers=H_ALICE).status_code == 404


def test_requires_auth(client, people, tmp_path, monkeypatch):
    make_pack(tmp_path, monkeypatch)
    assert client.get("/v1/app/earcons").status_code == 401
    assert client.get("/v1/app/earcons/files/hi.mp3").status_code == 401
    assert client.put("/v1/app/earcons/prefs", json={"enabled": True}).status_code == 401


def test_manifest_is_validated_and_default_off(client, people, tmp_path, monkeypatch):
    make_pack(tmp_path, monkeypatch)
    v = client.get("/v1/app/earcons", headers=H_ALICE).json()
    assert v["available"] is True and v["enabled"] is False
    ev = v["pack"]["events"]
    assert set(ev) == {"greet", "ack", "done"}            # unknown event and missing file dropped
    assert [f["file"] for f in ev["ack"]] == ["ok.mp3"]  # duplicates collapsed
    assert ev["done"][0]["file"] == "done.wav" and len(ev["done"][0]["sha256"]) == 64
    assert v["pack"]["name"] == "Test cues" and v["pack"]["version"]


def test_only_listed_people(client, people, tmp_path, monkeypatch):
    make_pack(tmp_path, monkeypatch)
    assert client.get("/v1/app/earcons", headers=H_BOB).json()["available"] is False
    assert client.get("/v1/app/earcons/files/hi.mp3", headers=H_BOB).status_code == 404
    assert client.put("/v1/app/earcons/prefs", json={"enabled": True}, headers=H_BOB).status_code == 404
    # a service token is never a person
    assert client.get("/v1/app/earcons", headers=H_SVC).json()["available"] is False


def test_default_owner_is_primary_user(client, people, tmp_path, monkeypatch):
    make_pack(tmp_path, monkeypatch)
    monkeypatch.delenv("EARCONS_USERS")
    people.add_token("sbmcp_erin", "erin", ["erin"], name="app-erin")
    people.users = [{"user_id": "erin", "display_name": "Erin", "kind": "human", "is_primary": True},
                    {"user_id": "alice", "display_name": "Alice", "kind": "human"}]
    assert client.get("/v1/app/earcons", headers=bearer("sbmcp_erin")).json()["available"] is True
    assert client.get("/v1/app/earcons", headers=H_ALICE).json()["available"] is False


def test_enable_is_per_person(client, people, tmp_path, monkeypatch):
    make_pack(tmp_path, monkeypatch)
    monkeypatch.setenv("EARCONS_USERS", "alice,bob")
    r = client.put("/v1/app/earcons/prefs", json={"enabled": True}, headers=H_ALICE)
    assert r.status_code == 200 and r.json()["enabled"] is True
    assert client.get("/v1/app/earcons", headers=H_ALICE).json()["enabled"] is True
    assert client.get("/v1/app/earcons", headers=H_BOB).json()["enabled"] is False
    r = client.put("/v1/app/earcons/prefs", json={"enabled": False}, headers=H_ALICE)
    assert r.json()["enabled"] is False


def test_manifest_etag(client, people, tmp_path, monkeypatch):
    make_pack(tmp_path, monkeypatch)
    r = client.get("/v1/app/earcons", headers=H_ALICE)
    etag = r.headers["etag"]
    r2 = client.get("/v1/app/earcons", headers={**H_ALICE, "If-None-Match": etag})
    assert r2.status_code == 304
    client.put("/v1/app/earcons/prefs", json={"enabled": True}, headers=H_ALICE)
    r3 = client.get("/v1/app/earcons", headers={**H_ALICE, "If-None-Match": etag})
    assert r3.status_code == 200 and r3.headers["etag"] != etag   # the flag is part of the view


def test_file_served_with_etag(client, people, tmp_path, monkeypatch):
    d = make_pack(tmp_path, monkeypatch)
    r = client.get("/v1/app/earcons/files/hi.mp3", headers=H_ALICE)
    assert r.status_code == 200
    assert r.content == (d / "hi.mp3").read_bytes()
    assert r.headers["content-type"] == "audio/mpeg"
    assert "private" in r.headers["cache-control"]
    r2 = client.get("/v1/app/earcons/files/hi.mp3", headers={**H_ALICE, "If-None-Match": r.headers["etag"]})
    assert r2.status_code == 304 and not r2.content
    assert client.get("/v1/app/earcons/files/done.wav", headers=H_ALICE).headers["content-type"] == "audio/wav"


@pytest.mark.parametrize("name", ["secret.txt", "earcons.json", "missing.mp3", "..%2Fearcons.json",
                                  "%2Fetc%2Fpasswd", ".hidden.mp3"])
def test_only_listed_files(client, people, tmp_path, monkeypatch, name):
    make_pack(tmp_path, monkeypatch)
    assert client.get(f"/v1/app/earcons/files/{name}", headers=H_ALICE).status_code == 404


def test_broken_manifest_is_unavailable(client, people, tmp_path, monkeypatch):
    d = make_pack(tmp_path, monkeypatch)
    (d / "earcons.json").write_text("{not json")
    assert client.get("/v1/app/earcons", headers=H_ALICE).json()["available"] is False
    (d / "earcons.json").write_text(json.dumps({"events": {"greet": ["../etc/passwd.mp3"]}}))
    assert client.get("/v1/app/earcons", headers=H_ALICE).json()["available"] is False


def test_oversized_file_dropped(client, people, tmp_path, monkeypatch):
    from assist.voice import earcons
    d = make_pack(tmp_path, monkeypatch)
    (d / "hi.mp3").write_bytes(b"x" * (earcons.MAX_FILE_BYTES + 1))
    ev = client.get("/v1/app/earcons", headers=H_ALICE).json()["pack"]["events"]
    assert "greet" not in ev


def test_manifest_script_maps_prefixes_and_prefers_mp3(tmp_path):
    import importlib.util
    import os
    spec = importlib.util.spec_from_file_location(
        "earcons_manifest", os.path.join(os.path.dirname(__file__), "..", "scripts", "earcons_manifest.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    for f in ("greet_a.mp3", "greet_a.wav", "greet_b.wav", "ack_x.mp3", "done_y.ogg",
              "err_z.mp3", "error_w.mp3", "notes.txt", "other.mp3"):
        (tmp_path / f).write_bytes(b"x")
    ev = mod.build(str(tmp_path))
    assert ev == {"greet": ["greet_a.mp3", "greet_b.wav"], "ack": ["ack_x.mp3"],
                  "done": ["done_y.ogg"], "error": ["err_z.mp3", "error_w.mp3"]}
    assert mod.build(str(tmp_path), ".wav")["greet"] == ["greet_a.wav", "greet_b.wav"]


def test_time_of_day_tags(client, people, tmp_path, monkeypatch):
    make_pack(tmp_path, monkeypatch, events={
        "greet": [{"file": "hi.mp3", "when": ["morning", "Afternoon", "brunch", "morning"]},
                  {"file": "ok.mp3", "when": "evening"},
                  {"file": "done.wav"},
                  {"file": "../x.mp3", "when": "night"}, {"when": "night"}, 42],
    })
    greet = client.get("/v1/app/earcons", headers=H_ALICE).json()["pack"]["events"]["greet"]
    assert [g["file"] for g in greet] == ["hi.mp3", "ok.mp3", "done.wav"]
    assert greet[0]["when"] == ["morning", "afternoon"]     # unknown parts dropped, no duplicates
    assert greet[1]["when"] == ["evening"]
    assert "when" not in greet[2]                           # untagged = any time (older phones: as before)
    # a tagged file is served like any other
    assert client.get("/v1/app/earcons/files/ok.mp3", headers=H_ALICE).status_code == 200


def test_manifest_script_keeps_time_tags(tmp_path):
    import importlib.util
    import os
    spec = importlib.util.spec_from_file_location(
        "earcons_manifest", os.path.join(os.path.dirname(__file__), "..", "scripts", "earcons_manifest.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    old = {"events": {"greet": [{"file": "greet_morning.wav", "when": ["morning"]}, "greet_hi.mp3"]}}
    ev = mod.keep_when({"greet": ["greet_hi.mp3", "greet_morning.mp3"], "ack": ["ack_ok.mp3"]}, old)
    assert ev == {"greet": ["greet_hi.mp3", {"file": "greet_morning.mp3", "when": ["morning"]}], "ack": ["ack_ok.mp3"]}
    assert mod.keep_when({"ack": ["a.mp3"]}, None) == {"ack": ["a.mp3"]}



# ── SPEC §41.3: what a cue says, and the cue heard as the user ──────────────

def test_cue_text_stays_on_the_server(client, people, tmp_path, monkeypatch):
    from assist.voice import earcons
    make_pack(tmp_path, monkeypatch, events={
        "greet": [{"file": "hi.mp3", "text": "Bentornato, signore."}, "ok.mp3"],
        "done": [{"file": "done.wav", "text": "Fatto, signore.", "when": "night"}],
    })
    v = client.get("/v1/app/earcons", headers=H_ALICE).json()
    assert "text" not in json.dumps(v["pack"])          # the phone does not need it
    assert v["pack"]["events"]["done"][0]["when"] == ["night"]
    assert earcons.cue_texts() == ["Bentornato, signore.", "Fatto, signore."]


def test_cue_echo_removed_only_for_whom_the_pack_is_on(client, people, tmp_path, monkeypatch, caplog):
    from assist.voice import earcons
    from assist.auth import Principal
    make_pack(tmp_path, monkeypatch, events={"greet": [{"file": "hi.mp3", "text": "Bentornato, signore."}]})
    alice = Principal("alice", ("alice",), "app-alice", "alice", display_name="Alice")
    bob = Principal("bob", ("bob",), "app-bob", "bob", display_name="Bob")
    said = "Bentornato, signore. Lumus."
    assert earcons.strip_cue_echo(alice, said) == said        # pack not turned on yet
    assert client.put("/v1/app/earcons/prefs", json={"enabled": True}, headers=H_ALICE).status_code == 200
    with caplog.at_level("INFO", logger="brain-assist.earcons"):
        assert earcons.strip_cue_echo(alice, said) == "Lumus."
    assert "removed the cue" in caplog.text
    assert earcons.strip_cue_echo(alice, "Che ore sono?") == "Che ore sono?"
    assert earcons.strip_cue_echo(bob, said) == said          # not in EARCONS_USERS: no cues on his phone


def test_manifest_script_reads_texts_from_tsv(tmp_path):
    import importlib.util
    import os
    spec = importlib.util.spec_from_file_location(
        "earcons_manifest", os.path.join(os.path.dirname(__file__), "..", "scripts", "earcons_manifest.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    tsv = tmp_path / "cues.tsv"
    tsv.write_text("file\tuse\ttext\tduration\n"
                   "greet_hi.mp3\tgreeting\tBentornato, signore.\t1.2s\n"
                   "ack_ok.mp3\tack\t\t1s\n", encoding="utf-8")
    texts = mod.read_texts(str(tsv))
    assert texts == {"greet_hi": "Bentornato, signore."}
    old = {"events": {"greet": [{"file": "greet_hi.wav", "when": ["evening"]}],
                      "ack": [{"file": "ack_ok.mp3", "text": "Subito."}]}}
    ev = mod.keep_when({"greet": ["greet_hi.mp3"], "ack": ["ack_ok.mp3"]}, old, texts)
    assert ev == {"greet": [{"file": "greet_hi.mp3", "when": ["evening"], "text": "Bentornato, signore."}],
                  "ack": [{"file": "ack_ok.mp3", "text": "Subito."}]}
    bad = tmp_path / "bad.tsv"
    bad.write_text("name\twhat\n", encoding="utf-8")
    with pytest.raises(ValueError):
        mod.read_texts(str(bad))
