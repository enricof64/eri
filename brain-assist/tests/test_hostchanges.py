# SPDX-License-Identifier: MPL-2.0
"""Level 3 (design 2026-11-17 §19.2, §19.2.1; tests T29, T31-T35): typed host changes. Hostile input per kind, idempotence, the file
equals the approved preview, only the override and the profile line change, a hand-edited override is left alone, expiry."""
import json
import os
import pathlib
import re
import subprocess
import sys

import pytest

from assist import hostchanges as hc

ROOT = pathlib.Path(__file__).resolve().parents[2]
NETS = ["eri-ai", "bridge", "host"]
ROOTS = ["/srv/data"]


def mk(kind, **p):
    return hc.make_proposal(kind, p, NETS, ROOTS)


# ── the allow-list is the compose file's own (T31) ──────────────────────────

def test_the_service_list_is_exactly_the_base_compose_services():
    text = (ROOT / "docker-compose.yml").read_text()
    names = set(re.findall(r"^  ([a-z0-9][a-z0-9_-]*):\s*$", text[text.index("\nservices:"):], re.M))
    assert names == set(hc.ERI_SERVICES)
    assert "code-host" not in hc.PROFILES and not any("host" in p for p in hc.PROFILES)
    assert hc.NEVER_PUBLISH <= hc.ERI_SERVICES


@pytest.mark.parametrize("kind,params,code", [
    ("add_bind_mount", {"service": "postgres", "source": "/srv/data/x", "name": "v"}, "service.not_allowed"),
    ("add_bind_mount", {"service": "not-eri", "source": "/srv/data/x", "name": "v"}, "service.not_eri"),
    ("add_bind_mount", {"service": "eri-brain-ingest", "source": "/etc", "name": "v"}, "path.denied"),
    ("add_bind_mount", {"service": "eri-brain-ingest", "source": "/", "name": "v"}, "path.denied"),
    ("add_bind_mount", {"service": "eri-brain-ingest", "source": "/var/run/docker.sock", "name": "v"}, "path.denied"),
    ("add_bind_mount", {"service": "eri-brain-ingest", "source": "/srv/data/../../etc", "name": "v"}, "path.denied"),
    ("add_bind_mount", {"service": "eri-brain-ingest", "source": "/home/me", "name": "v"}, "path.outside_root"),
    ("add_bind_mount", {"service": "eri-brain-ingest", "source": "/srv/data/.ssh", "name": "v"}, "path.denied"),
    ("add_bind_mount", {"service": "eri-brain-ingest", "source": "/srv/data/api-key-store", "name": "v"}, "path.denied"),
    ("add_bind_mount", {"service": "eri-brain-ingest", "source": "/srv/data/x", "name": "../v"}, "param.invalid"),
    ("add_bind_mount", {"service": "eri-brain-ingest", "source": "/srv/data/x", "name": "v", "rw": True}, "param.unknown"),
    ("attach_network", {"service": "eri-brain-api", "network": "unknown-net"}, "network.unknown"),
    ("attach_network", {"service": "eri-brain-api", "network": "host"}, "network.denied"),
    ("attach_network", {"service": "other-container", "network": "eri-ai"}, "service.not_eri"),
    ("set_env_nonsecret", {"service": "eri-brain-api", "key": "PAPERLESS_TOKEN", "value": "x"}, "env.not_allowed"),
    ("set_env_nonsecret", {"service": "eri-brain-api", "key": "TZ", "value": "$(id)"}, "param.invalid"),
    ("set_env_nonsecret", {"service": "eri-brain-api", "key": "ERI_ASSISTANT_NAME", "value": "sk1234567890abcdefgh1234"}, "env.looks_secret"),
    ("set_env_nonsecret", {"service": "eri-brain-api", "key": "PATH", "value": "/x"}, "env.not_allowed"),
    ("publish_port", {"service": "postgres", "host_port": 5432, "container_port": 5432}, "service.not_allowed"),
    ("publish_port", {"service": "eri-brain-dashboard", "host_port": 80, "container_port": 80}, "param.invalid"),
    ("publish_port", {"service": "eri-brain-dashboard", "host_port": "8080", "container_port": 80}, "param.invalid"),
    ("enable_profile", {"profile": "code-host"}, "profile.not_allowed"),
    ("enable_profile", {"profile": "code"}, "profile.not_allowed"),
    ("create_path", {"path": "/srv/data/.env"}, "path.denied"),
    ("create_path", {"path": "/tmp/x"}, "path.outside_root"),
    ("add_healthcheck", {}, "kind.not_implemented"),
    ("add_proxy_route", {}, "kind.not_implemented"),
    ("rm_rf", {}, "kind.unknown"),
    ("recreate_service", {"service": "eri-brain-api; rm -rf /"}, "param.invalid"),
    ("pull_image", {"service": "eri-brain-api", "image": "evil/x:latest"}, "param.unknown"),
])
def test_hostile_input_is_refused_with_a_closed_reason(kind, params, code):
    with pytest.raises(hc.Refused) as e:
        hc.make_proposal(kind, params, NETS, ROOTS)
    assert e.value.code == code
    assert "rm -rf" not in str(e.value) and "sk1234" not in str(e.value)


