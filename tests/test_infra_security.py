# SPDX-License-Identifier: MPL-2.0
"""Security and robustness of the shell scripts, Dockerfiles and the vdirsyncer
sidecar (review sec-infra, 2026-12-02).

Every test runs the real script against a fake `docker` / `curl` / `gh` on PATH,
in a temporary folder, with invented values. Nothing here touches a real
container, the network or the host.
"""
from __future__ import annotations

import gzip
import importlib.util
import os
import re
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
BACKUP = SCRIPTS / "backup-db.sh"
DRILL = SCRIPTS / "restore-drill.sh"
LAUNCH = SCRIPTS / "public-launch.sh"
IDLE = SCRIPTS / "deploy-when-idle.sh"
RUNJOB = ROOT / "brain-assist" / "scripts" / "run-job.sh"
LIB = ROOT / "install" / "lib.sh"


def mode(p: Path) -> int:
    return stat.S_IMODE(p.stat().st_mode)


# ── a sandbox with fake commands ──────────────────────────────────────────────

FAKE_DOCKER = r"""#!/bin/bash
# logs argv, one line per call; stdin is read when -i; behaviour by env
echo "$*" >> "$TEST_DOCKER_LOG"
[[ " $* " == *" -i "* ]] && cat >> "${TEST_STDIN_SINK:-/dev/null}"
case "$*" in
  *pg_dump*)   [ "${TEST_PGDUMP_FAIL:-0}" = 1 ] && { echo "PARTIAL" ; exit 1; }
               echo "-- PostgreSQL database dump"; exit 0 ;;
  *mariadb-dump*) [ "${TEST_MARIA_FAIL:-0}" = 1 ] && exit 1; echo "-- MariaDB dump"; exit 0 ;;
  *psql*" -d mem0_drill"*" -q"*) [ -n "${TEST_PSQL_ERR:-}" ] && echo "ERROR:  ${TEST_PSQL_ERR}" >&2; exit 0 ;;
esac
echo 10
exit 0
"""


@pytest.fixture
def box(tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (bindir / "docker").write_text(FAKE_DOCKER)
    (bindir / "mountpoint").write_text("#!/bin/bash\nexit 0\n")
    (bindir / "logger").write_text("#!/bin/bash\nexit 0\n")
    (tmp_path / "notify").write_text('#!/bin/bash\necho "$*" >> "$TEST_NOTIFY_LOG"\n')
    for f in list(bindir.iterdir()) + [tmp_path / "notify"]:
        f.chmod(0o755)
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("BACKUP_", "SB_", "PG_", "BRAIN_", "CRON_", "TEST_", "INTERNAL_", "PUBLIC_"))}
    env.update({"PATH": f"{bindir}:{os.environ['PATH']}", "TEST_DOCKER_LOG": str(tmp_path / "docker.log"),
                "TEST_NOTIFY_LOG": str(tmp_path / "notify.log"), "SB_HOST_ENV": str(tmp_path / "none.env"),
                "SB_NOTIFY_CMD": str(tmp_path / "notify"), "CRON_MONITOR": str(tmp_path / "none.sh"),
                "HOME": str(tmp_path / "home")})
    for n in ("docker.log", "notify.log"):
        (tmp_path / n).write_text("")
    return tmp_path, env


def run(script, env, *args, cwd=None, timeout=30):
    return subprocess.run(["bash", str(script), *args], env=env, capture_output=True, text=True,
                          timeout=timeout, cwd=cwd)


def calls(tmp):
    return (tmp / "docker.log").read_text().splitlines()


# ── backup-db.sh ──────────────────────────────────────────────────────────────

def test_backup_files_and_new_folder_are_private(box):
    tmp, env = box
    dest = tmp / "array" / "db"
    env["BACKUP_DIR"] = str(dest)
    env["BACKUP_PG_DUMP"] = "1"
    p = run(BACKUP, env)
    assert p.returncode == 0, p.stderr
    dumps = sorted(dest.glob("*.sql.gz"))
    assert len(dumps) == 2
    assert all(mode(f) == 0o600 for f in dumps), [oct(mode(f)) for f in dumps]
    assert mode(dest) == 0o700
    assert not list(dest.glob("*.tmp"))
    for f in dumps:                       # a complete gzip, not a placeholder
        assert gzip.open(f, "rt").read().strip()


