# SPDX-License-Identifier: MPL-2.0
"""backup-db.sh, restore-drill.sh and update-graphs.sh read what is specific to
an installation from the host file (SB_HOST_ENV). Run for real against a fake
`docker` on PATH; invented names and temporary folders only."""
from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
BACKUP = ROOT / "scripts" / "backup-db.sh"
DRILL = ROOT / "scripts" / "restore-drill.sh"
GRAPHS = ROOT / "scripts" / "graphify" / "update-graphs.sh"

FAKE_DOCKER = r"""#!/bin/bash
echo "$*" >> "$TEST_DOCKER_LOG"
case "$1" in
  inspect) [ "${@: -1}" = "$TEST_IMAGE_CONTAINER" ] && echo "$TEST_IMAGE" && exit 0
           [[ " $TEST_PRESENT " == *" ${@: -1} "* ]] && exit 0; exit 1 ;;
esac
[[ " $* " == *" -i "* ]] && cat > /dev/null
echo 10
exit 0
"""


@pytest.fixture
def box(tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (bindir / "docker").write_text(FAKE_DOCKER)
    (bindir / "mountpoint").write_text('#!/bin/bash\n[ "$TEST_MOUNTED" = "1" ]\n')
    (bindir / "logger").write_text("#!/bin/bash\nexit 0\n")
    for f in bindir.iterdir():
        f.chmod(0o755)
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("BACKUP_", "SB_", "PG_", "BRAIN_", "GRAPHIFY_", "CRON_", "SECOND_BRAIN"))}
    env.update({"PATH": f"{bindir}:{os.environ['PATH']}", "TEST_DOCKER_LOG": str(tmp_path / "docker.log"),
                "SB_HOST_ENV": str(tmp_path / "nope.env"), "SB_NOTIFY_CMD": "true", "TEST_MOUNTED": "1",
                "TEST_PRESENT": "monica-db"})
    (tmp_path / "docker.log").write_text("")
    return tmp_path, env


def _cfg(tmp, env, text):
    f = tmp / "host.env"
    f.write_text(text)
    env["SB_HOST_ENV"] = str(f)


def _run(script, env, timeout=20):
    return subprocess.run(["bash", str(script)], env=env, capture_output=True, text=True, timeout=timeout)


def _calls(tmp):
    return (tmp / "docker.log").read_text().splitlines()


# ── backup-db.sh ──────────────────────────────────────────────────────────────

def test_backup_defaults_dump_both_databases_into_the_brain_dir(box):
    tmp, env = box
    env["BRAIN_DIR"] = str(tmp / "brain")
    p = _run(BACKUP, env)
    assert p.returncode == 0, p.stderr
    out = sorted(f.name.split("-")[0] for f in (tmp / "brain/backups").iterdir())
    assert out == ["mem0", "monica"]
    assert any(c.startswith("exec second_brain-postgres-1 pg_dump") for c in _calls(tmp))


def test_backup_without_monica_skips_it_quietly(box):
    """No contacts overlay = no Monica container: no dump, no failure alert, exit 0 (it used to alert every night)."""
    tmp, env = box
    env["BRAIN_DIR"] = str(tmp / "brain")
    env["TEST_PRESENT"] = ""
    env["SB_NOTIFY_CMD"] = str(tmp / "alert.sh")
    (tmp / "alert.sh").write_text(f"#!/bin/bash\necho \"$*\" >> {tmp}/alerts\n")
    (tmp / "alert.sh").chmod(0o755)
    p = _run(BACKUP, env)
    assert p.returncode == 0, p.stderr
    assert sorted(f.name.split("-")[0] for f in (tmp / "brain/backups").iterdir()) == ["mem0"]
    assert not (tmp / "alerts").exists()
    assert not any("monica" in c and c.startswith("exec") for c in _calls(tmp))


def test_backup_monica_required_fails_when_missing_or_broken(box):
    tmp, env = box
    env["BRAIN_DIR"] = str(tmp / "brain")
    env["TEST_PRESENT"] = ""
    env["BACKUP_MONICA"] = "1"
    (tmp / "bin" / "docker").write_text('#!/bin/bash\nexit 1\n')
    assert _run(BACKUP, env).returncode == 1


def test_backup_follows_the_host_file(box):
    tmp, env = box
    dest = tmp / "array/db"
    _cfg(tmp, env, f"BACKUP_DIR={dest}\nBACKUP_KEEP_DAYS=7\nBACKUP_PG_DUMP=0\nPG_CONTAINER=fake-pg\n"
                   f"BACKUP_REQUIRE_MOUNT={tmp}\n")
    dest.mkdir(parents=True)
    old, fresh = dest / "monica-old.sql.gz", dest / "monica-fresh.sql.gz"
    pg_old = dest / "mem0-old.sql.gz"
    for f in (old, fresh, pg_old):
        f.write_text("x")
    ten_days = time.time() - 10 * 86400
    os.utime(old, (ten_days, ten_days))
    os.utime(pg_old, (ten_days, ten_days))
    p = _run(BACKUP, env)
    assert p.returncode == 0, p.stderr
    names = sorted(f.name for f in dest.iterdir())
    assert not old.exists() and fresh.exists()                      # retention is the configured 7 days
    assert pg_old.exists()                                           # mem0 files belong to the other job
    assert [n for n in names if n.startswith("mem0-2")] == []        # no postgres dump made here
    assert any(n.startswith("monica-2") for n in names)
    assert not any("pg_dump" in c for c in _calls(tmp))


def test_backup_uses_the_configured_postgres_container(box):
    tmp, env = box
    _cfg(tmp, env, f"BACKUP_DIR={tmp}/d\nPG_CONTAINER=fake-pg\n")
    assert _run(BACKUP, env).returncode == 0
    assert any(c.startswith("exec fake-pg pg_dump") for c in _calls(tmp))


