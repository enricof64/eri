# SPDX-License-Identifier: MPL-2.0
"""Internal server-to-server endpoints (P9 §4.4).

- `POST /v1/internal/push/{route}` — **compatible with the old harness's webhooks**
  (`/webhooks/push-<user>`): same body `{"message": "..."}`, same signature
  `X-Hub-Signature-256: sha256=<hex HMAC-SHA256 of the raw body>`. Scripts
  written for the old harness change ONLY the URL. Answers **200 only if at least
  one channel delivered**, otherwise 502 (like the old harness's `deliver_only`),
  so whoever watches the outcome stops believing they notified.
- `POST /v1/internal/jobs/{name}` — launched by the host's cron via `hc-run`
  (service token `INTERNAL_TOKEN`). Outcome `{status, delivered, detail}`;
  HTTP 200 only with `status == "ok"`, so that `curl -f` fails the ping.
- `POST /v1/internal/finance-notify` — the finance agent's alarms, with a secret of its OWN (no internal token): notify only.
- `GET /v1/internal/status` — notification counters, last job outcome,
  background jobs: the «against silent blindness» part (§4.9).

Secrets never in the repo: routes and secrets from environment variables or files
(`PUSH_ROUTE_SECRETS_FILE`, `INTERNAL_TOKEN_FILE`) outside git.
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
from .speaker import speaker_name

log = logging.getLogger("brain-assist.internal")

router = APIRouter(prefix="/v1/internal")

MAX_BODY = 64 * 1024
_ROUTE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")

# Routes of the old harness to cover. `push` (without suffix) is the URL written BY HAND
# in monica-avatar-proposal.py, photo-geo-backfill.py and in the default of
# health_insights.py: on the old harness that route did NOT exist (always 404), here
# it is accepted with the same secret as push-alice, so those pushes
# start arriving again when the URL is changed.
# The owner's personal route is called `push-<user_id>` (historically
# `push-<name>` on the old harness): the name and the secret PUSH_ROUTE_SECRET_PUSH_<ID>
# follow the primary user (assist/owner.py), no names in the source.
# `user: None` = the primary user, resolved when the route is read.
DEFAULT_ROUTES: Dict[str, Dict[str, Any]] = {
    "push": {"user": None, "category": "job", "secret_route": "push-{owner}"},
    # Former `/webhooks/infra` of the old harness (removed 2026-10-08): host
    # cron (cron-monitor, backup, sb-scripts-drift), diun, n8n
    # (infra-notify, the infra error workflow) and a possible Healthchecks channel.
    # «infra» body instead of `{"message"}`; diun signs with a static token
    # (`X-Gitlab-Token`, busybox without openssl): accepted ONLY on this route.
    "infra": {"user": None, "category": "job", "format": "infra", "token_header": True,
              "title": "Infrastruttura"},
}

# «Good» outcomes from infra senders: accepted and not notified (on
# the old harness they all ended up discarded; one success per job per day on the phone
# would be noise: successes are already seen by Healthchecks).
_INFRA_OK = {"ok", "success", "succeeded", "up", "resolved", "info", ""}
INFRA_CONTENT_TTL = 3600.0


def infra_message(payload: Dict[str, Any]) -> Tuple[Optional[str], str]:
    """Infra body -> (notification text | None if not to be notified, title).

    Accepted formats (those that used to arrive at Hermes):
    - `{"message": ...}` like the other routes;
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
    """Routes: default + `PUSH_ROUTES` (optional JSON) that extends or replaces them."""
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
    """HMAC secret of the route: JSON file `{route: secret}` or
    `PUSH_ROUTE_SECRET_<ROUTE>` (hyphens -> underscore). Empty = route closed."""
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
    """Service token for jobs and status. Fail-closed: without a configured
    token the endpoints answer 503, they do not open up."""
    expected = internal_token()
    if not expected:
        raise ApiError(503, "internal.not_configured", "INTERNAL_TOKEN is not configured")
    raw = request.headers.get("authorization", "") or ""
    got = raw[7:].strip() if raw[:7].lower() == "bearer " else ""
    if not got or not hmac.compare_digest(got.encode(), expected.encode()):
        raise ApiError(401, "auth.invalid", "invalid internal token")


# ── firma (HMAC identico al vecchio harness) ─────────────────

