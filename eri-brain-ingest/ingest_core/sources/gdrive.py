# SPDX-License-Identifier: MPL-2.0
"""Google Drive source, READ ONLY (SPEC §862; the connector is `brain_core/connectors/gdrive.py`, SPEC §848).

The person linked Drive folders in Settings → Connections (eri-brain-api keeps them in `brain_google_drive_folders`).
This module is the pipeline around the connector, like `local_folder`: it walks each linked folder, reads what
changed, indexes it in the RAG under that PERSON (source `gdrive`, doc id `gdrive:<account>/<fileId>`: stable across
renames and moves), and removes what left the linked tree or was trashed.

* Tokens: eri-brain-api hands out an access token of about an hour per call (`/v1/internal/google/drive/<user>/<account>/token`);
  the refresh token never reaches this process.
* Bounded and idempotent: a listing is capped by the connector (2000 files, 20 levels), at most `MAX_NEW_PER_FOLDER`
  files are read per folder per cycle (the rest waits for the next one), and an unchanged file (same Drive version)
  is not even downloaded again.
* Safe deletions: a document is removed only when its account's listing succeeded in full this cycle, or when the
  account is no longer in eri-brain-api's list at all (Drive access stopped, account disconnected, folder unlinked). A grant
  that needs reconnecting keeps everything it had until it is back: «cannot read» is never «empty».
* The text of a Drive file is somebody's data; it is indexed like any other document and reaches the model only
  inside the usual untrusted wrappers. No weekly distillation and no Markdown mirror for Drive (work files stay in
  the index only).
"""

import asyncio
import logging
import os
import time
from typing import Any, Dict, List, Set, Tuple

import httpx

from brain_core.connectors import gdrive as gd
from brain_core.connectors import plugin as pl
from ingest_core.config import _REST_H, ERI_BRAIN_API_URL
from ingest_core.extract import extract_text
from ingest_core.rag import is_known_unchanged, rag_delete, rag_fetch_known, rag_ingest
from ingest_core.state import load_state, save_state
from ingest_core.text import _md5
from ingest_core import outcome

from ingest_core import parity
log = logging.getLogger("ingest")

SOURCE = "gdrive"
#: How the indexer reaches Drive: `rest` (the Drive REST API, today and the default). Google's own MCP servers are the
#: road for AI agents from 2027-02-01 (SPEC §866); whether a background indexer feeding a RAG counts as an «AI agent»
#: is an open question (docs/operate/google-drive.md), and an MCP road for listing a folder tree and reading
#: PDF/DOCX bodies is NOT implemented here: `mcp` / `auto` are accepted, logged, and the indexer stays on REST.
INGEST_ACCESS = (os.getenv("GOOGLE_INGEST_ACCESS") or "rest").strip().lower()
MAX_NEW_PER_FOLDER = 150          # files read per folder per cycle
MAX_BINARY_BYTES = 20 * 1024 * 1024
#: binary types whose text the ingest's extractors can read (the file is downloaded here, never executed)
BINARY_EXT = {"application/pdf": ".pdf",
              "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx"}


class NeedsReauth(RuntimeError):
    pass


class Unavailable(RuntimeError):
    pass


_TOK: Dict[Tuple[str, str], Tuple[str, float]] = {}


def _token(user: str, account: str) -> str:
    """An access token from eri-brain-api (memory only, never logged). Raises NeedsReauth / Unavailable."""
    hit = _TOK.get((user, account))
    if hit and hit[1] > time.time() + 60:
        return hit[0]
    try:
        r = httpx.post(f"{ERI_BRAIN_API_URL}/v1/internal/google/drive/{user}/{account}/token", headers=_REST_H, timeout=20)
    except httpx.HTTPError as e:
        raise Unavailable(type(e).__name__) from None
    if r.status_code == 409:
        raise NeedsReauth()
    if r.status_code != 200:
        raise Unavailable(f"token {r.status_code}")
    d = r.json()
    tok = str(d.get("access_token") or "")
    if not tok:
        raise Unavailable("no token")
    _TOK[(user, account)] = (tok, time.time() + int(d.get("expires_in") or 600))
    return tok


