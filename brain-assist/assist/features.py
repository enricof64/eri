# SPDX-License-Identifier: MPL-2.0
"""«From core to full» (SPEC §245): what this installation can do right now.

One read-only list, one row per line of the README «What you get» table: is the
feature available for this person, what is missing, and the ONE action that
enables it (a Settings page, a compose profile, an environment variable). The
dashboard renders it; nothing here changes anything.

`rows(facts)` is pure (tested without a network). `gather(p)` collects the facts
from what the server already knows: the integrations list (connector registry,
tool servers), the task backend the person resolves to, and the settings.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from typing import Any, Dict, FrozenSet, List, Optional

from fastapi import APIRouter, Depends

from . import brain, config, integrations, websearch
from .auth import Principal, require_principal
from .errors import ApiError
from . import instance as _inst

log = logging.getLogger("brain-assist.features")
router = APIRouter(prefix="/v1/app")

READY, PARTIAL, MISSING, UNKNOWN = "ready", "partial", "missing", "unknown"

# The profiles `./install.sh --profile full` turns on: those that make a row of
# the table work with NOTHING of yours behind it. `auth` needs an identity
# provider and `rerank` is ~5 GB, so they are opt-in (`--with-rerank`).
FULL_PROFILES = ("search", "calendar", "convert")


@dataclass
class Facts:
    connected: FrozenSet[str] = frozenset()      # connector ids with proof: a saved connection, reused credentials, server env
    # Connector ids whose ONLY sign is «the ingest ran»: eri-brain-ingest records a
    # status row for every source on every cycle, also for one it skipped for
    # lack of credentials, so on a bare core it would read as «provided by the
    # server». Not proof: those rows are `unknown`, never `ready`.
    maybe: FrozenSet[str] = frozenset()
    tools: FrozenSet[str] = frozenset()          # tool-server slugs that are on
    task_backend: str = ""                       # a registered task store slug | ""
    flags: Dict[str, bool] = field(default_factory=dict)


def _settings(section: str, focus: str = "") -> Dict[str, Any]:
    return {"kind": "settings", "section": section, "focus": focus}


def _profile(profile: str, **env: str) -> Dict[str, Any]:
    return {"kind": "profile", "profile": profile, "env": env}


def _env(*names: str) -> Dict[str, Any]:
    return {"kind": "env", "env": list(names)}


def _row(id: str, state: str, action: Optional[Dict[str, Any]] = None, *, needs: str = "",
         full: bool = False) -> Dict[str, Any]:
    """`needs` names what is missing (a key the client translates); `full` is
    true when `--profile full` brings this row without anything of yours."""
    return {"id": id, "state": state, "needs": needs if state != READY else "",
            "action": action if state != READY else None, "full": full}


def _any(f: Facts, *keys: str) -> bool:
    return any(k in f.connected for k in keys)


def _conn(f: Facts, *keys: str) -> str:
    """ready with proof, unknown with only an ingest status row, else missing."""
    if _any(f, *keys):
        return READY
    return UNKNOWN if any(k in f.maybe for k in keys) else MISSING


def rows(f: Facts) -> List[Dict[str, Any]]:
    flag = f.flags.get
    out: List[Dict[str, Any]] = [
        _row("chat", READY), _row("memories", READY), _row("mcp", READY),
    ]
    sources = flag("document_sources", False)
    out.append(_row("documents", READY if sources else PARTIAL, _settings("collegamenti"),
                    needs="document_source"))
    out.append(_row("weather", READY if flag("weather") else MISSING, _env("WEATHER_ENABLED"),
                    needs="env"))
    out.append(_row("web_search", READY if flag("searxng") else MISSING,
                    _profile("search", SEARXNG_URL="http://searxng:8080"), needs="search_service",
                    full=True))
    tasks_ok = bool(f.task_backend)
    out.append(_row("tasks", READY if tasks_ok else MISSING, _profile("calendar"),
                    needs="task_store", full=True))
    out.append(_row("calendar", _conn(f, "caldav", "nextcloud"), _profile("calendar"), needs="caldav",
                    full=True))
    nc = _conn(f, "nextcloud")
    # Files: any file provider (SPEC §784): Nextcloud or a generic WebDAV server give everything (save, project folders,
    # backups, index); a plain server folder (`local_folder`) only feeds the index, so it is «partial».
    fs = _conn(f, "nextcloud", "webdav")
    if fs == MISSING and _any(f, "local_folder"):
        fs = PARTIAL
    out.append(_row("files", fs, _settings("collegamenti", "nextcloud"), needs="nextcloud"))
    # ERI Note works without Nextcloud on the internal store (SPEC §246, §784.1): the row follows
    # the person's notes backend, not the connector.
    out.append(_row("notes", READY if nc == READY or flag("notes_internal") else nc,
                    _settings("collegamenti", "nextcloud"), needs="nextcloud"))
    out.append(_row("scans", _conn(f, "paperless"), _settings("collegamenti", "paperless"),
                    needs="paperless"))
    out.append(_row("photos", _conn(f, "immich"), _settings("collegamenti", "immich"), needs="immich"))
    out.append(_row("contacts", _conn(f, "monica"), _settings("collegamenti", "monica"),
                    needs="monica"))
    out.append(_row("email", _conn(f, "email"), _settings("collegamenti", "email"), needs="imap"))
    out.append(_row("whatsapp", READY if flag("whatsapp") else MISSING,
                    _profile("whatsapp"), needs="wa_bridge"))
    out.append(_row("home", READY if flag("home") else MISSING,
                    _settings("collegamenti", "home_assistant"), needs="home_assistant"))
    for k in ("chef", "finance", "health"):
        out.append(_row(k, READY if k in f.tools else MISSING, _profile(k), needs=f"{k}_agent"))
    # Voice depends on what the model endpoint offers: nothing here can prove it.
    out.append(_row("voice", UNKNOWN, _env("STT_BASE", "TTS_BASE"), needs="audio_endpoint"))
    # The reranker runs inside eri-brain-api / eri-rag-api: not visible from here.
    out.append(_row("rerank", UNKNOWN, _profile("rerank", RERANK_URL="http://reranker:7997"),
                    needs="reranker"))
    out.append(_row("convert", READY if flag("convert") else MISSING,
                    _profile("convert", CONVERT_URL="http://gotenberg:3000"), needs="convert_service",
                    full=True))
    out.append(_row("code", READY if flag("code") else MISSING, _env("CODE_RUNNER_URL"),
                    needs="code_runner"))
    out.append(_row("login", READY if flag("oidc") else MISSING, _profile("auth"), needs="oidc"))
    return out


def summary(items: List[Dict[str, Any]]) -> Dict[str, int]:
    n = {READY: 0, PARTIAL: 0, MISSING: 0, UNKNOWN: 0}
    for r in items:
        n[r["state"]] += 1
    n["total"] = len(items)
    n["full_would_add"] = sum(1 for r in items if r["full"] and r["state"] != READY)
    return n


_OK_STATES = ("connected", "provided_by_server")


async def gather(p: Principal) -> Facts:
    from .tasks import resolve
    from .tools import home
    s = config.settings()
    uid = p.user_id
    connected: set = set()
    maybe: set = set()
    tools: set = set()
    sources = False
    try:
        data = await brain._req("GET", brain._m("/v1/internal/integrations"),
                                params={"user_id": uid}, timeout=10)
        items = integrations._connectors(data if isinstance(data, dict) else {}, uid)
        for it in items:
            if it["state"] not in _OK_STATES:
                continue
            if it["reason"] == "ingest_ran":
                maybe.add(it["id"])
                continue
            connected.add(it["id"])
            if "eri-brain-ingest" in (it.get("used_by") or []) and it["id"] != "caldav":
                sources = True
    except ApiError:
        log.warning("features: connector registry not readable")
    try:
        for it in integrations._tools(uid):
            if it["state"] == "connected":
                tools.add(it["id"].split(":", 1)[1])
    except Exception:  # noqa: BLE001 - one broken store must not fail the list
        log.warning("features: tool servers not readable")
    backend = ""
    try:
        backend = (await resolve.resolve(uid)).kind
    except Exception:  # noqa: BLE001
        log.warning("features: task backend not resolvable")
    try:
        ha = await home.available(p)
    except Exception:  # noqa: BLE001
        ha = False
    notes_internal = False
    try:
        from . import notes_backend
        ch = await notes_backend.choice(uid)       # None: eri-brain-api without the notes routes
        notes_internal = ch is not None and ch.get("personal", True) and ch.get("backend") in (None, "internal")
    except Exception:  # noqa: BLE001
        log.warning("features: notes backend not readable")
    flags = {
        "notes_internal": notes_internal,
        "wiki": str(_inst.getenv("WIKI_ENABLED", "")).strip().lower() in ("1", "true", "yes", "on"),
        "document_sources": sources,
        "weather": bool(s.weather_enabled),
        "searxng": websearch.configured(s),
        "whatsapp": bool(os.getenv("WA_BRIDGE_TOKEN", "").strip()),
        "home": ha,
        "convert": bool((os.getenv("CONVERT_URL") or "").strip()),
        "code": bool((os.getenv("CODE_RUNNER_URL") or "").strip()),
        "oidc": bool((os.getenv("ERI_APP_OIDC_ISSUER") or os.getenv("ERI_AUTH_PROVIDERS") or "").strip()),
    }
    return Facts(frozenset(connected), frozenset(maybe), frozenset(tools), backend, flags)


@router.get("/features")
async def features(p: Principal = Depends(require_principal)):
    """Which features this installation gives `p` today, what each lacks and the
    action that enables it. Read-only; no secret, URL or host name."""
    items = rows(await gather(p))
    return {"version": 1, "user_id": p.user_id, "full_profiles": list(FULL_PROFILES),
            "summary": summary(items), "rows": items}
