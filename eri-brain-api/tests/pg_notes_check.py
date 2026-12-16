#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""ERI Note's own store (SPEC §243) against REAL Postgres, through PgNoteStore.
Run by the migration rehearsal on a throwaway copy of the production schema:

    REHEARSAL_CHECK='docker run --rm --memory 1g --network container:$REHEARSAL_CONTAINER \\
        -v "$PWD":/src -w /src -e DSN="$REHEARSAL_DSN_INNER" --entrypoint python \\
        <the eri-brain-api image> eri-brain-api/tests/pg_notes_check.py' \\
    scripts/db-migration-rehearsal.sh 0014_notes

What it proves beyond the offline suite (which runs the same NoteService over
MemoryNoteStore): the SQL of every store method, the 0014 tables and the
start-up mirror, the compare-and-swap of an update, the cascade that takes a
note's files with it, the per-owner quota query and the idempotent import.
It refuses to run unless the database is called `rehearsal`. Fictional data only.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
for p in (HERE.parent, HERE.parent.parent / "packages"):
    sys.path.insert(0, str(p))

import psycopg2  # noqa: E402

import notes_store as ns  # noqa: E402

DSN = os.environ["DSN"]
PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 32
INK = b'{"format":"eri-ink","version":1,"strokes":[]}'


def conn():
    return psycopg2.connect(DSN)


def must(cond, what):
    if not cond:
        print(f"FAIL: {what}")
        sys.exit(1)
    print(f"ok: {what}")


def main():
    c = conn()
    with c.cursor() as cur:
        cur.execute("SELECT current_database()")
        if cur.fetchone()[0] != "rehearsal":
            print("refusing: not the rehearsal database")
            sys.exit(2)
    c.close()
    must(ns.ensure_notes_tables(conn) in ("present", "applied"), "schema 0014 present")
    must(ns.ensure_notes_tables(conn) == "present", "start-up mirror is idempotent")
    clock = {"t": 1_800_000_000}
    svc = ns.NoteService(ns.PgNoteStore(conn), lambda: clock["t"])
    with conn() as c, c.cursor() as cur:
        cur.execute("DELETE FROM brain_notes WHERE owner IN ('pgalice','pgbob')")
        cur.execute("DELETE FROM brain_notes_backend WHERE user_id IN ('pgalice','pgbob')")

    a = svc.create("pgalice", {"content": "Plan\nthe trip", "category": "Travel", "favorite": True})
    b = svc.create("pgbob", {"content": "Bob\nonly"})
    must(isinstance(a["id"], int) and a["id"] != b["id"], "ids are integers and unique")
    must([n["id"] for n in svc.list("pgalice")["notes"]] == [a["id"]], "a person lists only their own notes")
    for call in (lambda: svc.get("pgbob", str(a["id"])), lambda: svc.update("pgbob", str(a["id"]), {"content": "x"}),
                 lambda: svc.delete("pgbob", str(a["id"]))):
        try:
            call()
            must(False, "another person's note id is a 404")
        except ns.NoteError as e:
            must(e.status == 404, "another person's note id is a 404")
    clock["t"] += 5
    u = svc.update("pgalice", str(a["id"]), {"content": "Plan\nv2"}, a["etag"])
    must(u["etag"] != a["etag"], "an update moves the etag")
    try:
        svc.update("pgalice", str(a["id"]), {"content": "late"}, a["etag"])
        must(False, "a stale If-Match is a 412")
    except ns.NoteError as e:
        must(e.status == 412 and e.extra["note"]["content"] == "Plan\nv2", "a stale If-Match is a 412 with the current note")
    must(svc.list("pgalice", if_none_match=svc.list("pgalice")["etag"]) is None, "an unchanged list is a 304")

    img = svc.add_image("pgalice", str(a["id"]), "image/png", PNG)
    dr = svc.save_drawing("pgalice", str(a["id"]), PNG, INK)
    must(svc.get_image("pgalice", str(a["id"]), img["path"].split("/", 1)[1])[1] == PNG, "an image round-trips (bytea)")
    must(len(svc.attachments("pgalice", str(a["id"]))["files"]) == 3, "files listed")
    must(svc.store.att_usage("pgalice") == 3 * 0 + len(PNG) * 2 + len(INK), "the quota query sums the owner's bytes")
    must(svc.store.att_usage("pgbob") == 0, "…and only the owner's")

    svc.delete("pgalice", str(a["id"]))
    t = svc.trash("pgalice", 30)
    must(len(t["items"]) == 1 and svc.list("pgalice")["notes"] == [], "a deleted note is in the trash, not the list")
    svc.restore("pgalice", t["items"][0]["id"], 30)
    must(svc.get("pgalice", str(a["id"]))["content"] == "Plan\nv2", "restore keeps the id and the text")
    must(len(svc.attachments("pgalice", str(a["id"]))["files"]) == 3, "the files followed the note")
    svc.delete("pgalice", str(a["id"]))
    must(svc.empty_trash("pgalice") == {"purged": 1}, "empty trash purges")
    with conn() as c, c.cursor() as cur:
        cur.execute("SELECT count(*) FROM brain_note_files WHERE note_id=%s", (a["id"],))
        must(cur.fetchone()[0] == 0, "the cascade took the files with the note")

    imp = svc.import_note("pgalice", {"source_ref": "nextcloud:7", "content": "Copied\nfrom NC"})
    must(imp["created"] and not svc.import_note("pgalice", {"source_ref": "nextcloud:7", "content": "x"})["created"],
         "import is idempotent (unique source_ref per owner)")
    must(svc.import_note("pgbob", {"source_ref": "nextcloud:7", "content": "Bob\ncopy"})["created"],
         "…and per owner")
    svc.migrate_mark("pgalice", str(imp["note"]["id"]), target="9", archive=True)
    must(svc.list("pgalice")["notes"] == [] and svc.feed("pgalice")["notes"] == [], "an archived note is gone from list and feed")
    must(svc.store.count("pgalice") == 0, "…and from the count")

    must(svc.store.choice_set("pgalice", "internal", 1, only_if_absent=True)["backend"] == "internal", "choice written")
    must(svc.store.choice_set("pgalice", "nextcloud", 2, only_if_absent=True)["backend"] == "internal", "first write wins")
    must(svc.store.choice_set("pgalice", "nextcloud", 3, only_if_absent=False)["backend"] == "nextcloud", "forced switch")
    with conn() as c, c.cursor() as cur:
        cur.execute("DELETE FROM brain_notes WHERE owner IN ('pgalice','pgbob')")
        cur.execute("DELETE FROM brain_notes_backend WHERE user_id IN ('pgalice','pgbob')")
    print("pg_notes_check: all ok")


if __name__ == "__main__":
    main()
