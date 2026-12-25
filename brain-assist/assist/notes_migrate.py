# SPDX-License-Identifier: MPL-2.0
"""Move a person's notes between Nextcloud Notes and ERI's own store (SPEC §243).

    docker exec brain-assist python -m assist.notes_migrate --user alice --to internal            # dry run
    docker exec brain-assist python -m assist.notes_migrate --user alice --to internal --apply
    docker exec brain-assist python -m assist.notes_migrate --user alice --to nextcloud --apply

A person's notes are in ONE store, recorded on first use (`notes_backend`). It
changes only here, and only at the end of a run that had no errors. Never
destructive:

- Nextcloud → internal: every Nextcloud note is copied (title, text, folder,
  favourite, modified time) with its images and drawings, then the record
  switches and, after the selector's cache has expired, a note changed or
  created on Nextcloud in between is copied again (an internal copy edited in
  the meantime is kept and reported as a conflict). Nextcloud is only
  read: the notes stay there (and keep being indexed from the Notes folder as
  ordinary files; the internal copies of notes that came from Nextcloud are
  left out of the RAG while the connector is linked and until somebody edits
  them here, so nothing is indexed twice and no edit goes unindexed). Nextcloud's own trash is not copied.
- internal → Nextcloud: every live note is created in Nextcloud with its files
  first (the internal notes stay listed, so a phone that syncs mid-run loses
  nothing); with no errors the record switches to Nextcloud; after the running
  server's cached choice has expired the internal copies are ARCHIVED (kept, but
  out of every list, the RAG feed and the quota), not deleted. A note edited or
  created on the internal side in between is copied again before it is archived.
  A run that stops after the switch is finished by running it again. The
  internal trash is left where it is.
- Idempotent and resumable. Nextcloud → internal keys each note by
  `nextcloud:<id>` (a second run adds only what is new). Internal → Nextcloud
  writes the new Nextcloud id on the internal note BEFORE copying its files,
  so an interrupted run resumes the same note instead of creating a twin; files
  never overwrite.
- Note ids change, and so do the `.attachments.<id>/` paths in the text: they are
  rewritten. Phones that still hold the old ids see those notes vanish from the
  list and the copies appear (the contract: a note not in the list was deleted):
  sync every phone first, and expect an edit made offline in between to land on
  a 404/412.
- Dry run by default: it reads everything and writes nothing.

The two directions are symmetric in what matters (copy first, switch only with no errors, never destroy,
resumable, a second run adds only what is new). What is NOT symmetric, on purpose, so nobody is surprised:
Nextcloud's own trash is not copied to the internal store; the internal copies are ARCHIVED (kept, out of every
list and of the Brain) after moving to Nextcloud, never deleted; Nextcloud is only read. Moving back and forth
therefore leaves the originals in place on the side you left, and a second move re-uses them
(`source_ref` / `migrated_to`) instead of making twins. Other providers are added by name in
`notes_providers.py`; this tool refuses one that is not available, and says why.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from typing import Any, Dict, List, Optional
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree as ET

from . import docstores, notes, notes_backend, notes_internal as ni, notes_providers
from .docstores import NextcloudConf
from .errors import ApiError

_NS = {"d": "DAV:"}
_PROPFIND = (b'<?xml version="1.0"?><d:propfind xmlns:d="DAV:"><d:prop><d:resourcetype/></d:prop></d:propfind>')


async def _j(r) -> Any:
    if r.status_code >= 300:
        try:
            d = r.json()
        except ValueError:
            d = {}
        raise RuntimeError((d.get("error") or {}).get("code") or f"HTTP {r.status_code}")
    return r.json()


async def _folder_files(conf: NextcloudConf, folder: str) -> List[str]:
    """File names in one Nextcloud folder ([] when it does not exist)."""
    r = await docstores._dav(conf, "PROPFIND", conf.dav(folder), headers={"Depth": "1"}, content=_PROPFIND)
    if r.status_code == 404:
        return []
    if r.status_code != 207:
        raise RuntimeError(f"PROPFIND HTTP {r.status_code}")
    base = conf.dav(folder).rstrip("/")
    names = []
    for resp in ET.fromstring(r.content).findall("d:response", _NS):
        href = unquote(urlsplit(resp.findtext("d:href", default="", namespaces=_NS)).path)
        if href.rstrip("/") == unquote(urlsplit(base).path).rstrip("/"):
            continue
        if resp.find("d:propstat/d:prop/d:resourcetype/d:collection", _NS) is not None:
            continue
        names.append(href.rstrip("/").rsplit("/", 1)[-1])
    return sorted(names)


def _report(direction: str, apply: bool) -> Dict[str, Any]:
    return {"direction": direction, "apply": apply, "notes": 0, "already_done": 0, "files": 0,
            "files_skipped": [], "errors": [], "switched": False}


async def _copy_to_internal(user: str, conf: NextcloudConf, n: Dict[str, Any], notes_path: str,
                            rep: Dict[str, Any], log, *, existing: Optional[int] = None) -> int:
    """Nextcloud note `n` (full) → the internal store: imported (idempotent) or, with `existing`,
    refreshed in place. Files never overwrite. Returns the internal id."""
    old = n["id"]
    folder = "/".join(x for x in (notes_path, str(n.get("category") or ""), f".attachments.{old}") if x)
    names = await _folder_files(conf, folder)
    rep["files"] += len(names)
    log(f"  + #{old} {n.get('title')!r}: {len(names)} file(s){' (again)' if existing else ''}")
    meta = {"title": n.get("title"), "category": n.get("category") or "", "favorite": bool(n.get("favorite")),
            "modified": n.get("modified")}
    if existing is None:
        imp = await _j(await ni.call("POST", "/import", user, json={
            "source_ref": f"nextcloud:{old}", "content": n.get("content", ""), **meta}))
        if not imp["created"]:
            rep["already_done"] += 1
        new, have = imp["note"]["id"], imp["note"]["content"]
    else:
        new, have = existing, None
    for name in names:
        g = await docstores._dav(conf, "GET", conf.dav(f"{folder}/{name}"))
        if g.status_code != 200:
            raise RuntimeError(f"{name}: HTTP {g.status_code}")
        p = await ni.call("PUT", f"/{new}/file", user, params={"name": name}, content=g.content)
        if p.status_code != 200:
            rep["files_skipped"].append({"note": old, "file": name,
                                         "why": (p.json().get("error") or {}).get("code", p.status_code)})
    content = str(n.get("content", "")).replace(f".attachments.{old}/", f".attachments.{new}/")
    if existing is not None:
        await _j(await ni.call("PUT", f"/{new}", user, json={"content": content, **meta}))
    elif content != have:
        await _j(await ni.call("PUT", f"/{new}/content", user, json={"content": content}))
    await _j(await ni.call("POST", f"/{new}/imported", user))         # from here on, edits are the person's
    return new


async def _full_nextcloud_list(conf: NextcloudConf) -> List[Dict[str, Any]]:
    r = await notes._nc(conf, "GET", "/notes")
    if r.status_code != 200:
        raise notes._provider_error(r)
    return [n for n in notes._json(r) if isinstance(n, dict) and "id" in n]


async def to_internal(user: str, conf: NextcloudConf, *, apply: bool, log=print,
                      settle_s: Optional[float] = None) -> Dict[str, Any]:
    """Copy, switch, wait out the selector's cache, then catch up: what changed on Nextcloud in
    between is copied again (unless the internal copy was edited meanwhile: kept, and reported)."""
    rep = _report("nextcloud->internal", apply)
    rep["recopied"], rep["conflicts"] = [], []
    notes_path, _ = await notes._notes_settings(conf)
    seen: Dict[Any, str] = {}
    for n in await _full_nextcloud_list(conf):
        rep["notes"] += 1
        try:
            if not apply:
                folder = "/".join(x for x in (notes_path, str(n.get("category") or ""), f".attachments.{n['id']}") if x)
                names = await _folder_files(conf, folder)
                rep["files"] += len(names)
                log(f"  ~ #{n['id']} {n.get('title')!r}: {len(names)} file(s)")
                continue
            await _copy_to_internal(user, conf, n, notes_path, rep, log)
            seen[n["id"]] = n.get("etag")
        except Exception as e:  # noqa: BLE001 - keep going, report at the end
            rep["errors"].append({"note": n["id"], "error": getattr(e, "code", None) or str(e)[:120]})
    if apply and not rep["errors"]:
        await notes_backend.record(user, "internal", force=True)
        rep["switched"] = True
        await asyncio.sleep(notes_backend.CHOICE_TTL_S + 5 if settle_s is None else settle_s)
        await _catch_up_internal(user, conf, notes_path, seen, rep, log)
    return rep


async def _catch_up_internal(user: str, conf: NextcloudConf, notes_path: str, seen: Dict[Any, str],
                             rep: Dict[str, Any], log) -> None:
    state = {st["source_ref"]: st for st in (await _j(await ni.call("GET", "/migration", user)))["notes"]}
    for n in await _full_nextcloud_list(conf):
        st = state.get(f"nextcloud:{n['id']}")
        try:
            if st is None:                                              # created on Nextcloud meanwhile
                rep["notes"] += 1
                await _copy_to_internal(user, conf, n, notes_path, rep, log)
            elif n["id"] in seen and n.get("etag") != seen[n["id"]]:    # edited on Nextcloud meanwhile
                if st["edited"]:
                    rep["conflicts"].append({"note": n["id"], "kept": "the internal version"})
                else:
                    await _copy_to_internal(user, conf, n, notes_path, rep, log, existing=st["id"])
                    rep["recopied"].append(n["id"])
        except Exception as e:  # noqa: BLE001
            rep["errors"].append({"note": n["id"], "error": getattr(e, "code", None) or str(e)[:120]})


async def _copy_files(user: str, conf: NextcloudConf, iid: int, note: Dict[str, Any], files: List[Dict[str, Any]],
                      target: str, *, resend_text: bool = False) -> None:
    """Files and text of internal note `iid` into Nextcloud note `target` (idempotent: files never overwrite)."""
    nid = int(target)
    if files:
        folder = await notes._note_dir(conf, nid) + f"/.attachments.{nid}"
        await docstores.make_folders(conf, folder, folder.split("/"))
        for f in files:
            g = await ni.call("GET", f"/{iid}/file", user, params={"name": f["name"]}, timeout=60.0)
            if g.status_code != 200:
                raise RuntimeError(f"{f['name']}: HTTP {g.status_code}")
            await notes._put_exclusive(conf, f"{folder}/{f['name']}", g.content, f["mime"])
    content = note["content"].replace(f".attachments.{iid}/", f".attachments.{nid}/")
    if content != note["content"] or resend_text:
        r = await notes._nc(conf, "PUT", f"/notes/{nid}", json={"content": content})
        if r.status_code != 200:
            raise RuntimeError(f"Nextcloud answered HTTP {r.status_code} on the text")


async def _copy_one(user: str, conf: NextcloudConf, st: Dict[str, Any], rep: Dict[str, Any],
                    copied: Dict[int, str], log) -> str:
    """Internal note `st` → Nextcloud (created or resumed); returns the Nextcloud id."""
    iid = st["id"]
    note = await _j(await ni.call("GET", f"/{iid}", user))
    files = (await _j(await ni.call("GET", f"/{iid}/files", user)))["files"]
    rep["files"] += len(files)
    log(f"  + #{iid} {note['title']!r}: {len(files)} file(s){' (resuming)' if st.get('migrated_to') else ''}")
    target = st.get("migrated_to")
    if target:
        rep["already_done"] += 1
    else:
        r = await notes._nc(conf, "POST", "/notes", json={
            "title": note["title"], "content": note["content"], "category": note["category"],
            "favorite": note["favorite"], "modified": note["modified"]})
        if r.status_code not in (200, 201):
            raise RuntimeError(f"Nextcloud answered HTTP {r.status_code}")
        target = str(notes._json(r)["id"])
        # remembered BEFORE the files go over: a rerun resumes this note instead of making a twin
        await _j(await ni.call("POST", f"/{iid}/migrated", user, json={"target": target, "archive": False}))
    await _copy_files(user, conf, iid, note, files, target)
    copied[iid] = note["etag"]
    return target


async def _finish_to_nextcloud(user: str, conf: NextcloudConf, rep: Dict[str, Any],
                               copied: Dict[int, str], log) -> None:
    """The person is on Nextcloud now: bring over what changed or arrived meanwhile, then archive."""
    for st in (await _j(await ni.call("GET", "/migration", user)))["notes"]:
        iid = st["id"]
        try:
            if not st.get("migrated_to"):
                rep["notes"] += 1
                target = await _copy_one(user, conf, st, rep, copied, log)   # written on the internal side meanwhile
            else:
                target = st["migrated_to"]
                note = await _j(await ni.call("GET", f"/{iid}", user))
                if iid in copied and copied[iid] != note["etag"]:      # edited on a phone after it was copied
                    files = (await _j(await ni.call("GET", f"/{iid}/files", user)))["files"]
                    await _copy_files(user, conf, iid, note, files, target, resend_text=True)
                    rep["recopied"].append(iid)
            await _j(await ni.call("POST", f"/{iid}/migrated", user, json={"target": target, "archive": True}))
        except Exception as e:  # noqa: BLE001
            rep["errors"].append({"note": iid, "error": getattr(e, "code", None) or str(e)[:120]})


async def to_nextcloud(user: str, conf: NextcloudConf, *, apply: bool, log=print,
                       settle_s: Optional[float] = None) -> Dict[str, Any]:
    """Copy, THEN switch, then archive. The internal notes stay listed until the record says
    Nextcloud (a phone that syncs mid-run must not see its notes disappear), and the archive waits for
    the running server's cached choice to expire."""
    rep = _report("internal->nextcloud", apply)
    rep["recopied"] = []
    state = (await _j(await ni.call("GET", "/migration", user)))["notes"]
    copied: Dict[int, str] = {}
    for st in state:
        rep["notes"] += 1
        try:
            if not apply:
                note = await _j(await ni.call("GET", f"/{st['id']}", user))
                files = (await _j(await ni.call("GET", f"/{st['id']}/files", user)))["files"]
                rep["files"] += len(files)
                log(f"  ~ #{st['id']} {note['title']!r}: {len(files)} file(s)")
                continue
            await _copy_one(user, conf, st, rep, copied, log)
        except Exception as e:  # noqa: BLE001
            rep["errors"].append({"note": st["id"], "error": getattr(e, "code", None) or str(e)[:120]})
    if apply and not rep["errors"]:
        await notes_backend.record(user, "nextcloud", force=True)
        rep["switched"] = True
        await asyncio.sleep(notes_backend.CHOICE_TTL_S + 5 if settle_s is None else settle_s)
        await _finish_to_nextcloud(user, conf, rep, copied, log)
    return rep