def test_backup_does_not_chmod_an_existing_folder(box):
    tmp, env = box
    dest = tmp / "shared"
    dest.mkdir()
    dest.chmod(0o755)
    env["BACKUP_DIR"] = str(dest)
    assert run(BACKUP, env).returncode == 0
    assert mode(dest) == 0o755            # somebody else's folder: left alone


def test_backup_leaves_raw_text_tables_out_of_the_postgres_dump(box):
    tmp, env = box
    env["BACKUP_DIR"] = str(tmp / "d")
    assert run(BACKUP, env).returncode == 0
    (line,) = [c for c in calls(tmp) if "pg_dump" in c]
    for flag in ("--exclude-table-data=capture_events", "--exclude-table-data=brain_phone_sms",
                 "--exclude-table-data=raw_*"):
        assert flag in line, line


def test_backup_exclusion_can_be_switched_off(box):
    tmp, env = box
    env.update({"BACKUP_DIR": str(tmp / "d"), "BACKUP_EXCLUDE_RAW": "0"})
    assert run(BACKUP, env).returncode == 0
    (line,) = [c for c in calls(tmp) if "pg_dump" in c]
    assert "exclude-table-data" not in line


def test_excluded_names_are_real_tables():
    """The two names in the dump flags must exist in the migrations (a typo would
    silently dump the raw text: pg_dump says nothing about a pattern that matches
    nothing)."""
    sql = "\n".join(p.read_text() for p in (ROOT / "packages/brain_core/db/migrations").glob("*.sql"))
    for table in ("capture_events", "brain_phone_sms"):
        assert re.search(rf"CREATE TABLE IF NOT EXISTS {table}\b", sql), table


def test_failed_dump_leaves_no_file_alerts_and_keeps_old_backups(box):
    tmp, env = box
    dest = tmp / "d"
    dest.mkdir()
    old = dest / "mem0-20200101-0000.sql.gz"
    old.write_text("x")
    ancient = time.time() - 400 * 86400
    os.utime(old, (ancient, ancient))
    env.update({"BACKUP_DIR": str(dest), "TEST_PGDUMP_FAIL": "1"})
    p = run(BACKUP, env)
    assert p.returncode == 1
    names = sorted(f.name for f in dest.iterdir())
    assert not any(n.startswith("mem0-2026") or n.endswith(".tmp") for n in names), names
    assert old.exists(), "retention must not run after a failed dump: it could delete the last good one"
    assert "backup FAILED" in (tmp / "notify.log").read_text()


def test_retention_touches_only_its_own_regular_files(box):
    tmp, env = box
    dest = tmp / "d"
    (dest / "sub").mkdir(parents=True)
    ancient = time.time() - 400 * 86400
    mine = dest / "mem0-old.sql.gz"
    nested = dest / "sub" / "mem0-nested.sql.gz"          # a subfolder is not ours
    other = dest / "notes-old.sql.gz"                      # another prefix is not ours
    outside = tmp / "outside.sql.gz"
    outside.write_text("precious")
    link = dest / "mem0-link.sql.gz"                       # a symlink is not ours either
    link.symlink_to(outside)
    for f in (mine, nested, other):
        f.write_text("x")
    for f in (mine, nested, other, outside):
        os.utime(f, (ancient, ancient))
    env.update({"BACKUP_DIR": str(dest)})
    assert run(BACKUP, env).returncode == 0
    assert not mine.exists()
    assert nested.exists() and other.exists() and outside.exists() and link.is_symlink()


@pytest.mark.parametrize("days", ["7;x", "-1", "abc", "1.5"])
def test_backup_refuses_a_bad_retention_before_doing_anything(box, days):
    tmp, env = box
    env.update({"BACKUP_DIR": str(tmp / "d"), "BACKUP_KEEP_DAYS": days})
    p = run(BACKUP, env)
    assert p.returncode == 2 and "BACKUP_KEEP_DAYS" in p.stderr
    assert calls(tmp) == [] and not (tmp / "d").exists()