# ── preview, state, idempotence, bytes (T32, T33) ───────────────────────────

def test_preview_is_the_exact_added_lines_and_the_id_is_of_the_change():
    p = mk("add_bind_mount", service="eri-brain-ingest", source="/srv/data/notes", name="vault")
    assert p["preview"]["file"] == "docker-compose.override.yml" and p["preview"]["risk"] == "read-only"
    assert p["preview"]["added"] == ["  eri-brain-ingest:", "    volumes:", '      - "/srv/data/notes:/data/folders/vault:ro"']
    assert p["id"] == mk("add_bind_mount", service="eri-brain-ingest", source="/srv/data/notes", name="vault")["id"]
    assert p["id"] != mk("add_bind_mount", service="eri-brain-ingest", source="/srv/data/notes", name="other")["id"]
    lan = mk("publish_port", service="eri-brain-dashboard", host_port=8088, container_port=80, lan=True)
    loc = mk("publish_port", service="eri-brain-dashboard", host_port=8088, container_port=80)
    assert 'ports:' in loc["preview"]["added"][1] and '"127.0.0.1:8088:80"' in loc["preview"]["added"][2]
    assert '"8088:80"' in lan["preview"]["added"][2] and "LAN" in lan["preview"]["risk"]


def _cs(*proposals):
    return hc.changeset(list(proposals))


def test_apply_is_idempotent_writes_only_the_override_and_equals_the_preview(tmp_path):
    base = tmp_path / "docker-compose.yml"
    base.write_text("services: {}\n")
    before = base.read_bytes()
    props = [mk("add_bind_mount", service="eri-brain-ingest", source="/srv/data/notes", name="vault"),
             mk("attach_network", service="eri-brain-api", network="eri-ai"),
             mk("set_env_nonsecret", service="eri-brain-api", key="TZ", value="Europe/Paris")]
    rep = hc.apply_changeset(_cs(*props), str(tmp_path), NETS, ROOTS)
    assert [r["status"] for r in rep] == ["applied"] * 3
    ov = (tmp_path / hc.OVERRIDE).read_text()
    for p in props:
        for ln in p["preview"]["added"]:
            assert ln in ov                                           # T33: what was approved is what was written
    assert base.read_bytes() == before and sorted(os.listdir(tmp_path)) == [hc.OVERRIDE, "docker-compose.yml"]
    again = hc.apply_changeset(_cs(*props), str(tmp_path), NETS, ROOTS)
    assert [r["status"] for r in again] == ["already_applied"] * 3 and (tmp_path / hc.OVERRIDE).read_text() == ov   # T32
    assert re.search(r"^networks:\n  eri-ai:\n    external: true", ov, re.M) and "TZ:" in ov


def test_a_hand_edited_or_foreign_override_is_left_alone(tmp_path):
    (tmp_path / hc.OVERRIDE).write_text("services:\n  eri-brain-api:\n    ports: ['1:1']\n")
    with pytest.raises(hc.Refused) as e:
        hc.apply_changeset(_cs(mk("attach_network", service="eri-brain-api", network="eri-ai")), str(tmp_path), NETS, ROOTS)
    assert e.value.code == "override.foreign"
    ov = hc.render(hc.apply_state(hc.empty_state(), "set_env_nonsecret", {"service": "eri-brain-api", "key": "TZ", "value": "UTC"})[0])
    (tmp_path / hc.OVERRIDE).write_text(ov + "# my own edit\n")
    with pytest.raises(hc.Refused) as e:
        hc.apply_changeset(_cs(mk("attach_network", service="eri-brain-api", network="eri-ai")), str(tmp_path), NETS, ROOTS)
    assert e.value.code == "override.edited" and (tmp_path / hc.OVERRIDE).read_text().endswith("# my own edit\n")


def test_rollback_restores_the_exact_prior_bytes(tmp_path):
    p = mk("set_env_nonsecret", service="eri-brain-api", key="TZ", value="UTC")
    hc.apply_changeset(_cs(p), str(tmp_path), NETS, ROOTS)
    first = (tmp_path / hc.OVERRIDE).read_text()
    hc.apply_changeset(_cs(mk("set_env_nonsecret", service="eri-brain-api", key="TZ", value="Europe/Paris")), str(tmp_path), NETS, ROOTS)
    assert (tmp_path / hc.OVERRIDE).read_text() != first
    hc.apply_changeset(_cs(p), str(tmp_path), NETS, ROOTS)                      # the card keeps the old value: applying it again restores
    assert (tmp_path / hc.OVERRIDE).read_text() == first                         # T34


