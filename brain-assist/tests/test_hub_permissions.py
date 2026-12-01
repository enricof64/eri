# SPDX-License-Identifier: AGPL-3.0-only
"""Unit tests for hub permissions (SPEC §42.12)."""
import os
import pytest
from assist.hub import permissions as perm
from assist.errors import ApiError


# Test catalogue: mix of builtin, mcp, and device tools
CATALOGUE = [
    {"name": "ask_brain", "kind": "server", "group": "builtin"},
    {"name": "remember", "kind": "server", "group": "builtin"},
    {"name": "web_search", "kind": "server", "group": "builtin"},
    {"name": "mail_send", "kind": "server", "group": "builtin"},
    # MCP tools
    {"name": "oapi__chef__search", "kind": "mcp", "server_slug": "chef", "risk": "read",
     "needs_approval": False, "trusted": False},
    {"name": "oapi__chef__save", "kind": "mcp", "server_slug": "chef", "risk": "write",
     "needs_approval": True, "trusted": False},
    # Device tool (represented separately, not in catalogue typically)
]


def test_compute_agent_read_only():
    """Agent with only read-only tools should have writes=False."""
    tools = ["ask_brain", "web_search"]
    perms = perm.compute_agent(tools, None, CATALOGUE, [])

    assert perms["writes"] is False
    assert perms["all_tools"] is False
    assert len(perms["tools_write"]) == 0
    assert "ask_brain" in perms["tools_read"]
    assert "web_search" in perms["tools_read"]
    assert perms["memory_write"] is False
    assert "web" in perms["network"]


def test_compute_agent_write_builtin():
    """Agent with write builtin (remember) should have writes=True."""
    tools = ["ask_brain", "remember"]
    perms = perm.compute_agent(tools, None, CATALOGUE, [])

    assert perms["writes"] is True
    assert "remember" in perms["tools_write"]
    assert perms["memory_write"] is True


def test_compute_agent_unknown_builtin():
    """Unknown builtin is treated as write (fail-closed)."""
    tools = ["no_such_tool"]
    perms = perm.compute_agent(tools, None, CATALOGUE, [])

    assert perms["writes"] is True
    assert "no_such_tool" in perms["tools_write"]
    assert len(perms["entries"]) == 1
    assert perms["entries"][0]["available"] is False


def test_compute_agent_pattern_matching():
    """Pattern matching with fnmatchcase."""
    tools = ["oapi__chef__*"]
    perms = perm.compute_agent(tools, None, CATALOGUE, ["chef"])

    assert len(perms["entries"]) == 1
    entry = perms["entries"][0]
    assert entry["tool"] == "oapi__chef__*"
    assert entry["group"] == "server"
    assert entry["server"] == "chef"
    assert entry["available"] is True
    assert set(entry["matches"]) == {"oapi__chef__search", "oapi__chef__save"}


def test_compute_agent_server_not_present():
    """Server tool when server not present counts as write (fail-closed)."""
    tools = ["oapi__chef__search"]
    perms = perm.compute_agent(tools, None, CATALOGUE, [])  # chef not in have_servers

    entry = perms["entries"][0]
    assert entry["present"] is False
    assert entry["available"] is True  # Tool is known in catalogue
    assert entry["write"] is True  # Fail-closed: unknown server = write
    assert perms["writes"] is True


def test_compute_agent_server_present_read():
    """Server tool when present and read-only should not write."""
    tools = ["oapi__chef__search"]
    perms = perm.compute_agent(tools, None, CATALOGUE, ["chef"])

    entry = perms["entries"][0]
    assert entry["present"] is True
    assert entry["available"] is True
    assert entry["write"] is False
    assert entry["needs_approval"] is False


def test_compute_agent_server_present_write():
    """Server tool when has write risk should write."""
    tools = ["oapi__chef__save"]
    perms = perm.compute_agent(tools, None, CATALOGUE, ["chef"])

    entry = perms["entries"][0]
    assert entry["present"] is True
    assert entry["write"] is True
    assert entry["needs_approval"] is True


def test_compute_agent_device():
    """Device tools create device entries."""
    tools = ["device:set_timer", "device:call"]
    perms = perm.compute_agent(tools, None, CATALOGUE, [])

    assert len(perms["device"]) == 2
    assert perms["writes"] is True
    for entry in perms["entries"]:
        assert entry["group"] == "device"
        assert entry["write"] is True
        assert entry["available"] is True


def test_compute_agent_all_tools():
    """tools=None means all_tools and writes=True."""
    perms = perm.compute_agent(None, None, CATALOGUE, [])

    assert perms["all_tools"] is True
    assert perms["writes"] is True
    assert len(perms["entries"]) == 1
    assert perms["entries"][0]["tool"] == "*"
    assert perms["entries"][0]["group"] == "all"


