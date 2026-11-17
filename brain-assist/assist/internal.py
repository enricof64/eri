"""Endpoint interni server-a-server (P9 §4.4).

- `POST /v1/internal/push/{rotta}` — **compatibile con i webhook di Hermes**
  (`/webhooks/push-<utente>`): stesso corpo `{"message": "..."}`, stessa firma
  `X-Hub-Signature-256: sha256=<hex HMAC-SHA256 del corpo grezzo>`. Gli script
  che oggi parlano a Hermes cambiano SOLO l'URL. Risponde **200 solo se almeno
  un canale ha consegnato**, altrimenti 502 (come il `deliver_only` di Hermes),
  cosi' chi guarda l'esito smette di credere di aver avvisato.
- `POST /v1/internal/jobs/{nome}` — lanciato dal cron dell'host via `hc-run`
  (token di servizio `INTERNAL_TOKEN`). Esito `{status, delivered, detail}`;
  HTTP 200 solo con `status == "ok"`, cosi' `curl -f` fa fallire il ping.
- `GET /v1/internal/status` — contatori delle notifiche, ultimo esito dei job,
  lavori in background: la parte «contro la cecita' silenziosa» (§4.9).

Segreti mai nel repo: rotte e segreti da variabili d'ambiente o da file
(`PUSH_ROUTE_SECRETS_FILE`, `INTERNAL_TOKEN_FILE`) fuori da git.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
import time
from typing import Any, Dict, Optional, Tuple
from urllib.parse import parse_qsl

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from . import jobs, notify, owner
from .errors import ApiError

log = logging.getLogger("brain-assist.internal")

router = APIRouter(prefix="/v1/internal")

MAX_BODY = 64 * 1024
_ROUTE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")

# Rotte di Hermes da coprire. `push` (senza suffisso) e' l'URL scritto A MANO
# in monica-avatar-proposal.py, photo-geo-backfill.py e nel default di
# health_insights.py: su Hermes quella rotta NON esiste (404 da sempre), qui
# la si accetta con lo stesso segreto di push-alice, cosi' quei push
# ricominciano ad arrivare quando l'URL viene cambiato.
# La rotta personale del proprietario si chiama `push-<user_id>` (storicamente
# `push-<nome>` su Hermes): il nome e il segreto PUSH_ROUTE_SECRET_PUSH_<ID>
# seguono l'utente primario (assist/owner.py), niente nomi nel sorgente.
# `user: None` = l'utente primario, risolto quando la rotta viene letta.
DEFAULT_ROUTES: Dict[str, Dict[str, Any]] = {
    "push": {"user": None, "category": "job", "secret_route": "push-{owner}"},
    # Ex `/webhooks/infra` di Hermes (P9, spegnimento 2026-10-08): cron
    # dell'host (cron-monitor, backup, sb-scripts-drift), diun, n8n
    # (infra-notify, Error to Hermes Infra) e un eventuale canale Healthchecks.
    # Corpo «infra» invece di `{"message"}`; diun firma con un token statico
    # (`X-Gitlab-Token`, busybox senza openssl): accettato SOLO su questa rotta.
    "infra": {"user": None, "category": "job", "format": "infra", "token_header": True,
              "title": "Infrastruttura"},
}

# Esiti «buoni» dei mittenti infra: si accettano e non si notificano (su
# Hermes finivano tutti scartati; un successo al giorno per job sul telefono
# sarebbe rumore: i successi li vede gia' Healthchecks).
_INFRA_OK = {"ok", "success", "succeeded", "up", "resolved", "info", ""}
INFRA_CONTENT_TTL = 3600.0


def infra_message(payload: Dict[str, Any]) -> Tuple[Optional[str], str]:
    """Corpo infra -> (testo della notifica | None se da non notificare, titolo).

    Formati accettati (quelli che arrivavano a Hermes):
    - `{"message": ...}` come le altre rotte;
    - Healthchecks: `{"event_type": "down", "job": ..., "last_output": ...}`;
    - script/n8n/diun: `{"name", "status", "source", "output", "error"}`.
    """
    def s(k: str, n: int = 600) -> str:
        return str(payload.get(k) or "").strip()[:n]
    if s("message"):
        return s("message", 4000), str(payload.get("title") or "Infrastruttura")[:120]
    if "event_type" in payload:
        if s("event_type").lower() != "down":
            return None, ""
        body = f"Il job «{s('job', 120) or '?'}» risulta FALLITO (Healthchecks)."
        if s("last_output"):
            body += "\n" + s("last_output", 1500)
        return body, f"Job fallito: {s('job', 80) or '?'}"
    name, status, source = s("name", 120) or "job", s("status", 40).lower(), s("source", 40).lower()
    if source == "diun":
        return (s("output", 1000) or "Nuova immagine disponibile."), "Aggiornamento disponibile"
    if status in _INFRA_OK:
        return None, ""
    body = f"«{name}»: {status}" + (f" ({source})" if source else "")
    for k in ("output", "error"):
        if s(k):
            body += "\n" + s(k, 1500)
    return body, f"Problema: {name}"


# ── configurazione ──────────────────────────────────────────────────────────

def _read_file(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def routes() -> Dict[str, Dict[str, Any]]:
    """Rotte: default + `PUSH_ROUTES` (JSON, opzionale) che le estende o sostituisce."""
    me = owner.user_id()
    out: Dict[str, Dict[str, Any]] = {f"push-{me}": {"user": me, "category": "job"}}
    for k, v in DEFAULT_ROUTES.items():
        d = dict(v)
        if d.get("user") is None:
            d["user"] = me
        if d.get("secret_route"):
            d["secret_route"] = d["secret_route"].format(owner=me)
        out[k] = d
    raw = os.getenv("PUSH_ROUTES", "").strip()
    if raw:
        try:
            extra = json.loads(raw)
            for k, v in (extra or {}).items():
                if _ROUTE_RE.match(k) and isinstance(v, dict) and v.get("user"):
                    out[k] = v
        except ValueError:
            log.error("PUSH_ROUTES non e' JSON valido: ignorata")
    return out


def _env_name(route: str) -> str:
    return "PUSH_ROUTE_SECRET_" + re.sub(r"[^A-Z0-9]", "_", route.upper())


def route_secret(route: str) -> str:
    """Segreto HMAC della rotta: file JSON `{rotta: segreto}` oppure
    `PUSH_ROUTE_SECRET_<ROTTA>` (trattini -> underscore). Vuoto = rotta chiusa."""
    cfg = routes().get(route) or {}
    name = cfg.get("secret_route") or route
    f = os.getenv("PUSH_ROUTE_SECRETS_FILE", "").strip()
    if f:
        try:
            data = json.loads(_read_file(f) or "{}")
            if isinstance(data, dict) and data.get(name):
                return str(data[name])
        except ValueError:
            log.error("PUSH_ROUTE_SECRETS_FILE non e' JSON valido")
    return os.getenv(_env_name(name), "").strip()


def internal_token() -> str:
    tok = os.getenv("INTERNAL_TOKEN", "").strip()
    if not tok and os.getenv("INTERNAL_TOKEN_FILE"):
        tok = _read_file(os.environ["INTERNAL_TOKEN_FILE"])
    return tok


def require_internal(request: Request) -> None:
    """Token di servizio per job e stato. Fail-closed: senza token
    configurato gli endpoint rispondono 503, non si aprono."""
    expected = internal_token()
    if not expected:
        raise ApiError(503, "internal.not_configured", "INTERNAL_TOKEN is not configured")
    raw = request.headers.get("authorization", "") or ""
    got = raw[7:].strip() if raw[:7].lower() == "bearer " else ""
    if not got or not hmac.compare_digest(got.encode(), expected.encode()):
        raise ApiError(401, "auth.invalid", "invalid internal token")


# ── firma (identica a Hermes: gateway/platforms/webhook.py) ─────────────────

def sign(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def valid_signature(secret: str, body: bytes, header: str) -> bool:
    if not header:
        return False
    return hmac.compare_digest(header.strip().encode(), sign(secret, body).encode())


# ── antiduplicato e limite di frequenza (come Hermes, in memoria) ───────────
_SEEN: Dict[str, float] = {}
_HITS: Dict[str, list] = {}
RATE_PER_MIN = 30
DEDUP_TTL = 3600.0


def _dup(delivery_id: str, now: float) -> bool:
    for k in [k for k, t in _SEEN.items() if now - t > DEDUP_TTL]:
        _SEEN.pop(k, None)
    if delivery_id in _SEEN:
        return True
    _SEEN[delivery_id] = now
    return False


def _rate_ok(route: str, now: float) -> bool:
    hits = [t for t in _HITS.get(route, []) if now - t < 60]
    if len(hits) >= RATE_PER_MIN:
        _HITS[route] = hits
        return False
    hits.append(now)
    _HITS[route] = hits
    return True


def reset_state() -> None:
    _SEEN.clear()
    _HITS.clear()


# ── POST /v1/internal/push/{rotta} ──────────────────────────────────────────

def _err(status: int, msg: str, **extra) -> JSONResponse:
    return JSONResponse({"error": msg, **extra}, status_code=status)


@router.post("/push/{route}")
async def push_compat(route: str, request: Request):
    cfg = routes().get(route)
    if not cfg:
        return _err(404, f"Unknown route: {route}")
    secret = route_secret(route)
    if not secret:
        log.error("rotta push %s senza segreto: richiesta rifiutata", route)
        return _err(403, "Webhook route is missing an HMAC secret")
    if (request.headers.get("content-length") or "0").isdigit() and \
            int(request.headers.get("content-length") or 0) > MAX_BODY:
        return _err(413, "Payload too large")
    raw = await request.body()
    if len(raw) > MAX_BODY:
        return _err(413, "Payload too large")
    signed = valid_signature(secret, raw, request.headers.get("x-hub-signature-256", ""))
    if not signed and cfg.get("token_header"):
        tok = (request.headers.get("x-gitlab-token") or "").strip()
        signed = bool(tok) and hmac.compare_digest(tok.encode(), secret.encode())
    if not signed:
        log.warning("firma non valida per la rotta push %s", route)
        return _err(401, "Invalid signature")
    now = time.time()
    if not _rate_ok(route, now):
        return _err(429, "Rate limit exceeded")
    try:
        payload = json.loads(raw)
    except ValueError:
        try:
            payload = dict(parse_qsl(raw.decode("utf-8")))
        except UnicodeDecodeError:
            return _err(400, "Cannot parse body")
    if not isinstance(payload, dict):
        return _err(400, "Cannot parse body")
    title = ""
    if cfg.get("format") == "infra":
        # SPEC §164: with proactive ERI on, the alert enters the event inbox
        # (rules, coalescing, then ONE diagnosis with its approve button)
        # instead of a push per alert; an «up» closes the waiting «down».
        from .proactive import engine as proactive
        if cfg.get("user") == proactive.infra_user() and proactive.infra_active():
            return JSONResponse({"route": route, "proactive": True, **proactive.ingest_infra(payload, now)})
        message, title = infra_message(payload)
        if message is None:
            return JSONResponse({"status": "ignored", "route": route,
                                 "reason": "esito positivo o evento non di guasto"})
        # Lo stesso avviso ripetuto entro un'ora (diun a ogni giro, un job che
        # rifallisce) arriva una volta sola.
        ckey = f"{route}:c:" + hashlib.sha256(message.encode()).hexdigest()[:24]
        if _dup(ckey, now):
            return JSONResponse({"status": "duplicate", "route": route})
    else:
        message = str(payload.get("message") or "").strip()
        ckey = ""
    if not message:
        return _err(422, "Missing 'message'")
    delivery_id = (request.headers.get("x-github-delivery") or request.headers.get("x-request-id")
                   or "")
    if delivery_id and _dup(f"{route}:{delivery_id}", now):
        return JSONResponse({"status": "duplicate", "delivery_id": delivery_id})
    # Campi in piu' (facoltativi, assenti nei mittenti di oggi): titolo,
    # categoria, deep link. Il corpo minimo resta quello di Hermes.
    # `approval` e' riservata alle richieste vere di approvals.py: un mittente
    # esterno non deve poter far comparire sul telefono una notifica che
    # sembra una richiesta di ERI da approvare.
    category = payload.get("category") if payload.get("category") in notify.CATEGORIES \
        and payload.get("category") != "approval" else cfg.get("category", "job")
    res = await notify.notify(cfg["user"], {
        "title": str(payload.get("title") or title or cfg.get("title") or "ERI")[:120],
        "body": message, "deep_link": payload.get("deep_link") or cfg.get("deep_link"),
        "priority_hint": payload.get("priority_hint") or payload.get("priority") or cfg.get("priority_hint")},
        channel=cfg.get("channel"), category=category, source=f"push:{route}")
    out = {"status": "delivered" if res.delivered else "error", "route": route,
           "delivered": res.delivered_count, "delivery": res.as_dict()}
    if delivery_id:
        out["delivery_id"] = delivery_id
    if not res.delivered:
        out["error"] = "Delivery failed"
        if delivery_id:
            _SEEN.pop(f"{route}:{delivery_id}", None)   # un nuovo tentativo deve poter passare
        if ckey:
            _SEEN.pop(ckey, None)
        return JSONResponse(out, status_code=502)
    return JSONResponse(out)


# ── POST /v1/internal/notify ────────────────────────────────────────────────

@router.post("/notify")
async def notify_person(request: Request):
    """One notification to ONE person, from a server-side caller with the internal token
    (mem0-api: «your Google account needs reconnecting», SPEC §310). The person's own
    notification preferences decide the channel; there is no way to pick a webhook route."""
    require_internal(request)
    try:
        body = await request.json()
    except ValueError:
        raise ApiError(422, "request.invalid", "body must be JSON")
    if not isinstance(body, dict):
        raise ApiError(422, "request.invalid", "body must be a JSON object")
    uid = str(body.get("user_id") or "").strip().lower()
    text = str(body.get("body") or "").strip()
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,63}", uid) or not text:
        raise ApiError(422, "request.invalid", "user_id and body are required")
    link = str(body.get("deep_link") or "")
    if link and not link.startswith("/"):
        link = ""                                   # relative dashboard links only
    res = await notify.notify(uid, {"title": str(body.get("title") or "ERI")[:120], "body": text[:1000],
                                    "deep_link": link or None}, category="alert", source="internal:notify")
    out = {"status": "delivered" if res.delivered else "undelivered", "delivered": res.delivered_count}
    return JSONResponse(out, status_code=200 if res.delivered else 502)


# ── POST /v1/internal/jobs/{nome} ───────────────────────────────────────────

@router.post("/jobs/{name}")
async def run_job(name: str, request: Request):
    require_internal(request)
    if name not in jobs.JOBS:
        raise ApiError(404, "job.unknown", f"unknown job '{name}' (known: {', '.join(sorted(jobs.JOBS))})")
    try:
        params = await request.json() if (await request.body()) else {}
    except ValueError:
        raise ApiError(422, "request.invalid", "body must be JSON")
    if not isinstance(params, dict):
        raise ApiError(422, "request.invalid", "body must be a JSON object")
    out = await jobs.run(name, params)
    # Un esito gia' segnalato oggi torna 200: il cron avvisa una volta, non a ogni giro.
    code = 200 if out.get("status") == "ok" or out.get("already_reported") \
        else (502 if out.get("status") == "undelivered" else 500)
    return JSONResponse(out, status_code=code)


@router.get("/status")
async def status(request: Request):
    require_internal(request)
    from . import bgtasks, caller
    # B12: the deployment's primary user (registry `primary`, else the first
    # owner), not a hard-coded name
    try:
        who = await caller.primary_user()
    except Exception:  # noqa: BLE001
        who = ""
    try:
        wa = bool(who) and await notify.whatsapp_sender().available(who)
    except Exception:  # noqa: BLE001
        wa = False
    return {"notify": notify.STATS, "whatsapp_available": bool(wa), "whatsapp_user": who or None,
            "jobs": jobs.last_results(), "background": bgtasks.counts(),
            "mail": _mail_status(), "calls": _calls_status(),
            "memory_end": _memory_end_status(), "proactive": _proactive_status(),
            "push_routes": {k: {"user": v["user"], "category": v.get("category", "job"),
                                "secret_configured": bool(route_secret(k))}
                            for k, v in routes().items()}}


def _calls_status() -> Dict[str, Any]:
    """P7: chiamate per stato e ultima arrivata (un registratore spento si vede
    qui come `last_created` che invecchia)."""
    from . import calls
    try:
        rows = calls._exec("SELECT status, COUNT(*) AS n, MAX(created) AS last FROM calls GROUP BY status")
    except Exception:  # noqa: BLE001 — /data assente: lo stato non deve cadere
        return {}
    return {"by_status": {r["status"]: r["n"] for r in rows},
            "last_created": max((r["last"] or 0 for r in rows), default=None)}


def _mail_status() -> Dict[str, Any]:
    """Posta (P9): configurata? quali caselle? modalita' della risposta automatica.
    Solo nomi: niente indirizzi completi, niente segreti."""
    from . import himalaya, mail_autoreply
    ok = himalaya.configured()
    return {"configured": ok, "accounts": [a.name for a in himalaya.accounts()] if ok else [],
            "autoreply_account": himalaya.autoreply_account(),
            "autoreply_mode": mail_autoreply.mode()}


def _proactive_status() -> Dict[str, Any]:
    """SPEC §164: is the event inbox on, and does it take the infra alerts?"""
    from .proactive import engine
    try:
        return {"enabled": engine.enabled(), "infra_active": engine.infra_active()}
    except Exception as e:  # noqa: BLE001
        return {"error": type(e).__name__}


def _memory_end_status() -> Dict[str, Any]:
    from . import memory_end
    from .skills import learn
    try:
        return {**memory_end.counts(), "skills_learned": learn.counts()}   # SPEC §159
    except Exception as e:  # noqa: BLE001
        return {"error": type(e).__name__}
