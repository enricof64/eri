# SPDX-License-Identifier: MPL-2.0
"""The notes providers ERI knows, and what each one can do (SPEC §989).

ERI Note (the apps, the dashboard, the tools) speaks `/v1/notes/*` and nothing else; WHERE a person's
notes are is a provider chosen in configuration. A provider is one of:

- `internal`: ERI's own store (eri-brain-api, `notes_store.py`): the default, needs no other service;
- `nextcloud`: Nextcloud's Notes app (`notes.py`). Shown as «Nextcloud Notes»; the stored slug stays
  `nextcloud` because it is in every person's record and in the migration;
- `webdav-markdown`: `.md` files in a WebDAV folder. NOT available (see below).

The routes in `notes.py` and `notes_internal.py` are the two implementations of the contract
(`tests/test_notes_contract.py` runs every one of them); this module is the table the status route,
the Settings page and the tools read, so nothing outside it has to know a provider's name. What a
provider cannot do is a FLAG here, carried by `GET /v1/notes/status` for the apps to read (none does yet), and a route
answers in words instead of failing on it.

**Why `webdav-markdown` is declared and not built (SPEC §784.2b, still true).** The contract says a note
missing from the list was deleted, and a phone then deletes it. A folder that Obsidian, Syncthing or a
git client rewrites underneath can drop files between two syncs and every phone would throw its notes
away: exactly what §246.3 exists to prevent. It also needs the file layer (`FileStore`), which is being
built apart. What exists instead, and is safe: Markdown export/import (`notes_markdown.py`) and the
one-way mirror job, so a person can have a vault without their notes living in it.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass(frozen=True)
class NotesCapabilities:
    trash: bool = True              # deleted notes wait in a trash and can come back under the same id
    images: bool = True             # pictures pasted or taken in a note
    drawings: bool = True           # ink + its PNG
    folders: bool = True            # categories (a folder tree)
    work_spaces: bool = True        # can hold the note folders of a work space's projects
    rag: bool = True                # the notes reach the Brain's search (the ingest knows this provider)
    nobrain: str = "folder"         # how a note is kept out of the Brain: `folder` (a folder called nobrain),
                                    # `tag` (a Nextcloud system tag), `marker` (a `.nobrain` file) or `none`

    def to_json(self) -> Dict[str, Any]:
        return dict(self.__dict__)


@dataclass(frozen=True)
class NotesProvider:
    slug: str                       # what is stored (`brain_notes_backend.backend`), public API, never renamed
    label: str                      # what a person reads
    capabilities: NotesCapabilities = field(default_factory=NotesCapabilities)
    available: bool = True
    why_not: str = ""               # when not available: the reason in words
    needs: str = ""                 # what it takes, for the Settings page

    def to_json(self) -> Dict[str, Any]:
        return {"slug": self.slug, "label": self.label, "available": self.available, "why_not": self.why_not,
                "needs": self.needs, "capabilities": self.capabilities.to_json()}


PROVIDERS: Dict[str, NotesProvider] = {p.slug: p for p in (
    NotesProvider("internal", "ERI (built-in)", NotesCapabilities(), needs="nothing: it is ERI's own store"),
    NotesProvider("nextcloud", "Nextcloud Notes", NotesCapabilities(nobrain="tag"),
                  needs="a Nextcloud account with the Notes app, linked in Settings"),
    NotesProvider("files", "ERI Files (Markdown files)", NotesCapabilities(work_spaces=False, rag=False, nobrain="folder"),
                  needs="a notes space in ERI Files; chosen only by `assist.notes_migrate --to files`, never on first use"),
    NotesProvider("webdav-markdown", "Markdown folder (WebDAV)",
                  NotesCapabilities(trash=False, drawings=False, nobrain="marker"), available=False,
                  why_not="a live Markdown folder cannot keep the notes contract safe (a re-sync that drops files "
                          "would delete the notes on every phone); use the Markdown export or the mirror",
                  needs="the file layer (FileStore) and a decision on how to stay safe against external edits"),
)}

#: names people (and older settings) use for a stored slug
ALIASES = {"nextcloud-notes": "nextcloud", "nextcloud_notes": "nextcloud", "eri": "internal", "native": "internal"}


def canonical(name: Optional[str]) -> Optional[str]:
    """The stored slug for what a person typed, or None when empty. Unknown names come back as typed
    (lower-cased) so the caller can say «unknown provider»."""
    n = (name or "").strip().lower()
    if not n or n == "auto":
        return None
    return ALIASES.get(n, n)


def get(slug: Optional[str]) -> Optional[NotesProvider]:
    return PROVIDERS.get(canonical(slug) or "")


def listing() -> List[Dict[str, Any]]:
    return [p.to_json() for p in PROVIDERS.values()]


def describe(slug: Optional[str]) -> Dict[str, Any]:
    """The additive part of `GET /v1/notes/status`: which provider, what it can do, what else exists."""
    p = get(slug)
    return {"provider": {"slug": p.slug, "label": p.label} if p else None,
            "capabilities": p.capabilities.to_json() if p else None,
            "providers": listing()}
