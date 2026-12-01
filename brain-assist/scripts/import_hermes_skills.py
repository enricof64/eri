#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Seed ERI's procedural memory (SPEC §159) with the skills another agent
wrote — Hermes' `skills/` folder, or any folder of `SKILL.md` files.

Reads the folder on the host, picks the skills worth a review and sends them
to `POST /v1/skills/learned/candidates` as the person's learned procedures,
**turned off**: the person reads each one in Studio → Skill and turns on
those that still hold. Nothing is sent without `--send`.

Which skills (Hermes layout):
- the ones Hermes wrote itself (`.usage.json` `created_by: agent`) and the
  local ones that were actually used (written by hand for this install);
  `--all-local` adds every local one, used or not;
- not the bundled ones (`.bundled_manifest`) nor those installed from a hub
  (`.hub/lock.json`) unless `--include-bundled`: those are catalogs, not
  something learned here (ERI imports catalogs itself, SPEC §42.8);
- not the archived ones (`.usage.json` state `archived`, or under
  `.archive/`) unless `--include-archived`;
- not longer than `--max-chars` (default 40000, the server's limit for a
  skill): listed as skipped. Long ones get the note `long` — a procedure ERI
  writes is at most 4000 characters, the person may want to shorten it.
Each candidate carries notes the person sees: `hermes_tools` (it names
Hermes-only tools such as skill_view, terminal or hermes-ops: ERI has
different ones), `unused` (Hermes never used it).

    python3 import_hermes_skills.py /path/to/hermes/skills            # dry run: what would be sent
    ERI_TOKEN=sbmcp_… python3 import_hermes_skills.py /path/to/hermes/skills \\
        --url http://brain-assist:8790 --send

Standard library only. The token is a PERSON's token (the procedures become
theirs); it is read from ERI_TOKEN, never from the command line.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Tuple

HERMES_TOOLS = re.compile(r"\b(skill_view|skill_manage|skills_list|read_file|write_file|search_files|"
                          r"terminal\(|hermes-ops|hermes_ops|~/\.hermes|delegate_task|session_search)\b")
FM = re.compile(r"\A﻿?---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.S)


def parse(text: str) -> Tuple[Dict[str, str], str]:
    m = FM.match(text.replace("\r\n", "\n"))
    if not m:
        return {}, text.strip()
    meta: Dict[str, str] = {}
    for line in m.group(1).split("\n"):
        if ":" in line and line[:1] not in " \t#-":
            k, v = line.split(":", 1)
            v = v.strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
                v = v[1:-1]
            meta.setdefault(k.strip().lower(), v)
    return meta, text[m.end():].strip()


def _json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def collect(root: Path, include_bundled: bool, include_archived: bool, max_chars: int,
            all_local: bool = False) -> Tuple[List[Dict[str, Any]], List[Tuple[str, str]]]:
    bundled = set()
    try:
        bundled = {ln.split(":", 1)[0].strip() for ln in (root / ".bundled_manifest").read_text().splitlines()
                   if ln.strip()}
    except OSError:
        pass
    bundled |= set(((_json(root / ".hub" / "lock.json") or {}).get("installed") or {}).keys())
    use = _json(root / ".usage.json") or {}
    picked: List[Dict[str, Any]] = []
    skipped: List[Tuple[str, str]] = []
    seen = set()
    for f in sorted(root.rglob("SKILL.md")):
        rel = f.relative_to(root)
        parts = rel.parts
        archived = parts[0] == ".archive"
        if any(p.startswith(".") for p in parts[:-1]) and not archived:
            continue
        # Hermes nests copies (<cat>/<name>/<cat>/<name>/SKILL.md): the first one wins
        name_dir = parts[-2]
        if name_dir in seen:
            continue
        seen.add(name_dir)
        u = use.get(name_dir) or {}
        if name_dir in bundled and not include_bundled:
            skipped.append((str(rel), "bundled"))
            continue
        if (archived or u.get("state") == "archived") and not include_archived:
            skipped.append((str(rel), "archived"))
            continue
        if u.get("created_by") != "agent" and not int(u.get("use_count") or 0) and not all_local:
            skipped.append((str(rel), "local, never used"))
            continue
        meta, body = parse(f.read_text(encoding="utf-8", errors="replace"))
        if len(body) > max_chars:
            skipped.append((str(rel), f"too_long ({len(body)} chars)"))
            continue
        notes = []
        if HERMES_TOOLS.search(body):
            notes.append("hermes_tools")
        if not int(u.get("use_count") or 0):
            notes.append("unused")
        if len(body) > 4000:
            notes.append("long")
        picked.append({"name": (meta.get("name") or name_dir)[:80],
                       "description": (meta.get("description") or "")[:300], "body": body,
                       "source": f"hermes:{'/'.join(parts[:-1])}", "notes": notes,
                       "_uses": int(u.get("use_count") or 0), "_by": u.get("created_by") or "user"})
    return picked, skipped


def send(url: str, token: str, items: List[Dict[str, Any]]) -> Dict[str, Any]:
    out: Dict[str, Any] = {"imported": [], "skipped": []}
    for i in range(0, len(items), 50):
        batch = [{k: v for k, v in it.items() if not k.startswith("_")} for it in items[i:i + 50]]
        req = urllib.request.Request(url.rstrip("/") + "/v1/skills/learned/candidates",
                                     data=json.dumps({"items": batch}).encode(), method="POST",
                                     headers={"Authorization": f"Bearer {token}",
                                              "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=60) as r:   # noqa: S310 - the operator's own server
            got = json.loads(r.read())
        out["imported"] += got.get("imported", [])
        out["skipped"] += got.get("skipped", [])
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("skills_dir", type=Path)
    ap.add_argument("--url", default="http://localhost:8790", help="brain-assist base URL")
    ap.add_argument("--send", action="store_true", help="send them (default: dry run)")
    ap.add_argument("--include-bundled", action="store_true")
    ap.add_argument("--include-archived", action="store_true")
    ap.add_argument("--all-local", action="store_true")
    ap.add_argument("--max-chars", type=int, default=40000)
    ap.add_argument("--only", default="", help="comma-separated folder names to keep")
    a = ap.parse_args()
    items, skipped = collect(a.skills_dir, a.include_bundled, a.include_archived, a.max_chars, a.all_local)
    if a.only:
        keep = {x.strip() for x in a.only.split(",") if x.strip()}
        items = [it for it in items if it["source"].rsplit("/", 1)[-1] in keep]
    for it in items:
        print(f"candidate  {it['source']:<55} uses={it['_uses']:<4} by={it['_by']:<6} "
              f"{len(it['body']):>5} ch  {','.join(it['notes'])}")
    for rel, why in skipped:
        print(f"skipped    {rel:<55} {why}")
    if not a.send:
        print(f"\n{len(items)} candidates (dry run: nothing sent; add --send)")
        return 0
    token = os.getenv("ERI_TOKEN", "").strip()
    if not token:
        print("ERI_TOKEN is not set (a person's token)", file=sys.stderr)
        return 2
    got = send(a.url, token, items)
    print(f"\nimported {len(got['imported'])}, skipped {len(got['skipped'])}")
    for s in got["skipped"]:
        print(f"  {s.get('name')}: {s.get('reason')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