def test_monica_password_never_on_a_command_line(box):
    tmp, env = box
    env["BACKUP_DIR"] = str(tmp / "d")
    assert run(BACKUP, env).returncode == 0
    (line,) = [c for c in calls(tmp) if "mariadb-dump" in c]
    assert "-p\"" not in line and "-p$" not in line and "MYSQL_PWD" in line


# ── restore-drill.sh ──────────────────────────────────────────────────────────

def _dump(dirpath: Path, name: str, text: str) -> Path:
    dirpath.mkdir(exist_ok=True)
    f = dirpath / name
    with gzip.open(f, "wt") as fh:
        fh.write(text)
    return f


def _drill_env(tmp, env, bk):
    env.update({"BACKUP_DIR": str(bk), "PG_CONTAINER": "fake-pg", "TEST_STDIN_SINK": str(tmp / "stdin.sql")})
    _dump(bk, "monica-20261201-0100.sql.gz", "SELECT 1;\n")


@pytest.mark.parametrize("bad", [
    "\\connect mem0\nCOPY mem0_memories FROM stdin;\n",
    "CREATE DATABASE mem0;\n",
    "DROP DATABASE IF EXISTS mem0;\n",
    "\\c mem0\n",
])
def test_drill_refuses_a_dump_that_could_reach_the_live_database(box, bad):
    """A pg_dumpall dump carries \\connect: fed to `psql -d mem0_drill` it switches to the
    LIVE database and loads the rows again (reproduced on a real Postgres: 2 rows became 4)."""
    tmp, env = box
    bk = tmp / "bk"
    _drill_env(tmp, env, bk)
    _dump(bk, "mem0_20261202_0300.sql.gz", "-- PostgreSQL database cluster dump\n" + bad)
    p = run(DRILL, env)
    assert p.returncode == 1 and "refusing" in p.stdout, p.stdout + p.stderr
    assert not (tmp / "stdin.sql").exists() or (tmp / "stdin.sql").read_text() == ""
    assert not any("psql" in c and "-i" in c.split() and "mem0_drill" in c for c in calls(tmp))


def test_drill_accepts_a_single_database_dump_and_only_writes_the_scratch_db(box):
    tmp, env = box
    bk = tmp / "bk"
    _drill_env(tmp, env, bk)
    _dump(bk, "mem0-20261202-0300.sql.gz", "CREATE TABLE t (a int);\nCOPY t FROM stdin;\n1\n\\.\n")
    p = run(DRILL, env)
    assert p.returncode == 0, p.stdout + p.stderr
    # every psql/createdb that writes names the scratch database, never the live one
    writers = [c for c in calls(tmp) if re.search(r"\b(createdb|dropdb)\b|psql .*-i|psql -U mem0 -d mem0_drill -q", c)]
    assert writers and all("mem0_drill" in c for c in writers), writers
    assert "CREATE TABLE t" in (tmp / "stdin.sql").read_text()


def test_drill_fails_when_the_restore_prints_errors(box):
    tmp, env = box
    bk = tmp / "bk"
    _drill_env(tmp, env, bk)
    _dump(bk, "mem0-20261202-0300.sql.gz", "SELECT 1;\n")
    env["TEST_PSQL_ERR"] = 'relation "x" already exists'
    p = run(DRILL, env)
    assert p.returncode == 1 and "error(s)" in p.stdout and "already exists" in p.stdout
    env["RESTORE_DRILL_TOLERATE_ERRORS"] = "1"
    assert run(DRILL, env).returncode == 0


def test_drill_counts_the_renamed_rag_table(box):
    tmp, env = box
    bk = tmp / "bk"
    _drill_env(tmp, env, bk)
    _dump(bk, "mem0-20261202-0300.sql.gz", "SELECT 1;\n")
    out = run(DRILL, env).stdout
    assert "mem0_memories live=" in out and "eri_rag live=" in out


