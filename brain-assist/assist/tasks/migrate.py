# SPDX-License-Identifier: MPL-2.0
"""Optional one-shot migration Vikunja → CalDAV (SPEC §36.7, ADR 0001). Never deletes.
Only for someone who already has tasks in Vikunja; nothing else depends on it. See
docs/operate/vikunja-migration.md.

    docker exec -e VIKUNJA_TOKEN=… brain-assist python -m assist.tasks.migrate \
        --user alice --vikunja-url http://vikunja:3456             # dry run (add --apply to write)

Source: a Vikunja account, `--vikunja-url URL` with the token in
`$VIKUNJA_TOKEN` (never on the command line). Target: the person's CalDAV
(their `tasks`, `caldav` or `nextcloud` connector).

- project → list with the same name (accents/case ignored), created if missing;
  `--map "Inbox=Reminders"` sends a project to an existing list instead;
- labels → CATEGORIES, due/start, reminders (absolute and relative to due),
  priority, repeat (DAILY/WEEKLY/MONTHLY/YEARLY), done + completion time,
  description (HTML → text), position;
- subtasks → RELATED-TO (parent written first);
- idempotent: each task gets UID `vikunja-<id>@<vikunja host>`; a task whose UID
  is already in the target list is skipped, so a second run only adds what is new;
- Vikunja is only read: nothing is changed or deleted there.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit

from ..dates import tz as home_tz
from . import resolve, service
from .caldav import CalDavBackend
from .model import TaskList
from .vikunja import DirectVikunja, to_task


async def caldav_for(user_id: str) -> CalDavBackend:
    cfgs = [await resolve._conf(s, user_id) for s in ("tasks", "caldav", "nextcloud")]
    creds = resolve._caldav_creds(*cfgs)
    if not creds:
        raise SystemExit(f"{user_id}: no CalDAV/Nextcloud connector linked — link it first")
    return await CalDavBackend(*creds, tz=home_tz()).discover()


def parse_map(items: List[str]) -> Dict[str, str]:
    out = {}
    for it in items:
        if "=" in it:
            k, v = it.split("=", 1)
            out[service.fold(k)] = v.strip()
    return out


async def run(user_id: str, *, apply: bool, client, host: str, mapping: Dict[str, str],
              target: Optional[CalDavBackend] = None, log=print) -> Dict[str, Any]:
    tz = home_tz()
    target = target or await caldav_for(user_id)
    projects = [p for p in await client.projects() if not p.get("is_archived")]
    raw = await client.all_tasks()
    lists = await target.lists()
    report: Dict[str, Any] = {"user": user_id, "apply": apply, "projects": [], "created": 0,
                              "skipped_existing": 0, "lists_created": [], "errors": []}
    uid_of = {t["id"]: f"vikunja-{t['id']}@{host}" for t in raw}
    existing: Dict[str, set] = {}

    async def uids(tl: TaskList) -> set:
        if tl.id not in existing:
            existing[tl.id] = {t.uid for t in await target.tasks(tl.id)} if not tl.id.startswith("new:") else set()
        return existing[tl.id]

    for p in projects:
        name = p.get("title") or f"Vikunja {p.get('id')}"
        want = mapping.get(service.fold(name), name)
        tl = service.match_list([x for x in lists if not x.readonly], want)
        mine = [t for t in raw if t.get("project_id") == p.get("id")]
        report["projects"].append({"project": name, "list": want, "exists": tl is not None,
                                   "tasks": len(mine), "done": sum(1 for t in mine if t.get("done"))})
        if not mine:
            continue
        if tl is None:
            if apply:
                tl = await target.create_list(want)
                lists.append(tl)
            else:
                tl = TaskList(id=f"new:{want}", name=want)
            report["lists_created"].append(want)
        have = await uids(tl)
        # parents first, so RELATED-TO points at something that exists
        ordered = sorted(mine, key=lambda t: 1 if (t.get("related_tasks") or {}).get("parenttask") else 0)
        for vt in ordered:
            task = to_task(vt, tz)
            task.uid = uid_of[vt["id"]]
            task.list_id = tl.id
            if task.parent_uid and task.parent_uid.isdigit():
                task.parent_uid = uid_of.get(int(task.parent_uid))
            if task.uid in have:
                report["skipped_existing"] += 1
                continue
            log(f"  {'+' if apply else '~'} [{name} → {tl.name}] {task.title!r}"
                f"{' (done)' if task.done else ''}{' due ' + task.due if task.due else ''}")
            if apply:
                try:
                    await target.create(tl.id, task)
                    have.add(task.uid)
                except Exception as e:                       # keep going, report at the end
                    report["errors"].append({"task": vt["id"], "error": getattr(e, "code", str(e))})
                    continue
            report["created"] += 1
    return report


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Copy Vikunja tasks into CalDAV (never deletes).")
    ap.add_argument("--user", required=True, help="Second Brain user id (target CalDAV owner)")
    ap.add_argument("--apply", action="store_true", help="write (default: dry run)")
    ap.add_argument("--vikunja-url", required=True, help="Vikunja base URL (token in $VIKUNJA_TOKEN)")
    ap.add_argument("--map", action="append", default=[], help='"Project=Existing list"')
    a = ap.parse_args(argv)
    tok = os.getenv("VIKUNJA_TOKEN", "")
    if not tok:
        print("set VIKUNJA_TOKEN in the environment", file=sys.stderr)
        return 2
    client, host = DirectVikunja(a.vikunja_url, tok), urlsplit(a.vikunja_url).hostname or "vikunja"
    print(("APPLY" if a.apply else "DRY RUN") + f" — Vikunja → CalDAV of {a.user}")
    rep = asyncio.run(run(a.user.strip().lower(), apply=a.apply, client=client, host=host or "vikunja",
                          mapping=parse_map(a.map)))
    print(json.dumps(rep, ensure_ascii=False, indent=1))
    return 1 if rep["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
