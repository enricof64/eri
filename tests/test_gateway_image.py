# SPDX-License-Identifier: MPL-2.0
"""code-gateway has its own minimal image (code-gateway/Dockerfile): only the modules the gateway imports.

The gateway is the one component the sandboxes can reach, so its image must stay tiny: the Python standard library and
a hand-written list of `code_runner` modules, no pip packages, no docker CLI, no git, and not `gateway_fetch` (the
page fetch the RUNNER calls). Same two checks as tests/test_hostd_image.py, without docker.
"""
from __future__ import annotations

import sys
from pathlib import Path

import importlib.util  # noqa: E402

# a PRIVATE copy of the hostd helpers (loaded under another name), pointed at this Dockerfile: the original stays untouched
_spec = importlib.util.spec_from_file_location("_gw_image_helpers", Path(__file__).resolve().parent / "test_hostd_image.py")
H = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(H)
H.DOCKERFILE = H.ROOT / "code-gateway" / "Dockerfile"


def test_every_module_the_gateway_imports_is_copied_and_nothing_else():
    need, _ = H.closure("gateway")
    mods, _ = H.copied()
    assert need - mods == set(), f"the gateway imports modules the image does not copy: {sorted(need - mods)}"
    assert mods - need - {"__init__"} == set(), f"copied but never imported by the gateway: {sorted(mods - need)}"
    assert "gateway_fetch" not in mods and "__init__" in mods


def test_the_gateway_needs_only_the_standard_library():
    _, absolute = H.closure("gateway")
    assert {m for m in absolute if m not in sys.stdlib_module_names} == set()


def test_the_image_runs_unprivileged_with_a_healthcheck():
    text = H.DOCKERFILE.read_text()
    assert "USER 65532" in text and "HEALTHCHECK" in text and "code_runner.gateway" in text


def test_the_catalog_lists_exactly_what_the_dockerfile_copies():
    import json
    cat = {i["name"]: i for i in json.loads((H.ROOT / ".github/images.json").read_text())}
    paths = set(cat["code-gateway"]["percorsi"])
    mods, _ = H.copied()
    assert {f"code-runner/code_runner/{m}.py" for m in mods} <= paths and "code-gateway/Dockerfile" in paths


def test_the_gateway_never_gets_the_egress_key():
    """Separate keys: the gateway is reachable from the sandboxes, the egress proxy holds the MCP bearer."""
    import yaml
    c = yaml.safe_load((H.ROOT / "docker-compose.code.yml").read_text())
    env = c["services"]["code-gateway"]["environment"]
    assert "CODE_EGRESS_KEY" not in env and "CODE_LLM_KEY" not in env and "CODE_MCP_TOKEN_FILE" not in env
    assert c["services"]["code-gateway"]["profiles"] == ["code-gateway"]
    assert c["networks"]["code-sandbox-gw"]["internal"] is True
    assert "code-sandbox-gw" in c["services"]["code-gateway"]["networks"]
    assert "default" not in c["services"]["code-gateway"]["networks"]      # no route to the stack's service names
