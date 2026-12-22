#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Conformance check of a Wealthfolio native MCP server against the verified catalogue (SPEC §878).

Read-only by construction: it sends `initialize`, `notifications/initialized` and `tools/list`, NEVER `tools/call`.
Standard library only. Prints no secret.

  WF_MCP_URL=http://wealthfolio:8088/mcp WF_MCP_TOKEN_FILE=/run/secrets/wf_mcp_read \\
  python3 integrations/portfolio-tracker/scripts/mcp_conformance.py [--expect read|advisor|any] [--json]

Checks (exit 1 on the first group, 0 when clean, 2 when the server cannot be reached):
- FAIL  a listed tool has a different `readOnlyHint` or `destructiveHint` than the catalogue: ERI's approval policy
        trusts those annotations, so a drift is a safety problem until someone reviews it;
- FAIL  `--expect read` (or `advisor`) and the token lists a tool that can write (kind `write`): the token is
        stronger than intended;
- WARN  a listed tool the catalogue does not know (a product update): review it, then add it to catalog.json;
- WARN  a tool's required arguments changed; the server version differs from the catalogue's;
- INFO  catalogue tools not listed (normal: the token's scopes hide them).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

CATALOG = Path(__file__).resolve().parent.parent / "mcp" / "catalog.json"
PROTOCOL = "2025-03-26"


def secret(name: str) -> str:
    path = os.environ.get(name + "_FILE", "").strip()
    if path:
        return Path(path).expanduser().read_text(encoding="utf-8").strip()
    return os.environ.get(name, "").strip()


class Client:
    """The smallest streamable-HTTP MCP client: JSON or SSE replies, one session."""

    def __init__(self, url: str, token: str, host: str = "") -> None:
        self.url, self.token, self.host = url, token, host
        self.sid: Optional[str] = None
        self.n = 0

    def rpc(self, method: str, params: Optional[Dict[str, Any]] = None, notify: bool = False) -> Any:
        self.n += 1
        body: Dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            body["params"] = params
        if not notify:
            body["id"] = self.n
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
                   "Authorization": "Bearer " + self.token}
        if self.host:
            headers["Host"] = self.host
        if self.sid:
            headers["Mcp-Session-Id"] = self.sid
        req = urllib.request.Request(self.url, json.dumps(body).encode(), headers)
        with urllib.request.urlopen(req, timeout=30) as r:
            self.sid = r.headers.get("Mcp-Session-Id", self.sid)
            text = r.read().decode("utf-8", "replace")
        if notify:
            return None
        for line in text.splitlines():
            if line.startswith("data:") and line[5:].strip():
                return json.loads(line[5:])
        return json.loads(text)

    def list_tools(self) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
        init = self.rpc("initialize", {"protocolVersion": PROTOCOL, "capabilities": {},
                                       "clientInfo": {"name": "eri-wealthfolio-conformance", "version": "1"}})
        self.rpc("notifications/initialized", notify=True)
        tools: List[Dict[str, Any]] = []
        cursor = None
        for _ in range(20):
            r = self.rpc("tools/list", {"cursor": cursor} if cursor else {})
            tools += r["result"]["tools"]
            cursor = r["result"].get("nextCursor")
            if not cursor:
                break
        return init["result"], tools


def check(catalog: Dict[str, Any], init: Dict[str, Any], tools: List[Dict[str, Any]],
          expect: str = "any") -> Dict[str, List[str]]:
    by = {t["tool"]: t for t in catalog["tools"]}
    out: Dict[str, List[str]] = {"fail": [], "warn": [], "info": []}
    listed = {t["name"] for t in tools}
    for t in tools:
        c = by.get(t["name"])
        ann = t.get("annotations") or {}
        if c is None:
            out["warn"].append(f"unknown tool {t['name']} (not in the catalogue): review it before allowing it")
            continue
        if (ann.get("readOnlyHint") is True) != c["readOnlyHint"]:
            out["fail"].append(f"{t['name']}: readOnlyHint is {ann.get('readOnlyHint')!r}, catalogue says "
                               f"{c['readOnlyHint']!r}")
        if bool(ann.get("destructiveHint")) != c["destructiveHint"]:
            out["fail"].append(f"{t['name']}: destructiveHint is {ann.get('destructiveHint')!r}, catalogue says "
                               f"{c['destructiveHint']!r}")
        req = sorted((t.get("inputSchema") or {}).get("required") or [])
        if req != sorted(c["required"]):
            out["warn"].append(f"{t['name']}: required arguments changed ({req} instead of {sorted(c['required'])})")
        if expect in ("read", "advisor") and c["kind"] == "write":
            out["fail"].append(f"{t['name']}: a write tool is listed but a {expect} token (no commits) was expected")
    ver = (init.get("serverInfo") or {}).get("version")
    if ver and ver != catalog.get("wealthfolio"):
        out["warn"].append(f"server version {ver}, catalogue verified on {catalog.get('wealthfolio')}")
    hidden = sorted(set(by) - listed)
    out["info"].append(f"{len(listed)} tools listed, {len(hidden)} catalogue tools hidden by the token's scopes")
    return out


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--expect", choices=("read", "advisor", "any"), default="any")
    ap.add_argument("--catalog", default=str(CATALOG))
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    url, token = os.environ.get("WF_MCP_URL", "").strip(), secret("WF_MCP_TOKEN")
    if not url or not token:
        print("WF_MCP_URL and WF_MCP_TOKEN (or WF_MCP_TOKEN_FILE) are required", file=sys.stderr)
        return 2
    try:
        init, tools = Client(url, token, os.environ.get("WF_MCP_HOST", "").strip()).list_tools()
    except (urllib.error.URLError, OSError, KeyError, ValueError) as e:
        print(f"cannot read tools/list: {type(e).__name__}", file=sys.stderr)      # never the URL's query or headers
        return 2
    res = check(json.loads(Path(a.catalog).read_text(encoding="utf-8")), init, tools, a.expect)
    if a.json:
        print(json.dumps(res, indent=1))
    else:
        for level in ("fail", "warn", "info"):
            for line in res[level]:
                print(f"{level.upper():4} {line}")
        print("conformant" if not res["fail"] else "DRIFT: review before trusting this server")
    return 1 if res["fail"] else 0


if __name__ == "__main__":
    sys.exit(main())
