"""Sistema → Aggiornamenti: quali container del server sono indietro.

``GET /v1/system/updates`` (solo amministratori) restituisce lo snapshot JSON
scritto dall'host da ``scripts/container_updates.py`` (cron ogni 6 ore, dopo
Diun). mem0-api NON parla con Docker: legge un file montato in sola lettura
(``SYSTEM_UPDATES_FILE``, default ``/data/updates/containers.json``). Nessun
container esposto al web riceve il socket Docker.

Sono informazioni interne del server (nomi dei servizi, versioni, cosa è
vulnerabile perché vecchio): chi non amministra riceve 403, come per gli altri
dati dell'impianto, e la dashboard non mostra nemmeno la voce.

Stati della risposta, perché la dashboard li disegni senza leggere testi
d'errore:
  * ``ok``       snapshot letto; ``stale: true`` se più vecchio di
                 ``SYSTEM_UPDATES_STALE_H`` (default 13 h = due corse saltate);
  * ``missing``  il file non c'è ancora (collector non installato o mai girato);
  * ``invalid``  il file c'è ma non è uno snapshot leggibile.
Sempre 200 per l'amministratore: la rotta funziona, è il dato a mancare.

``GET /v1/system/paths`` (solo amministratori): i percorsi dell'installazione
sull'host, dichiarati dall'impianto (``BRAIN_INSTALL_DIR``, ``BRAIN_COMPOSE_DIR``,
``BRAIN_MARKDOWN_DIR``), mostrati in Sistema → Automazioni.

Tenuto fuori da server.py come memory_access.py e app_pairing.py: server.py
monta ``make_router(admin_only=...)`` e basta.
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
