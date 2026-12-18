# SPDX-License-Identifier: MPL-2.0
"""The core topology (docker-compose.core.yml, eri-core/) must stay in step with the per-service topology it replaces.

The core service is written out by hand (an overlay cannot reuse another file's YAML anchors), so drift is the risk:
a variable added to eri-brain-api's `environment:` and forgotten here would work in the split topology and silently not in
the core one. These tests are the guard."""
import re
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "eri-core"))
from eri_core import roles  # noqa: E402


class _L(yaml.SafeLoader):
    pass


_L.add_multi_constructor("!", lambda l, s, n: l.construct_mapping(n) if isinstance(n, yaml.MappingNode) else (
    l.construct_sequence(n) if isinstance(n, yaml.SequenceNode) else l.construct_scalar(n)))


def load(name):
    return yaml.load((ROOT / name).read_text(encoding="utf-8"), Loader=_L)["services"]


BASE, CORE, CORE_MCP = load("docker-compose.yml"), load("docker-compose.core.yml"), load("docker-compose.core-mcp.yml")
FOUR = ("eri-brain-api", "eri-rag-api", "eri-mcp", "eri-brain-dashboard")
RENAMED = {"AUTH_MODE": "MCP_AUTH_MODE", "OIDC_ISSUER": "OIDC_ISSUER_URL"}   # the MCP's own names -> the .env names
# keys whose expression legitimately differs between the services (the API's stricter one wins in the core service)
EXPR_MAY_DIFFER = {"EMBED_BASE_URL", "EMBED_MODEL"}


def base_env(svc):
    return {RENAMED.get(k, k): str(v) for k, v in BASE[svc]["environment"].items()}


@pytest.mark.parametrize("svc", FOUR)
def test_every_variable_of_a_replaced_service_reaches_the_core_service(svc):
    core = {k: str(v) for k, v in CORE["eri-core"]["environment"].items()}
    for k, v in base_env(svc).items():
        assert k in core, f"{k} (set by {svc}) is missing from eri-core's environment"
        if k not in EXPR_MAY_DIFFER:
            assert core[k] == v, f"{k}: {svc} says {v!r}, eri-core says {core[k]!r}"


def test_the_four_services_are_hidden_not_removed():
    for svc in FOUR:
        assert CORE[svc]["profiles"] == ["split"], svc
    assert "profiles" not in CORE["eri-core"]


def test_everything_that_waited_for_one_of_the_four_waits_for_the_core_container():
    for svc in ("eri-brain-ingest", "brain-assist", "brain-auth"):
        assert list(CORE[svc]["depends_on"]) == ["eri-core"], svc
    # and nothing else in the base file depends on the four, or `config` would fail with a disabled dependency
    for name, s in BASE.items():
        if name in FOUR or name in CORE and name != "eri-core" and "depends_on" in CORE[name]:
            continue
        deps = s.get("depends_on") or {}
        assert not (set(deps) & set(FOUR)), f"{name} depends on a service the core overlay hides"


def test_ports_volumes_and_aliases_of_the_four_are_all_served_by_the_core_service():
    core = CORE["eri-core"]
    want_ports = {p for s in FOUR for p in BASE[s].get("ports", [])}
    assert want_ports == set(core["ports"])
    want_vols = {v for s in FOUR for v in BASE[s].get("volumes", [])} | {v for v in BASE["eri-brain-api"].get("volumes", [])}
    assert want_vols == set(core["volumes"])
    aliases = set(core["networks"]["default"]["aliases"])
    for s in FOUR:
        assert s in aliases, f"the name {s} no longer resolves"
        assert set(BASE[s].get("networks", {}).get("default", {}).get("aliases", [])) <= aliases
    assert "8770" not in " ".join(core["ports"]), "8770 is the identity port: it must never be published"


def test_core_mcp_overlay_moves_the_mcp_names_and_ports_and_leaves_no_secrets_behind():
    mcp, core = CORE_MCP["eri-core-mcp"], CORE_MCP["eri-core"]
    assert core["environment"]["ERI_ROLES"] == "api,rag,dashboard"
    assert not (set(core["networks"]["default"]["aliases"]) & set(mcp["networks"]["default"]["aliases"])), "an alias on both containers"
    assert {"eri-mcp", "eri-brain-mcp", "mem0-mcp"} <= set(mcp["networks"]["default"]["aliases"])  # compat:old-name
    assert set(mcp["ports"]) == set(BASE["eri-mcp"]["ports"])
    assert not (set(core["ports"]) & set(mcp["ports"]))
    assert "env_file" not in mcp, "the exposed container must not receive the whole .env"
    env = {str(k) for k in mcp["environment"]}
    for secret in ("POSTGRES_PASSWORD", "BRAIN_ADMIN_TOKEN", "GOOGLE_OAUTH_CLIENT_SECRET_FILE"):
        assert secret not in env
    assert set(mcp["volumes"]) == set(BASE["eri-mcp"]["volumes"])
    # what the MCP service takes from compose today it still takes
    assert {RENAMED.get(k, k) for k in BASE["eri-mcp"]["environment"]} <= env


