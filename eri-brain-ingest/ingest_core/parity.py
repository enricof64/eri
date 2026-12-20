# SPDX-License-Identifier: MPL-2.0
"""Tools for handing a source to another ingest engine, one source at a time (eri-rust plan, P0).

Three switches, all OFF by default, all read at call time:

`INGEST_EXTERNAL_SOURCES=src1,src2`
    Sources run by another engine. This process does not run them at all (no listing, no state write, no
    stale deletion: one writer per source) and publishes the status `delegated`. Removing a name gives the
    source back: that is the rollback.

`INGEST_DECISION_LOG=/path/decisions.jsonl`
    One JSON line per DECISION the pass takes, the outcome set a second engine must reproduce:
    `enqueue` (one line per part), `delete` (stale), `evict` (owner changed) and `distill` (weekly candidate),
    each with user, source, doc_id, content_hash, pipeline_version and part_index. With
    `INGEST_DECISION_INPUTS=1` it also saves, per cycle and per source, the inputs those decisions were taken
    from (the `known` map read from rag-api and a copy of the state at cycle start), so a dry run can replay
    the SAME snapshot instead of comparing two live passes.

`INGEST_RECORD_DIR=/path`
    Raw listing answers (today: the WebDAV PROPFIND bodies) saved per cycle, to replay a listing byte for byte.

The decision log and the recordings contain document identities (file paths) of real people: they are written
mode 0600 in 0700 folders, never inside a git checkout, and are meant for the server that produced them only.
"""

import json
import logging
import os
import time
from datetime import datetime
from typing import Optional

log = logging.getLogger("ingest")

_cycle_id: list = [""]


def external_sources() -> set:
    raw = os.getenv("INGEST_EXTERNAL_SOURCES", "")
    return {s.strip() for s in raw.split(",") if s.strip()}


def is_external(source: str) -> bool:
    return source in external_sources()


def start_cycle() -> str:
    _cycle_id[0] = datetime.now().strftime("%Y%m%dT%H%M%S")
    return _cycle_id[0]


def cycle_id() -> str:
    return _cycle_id[0] or start_cycle()


def _inside_git_checkout(path: str) -> bool:
    p = os.path.abspath(path)
    while True:
        if os.path.exists(os.path.join(p, ".git")):
            return True
        parent = os.path.dirname(p)
        if parent == p:
            return False
        p = parent


def _private_dir(path: str) -> Optional[str]:
    """`path` created 0700, or None (logged) when it would land inside a git checkout."""
    if _inside_git_checkout(path):
        log.error(f"parity: refusing to write private data under a git checkout ({path})")
        return None
    os.makedirs(path, mode=0o700, exist_ok=True)
    os.chmod(path, 0o700)
    return path


def _write_private(path: str, data: bytes, append: bool = False) -> None:
    flags = os.O_WRONLY | os.O_CREAT | (os.O_APPEND if append else os.O_TRUNC) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags, 0o600)
    try:
        os.fchmod(fd, 0o600)
        os.write(fd, data)
    finally:
        os.close(fd)


# ── decision log ─────────────────────────────────────────────────────────────────────────────────────────────

def decision_log_path() -> str:
    return os.getenv("INGEST_DECISION_LOG", "").strip()


def decision(action: str, *, source: str, doc_id: str, user: str = "", content_hash: str = "",
             pipeline_version: str = "", part_index: Optional[int] = None, **extra) -> None:
    """Append one decision. Never raises: the log observes the pass, it must not change it."""
    path = decision_log_path()
    if not path:
        return
    try:
        if not _private_dir(os.path.dirname(os.path.abspath(path))):
            return
        rec = {"cycle": cycle_id(), "ts": round(time.time(), 3), "action": action, "user": user,
               "source": source, "doc_id": doc_id, "content_hash": content_hash,
               "pipeline_version": pipeline_version, "part_index": part_index}
        rec.update({k: v for k, v in extra.items() if v is not None})
        _write_private(path, (json.dumps(rec, ensure_ascii=False, sort_keys=True) + "\n").encode(), append=True)
    except Exception as e:  # noqa: BLE001
        log.warning(f"parity: decision not logged ({type(e).__name__} {e})")


def _inputs_dir() -> Optional[str]:
    path = decision_log_path()
    if not path or os.getenv("INGEST_DECISION_INPUTS", "").strip().lower() not in ("1", "on", "true", "yes"):
        return None
    return os.path.join(os.path.dirname(os.path.abspath(path)), f"inputs-{cycle_id()}")


def save_input(name: str, payload) -> None:
    """Save one input of the cycle (e.g. `known-nextcloud-alice`, `state`) for a later replay."""
    d = _inputs_dir()
    if not d:
        return
    try:
        if not _private_dir(d):
            return
        safe = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in name)[:120]
        _write_private(os.path.join(d, f"{safe}.json"),
                       json.dumps(payload, ensure_ascii=False, sort_keys=True).encode())
    except Exception as e:  # noqa: BLE001
        log.warning(f"parity: input {name} not saved ({type(e).__name__} {e})")


# ── listing recorder ─────────────────────────────────────────────────────────────────────────────────────────

class Recorder:
    """Saves raw listing answers of one source pass: `<INGEST_RECORD_DIR>/<cycle>/<source>/NNNNN.body` plus an
    `index.jsonl` with the request (method, URL path, status). No-op when the variable is unset."""

    def __init__(self, source: str, account: str = ""):
        base = os.getenv("INGEST_RECORD_DIR", "").strip()
        self.dir = None
        self.n = 0
        if not base:
            return
        try:
            tag = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in f"{source}-{account}")
            d = os.path.join(base, cycle_id(), tag)
            if _private_dir(base) and _private_dir(os.path.dirname(d)) and _private_dir(d):
                self.dir = d
        except Exception as e:  # noqa: BLE001
            log.warning(f"parity: recorder off ({type(e).__name__} {e})")

    def record(self, method: str, url: str, status: int, body: str) -> None:
        if not self.dir:
            return
        try:
            self.n += 1
            name = f"{self.n:05d}.body"
            _write_private(os.path.join(self.dir, name), (body or "").encode("utf-8", "surrogatepass"))
            line = json.dumps({"n": self.n, "file": name, "method": method, "url": url, "status": status},
                              ensure_ascii=False)
            _write_private(os.path.join(self.dir, "index.jsonl"), (line + "\n").encode(), append=True)
        except Exception as e:  # noqa: BLE001
            log.warning(f"parity: listing answer not recorded ({type(e).__name__} {e})")
