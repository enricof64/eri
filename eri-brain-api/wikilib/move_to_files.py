# SPDX-License-Identifier: MPL-2.0
"""Move one wiki from the old vault folder into the ERI Files wiki space (SPEC 1001.10 step 2, slice W2).

    python -m wikilib.move_to_files --space personal:alice --wiki kitchen            # dry run (default)
    python -m wikilib.move_to_files --space personal:alice --wiki kitchen --apply
    python -m wikilib.move_to_files --space personal:alice --wiki kitchen --rollback [--copy-back | --force]

Order: copy every file (pages, `.trash`, `_assets`, `_templates`, views) -> read each back and compare SHA-256 of the BYTES
(never the etag) -> refuse if a target exists with other content -> flip the record in the wiki's index row -> a second
pass copies what changed in the old folder between the copy and the flip. Idempotent: a rerun skips identical files. The old
folder is never deleted (it stays 30 days as the rollback copy; a tombstone file says where the wiki went).

Rollback refuses while Files holds changes made since the move (`--copy-back` brings them back into the old folder first,
`--force` drops them). A wiki of a project lives under `Projects/<project-slug>/<wiki>`: pass `--project-slug`.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .files_vault import FilesClient, FilesVault
from .stores import KIND_FILES, TOMBSTONE, record_of, with_record
from .vault import SLUG_RE, VaultError, wiki_dir

SPACE_FILE = ".eri-space.json"
SPACE_PURPOSE = {"schema": 1, "purpose": "wiki"}
_PSLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,47}$")


def _h(b: Optional[bytes]) -> str:
    return "" if b is None else hashlib.sha256(b).hexdigest()


@dataclass
class Report:
    wiki: str = ""
    applied: bool = False
    files: int = 0
    copied: List[str] = field(default_factory=list)
    skipped: List[str] = field(default_factory=list)        # identical already
    conflicts: List[str] = field(default_factory=list)      # target exists with other content: nothing is flipped
    late: List[str] = field(default_factory=list)           # changed in the old folder after the first copy
    drift: List[str] = field(default_factory=list)          # rollback: differs between Files and the old folder
    flipped: bool = False
    note: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return {k: getattr(self, k) for k in self.__dataclass_fields__}


def _get(vault, rel: str) -> Optional[bytes]:
    """The bytes of any file (MemVault keeps text files apart from blobs; FsVault and FilesVault read both)."""
    b = vault.read_bytes(rel)
    if b is None:
        t = vault.read(rel)
        b = None if t is None else t[0].encode("utf-8")
    return b


def _ensure_space_file(client: FilesClient) -> None:
    if client.get(SPACE_FILE) is None:
        client.put(SPACE_FILE, (json.dumps(SPACE_PURPOSE) + "\n").encode())


def _copy_pass(src, dst, paths: List[str], rep: Report, *, check_conflicts: bool) -> None:
    for p in paths:
        data = _get(src, p)
        if data is None:
            continue
        have = _get(dst, p)
        if have is not None and _h(have) == _h(data):
            rep.skipped.append(p)
            continue
        if have is not None and check_conflicts:
            rep.conflicts.append(p)
            continue
        dst.write_bytes(p, data)
        if _h(_get(dst, p)) != _h(data):
            raise VaultError(502, "wiki.verify_failed", f"read-back differs for {p}")
        rep.copied.append(p)


def move_wiki(*, space: str, slug: str, src, make_dst, index, apply: bool = False, project_slug: str = "",
              files_space: str = "wiki", clock=lambda: 0) -> Report:
    """`src` = the old vault, `make_dst(base_dir) -> (FilesVault, FilesClient)`, `index` = the wiki index."""
    d = wiki_dir(space, slug)
    rep = Report(wiki=f"{space}/{slug}", applied=apply)
    w = index.get_wiki(space, slug)
    if w is None:
        raise VaultError(404, "wiki.not_found", "no such wiki in the index")
    if record_of(w):
        rep.note = "already in Files"
        return rep
    if w.get("project_id") and not project_slug:
        raise VaultError(422, "wiki.needs_project_slug", "a project wiki goes under Projects/<slug>: pass --project-slug")
    if project_slug and not _PSLUG.match(project_slug):
        raise VaultError(422, "wiki.bad_slug", "project slug: a-z, 0-9 and '-'")
    base = f"Projects/{project_slug}" if project_slug else ""
    dst, client = make_dst(base)
    paths = [p for p in src.listing(d)]
    rep.files = len(paths)
    if not apply:
        existing = [p for p in paths if _get(dst, p) is not None]
        rep.note = f"dry run: {len(paths)} files, {len(existing)} already in Files"
        return rep
    _ensure_space_file(client)
    _copy_pass(src, dst, paths, rep, check_conflicts=True)
    if rep.conflicts:
        rep.note = "refused: targets exist with other content"
        return rep
    rec = {"kind": KIND_FILES, "files_space": files_space, "dir": base, "moved_at": clock(),
           "item_uid": client.folder_uid(f"{base}/{slug}" if base else slug) or ""}   # grants are matched on this id, never on a name
    index.put_wiki(with_record(w, rec))
    rep.flipped = True
    # the CLI cannot take the server's write lock: re-copy what the server wrote to the old folder in between
    for p in src.listing(d):
        data = _get(src, p)
        if data is not None and _h(_get(dst, p)) != _h(data):
            dst.write_bytes(p, data)
            rep.late.append(p)
    try:
        src.write(f"{d}/{TOMBSTONE}", json.dumps({"moved_to": "files", "space": files_space, "dir": base}) + "\n")
    except VaultError:
        pass
    rep.note = "moved"
    return rep


def rollback_wiki(*, space: str, slug: str, src, make_dst, index, copy_back: bool = False, force: bool = False) -> Report:
    d = wiki_dir(space, slug)
    rep = Report(wiki=f"{space}/{slug}", applied=True)
    w = index.get_wiki(space, slug)
    rec = record_of(w)
    if rec is None:
        rep.note = "not in Files"
        return rep
    dst, _client = make_dst(rec.get("dir") or "")
    in_files = [p for p in dst.listing(d) if not p.endswith("/" + TOMBSTONE)]
    old = set(src.listing(d))
    for p in sorted(set(in_files) | old):
        if p.endswith("/" + TOMBSTONE):
            continue
        a, b = _get(src, p), _get(dst, p)
        if _h(a) != _h(b):
            rep.drift.append(p)
    if rep.drift and not (copy_back or force):
        rep.note = "refused: Files changed since the move (use --copy-back to keep them, --force to drop them)"
        return rep
    if rep.drift and copy_back:
        for p in rep.drift:
            data = _get(dst, p)
            if data is not None:
                src.write_bytes(p, data)
                rep.copied.append(p)
    index.put_wiki(with_record(w, None))
    rep.flipped = True
    rep.note = "back on the old vault"
    return rep


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="wikilib.move_to_files", description=__doc__.split("\n")[0])
    ap.add_argument("--space", required=True)
    ap.add_argument("--wiki", required=True)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--rollback", action="store_true")
    ap.add_argument("--copy-back", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--project-slug", default="")
    a = ap.parse_args(argv)
    if not SLUG_RE.match(a.wiki):
        print("bad wiki slug", file=sys.stderr)
        return 2
    import os
    import time
    from .index import PgWikiIndex
    from .vault import FsVault
    from brain_api.store import get_pg_conn                 # the same connection helper the server uses
    url, token, fspace = (os.getenv("WIKI_FILES_URL", ""), os.getenv("WIKI_FILES_TOKEN", ""),
                          os.getenv("WIKI_FILES_SPACE", "wiki"))
    if not url or not token:
        print("set WIKI_FILES_URL and WIKI_FILES_TOKEN (the owner's Files session)", file=sys.stderr)
        return 2
    index, src = PgWikiIndex(get_pg_conn), FsVault(os.getenv("WIKI_ROOT", "/data/wiki"))

    def make_dst(base: str):
        c = FilesClient(url, token, fspace)
        return FilesVault(c, base_dir=base), c

    try:
        if a.rollback:
            rep = rollback_wiki(space=a.space, slug=a.wiki, src=src, make_dst=make_dst, index=index,
                                copy_back=a.copy_back, force=a.force)
        else:
            rep = move_wiki(space=a.space, slug=a.wiki, src=src, make_dst=make_dst, index=index, apply=a.apply,
                            project_slug=a.project_slug, files_space=fspace, clock=lambda: int(time.time()))
    except VaultError as e:
        print(f"{e.code}: {e.message}", file=sys.stderr)
        return 1
    print(json.dumps(rep.as_dict(), indent=2))
    return 1 if rep.conflicts or (a.rollback and not rep.flipped) else 0


if __name__ == "__main__":
    sys.exit(main())
