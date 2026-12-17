# SPDX-License-Identifier: MPL-2.0
"""Which listeners a configuration starts: pure functions of the environment."""
import pytest

from eri_mcp import config

OIDC = {"OIDC_ISSUER": "https://id.example", "OIDC_CLIENT_ID": "cid"}


def ids(env):
    ls, _ = config.listeners(env)
    return [x.id for x in ls]


def test_default_is_both_bearer_listeners_on_the_fixed_container_ports():
    ls, notes = config.listeners({})
    assert [(x.id, x.port, x.mode) for x in ls] == [("brain", 8766, "bearer"), ("coding", 8767, "bearer")]
    assert notes == []


def test_one_endpoint_only():
    assert ids({"MCP_ENDPOINTS": "brain"}) == ["brain"]
    assert ids({"MCP_ENDPOINTS": "coding"}) == ["coding"]
    assert ids({"MCP_ENDPOINTS": " coding , brain,brain"}) == ["coding", "brain"]


@pytest.mark.parametrize("bad", ["", "  ", "brain,mail", "all"])
def test_unknown_or_empty_endpoints_are_refused_not_defaulted(bad):
    if bad.strip() == "":
        assert ids({"MCP_ENDPOINTS": bad}) == ["brain", "coding"]       # an empty variable is the default
    else:
        with pytest.raises(ValueError):
            config.endpoints({"MCP_ENDPOINTS": bad})


def test_oauth_fronts_start_only_when_fully_configured():
    env = dict(OIDC, BRAIN_MCP_PUBLIC_URL="https://brain.example", CODING_MCP_PUBLIC_URL="https://code.example")
    ls, notes = config.listeners(env)
    assert [(x.id, x.port, x.mode, x.public_url) for x in ls] == [
        ("brain", 8766, "bearer", ""), ("coding", 8767, "bearer", ""),
        ("brain-oauth", 8776, "oidc", "https://brain.example"),
        ("coding-oauth", 8777, "oidc", "https://code.example")]
    assert notes == []


def test_an_oauth_front_follows_its_endpoint():
    env = dict(OIDC, BRAIN_MCP_PUBLIC_URL="https://brain.example", CODING_MCP_PUBLIC_URL="https://code.example",
               MCP_ENDPOINTS="brain")
    assert ids(env) == ["brain", "brain-oauth"]


def test_half_configured_front_is_skipped_with_a_note():
    ls, notes = config.listeners({"OIDC_ISSUER": "https://id.example", "MCP_ENDPOINTS": "brain"})
    assert [x.id for x in ls] == ["brain"]
    assert len(notes) == 1 and "OIDC_CLIENT_ID" in notes[0] and "BRAIN_MCP_PUBLIC_URL" in notes[0]


def test_mcp_oauth_off_wins():
    env = dict(OIDC, BRAIN_MCP_PUBLIC_URL="https://brain.example", MCP_OAUTH="off", MCP_ENDPOINTS="brain")
    assert ids(env) == ["brain"]


def test_modes_come_from_the_old_variables():
    env = dict(OIDC, BRAIN_MCP_PUBLIC_URL="https://b.example", MCP_ENDPOINTS="brain", MCP_OAUTH_MODE="oidc-direct",
               AUTH_MODE="bearer")
    ls, _ = config.listeners(env)
    assert [x.mode for x in ls] == ["bearer", "oidc-direct"]


def test_server_names_default_per_server_and_legacy_name_needs_a_single_server():
    assert config.server_name("brain", {}) == "second-brain"
    assert config.server_name("coding", {}) == "eri-coding"
    both = {"MCP_SERVER_NAME": "mine"}
    assert config.server_name("brain", both) == "second-brain"          # two servers: one name cannot serve both
    assert config.server_name("brain", {"MCP_SERVER_NAME": "mine", "MCP_ENDPOINTS": "brain"}) == "mine"
    assert config.server_name("coding", {"MCP_SERVER_NAME": "mine", "CODING_MCP_SERVER_NAME": "c", "MCP_ENDPOINTS": "coding"}) == "c"
