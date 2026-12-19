# SPDX-License-Identifier: MPL-2.0
"""First-run blockers found by the essential smoke test (2026-12-05): the LAN identity switch of the installer,
the retry/health logic, the database migrations of a new install, and the documented ports. No Docker needed;
the real-Postgres test runs only when ERI_TEST_PG_DSN points at an EMPTY throwaway database."""
import os
import re
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
INSTALL = (ROOT / "install.sh").read_text()


def _block(start: str, end: str) -> str:
    a = INSTALL.index(start)
    return INSTALL[a:INSTALL.index(end, a)]


LAN_BLOCK = _block("is_loopback_spec() {", 'if [ -n "$PROFILES" ]; then say "installing')


def _lan_identity(tmp_path, env_lines="", lan=0, profiles=""):
    f = tmp_path / ".env"
    f.write_text(env_lines)
    script = f'''
die(){{ echo "DIE: $*"; exit 1; }}; warn(){{ echo "WARN: $*"; }}; say(){{ echo "SAY: $*"; }}; ok(){{ echo "OK: $*"; }}
. install/lib.sh
ENV_FILE="{f}"; LAN={lan}; PROFILES="{profiles}"
has_profile() {{ case ",$PROFILES," in *",$1,"*) return 0 ;; *) return 1 ;; esac; }}
{LAN_BLOCK}
echo "VALUE=$(get_kv "$ENV_FILE" ASSIST_LAN_IDENTITY)"
'''
    r = subprocess.run(["bash", "-c", script], cwd=ROOT, capture_output=True, text=True, env={"PATH": "/usr/bin:/bin:/usr/local/bin"})
    assert r.returncode == 0, r.stderr + r.stdout
    return r.stdout


def test_loopback_only_install_turns_the_web_chat_on(tmp_path):
    out = _lan_identity(tmp_path)
    assert "VALUE=1" in out and "OK: web chat enabled" in out
    out = _lan_identity(tmp_path, "SB_DASHBOARD_PORT=127.0.0.1:18769\nSB_HOOKS_PUBLISH=127.0.0.1:18791\nSB_API_PORT=18050\n")
    assert "VALUE=1" in out


@pytest.mark.parametrize("env_lines,lan,profiles", [
    ("", 1, ""),                                        # --lan
    ("SB_DASHBOARD_PORT=8769\n", 0, ""),               # bare port = every interface
    ("SB_DASHBOARD_PORT=0.0.0.0:8769\n", 0, ""),
    ("SB_BRAIN_ASSIST_PORT=192.0.2.11:8790\n", 0, ""),
    ("SB_HOOKS_PUBLISH=192.0.2.11:8791\n", 0, ""),     # the webhook port counts too
    ("", 0, "search,auth"),                             # a real identity provider is in front: not the LAN identity
])
def test_exposed_install_never_enables_it(tmp_path, env_lines, lan, profiles):
    out = _lan_identity(tmp_path, env_lines, lan, profiles)
    assert "VALUE=\n" in out + "\n" and "web chat enabled" not in out, out


def test_a_value_already_in_env_is_never_changed(tmp_path):
    assert "VALUE=0" in _lan_identity(tmp_path, "ASSIST_LAN_IDENTITY=0\n")
    out = _lan_identity(tmp_path, "ASSIST_LAN_IDENTITY=1\nSB_DASHBOARD_PORT=8769\n")
    assert "VALUE=1" in out and "WARN:" in out and "anyone who reaches" in out      # kept, but loudly


def test_lan_loop_covers_the_webhook_port_with_its_own_default():
    assert "SB_HOOKS_PUBLISH:8791" in INSTALL
    # every key keeps its own default (the old loop gave all four 8769)
    for kd in ("SB_DASHBOARD_PORT:8769", "SB_BRAIN_ASSIST_PORT:8790", "SB_BRAIN_MCP_PORT:8767", "SB_CODING_MCP_PORT:8768"):
        assert kd in INSTALL


def test_retry_recreates_and_health_is_not_declared_before_the_llm_check():
    assert "up -d --force-recreate $SERVICES" in INSTALL
    assert 'ok "all services healthy"; break' not in INSTALL          # the old unconditional message
    a, b = INSTALL.index("$PROBE_SVC cannot reach the model endpoint"), INSTALL.index('ok "all services healthy; brain-assist reaches')
    assert a < b                                                       # the failure path comes first and dies
    assert "die \"the services run but they cannot reach the LLM" in INSTALL


