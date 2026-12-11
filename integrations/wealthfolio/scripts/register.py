#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Connect finance-agent to ERI Chat and create the «ERI Finance» agent.

Standard library only. Dry run by default: it prints what it would do.

  ERI_URL=https://<brain-assist> ERI_TOKEN_FILE=~/.eri-token \\
  FINANCE_URL=http://finance-agent:8000 FINANCE_API_KEY_FILE=/path/key \\
  [FINANCE_AGENT_FILE=/path/eri-finance.local.json] \\
  python3 integrations/wealthfolio/scripts/register.py [--commit]

- ERI_TOKEN: an app token (sbmcp_*) of an owner in MCP_OWNERS.
- FINANCE_URL: the base URL as brain-assist sees it (same Docker network).
- Idempotent: an existing server with slug `finance` and an existing agent
  named «ERI Finance» are updated, not duplicated.
- Per-person Wealthfolio: brain-assist must TRUST the server for the
  connectors it declares (`x-second-brain: {"connectors": ["wealthfolio"]}`):
  add FINANCE_URL to MCP_BROKER_TRUSTED (exactly the same base URL). Do NOT
  list it in MCP_USER_CONNECTORS as `wealthfolio=…`: that is the single-token
  path (Mealie-style) and the Wealthfolio connector has a password, not a token.
- Bank accounts: who sees which account is the operator's scope file on the
  server (FINANCE_SCOPES_FILE), not a per-person setting.
- Wealthfolio's NATIVE MCP server (SPEC §878/§879, optional): set `WF_MCP_URL` (the base URL brain-assist sees, e.g.
  http://wealthfolio:8088) and `WF_MCP_TOKEN_FILE` (a token made with mcp_token.py) and the same run also registers the
  tool server `wealthfolio` (`<base>/mcp`, Bearer token, owner = the caller, NEVER trusted: every commit_* tool keeps the
  phone approval). The agent's allowlist decides which of its tools the agent may call; the token's scopes decide which
  exist: `read` offers only the reads, `full` (all 17 scopes) also the generic writes of the preset. Without `WF_MCP_URL`
  nothing about it happens AND the agent is registered without the native tools, with the three reads the preset prunes
  when they are on (`mcp/decisions.json`, decision `replace`) put back: an install without the native MCP behaves as before.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
# FINANCE_AGENT_FILE: a local copy of the preset outside the repository (e.g.
# with the operator's own tax profile in the instructions); default the
# generic one shipped here.
AGENT_FILE = Path(os.environ.get("FINANCE_AGENT_FILE", "").strip()
                  or HERE.parent / "agent" / "eri-finance.json").expanduser()
SLUG = "finance"

# Everything is read-only except registra_operazione, modifica_operazione and elimina_operazione (ONE activity each) and
# aggiorna_prezzo_manuale (ONE manual price) and imposta_fonte_prezzo (ONE asset's price source) in the caller's Wealthfolio: they keep the phone approval (SPEC §19.3). That
# approval card is the ONLY confirmation (a conferma=true flag the model sets
# itself is no gate): never mark it trusted.
TRUSTED: list = []
APPROVAL = ["registra_operazione", "imposta_fonte_prezzo", "aggiorna_prezzo_manuale", "modifica_operazione", "elimina_operazione",
            "riclassifica_trasferimento"]


def secret(name: str) -> str:
    path = os.environ.get(name + "_FILE", "").strip()
    if path:
        return Path(path).expanduser().read_text(encoding="utf-8").strip()
    return os.environ.get(name, "").strip()


def api(method: str, path: str, body=None):
    url = os.environ["ERI_URL"].rstrip("/") + path
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": "Bearer " + secret("ERI_TOKEN"), "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            raw = r.read()
            return json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        sys.exit(f"{method} {path}: HTTP {e.code} {e.read()[:400].decode('utf-8', 'replace')}")


NATIVE_SLUG = "wealthfolio"


def native_server() -> dict:
    """The tool-server body of Wealthfolio's native MCP, or {} when `WF_MCP_URL` is not set."""
    base = os.environ.get("WF_MCP_URL", "").strip().rstrip("/")
    if not base:
        return {}
    token = secret("WF_MCP_TOKEN")
    if not token:
        sys.exit("WF_MCP_TOKEN or WF_MCP_TOKEN_FILE is required with WF_MCP_URL")
    return {"name": "Wealthfolio (native MCP)", "slug": NATIVE_SLUG, "type": "mcp", "transport": "streamable_http",
            "url": base + "/mcp", "enabled": True, "offer_to_eri": False, "timeout_s": 60,
            "auth": {"header": "Authorization", "value": "Bearer " + token}}


