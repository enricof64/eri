# SPDX-License-Identifier: MPL-2.0
"""One status list for every integration of a person (SPEC §107).

Before this, each screen derived «connected» from a different source (the
ingest status row, eri-brain-api's own environment, the MCP `template` column, the
GitHub App) and the states lied (plan B4/B5/B6/B8). Here the server decides,
once, from every source: the connector registry (eri-brain-api, values never
leave it), the ingest runs, brain-assist's own environment, the forge tokens,
the GitHub App, the tool servers and the add-ons switched on by env. Clients
render `state`/`message` and link `configure_at`; they never compute state.
"""
from __future__ import annotations

import asyncio
import json
import os
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

from fastapi import APIRouter, Depends

from . import brain, config, himalaya, http
from .auth import Principal, require_principal
from .code import forges
from .code import github_app as ga
from .code import github_users as gu
from .errors import ApiError
from .mcp_client import store as mcp_store

router = APIRouter(prefix="/v1")

VERSION = 1
PROBE_TTL_S = 60.0
PROBE_TIMEOUT_S = 2.0
_PROBES: Dict[str, Tuple[float, bool, float]] = {}   # name -> (expires monotonic, ok, checked epoch)

SECTION = {"settings.links": "collegamenti", "settings.connectors": "servizi",
           "settings.models": "modelli", "finance.connections": "collegamenti",
           "settings.github_app": "collegamenti", "settings.spaces": "spazi"}
# Card contract (additive, SPEC §107): `reason_code` is the stable code a client translates (the Italian `message`
# stays as the fallback for old clients); `actions` say what the person can do about the card.
RECONNECT_REASONS = frozenset({"needs_reauth", "broken", "token_failed", "consent_expired", "consent_expiring"})
RETRY_REASONS = frozenset({"ingest_error", "sync_errors", "tool_error", "probe_failed", "bank_error", "bank_stale"})
OK_STATES = ("connected", "provided_by_server")
BANKS_TTL_S = 60.0
BANKS_TIMEOUT_S = 4.0
_BANKS: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}   # user -> (expires monotonic, bank rows)
TEMPLATE_OF = {"home_assistant": "home-assistant", "paperless": "paperless"}
NOTE_GITHUB = ("«Connetti GitHub» (GitHub App) dà a ERI Chat la lettura dei tuoi repository; "
               "il token GitHub o Forgejo serve a ERI Code e a Lavoro.")
INGEST_FAILED = ("needs_action", "ingest_error", "Ultima importazione non riuscita")
OFF = ("off", "not_set", "Non collegato")
NOT_INSTALLED = ("unavailable", "not_installed", "Non disponibile su questo server")


def reset_cache() -> None:
    _PROBES.clear()
    _BANKS.clear()


def _iso(x: Any) -> Optional[str]:
    if isinstance(x, (int, float)) and x:
        return datetime.fromtimestamp(x, timezone.utc).isoformat()
    return x if isinstance(x, str) and x else None


def _item(id: str, name: str, kind: str, st: Tuple[str, str, str], route: str, *,
          focus: str = "", provided_by: str = "", used_by: Any = (), verified: bool = True,
          checked_at: Any = None, note: str = "", template: str = "", last_ok: Any = None,
          reason_args: Optional[Dict[str, Any]] = None, error_code: str = "",
          web_override: Optional[str] = None) -> Dict[str, Any]:
    web = None
    if route == "settings.tools":
        web = "/?studio=tools" + (f"&focus={quote(focus, safe='')}" if focus else "")
    elif route != "server.env":
        web = f"/?settings={SECTION[route]}" + (f"&focus={quote(focus, safe='')}" if focus else "")
    if web_override:
        web = web_override
    state, reason, message = st
    checked = _iso(checked_at)
    # last time it was seen working: the check time while it works, otherwise only what a source says explicitly
    ok_at = _iso(last_ok) or (checked if state in OK_STATES else None)
    return {"id": id, "name": name, "kind": kind, "state": state, "reason": reason, "message": message,
            "reason_code": reason, "reason_args": reason_args or {},
            "error": ({"code": error_code or reason, "hint_key": f"tab.sistema.int.reason.{reason}"}
                      if state == "needs_action" else None),
            "last_ok_at": ok_at, "actions": _actions(state, reason, route, web),
            "configure_at": {"route": route, "web": web}, "provided_by": provided_by,
            "used_by": list(used_by), "verified": verified, "checked_at": checked, "note": note,
            "template": template or None}


