#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Connect health-agent to ERI Chat and create the «ERI Health» agent.

Standard library only. Dry run by default: it prints what it would do.

  ERI_URL=https://<brain-assist> ERI_TOKEN_FILE=~/.eri-token \\
  HEALTH_URL=http://health-agent:8000 HEALTH_API_KEY_FILE=/path/key \\
  python3 integrations/open-wearables/scripts/register.py [--commit]

- ERI_TOKEN: an app token (sbmcp_*) of an owner in MCP_OWNERS.
- HEALTH_URL: the base URL as brain-assist sees it (same Docker network).
- Idempotent: an existing server with slug `health` and an existing agent
  named «ERI Health» are updated, not duplicated.
- Per-person wearables: brain-assist must TRUST the server for the connector
  it declares (`x-second-brain: {"connectors": ["wearables"]}`): add HEALTH_URL
  to MCP_BROKER_TRUSTED (exactly the same base URL), and set
  HEALTH_BROKER_JWKS on health-agent so the identity is verified.
- The four writes (labs, list of medicines, health card) are ONE call each and
  ALWAYS ask the owner's approval on the phone: that approval card (frozen
  arguments) is the only confirmation, there is no confirmation code. Marking them
  `trusted` would remove every human gate on health data, so this script no longer
  offers it (it also resets a previous `trusted` to false on re-run).
- The agent is created `private` for the token's owner; every other person
  creates their own copy (their own data anyway: nothing is shared).
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
# HEALTH_AGENT_FILE: a local copy of the preset outside the repository (e.g. with the
# operator's own household or country context); default the generic one here.
AGENT_FILE = Path(os.environ.get("HEALTH_AGENT_FILE", "").strip()
                  or HERE.parent / "agent" / "eri-health.json").expanduser()
SLUG = "health"

WRITES = ["registra_esami", "elimina_esami", "aggiorna_farmaci_e_integratori", "aggiorna_scheda_salute"]
TRUSTED: list = []
APPROVAL = WRITES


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


def main() -> None:
    commit = "--commit" in sys.argv
    for var in ("ERI_URL", "HEALTH_URL"):
        if not os.environ.get(var):
            sys.exit(f"{var} is required")
    if not secret("ERI_TOKEN"):
        sys.exit("ERI_TOKEN or ERI_TOKEN_FILE is required")
    key = secret("HEALTH_API_KEY")
    agent = json.loads(AGENT_FILE.read_text(encoding="utf-8"))

    server = {"name": "ERI Health", "slug": SLUG, "type": "openapi", "url": os.environ["HEALTH_URL"],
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
          f"(agent-only, auth {'yes' if key else 'NO'}, approval: {', '.join(APPROVAL) or 'none'})")
    print(("UPDATE" if mine else "CREATE") + f" agent «{agent['name']}» tools={agent['tools']}")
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
