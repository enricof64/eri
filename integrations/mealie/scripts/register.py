#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Connect chef-agent to ERI Chat and create the «ERI Chef» agent (SPEC §30).

Standard library only. Dry run by default: it prints what it would do.

  ERI_URL=https://<brain-assist> ERI_TOKEN_FILE=~/.eri-token \\
  CHEF_URL=http://chef-agent:8000 CHEF_API_KEY_FILE=/path/key \\
  python3 integrations/mealie/scripts/register.py [--commit]

- ERI_TOKEN: an app token (sbmcp_*) of an owner in MCP_OWNERS — never an
  `all` token (brain-assist refuses those for MCP management).
- CHEF_URL: the base URL as brain-assist sees it (same Docker network).
- Idempotent: an existing server with slug `chef` and an existing agent named
  «ERI Chef» are updated, not duplicated.
- Identity (V3-C1): chef-agent verifies brain-assist's signed `X-Brain-Identity`. Set on
  chef-agent `CHEF_BROKER_JWKS=http://brain-assist:8000/v1/broker/jwks` and
  `CHEF_BROKER_AUDIENCE` = CHEF_URL exactly (default http://chef-agent:8000); without
  them every call answers 503. brain-assist must run a build whose Spesa screen
  (tasks/shopping.py) sends the identity: deploy brain-assist FIRST.
- Per-person Mealie (SPEC §30.6): brain-assist must list CHEF_URL in
  MCP_USER_CONNECTORS (`mealie=<CHEF_URL>`, exactly the same base URL), and each
  person links their own Mealie in Impostazioni → Moduli collegati. Register the
  server under a shared account (`ERI_OWNER=family`, on creation) to offer the agent to
  its members: each of them still acts with their own Mealie token.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
# CHEF_AGENT_FILE: a local copy of the preset outside the repository (e.g. with the
# operator's own household or country context); default the generic one here.
AGENT_FILE = Path(os.environ.get("CHEF_AGENT_FILE", "").strip()
                  or HERE.parent / "agent" / "eri-chef.json").expanduser()
SLUG = "chef"

# Writes that only ADD (or tick) and are asked for explicitly run without the
# phone approval; overwriting a recipe, removing from the menu and emptying the
# list keep it (SPEC §19.3: a write tool never runs unattended unless trusted).
# crea_variante only ADDS a recipe: the original is never written (see
# chef_agent/varianti.py).
TRUSTED = ["importa_ricetta_url", "crea_ricetta", "crea_variante", "aggiungi_strumento",
           "rimuovi_strumento", "pianifica_pasto", "aggiungi_alla_spesa",
           "aggiungi_ricetta_alla_spesa", "spunta_spesa",
           # POST only for their structured body: they write nothing (a calculation,
           # the reading of a recipe video).
           "calcola_cottura", "leggi_ricetta_video"]
APPROVAL = ["aggiorna_ricetta", "rimuovi_dal_menu", "svuota_spesa"]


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
    for var in ("ERI_URL", "CHEF_URL"):
        if not os.environ.get(var):
            sys.exit(f"{var} is required")
    if not secret("ERI_TOKEN"):
        sys.exit("ERI_TOKEN or ERI_TOKEN_FILE is required")
    key = secret("CHEF_API_KEY")
    agent = json.loads(AGENT_FILE.read_text(encoding="utf-8"))

    server = {"name": "ERI Chef", "slug": SLUG, "type": "openapi", "url": os.environ["CHEF_URL"],
              "enabled": True, "offer_to_eri": False,
              # 120 (the maximum): leggi_ricetta_video works within CHEF_VIDEO_BUDGET_S (100 s).
              "timeout_s": 120,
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
          f"(agent-only, auth {'yes' if key else 'NO'}, trusted: {', '.join(TRUSTED)})")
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