def test_drill_ignores_a_half_written_dump(box):
    tmp, env = box
    bk = tmp / "bk"
    _drill_env(tmp, env, bk)
    good = _dump(bk, "mem0-20261201-0300.sql.gz", "SELECT 1;\n")
    half = bk / "mem0-20261202-0300.sql.gz.tmp"
    half.write_text("not a gzip")
    os.utime(good, (time.time() - 100, time.time() - 100))
    p = run(DRILL, env)
    assert str(good) in p.stdout and ".tmp" not in p.stdout


# ── run-job.sh ────────────────────────────────────────────────────────────────

FAKE_CURL = r"""#!/bin/bash
printf '%s\n' "$@" > "$TEST_CURL_ARGV"
if [[ " $* " == *" -K - "* ]]; then cat > "$TEST_CURL_STDIN"; fi
printf '{"ok":true}\n200'
"""


def _runjob_env(tmp, env, token="-".join(["synthetic", "token", "AbC123_xyz"])):
    (tmp / "bin" / "curl").write_text(FAKE_CURL)
    (tmp / "bin" / "curl").chmod(0o755)
    tok = tmp / "internal-token"
    tok.write_text(token + "\n")
    tok.chmod(0o600)
    env.update({"INTERNAL_TOKEN_FILE": str(tok), "TEST_CURL_ARGV": str(tmp / "argv"),
                "TEST_CURL_STDIN": str(tmp / "stdin")})
    return tok


def test_runjob_token_goes_through_stdin_not_the_command_line(box):
    tmp, env = box
    _runjob_env(tmp, env)
    p = run(RUNJOB, env, "compleanni")
    assert p.returncode == 0, p.stderr
    assert "synthetic-token" not in (tmp / "argv").read_text()
    assert (tmp / "stdin").read_text() == 'header = "Authorization: Bearer synthetic-token-AbC123_xyz"\n'
    assert "/v1/internal/jobs/compleanni" in (tmp / "argv").read_text()


@pytest.mark.parametrize("name", ["../x", "a/b", "job?x=1", "Job", "a b", ""])
def test_runjob_refuses_a_job_name_that_is_not_a_name(box, name):
    tmp, env = box
    _runjob_env(tmp, env)
    p = run(RUNJOB, env, name)
    assert p.returncode != 0 and not (tmp / "argv").exists()


def test_runjob_refuses_a_token_that_could_inject_curl_config(box):
    tmp, env = box
    _runjob_env(tmp, env, token='abc"\nurl = "http://evil.invalid/')
    p = run(RUNJOB, env, "compleanni")
    assert p.returncode == 2 and not (tmp / "argv").exists()


def test_runjob_warns_about_a_world_readable_token_file(box):
    tmp, env = box
    tok = _runjob_env(tmp, env)
    tok.chmod(0o644)
    assert "chmod 600" in run(RUNJOB, env, "compleanni").stderr


def test_runjob_default_body_is_an_empty_object(box):
    tmp, env = box
    _runjob_env(tmp, env)
    run(RUNJOB, env, "compleanni")
    argv = (tmp / "argv").read_text().splitlines()
    assert argv[argv.index("--data") + 1] == "{}"


# ── public-launch.sh ──────────────────────────────────────────────────────────

FAKE_GH = r"""#!/bin/bash
echo "gh $*" >> "$TEST_GH_LOG"
case "$*" in
  *"repo view"*) echo "${TEST_VISIBILITY:-PRIVATE}" ;;
esac
exit 0
"""


@pytest.fixture
def launch(box):
    tmp, env = box
    (tmp / "bin" / "gh").write_text(FAKE_GH)
    (tmp / "bin" / "gh").chmod(0o755)
    env["TEST_GH_LOG"] = str(tmp / "gh.log")
    (tmp / "gh.log").write_text("")
    return tmp, env


