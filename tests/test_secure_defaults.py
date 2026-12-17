# SPDX-License-Identifier: MPL-2.0
"""Secure defaults of the stack (SPEC §788): weak secrets refused by the installer, exposure
check, docs off, security headers, compose wiring. In-process, no network, no Docker."""
import importlib
import logging
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "shared"))
sys.path.insert(0, str(ROOT / "install"))


def _bash(script: str, **env) -> subprocess.CompletedProcess:
    pre = 'die(){ echo "DIE: $*"; exit 1; }; warn(){ echo "WARN: $*"; }; . install/lib.sh; '
    return subprocess.run(["bash", "-c", pre + script], cwd=ROOT, capture_output=True, text=True,
                          env={"PATH": "/usr/bin:/bin:/usr/local/bin", **env})


# ── weak secrets ──────────────────────────────────────────────────────────────
@pytest.mark.parametrize("value", [
    "changeme", "password", "short-one", "CHANGE_ME_PLEASE_12345", "your-token-goes-here-123",
    "aaaaaaaaaaaaaaaaaaaaaaaa", "my-secret-value-0123456789", "example-token-0123456789", "<generated-token-here>",
])
def test_weak_secrets_are_recognised(value):
    r = _bash('weak_secret "$V"', V=value)
    assert r.returncode == 0 and r.stdout.strip(), value


def test_generated_secrets_are_accepted():
    # what install.sh generates: openssl rand -hex 32 (64 hex characters)
    r = _bash('weak_secret "$(od -An -tx1 -N32 /dev/urandom | tr -d " \\n")"')
    assert r.returncode == 1 and r.stdout == ""


def _env(tmp_path, **kv):
    f = tmp_path / ".env"
    f.write_text("".join(f"{k}={v}\n" for k, v in kv.items()))
    return f


STRONG = "9f3a1c77b2e04d5a8c61e0b7d4a29f35c18e6b70a3d54f92e1c0b8a7d6f53e41"


def test_install_refuses_example_secrets(tmp_path):
    f = _env(tmp_path, POSTGRES_PASSWORD=STRONG, BRAIN_ADMIN_TOKEN="changeme", BRAIN_REST_TOKEN=STRONG)
    r = _bash(f'check_weak_secrets "{f}" 1')
    assert r.returncode == 1
    assert "BRAIN_ADMIN_TOKEN" in r.stderr and "refusing to start" in r.stdout
    assert "--harden" in r.stdout                      # the rotation steps are in the message
    assert STRONG not in r.stdout + r.stderr           # a secret value is never printed


def test_install_accepts_strong_secrets_and_empty_ones(tmp_path):
    f = _env(tmp_path, POSTGRES_PASSWORD=STRONG, BRAIN_ADMIN_TOKEN=STRONG, BRAIN_REST_TOKEN="")
    assert _bash(f'check_weak_secrets "{f}" 1').returncode == 0


def test_weak_postgres_password_of_an_existing_database_is_a_warning(tmp_path):
    f = _env(tmp_path, POSTGRES_PASSWORD="changeme")
    r = _bash(f'check_weak_secrets "{f}" 0')
    assert r.returncode == 0 and "ALTER ROLE" in r.stdout and "WARN" in r.stdout


def test_weak_secrets_can_be_allowed_on_a_throwaway_stack(tmp_path):
    f = _env(tmp_path, BRAIN_ADMIN_TOKEN="changeme")
    assert _bash(f'check_weak_secrets "{f}" 1', ERI_ALLOW_WEAK_SECRETS="1").returncode == 0


