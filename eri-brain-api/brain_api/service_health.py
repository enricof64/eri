# SPDX-License-Identifier: MPL-2.0
"""Service health, built from the EFFECTIVE configuration at request time.

Nobody keeps a list of names by hand. Two sources feed the card:

* **Declarations** (`declare(...)`, below and in `service_health_decls.py`): one call per native service or feature,
  next to nothing else: id, label, group, kind, how to probe, and which settings switch it on. A new service adds
  ONE declaration; the dashboard needs no edit.
* **The connector catalogue** (`brain_core.connectors`): every external integration that has a `url` field appears
  by itself, with no declaration at all, as soon as its address is set in the environment or saved from the web UI.

A service is listed only when something enables it:

    not configured  no flag, no address, no saved connection  -> not listed (counted in `not_configured`)
    off             its flag is set to a false value           -> listed as `off`, never red
    up / degraded / down                                       -> probed (parallel, short timeout, cached 15 s)
    unknown         enabled but no address to probe             -> listed, never red

The browser gets ids, labels, groups, a status and a short error CODE. It never gets an address, a header or a token.
Probing is server-side only and from this container: no docker.sock, no `docker inspect`.
"""
from __future__ import annotations

import asyncio
import os
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

import httpx

GROUPS = ("core", "data", "assistant", "communication", "files", "finance", "integrations", "infrastructure")
KINDS = ("native", "external", "infra")
TTL = 15.0                       # seconds a computed answer is reused
TIMEOUT = 2.0                    # per probe
SLOW_MS = 1500                   # an answer slower than this is `degraded`
_FALSE = {"0", "false", "no", "off", "disabled", "none"}
#: Connectors that must never show as a service (retired, or not a service of their own).
RETIRED = {"monica"}
#: Connectors that are not a service of their own (retired or already declared as a native service).
_NOT_SERVICES = {"llm", "embeddings", "hermes-push"}
_CODE_OK = re.compile(r"^[a-z0-9_]{1,24}$")


def _env(name: str) -> Optional[str]:
    v = os.environ.get(name)
    return None if v is None else v.strip()


def flag_state(name: str) -> Optional[bool]:
    """True/False when the switch is set, None when it is not."""
    v = _env(name)
    if v is None or v == "":
        return None
    return v.lower() not in _FALSE


@dataclass(frozen=True)
class Decl:
    id: str
    label: str
    group: str
    kind: str = "native"
    what: str = ""
    probe: str = "http"                  # http | tcp | self | postgres | ingest | freshness
    url_env: Tuple[str, ...] = ()
    default_url: str = ""                # used only once the service is enabled by something
    path: str = ""                       # appended to the base address
    flag_env: Tuple[str, ...] = ()       # a truthy value enables, a false value turns it `off`
    saved: str = ""                      # connector/service name saved from the web UI (any user)
    always: bool = False                 # core: enabled without any setting
    critical: bool = False
    flag_prefixes: Tuple[str, ...] = ()  # `<PREFIX>*_ENABLED` flags this declaration speaks for (coverage test)
    probe_fn: Optional[Callable[[], Any]] = None


_DECLS: Dict[str, Decl] = {}


def declare(**kw) -> Decl:
    """Register one service. Idempotent per id (a later call replaces the earlier one)."""
    d = Decl(**kw)
    if d.group not in GROUPS or d.kind not in KINDS:
        raise ValueError(f"service_health: bad group/kind for {d.id}")
    _DECLS[d.id] = d
    return d


def declarations() -> List[Decl]:
    from . import service_health_decls  # noqa: F401  (registers the built-ins on first use)
    return list(_DECLS.values())


def _saved_url(service: str) -> Tuple[bool, str]:
    """(is there any saved connection, its address). Server-side only: the address never leaves this module."""
    try:
        from .identity import registry
        for (user, name), v in (registry().get("services") or {}).items():
            if name == service and v:
                return True, str((v.get("url") if isinstance(v, dict) else "") or "").strip()
    except Exception:  # noqa: BLE001 - an unreadable registry says nothing
        pass
    return False, ""


def resolve(d: Decl) -> Tuple[str, str]:
    """-> (state, base_url) with state in on | off | unconfigured. The base address stays inside the server."""
    override = _env("HEALTH_URL_" + re.sub(r"[^A-Z0-9]", "_", d.id.upper()))
    if override:
        return "on", override
    url = next((v for v in (_env(n) for n in d.url_env) if v), "")
    # A URL variable set to the empty string on purpose means «off» (RERANK_URL="" is the reranker switched off).
    if not url and any(_env(n) == "" for n in d.url_env) and d.always:
        return "off", ""
    flags = [flag_state(n) for n in d.flag_env]
    if any(f is False for f in flags) and not any(f for f in flags) and not url:
        return "off", ""        # explicitly switched off: known, listed, never red
    saved, saved_url = _saved_url(d.saved) if d.saved else (False, "")
    enabled = d.always or bool(url) or saved or any(f for f in flags)
    if not enabled:
        return "unconfigured", ""
    return "on", url or saved_url or d.default_url