def test_core_service_is_hardened_like_the_services_it_replaces():
    s = CORE["eri-core"]
    assert "no-new-privileges:true" in s["security_opt"]
    assert s["init"] is True and s["restart"] == "${SB_RESTART_POLICY:-unless-stopped}" and s.get("mem_limit")
    assert "privileged" not in s and "cap_add" not in s and "user" not in s


# ── the role table against the compose services it replaces ─────────────────────────────

def test_role_allowlists_cover_what_the_compose_services_pass():
    for svc, allowed in (("eri-rag-api", roles.RAG_ENV), ("eri-brain-dashboard", roles.DASHBOARD_ENV)):
        missing = [k for k in BASE[svc]["environment"] if k not in allowed]
        assert not missing, f"{svc}: {missing} would not reach the role"
    mcp_known = set(roles.MCP_ENV) | {new for _, new, _ in roles.MCP_RENAMED} | {old for old, _, _ in roles.MCP_RENAMED}
    missing = [k for k in BASE["eri-mcp"]["environment"] if k not in mcp_known]
    assert not missing, f"eri-mcp: {missing} would not reach the role"
    assert set(roles.MCP_DEFAULTS) <= set(BASE["eri-mcp"]["environment"]), "a default invented for a variable compose does not set"


def test_mcp_role_defaults_match_the_compose_defaults():
    for k, default in roles.MCP_DEFAULTS.items():
        expr = str(BASE["eri-mcp"]["environment"][k])
        assert expr.endswith(f":-{default}}}") or default == "", (k, expr, default)
    for old, new, default in roles.MCP_RENAMED:
        assert str(BASE["eri-mcp"]["environment"][new]) == "${%s:-%s}" % (old, default)


def test_role_ports_are_the_ports_the_services_listened_on():
    assert roles.ROLES["api"].ports == (8050,) and roles.ROLES["rag"].ports == (8771,)
    assert set(roles.ROLES["mcp"].ports) == {int(p.split(":")[-1]) for p in BASE["eri-mcp"]["ports"]} | {8766, 8767, 8776, 8777}
    assert 8770 in roles.ROLES["dashboard"].ports


# ── the Dockerfile ─────────────────────────────────────────────────────────────────────

def _copies(path, prefix):
    out = set()
    for ln in (ROOT / path).read_text(encoding="utf-8").splitlines():
        m = re.match(r"COPY\s+(eri-brain-dashboard/\S+)\s+(\S+)\s*$", ln)
        if m:
            out.add((m.group(1), m.group(2)))
    return out


def test_core_image_ships_exactly_the_dashboard_files_the_dashboard_image_ships():
    assert _copies("eri-core/Dockerfile", "") == _copies("eri-brain-dashboard/Dockerfile", "")


def test_core_image_gives_each_non_api_role_its_own_account_and_has_a_health_check():
    df = (ROOT / "eri-core/Dockerfile").read_text(encoding="utf-8")
    for r in roles.ROLES.values():
        if r.user:
            assert r.user in df, f"role {r.name}: the account {r.user} is not created by the Dockerfile"
    assert "HEALTHCHECK" in df and "eri_core" in df and "--check" in df
    assert re.search(r"^FROM .*@sha256:[0-9a-f]{64}", df, re.M)


def test_the_envsubst_whitelist_has_one_copy():
    assert "${DASHBOARD_LAN_HOSTS}" in (ROOT / "eri-brain-dashboard/start.sh").read_text(encoding="utf-8")
    for df in ("eri-brain-dashboard/Dockerfile", "eri-core/Dockerfile"):
        assert "envsubst '" not in (ROOT / df).read_text(encoding="utf-8"), f"{df} carries its own whitelist"
        assert "COPY eri-brain-dashboard/start.sh /etc/nginx/start.sh" in (ROOT / df).read_text(encoding="utf-8")