async def run(user: str, direction: str, *, apply: bool, log=print,
              settle_s: Optional[float] = None, archive_old: bool = False) -> Dict[str, Any]:
    direction = notes_providers.canonical(direction) or direction          # `nextcloud-notes` is the slug `nextcloud`
    if direction == "files":                                                # SPEC 1001 N2: ERI's own store -> Markdown files in ERI Files
        from . import notes_to_files
        return await notes_to_files.run(user, apply=apply, log=log, archive_old=archive_old)
    if direction not in ("internal", "nextcloud"):
        why = notes_providers.get(direction)
        raise SystemExit(f"{user}: cannot move notes to {direction!r}"
                         + (f": {why.why_not}" if why is not None and not why.available else ""))
    conf = await docstores.nextcloud_conf_strict(user)
    if conf is None or conf.root:
        raise SystemExit(f"{user}: no Nextcloud connector of their own is linked: link it first")
    ch = await notes_backend.choice(user, fresh=True)
    if ch is None or not ch.get("personal", True):
        raise SystemExit(f"{user}: the notes store is unavailable or this profile has no notes")
    here = ch.get("backend")
    if here == direction:
        if direction == "nextcloud":
            # a run that stopped after the switch and before the archive: finish it
            left = (await _j(await ni.call("GET", "/migration", user)))["notes"]
            if left and apply:
                rep = _report("internal->nextcloud", apply)
                rep["recopied"] = []
                rep["switched"] = True
                await _finish_to_nextcloud(user, conf, rep, {}, log)
                return rep
            if left:
                raise SystemExit(f"{user}: {len(left)} internal note(s) wait to be archived: rerun with --apply")
        raise SystemExit(f"{user}: the notes are already in {direction}")
    if direction == "internal":
        return await to_internal(user, conf, apply=apply, log=log, settle_s=settle_s)
    return await to_nextcloud(user, conf, apply=apply, log=log, settle_s=settle_s)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Move a person's notes between Nextcloud and ERI's own store.")
    ap.add_argument("--user", required=True, help="Second Brain user id")
    ap.add_argument("--to", required=True, help="internal | nextcloud (also written nextcloud-notes) | files")
    ap.add_argument("--archive-old", action="store_true", help="with --to files --apply: also archive the old rows (see notes_to_files)")
    ap.add_argument("--apply", action="store_true", help="write (default: dry run)")
    a = ap.parse_args(argv)
    print(("APPLY" if a.apply else "DRY RUN") + f" — notes of {a.user} to {a.to}")
    try:
        rep = asyncio.run(run(a.user.strip().lower(), a.to, apply=a.apply, archive_old=a.archive_old))
    except ApiError as e:
        print(f"{e.code}: {e.message}", file=sys.stderr)
        return 2
    print(json.dumps(rep, ensure_ascii=False, indent=1))
    return 1 if rep["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