def _actions(state: str, reason: str, route: str, web: Optional[str]) -> List[Dict[str, Any]]:
    """What the person can do about a card: `reconnect` (go to the place that re-links it), `retry` (look again,
    no destination) and `configure` (open its settings). Server-environment items have no `configure`."""
    out: List[Dict[str, Any]] = []
    if state == "needs_action" and reason in RECONNECT_REASONS:
        out.append({"id": "reconnect", "route": route, "web": web})
    elif state == "needs_action" and reason in RETRY_REASONS:
        out.append({"id": "retry", "route": None, "web": None})
    if route != "server.env":
        out.append({"id": "configure", "route": route, "web": web})
    return out


# ── A. connectors of the catalog (eri-brain-api /v1/internal/integrations) ───────
def _connector_state(c: Dict[str, Any], is_primary: bool,
                     by_key: Dict[str, Dict[str, Any]]) -> Tuple[Tuple[str, str, str], str, bool]:
    """(state, provided_by, verified) of one catalog connector, first rule wins."""
    ing = c.get("ingest") or None
    failed = bool(ing and ing.get("error"))
    shared = c.get("scope") == "shared"
    if c.get("row") or (c.get("env") and (shared or is_primary)):
        src = "registry" if c.get("row") else "server:eri-brain-api"
        if c.get("missing"):
            return ("needs_action", "missing_fields", "Mancano: " + ", ".join(c["missing"])), src, True
        if failed:
            return INGEST_FAILED, src, True
        if c.get("row"):
            return ("connected", "registry", "Collegato"), src, True
        return ("provided_by_server", "server_env", "Fornito dal server (eri-brain-api)"), src, True
    other = by_key.get(c.get("reuses") or "")
    if other and is_primary and (other.get("row") or other.get("env")):
        st = INGEST_FAILED if failed else (
            "connected", "reuses", f"Usa le credenziali di {other.get('label') or other.get('key')}")
        return st, f"connector:{other.get('key')}", True
    svc = c.get("provided_by") or ""
    if is_primary and svc == "brain-assist":
        s = config.settings()
        ok = (c["key"] == "home_assistant" and bool(s.ha_url and s.ha_token)) or \
             (c["key"] == "email" and himalaya.configured())
        if ok:
            return ("provided_by_server", "server_env", "Fornito dal server (brain-assist)"), \
                   "server:brain-assist", True
    elif is_primary and svc and svc != "eri-brain-ingest":
        # media-agent's environment is not readable from here: a declaration
        return ("provided_by_server", "server_declared", f"Fornito dal server ({svc})"), \
               f"server:{svc}", False
    if is_primary and ing:      # the ingest ran with credentials held elsewhere
        who = svc or "eri-brain-ingest"
        if failed:
            return INGEST_FAILED, f"server:{who}", True
        return ("provided_by_server", "ingest_ran", f"Fornito dal server ({who})"), f"server:{who}", True
    return OFF, "", True