def test_migrations_run_after_start_and_before_smoke_and_hardening():
    i_mig = INSTALL.index("migrate.py\" || die") if 'migrate.py" || die' in INSTALL else INSTALL.index("/app/packages/brain_core/db/migrate.py ||")
    assert INSTALL.index("brain-assist reaches the model endpoint") < i_mig < INSTALL.index("Smoke checks")
    assert i_mig < INSTALL.index("Hardening REST auth (log")
    # only a database with NOTHING recorded is migrated by the installer; an upgrade stays manual
    assert '"$(mig_n applied)" = 0' in INSTALL


def test_essential_template_and_docs_name_the_hooks_port_and_the_api_port_form():
    env = (ROOT / ".env.essential").read_text()
    for needle in ("SB_HOOKS_PUBLISH", "SB_API_PORT", "COMPOSE_PROJECT_NAME", "ASSIST_LAN_IDENTITY", "SECRET_CARD"):
        assert needle in env, needle
    qs = (ROOT / "docs/install/quickstart.md").read_text()
    assert "Ports and project name" in qs and "bare port" in qs and "SB_HOOKS_PUBLISH" in qs
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text())
    pub = " ".join(compose["services"]["brain-assist"]["ports"])
    assert "SB_HOOKS_PUBLISH" in pub and "SB_BRAIN_ASSIST_PORT" in pub


def test_the_setup_card_stays_off_by_default_and_documented():
    assert "SECRET_CARD" not in INSTALL                       # the installer never turns it on: it needs a real sign-in
    assert re.search(r"(?m)^# SECRET_CARD=", (ROOT / ".env.essential").read_text())


@pytest.mark.skipif(not os.getenv("ERI_TEST_PG_DSN"), reason="needs an EMPTY throwaway Postgres (pgvector) in ERI_TEST_PG_DSN")
def test_every_migration_applies_to_an_empty_database_and_creates_the_first_run_tables():
    import psycopg2
    from packages.brain_core.db import migrate  # type: ignore
    conn = psycopg2.connect(os.environ["ERI_TEST_PG_DSN"])
    try:
        migrate.ensure_schema_migrations(conn)
        migs = migrate.discover_migrations(ROOT / "packages/brain_core/db/migrations")
        plan = migrate.build_plan(migs, migrate.read_applied(conn))
        assert migrate.run_migrations(conn, migs, plan, log=lambda *_: None) == len(migs)
        with conn.cursor() as cur:
            for t in ("brain_scope_grants", "memory_proposals", "brain_spaces", "mem0_memories"):
                cur.execute("SELECT to_regclass(%s)", (f"public.{t}",))
                assert cur.fetchone()[0] is not None, t
        rep = migrate.pending_report(conn)
        assert rep["pending"] == 0 and rep["drifted"] == 0
    finally:
        conn.close()


def test_rag_api_holds_the_stack_service_token():
    """Smoke test 2026-12-06: install.sh generates a hex BRAIN_REST_TOKEN, eri-brain-api registers it as the row
    `internal-services`, but eri-rag-api only looks up `sbmcp_` tokens in the table and otherwise compares with its
    own BRAIN_REST_TOKEN. Without that env every internal call answered 403 "not authenticated" (ingest jobs,
    /rag/ through the dashboard) and the hardening probes rolled back to REST_AUTH_MODE=log."""
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text())
    env = compose["services"]["eri-rag-api"]["environment"]
    assert "BRAIN_REST_TOKEN" in env


def test_smoke_job_that_execs_split_services_pins_the_split_topology():
    """A new essential install is core (one `eri-core`, no `eri-mcp`): the from-scratch smoke job runs
    `docker compose exec eri-mcp` / eri-brain-api, so its first install must ask for the split topology
    (the core topology is covered by the `memory` job)."""
    wf = yaml.safe_load((ROOT / ".github/workflows/install-smoke.yml").read_text())
    steps = wf["jobs"]["install"]["steps"]
    first = next(s for s in steps if "install.sh -y --build" in s.get("run", ""))
    uses_split_services = "exec -T eri-mcp" in first["run"]
    assert uses_split_services  # guard: if the step stops exec-ing split services this test needs revisiting
    assert "--topology split" in first["run"]
