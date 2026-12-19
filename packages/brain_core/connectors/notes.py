# SPDX-License-Identifier: MPL-2.0
"""Notes (ERI Note) — where a person's notes live. Not a document source: nothing is ingested from here.

ERI Note is the same app whatever is behind it; this connector only says which provider holds a person's
notes (SPEC §989):

- empty / `auto` (default): Nextcloud Notes for a person who linked Nextcloud, ERI's own store otherwise;
- `internal`: ERI's own store, no other service needed;
- `nextcloud` (also written `nextcloud-notes`): Nextcloud's Notes app.

It is read ONCE, when a person first opens ERI Note: after that the choice is recorded and a change here
never moves their notes (a switch that guessed wrong would show every phone an empty list, and the
contract says an empty list means «delete»). To move notes later: Settings → ERI Note → Move notes, or
`python -m assist.notes_migrate` (dry run first, reversible).
"""

from .base import Connection, Connector, DocRef, Document, SCOPE_PER_USER, field

CHOICES = ("", "auto", "internal", "nextcloud", "nextcloud-notes")


class Notes(Connector):
    key = "notes"
    label = "Notes (ERI Note)"
    icon = "✎"
    category = "note"
    scope = SCOPE_PER_USER
    summary = ("Where your notes live: in ERI's own store (no other service) or in Nextcloud Notes. "
               "Chosen once; moving them later is the migration, which is reversible.")
    docs = "https://github.com/enricof64/eri/blob/main/docs/operate/providers.md"
    unlocks = "ERI Note in the apps and on the web: where its notes are kept."
    order = 301

    fields = [
        field("backend", "Store", "text", placeholder="auto",
              help="auto (default), internal (ERI's own store) or nextcloud (Nextcloud Notes). "
                   "It counts the first time ERI Note is opened; after that, notes move with the migration."),
    ]
    consumers = ["brain-assist"]

    def problems(self, cfg: dict) -> list:
        b = str((cfg or {}).get("backend") or "").strip().lower()
        if b == "webdav-markdown":
            return ["Store: a live Markdown folder is not available (use the Markdown export or the mirror)"]
        return [] if b in CHOICES else ["Store: auto, internal or nextcloud"]

    async def list(self, conn: Connection) -> list:
        raise NotImplementedError("notes: no ingest, only the choice of the notes store")

    async def fetch(self, conn: Connection, ref: DocRef) -> Document:
        raise NotImplementedError("notes: no ingest, only the choice of the notes store")