def test_launch_defaults_to_a_dry_run_that_runs_nothing(launch):
    tmp, env = launch
    p = run(LAUNCH, env, "--repo", "someone/throwaway", cwd=tmp)
    assert p.returncode == 0 and "DRY RUN" in p.stdout
    assert (tmp / "gh.log").read_text() == ""
    assert "gh api" not in p.stderr


def test_launch_apply_refuses_a_repository_that_is_not_public(launch):
    tmp, env = launch
    p = run(LAUNCH, env, "--apply", "--repo", "someone/throwaway", cwd=tmp)
    assert p.returncode == 2 and "not PUBLIC" in p.stderr
    log = (tmp / "gh.log").read_text().splitlines()
    assert len(log) == 1 and "repo view" in log[0]          # it looked, it changed nothing


def test_launch_never_changes_visibility():
    text = LAUNCH.read_text()
    assert "visibility" in text and not re.search(r"(?i)--visibility|private\s*[:=]\s*false", text)
    assert "gh repo edit" not in text


@pytest.mark.parametrize("args", [["--only", "rulset"], ["--only", "repo", "--only", "oops"]])
def test_launch_rejects_a_misspelt_step(launch, args):
    tmp, env = launch
    p = run(LAUNCH, env, *args, cwd=tmp)
    assert p.returncode == 2 and "unknown step" in p.stderr


@pytest.mark.parametrize("repo", ["noslash", "a/b/c", "../x", "owner/na me", "owner/$(id)"])
def test_launch_rejects_a_malformed_repo(launch, repo):
    tmp, env = launch
    p = run(LAUNCH, env, "--repo", repo, cwd=tmp)
    assert p.returncode == 2 and "owner/name" in p.stderr


def test_launch_removes_every_runner_variable(launch):
    tmp, env = launch
    p = run(LAUNCH, env, "--only", "runners", "--repo", "someone/throwaway", cwd=tmp)
    assert p.returncode == 0
    for v in ("CI_RUNNER", "CI_RUNNER_TESTS", "ARM64_RUNNER"):
        assert f"actions/variables/{v}" in p.stdout and f"{v}.value" in p.stdout


def test_launch_saves_the_runner_label_outside_the_checkout(launch):
    tmp, env = launch
    work = tmp / "checkout"
    work.mkdir()
    env.update({"TEST_VISIBILITY": "PUBLIC", "XDG_STATE_HOME": str(tmp / "state")})
    (tmp / "bin" / "jq").write_text("#!/bin/bash\nexit 0\n")
    (tmp / "bin" / "jq").chmod(0o755)
    run(LAUNCH, env, "--apply", "--only", "runners", "--repo", "someone/throwaway", cwd=work)
    assert not (work / "public-launch-backup").exists() and list(work.iterdir()) == []
    saved = tmp / "state" / "eri" / "public-launch-backup"
    assert saved.is_dir() and mode(saved) == 0o700


# ── deploy-when-idle.sh ───────────────────────────────────────────────────────

@pytest.mark.parametrize("args", [["-t", "abc"], ["-i", "x"], ["-i", "0"], ["-t"], ["-t", "5;ls"]])
def test_idle_rejects_non_numbers_before_waiting(box, args):
    tmp, env = box
    p = run(IDLE, env, *args, "-n")
    assert p.returncode == 2 and calls(tmp) == []


# ── install/lib.sh, install.sh, upgrade.sh, harden.sh ─────────────────────────

def _sh(code: str, cwd: Path, env=None):
    return subprocess.run(["bash", "-c", code], cwd=cwd, capture_output=True, text=True, env=env or os.environ)


def test_set_kv_refuses_a_value_with_a_line_break(tmp_path):
    f = tmp_path / "e.env"
    f.write_text("A=1\n")
    code = f'die() {{ echo "DIE: $*" >&2; exit 9; }}; . "{LIB}"; set_kv "{f}" TOKEN "$(printf "x\\nCOMPOSE_FILE=evil.yml")"'
    p = _sh(code, tmp_path)
    assert p.returncode == 9 and "line break" in p.stderr
    assert f.read_text() == "A=1\n"


