# SPDX-License-Identifier: MPL-2.0
"""Installer findings of the 2026-12-18 clean-install test: `--dry-run` / `--check`, the restart-policy knob, the memory
limits, the compose override and the final screen. No Docker needed (the dry run only reports whether it is there)."""
import os
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
INSTALL = (ROOT / "install.sh").read_text()


def _run(*args, env=None):
    e = {"PATH": os.environ["PATH"], "HOME": os.environ.get("HOME", "/tmp")}
    e.update(env or {})
    return subprocess.run(["bash", str(ROOT / "install.sh"), *args], cwd=ROOT, capture_output=True, text=True, env=e, timeout=60)


def _snapshot():
    return sorted((p.name, p.stat().st_mtime_ns) for p in ROOT.iterdir() if p.is_file())


@pytest.mark.parametrize("flag", ["--dry-run", "--check"])
def test_dry_run_prints_the_plan_and_changes_nothing(flag):
    before = _snapshot()
    r = _run(flag, "-y", "--profile", "memory", "--topology", "core",
             env={"COMPOSE_PROJECT_NAME": "dryrun_probe", "SB_API_PORT": "19201", "SB_RESTART_POLICY": "no"})
    assert r.returncode == 0, r.stderr + r.stdout
    out = r.stdout
    assert "dry run" in out and "Profile        memory" in out and "Topology       core" in out
    assert "Project        dryrun_probe" in out
    assert "postgres eri-core" in out and "docker-compose.core.yml" in out and "docker-compose.memory.yml" in out
    assert "127.0.0.1:19201" in out and "Restart policy no" in out
    assert "generated secrets" in out and "POSTGRES_PASSWORD" in out
    assert _snapshot() == before                       # no .env, no brain-assist.env, nothing touched


def test_dry_run_of_the_default_install_says_split_and_seven_services():
    r = _run("--dry-run", "-y", env={"COMPOSE_PROJECT_NAME": "dryrun_probe"})
    assert r.returncode == 0, r.stderr
    assert "Profile        essential (the default)" in r.stdout and "Topology       split" in r.stdout
    assert "brain-assist" in r.stdout and "SB_ASSIST_MEM_LIMIT" not in r.stdout and "brain-assist 1g" in r.stdout


def test_dry_run_still_validates_the_arguments():
    assert _run("--dry-run", "--topology", "sideways").returncode == 2
    assert _run("--dry-run", "--profile", "nope").returncode == 2
    assert _run("--dry-run", "--bogus").returncode == 2
    r = _run("--dry-run", env={"SB_RESTART_POLICY": "sometimes"})
    assert r.returncode == 2 and "SB_RESTART_POLICY" in r.stderr


def test_help_lists_the_new_options():
    out = _run("--help").stdout
    assert "--dry-run" in out and "SB_RESTART_POLICY" in out


def _restart_lines(name):
    return re.findall(r"^\s+restart:\s*(.+?)\s*$", (ROOT / name).read_text(), re.M)


def test_restart_policy_and_memory_limits_are_knobs():
    for f in ("docker-compose.yml", "docker-compose.core.yml", "docker-compose.core-mcp.yml"):
        for v in _restart_lines(f):
            assert v in ('"no"', "${SB_RESTART_POLICY:-unless-stopped}"), (f, v)
    s = (ROOT / "docker-compose.yml").read_text()
    for svc, knob in (("postgres", "SB_POSTGRES_MEM_LIMIT:-1g"), ("brain-assist", "SB_ASSIST_MEM_LIMIT:-1g"),
                      ("eri-brain-ingest", "SB_INGEST_MEM_LIMIT:-2g")):
        block = re.search(rf"^  {svc}:\n(.*?)(?=^  \S)", s, re.M | re.S).group(1)
        assert "mem_limit: ${%s}" % knob in block, svc


def test_the_override_file_is_listed_last_in_compose_file(tmp_path):
    a = INSTALL.index("settle_override() {")
    block = INSTALL[a:INSTALL.index("\nsettle_override\n", a)]
    root = tmp_path
    (root / "docker-compose.override.yml").write_text("services: {}\n")
    env = root / ".env"
    env.write_text("COMPOSE_FILE=docker-compose.yml:docker-compose.core.yml\n")
    script = f'''
die(){{ echo "DIE: $*"; exit 1; }}
. install/lib.sh
ROOT="{root}"; ENV_FILE="{env}"
_drop_overlay() {{ echo ":$1:" | sed "s#:$2:#:#; s#^:##; s#:\\$##"; }}
{block}
settle_override; settle_override
echo "CF=$(get_kv "$ENV_FILE" COMPOSE_FILE)"
'''
    r = subprocess.run(["bash", "-c", script], cwd=ROOT, capture_output=True, text=True, env={"PATH": os.environ["PATH"]})
    assert "CF=docker-compose.yml:docker-compose.core.yml:docker-compose.override.yml" in r.stdout, r.stdout + r.stderr


def test_both_final_screens_print_the_mcp_steps_and_the_real_rest_port():
    assert "REST API       http://127.0.0.1:8050" not in INSTALL
    assert "http://127.0.0.1:$API_PORT" in INSTALL
    mem = INSTALL[INSTALL.index('if [ "$MEMORY" = 1 ]; then\n  _docs='):]
    assert mem.count("$MCP_BLOCK") == 2                # memory screen and essential screen use the same block
    block = re.search(r'MCP_BLOCK="(.*?)"\nif', INSTALL, re.S).group(1)
    assert "MCP tokens" in block and "claude mcp add" in block and "how_this_brain_works" in block
