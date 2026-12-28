# SPDX-License-Identifier: MPL-2.0
"""Remove the Markdown mirror of people who were ERASED (GDPR art. 17; audit 2026-12-04 P-1).

eri-brain-api cannot reach the volume this container owns, so its `/v1/admin/erase` leaves a marker (`erased:<id>`) and
publishes the ids on `GET /v1/internal/erased-users`. At the start of every cycle this deletes `MARKDOWN_DIR/<id>/`
for each of them. The primary user's mirror is not per-person (it is `MARKDOWN_DIR/<source>/`) and the primary user
cannot be erased, so nothing else is ever touched. The id comes over the network, so it is checked like an rmtree
argument: a plain identifier, a DIRECT child of the mirror, not a symlink, not a source folder name.
"""
import logging
import os
import re
import shutil

import httpx

from ingest_core.config import MARKDOWN_DIR, ERI_BRAIN_API_URL, _REST_H

log = logging.getLogger("ingest")
ID_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")
#: top-level names of the primary user's layout: never a person's folder, whatever the registry says
RESERVED = {"paperless", "affine", "nextcloud", "hinotes", "siyuan", "notes", "monica", "pim", "dawarich", "immich",
            "wearables", "calendar", "local_folder", "digest", "feeds"}


def safe_user_dir(base: str, uid: str):
    if not uid or not ID_RE.match(uid) or uid in RESERVED:
        return None
    real_base = os.path.realpath(base)
    path = os.path.join(base, uid)
    if os.path.islink(path) or os.path.dirname(os.path.realpath(path)) != real_base:
        return None
    return path


def _looks_like_a_person_folder(path: str) -> bool:
    """A person's mirror is `<id>/<source>/...`: its children are directories (one per source). The primary user's layout
    is `<source>/<files>`: a folder with FILES directly in it is a source folder, never a person's. Structural guard on top
    of RESERVED, so a registry id that happens to equal a source name cannot wipe the primary mirror."""
    try:
        with os.scandir(path) as it:
            return all(e.is_dir(follow_symlinks=False) for e in it)
    except OSError:
        return False


def sweep_erased(erased_ids, base: str = None) -> int:
    """rmtree the mirror folders of `erased_ids`; returns how many existed. Idempotent, never raises."""
    base = base or MARKDOWN_DIR
    n = 0
    for uid in erased_ids or []:
        p = safe_user_dir(base, str(uid))
        if p and os.path.isdir(p) and _looks_like_a_person_folder(p):
            shutil.rmtree(p, ignore_errors=True)
            n += 1
            log.info("erased person's Markdown mirror removed")
    return n


def fetch_erased() -> list:
    try:
        r = httpx.get(f"{ERI_BRAIN_API_URL}/v1/internal/erased-users", headers=_REST_H, timeout=15)
        r.raise_for_status()
        return list(r.json().get("users") or [])
    except Exception as e:                      # noqa: BLE001 - the registry being down must not stop an ingest cycle
        log.warning(f"erased-users not available: {type(e).__name__}")
        return []


#: Document ids a person's forget operation queued (`GET /v1/internal/forgotten-docs`): only the contact documents of eri-pim
#: and of the frozen copy of the old CRM are ever swept this way.
_FORGOTTEN_DOC_RE = re.compile(r"^(pim|monica):[0-9]{1,12}$")
_FORGOTTEN_SOURCES = ("pim", "monica")


def sweep_forgotten_docs(items) -> int:
    """Delete the Markdown copy of each forgotten `{user, source, doc_id}`; returns how many were attempted. Idempotent, never
    raises. Nothing but a well-formed contact document id of a plain user id reaches the delete."""
    from ingest_core.files import delete_markdown
    n = 0
    for it in items or []:
        try:
            uid, source, doc_id = str(it["user"]), str(it["source"]), str(it["doc_id"])
        except (KeyError, TypeError):
            continue
        if not ID_RE.match(uid) or source not in _FORGOTTEN_SOURCES or not _FORGOTTEN_DOC_RE.match(doc_id) \
                or not doc_id.startswith(source + ":"):
            continue
        delete_markdown(source, doc_id, user=uid)
        n += 1
    return n


def fetch_forgotten_docs() -> list:
    try:
        r = httpx.get(f"{ERI_BRAIN_API_URL}/v1/internal/forgotten-docs", headers=_REST_H, timeout=15)
        r.raise_for_status()
        return list(r.json().get("docs") or [])
    except Exception as e:                      # noqa: BLE001 - the registry being down must not stop an ingest cycle
        log.warning(f"forgotten-docs not available: {type(e).__name__}")
        return []
