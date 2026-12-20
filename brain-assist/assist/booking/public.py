# SPDX-License-Identifier: MPL-2.0
"""`/b/*`: the public booking pages. The ONLY unauthenticated surface of brain-assist besides pairing and signed links.

Rules this module is held to (SPEC 952.5; the tests in `tests/test_booking_public.py` pin each):

- It imports no tool, no model, no secret store: it reaches only `service`, `rules`, `antibot`, `texts`, `store`.
- Every response is built from escaped values; nothing a visitor typed is echoed except on the manage page of their own booking.
- Strict headers on every response: a CSP that allows only this origin's script/style, no framing, no referrer, no indexing.
- «Not found» is ONE body, whatever the cause (unknown handle, disabled profile, hidden or inactive type, expired invite, wrong
  manage token): nothing tells a visitor which of those it was.
- The host is checked first: `/b/*` answers only on the configured public host (`BOOKING_PUBLIC_HOST` / the base URL's host), 404
  elsewhere; `main` also installs a guard that makes every OTHER path 404 on that host.
- Nothing a visitor types is ever fetched or executed (no webhooks, no URL previews, no SSRF surface).
"""
from __future__ import annotations

import html
import json
import os
import secrets
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from ..agenda import availability as av
from ..agenda import ics
from ..errors import ApiError, body as error_body
from . import antibot, rules, service, settings, store, texts

router = APIRouter(prefix="/b")
UTC = timezone.utc
MAX_BODY = 16 * 1024
HERE = os.path.dirname(os.path.abspath(__file__))
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; "
       "form-action 'self'; frame-ancestors 'none'; base-uri 'none'")