def test_changeset_expiry_and_tampering(tmp_path):
    cs = _cs(mk("attach_network", service="eri-brain-api", network="eri-ai"))
    with pytest.raises(hc.Refused) as e:
        hc.apply_changeset(cs, str(tmp_path), NETS, ROOTS, now=cs["exp"] + 1)
    assert e.value.code == "changeset.expired" and not (tmp_path / hc.OVERRIDE).exists()
    cs["proposals"][0]["params"]["network"] = "host"                           # edited in transit: re-validated on the host
    rep = hc.apply_changeset(cs, str(tmp_path), NETS, ROOTS)
    assert rep[0]["status"] == "refused" and not (tmp_path / hc.OVERRIDE).exists()
    cs["proposals"] = [{"kind": "run", "params": {"cmd": "id"}}]
    assert hc.apply_changeset(cs, str(tmp_path), NETS, ROOTS)[0] == {"kind": "run", "status": "refused", "reason": "kind.unknown"}
    with pytest.raises(hc.Refused):
        hc.apply_changeset({"v": 2, "proposals": []}, str(tmp_path), NETS, ROOTS)


def test_profiles_commands_and_paths(tmp_path):
    (tmp_path / ".env").write_text("A=1\nCOMPOSE_PROFILES=search\n")
    ran = []
    root = tmp_path / "data"
    root.mkdir()
    props = [hc.make_proposal("enable_profile", {"profile": "calendar"}, NETS, [str(root)]),
             hc.make_proposal("enable_profile", {"profile": "search"}, NETS, [str(root)]),
             hc.make_proposal("create_path", {"path": str(root / "notes")}, NETS, [str(root)]),
             hc.make_proposal("recreate_service", {"service": "eri-brain-ingest"}, NETS, [str(root)]),
             hc.make_proposal("pull_image", {"service": "eri-brain-api"}, NETS, [str(root)])]
    rep = hc.apply_changeset(_cs(*props), str(tmp_path), NETS, [str(root)], run=lambda argv: ran.append(argv) or 0)
    assert [r["status"] for r in rep] == ["applied", "already_applied", "applied", "applied", "applied"]
    assert (tmp_path / ".env").read_text() == "A=1\nCOMPOSE_PROFILES=search,calendar\n" and (root / "notes").is_dir()
    assert ran == [["docker", "compose", "up", "-d", "eri-brain-ingest"], ["docker", "compose", "pull", "eri-brain-api"]]   # the only commands
    assert not (tmp_path / hc.OVERRIDE).exists()


def test_dry_run_changes_nothing(tmp_path):
    (tmp_path / ".env").write_text("COMPOSE_PROFILES=search\n")
    ran = []
    rep = hc.apply_changeset(_cs(mk("enable_profile", profile="calendar"), mk("attach_network", service="eri-brain-api", network="eri-ai"),
                                 mk("pull_image", service="eri-brain-api")), str(tmp_path), NETS, ROOTS, run=lambda a: ran.append(a) or 0, dry=True)
    assert [r["status"] for r in rep] == ["applied"] * 3 and not ran
    assert (tmp_path / ".env").read_text() == "COMPOSE_PROFILES=search\n" and not (tmp_path / hc.OVERRIDE).exists()


# ── the host command (T35: no hidden path) ──────────────────────────────────

def test_the_host_command_shows_the_diff_asks_and_applies_only_the_typed_changes(tmp_path):
    cs = _cs(mk("attach_network", service="eri-brain-api", network="eri-ai"))
    f = tmp_path / "cs.json"
    f.write_text(json.dumps(cs))
    (tmp_path / "eri-discovery.json").write_text(json.dumps({"root": "/srv/data", "networks": [{"name": "eri-ai"}]}))
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    r = subprocess.run([sys.executable, str(ROOT / "install" / "apply_changes.py"), str(f)], cwd=tmp_path, capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL)
    assert r.returncode == 2 and "No terminal" in r.stderr and not (tmp_path / hc.OVERRIDE).exists()      # no yes, no change
    assert "attach_network" in r.stdout and "+   eri-brain-api:" in r.stdout
    r = subprocess.run([sys.executable, str(ROOT / "install" / "apply_changes.py"), str(f), "--yes"], cwd=tmp_path, capture_output=True, text=True, env=env)
    assert r.returncode == 0 and (tmp_path / hc.OVERRIDE).exists() and "applied" in r.stdout
    f.write_text(json.dumps({"v": 1, "exp": 1, "proposals": []}))
    r = subprocess.run([sys.executable, str(ROOT / "install" / "apply_changes.py"), str(f), "--yes"], cwd=tmp_path, capture_output=True, text=True, env=env)
    assert r.returncode == 1 and "expired" in r.stderr