def _base(url: str, d: Decl) -> str:
    u = url.rstrip("/")
    if u.startswith("wss://"):
        u = "https://" + u[6:]
    elif u.startswith("ws://"):
        u = "http://" + u[5:]
    return u + d.path


def _code_for(exc: BaseException) -> str:
    if isinstance(exc, httpx.TimeoutException):
        return "timeout"
    if isinstance(exc, httpx.ConnectError):
        s = str(exc).lower()
        return "dns" if ("name or service" in s or "resolve" in s or "nodename" in s) else "refused"
    if isinstance(exc, httpx.HTTPError):
        return "network"
    return "error"


async def _probe_http(client: httpx.AsyncClient, url: str) -> Tuple[str, Optional[str], int]:
    t0 = time.monotonic()
    try:
        r = await client.get(url)
        ms = int((time.monotonic() - t0) * 1000)
        # <500 counts as alive: many services answer 401/404 on a route without credentials.
        if r.status_code >= 500:
            return "degraded", f"http_{r.status_code}", ms
        return ("degraded", "slow", ms) if ms >= SLOW_MS else ("up", None, ms)
    except Exception as e:  # noqa: BLE001 - only the CODE leaves this function, never the message (it holds the address)
        return "down", _code_for(e), int((time.monotonic() - t0) * 1000)


async def _probe_tcp(url: str) -> Tuple[str, Optional[str], int]:
    t0 = time.monotonic()
    sp = urlsplit(url if "//" in url else "//" + url)
    port = sp.port or {"https": 443, "wss": 443}.get(sp.scheme, 80)
    try:
        _r, w = await asyncio.wait_for(asyncio.open_connection(sp.hostname, port), TIMEOUT)
        w.close()
        return "up", None, int((time.monotonic() - t0) * 1000)
    except asyncio.TimeoutError:
        return "down", "timeout", int((time.monotonic() - t0) * 1000)
    except Exception:  # noqa: BLE001
        return "down", "refused", int((time.monotonic() - t0) * 1000)


def _pg_probe() -> Tuple[str, Optional[str], int]:
    from .store import get_pg_conn
    t0 = time.monotonic()
    try:
        conn = get_pg_conn()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
        finally:
            conn.close()
        return "up", None, int((time.monotonic() - t0) * 1000)
    except Exception:  # noqa: BLE001
        return "down", "db_error", int((time.monotonic() - t0) * 1000)


def _ingest_probe() -> Tuple[str, Optional[str], int]:
    """The ingest has no port: its health is how recently it wrote its status row."""
    from .store import get_pg_conn
    try:
        conn = get_pg_conn()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT max(updated_at) FROM ingest_source_status")
                row = cur.fetchone()
        finally:
            conn.close()
    except Exception:  # noqa: BLE001
        return "down", "db_error", 0
    if not row or not row[0]:
        return "degraded", "never_ran", 0
    ts = row[0] if row[0].tzinfo else row[0].replace(tzinfo=timezone.utc)
    age = (datetime.now(timezone.utc) - ts).total_seconds()
    return ("up", None, 0) if age < 12 * 3600 else ("degraded", "stale", 0) if age < 48 * 3600 else ("down", "stale", 0)


def freshness_items() -> List[Dict[str, Any]]:
    """Optional host hook. `HEALTH_FRESHNESS_FILE` points at a JSON file a host job (backups, cron) writes:
    {"items": [{"id": "backup-db", "label": "Database dump", "last_ok_at": "<ISO>", "max_age_s": 90000}]}.
    No file, no rows: nothing is invented."""
    path = _env("HEALTH_FRESHNESS_FILE")
    if not path:
        return []
    try:
        import json
        doc = json.loads(open(path, encoding="utf-8").read())
        items = doc.get("items") if isinstance(doc, dict) else None
        return [i for i in (items or []) if isinstance(i, dict) and i.get("id") and i.get("last_ok_at")][:50]
    except (OSError, ValueError):
        return []


def _fresh_row(i: Dict[str, Any], now: datetime) -> Dict[str, Any]:
    try:
        ts = datetime.fromisoformat(str(i["last_ok_at"]).replace("Z", "+00:00"))
        ts = ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
        age = (now - ts).total_seconds()
        limit = float(i.get("max_age_s") or 90000)
        st, code = ("up", None) if age <= limit else ("degraded", "stale") if age <= 2 * limit else ("down", "stale")
    except (ValueError, TypeError):
        ts, st, code = None, "unknown", "bad_time"
    return {"id": f"fresh-{str(i['id'])[:40]}", "label": str(i.get("label") or i["id"])[:60], "group": "infrastructure",
            "kind": "infra", "what": "Freshness of a scheduled host job", "critical": False, "status": st,
            "code": code, "ms": None, "last_ok_at": ts.isoformat() if ts else None}