def test_set_kv_still_quotes_spaces_and_keeps_the_file_private(tmp_path):
    f = tmp_path / "e.env"
    f.write_text("A=1\n")
    f.chmod(0o644)
    code = f'die() {{ exit 9; }}; . "{LIB}"; set_kv "{f}" NAME "two words"; get_kv "{f}" NAME'
    p = _sh(code, tmp_path)
    assert p.stdout == "two words" and mode(f) == 0o600


def _installer_copy(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "install").mkdir(parents=True)
    (repo / "install.sh").write_text((ROOT / "install.sh").read_text())
    for f in (ROOT / "install").iterdir():
        if f.is_file():
            (repo / "install" / f.name).write_text(f.read_text())
    (repo / "docker-compose.yml").write_text("services: {}\n")
    return repo


FAKE_INSTALL_DOCKER = r"""#!/bin/bash
echo "$*" >> "$TEST_DOCKER_LOG"
case "$1 $2" in
  "info --format") echo 8589934592 ;;
  "compose version") echo 2.30.0 ;;
  "compose pull"|"compose build") exit 1 ;;
esac
exit 0
"""


@pytest.fixture
def installer(box):
    tmp, env = box
    (tmp / "bin" / "docker").write_text(FAKE_INSTALL_DOCKER)
    (tmp / "bin" / "curl").write_text("#!/bin/bash\nexit 0\n")
    (tmp / "bin" / "curl").chmod(0o755)
    env["PATH"] = f"{tmp / 'bin'}:/usr/bin:/bin"
    return tmp, env, _installer_copy(tmp)


def _install(repo, env, *args, **extra):
    env = {**env, **extra}
    return subprocess.run(["bash", "install.sh", *args], cwd=repo, env=env, capture_output=True, text=True,
                          stdin=subprocess.DEVNULL, timeout=60)


@pytest.mark.parametrize("val", ["abc", "10s", "-5", "1;ls"])
def test_install_wait_must_be_a_number_and_nothing_is_written(installer, val):
    tmp, env, repo = installer
    p = _install(repo, env, "--wait", val)
    assert p.returncode == 2 and "--wait" in p.stderr
    assert not (repo / ".env").exists()


def test_install_without_a_terminal_and_without_an_endpoint_stops_cleanly(installer):
    tmp, env, repo = installer
    p = _install(repo, env, "-y")
    assert p.returncode == 1 and "LLM_BASE_URL" in p.stderr
    assert mode(repo / ".env") == 0o600
    assert not (repo / "brain-assist.env").exists()          # half-written state: none
    secrets = dict(l.split("=", 1) for l in (repo / ".env").read_text().splitlines() if "=" in l)
    for k in ("POSTGRES_PASSWORD", "BRAIN_ADMIN_TOKEN", "BRAIN_REST_TOKEN"):
        assert len(secrets[k]) == 64


def test_install_failed_image_step_keeps_private_files_and_a_rerun_is_possible(installer):
    tmp, env, repo = installer
    p = _install(repo, env, "-y", LLM_BASE_URL="https://api.example.invalid/v1", LLM_MODEL="m")
    assert p.returncode == 1 and "STOP" in p.stderr
    assert mode(repo / ".env") == 0o600 and mode(repo / "brain-assist.env") == 0o600
    before = (repo / ".env").read_text()
    p2 = _install(repo, env, "-y", LLM_BASE_URL="https://api.example.invalid/v1", LLM_MODEL="m")
    assert p2.returncode == 1
    after = (repo / ".env").read_text()
    pw = lambda t: [l for l in t.splitlines() if l.startswith("POSTGRES_PASSWORD=")]  # noqa: E731
    assert pw(before) == pw(after)                            # idempotent: secrets are never regenerated


def test_install_lan_without_harden_is_refused(installer):
    tmp, env, repo = installer
    p = _install(repo, env, "--lan", "--no-harden")
    assert p.returncode == 2 and not (repo / ".env").exists()