def test_lan_with_no_harden_is_refused():
    r = subprocess.run(["bash", "install.sh", "--lan", "--no-harden"], cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 2 and "do not go together" in r.stderr


# ── exposure check ────────────────────────────────────────────────────────────
def test_exposure_check_findings(tmp_path):
    import check_exposure as ce
    f = _env(tmp_path, SB_DASHBOARD_PORT="8769", REST_AUTH_MODE="log", ASSIST_LAN_IDENTITY="1",
             CORS_ORIGINS="*", COMPOSE_PROFILES="code-host", ERI_API_DOCS="1")
    msgs = [m for _, m in ce.check(ce.read_env(f))]
    text = "\n".join(msgs)
    for needle in ("SB_DASHBOARD_PORT=8769", "REST_AUTH_MODE=log", "ASSIST_LAN_IDENTITY", "CORS_ORIGINS", "code-host", "ERI_API_DOCS"):
        assert needle in text, needle
    assert ce.check(ce.read_env(f))[0][0] == "critical"


def test_exposure_check_is_quiet_on_a_hardened_default(tmp_path):
    import check_exposure as ce
    f = _env(tmp_path, REST_AUTH_MODE="enforce")
    assert ce.check(ce.read_env(f)) == []


def test_every_exposure_variable_has_the_compose_default(tmp_path):
    """The defaults the checker assumes are the compose defaults (a drift would hide a finding)."""
    import check_exposure as ce
    text = (ROOT / "docker-compose.yml").read_text() + (ROOT / "docker-compose.contacts.yml").read_text()
    for var, (default, _what, _sev) in ce.PORTS.items():
        # A renamed variable may carry the old one as a fallback: ${NEW:-${OLD:-default}} (SPEC 947.2.1).
        nested = re.search(r"\$\{%s:-\$\{\w+:-%s\}\}" % (re.escape(var), re.escape(default)), text)
        assert "${%s:-%s}" % (var, default) in text or nested, var


def test_exposure_check_exit_status(tmp_path):
    f = _env(tmp_path, SB_DASHBOARD_PORT="0.0.0.0:8769")
    cmd = [sys.executable, str(ROOT / "install/check_exposure.py"), "--env", str(f)]
    assert subprocess.run(cmd).returncode == 0
    assert subprocess.run(cmd + ["--strict"]).returncode == 1


# ── rest_auth: docs, headers, warning ─────────────────────────────────────────
@pytest.fixture(autouse=True)
def _restore_rest_auth():
    yield
    import rest_auth
    importlib.reload(rest_auth)        # monkeypatch has restored the environment by now


def _app(monkeypatch, mode="enforce", docs=None):
    monkeypatch.setenv("REST_AUTH_MODE", mode)
    if docs is None:
        monkeypatch.delenv("ERI_API_DOCS", raising=False)
    else:
        monkeypatch.setenv("ERI_API_DOCS", docs)
    import rest_auth
    importlib.reload(rest_auth)
    app = FastAPI(title="t", **rest_auth.docs_kwargs())

    @app.get("/health")
    def health():
        return {"ok": True}

    @app.get("/v1/x")
    def x():
        return {"x": 1}

    rest_auth.install(app, lambda: (_ for _ in ()).throw(RuntimeError("no db")))
    return app


def test_docs_are_not_served_even_to_a_caller_without_a_token(monkeypatch):
    c = TestClient(_app(monkeypatch))
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert c.get(path).status_code in (401, 404), path
    assert c.get("/v1/x").status_code == 401           # enforce still refuses


def test_docs_flag_reopens_them(monkeypatch):
    c = TestClient(_app(monkeypatch, docs="1"))
    assert c.get("/openapi.json").status_code == 200


def test_security_headers_on_every_http_response_the_401_included(monkeypatch):
    c = TestClient(_app(monkeypatch))
    for r in (c.get("/health"), c.get("/v1/x")):       # a 200 and a 401 alike
        assert r.headers["x-content-type-options"] == "nosniff"
        assert r.headers["referrer-policy"] == "no-referrer"


def test_log_mode_warns_at_startup(monkeypatch, caplog):
    caplog.set_level(logging.WARNING, logger="rest_auth")
    _app(monkeypatch, mode="log")
    assert any("REST_AUTH_MODE=log" in r.message for r in caplog.records)
    caplog.clear()
    _app(monkeypatch, mode="enforce")
    assert not caplog.records


# ── compose wiring ────────────────────────────────────────────────────────────
def _svc(name, file="docker-compose.yml"):
    return yaml.safe_load((ROOT / file).read_text())["services"][name]


def test_compose_passes_the_docs_switch_and_publish_specs():
    assert "ERI_API_DOCS" in _svc("eri-rag-api")["environment"]
    ba = _svc("brain-assist")["environment"]
    assert "ERI_API_DOCS" in ba and ba["ERI_PUBLISHED"].endswith(":-127.0.0.1:8790}")
    assert _svc("eri-brain-dashboard")["environment"]["ERI_PUBLISHED"].endswith(":-127.0.0.1:8769}")


def test_the_host_broker_and_the_docker_socket_are_opt_in():
    default = yaml.safe_load((ROOT / "docker-compose.yml").read_text())["services"]
    assert "code-hostd" not in default and "code-docker-proxy" not in default
    # nothing that starts by default may hold the socket; a profile-only service (the attachments profile's restricted
    # proxy, isolated mode, see docs/design/2026-12-06-mail-attachment-sandbox.md) is opt-in
    assert not any("docker.sock" in str(v.get("volumes", "")) for v in default.values() if not v.get("profiles"))
    assert [k for k, v in default.items() if "docker.sock" in str(v.get("volumes", ""))] in ([], ["attachment-docker-proxy"])
    assert default["attachment-docker-proxy"]["profiles"] == ["attachments"] and default["attachment-docker-proxy"]["network_mode"] == "none"
    code = yaml.safe_load((ROOT / "docker-compose.code.yml").read_text())["services"]
    assert code["code-hostd"]["profiles"] == ["code-host"]


# ── SPEC §788 ─────────────────────────────────────────────────────────────────
def _mode(monkeypatch, value):
    if value is None:
        monkeypatch.delenv("REST_AUTH_MODE", raising=False)
    else:
        monkeypatch.setenv("REST_AUTH_MODE", value)
    import rest_auth
    return importlib.reload(rest_auth).MODE


def test_rest_auth_defaults_to_enforce_and_an_explicit_value_wins(monkeypatch):
    assert _mode(monkeypatch, None) == "enforce"
    assert _mode(monkeypatch, "") == "enforce"
    assert _mode(monkeypatch, "log") == "log"
    assert _mode(monkeypatch, "OFF") == "off"
    assert _mode(monkeypatch, "enforce") == "enforce"


def test_unset_mode_refuses_a_request_without_a_token(monkeypatch):
    _mode(monkeypatch, None)
    c = TestClient(_app(monkeypatch, mode=""))
    assert c.get("/v1/x").status_code == 401


def test_compose_defaults_of_the_second_phase():
    text = (ROOT / "docker-compose.yml").read_text()
    assert text.count("REST_AUTH_MODE: ${REST_AUTH_MODE:-enforce}") == 2          # eri-brain-api, eri-rag-api
    svc = yaml.safe_load(text)["services"]
    ports = svc["brain-auth"]["ports"]
    assert len(ports) == 1 and ":-127.0.0.1:4180}" in ports[0], ports
    # the MCP OAuth fronts live in eri-mcp (one process, four listeners): loopback by default, on the historical host ports
    mcp_ports = svc["eri-mcp"]["ports"]
    for spec, target in (("8777", "8776"), ("8778", "8777")):
        assert any(("127.0.0.1:%s}" % spec) in p and p.endswith(":" + target) for p in mcp_ports), (spec, mcp_ports)
    env = svc["brain-auth"]["environment"]
    assert env["OAUTH2_PROXY_EMAIL_DOMAINS"] == "${OIDC_EMAIL_DOMAINS:-unset.invalid}"   # never `*` by default
    assert svc["eri-mcp"]["environment"]["OIDC_REQUIRE_VERIFIED_EMAIL"] == "${OIDC_REQUIRE_VERIFIED_EMAIL:-strict}"


def test_the_whole_compose_still_parses_without_the_oidc_variables():
    """No `${VAR:?}` for the auth profile: it would break every install that does not use it."""
    assert "${OIDC_EMAIL_DOMAINS:?" not in (ROOT / "docker-compose.yml").read_text()


def test_exposure_check_on_the_auth_profile(tmp_path):
    import check_exposure as ce
    f = _env(tmp_path, REST_AUTH_MODE="enforce", COMPOSE_PROFILES="auth", OIDC_EMAIL_DOMAINS="*",
             OIDC_REQUIRE_VERIFIED_EMAIL="0", SB_AUTH_PORT="4180")
    out = ce.check(ce.read_env(f))
    text = "\n".join(m for _, m in out)
    assert "OIDC_EMAIL_DOMAINS is `*`" in text and "OIDC_REQUIRE_VERIFIED_EMAIL=0" in text and "SB_AUTH_PORT=4180" in text
    ok = _env(tmp_path, REST_AUTH_MODE="enforce", COMPOSE_PROFILES="auth", OIDC_EMAIL_DOMAINS="example.org")
    assert ce.check(ce.read_env(ok)) == []


def test_verified_email_is_required_by_default(monkeypatch):
    import brain_auth
    monkeypatch.setattr(brain_auth, "_email_scopes", lambda e: ["alice"])
    monkeypatch.setattr(brain_auth, "_OIDC_DEFAULT_SCOPE", "")
    claims = {"sub": "s1", "email": "alice@example.org", "email_verified": False}
    monkeypatch.delenv("OIDC_REQUIRE_VERIFIED_EMAIL", raising=False)
    assert brain_auth.claims_scopes(claims) == []                       # new default: refused
    monkeypatch.setenv("OIDC_REQUIRE_VERIFIED_EMAIL", "0")
    assert brain_auth.claims_scopes(claims) == ["alice"]                # old behaviour on request
    monkeypatch.delenv("OIDC_REQUIRE_VERIFIED_EMAIL")
    assert brain_auth.claims_scopes({**claims, "email_verified": True}) == ["alice"]
    claims.pop("email_verified")      # audit 2026-12-04: a missing claim is unverified by default...
    assert brain_auth.claims_scopes(claims) == []
    monkeypatch.setenv("OIDC_REQUIRE_VERIFIED_EMAIL", "1")   # ...accepted only on request (legacy)
    assert brain_auth.claims_scopes(claims) == ["alice"]