def test_compute_agent_pattern_matches_max_20():
    """Matches list capped at 20."""
    large_catalogue = CATALOGUE + [
        {"name": f"tool_{i}", "kind": "server", "group": "builtin"} for i in range(30)
    ]
    tools = ["tool_*"]
    perms = perm.compute_agent(tools, None, large_catalogue, [])

    entry = perms["entries"][0]
    assert len(entry["matches"]) == 20


def test_compute_agent_entries_deduped():
    """Duplicate tool entries are deduplicated."""
    tools = ["ask_brain", "ask_brain", "remember"]
    perms = perm.compute_agent(tools, None, CATALOGUE, [])

    assert len(perms["entries"]) == 2


def test_compute_agent_tool_servers_merged():
    """Tool servers from entries and requires.tool_servers are merged."""
    tools = ["oapi__chef__search", "oapi__db__query"]
    requires = {
        "tool_servers": [
            {"slug": "chef", "template": "t", "protocol": "openapi", "note": "API", "self_hosted": True},
            {"slug": "slack", "template": "s", "protocol": "mcp", "note": "Chat"},
            {"template": "no-slug"}, "bad",
        ]
    }
    perms = perm.compute_agent(tools, requires, CATALOGUE, ["chef"])

    slugs = {ts["slug"] for ts in perms["tool_servers"]}
    assert "chef" in slugs
    assert "db" in slugs
    assert "slack" in slugs

    chef = next(ts for ts in perms["tool_servers"] if ts["slug"] == "chef")
    assert chef["declared"] is True
    assert chef["template"] == "t"
    assert chef["self_hosted"] is True


def test_compute_agent_connectors():
    """Connectors from requires are included."""
    requires = {"connectors": ["nc_cloud", "nextcloud_app"]}
    perms = perm.compute_agent(["ask_brain"], requires, CATALOGUE, [])

    assert perms["connectors"] == ["nc_cloud", "nextcloud_app"]


def test_compute_agent_connectors_makes_writes():
    """Non-empty connectors with non-empty tools makes writes=True."""
    requires = {"connectors": ["nc_cloud"]}
    perms = perm.compute_agent(["ask_brain"], requires, CATALOGUE, [])

    assert perms["writes"] is True


def test_compute_agent_network_web():
    """'web' in network when matched builtin in WEB_TOOLS."""
    tools = ["web_search", "ask_brain"]
    perms = perm.compute_agent(tools, None, CATALOGUE, [])

    assert "web" in perms["network"]


def test_compute_agent_network_tool_servers():
    """'tool_servers' in network when any server entry."""
    tools = ["oapi__chef__search"]
    perms = perm.compute_agent(tools, None, CATALOGUE, ["chef"])

    assert "tool_servers" in perms["network"]


def test_compute_agent_memory_write():
    """memory_write=True when any write entry is in MEMORY_WRITES."""
    tools = ["remember"]
    perms = perm.compute_agent(tools, None, CATALOGUE, [])

    assert perms["memory_write"] is True


def test_compute_agent_undeclared():
    """Undeclared: literal builtins used but not in requires.eri_tools."""
    tools = ["ask_brain", "remember", "web_search", "no_such"]
    requires = {"eri_tools": ["ask_brain"]}  # Only ask_brain declared
    perms = perm.compute_agent(tools, requires, CATALOGUE, [])

    # Should include remember, web_search, no_such (but not ask_brain or ALWAYS)
    assert "remember" in perms["undeclared"]
    assert "web_search" in perms["undeclared"]
    assert "no_such" in perms["undeclared"]
    assert "ask_brain" not in perms["undeclared"]


def test_compute_agent_undeclared_ignores_always():
    """Undeclared does not include tools in ALWAYS."""
    tools = ["ask_brain", "artifact"]
    requires = {"eri_tools": ["ask_brain"]}
    perms = perm.compute_agent(tools, requires, CATALOGUE, [])

    # artifact is in ALWAYS so should not be undeclared
    assert "artifact" not in perms["undeclared"]


def test_compute_agent_undeclared_empty_when_no_eri_tools():
    """Undeclared is empty when requires.eri_tools is not a list."""
    tools = ["ask_brain", "remember"]
    requires = {}  # No eri_tools
    perms = perm.compute_agent(tools, requires, CATALOGUE, [])

    assert perms["undeclared"] == []


def test_compute_agent_malformed_requires():
    """Malformed requires doesn't crash."""
    tools = ["ask_brain"]

    # Various malformed requires
    for requires in [
        "invalid",
        {"connectors": "not_a_list"},
        {"eri_tools": "not_a_list"},
        {"tool_servers": "not_a_dict"},
        None,
    ]:
        perms = perm.compute_agent(tools, requires, CATALOGUE, [])
        assert isinstance(perms, dict)
        assert "entries" in perms