def _hdrs(extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    h = {"Content-Security-Policy": CSP, "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer",
         "X-Content-Type-Options": "nosniff", "X-Robots-Tag": "noindex, nofollow", "Cache-Control": "no-store"}
    h.update(extra or {})
    return h


def host_ok(request: Request) -> bool:
    if settings.allow_any_host():
        return True
    want = settings.public_host()
    host = (request.headers.get("host") or "").lower().split(":", 1)[0]
    return bool(want) and host == want


def _lang(request: Request) -> str:
    return texts.pick(request.query_params.get("lang") or request.headers.get("accept-language"))


def _esc(v: Any) -> str:
    return html.escape(str(v if v is not None else ""), quote=True)


def _page(title: str, body: str, lang: str, status: int = 200, head: str = "") -> HTMLResponse:
    doc = (f'<!doctype html><html lang="{_esc(lang)}"><head><meta charset="utf-8">'
           '<meta name="viewport" content="width=device-width, initial-scale=1">'
           '<meta name="robots" content="noindex, nofollow">'
           f'<title>{_esc(title)}</title><link rel="stylesheet" href="/b/static/booking.css">{head}</head>'
           f'<body><main class="bk">{body}</main></body></html>')
    return HTMLResponse(doc, status_code=status, headers=_hdrs())


def not_found(request: Request, *, api: bool = False) -> Response:
    """The one «no»: same status, same body, for every cause."""
    if api:
        return JSONResponse(error_body("booking.not_found", "not found"), status_code=404, headers=_hdrs())
    lang = _lang(request)
    return _page(texts.t("notfound_title", lang),
                 f"<h1>{_esc(texts.t('notfound_title', lang))}</h1><p>{_esc(texts.t('notfound_body', lang))}</p>", lang, 404)


def _json(data: Any, status: int = 200, headers: Optional[Dict[str, str]] = None) -> JSONResponse:
    return JSONResponse(data, status_code=status, headers=_hdrs(headers))


def _api_error(e: ApiError) -> JSONResponse:
    h = dict(getattr(e, "headers", None) or {})
    return JSONResponse(error_body(e.code, e.message), status_code=e.status_code, headers=_hdrs(h))


def _enter(request: Request, owner: str = "", *, write: bool = False) -> None:
    """Host, address and rate limits. Raises ApiError(404) off-host (rendered as the uniform not-found by the callers)."""
    if not host_ok(request):
        raise service.NOT_FOUND()
    ip = antibot.client_ip(request)
    if write:
        antibot.limit_write(ip, owner or "-")
    else:
        antibot.limit_read(ip)


def _resolve(handle: str, slug: str):
    """(profile, type) of a public address, or None. No difference between «no such handle» and «no such type»."""
    try:
        h = rules.handle(handle)
        s = rules.slug(slug) if slug else ""
    except ApiError:
        return None
    prof = service.profile_by_handle(h)
    if prof is None:
        return None
    if not s:
        return prof, None
    et = service.type_by_slug(prof["owner"], s)
    return (prof, et) if et is not None else None


def _tzs(owner: str, et: Any) -> str:
    sch = service.schedule_of(owner, et["schedule_id"])
    return sch["tz"] if sch else "UTC"


# ── static ──────────────────────────────────────────────────────────────────

_STATIC: Dict[str, bytes] = {}


def _static(name: str) -> bytes:
    if name not in _STATIC:
        with open(os.path.join(HERE, "static", name), "rb") as f:
            _STATIC[name] = f.read()
    return _STATIC[name]


@router.get("/static/booking.js")
async def static_js(request: Request):
    if not host_ok(request):
        return not_found(request)
    return Response(_static("booking.js"), media_type="text/javascript",
                    headers=_hdrs({"Cache-Control": "public, max-age=300"}))


@router.get("/static/booking.css")
async def static_css(request: Request):
    if not host_ok(request):
        return not_found(request)
    return Response(_static("booking.css"), media_type="text/css", headers=_hdrs({"Cache-Control": "public, max-age=300"}))


# ── challenge + slots + book (JSON) ─────────────────────────────────────────

@router.get("/api/{handle}/{slug}/challenge")
async def challenge(handle: str, slug: str, request: Request):
    try:
        _enter(request)
        antibot.limit_challenge(antibot.client_ip(request))
    except ApiError as e:
        return _api_error(e) if e.status_code != 404 else not_found(request, api=True)
    hit = _resolve(handle, slug)
    if hit is None or hit[1] is None:
        return not_found(request, api=True)
    return _json(antibot.issue(f"{hit[0]['handle']}/{hit[1]['slug']}"))


@router.get("/api/{handle}/{slug}/slots")
async def slots(handle: str, slug: str, request: Request):
    try:
        _enter(request)
    except ApiError as e:
        return _api_error(e) if e.status_code != 404 else not_found(request, api=True)
    hit = _resolve(handle, slug)
    if hit is None or hit[1] is None:
        return not_found(request, api=True)
    prof, et = hit
    tz = _tzs(prof["owner"], et)
    try:
        today = datetime.now(UTC).astimezone(av.zone(tz)).date()
        q = request.query_params
        first = rules.day(q["from"], "from") if q.get("from") else today
        last = rules.day(q["to"], "to") if q.get("to") else first + timedelta(days=13)
        if last < first or (last - first).days > 30:
            raise rules.bad("to", "at most 31 days from «from»")
        first = max(first, today - timedelta(days=1))
        got = await service.slots(et, first, last)
    except ApiError as e:
        return _api_error(e)
    return _json({"slots": [s.strftime("%Y-%m-%dT%H:%M:%SZ") for s in got], "owner_tz": tz, "duration_min": et["duration_min"],
                  "from": first.isoformat(), "to": last.isoformat()})


async def _json_body(request: Request) -> Dict[str, Any]:
    if "application/json" not in (request.headers.get("content-type") or ""):
        raise rules.bad("body", "JSON expected")
    try:
        n = int(request.headers.get("content-length") or 0)
    except ValueError:
        n = 0
    if n > MAX_BODY:
        raise ApiError(413, "booking.too_large", "request too large")
    raw = await request.body()
    if len(raw) > MAX_BODY:
        raise ApiError(413, "booking.too_large", "request too large")
    try:
        d = json.loads(raw or b"{}")
    except ValueError:
        raise rules.bad("body", "invalid JSON") from None
    if not isinstance(d, dict):
        raise rules.bad("body", "an object")
    return d


def _parse_start(v: Any) -> datetime:
    try:
        d = datetime.fromisoformat(str(v or "").replace("Z", "+00:00"))
    except ValueError:
        raise rules.bad("start", "an ISO date-time") from None
    if d.tzinfo is None:
        raise rules.bad("start", "an ISO date-time with a zone")
    return d


@router.post("/api/{handle}/{slug}/book")
async def book(handle: str, slug: str, request: Request):
    hit = _resolve(handle, slug)
    try:
        _enter(request, hit[0]["owner"] if hit else "-", write=True)
        data = await _json_body(request)
        if hit is None or hit[1] is None:
            raise service.NOT_FOUND()
        prof, et = hit
        # honeypot: a field no person sees. Answer as a success and keep nothing.
        if str(data.get("website") or "").strip():
            return _json({"ok": True, "status": "pending", "manage_url": f"/b/m/{secrets.token_hex(16)}"})
        why = antibot.verify(str(data.get("challenge") or ""), data.get("counter"), f"{prof['handle']}/{et['slug']}")
        if why:
            raise ApiError(400, "booking.challenge", f"challenge: {why}")
        invite_id = ""
        inv_token = str(data.get("invite") or "").strip()
        if inv_token:
            inv = store.one("SELECT * FROM invite WHERE token_hash=? AND event_type_id=? AND owner=?",
                            (store.hash_token(inv_token), et["id"], prof["owner"]))
            if inv is None or inv["uses"] >= inv["max_uses"] or (inv["expires_utc"] and inv["expires_utc"] <= store.now()):
                raise service.NOT_FOUND()
            invite_id = inv["id"]
        res = await service.book(et, _parse_start(data.get("start")), name=data.get("name"), email=data.get("email"),
                                 note=data.get("note") or "", answers=data.get("answers"),
                                 visitor_tz=str(data.get("tz") or "UTC")[:64], lang=texts.pick(data.get("lang")),
                                 idem_key=str(data.get("idem_key") or ""), ip=antibot.client_ip(request), invite_id=invite_id)
    except ApiError as e:
        if e.status_code == 404:
            return not_found(request, api=True)
        return _api_error(e)
    return _json({"ok": True, "status": res["status"], "manage_url": f"/b/m/{res['manage_token']}" if res["manage_token"] else ""})


# ── pages ───────────────────────────────────────────────────────────────────

def _fmt_when(ts: int, tz: str) -> str:
    try:
        z = av.zone(tz)
    except ValueError:
        z = UTC
    d = datetime.fromtimestamp(ts, UTC).astimezone(z)
    return f"{d:%Y-%m-%d %H:%M} ({getattr(z, 'key', 'UTC')})"


@router.get("/i/{token}")
async def invite_page(token: str, request: Request):
    try:
        _enter(request)
    except ApiError as e:
        return _api_error(e) if e.status_code == 429 else not_found(request)
    inv = store.one("SELECT * FROM invite WHERE token_hash=?", (store.hash_token(token),)) if 16 <= len(token) <= 64 else None
    if inv is None or inv["uses"] >= inv["max_uses"] or (inv["expires_utc"] and inv["expires_utc"] <= store.now()):
        return not_found(request)
    et = store.one("SELECT * FROM event_type WHERE id=? AND owner=? AND active=1", (inv["event_type_id"], inv["owner"]))
    prof = store.one("SELECT * FROM profile WHERE owner=? AND enabled=1", (inv["owner"],))
    if et is None or prof is None:
        return not_found(request)
    return _event_page(request, prof, et, invite=token)


@router.get("/m/{token}")
async def manage_page(token: str, request: Request):
    try:
        _enter(request)
        b = service.by_token(token)
    except ApiError as e:
        return _api_error(e) if e.status_code == 429 else not_found(request)
    lang = _lang(request)
    et = service.type_of(b["owner"], b["event_type_id"])
    prof = service.profile_of(b["owner"])
    if et is None or prof is None:
        return not_found(request)
    st = b["status"]
    key = {"confirmed": "st_confirmed", "pending": "st_pending", "confirming": "st_pending", "declined": "st_declined",
           "cancelled": "st_cancelled", "expired": "st_expired", "failed": "st_failed"}.get(st, "st_failed")
    name = prof["display_name"] or prof["handle"]
    rows = [f"<h1>{_esc(texts.t(key, lang))}</h1>", f"<h2>{_esc(et['title'])}</h2>",
            f"<dl><dt>{_esc(texts.t('when', lang))}</dt><dd>{_esc(_fmt_when(b['start_utc'], b['visitor_tz']))}</dd>"]
    if et["location_text"]:
        rows.append(f"<dt>{_esc(texts.t('where', lang))}</dt><dd>{_esc(et['location_text'])}</dd>")
    rows.append("</dl>")
    if st in ("pending", "confirming"):
        rows.append(f"<p>{_esc(texts.t('st_pending_body', lang, name=name))}</p>")
    live = st in ("pending", "confirmed")
    if live:
        rows.append(f'<p class="hint">{_esc(texts.t("keep_link", lang))}</p>')
        rows.append(f'<p><a class="btn" href="/b/m/{_esc(token)}/event.ics">{_esc(texts.t("download_ics", lang))}</a></p>')
        rows.append(f'<form method="post" action="/b/m/{_esc(token)}/cancel"><button class="btn danger" type="submit">'
                    f'{_esc(texts.t("cancel", lang))}</button></form>')
    if st == "confirmed" and et["confirm_mode"] == "auto" and b["reschedules"] < 1:
        rows.append(f'<div id="bk-resched" data-api="/b/api/{_esc(prof["handle"])}/{_esc(et["slug"])}" '
                    f'data-token="{_esc(token)}" data-lang="{_esc(lang)}" '
                    f'data-strings="{_esc(json.dumps(texts.page_strings(lang)))}"></div>'
                    f'<script src="/b/static/booking.js" defer></script>')
    if b["visitor_email"] is not None:
        rows.append(f'<details><summary>{_esc(texts.t("forget", lang))}</summary><p>{_esc(texts.t("forget_sure", lang))}</p>'
                    f'<form method="post" action="/b/m/{_esc(token)}/forget"><button class="btn danger" type="submit">'
                    f'{_esc(texts.t("forget", lang))}</button></form></details>')
    return _page(et["title"], "".join(rows), lang)


@router.post("/m/{token}/cancel")
async def manage_cancel(token: str, request: Request):
    try:
        b = service.by_token(token)
        _enter(request, b["owner"], write=True)
        await service.visitor_cancel(token)
    except ApiError as e:
        if e.status_code == 429:
            return _api_error(e)
        if e.code != "booking.wrong_state":
            return not_found(request)
    return RedirectResponse(f"/b/m/{token}", status_code=303, headers=_hdrs())


@router.post("/m/{token}/forget")
async def manage_forget(token: str, request: Request):
    lang = _lang(request)
    try:
        b = service.by_token(token)
        _enter(request, b["owner"], write=True)
        await service.forget(token)
    except ApiError as e:
        return _api_error(e) if e.status_code == 429 else not_found(request)
    return _page(texts.t("purged", lang), f"<h1>{_esc(texts.t('purged', lang))}</h1>", lang)


@router.post("/api/m/{token}/reschedule")
async def manage_reschedule(token: str, request: Request):
    try:
        b = service.by_token(token)
        _enter(request, b["owner"], write=True)
        data = await _json_body(request)
        res = await service.reschedule(token, _parse_start(data.get("start")))
    except ApiError as e:
        return not_found(request, api=True) if e.status_code == 404 else _api_error(e)
    return _json({"ok": True, "status": res["status"], "manage_url": f"/b/m/{token}"})


@router.get("/m/{token}/event.ics")
async def manage_ics(token: str, request: Request):
    try:
        _enter(request)
        b = service.by_token(token)
    except ApiError as e:
        return _api_error(e) if e.status_code == 429 else not_found(request)
    et = service.type_of(b["owner"], b["event_type_id"])
    if et is None or b["visitor_email"] is None:
        return not_found(request)
    status = {"confirmed": "CONFIRMED", "cancelled": "CANCELLED"}.get(b["status"], "TENTATIVE")
    text = ics.event_ics(uid=b["caldav_uid"] or f"bk-{b['public_id']}", summary=et["title"], sequence=b["ics_sequence"], status=status,
                         start=datetime.fromtimestamp(b["start_utc"], UTC), end=datetime.fromtimestamp(b["end_utc"], UTC),
                         location=et["location_text"] or "",
                         url=(f"{settings.public_base_url()}/b/m/{token}" if settings.public_base_url() else ""))
    return Response(text, media_type="text/calendar",
                    headers=_hdrs({"Content-Disposition": 'attachment; filename="booking.ics"'}))


def _event_page(request: Request, prof: Any, et: Any, invite: str = "") -> HTMLResponse:
    lang = _lang(request)
    name = prof["display_name"] or prof["handle"]
    questions = store.loads(et["questions"], [])
    days = prof["pii_days"] if prof["pii_days"] is not None else settings.pii_days()
    cfg = {"api": f"/b/api/{prof['handle']}/{et['slug']}", "lang": lang, "invite": invite, "mode": et["confirm_mode"],
           "questions": questions, "strings": texts.page_strings(lang), "duration": et["duration_min"],
           "pow": settings.pow_enabled()}
    parts = [f"<h1>{_esc(et['title'])}</h1>", f'<p class="who">{_esc(name)} · {_esc(texts.t("minutes", lang, n=et["duration_min"]))}</p>']
    if et["description"]:
        parts.append(f'<p class="desc">{_esc(et["description"])}</p>')
    if et["location_text"]:
        parts.append(f'<p class="where">{_esc(et["location_text"])}</p>')
    parts.append(f'<div id="bk-app" data-config="{_esc(json.dumps(cfg))}">'
                 f'<noscript>{_esc(texts.t("noscript", lang))}</noscript></div>')
    parts.append(f'<p class="privacy">{_esc(texts.t("privacy", lang, name=name, days=days))}</p>')
    parts.append('<script src="/b/static/booking.js" defer></script>')
    return _page(f"{et['title']} - {name}", "".join(parts), lang)


@router.get("/{handle}")
async def profile_page(handle: str, request: Request):
    try:
        _enter(request)
    except ApiError as e:
        return _api_error(e) if e.status_code == 429 else not_found(request)
    hit = _resolve(handle, "")
    if hit is None:
        return not_found(request)
    prof = hit[0]
    lang = _lang(request)
    name = prof["display_name"] or prof["handle"]
    items = []
    for et in store.rows("SELECT * FROM event_type WHERE owner=? AND active=1 AND visibility='public' ORDER BY title", (prof["owner"],)):
        items.append(f'<li><a href="/b/{_esc(prof["handle"])}/{_esc(et["slug"])}"><strong>{_esc(et["title"])}</strong> '
                     f'<span>{_esc(texts.t("minutes", lang, n=et["duration_min"]))}</span></a>'
                     + (f'<p>{_esc(et["description"])}</p>' if et["description"] else "") + "</li>")
    body = f"<h1>{_esc(texts.t('profile_title', lang, name=name))}</h1>" + (
        f'<ul class="types">{"".join(items)}</ul>' if items else f"<p>{_esc(texts.t('no_types', lang))}</p>")
    return _page(texts.t("profile_title", lang, name=name), body, lang)


@router.get("/{handle}/{slug}")
async def event_page(handle: str, slug: str, request: Request):
    try:
        _enter(request)
    except ApiError as e:
        return _api_error(e) if e.status_code == 429 else not_found(request)
    hit = _resolve(handle, slug)
    if hit is None or hit[1] is None:
        return not_found(request)
    return _event_page(request, hit[0], hit[1])


# ── the edge guard (installed by main) ──────────────────────────────────────

class HostGuard:
    """ASGI middleware. On the public host ONLY `/b/` is served, everything else is a plain 404 (so a proxy mistake cannot expose
    the rest of brain-assist there); on any other host `/b/` is a 404 unless the dev switch is on. A body cap protects `/b/`."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "websocket":
            # nothing under /b/ speaks websocket: on the public host a socket must not reach the rest of the app
            host = next((v.decode("latin-1").lower().split(":", 1)[0] for k, v in scope.get("headers") or [] if k == b"host"), "")
            if settings.public_host() and host == settings.public_host():
                await receive()                                                  # websocket.connect
                return await send(dict(type="websocket.close", code=1008))           # an ASGI message, not an ERI event
            return await self.app(scope, receive, send)
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        host = ""
        for k, v in scope.get("headers") or []:
            if k == b"host":
                host = v.decode("latin-1").lower().split(":", 1)[0]
                break
        path = scope.get("path", "")
        on_public = bool(settings.public_host()) and host == settings.public_host()
        is_b = path == "/b" or path.startswith("/b/")
        if (on_public and not is_b) or (is_b and not on_public and not settings.allow_any_host()):
            resp = PlainTextResponse404()
            return await resp(scope, receive, send)
        if is_b and scope["method"] in ("POST", "PUT", "PATCH"):
            seen = 0
            inner = receive

            async def limited():
                nonlocal seen
                msg = await inner()
                if msg["type"] == "http.request":
                    seen += len(msg.get("body", b""))
                    if seen > MAX_BODY:
                        return {"type": "http.request", "body": b"", "more_body": False}
                return msg
            return await self.app(scope, limited, send)
        return await self.app(scope, receive, send)


def PlainTextResponse404() -> Response:
    return Response("Not found", status_code=404, media_type="text/plain", headers=_hdrs())
