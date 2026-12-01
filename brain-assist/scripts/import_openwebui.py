#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Import an Open WebUI user's custom models (as agents) and chats (as
conversations) into brain-assist, through its public API (SPEC §17.5).

    python3 import_openwebui.py --db /path/to/webui.db --user alice@example.org \\
        --url http://127.0.0.1:8790 --token-file ~/.brain-token \\
        [--models model-id,...] [--tool-map '{"server:mcp:x": ["ask_brain"]}'] \\
        [--no-chats] [--update] [--commit]

- Open WebUI's database is opened READ-ONLY (`mode=ro`): nothing is written there.
- Without `--commit` it is a DRY RUN: the server reports what it would do.
- Idempotent: running it again skips what was already imported (`--update`
  replaces chats that changed in Open WebUI, never ones continued in ERI).
- The token is read from a file (never from the command line: it would end
  up in `ps`). Only counts are printed, never chat contents.
- `--models` lists the custom models to import as agents (default: every
  custom model of the user, i.e. one with a base model). Models are imported
  first, so chats held with them get bound to the new agent.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import urllib.error
import urllib.request
from typing import Any, Dict, List

BATCH = 25


def read_only(db: str) -> sqlite3.Connection:
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    c.row_factory = sqlite3.Row
    return c


def find_user(c: sqlite3.Connection, who: str) -> Dict[str, Any]:
    rows = c.execute("SELECT id, name, email FROM user WHERE id=? OR lower(email)=lower(?) "
                     "OR lower(name)=lower(?)", (who, who, who)).fetchall()
    if len(rows) != 1:
        sys.exit(f"user {who!r}: {len(rows)} matches in Open WebUI (need exactly one)")
    return dict(rows[0])


def models_of(c: sqlite3.Connection, uid: str) -> List[Dict[str, Any]]:
    return [dict(r) for r in c.execute(
        "SELECT id, base_model_id, name, meta, params, is_active, created_at, updated_at "
        "FROM model WHERE user_id=?", (uid,))]


def chats_of(c: sqlite3.Connection, uid: str) -> List[Dict[str, Any]]:
    out = []
    for r in c.execute("SELECT id, title, chat, archived, pinned, created_at, updated_at, "
                       "current_message_id FROM chat WHERE user_id=? ORDER BY created_at", (uid,)):
        d = dict(r)
        d["chat"] = json.loads(d["chat"] or "{}")
        out.append(d)
    return out


def post(url: str, token: str, path: str, body: Dict[str, Any]) -> Dict[str, Any]:
    req = urllib.request.Request(url.rstrip("/") + path, data=json.dumps(body).encode(),
                                 headers={"Authorization": f"Bearer {token}",
                                          "Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        sys.exit(f"{path}: HTTP {e.code} {e.read()[:300].decode(errors='replace')}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", required=True, help="Open WebUI webui.db (opened read-only)")
    ap.add_argument("--user", required=True, help="Open WebUI user: e-mail, name or id")
    ap.add_argument("--url", default="http://127.0.0.1:8790", help="brain-assist base URL")
    ap.add_argument("--token-file", required=True, help="file with the brain-assist token")
    ap.add_argument("--models", default="", help="comma-separated model ids to import as agents")
    ap.add_argument("--no-models", action="store_true")
    ap.add_argument("--tool-map", default="",
                    help='extra Open WebUI tool id -> harness tools, JSON or a JSON file '
                         '(e.g. \'{"server:mcp:my-notes": ["ask_brain", "remember"]}\')')
    ap.add_argument("--no-chats", action="store_true")
    ap.add_argument("--project", default="Open WebUI", help="project for the chats ('' = none)")
    ap.add_argument("--category", default="imported", choices=("imported", "chat", "api"))
    ap.add_argument("--update", action="store_true", help="replace chats/agents changed since")
    ap.add_argument("--commit", action="store_true", help="really import (default: dry run)")
    a = ap.parse_args()
    with open(a.token_file) as f:
        token = f.read().strip()
    dry = not a.commit
    c = read_only(a.db)
    user = find_user(c, a.user)
    print(f"{'DRY RUN' if dry else 'IMPORT'}: Open WebUI user {user['id'][:8]}…")
    if not a.no_models:
        ids = [x.strip() for x in a.models.split(",") if x.strip()] or None
        tmap = None
        if a.tool_map.strip():
            raw = a.tool_map.strip()
            tmap = json.loads(raw if raw.startswith("{") else open(raw).read())
        rep = post(a.url, token, "/v1/agents/import/openwebui",
                   {"models": models_of(c, user["id"]), "ids": ids, "dry_run": dry, "update": a.update,
                    "tool_map": tmap})
        for ag in rep.get("agents", []):
            print(f"  agent {ag['source_id']!r}: {ag['status']}, tools={ag['tools']}, "
                  f"model={ag['model']}, unmapped={ag['unmapped']}")
        if dry and any(ag["status"] == "would_create" for ag in rep.get("agents", [])):
            print("  (dry run: chats held with these models are bound to the agent only once it exists)")
    if not a.no_chats:
        chats = chats_of(c, user["id"])
        total: Dict[str, Any] = {}
        for i in range(0, len(chats), BATCH):
            rep = post(a.url, token, "/v1/history/import/openwebui",
                       {"chats": chats[i:i + BATCH], "dry_run": dry, "update": a.update,
                        "project": a.project, "category": a.category})
            for k, v in rep.items():
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    total[k] = total.get(k, 0) + v
        total.pop("ms", None)
        print("  chats:", json.dumps(total, sort_keys=True))


if __name__ == "__main__":
    main()
