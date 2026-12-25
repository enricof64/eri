# SPDX-License-Identifier: MPL-2.0
"""Move a person's notes from ERI's own store to ERI Files (SPEC 1001, slice N2).

    docker exec brain-assist python -m assist.notes_migrate --user alice --to files            # dry run
    docker exec brain-assist python -m assist.notes_migrate --user alice --to files --apply
    docker exec brain-assist python -m assist.notes_migrate --user alice --to files --apply --archive-old

Every live note becomes `<Category>/<Title>.md` in the person's notes space, with front matter and `eri_id` = the id the phones already
know (nothing is renumbered, so no phone drops a note), its pictures and drawings under `_attachments/<id>/`.

- **Dry run by default.** It reads everything, lists what it would do, writes nothing.
- **Idempotent, keyed by `eri_id`.** A note whose id already is in the space is left alone (reported `already`; `differs` when the
  text is not the same, never overwritten). Files never overwrite.
- **A space that is not empty.** The space may already hold a COPY of the old notes folder (files with no `eri_id`). A note is matched to
  such a file by the same path and the same text, or by the same text alone when exactly one file has it: the file is ADOPTED (it gets the
  front matter, in place, no twin; `adopted`). A different text under the same path is never touched: the note is created next to it
  with `-2` (`path_taken`). A file nobody claims stays as it is (`unclaimed`, listed).
- **Ids stay unique.** The space's `next_id` is moved past the highest id, so a new note never reuses one.
- **The record switches last, only with no errors** (`notes_backend.record(..., force=True)`), after which `/v1/notes` answers from the
  files. The old rows stay where they are (kept, listed nowhere the apps look). `--archive-old` archives them (out of every list, the RAG
  feed and the quota); do it only once the Brain's own feed reads the notes space, because the old feed stops carrying them.
- The internal trash is not copied.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, List

from . import notes_backend, notes_files as nf, notes_internal as ni, notes_markdown as md, share_eri
from .auth import Principal
from .errors import ApiError


def _principal(user: str) -> Principal:
    return Principal(user_id=user, scopes=(user,), token_name="notes-migrate", declared_scope=user, writable=(user,))


async def _j(r) -> Any:
    if r.status_code >= 300:
        try:
            code = (r.json().get("error") or {}).get("code")
        except ValueError:
            code = None
        raise ApiError(502 if r.status_code >= 500 else r.status_code, code or "notes.provider_error",
                       f"the notes store answered HTTP {r.status_code}")
    return r.json()


def _h(text: str) -> str:
    return hashlib.sha256(text.strip().encode("utf-8")).hexdigest()


def _report(apply: bool) -> Dict[str, Any]:
    return {"direction": "internal->files", "apply": apply, "notes": 0, "created": 0, "adopted": 0, "already": 0, "differs": [],
            "path_taken": [], "files": 0, "files_skipped": [], "unclaimed": [], "archived": 0, "errors": [], "switched": False}


async def run(user: str, *, apply: bool, log=print, archive_old: bool = False) -> Dict[str, Any]:
    if not nf.configured():
        raise SystemExit("ERI Files is not set up for brain-assist (NOTES_FILES_URL or SHARE_FILES_URL)")
    ch = await notes_backend.choice(user, fresh=True)
    if ch is None or not ch.get("personal", True):
        raise SystemExit(f"{user}: the notes store is unavailable or this profile has no notes")
    if ch.get("backend") == "files":
        raise SystemExit(f"{user}: the notes are already in files")
    if ch.get("backend") != "internal":
        raise SystemExit(f"{user}: the notes are in {ch.get('backend') or 'no store yet'}: move them to ERI's own store first")
    rep = _report(apply)
    try:
        svc = await nf.open_service(_principal(user))
    except (nf.NoteError, share_eri.ShareError) as e:
        raise SystemExit(f"{user}: no notes space to move into ({getattr(e, 'message', e)})")
    mine = [n for n in (await _j(await ni.call("GET", "", user))).get("notes", []) if isinstance(n, dict) and "content" in n]
    await svc.scan()
    have = svc.ix.rows
    unlinked: List[Dict[str, Any]] = list(svc.ix.unlinked)
    # the text hash of each file that has no `eri_id`, read once
    for i, u in enumerate(unlinked):
        try:
            raw = await svc.io.read(str(u["item"]["id"]))
            _front, body = md.parse_note(raw.decode("utf-8", "replace"))
            u["body_hash"], u["front"] = _h(body), _front
        except Exception:  # noqa: BLE001
            u["body_hash"], u["front"] = "", {}
    by_text: Dict[str, List[int]] = {}
    for i, u in enumerate(unlinked):
        by_text.setdefault(u["body_hash"], []).append(i)
    claimed: set = set()
    top = max((int(n["id"]) for n in mine), default=0)
    for n in sorted(mine, key=lambda x: int(x["id"])):
        nid = int(n["id"])
        rep["notes"] += 1
        try:
            if nid in have:
                same = have[nid].content.strip() == str(n.get("content") or "").strip()
                rep["already"] += 1
                if not same:
                    rep["differs"].append(nid)
                await _copy_files(svc, user, nid, rep, apply, log)
                continue
            row = nf.Row(id=nid, uid="", path=[], etag="", title=str(n.get("title") or "") or nf.derive_title(str(n.get("content") or "")),
                         content=str(n.get("content") or ""), category=str(n.get("category") or ""), favorite=bool(n.get("favorite")),
                         modified=int(n.get("modified") or 0), updated=int(n.get("modified") or 0))
            want = svc._target(row, unlinked=False)                 # the name it would have if no loose file were in the way
            match = None
            for i, u in enumerate(unlinked):                # (1) the same path with the same text
                if i not in claimed and "/".join(u["path"]).casefold() == "/".join(want).casefold() and u["body_hash"] == _h(row.content):
                    match = i
                    break
            if match is None:                               # (2) the same text, and only one file has it
                cand = [i for i in by_text.get(_h(row.content), []) if i not in claimed]
                if len(cand) == 1 and row.content.strip():
                    match = cand[0]
            if match is not None:
                claimed.add(match)
                rep["adopted"] += 1
                log(f"  = #{nid} {row.title!r}: adopts {'/'.join(unlinked[match]['path'])}")
                if apply:
                    u = unlinked[match]
                    row.uid, row.path, row.etag = str(u["item"]["id"]), list(u["path"]), str(u["item"].get("etag") or "")
                    data = nf.render(row.asdict() | {"id": nid})
                    item = await svc.io.put(row.path, data, if_match=row.etag)
                    row.etag = str(item.get("etag") or row.etag)
                    svc.ix.rows[nid] = row
            else:
                if svc._target(row) != want:
                    rep["path_taken"].append(nid)
                rep["created"] += 1
                log(f"  + #{nid} {row.title!r} -> {'/'.join(want)}")
                if apply:
                    await _create(svc, row)
            await _copy_files(svc, user, nid, rep, apply, log)
        except (nf.NoteError, nf.FilesErr, ApiError) as e:
            rep["errors"].append({"note": nid, "error": getattr(e, "code", None) or str(e)[:120]})
    rep["unclaimed"] = ["/".join(u["path"]) for i, u in enumerate(unlinked) if i not in claimed]
    if apply and not rep["errors"]:
        await svc.io.put([nf.STATE_FILE], json.dumps({"next_id": max(top + 1, svc.ix.next_id)}).encode())
        await notes_backend.record(user, "files", force=True)
        rep["switched"] = True
        if archive_old:
            for n in mine:
                r = await ni.call("POST", f"/{int(n['id'])}/migrated", user, json={"archive": True})
                if r.status_code == 200:
                    rep["archived"] += 1
    return rep


async def _create(svc: "nf.Service", row: "nf.Row") -> None:
    """A new file for `row`, keeping its id. A name that is taken gets `-2`, `-3`, ... (the title stays what it was)."""
    svc.ix.next_id = max(svc.ix.next_id, row.id + 1)
    await svc._write(row, create=True)


async def _copy_files(svc: "nf.Service", user: str, nid: int, rep: Dict[str, Any], apply: bool, log) -> None:
    files = (await _j(await ni.call("GET", f"/{nid}/files", user))).get("files", [])
    rep["files"] += len(files)
    if not apply:
        return
    for f in files:
        r = await ni.call("GET", f"/{nid}/file", user, params={"name": f["name"]}, timeout=60.0)
        if r.status_code != 200:
            rep["files_skipped"].append({"note": nid, "file": f["name"], "why": f"HTTP {r.status_code}"})
            continue
        await svc.io.mkdirs([nf.ATTACH_DIR, str(nid)])
        try:
            await svc.io.put([nf.ATTACH_DIR, str(nid), f["name"]], r.content, create_only=True)
        except nf.FilesErr as e:
            if e.code not in ("precondition", "exists", "conflict"):
                rep["files_skipped"].append({"note": nid, "file": f["name"], "why": e.code})