def test_every_flag_the_docs_use_is_accepted_by_the_installer():
    text = (ROOT / "install.sh").read_text()
    accepted = set(re.findall(r"^\s+(?:-[a-z]\|)?(--[a-z-]+)", text, re.M))
    documented = set()
    for md in [ROOT / "README.md", *sorted((ROOT / "docs").glob("install/*.md")), *sorted((ROOT / "docs").glob("operate/*.md"))]:
        for line in md.read_text().splitlines():
            if "install.sh" in line and "eri-capture" not in md.name and "code-session-capture" not in md.name:
                documented |= set(re.findall(r"\s(--[a-z-]+)", line.split("install.sh", 1)[1]))
    assert documented - accepted - {"--help"} == set(), documented - accepted


@pytest.mark.parametrize("script,var", [("install/upgrade.sh", "pre-upgrade"), ("install/harden.sh", "pre-harden")])
def test_env_backups_are_recreated_private_not_overwritten_in_place(script, var):
    """`cp` onto an existing file keeps ITS mode: a .env.pre-* left 0644 stayed 0644."""
    text = (ROOT / script).read_text()
    assert re.search(rf'rm -f "\$ENV_FILE\.{var}"[^\n]*\n\s*cp "\$ENV_FILE" "\$ENV_FILE\.{var}"', text)


def test_cp_onto_an_existing_file_keeps_its_mode(tmp_path):
    """The behaviour the two rm -f lines above exist for."""
    src, dst = tmp_path / "src", tmp_path / "dst"
    src.write_text("S=1\n")
    dst.write_text("old")
    dst.chmod(0o644)
    p = _sh(f'umask 077; cp "{src}" "{dst}"', tmp_path)
    assert p.returncode == 0 and mode(dst) == 0o644


# ── vdirsyncer ────────────────────────────────────────────────────────────────

def _syncer():
    spec = importlib.util.spec_from_file_location("vdir_syncer_sec", ROOT / "vdirsyncer" / "syncer.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules["vdir_syncer_sec"] = m
    spec.loader.exec_module(m)
    return m


def test_vdirsyncer_child_does_not_inherit_the_service_credentials():
    m = _syncer()
    env = m.child_env({"PATH": "/bin", "BRAIN_REST_TOKEN": "t", "NC_DAV_APP_PASSWORD": "p", "MONICA_TOKEN": "m",
                       "SYNC_INTERVAL_S": "5"})
    assert env["PATH"] == "/bin" and env["SYNC_INTERVAL_S"] == "5"
    assert not {"BRAIN_REST_TOKEN", "NC_DAV_APP_PASSWORD", "MONICA_TOKEN"} & set(env)
    assert env["VDIRSYNCER_CONFIG"] == m.CONFIG_PATH


PW = "-".join(["pw", "synthetic", "one"])        # built, not written: a literal here trips the secret scanner


def _pair():
    side = {"url": "https://dav.example.invalid/x", "username": "user-one", "password": PW}
    return [{"name": "p", "a": dict(side), "b": dict(side)}]


def test_vdirsyncer_config_is_rewritten_0600_even_if_it_existed_wider(tmp_path, monkeypatch):
    m = _syncer()
    cfg = tmp_path / "config"
    cfg.write_text("old")
    cfg.chmod(0o644)
    monkeypatch.setattr(m, "CONFIG_PATH", str(cfg))
    monkeypatch.setattr(m, "run_vdir", lambda *a, **k: True)
    m.cycle(_pair(), {})
    assert mode(cfg) == 0o600 and PW in cfg.read_text()


def test_vdirsyncer_config_is_never_written_through_a_symlink(tmp_path, monkeypatch):
    m = _syncer()
    target = tmp_path / "target"
    target.write_text("untouched")
    cfg = tmp_path / "config"
    cfg.symlink_to(target)
    monkeypatch.setattr(m, "CONFIG_PATH", str(cfg))
    monkeypatch.setattr(m, "run_vdir", lambda *a, **k: True)
    with pytest.raises(OSError):
        m.cycle(_pair(), {})
    assert target.read_text() == "untouched"


# ── static review of every shell script and Dockerfile ────────────────────────

def _tracked(pattern: str):
    out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True).stdout.splitlines()
    return [ROOT / f for f in out if re.search(pattern, f) and (ROOT / f).exists()]


