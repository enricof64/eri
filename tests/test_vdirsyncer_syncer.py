# SPDX-License-Identifier: MPL-2.0
"""vdirsyncer/syncer.py: config rendering, the historical pair, logging hygiene."""
import importlib.util
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared"))  # compat_env (copied next to syncer.py in the image)

SPEC = importlib.util.spec_from_file_location("syncer", Path(__file__).resolve().parents[1] / "vdirsyncer" / "syncer.py")
syncer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(syncer)

ENV = {"NEXTCLOUD_URL": "https://nc.example", "NC_DAV_USER": "alice", "NC_DAV_APP_PASSWORD": "app-pass-1",
       "MONICA_TOKEN": "tok-1", "MONICA_DAV_EMAIL": "alice@example.com", "VDIR_PROFILE": "owner"}


def pair(owner, email, pw="pw-bob"):
    return {"name": "p_" + owner, "owner": owner, "conflict": "a wins",
            "a": {"url": "https://dav.example/bob/contacts/", "username": owner, "password": pw},
            "b": {"url": f"http://monica:80/dav/addressbooks/{email}/contacts/", "username": email, "password": "tok-b"}}


def test_the_historical_pair_renders_like_the_old_template():
    out = syncer.render([syncer.legacy_pair(ENV)])
    assert out == "\n".join([
        '[general]', 'status_path = "/data/status/"', '',
        '[pair nc_monica_owner]', 'a = "nc_owner"', 'b = "monica_owner"', 'collections = null',
        'conflict_resolution = "a wins"', '',
        '[storage nc_owner]', 'type = "carddav"',
        'url = "https://nc.example/remote.php/dav/addressbooks/users/alice/contacts/"',
        'username = "alice"', 'password = "app-pass-1"', '',
        '[storage monica_owner]', 'type = "carddav"',
        'url = "http://monica:80/dav/addressbooks/alice@example.com/contacts/"',
        'username = "alice@example.com"', 'password = "tok-1"', ''])


def test_historical_pair_stays_off_without_its_password_or_variables():
    assert syncer.legacy_pair({}) is None
    assert syncer.legacy_pair({**ENV, "NC_DAV_APP_PASSWORD": "CHANGE_ME"}) is None
    assert syncer.legacy_pair({**ENV, "MONICA_TOKEN": ""}) is None


def test_per_person_pairs_and_one_writer_per_monica_book():
    legacy = syncer.legacy_pair(ENV)
    merged = syncer.merge([pair("bob", "bob@example.com"), pair("al", "ALICE@example.com")], legacy)
    assert [p["name"] for p in merged] == ["nc_monica_owner", "p_bob"]
    text = syncer.render(merged)
    assert text.count("[pair ") == 2 and "[storage p_bob_a]" in text and "[storage p_bob_b]" in text


def test_values_are_json_quoted_so_a_hostile_value_cannot_add_a_line():
    p = pair("bob", "bob@example.com", pw='x"\nstatus_path = "/etc"')
    text = syncer.render([p])
    assert '\nstatus_path = "/etc"' not in text
    assert json.dumps(p["a"]["password"]) in text


def test_scrub_removes_every_secret_and_truncates():
    secrets = syncer.secrets_of([pair("bob", "bob@example.com")])
    out = syncer.scrub("error talking to bob with pw-bob and tok-b " + "x" * 1000, secrets)
    assert "pw-bob" not in out and "tok-b" not in out and len(out) <= 300


def test_a_changed_address_triggers_discover_again():
    a, b = pair("bob", "bob@example.com"), pair("bob", "bob@example.com")
    assert syncer.fingerprint(a) == syncer.fingerprint(b)
    b["a"]["url"] = "https://other.example/bob/"
    assert syncer.fingerprint(a) != syncer.fingerprint(b)
    c = pair("bob", "bob@example.com", pw="new-password")
    assert syncer.fingerprint(a) == syncer.fingerprint(c)       # a new password is not a new pair


def test_sync_never_disables_vdirsyncers_empty_side_protection(monkeypatch, tmp_path):
    """vdirsyncer aborts when a side is completely emptied unless --force-delete is passed: we never pass it."""
    calls = []
    monkeypatch.setattr(syncer, "CONFIG_PATH", str(tmp_path / "config"))
    monkeypatch.setattr(syncer, "run_vdir", lambda args, secrets, stdin=b"": calls.append(args) or True)
    syncer.cycle([pair("bob", "bob@example.com")], {})
    assert any(a[0] == "sync" for a in calls)
    assert not any("--force-delete" in a for a in calls)