def apply_native(server: dict, commit: bool) -> None:
    existing = next((s for s in api("GET", "/v1/mcp/servers").get("servers", []) if s.get("slug") == NATIVE_SLUG), None)
    print(("UPDATE" if existing else "CREATE") + f" tool server '{NATIVE_SLUG}' -> {server['url']} (MCP, Bearer token, "
          "previews run at once, every commit_* asks for approval, nothing trusted)")
    if not commit:
        return
    if existing:
        patch = {k: v for k, v in server.items() if k not in ("slug", "type", "transport")}
        api("PATCH", f"/v1/mcp/servers/{existing['id']}", patch)
        sid = existing["id"]
    else:
        sid = api("POST", "/v1/mcp/servers", server)["id"]
    print("native MCP test:", json.dumps(api("POST", f"/v1/mcp/servers/{sid}/test"))[:300])


def without_native(agent: dict) -> dict:
    """The agent for an install with no native connector: no `mcp__wealthfolio__*` tool, and the oapi reads the packaged preset
    drops in favour of the native ones (decision `replace` in mcp/decisions.json) back in its allowlist."""
    decisions = json.loads((HERE.parent / "mcp" / "decisions.json").read_text(encoding="utf-8"))
    back = ["oapi__finance__" + o["op"] for o in decisions["operations"] if o["decision"] == "replace"]
    tools = [t for t in agent.get("tools") or [] if not t.startswith("mcp__wealthfolio__")]
    if "oapi__finance__*" not in tools:
        tools = [t for t in back if t not in tools] + tools
    return dict(agent, tools=tools)


def main() -> None:
    commit = "--commit" in sys.argv
    for var in ("ERI_URL", "FINANCE_URL"):
        if not os.environ.get(var):
            sys.exit(f"{var} is required")
    if not secret("ERI_TOKEN"):
        sys.exit("ERI_TOKEN or ERI_TOKEN_FILE is required")
    key = secret("FINANCE_API_KEY")
    agent = json.loads(AGENT_FILE.read_text(encoding="utf-8"))
    if not os.environ.get("WF_MCP_URL", "").strip():
        agent = without_native(agent)

    server = {"name": "ERI Finance", "slug": SLUG, "type": "openapi", "url": os.environ["FINANCE_URL"],
              "enabled": True, "offer_to_eri": False, "timeout_s": 60,
              "tools": {**{t: {"trusted": True} for t in TRUSTED},
                        **{t: {"trusted": False} for t in APPROVAL}}}
    if key:
        server["auth"] = {"header": "Authorization", "value": "Bearer " + key}
    owner = os.environ.get("ERI_OWNER", "").strip().lower()
    if owner:                      # on creation only: a shared account, e.g. family
        server["owner"] = owner

    existing = next((s for s in api("GET", "/v1/mcp/servers").get("servers", [])
                     if s.get("slug") == SLUG), None)
    agents = api("GET", "/v1/agents?scope=mine").get("results", [])
    mine = next((a for a in agents if a.get("name") == agent["name"]), None)

    print(("UPDATE" if existing else "CREATE") + f" tool server '{SLUG}' -> {server['url']} "
          f"(agent-only, auth {'yes' if key else 'NO'}, approval: {', '.join(APPROVAL)})")
    print(("UPDATE" if mine else "CREATE") + f" agent «{agent['name']}» tools={agent['tools']}")
    native = native_server()
    if native:
        apply_native(native, commit)
    if not commit:
        print("dry run: add --commit to apply")
        return

    if existing:
        patch = {k: v for k, v in server.items() if k not in ("slug", "type", "tools", "owner")}
        api("PATCH", f"/v1/mcp/servers/{existing['id']}", patch)
        for name, st in server["tools"].items():
            api("PATCH", f"/v1/mcp/servers/{existing['id']}/tools/{name}", st)
        sid = existing["id"]
    else:
        sid = api("POST", "/v1/mcp/servers", server)["id"]
    test = api("POST", f"/v1/mcp/servers/{sid}/test")
    print("tool server test:", json.dumps(test)[:300])
    if mine:
        api("PATCH", f"/v1/agents/{mine['id']}", agent)
        print("agent updated:", mine["id"])
    else:
        print("agent created:", api("POST", "/v1/agents", agent)["id"])


if __name__ == "__main__":
    main()