def _connector_decls() -> List[Decl]:
    """One entry per connector that has an address: no declaration needed, so a new connector shows up by itself."""
    out: List[Decl] = []
    try:
        from brain_core.connectors import registry as cat
        for key, c in sorted(cat.all_connectors().items()):
            env = getattr(c, "env", None) or {}
            fkeys = {f.get("key") for f in (getattr(c, "fields", None) or []) if isinstance(f, dict)}
            if key in RETIRED or key in _NOT_SERVICES or "url" not in (set(env) | fkeys):
                continue
            out.append(Decl(id=key, label=str(getattr(c, "label", key)), group="integrations", kind="external",
                            what=str(getattr(c, "unlocks", "") or getattr(c, "summary", ""))[:140],
                            url_env=(env["url"],) if env.get("url") else (), saved=key,
                            path=str(getattr(c, "health_path", "") or "")))
    except Exception:  # noqa: BLE001 - a broken catalogue must not take the health card down
        pass
    return out


_state: Dict[str, Any] = {"exp": 0.0, "doc": None, "last_ok": {}}
_lock: Optional[asyncio.Lock] = None


async def _one(d: Decl, client: httpx.AsyncClient) -> Dict[str, Any]:
    row: Dict[str, Any] = {"id": d.id, "label": d.label, "group": d.group, "kind": d.kind, "what": d.what,
                           "critical": d.critical, "code": None, "ms": None}
    state, url = resolve(d)
    if state == "unconfigured":
        return {**row, "status": "unconfigured"}
    if state == "off":
        return {**row, "status": "off"}
    if d.id == "siyuan":
        from . import knowledge_wiki as _kw
        if _kw.siyuan_retired():
            return {**row, "status": "off", "code": "retired", "retired": True}
    if d.probe == "self":
        res: Tuple[str, Optional[str], int] = ("up", None, 0)
    elif d.probe == "postgres":
        res = await asyncio.to_thread(_pg_probe)
    elif d.probe == "ingest":
        res = await asyncio.to_thread(_ingest_probe)
    elif not url:
        return {**row, "status": "unknown", "code": "no_address"}
    elif d.probe == "tcp":
        res = await _probe_tcp(url)
    else:
        res = await _probe_http(client, _base(url, d))
    row["status"], row["code"], row["ms"] = res
    return row


async def _compute() -> Dict[str, Any]:
    decls = {d.id: d for d in declarations()}
    for d in _connector_decls():
        decls.setdefault(d.id, d)      # an explicit declaration wins over the generic connector entry
    now = datetime.now(timezone.utc)
    async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=False) as client:
        rows = await asyncio.gather(*(asyncio.wait_for(_one(d, client), TIMEOUT + 1) for d in decls.values()),
                                    return_exceptions=True)
    services: List[Dict[str, Any]] = []
    for d, r in zip(decls.values(), rows):
        if isinstance(r, BaseException):
            r = {"id": d.id, "label": d.label, "group": d.group, "kind": d.kind, "what": d.what,
                 "critical": d.critical, "status": "down", "code": "timeout", "ms": None}
        services.append(r)
    services += [_fresh_row(i, now) for i in freshness_items()]
    last_ok = _state["last_ok"]
    stamp = now.isoformat()
    shown, hidden = [], 0
    for s in services:
        if s["status"] == "unconfigured":
            hidden += 1
            continue
        if s["status"] in ("up", "degraded"):
            last_ok[s["id"]] = s.get("last_ok_at") or stamp
        s["last_ok_at"] = s.get("last_ok_at") or last_ok.get(s["id"])
        s["checked_at"] = stamp
        s["name"] = s["id"]                      # compatibility with the first payload shape
        s["ok"] = s["status"] in ("up", "off", "unknown")
        shown.append(s)
    live = [s for s in shown if s["status"] != "off"]
    return {"services": shown, "groups": list(GROUPS),
            "ok_count": sum(1 for s in live if s["status"] == "up"), "total": len(live),
            "degraded_count": sum(1 for s in live if s["status"] == "degraded"),
            "down_count": sum(1 for s in live if s["status"] == "down"),
            "off_count": len(shown) - len(live), "not_configured": hidden, "generated_at": stamp}


async def snapshot(force: bool = False) -> Dict[str, Any]:
    """The whole answer, cached for TTL seconds (one computation at a time)."""
    global _lock
    if _lock is None:
        _lock = asyncio.Lock()
    if not force and _state["doc"] and time.monotonic() < _state["exp"]:
        return _state["doc"]
    async with _lock:
        if not force and _state["doc"] and time.monotonic() < _state["exp"]:
            return _state["doc"]
        doc = await _compute()
        _state["doc"], _state["exp"] = doc, time.monotonic() + TTL
        return doc


def reset_cache() -> None:
    _state.update(exp=0.0, doc=None, last_ok={})
