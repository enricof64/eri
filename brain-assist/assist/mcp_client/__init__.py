# SPDX-License-Identifier: AGPL-3.0-only
"""Connectable MCP servers (SPEC §19): their tools become orchestrator tools
named `mcp__<server>__<tool>` for ERI and for the agents that allow them.

- `protocol`  — streamable-HTTP client with legacy SSE fallback (no stdio)
- `netguard`  — SSRF guard (private ranges blocked unless allowlisted)
- `crypto`    — auth secrets encrypted at rest (`MCP_SECRET_KEY`)
- `store`     — SQLite store of servers and of their discovered tools
- `registry`  — sanitised tools for a turn, execution, phone approvals
- `routes`    — `/v1/mcp` API
"""
from .registry import is_mcp_selector, matches, refresh_stale, tools_for  # noqa: F401
from .routes import router  # noqa: F401
