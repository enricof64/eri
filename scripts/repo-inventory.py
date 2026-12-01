#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""The repo inventory report (primary / mirror proposals) and its row-by-row confirmation.

    ASSIST_URL=http://brain-assist:8000 BRAIN_TOKEN=sbmcp_… \\
        python scripts/repo-inventory.py                       # report, writes nothing
    python scripts/repo-inventory.py --confirm 3f2a…,9c1b…     # apply exactly those rows
    python scripts/repo-inventory.py --confirm 3f2a… --check   # what they would do, no write

A thin client of brain-assist ``GET /v1/code/repo-inventory`` and ``POST
/v1/code/repo-inventory/confirm`` (SPEC §52): the forges are read with the
owner's own connections, and nothing is written except the rows named with
``--confirm``. A row that changed since the report is refused as «stale».

``BRAIN_TOKEN`` is one of the owner's tokens allowed for ERI Code
(CODE_TOKEN_NAMES); it is read from the environment, never printed. Stdlib only.
Exit codes: 0 ok, 1 refused / stale rows, 2 usage or connection error.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request


def call(base: str, token: str, method: str, path: str, body=None):
    req = urllib.request.Request(base.rstrip("/") + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {token}",
                                          "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as r:      # noqa: S310 — operator-given URL
        return json.loads(r.read().decode() or "{}")


def show(rep: dict) -> None:
    print(f"space: {rep.get('space_id')}")
    for c in rep.get("connections") or []:
        print(f"  connection {c['provider']} ({c.get('login') or '?'}): {c['repos']} repos")
    for e in rep.get("errors") or []:
        print(f"  ! {e}")
    print()
    for r in rep.get("rows") or []:
        head = f"[{r['status']}] {r.get('project_slug')}"
        if r["status"] == "unknown":
            print(f"{head}: {r.get('ref')} — {'; '.join(r.get('notes') or [])}")
            continue
        prim = r["primary"]
        mirrors = ", ".join(f"{m['provider']} {m['url']}" for m in r.get("mirrors") or []) or "—"
        print(f"{head}: primary {prim['provider']} {prim['url']}; mirrors {mirrors}"
              f"  ({r['evidence']}, {r['confidence']})")
        for n in r.get("notes") or []:
            print(f"    note: {n}")
        for a in r.get("actions") or []:
            extra = f" mirror_of {a['mirror_of']}" if a.get("mirror_of") else ""
            print(f"    {a['op']}: {a['ref']} → {a['role']}{extra}")
        if r.get("id"):
            print(f"    confirm with: --confirm {r['id']}")
    if rep.get("unattached"):
        print("\nrepositories not attached to any project of this space:")
        for u in rep["unattached"]:
            print(f"  {u['provider']} {u['url']}")
    c = rep.get("counts") or {}
    print(f"\n{c.get('proposal', 0)} proposal(s), {c.get('ok', 0)} already right, "
          f"{c.get('unknown', 0)} not visible. Nothing written.")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--url", default=os.getenv("ASSIST_URL", "http://127.0.0.1:8000"))
    ap.add_argument("--space", default="", help="space id (default: your personal space)")
    ap.add_argument("--confirm", default="", help="comma-separated row ids to apply")
    ap.add_argument("--check", action="store_true", help="with --confirm: dry run")
    a = ap.parse_args(argv)
    token = os.getenv("BRAIN_TOKEN", "")
    if not token:
        print("set BRAIN_TOKEN (an ERI Code token of the owner)", file=sys.stderr)
        return 2
    try:
        if not a.confirm:
            q = f"?space_id={a.space}" if a.space else ""
            show(call(a.url, token, "GET", f"/v1/code/repo-inventory{q}"))
            return 0
        rows = [x.strip() for x in a.confirm.split(",") if x.strip()]
        out = call(a.url, token, "POST", "/v1/code/repo-inventory/confirm",
                   {"space_id": a.space, "rows": rows, "dry_run": a.check})
    except urllib.error.HTTPError as e:
        print(f"refused: HTTP {e.code} {e.read().decode(errors='replace')[:300]}", file=sys.stderr)
        return 1
    except (urllib.error.URLError, OSError) as e:
        print(f"connection failed: {type(e).__name__}", file=sys.stderr)
        return 2
    for r in out.get("applied") or []:
        verb = "would apply" if out.get("dry_run") else "applied"
        print(f"{verb} {r['id']} ({r['project_slug']}): {len(r['actions'])} link change(s)")
    for rid in out.get("stale") or []:
        print(f"stale (re-run the report): {rid}")
    return 1 if out.get("stale") else 0


if __name__ == "__main__":
    raise SystemExit(main())
