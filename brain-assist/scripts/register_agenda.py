#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Create or update the «ERI Agenda» agent (SPEC §35) from its preset.

Standard library only. Dry run by default: it prints what it would do.

  ERI_URL=https://<brain-assist> ERI_TOKEN_FILE=~/.eri-token \\
  python3 brain-assist/scripts/register_agenda.py [--commit]

- ERI_TOKEN: the app token (sbmcp_*) of the person who will OWN the agent
  (the administrator): only the owner can edit it later.
- The preset is `visibility: everyone`: every person of the install sees the
  agent, and it always works on THEIR calendar, tasks, mail and Mealie (the
  tools act as the caller). Its tools are built into brain-assist (no tool
  server to register); the ERI Chef operations it reads (menu, shopping list)
  come from the `chef` server registered by integrations/mealie/scripts/register.py.
- Idempotent: an existing agent named «ERI Agenda» of the token's owner is
  updated, not duplicated.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

PRESET = Path(__file__).resolve().parent.parent / "presets" / "eri-agenda.json"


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
    if not os.environ.get("ERI_URL"):
        sys.exit("ERI_URL is required")
    if not secret("ERI_TOKEN"):
        sys.exit("ERI_TOKEN or ERI_TOKEN_FILE is required")
    agent = json.loads(PRESET.read_text(encoding="utf-8"))
    mine = next((a for a in api("GET", "/v1/agents?scope=mine").get("results", [])
                 if a.get("name") == agent["name"]), None)
    print(("UPDATE" if mine else "CREATE") + f" agent «{agent['name']}» "
          f"(visibility {agent['visibility']}) tools={agent['tools']}")
    if not commit:
        print("dry run: add --commit to apply")
        return
    if mine:
        api("PATCH", f"/v1/agents/{mine['id']}", agent)
        print("agent updated:", mine["id"])
    else:
        print("agent created:", api("POST", "/v1/agents", agent)["id"])


if __name__ == "__main__":
    main()