def test_every_shell_script_parses():
    bad = []
    for f in _tracked(r"\.sh$"):
        if subprocess.run(["bash", "-n", str(f)], capture_output=True).returncode:
            bad.append(str(f.relative_to(ROOT)))
    assert bad == []


def test_every_executable_script_stops_on_error():
    """A script that goes on after a failed step (a dump, a copy, a token) is the
    quiet kind of broken. `set -e`/`-u`/`pipefail` (or an explicit reason) in the
    first 60 lines of each script that has a bash/sh shebang."""
    allow = {
        "scripts/deploy-when-idle.sh",   # `set -u` only: a failed probe is data, handled case by case
        "scripts/graphify/update-graphs.sh",  # `set -e` after the optional host file
        "vdirsyncer/entrypoint.sh",      # one line: `exec python3 /syncer.py`
    }
    missing = []
    for f in _tracked(r"\.sh$"):
        rel = str(f.relative_to(ROOT))
        head = f.read_text(errors="replace").splitlines()[:60]
        if not head or not head[0].startswith("#!") or rel in allow:
            continue
        if not any(re.match(r"\s*set\s+-[a-zA-Z]*[eu]", l) or "set -o" in l for l in head):
            missing.append(rel)
    assert missing == []


def test_dockerfiles_pin_bases_by_digest_and_never_use_latest():
    bad = []
    for f in _tracked(r"(^|/)Dockerfile[^/]*$"):
        for n, line in enumerate(f.read_text().splitlines(), 1):
            m = re.match(r"FROM\s+(?:--platform=\S+\s+)?(\S+)", line)
            if m and m.group(1) != "scratch" and "@sha256:" not in m.group(1) and not re.search(r"\$\{?\w+", m.group(1)):
                # a later stage may name an earlier one (`FROM node AS x` ... `FROM x`)
                if not any(re.search(rf"\bAS\s+{re.escape(m.group(1))}\b", l) for l in f.read_text().splitlines()):
                    bad.append(f"{f.relative_to(ROOT)}:{n} {m.group(1)}")
            if m and m.group(1).endswith(":latest"):
                bad.append(f"{f.relative_to(ROOT)}:{n} latest")
    assert bad == []


def test_apt_installs_never_pull_recommends():
    bad = []
    for f in _tracked(r"(^|/)Dockerfile[^/]*$"):
        text = f.read_text().replace("\\\n", " ")
        for line in text.splitlines():
            if re.search(r"apt(-get)? install", line) and "--no-install-recommends" not in line:
                bad.append(f"{f.relative_to(ROOT)}: {line.strip()[:90]}")
    assert bad == []


def test_no_dockerfile_pipes_a_download_into_a_shell_or_adds_an_unchecked_url():
    bad = []
    for f in _tracked(r"(^|/)Dockerfile[^/]*$"):
        text = f.read_text()
        flat = text.replace("\\\n", " ")
        if re.search(r"(curl|wget)[^\n|]*\|\s*(sudo\s+)?(ba)?sh\b", flat):
            bad.append(f"{f.relative_to(ROOT)}: download piped into a shell")
        if re.search(r"^ADD\s+https?://", text, re.M) and "sha256sum -c" not in text:
            bad.append(f"{f.relative_to(ROOT)}: ADD <url> without a sha256 check")
    assert bad == []


def test_no_script_prints_secrets_with_set_x_or_passes_them_with_dash_e_literals():
    bad = []
    for f in _tracked(r"\.sh$"):
        text = f.read_text(errors="replace")
        if re.search(r"^\s*set\s+-[a-z]*x", text, re.M) or "bash -x" in text:
            bad.append(f"{f.relative_to(ROOT)}: set -x")
        if re.search(r"-e\s+\w*(KEY|TOKEN|PASSWORD|SECRET)\w*=(?!smoke)[^\s\"'$]", text):
            bad.append(f"{f.relative_to(ROOT)}: secret literal on a docker command line")
    assert bad == []