def test_backup_aborts_when_the_required_mount_is_missing(box):
    tmp, env = box
    env["TEST_MOUNTED"] = "0"
    _cfg(tmp, env, f"BACKUP_DIR={tmp}/gone/db\nBACKUP_REQUIRE_MOUNT=/mnt/fake-disk\n")
    p = _run(BACKUP, env)
    assert p.returncode == 1 and "not mounted" in p.stderr
    assert not (tmp / "gone").exists() and _calls(tmp) == []


def test_environment_beats_the_host_file(box):
    tmp, env = box
    _cfg(tmp, env, f"BACKUP_DIR={tmp}/from-file\n")
    env["BACKUP_DIR"] = str(tmp / "from-env")
    assert _run(BACKUP, env).returncode == 0
    assert (tmp / "from-env").is_dir() and not (tmp / "from-file").exists()


# ── restore-drill.sh ──────────────────────────────────────────────────────────

def test_restore_drill_finds_underscore_dumps_in_the_configured_container(box):
    tmp, env = box
    dump = tmp / "bk"
    dump.mkdir()
    import gzip
    for name in ("mem0_20260904_0030.sql.gz", "monica-20260904-0100.sql.gz"):
        with gzip.open(dump / name, "wt") as fh:
            fh.write("SELECT 1;\n")
    _cfg(tmp, env, f"BACKUP_DIR={dump}\nPG_CONTAINER=fake-pg\n")
    p = _run(DRILL, env)
    assert p.returncode == 0, p.stdout + p.stderr
    assert "mem0_20260904_0030.sql.gz" in p.stdout and "PASS" in p.stdout
    pg = [c for c in _calls(tmp) if "fake-pg" in c]
    assert pg and not any("postgres-1" in c for c in _calls(tmp))


# ── update-graphs.sh ──────────────────────────────────────────────────────────

def _graphs_env(tmp, env, **extra):
    (tmp / "llm.env").write_text("GRAPHIFY_LLM_KEY=fake-key\n")
    base = tmp / "brain"
    (base / "repos").mkdir(parents=True)
    env.update({"BRAIN_DIR": str(base), "SECOND_BRAIN_ENV_FILE": str(tmp / "llm.env"),
                "GRAPHIFY_JOB_SECONDS": "5"})
    env.update(extra)
    return base


def _docker_run_line(tmp):
    return next(c for c in _calls(tmp) if c.startswith("run "))


def test_graph_image_comes_from_the_first_live_container_in_the_host_file(box):
    tmp, env = box
    _graphs_env(tmp, env, TEST_IMAGE="registry.example/coding:abc", TEST_IMAGE_CONTAINER="second-mcp")
    _cfg(tmp, env, "GRAPHIFY_IMAGE_CONTAINERS=first-mcp second-mcp\nGRAPHIFY_MODEL=fake-model\n")
    p = _run(GRAPHS, env)
    assert p.returncode == 0, p.stderr
    line = _docker_run_line(tmp)
    assert " registry.example/coding:abc bash -s" in line
    assert "OLLAMA_MODEL=fake-model" in line


def test_graph_default_model_is_the_neutral_alias(box):
    tmp, env = box
    _graphs_env(tmp, env, GRAPHIFY_IMAGE="img:x")
    assert _run(GRAPHS, env).returncode == 0
    assert "OLLAMA_MODEL=local-nothink" in _docker_run_line(tmp)
    assert not any(c.startswith("inspect") for c in _calls(tmp))       # an explicit image: no lookup


def test_graph_without_any_image_fails_loudly(box):
    tmp, env = box
    _graphs_env(tmp, env, TEST_IMAGE_CONTAINER="nobody")
    p = _run(GRAPHS, env)
    assert p.returncode != 0 and "No graphify image" in p.stderr
    assert not any(c.startswith("run ") for c in _calls(tmp))


def test_graph_io_remap_mounts_the_remapped_folder_at_the_original_path(box):
    tmp, env = box
    frm, to = tmp / "via-share", tmp / "on-disk"
    (to / "brain/repos").mkdir(parents=True)
    env.update({"GRAPHIFY_IMAGE": "img:x", "SECOND_BRAIN_ENV_FILE": str(tmp / "llm.env"),
                "BRAIN_DIR": str(frm / "brain")})
    (tmp / "llm.env").write_text("GRAPHIFY_LLM_KEY=fake-key\n")
    _cfg(tmp, env, f"SB_IO_REMAP_FROM={frm}/\nSB_IO_REMAP_TO={to}/\n")
    p = _run(GRAPHS, env)
    assert p.returncode == 0, p.stderr
    assert f"-v {to}/brain:{frm}/brain" in _docker_run_line(tmp)
    assert (to / "brain/graphify-state/update.lock").exists()        # the lock lives on the remapped side


def test_graph_without_remap_mounts_the_folder_on_itself(box):
    tmp, env = box
    base = _graphs_env(tmp, env, GRAPHIFY_IMAGE="img:x")
    assert _run(GRAPHS, env).returncode == 0
    assert f"-v {base}:{base}" in _docker_run_line(tmp)


def test_graph_endpoint_seen_from_the_container_can_differ_from_llm_base_url(box):
    tmp, env = box
    _graphs_env(tmp, env, GRAPHIFY_IMAGE="img:x")
    _cfg(tmp, env, "LLM_BASE_URL=http://localhost:4000/v1\nGRAPHIFY_LLM_BASE_URL=http://host.docker.internal:4000/v1\n")
    assert _run(GRAPHS, env).returncode == 0
    assert "OLLAMA_BASE_URL=http://host.docker.internal:4000/v1" in _docker_run_line(tmp)