def sign(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def valid_signature(secret: str, body: bytes, header: str) -> bool:
    if not header:
        return False
    return hmac.compare_digest(header.strip().encode(), sign(secret, body).encode())


# ── dedup and rate limit (in memory) ───────────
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


def _rate_ok(route: str, now: float, limit: int = RATE_PER_MIN) -> bool:
    hits = [t for t in _HITS.get(route, []) if now - t < 60]
    if len(hits) >= limit:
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


# A title a script hard-coded with the bare platform name (or left blank) is no title: the notification then
# carries the receiver's own assistant name, so a rename shows in scripts nobody edits (host cron, n8n, diun).
_UNSET_TITLES = {"", "eri"}


def _title_or_speaker(raw: Any, person: str) -> str:
    t = " ".join(str(raw or "").split())
    return t[:120] if t.casefold() not in _UNSET_TITLES else speaker_name(person)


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
        # The same notice repeated within an hour (diun on every round, a job that
        # fails again) arrives only once.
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
    # Extra fields (optional, absent in today's senders): title,
    # category, deep link. The minimal body stays the legacy one.
    # `approval` is reserved for the real requests of approvals.py: an
    # external sender must not be able to make appear on the phone a notification that
    # looks like an ERI request to approve.
    category = payload.get("category") if payload.get("category") in notify.CATEGORIES \
        and payload.get("category") != "approval" else cfg.get("category", "job")
    res = await notify.notify(cfg["user"], {
        "title": _title_or_speaker(payload.get("title") or title or cfg.get("title"), cfg["user"]),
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
            _SEEN.pop(f"{route}:{delivery_id}", None)   # a new attempt must be able to go through
        if ckey:
            _SEEN.pop(ckey, None)
        return JSONResponse(out, status_code=502)
    return JSONResponse(out)


# ── POST /v1/internal/share-events ──────────────────────────────────────────
# ERI Files tells the owner of a public link that somebody reported it (it is then on hold) or extended it
# (`ERI_FILES_SHARE_NOTIFY_URL`). Same signing as the push routes: `X-Hub-Signature-256` over the raw body, keyed by the
# route secret `PUSH_ROUTE_SECRET_SHARE_EVENTS` (or `share-events` in PUSH_ROUTE_SECRETS_FILE). Files signs with its
# `ERI_FILES_SHARE_NOTIFY_TOKEN` (the same value) and also sends it as a bearer, which this route accepts too. The push is
# low priority and carries no link, id or password: the title of the link and one sentence.
SHARE_EVENT_ROUTE = "share-events"
_SHARE_KINDS = ("share_reported", "share_extended")
_PERSON_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")


def _plain(raw: Any, n: int) -> str:
    """Text from another service, made safe for a notification: no control or bidi characters, one line, bounded."""
    t = "".join(c for c in str(raw or "") if c.isprintable() and c not in "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")
    return " ".join(t.split())[:n]


def _share_event_text(ev: Dict[str, Any]) -> Optional[str]:
    title = _plain(ev.get("title"), 80) or "a link"
    if ev.get("kind") == "share_reported":
        return (f"Your public link «{title}» was reported by somebody who has it, so it is on hold: nobody can open it. "  # speaker-name:allow
                "Open ERI Files to release it or revoke it.")
    if ev.get("kind") == "share_extended":
        by = _plain(ev.get("by"), 40) or "somebody"
        try:
            until = time.strftime("%Y-%m-%d", time.gmtime(int(ev.get("expires"))))
        except (TypeError, ValueError, OverflowError, OSError):
            until = ""
        return f"{by} extended your public link «{title}»" + (f" until {until}." if until else ".")
    return None


@router.post("/share-events")
async def share_events(request: Request):
    secret = route_secret(SHARE_EVENT_ROUTE)
    if not secret:
        log.error("share-events route has no secret: request refused")
        return _err(403, "Route is missing a secret")
    if (request.headers.get("content-length") or "0").isdigit() and int(request.headers.get("content-length") or 0) > MAX_BODY:
        return _err(413, "Payload too large")
    raw = await request.body()
    if len(raw) > MAX_BODY:
        return _err(413, "Payload too large")
    bearer = (request.headers.get("authorization") or "")
    bearer = bearer[7:].strip() if bearer[:7].lower() == "bearer " else ""
    if not (valid_signature(secret, raw, request.headers.get("x-hub-signature-256", ""))
            or (bearer and hmac.compare_digest(bearer.encode(), secret.encode()))):
        log.warning("invalid credentials for the share-events route")
        return _err(401, "Invalid signature")
    if not _rate_ok(SHARE_EVENT_ROUTE, time.time()):
        return _err(429, "Rate limit exceeded")
    try:
        ev = json.loads(raw)
    except ValueError:
        return _err(400, "Cannot parse body")
    if not isinstance(ev, dict) or ev.get("kind") not in _SHARE_KINDS:
        return _err(422, "Unknown event")
    person = str(ev.get("to") or "").strip().lower()
    if not _PERSON_RE.match(person):
        return _err(422, "Missing or invalid 'to'")
    message = _share_event_text(ev)
    if not message:
        return _err(422, "Unknown event")
    # the same event twice within an hour (a retry) arrives once
    key = f"{SHARE_EVENT_ROUTE}:" + hashlib.sha256(raw).hexdigest()[:24]
    if _dup(key, time.time()):
        return JSONResponse({"status": "duplicate"})
    res = await notify.notify(person, {"title": "ERI Files", "body": message, "priority_hint": "low"},  # speaker-name:allow
                              category="job", source=f"push:{SHARE_EVENT_ROUTE}")
    if not res.delivered:
        _SEEN.pop(key, None)                    # a retry must be able to go through
        return JSONResponse({"status": "error", "delivered": 0}, status_code=502)
    return JSONResponse({"status": "delivered", "delivered": res.delivered_count})


# ── POST /v1/internal/notify ────────────────────────────────────────────────

@router.post("/notify")
async def notify_person(request: Request):
    """One notification to ONE person, from a server-side caller with the internal token
    (eri-brain-api: «your Google account needs reconnecting», SPEC §310). The person's own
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
    res = await notify.notify(uid, {"title": _title_or_speaker(body.get("title"), uid), "body": text[:1000],
                                    "deep_link": link or None}, category="alert", source="internal:notify")
    out = {"status": "delivered" if res.delivered else "undelivered", "delivered": res.delivered_count}
    return JSONResponse(out, status_code=200 if res.delivered else 502)


# ── POST /v1/internal/finance-notify ────────────────────────────────────────
# A scoped route for the finance agent's alarms (consent ending, repeated sync failures). It is NOT the internal token: the
# finance agent holds ONLY the secret of this route (`PUSH_ROUTE_SECRET_FINANCE_NOTIFY`, or `finance-notify` in
# `PUSH_ROUTE_SECRETS_FILE`, sent as a bearer or as `X-Hub-Signature-256`). That secret opens this route and nothing else: it
# cannot run a job, read the status, erase or export. The route only accepts `{user_id, title, body, severity}` and calls `notify()`.
FINANCE_NOTIFY_ROUTE = "finance-notify"
FINANCE_NOTIFY_RATE_PER_MIN = 10
FINANCE_NOTIFY_MAX_BODY = 4 * 1024           # request bytes
FINANCE_NOTIFY_TEXT = 500                    # characters of the notification body
_FINANCE_SEVERITY = {"info": "info", "warning": "warning", "critical": "critical"}


@router.post("/finance-notify")
async def finance_notify(request: Request):
    secret = route_secret(FINANCE_NOTIFY_ROUTE)
    if not secret:
        log.error("finance-notify route has no secret: request refused")
        return _err(403, "Route is missing a secret")
    if (request.headers.get("content-length") or "0").isdigit() and \
            int(request.headers.get("content-length") or 0) > FINANCE_NOTIFY_MAX_BODY:
        return _err(413, "Payload too large")
    raw = await request.body()
    if len(raw) > FINANCE_NOTIFY_MAX_BODY:
        return _err(413, "Payload too large")
    bearer = request.headers.get("authorization") or ""
    bearer = bearer[7:].strip() if bearer[:7].lower() == "bearer " else ""
    if not (valid_signature(secret, raw, request.headers.get("x-hub-signature-256", ""))
            or (bearer and hmac.compare_digest(bearer.encode(), secret.encode()))):
        log.warning("invalid credentials for the finance-notify route")
        return _err(401, "Invalid credentials")
    if not _rate_ok(FINANCE_NOTIFY_ROUTE, time.time(), FINANCE_NOTIFY_RATE_PER_MIN):
        return _err(429, "Rate limit exceeded")
    try:
        body = json.loads(raw)
    except ValueError:
        return _err(400, "Cannot parse body")
    if not isinstance(body, dict):
        return _err(400, "Cannot parse body")
    person = str(body.get("user_id") or "").strip().lower()
    text = _plain(body.get("body"), FINANCE_NOTIFY_TEXT)
    if not _PERSON_RE.match(person) or not text:
        return _err(422, "user_id and body are required")
    severity = _FINANCE_SEVERITY.get(str(body.get("severity") or "warning").strip().lower())
    if not severity:
        return _err(422, "severity must be info, warning or critical")
    title = _plain(body.get("title"), 80) or "Finance"
    res = await notify.notify(person, {"title": title, "body": text, "priority_hint": severity},
                              category="alert", source=f"push:{FINANCE_NOTIFY_ROUTE}")
    if not res.delivered:
        return JSONResponse({"status": "undelivered", "delivered": 0}, status_code=502)
    return JSONResponse({"status": "delivered", "delivered": res.delivered_count})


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
    # An outcome already reported today returns 200: the cron notifies once, not on every round.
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
    from . import inbox
    return {"notify": notify.STATS, "delivery": inbox.delivery_stats(7), "whatsapp_available": bool(wa), "whatsapp_user": who or None,
            "jobs": jobs.last_results(), "background": bgtasks.counts(),
            "mail": _mail_status(), "calls": _calls_status(),
            "memory_end": _memory_end_status(), "proactive": _proactive_status(),
            "push_routes": {k: {"user": v["user"], "category": v.get("category", "job"),
                                "secret_configured": bool(route_secret(k))}
                            for k, v in routes().items()}}


def _calls_status() -> Dict[str, Any]:
    """P7: calls by status and latest arrived (a switched-off recorder shows
    up here as an aging `last_created`)."""
    from . import calls
    try:
        rows = calls._exec("SELECT status, COUNT(*) AS n, MAX(created) AS last FROM calls GROUP BY status")
    except Exception:  # noqa: BLE001 — /data absent: the status must not crash
        return {}
    return {"by_status": {r["status"]: r["n"] for r in rows},
            "last_created": max((r["last"] or 0 for r in rows), default=None)}


def _mail_status() -> Dict[str, Any]:
    """Mail (P9): configured? which mailboxes? auto-reply mode.
    Names only: no full addresses, no secrets."""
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