def test_compute_skill():
    """compute_skill returns expected structure."""
    notes = ["This is a note", "Another note"]
    perms = perm.compute_skill(notes)

    assert perms["entries"] == []
    assert perms["tools_read"] == []
    assert perms["tools_write"] == []
    assert perms["device"] == []
    assert perms["tool_servers"] == []
    assert perms["connectors"] == []
    assert perms["network"] == []
    assert perms["memory_write"] is False
    assert perms["all_tools"] is False
    assert perms["writes"] is False
    assert perms["undeclared"] == []
    assert perms["notes"] == notes


def test_compute_skill_no_notes():
    """compute_skill with no notes."""
    perms = perm.compute_skill()

    assert perms["notes"] == []


def test_consented_tools_required():
    """consented_tools raises when consented is None."""
    perms = {"entries": [{"tool": "ask_brain"}]}

    with pytest.raises(ApiError) as exc_info:
        perm.consented_tools(perms, None)

    assert exc_info.value.code == "hub.consent_required"


def test_consented_tools_unknown():
    """consented_tools raises when unknown tool is ticked."""
    perms = {"entries": [{"tool": "ask_brain", "group": "read"}]}
    consented = ["unknown_tool"]

    with pytest.raises(ApiError) as exc_info:
        perm.consented_tools(perms, consented)

    assert exc_info.value.code == "hub.consent_unknown"


def test_consented_tools_normal():
    """consented_tools returns ticked tools in entry order."""
    perms = {
        "entries": [
            {"tool": "ask_brain", "group": "read"},
            {"tool": "remember", "group": "write"},
            {"tool": "web_search", "group": "read"},
        ]
    }
    consented = ["remember", "ask_brain"]

    result = perm.consented_tools(perms, consented)

    assert result == ["ask_brain", "remember"]  # Entry order


def test_consented_tools_all_wildcard():
    """When 'all' entry exists and '*' is ticked, returns None."""
    perms = {
        "entries": [
            {"tool": "*", "group": "all"},
            {"tool": "ask_brain", "group": "read"},
        ]
    }
    consented = ["*"]

    result = perm.consented_tools(perms, consented)

    assert result is None


def test_consented_tools_all_not_wildcard():
    """When 'all' entry exists but '*' not ticked, returns empty list."""
    perms = {
        "entries": [
            {"tool": "*", "group": "all"},
            {"tool": "ask_brain", "group": "read"},
        ]
    }
    consented = ["ask_brain"]

    result = perm.consented_tools(perms, consented)

    assert result == []


def test_writes_of_all_tools():
    """writes_of with all_tools=True and tools=None returns True."""
    perms = {
        "entries": [],
        "tools_write": [],
        "device": [],
        "connectors": [],
        "all_tools": True,
    }

    assert perm.writes_of(perms, None) is True


def test_writes_of_subset_read_only():
    """writes_of with read-only subset returns False."""
    perms = {
        "entries": [
            {"tool": "ask_brain", "write": False},
            {"tool": "web_search", "write": False},
        ],
        "tools_write": [],
        "device": [],
        "connectors": [],
        "all_tools": False,
    }

    assert perm.writes_of(perms, ["ask_brain", "web_search"]) is False


def test_writes_of_subset_with_write():
    """writes_of with at least one write entry returns True."""
    perms = {
        "entries": [
            {"tool": "ask_brain", "write": False},
            {"tool": "remember", "write": True},
        ],
        "tools_write": ["remember"],
        "device": [],
        "connectors": [],
        "all_tools": False,
    }

    assert perm.writes_of(perms, ["ask_brain", "remember"]) is True


def test_writes_of_connectors_not_checked():
    """writes_of does not check connectors (they are via tool-server tools)."""
    perms = {
        "entries": [],
        "tools_write": [],
        "device": [],
        "connectors": ["nc_cloud"],
        "all_tools": False,
    }

    # Connectors alone don't make writes=True in writes_of
    assert perm.writes_of(perms, ["ask_brain"]) is False
    assert perm.writes_of(perms, None) is False
    assert perm.writes_of(perms, []) is False


def test_verified_bundled():
    """verified('bundled') returns True."""
    assert perm.verified("bundled") is True


def test_verified_other():
    """verified with non-bundled hub returns False."""
    assert perm.verified("default") is False
    assert perm.verified("x1234567890") is False


