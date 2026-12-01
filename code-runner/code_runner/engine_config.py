# SPDX-License-Identifier: AGPL-3.0-only
"""Engine-side configuration written into a session's agent dir (registries, MCP adapter, model routes, extra files)."""

from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

from .config import Settings


def registry_config(egress_url: str, token: str) -> Dict[str, str]:
    """pip/npm configuration of an Auto session with registry egress: both
    point at the egress proxy's read-only registry routes (SPEC §25.16), with
    the session token (valid only there, only for this session, until expiry).
    Written into the agent dir, never into the environment."""
    from urllib.parse import urlsplit
    base = egress_url[:-3] if egress_url.endswith("/v1") else egress_url
    host = urlsplit(base).netloc
    path = urlsplit(base).path.rstrip("/")
    pip = (f"[global]\nindex-url = {urlsplit(base).scheme}://eri:{token}@{host}{path}/registry/pypi/simple/\n"
           f"trusted-host = {host.split(':')[0]}\ndisable-pip-version-check = true\n")
    npm = (f"registry={base}/registry/npm/\n//{host}{path}/registry/npm/:_authToken={token}\n"
           "audit=false\nfund=false\nupdate-notifier=false\n")
    return {"pip.conf": pip, "npmrc": npm}


def _mcp_config(s: Settings, egress_url: str = "", token: str = "") -> Optional[Dict[str, Any]]:
    """The MCP servers of a full-access session (SPEC §83.3). The remote
    servers (eri-brain, eri-coding) are reached ONLY through the egress
    proxy, which adds their bearer itself: the sandbox holds just the
    session's short-lived egress token (the same one models.json carries),
    never the MCP credential. `codegraph` is a local stdio server of the
    sandbox image (same package the host runs): it indexes the workspace."""
    servers: Dict[str, Any] = {}
    base = egress_url[:-3] if egress_url.endswith("/v1") else egress_url
    if base and token:
        for name, url in (("eri-brain", s.mcp_brain_url), ("eri-coding", s.mcp_coding_url)):
            if url:
                servers[name] = {"url": f"{base}/mcp/{name}",
                                 "headers": {"Authorization": f"Bearer {token}"},
                                 "lifecycle": "lazy", "directTools": True}
    # local, version-pinned servers (locked in code-sandbox/tools and installed
    # at image build): a lazy MCP start must never `npx -y` an unpinned package
    # inside the session sandbox (SPEC §83)
    if s.mcp_agentmemory_url:
        servers["agentmemory"] = {"command": "node",
                                  "args": ["/opt/eri/tools/node_modules/@agentmemory/mcp/bin.mjs"],
                                  "env": {"AGENTMEMORY_URL": s.mcp_agentmemory_url},
                                  "lifecycle": "lazy", "directTools": True}
    servers["context7"] = {"command": "node",
                           "args": ["/opt/eri/tools/node_modules/@upstash/context7-mcp/dist/index.js"],
                           "lifecycle": "lazy"}
    servers["codegraph"] = {"command": "/usr/local/bin/codegraph", "args": ["serve", "--mcp"],
                            "lifecycle": "lazy", "directTools": True}
    return {"mcpServers": servers} if servers else None


_ENGINE_FILES = ("models.json", "settings.json", "mcp-adapter.json", "gitconfig")


SAMPLING_KEYS = ("temperature", "top_p", "top_k", "min_p", "presence_penalty", "repeat_penalty")


def model_routes(models: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """The egress routes of a session's models (SPEC §125): an entry with an
    `upstream` (a model + reasoning choice of brain-assist) is sent upstream
    as that model with its `chat_template_kwargs`."""
    out: Dict[str, Dict[str, Any]] = {}
    for m in models:
        up = str(m.get("upstream") or "")
        route: Dict[str, Any] = {}
        if up and up != m.get("id"):
            route["model"] = up
            if isinstance(m.get("chat_template_kwargs"), dict) and m["chat_template_kwargs"]:
                route["kw"] = dict(m["chat_template_kwargs"])
        if isinstance(m.get("sampling"), dict) and m["sampling"]:
            route["sampling"] = {k: v for k, v in m["sampling"].items() if k in SAMPLING_KEYS}
        if route:
            out[m["id"]] = route
    return out


def _extra_files(host_dir: str) -> Dict[str, str]:
    """Static context files (AGENTS.md, …) copied from the host dir into the
    session's agent dir (CODE_PI_EXTRA_DIR, SPEC §83). Flat, readable text
    files only; the engine's own config files can never be overwritten."""
    out: Dict[str, str] = {}
    if not host_dir or not os.path.isdir(host_dir):
        return out
    for name in sorted(os.listdir(host_dir)):
        p = os.path.join(host_dir, name)
        if name in _ENGINE_FILES or not os.path.isfile(p):
            continue
        try:
            with open(p, encoding="utf-8") as f:
                out[name] = f.read()
        except (OSError, UnicodeDecodeError):
            pass
    return out
