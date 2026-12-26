# SPDX-License-Identifier: MPL-2.0
"""Copy a person's tasks from one CalDAV account to another, byte for byte. Never deletes.

    python -m assist.tasks.migrate_caldav --user alice \\
        --target-url https://pim.example.org/dav/calendars/alice --target-user alice \\
        --target-password-file /run/secrets/alice-device-token --target-flavor generic   # dry run

Add `--apply` to write. This is the move between two task servers that both speak CalDAV
(the old server to ERI's own PIM, or back). It is NOT a re-encoding: each VTODO is read as
text from the source and PUT unchanged on the target, so priority, notes, due and start,
repeats, reminders, sub-task links and every X- property survive as they were.

- Source: the person's own task store as ERI resolves it (their `tasks`, `caldav` or
  `nextcloud` connector). It is only read.
- Target: `--target-url` (the person's calendar home) with `--target-user` and the password in
  a file (`--target-password-file`) or in `$TARGET_CALDAV_PASSWORD`, never on the command line.
- A source list goes to the target list with the same name (accents and case ignored). Without
  one it is created (`--map "Source=Target"` sends a list to an existing target list instead).
  Empty source lists are not copied.
- Idempotent: the task keeps its UID and is written as `<uid>.ics` with `If-None-Match: *`;
  a task whose UID is already in the target list is skipped, so a second run adds 0.
- The report holds counts only (never a title, a note or a list name): per source list the
  tasks, open, done and due-dated ones, what was written, and after `--apply` the same counts
  read back from the target with `match: true|false`.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from ..dates import tz as home_tz
from . import resolve, service
from .caldav import CalDavBackend, _TASK_ID_RE
from .model import Task, TaskList


def counts(tasks: List[Task]) -> Dict[str, int]:
    return {"tasks": len(tasks),
            "open": sum(1 for t in tasks if not t.done),
            "done": sum(1 for t in tasks if t.done),
            "due": sum(1 for t in tasks if t.due)}


def parse_map(items: List[str]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for it in items:
        if "=" in it:
            k, v = it.split("=", 1)
            out[service.fold(k)] = v.strip()
    return out


def resource_name(uid: str) -> str:
    return f"{uid}.ics" if _TASK_ID_RE.match(f"{uid}.ics") else f"{quote(uid, safe='')}.ics"


async def source_for(user_id: str) -> CalDavBackend:
    r = await resolve.resolve(user_id)
    if not isinstance(r.backend, CalDavBackend):
        raise SystemExit(f"{user_id}: the source task store is not CalDAV ({r.kind or r.reason})")
    return r.backend


async def raw_vtodo(source: CalDavBackend, list_id: str, task_id: str) -> str:
    r = await source._req("GET", source._task_url(list_id, task_id))
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}")
    return r.text


async def run(*, apply: bool, source: CalDavBackend, target: CalDavBackend,
              mapping: Optional[Dict[str, str]] = None, log=print) -> Dict[str, Any]:
    mapping = mapping or {}
    report: Dict[str, Any] = {"apply": apply, "lists": [], "created": 0, "skipped_existing": 0,
                              "lists_created": 0, "errors": [], "verified": None}
    t_lists = [x for x in await target.lists() if not x.readonly]
    wrote: Dict[str, TaskList] = {}                   # target list id -> list, for the read-back
    for i, sl in enumerate(await source.lists(), 1):
        tasks = await source.tasks(sl.id)
        row: Dict[str, Any] = {"list": i, **counts(tasks), "created": 0, "skipped_existing": 0}
        report["lists"].append(row)
        if not tasks:
            continue
        want = mapping.get(service.fold(sl.name), sl.name)
        tl = service.match_list(t_lists, want)
        if tl is None:
            row["target_created"] = True
            report["lists_created"] += 1
            if apply:
                tl = await target.create_list(want)
                t_lists.append(tl)
            else:
                tl = TaskList(id=f"new:{i}", name=want)
        row["target_created"] = row.get("target_created", False)
        have = {t.uid for t in await target.tasks(tl.id)} if not tl.id.startswith("new:") else set()
        for t in tasks:
            if not t.uid:
                report["errors"].append({"list": i, "error": "no UID"})
                continue
            if t.uid in have:
                row["skipped_existing"] += 1
                report["skipped_existing"] += 1
                continue
            if apply:
                try:
                    text = await raw_vtodo(source, sl.id, t.id)
                    r = await target._req("PUT", target._task_url(tl.id, resource_name(t.uid)), body=text,
                                          headers={"If-None-Match": "*",
                                                   "Content-Type": "text/calendar; charset=utf-8"})
                except Exception as e:                # keep going, report at the end
                    report["errors"].append({"list": i, "error": getattr(e, "code", type(e).__name__)})
                    continue
                if r.status_code == 412:
                    row["skipped_existing"] += 1
                    report["skipped_existing"] += 1
                    have.add(t.uid)
                    continue
                if r.status_code not in (200, 201, 204):
                    report["errors"].append({"list": i, "error": f"HTTP {r.status_code}"})
                    continue
                have.add(t.uid)
                wrote[tl.id] = tl
            row["created"] += 1
            report["created"] += 1
    log(("APPLIED" if apply else "DRY RUN") + f": {report['created']} to copy/copied, "
        f"{report['skipped_existing']} already there, {len(report['errors'])} errors")
    if apply:
        # read back: every source list that has tasks must be in the target with the same counts
        ok = True
        for row, sl in zip(report["lists"], await source.lists()):
            if not row["tasks"]:
                continue
            tl = service.match_list([x for x in await target.lists()],
                                    mapping.get(service.fold(sl.name), sl.name))
            got = counts(await target.tasks(tl.id)) if tl else None
            row["target"] = got
            row["match"] = bool(got) and all(got[k] >= row[k] for k in ("tasks", "open", "done", "due"))
            ok = ok and row["match"]
        report["verified"] = ok
    return report


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Copy a person's CalDAV tasks to another CalDAV account (never deletes).")
    ap.add_argument("--user", required=True, help="Second Brain user id (the source is their task store)")
    ap.add_argument("--apply", action="store_true", help="write (default: dry run)")
    ap.add_argument("--target-url", required=True, help="the person's calendar home on the target")
    ap.add_argument("--target-user", required=True)
    ap.add_argument("--target-password-file", default="", help="file holding the password (or $TARGET_CALDAV_PASSWORD)")
    ap.add_argument("--target-flavor", default="generic")
    ap.add_argument("--map", action="append", default=[], help='"Source list=Target list"')
    a = ap.parse_args(argv)
    pwd = os.getenv("TARGET_CALDAV_PASSWORD", "")
    if a.target_password_file:
        with open(a.target_password_file, encoding="utf-8") as f:
            pwd = f.read().strip()
    if not pwd:
        print("give --target-password-file or set TARGET_CALDAV_PASSWORD", file=sys.stderr)
        return 2

    async def go():
        src = await source_for(a.user.strip().lower())
        tgt = await CalDavBackend(a.target_url, a.target_user, pwd, tz=home_tz(), flavor=a.target_flavor).discover()
        return await run(apply=a.apply, source=src, target=tgt, mapping=parse_map(a.map))

    rep = asyncio.run(go())
    print(json.dumps(rep, ensure_ascii=False, indent=1))
    return 1 if rep["errors"] or rep["verified"] is False else 0


if __name__ == "__main__":
    raise SystemExit(main())
