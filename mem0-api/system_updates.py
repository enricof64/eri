# SPDX-License-Identifier: AGPL-3.0-only
"""System → Updates: which of the server's containers are behind.

``GET /v1/system/updates`` (administrators only) returns the JSON snapshot
written by the host from ``scripts/container_updates.py`` (cron every 6 hours, after
Diun). mem0-api does NOT talk to Docker: it reads a file mounted read-only
(``SYSTEM_UPDATES_FILE``, default ``/data/updates/containers.json``). No
container exposed to the web receives the Docker socket.

This is internal server information (service names, versions, what is
vulnerable because old): whoever is not an admin gets 403, as for the other
installation data, and the dashboard does not even show the entry.

Response states, so the dashboard can draw them without reading error
texts:
  * ``ok``       snapshot read; ``stale: true`` if older than
                 ``SYSTEM_UPDATES_STALE_H`` (default 13 h = two missed runs);
  * ``missing``  the file is not there yet (collector not installed or never run);
  * ``invalid``  the file is there but is not a readable snapshot.
Always 200 for the administrator: the route works, it is the data that is missing.

``GET /v1/system/paths`` (administrators only): the installation paths
on the host, declared by the installation (``BRAIN_INSTALL_DIR``, ``BRAIN_COMPOSE_DIR``,
``BRAIN_MARKDOWN_DIR``), shown in System → Automations.

Kept out of server.py like memory_access.py and app_pairing.py: server.py
mounts ``make_router(admin_only=...)`` and nothing else.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Optional

from fastapi import APIRouter, Depends

DEFAULT_PATH = "/data/updates/containers.json"
MAX_BYTES = 8 * 1024 * 1024


def _path() -> str:
    return os.environ.get("SYSTEM_UPDATES_FILE") or DEFAULT_PATH


def _stale_after_s() -> float:
    try:
        return float(os.environ.get("SYSTEM_UPDATES_STALE_H", "13")) * 3600
    except ValueError:
        return 13 * 3600


def _parse_ts(s: Any) -> Optional[datetime]:
    if not isinstance(s, str):
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def read_snapshot(path: Optional[str] = None, now: Optional[datetime] = None) -> Dict[str, Any]:
    path = path or _path()
    now = now or datetime.now(timezone.utc)
    empty = {"containers": [], "summary": None, "generated_at": None, "age_s": None, "stale": False}
    try:
        size = os.path.getsize(path)
    except OSError:
        return {**empty, "status": "missing"}
    if size > MAX_BYTES:
        return {**empty, "status": "invalid", "detail": "too_large"}
    try:
        with open(path, encoding="utf-8") as f:
            snap = json.load(f)
    except (OSError, ValueError):
        return {**empty, "status": "invalid", "detail": "unreadable"}
    if not isinstance(snap, dict) or not isinstance(snap.get("containers"), list):
        return {**empty, "status": "invalid", "detail": "shape"}
    gen = _parse_ts(snap.get("generated_at"))
    age = (now - gen).total_seconds() if gen else None
    return {
        "status": "ok",
        "schema": snap.get("schema"),
        "generated_at": snap.get("generated_at"),
        "age_s": int(age) if age is not None else None,
        "stale": age is None or age > _stale_after_s(),
        "summary": snap.get("summary"),
        "sources": snap.get("sources"),
        "containers": [c for c in snap["containers"] if isinstance(c, dict)],
        "errors": len(snap.get("errors") or []),
    }


def install_paths(env: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """Where this install lives on the HOST, for Sistema → Automazioni.

    These were hard-coded to the author's server (an Unraid share and the
    compose.manager folder). Now the install declares them; empty = unknown,
    and the dashboard says so instead of showing someone else's paths.

      BRAIN_INSTALL_DIR   service sources / data dir on the host
      BRAIN_COMPOSE_DIR   folder holding docker-compose.yml and .env
      BRAIN_MARKDOWN_DIR  Markdown mirror (default: <install dir>/markdown/)
    """
    e = os.environ if env is None else env

    def _dir(v: str) -> str:
        v = (v or "").strip()
        return v if not v or v.endswith("/") else v + "/"

    install = _dir(e.get("BRAIN_INSTALL_DIR", ""))
    return {
        "install_dir": install,
        "compose_dir": _dir(e.get("BRAIN_COMPOSE_DIR", "")),
        "markdown_dir": _dir(e.get("BRAIN_MARKDOWN_DIR", "")) or (install + "markdown/" if install else ""),
    }


def make_router(*, admin_only: Callable[..., Any]) -> APIRouter:
    router = APIRouter()

    @router.get("/v1/system/updates")
    def system_updates(act=Depends(admin_only)):
        return read_snapshot()

    @router.get("/v1/system/paths")
    def system_paths(act=Depends(admin_only)):
        """Host paths of the install (admin only: they describe the server)."""
        return install_paths()

    return router