def test_unverified_writes_allowed_true(monkeypatch):
    """unverified_writes_allowed returns True when env is set."""
    for val in ["1", "true", "yes", "on"]:
        monkeypatch.setenv("HUB_ALLOW_UNVERIFIED_WRITES", val)
        assert perm.unverified_writes_allowed() is True


def test_unverified_writes_allowed_false(monkeypatch):
    """unverified_writes_allowed returns False by default."""
    monkeypatch.delenv("HUB_ALLOW_UNVERIFIED_WRITES", raising=False)
    assert perm.unverified_writes_allowed() is False


def test_unverified_writes_allowed_case_insensitive(monkeypatch):
    """unverified_writes_allowed is case-insensitive."""
    monkeypatch.setenv("HUB_ALLOW_UNVERIFIED_WRITES", "TRUE")
    assert perm.unverified_writes_allowed() is True


def test_gate_verified_passes():
    """gate allows verified hub without confirmation."""
    perms = {"entries": [], "writes": True}

    # Should not raise
    perm.gate("bundled", perms, ["ask_brain"], confirmed_unverified=False)


def test_gate_unverified_confirmed_passes():
    """gate allows unverified hub with confirmation."""
    perms = {"entries": [], "writes": False}

    # Should not raise
    perm.gate("x1234567890", perms, ["ask_brain"], confirmed_unverified=True)


def test_gate_unverified_not_confirmed():
    """gate denies unverified hub without confirmation."""
    perms = {"entries": [], "writes": False}

    with pytest.raises(ApiError) as exc_info:
        perm.gate("x1234567890", perms, ["ask_brain"], confirmed_unverified=False)

    assert exc_info.value.code == "hub.confirm_unverified"
    assert exc_info.value.status_code == 422


def test_gate_unverified_writes_disallowed(monkeypatch):
    """gate denies unverified hub with writes when env not set."""
    monkeypatch.delenv("HUB_ALLOW_UNVERIFIED_WRITES", raising=False)
    perms = {
        "entries": [{"tool": "remember", "write": True}],
        "tools_write": ["remember"],
        "device": [],
        "connectors": [],
        "all_tools": False,
    }

    with pytest.raises(ApiError) as exc_info:
        perm.gate("x1234567890", perms, ["remember"], confirmed_unverified=True)

    assert exc_info.value.code == "hub.unverified_writes"
    assert exc_info.value.status_code == 403


def test_gate_unverified_writes_allowed(monkeypatch):
    """gate allows unverified hub with writes when env set."""
    monkeypatch.setenv("HUB_ALLOW_UNVERIFIED_WRITES", "1")
    perms = {
        "entries": [{"tool": "remember", "write": True}],
        "tools_write": ["remember"],
        "device": [],
        "connectors": [],
        "all_tools": False,
    }

    # Should not raise
    perm.gate("x1234567890", perms, ["remember"], confirmed_unverified=True)


def test_gate_unverified_read_only_passes(monkeypatch):
    """gate allows unverified hub with read-only tools."""
    monkeypatch.delenv("HUB_ALLOW_UNVERIFIED_WRITES", raising=False)
    perms = {
        "entries": [{"tool": "ask_brain", "write": False}],
        "tools_write": [],
        "device": [],
        "connectors": [],
        "all_tools": False,
    }

    # Should not raise even with confirmed_unverified=True and env not set
    perm.gate("x1234567890", perms, ["ask_brain"], confirmed_unverified=True)


def test_builtin_read_constant():
    """BUILTIN_READ contains expected tools."""
    assert "ask_brain" in perm.BUILTIN_READ
    assert "web_search" in perm.BUILTIN_READ
    assert "remember" not in perm.BUILTIN_READ


def test_web_tools_constant():
    """WEB_TOOLS contains expected tools."""
    assert "web_search" in perm.WEB_TOOLS
    assert "read_url" in perm.WEB_TOOLS
    assert "deep_research" in perm.WEB_TOOLS


def test_memory_writes_constant():
    """MEMORY_WRITES contains expected tools."""
    assert "remember" in perm.MEMORY_WRITES
    assert "journal_note" in perm.MEMORY_WRITES


def test_writes_of_ignores_literal_builtins_that_will_be_dropped():
    """An unknown literal built-in is shown as a write (fail-closed) but the
    install drops it, so it does not make the allowlist a writing one; an
    unknown PATTERN may match later and still counts."""
    perms = perm.compute_agent(["ask_brain", "no_such_tool"], None, CATALOGUE, [])
    e = next(x for x in perms["entries"] if x["tool"] == "no_such_tool")
    assert e["write"] and not e["available"] and perms["writes"]
    assert perm.writes_of(perms, None) is False
    later = perm.compute_agent(["ask_brain", "mail_*"], None, CATALOGUE, [])
    assert perm.writes_of(later, None) is True