def _plugin() -> gd.DrivePlugin:
    def client_for(account):
        user, acc = str(account["user"]), str(account["id"])
        return gd.DriveReadClient(lambda: _token(user, acc))
    return gd.DrivePlugin(client_for)


def _work_list() -> Dict[str, Any]:
    r = httpx.get(f"{ERI_BRAIN_API_URL}/v1/internal/google/drive/folders", headers=_REST_H, timeout=20)
    r.raise_for_status()
    return r.json()


def _report(user: str, account: str, folder: str, state: str, error: str, files: int, indexed: int) -> None:
    try:
        httpx.post(f"{ERI_BRAIN_API_URL}/v1/internal/google/drive/{user}/{account}/folders/{folder}/status", headers=_REST_H,
                   json={"state": state, "error": error, "files": files, "indexed": indexed}, timeout=15)
    except httpx.HTTPError as e:
        log.warning(f"Drive[{user}]: status not reported ({type(e).__name__})")


def _ftype(mime: str) -> str:
    return {"application/pdf": "pdf", "text/csv": "csv", "text/markdown": "md"}.get(mime, "text")


async def ingest_gdrive():
    """One pass over every linked Drive folder of every person."""
    if INGEST_ACCESS not in ("rest", ""):
        log.warning(f"Drive: GOOGLE_INGEST_ACCESS={INGEST_ACCESS!r} has no MCP road yet: the indexer stays on the Drive "
                    "REST API (docs/operate/google-drive.md, «2027 quota and the open question»)")
    try:
        work = await asyncio.to_thread(_work_list)
    except Exception as e:
        log.warning(f"Drive: work list not available ({type(e).__name__}): cycle skipped, nothing is removed")
        return
    accounts = {a["id"]: a for a in work.get("accounts") or []}
    folders: Dict[str, List[dict]] = {}
    for f in work.get("folders") or []:
        folders.setdefault(f["account_id"], []).append(f)
    known_all = await rag_fetch_known(SOURCE)
    # who owns what is known: doc ids carry the account (`gdrive:<account>/<file>`), the RAG row carries the person
    by_acc: Dict[str, Dict[str, Dict[str, str]]] = {}
    for doc_id, owners in known_all.items():
        by_acc.setdefault(doc_id[len("gdrive:"):].split("/", 1)[0], {})[doc_id] = owners
    state = load_state()
    seen_all = state.setdefault("_gdrive", {})
    for acc_id in set(accounts) | set(by_acc):
        acc = accounts.get(acc_id)
        known = by_acc.get(acc_id, {})
        try:
            if acc is None:
                # Drive stopped or account disconnected: remove what it had indexed
                for doc_id, owners in known.items():
                    for owner in owners:
                        parity.decision("delete", source=SOURCE, doc_id=doc_id, user=owner)
                        await rag_delete(doc_id, SOURCE, owner)
                seen_all.pop(acc_id, None)
                if known:
                    log.info(f"Drive: account {acc_id} no longer linked: {len(known)} documents removed")
            elif acc.get("active"):
                await _one_account(acc, folders.get(acc_id, []), known, seen_all.setdefault(acc_id, {}))
            outcome.account_ok(acc_id)
        except Exception as e:
            outcome.failed(f"Drive[{acc_id}] error: {type(e).__name__}: {e}")
        save_state(state)