def _connectors(data: Dict[str, Any], uid: str) -> List[Dict[str, Any]]:
    conns = [c for c in data.get("connectors") or [] if isinstance(c, dict) and c.get("key")]
    by_key = {c["key"]: c for c in conns}
    is_primary = uid == data.get("primary")
    out = []
    for c in conns:
        per_user = c.get("scope") == "per_user"
        route = ("settings.links" if per_user else
                 "settings.models" if c.get("category") == "ai" else "settings.connectors")
        st, src, verified = _connector_state(c, is_primary, by_key)
        tmpl = TEMPLATE_OF.get(c["key"], "")
        out.append(_item(c["key"], c.get("label") or c["key"], "personal" if per_user else "server", st,
                         route, focus=c["key"], provided_by=src, used_by=c.get("consumers") or (),
                         verified=verified, checked_at=(c.get("ingest") or {}).get("last_completed_at"),
                         template=tmpl, reason_args=_connector_args(c, st[1], by_key)))
    return out


def _connector_args(c: Dict[str, Any], reason: str, by_key: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """Values a translated sentence needs (field names, the connector whose credentials are reused): never a secret."""
    if reason == "missing_fields":
        return {"fields": [str(x) for x in c.get("missing") or []]}
    if reason == "reuses":
        o = by_key.get(c.get("reuses") or "") or {}
        return {"name": str(o.get("label") or o.get("key") or "")}
    return {}


# ── B. GitHub: the App (ERI Chat) and the person's «Connetti GitHub» ────────
def _github(uid: str) -> List[Dict[str, Any]]:
    used = ("eri-chat", "eri-code")
    enabled = ga.enabled()
    cfg = gu.oauth() if enabled else None
    dev = gu.device_cfg() is not None
    if not enabled and not dev:
        app = _item("github_app", "GitHub App", "server", ("off", "disabled", "GitHub App spenta su questo server"),
                    "server.env", provided_by="github_app", used_by=used)
    elif cfg is None and not dev:
        app = _item("github_app", "GitHub App", "server",
                    ("unavailable", "no_github_app", "Non disponibile su questo server: manca la GitHub App"),
                    "settings.github_app", focus="github-app", provided_by="github_app", used_by=used)
    else:
        app = _item("github_app", "GitHub App", "server", ("connected", "registry", "Configurata"),
                    "settings.github_app", focus="github-app", provided_by="github_app", used_by=used)
    if cfg is None and not dev:
        st = ("unavailable", "no_github_app", "Manca la GitHub App: ERI Chat non ha gli strumenti GitHub")
    else:
        row = gu.user_row(uid)
        st = OFF if row is None else (("needs_action", "broken", "Da ricollegare") if row.get("broken")
                                      else ("connected", "registry", "Collegato"))
    me = _item("github_connect", "Connetti GitHub", "personal", st, "settings.links", focus="github",
               provided_by="github_app", used_by=("eri-chat",), note=NOTE_GITHUB, template="github")
    return [app, me]


# ── B2. Google calendars (SPEC §310): counts from eri-brain-api, never an account ─
def _google(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    g = (data or {}).get("google") or {}
    if not g.get("available"):
        return []                               # not offered here: no row, no noise
    if g.get("needs_reauth"):
        st = ("needs_action", "needs_reauth", "Da ricollegare: Google non lascia più leggere un account")
    elif g.get("errors"):
        st = ("needs_action", "sync_errors", "Alcuni calendari Google non si sincronizzano")
    elif g.get("accounts"):
        st = ("connected", "registry", "Collegato")
    else:
        st = OFF
    return [_item("google", "Calendari Google", "personal", st, "settings.links", focus="google",
                  provided_by="registry", used_by=("eri-brain-api",))]


# ── B3. bank feeds of ERI Finance (read-only; the detailed card stays in the Finance page) ──
# The sentences below are English fallbacks: clients translate `reason_code` from their catalogues.
def _bank_item(c: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    ref = str(c.get("ref") or "")
    if not ref:
        return None
    consent = c.get("consent") if isinstance(c.get("consent"), dict) else {}
    err = c.get("last_error") if isinstance(c.get("last_error"), dict) else {}
    err_code = str(err.get("code") or "")[:40]
    args: Dict[str, Any] = {}
    if consent.get("state") == "expired" or err_code == "consent_expired":
        st = ("needs_action", "consent_expired", "The bank's consent has ended: link the bank again")
    elif consent.get("state") == "expiring":
        st = ("needs_action", "consent_expiring", "The bank's consent ends soon")
        args = {"days": max(0, int(consent.get("days_left") or 0))}
    elif err_code:
        st = ("needs_action", "bank_error", "The last sync failed")
    elif c.get("stale"):
        st = ("needs_action", "bank_stale", "No new data for several days")
    elif c.get("paused"):
        st = ("connected", "bank_paused", "Sync paused")
    else:
        st = ("connected", "registry", "Collegato")
    # the same Finance page the apps already open; `finance` is the dashboard section id
    return _item(f"bank:{ref}", str(c.get("bank") or c.get("institution_id") or "Bank")[:80], "bank", st,
                 "finance.connections", provided_by="finance", used_by=("eri-finance",),
                 checked_at=c.get("last_ok_at"), last_ok=c.get("last_ok_at"), reason_args=args,
                 error_code=err_code, web_override="/?tab=finanza")


async def _banks(p: Principal, uid: str) -> List[Dict[str, Any]]:
    """The caller's own bank feeds, from the finance service's read contract. Cached for a minute and bounded in
    time: a slow or absent finance service must never slow `/v1/integrations`. Not linked / off / not registered = no rows."""
    from . import finance           # the area's public API (tests/test_import_cycles.py)
    if not finance.enabled() or uid != p.user_id:
        return []
    now = time.monotonic()
    hit = _BANKS.get(uid)
    if hit and hit[0] > now:
        return hit[1]
    try:
        d = await asyncio.wait_for(finance.view_data(p, "native/connections"), BANKS_TIMEOUT_S)
    except ApiError as e:
        if e.status_code in (404, 409, 501):
            _BANKS[uid] = (now + BANKS_TTL_S, [])
            return []
        raise
    rows = [it for it in (_bank_item(c) for c in d.get("connections") or [] if isinstance(c, dict)) if it]
    _BANKS[uid] = (now + BANKS_TTL_S, rows)
    return rows


# ── C. forge tokens (ERI Code, Lavoro) ──────────────────────────────────────
def _forge(r: Dict[str, Any], prefix: str, kind: str, route: str, focus: str) -> Dict[str, Any]:
    github = r.get("provider") == "github"
    check = json.loads(r.get("check_json") or "{}")
    if check.get("ok"):
        st, verified = ("connected", "token_ok", "Token valido"), True
    elif "ok" in check:
        st, verified = ("needs_action", "token_failed", "Token rifiutato o scaduto"), True
    else:
        st, verified = ("connected", "token_unchecked", "Token salvato (non ancora verificato)"), False
    name = r.get("label") or (("GitHub" if github else "Forgejo") + " · token")
    tmpl = "github" if github else ""
    return _item(f"{prefix}:{r['id']}", name, kind, st, route, focus=focus, provided_by="forge",
                 used_by=("eri-code", "work"), verified=verified, checked_at=check.get("checked"),
                 last_ok=check.get("checked") if check.get("ok") else None,
                 note=NOTE_GITHUB if github else "", template=tmpl)


def _forges(uid: str, p: Principal) -> List[Dict[str, Any]]:
    out = [_forge(r, "forge", "personal", "settings.links", "forges")
           for r in forges.rows(uid) if r.get("kind") not in forges.APP_KINDS]
    sp = getattr(p, "space", None)
    if sp is not None:
        out += [_forge(r, "space-forge", "space", "settings.spaces", sp.id)
                for r in forges.space_rows(sp.id) if r and r.get("kind") not in forges.APP_KINDS]
    return out


# ── D. MCP / OpenAPI tool servers ───────────────────────────────────────────
def _tools(uid: str) -> List[Dict[str, Any]]:
    out = []
    for s in mcp_store.for_owners([uid], None):
        st = (("off", "disabled", "Spento") if not s.get("enabled") else
              ("needs_action", "tool_error", "Ultima chiamata non riuscita") if s.get("last_error") else
              ("connected", "tools_ok", "Attivo"))
        seen = s.get("last_ok_at") or s.get("tools_fetched_at")
        out.append(_item(f"tool:{s['slug']}", s.get("name") or s["slug"], "tool_server", st, "settings.tools",
                         focus=s["slug"], provided_by="registry", used_by=("eri-chat",),
                         verified=bool(seen), checked_at=seen, last_ok=s.get("last_ok_at")))
    return out


# ── E. add-ons switched on by the server environment ───────────────────────
async def _probe(name: str, url: str) -> Tuple[bool, float]:
    now = time.monotonic()
    hit = _PROBES.get(name)
    if hit and hit[0] > now:
        return hit[1], hit[2]
    try:
        r = await http.client().get(url, timeout=PROBE_TIMEOUT_S, follow_redirects=False)
        ok = r.status_code < 400
    except Exception:  # noqa: BLE001 - unreachable, timeout, bad URL: all «not responding»
        ok = False
    _PROBES[name] = (now + PROBE_TTL_S, ok, time.time())
    return ok, _PROBES[name][2]


async def _addons() -> List[Dict[str, Any]]:
    s = config.settings()
    tiles = s.map_tiles_url.replace("{z}", "0").replace("{x}", "0").replace("{y}", "0")
    ocr_url = os.getenv("OCR_PROXY_URL", "").strip().rstrip("/")
    probed = [("kiwix", "Kiwix (Wikipedia offline)", s.kiwix_url and s.kiwix_url + "/", ("eri-chat", "eri-code")),
              ("valhalla", "Valhalla (percorsi offline)", s.valhalla_url and s.valhalla_url + "/status", ("eri-chat",)),
              ("map_tiles", "Mappe (tessere)", tiles, ("eri-chat", "artifacts"))]
    if ocr_url:
        probed.append(("ocr", "OCR documenti", ocr_url + "/health", ("documents",)))
    res = iter(await asyncio.gather(*[_probe(n, u) for n, _, u, _ in probed if u]))
    out = []
    for n, label, url, used in probed:
        if not url:
            out.append(_item(n, label, "addon", NOT_INSTALLED, "server.env", provided_by="env", used_by=used))
            continue
        ok, at = next(res)
        st = ("provided_by_server", "probe_ok", "Attivo") if ok else \
             ("unavailable", "probe_failed", "Configurato ma non risponde") if n == "ocr" else \
             ("needs_action", "probe_failed", "Configurato ma non risponde")
        out.append(_item(n, label, "addon", st, "server.env", provided_by="env", used_by=used, checked_at=at))
    out.append(_image_gen_item())
    reasoning = os.getenv("ASSIST_REASONING_PARAMS", "").strip() or os.getenv("ASSIST_REASONING_LEVELS", "").strip()
    env_only = [("voice_stt", "Trascrizione vocale", bool(s.stt_model or s.stt_base), NOT_INSTALLED, ("voice",)),
                ("voice_tts", "Voce di ERI", bool(s.tts_model or s.tts_base), NOT_INSTALLED, ("voice",)),
                ("reasoning", "Livelli di ragionamento", bool(reasoning),
                 ("off", "default", "Predefinito del modello"), ("eri-chat",)),
                ("weather", "Meteo", bool(s.weather_enabled), ("off", "disabled", "Spento"), ("eri-chat",))]
    for n, label, on, unset, used in env_only:
        st = ("provided_by_server", "server_env", "Attivo") if on else unset
        out.append(_item(n, label, "addon", st, "server.env", provided_by="env", used_by=used))
    return out


def _image_gen_item() -> Dict[str, Any]:
    """«Generazione immagini» (SPEC §711): read-only like the other server functions, set in the server's
    environment. Shows the model alias and the last use; never the backend's address or a key."""
    from .tools import image_gen
    if not image_gen.enabled():
        st, note, at = ("off", "disabled", "Spento"), "", None
    elif not image_gen.model():
        st, note, at = ("needs_action", "not_set", "Manca IMAGE_MODEL"), "", None
    else:
        last = image_gen.last_use()
        st = ("provided_by_server", "server_env", "Attivo")
        note = f"Modello: {image_gen.model()}" + (" (a pagamento)" if image_gen.is_paid() else "")
        at = last["ts"] if last else None
        if last:
            note += "; ultimo uso " + ("riuscito" if last.get("ok") else "non riuscito")
        else:
            note += "; mai usata"
    return _item("image_gen", "Generazione immagini", "addon", st, "server.env", provided_by="env",
                 used_by=("eri-chat",), checked_at=at, note=note)


def _web_base() -> Optional[str]:
    w = os.getenv("WEB_PUBLIC_URL", "").strip().rstrip("/")
    return w if w.startswith("https://") else None


@router.get("/integrations")
async def list_integrations(user_id: Optional[str] = None, p: Principal = Depends(require_principal)):
    """Every integration of `user_id` (default: the caller) with its real state.
    A part that cannot be read is named in `errors` and its rows are left out:
    one broken store never fails the whole list. No secret, URL or host name."""
    uid = p.ensure(user_id)
    items: List[Dict[str, Any]] = []
    errors: List[str] = []
    try:
        data = await brain._req("GET", brain._m("/v1/internal/integrations"), params={"user_id": uid}, timeout=10)
        items += _connectors(data if isinstance(data, dict) else {}, uid)
        items += _google(data if isinstance(data, dict) else {})
    except ApiError:
        errors.append("registry")
    for name, part in (("github", lambda: _github(uid)), ("forges", lambda: _forges(uid, p)),
                       ("tools", lambda: _tools(uid))):
        try:
            items += part()
        except Exception:  # noqa: BLE001 - see the docstring
            errors.append(name)
    try:
        items += await _banks(p, uid)
    except Exception:  # noqa: BLE001 - a missing finance service is not an error of the list; a broken one is named
        errors.append("banks")
    try:
        items += await _addons()
    except Exception:  # noqa: BLE001
        errors.append("addons")
    return {"version": VERSION, "user_id": uid, "generated_at": datetime.now(timezone.utc).isoformat(),
            "web_base": _web_base(), "items": items, "errors": errors}


# ── what the system prompt says about the person's sources (SPEC §114) ──────
# Configured = connected, provided by the server, or configured with a failed
# last import (the data is in the Brain all the same). `needs_action` for
# missing fields and `off`/`unavailable` say nothing: a state that flips with
# a transient error must not rewrite the cached prompt.
PROMPT_STATES = ("connected", "provided_by_server")


def _feeds_brain(it: Dict[str, Any]) -> bool:
    return "eri-brain-ingest" in (it.get("used_by") or []) and (
        it["state"] in PROMPT_STATES or it["reason"] == INGEST_FAILED[1])


async def brain_sources(uid: str) -> List[str]:
    """Labels of the connectors that bring this person's data into the Brain,
    sorted by connector key (a fixed order: the line changes only when the
    configuration does). Never raises: no data = no line."""
    try:
        data = await brain.integrations_status(uid)
        items = sorted(_connectors(data, uid), key=lambda it: it["id"])
    except Exception:  # noqa: BLE001 - the prompt must never fail on this
        # N17: a hiccup keeps the last good line (an hour at most) instead of dropping «Sources indexed in the Brain»
        old = _SOURCES_LAST.get(uid)
        return list(old[1]) if old and time.monotonic() - old[0] < 3600 else []
    out = list(dict.fromkeys(it["name"] for it in items if _feeds_brain(it)))
    _SOURCES_LAST[uid] = (time.monotonic(), out)
    return out


_SOURCES_LAST: Dict[str, Any] = {}
