# SPDX-License-Identifier: MPL-2.0
"""A tool registry that is not bound to one FastMCP instance.

`eri-brain-mcp/server.py` and `eri-coding-mcp/server.py` used to build one module-level `FastMCP` and
decorate the tools with `@mcp.tool()`. That fixes the auth mode and the public URL of the process at
import time, so a bearer listener and an OAuth listener of the same server needed two containers.

Now a server module declares its tools with `@tool(group)` (the function is returned unchanged) and
`build_server(...)` creates a fresh FastMCP, registers the tools on it and attaches the auth of that
listener. One process can hold several of them (see `eri-mcp/eri_mcp`).

`group` names the optional module a tool needs (`tasks`, `crm`, `wiki`, `map`, `work`, `assist`: the names
of `brain_core.modules.KNOWN`). `register(..., enabled=...)` skips the tools whose group the install does
not have, so a memory-only install does not advertise tools that can only answer with an error.
`group=None` is always registered.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional, Tuple


class ToolRegistry:
    def __init__(self) -> None:
        self._items: List[Tuple[Callable[..., Any], Optional[str], Dict[str, Any]]] = []

    def tool(self, group: Optional[str] = None, **kwargs: Any) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        def deco(fn: Callable[..., Any]) -> Callable[..., Any]:
            self._items.append((fn, group, kwargs))
            return fn
        return deco

    def groups(self) -> Dict[str, List[str]]:
        """{group: [tool names]} for the tools that declared a group (documentation and tests)."""
        out: Dict[str, List[str]] = {}
        for fn, group, _ in self._items:
            if group:
                out.setdefault(group, []).append(fn.__name__)
        return out

    def register(self, mcp: Any, enabled: Optional[Callable[[str], bool]] = None) -> List[str]:
        """Register the tools on `mcp`; returns the names of the tools left out."""
        skipped: List[str] = []
        for fn, group, kwargs in self._items:
            if group and enabled is not None and not enabled(group):
                skipped.append(fn.__name__)
                continue
            mcp.tool(**kwargs)(fn)
        return skipped