async def _one_account(acc: dict, flist: List[dict], known: dict, seen: dict):
    user, acc_id = acc["user_id"], acc["id"]
    plugin = _plugin()
    account = {"id": acc_id, "user": user}
    live: Dict[str, Tuple[pl.SyncItem, dict]] = {}
    complete = True
    listed: Dict[str, int] = {}
    for fo in flist:
        try:
            items = await asyncio.to_thread(lambda: list(plugin.list(account, {"folders": [fo["folder_id"]]})))
        except (NeedsReauth, gd.NeedsReauth):
            await asyncio.to_thread(_report, user, acc_id, fo["folder_id"], "needs_reauth", "google.needs_reauth", 0, 0)
            return                                  # keep everything until the person reconnects
        except Exception as e:
            code = "drive_unavailable" if isinstance(e, (gd.DriveError, Unavailable)) else "drive_error"
            log.warning(f"Drive[{user}]: folder '{fo['folder_id']}' not listed ({type(e).__name__})")
            await asyncio.to_thread(_report, user, acc_id, fo["folder_id"], "error", code, 0, 0)
            complete = False
            continue
        for it in items:
            live.setdefault(it.ref_id, (it, fo))
        listed[fo["folder_id"]] = len(items)
    n_new = 0
    budget: Dict[str, int] = {}
    for doc_id, (it, fo) in live.items():
        prev = seen.get(doc_id) or {}
        if prev.get("v") == it.version and (prev.get("st") == "empty" or (
                prev.get("h") and is_known_unchanged(known, doc_id, prev["h"], user))):
            continue
        if budget.get(fo["folder_id"], 0) >= MAX_NEW_PER_FOLDER:
            continue                                # the rest waits for the next cycle
        budget[fo["folder_id"]] = budget.get(fo["folder_id"], 0) + 1
        try:
            text = await _read(plugin, account, it)
        except NeedsReauth:
            complete = False
            break
        except Exception as e:
            log.warning(f"Drive[{user}]: '{doc_id}' not readable ({type(e).__name__})")
            continue
        h = _md5(text)
        if len(text.strip()) < 40:
            seen[doc_id] = {"v": it.version, "st": "empty"}
            continue
        label = fo.get("name") or "Drive"
        meta = {"correspondent": f"Google Drive · {label}"}
        if fo.get("project"):
            meta["document_type"] = f"project:{fo['project']}"
        ok = await rag_ingest(text, SOURCE, it.title or doc_id, doc_id, _ftype(it.mime), content_hash=h, user=user,
                              doc_date=it.source_date, meta=meta)
        if ok or is_known_unchanged(known, doc_id, h, user):
            seen[doc_id] = {"v": it.version, "st": "ok", "h": h}
            n_new += 1
    if complete:
        for doc_id in set(known) - set(live):
            for owner in known[doc_id]:
                parity.decision("delete", source=SOURCE, doc_id=doc_id, user=owner)
                await rag_delete(doc_id, SOURCE, owner)
            seen.pop(doc_id, None)
        for doc_id in set(seen) - set(live):
            seen.pop(doc_id, None)
    indexed = sum(1 for d in live if (seen.get(d) or {}).get("st") == "ok")
    for fo in flist:
        if fo["folder_id"] in listed:
            await asyncio.to_thread(_report, user, acc_id, fo["folder_id"], "ok", "", listed[fo["folder_id"]],
                                    sum(1 for d, (_i, f) in live.items()
                                        if f["folder_id"] == fo["folder_id"] and (seen.get(d) or {}).get("st") == "ok"))
    log.info(f"Drive[{user}]: {len(live)} files, {n_new} new or updated, {indexed} indexed")


async def _read(plugin: gd.DrivePlugin, account: dict, it: pl.SyncItem) -> str:
    """The text of one file: exported for Google-native types, read for text files, extracted for PDF/DOCX."""
    try:
        doc = await asyncio.to_thread(plugin.fetch, account, it.ref_id)
    except gd.NeedsReauth:
        raise NeedsReauth() from None
    text = str(doc.get("text") or "")
    ext = BINARY_EXT.get(it.mime)
    if text or not ext:
        return text
    cl = plugin._client_for(account)
    fid = it.ref_id.rsplit("/", 1)[-1]
    meta = await asyncio.to_thread(cl.file, fid)
    if int(meta.get("size") or 0) > MAX_BINARY_BYTES:
        return ""
    data = await asyncio.to_thread(cl.download, fid)
    return await extract_text(data, "drive" + ext)
