#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Copy the legacy project registry into first-class projects (SPEC §51, design §2.3, M3).

    python scripts/migrate-projects-to-spaces.py                       # dry run
    python scripts/migrate-projects-to-spaces.py --commit              # apply
    python scripts/migrate-projects-to-spaces.py --graphs-dir /srv/graphs --code-root /srv/code

Every row of the legacy ``projects`` table (global slug, no owner) becomes a
``brain_projects`` row in the **primary user's personal space**, with
``legacy_slug = slug`` and its attachments:

  * ``repo`` from ``github_url`` / ``forgejo_url`` (no primary/mirror role yet:
    the repo inventory of Phase 1 PR 5 proposes it, the owner confirms);
  * ``siyuan_doc`` from ``siyuan_doc_id``;
  * ``journal_slug`` = the slug (the coding journal keeps keying on it);
  * ``graph_repo`` when ``<graphs-dir>/<slug>.json`` exists;
  * ``code_path`` when ``<code-root>/<slug>/`` exists.

The legacy table is NOT touched: old images keep reading and writing it, and
mem0-api writes both from now on (dual write). Idempotent: a legacy row
already copied (same ``legacy_slug`` in that space) is skipped, so it can be
re-run after a rollback to an older image to pick up what that image wrote.
One transaction for the whole copy (``--commit``); the dry run writes nothing.

Connection: --database-url, else DATABASE_URL, else POSTGRES_HOST/PORT/USER/
PASSWORD/DB. Nothing secret is printed; project NAMES are printed only with
--show-names (slugs always). Exit codes: 0 ok / nothing to do, 1 refused,
2 usage/connection.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for p in (Path("/app/packages"), ROOT / "packages"):   # the repo copy wins
    if p.is_dir() and str(p) not in sys.path:
        sys.path.insert(0, str(p))

from brain_core.scopes import spaces as sp  # noqa: E402


def dsn(explicit: str | None) -> str:
    if explicit:
        return explicit
    if os.getenv("DATABASE_URL"):
        return os.environ["DATABASE_URL"]
    host = os.getenv("POSTGRES_HOST")
    if not host:
        raise SystemExit("no connection settings: --database-url, DATABASE_URL or POSTGRES_*")
    parts = {"host": host, "port": os.getenv("POSTGRES_PORT", "5432"),
             "user": os.getenv("POSTGRES_USER", ""), "password": os.getenv("POSTGRES_PASSWORD", ""),
             "dbname": os.getenv("POSTGRES_DB", "")}
    return " ".join(f"{k}={v}" for k, v in parts.items() if v)


def plan(cur, owner: str | None, graphs_dir: Path | None, code_root: Path | None):
    """(space_id, rows to create, slugs already copied). Read-only."""
    cur.execute("SELECT to_regclass('public.brain_projects') IS NOT NULL")
    if not cur.fetchone()[0]:
        raise RuntimeError("brain_projects missing: apply migration 0006 first")
    if not owner:
        cur.execute("SELECT user_id FROM brain_users WHERE is_primary AND active AND kind='human' "
                    "ORDER BY user_id LIMIT 1")
        r = cur.fetchone()
        if not r:
            raise RuntimeError("no active primary person in the registry: pass --owner")
        owner = r[0]
    space_id = sp.personal_space_id(owner)
    cur.execute("SELECT 1 FROM brain_spaces WHERE id=%s", (space_id,))
    if not cur.fetchone():
        raise RuntimeError(f"personal space {space_id} missing (0006 backfill, or POST /v1/users)")
    cur.execute("SELECT legacy_slug, slug FROM brain_projects WHERE space_id=%s", (space_id,))
    taken = {}
    for legacy, slug in cur.fetchall():
        if legacy:
            taken[legacy] = "copied"
        taken.setdefault(slug, "slug in use")
    cur.execute("SELECT slug, name, description, forgejo_url, github_url, status, siyuan_doc_id "
                "FROM projects ORDER BY slug")
    todo, skipped = [], []
    for slug, name, desc, forgejo, github, status, siyuan in cur.fetchall():
        if slug in taken:
            skipped.append((slug, taken[slug]))
            continue
        if not sp.valid_project_slug(slug):
            skipped.append((slug, "invalid slug"))
            continue
        links = sp.legacy_project_links(
            slug, github_url=github, forgejo_url=forgejo, siyuan_doc_id=siyuan,
            graph_exists=bool(graphs_dir and (graphs_dir / f"{slug}.json").is_file()),
            code_exists=bool(code_root and (code_root / slug).is_dir()))
        todo.append({"row": {"id": sp.new_project_id(), "space_id": space_id, "slug": slug,
                             "key": None, "name": name or slug, "description": desc,
                             "instructions": "", "status": sp.legacy_status(status),
                             "legacy_slug": slug, "created_by": "migration:projects-to-spaces"},
                     "links": links})
    return space_id, todo, skipped


def apply(cur, todo) -> None:
    for t in todo:
        r = t["row"]
        cur.execute(sp.PROJECT_INSERT_SQL, (r["id"], r["space_id"], r["slug"], r["key"], r["name"],
                                            r["description"], r["instructions"], r["status"],
                                            r["legacy_slug"], r["created_by"]))
        for lk in t["links"]:
            cur.execute(sp.LINK_INSERT_SQL, (r["id"], lk["kind"], lk["ref"],
                                             json.dumps(lk["meta"]), lk["role"], lk["mirror_of"]))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--commit", action="store_true", help="write (default: dry run)")
    ap.add_argument("--database-url", default=None)
    ap.add_argument("--owner", default=None, help="person whose personal space receives them "
                                                  "(default: the primary user)")
    ap.add_argument("--graphs-dir", type=Path, default=None,
                    help="graphify graphs (<slug>.json) → graph_repo links")
    ap.add_argument("--code-root", type=Path, default=None,
                    help="local code folders (<slug>/) → code_path links")
    ap.add_argument("--show-names", action="store_true", help="also print project names")
    a = ap.parse_args(argv)
    import psycopg2
    try:
        conn = psycopg2.connect(dsn(a.database_url))
    except Exception as e:  # noqa: BLE001
        print(f"connection failed: {type(e).__name__}", file=sys.stderr)
        return 2
    try:
        with conn.cursor() as cur:
            if not a.commit:
                cur.execute("SET TRANSACTION READ ONLY")   # the dry run cannot write
            try:
                space_id, todo, skipped = plan(cur, a.owner, a.graphs_dir, a.code_root)
            except RuntimeError as e:
                print(f"refused: {e}", file=sys.stderr)
                return 1
            print(f"target space: {space_id}")
            print(f"to copy: {len(todo)}   already there / skipped: {len(skipped)}")
            for t in todo:
                kinds = sorted({lk["kind"] for lk in t["links"]})
                name = f"  «{t['row']['name']}»" if a.show_names else ""
                print(f"  + {t['row']['slug']}{name}  [{', '.join(kinds)}]")
            for slug, why in skipped:
                print(f"  = {slug}  ({why})")
            if not todo:
                print("nothing to do")
                return 0
            if not a.commit:
                print("DRY RUN: nothing written (re-run with --commit)")
                conn.rollback()
                return 0
            apply(cur, todo)
        conn.commit()
        print(f"done: {len(todo)} project(s) copied into {space_id}")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
