# SPDX-License-Identifier: AGPL-3.0-only
"""HTTP API of ERI's browser (SPEC §157.1). One client: brain-assist.

Auth: `Authorization: Bearer <BROWSER_AGENT_TOKEN>` (or `_FILE`), compared
in constant time; without a configured token every route but `/health`
answers 503. The owner travels in the request: brain-assist is the only
caller and has already authenticated the person (the same trust as
code-runner's API); here it only isolates sessions by that owner.

Egress: `BROWSER_PROXY` = the `browser-egress` container (production); empty
= an in-process proxy on 127.0.0.1 (development, tests, one container).
"""
from __future__ import annotations

import base64
import hmac
import json
import logging
import os
import re
import secrets
from contextlib import asynccontextmanager
from typing import Any, Dict, List, Optional

from fastapi import Depends, FastAPI, Header, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from . import credcrypto, credentials, profiles
from .proxy import EgressProxy
from .sessions import Error, Manager, check_owner

log = logging.getLogger("browser-agent")


def _secret(name: str) -> str:
    path = os.getenv(name + "_FILE", "")
    if path and os.path.isfile(path):
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    return os.getenv(name, "").strip()


STATE: Dict[str, Any] = {}


def _harden() -> None:
    """Credential hand-off only (SPEC §232): no core dumps, not dumpable, no driver debug log
    (Playwright's `pw:api` prints the arguments of calls), the log scrubber installed."""
    dbg = (os.getenv("DEBUG", "") + " " + os.getenv("PWDEBUG", "")).lower()
    if "pw:" in dbg or "playwright" in dbg or os.getenv("PWDEBUG"):
        raise RuntimeError("CREDENTIAL_HANDOFF refuses to start with the Playwright debug log on")
    try:
        import resource
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    except (ImportError, ValueError, OSError):
        log.warning("could not disable core dumps")
    try:
        import ctypes
        ctypes.CDLL(None).prctl(4, 0, 0, 0, 0)       # PR_SET_DUMPABLE = 0
    except Exception:  # noqa: BLE001
        log.warning("could not clear the dumpable flag")
    credentials.install_log_scrub()


@asynccontextmanager
async def lifespan(app: FastAPI):
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
    proxy_url = os.getenv("BROWSER_PROXY", "").strip()
    proxy = None
    secret = ""
    if not proxy_url:
        secret = secrets.token_urlsafe(24)                 # in-process: a per-start credential, never stored
        proxy = await EgressProxy("127.0.0.1", 0, secret=secret).start()
        proxy_url = proxy.url
    else:
        secret = _secret("BROWSER_PROXY_SECRET")           # the egress container's own (V4-H2)
        if not secret:
            log.warning("BROWSER_PROXY_SECRET is not set: browser-egress will refuse an unauthenticated client "
                        "(or, with BROWSER_PROXY_ALLOW_ANON=1, accept any container on its network)")
    m = Manager(proxy_url, headless=os.getenv("BROWSER_HEADLESS", "1") != "0", proxy_secret=secret)
    m.proxy = proxy
    if credentials.flag():
        _harden()
        m.creds = credentials.CredentialService()
        m.creds.identity()                      # generated at first start (0600), public key for pairing
    await m.start()
    STATE.update(manager=m, proxy=proxy, profiles=profiles.Store.from_env())
    try:
        yield
    finally:
        await m.stop()
        if proxy is not None:
            await proxy.close()


app = FastAPI(title="ERI browser", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


_SID_PATH = re.compile(r"^/sessions/([^/]+)")


def _response_sids(request: Request) -> List[str]:
    """The sessions a response may speak about, and so the only secrets it is scrubbed with (V4-H1):
    the session in the path, or, for the listing, the sessions of the owner it names. Anything else
    (health, saved logins) carries no page content. The global registry is for logs only."""
    m = _SID_PATH.match(request.url.path)
    if m:
        return [m.group(1)]
    if request.url.path == "/sessions" and request.method == "GET":
        try:
            return [str(x.get("id")) for x in mgr().list(request.query_params.get("owner", ""))]
        except Exception:  # noqa: BLE001 - a bad owner answers 4xx by itself
            return []
    return []


@app.middleware("http")
async def _redact(request: Request, call_next):
    """The one choke point of what leaves toward brain-assist (SPEC §232): while a filled value of
    THIS request's session is alive, it is replaced in every text body, and a header carrying it
    is refused. Scoped to the request's own session: another person's secrets neither alter nor
    withhold this response (a cross-user oracle otherwise)."""
    resp = await call_next(request)
    if not credentials.SECRETS.active():
        return resp
    sids = _response_sids(request)
    if not sids:
        return resp
    for k, v in resp.headers.items():
        if credentials.SECRETS.contains_any(v, sids):
            return JSONResponse({"error": {"code": "redacted", "message": "withheld"}}, status_code=409)
    ctype = resp.headers.get("content-type", "")
    if not (ctype.startswith("application/json") or ctype.startswith("text/")):
        return resp
    body = b"".join([c async for c in resp.body_iterator])
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError:
        return JSONResponse({"error": {"code": "redacted", "message": "withheld"}}, status_code=409)
    headers = {k: v for k, v in resp.headers.items() if k.lower() not in ("content-length",)}
    return Response(credentials.SECRETS.scrub(text, sids).encode(), status_code=resp.status_code, headers=headers,
                    media_type=None)


@app.exception_handler(Error)
async def _err(_: Request, e: Error):
    return JSONResponse({"error": {"code": e.code, "message": e.message}}, status_code=e.status)


def auth(authorization: Optional[str] = Header(None)) -> None:
    tok = _secret("BROWSER_AGENT_TOKEN")
    if not tok:
        raise Error(503, "not_configured", "BROWSER_AGENT_TOKEN is not set")
    got = (authorization or "").removeprefix("Bearer ").strip()
    if not hmac.compare_digest(got.encode(), tok.encode()):
        raise Error(401, "auth", "bad token")


def mgr() -> Manager:
    return STATE["manager"]


@app.get("/health")
async def health():
    m = STATE.get("manager")
    return {"ok": bool(m and m.ready), "sessions": len(m.sessions) if m else 0}


class Owner(BaseModel):
    owner: str = Field(min_length=1, max_length=64)


class Nav(Owner):
    url: str = Field(min_length=1, max_length=2048)


class Snap(Owner):
    find: str = Field("", max_length=60)
    max_elements: int = Field(60, ge=0, le=200)
    text_chars: int = Field(2500, ge=0, le=20000)
    text_offset: int = Field(0, ge=0, le=5_000_000)


class Ref(Owner):
    ref: int = Field(ge=1, le=100000)


class Act(Owner):
    action: str = Field(pattern=r"^(click|type|select|check|scroll|wait|back)$")
    ref: Optional[int] = Field(None, ge=1, le=100000)
    text: str = Field("", max_length=4000)
    option: str = Field("", max_length=200)
    submit: bool = False
    direction: str = Field("down", pattern=r"^(up|down|top|bottom)$")
    seconds: float = Field(0, ge=0, le=30)
    expect: str = Field("", max_length=64)
    approved: bool = False
    # a point inside the element to click (a visual step), relative to its box; kept only if it still hits it
    position: Optional[List[float]] = Field(None, min_length=2, max_length=2)


class Shot(Owner):
    # who looks: `model` (default, fail closed: refused while a credential is on the page) or
    # `person` (the live view and the approval card: shown with the fields masked)
    audience: str = Field("model", pattern=r"^(model|person)$")
    ref: Optional[int] = Field(None, ge=1, le=100000)
    quality: int = Field(70, ge=30, le=90)
    cross: Optional[List[float]] = Field(None, min_length=2, max_length=2)   # a crosshair at a client point


class Dl(Owner):
    ref: Optional[int] = Field(None, ge=1, le=100000)
    url: str = Field("", max_length=2048)
    expect: str = Field("", max_length=64)


class Input(Owner):
    kind: str = Field(pattern=r"^(click|type|key|scroll|back|navigate)$")
    x: float = 0
    y: float = 0
    text: str = Field("", max_length=2000)
    key: str = Field("", max_length=20)
    dy: float = 0


class Holder(Owner):
    holder: str = Field(pattern=r"^(agent|user)$")


class Site(Owner):
    site: str = Field(min_length=1, max_length=253)


@app.post("/sessions", dependencies=[Depends(auth)])
async def create(req: Owner):
    s = await mgr().create(req.owner)
    return {"id": s.id, **(await mgr().state(s))}


@app.get("/sessions", dependencies=[Depends(auth)])
async def list_sessions(owner: str):
    return {"results": mgr().list(owner)}


@app.get("/sessions/{sid}", dependencies=[Depends(auth)])
async def get_session(sid: str, owner: str):
    s = mgr().get(sid, owner)
    return {"id": s.id, **(await mgr().state(s))}


@app.delete("/sessions/{sid}", dependencies=[Depends(auth)])
async def close(sid: str, owner: str):
    await mgr().close(sid, owner)
    return {"ok": True}


@app.post("/sessions/{sid}/navigate", dependencies=[Depends(auth)])
async def navigate(sid: str, req: Nav):
    return await mgr().navigate(mgr().get(sid, req.owner), req.url)


@app.post("/sessions/{sid}/snapshot", dependencies=[Depends(auth)])
async def snapshot(sid: str, req: Snap):
    return await mgr().snapshot(mgr().get(sid, req.owner), find=req.find, max_elements=req.max_elements,
                                text_chars=req.text_chars, text_offset=req.text_offset)


@app.post("/sessions/{sid}/inspect", dependencies=[Depends(auth)])
async def inspect(sid: str, req: Ref):
    return await mgr().inspect(mgr().get(sid, req.owner), req.ref)


@app.post("/sessions/{sid}/act", dependencies=[Depends(auth)])
async def act(sid: str, req: Act):
    return await mgr().act(mgr().get(sid, req.owner), req.action, ref=req.ref, text=req.text,
                           option=req.option, submit=req.submit, direction=req.direction,
                           seconds=req.seconds, expect=req.expect, approved=req.approved, position=req.position)


@app.post("/sessions/{sid}/screenshot", dependencies=[Depends(auth)])
async def screenshot(sid: str, req: Shot):
    s = mgr().get(sid, req.owner)
    raw = await mgr().screenshot(s, req.ref, req.quality, req.cross, req.audience)
    return Response(raw, media_type="image/jpeg", headers={"Cache-Control": "no-store",
                                                           "X-View": json.dumps(s.last_view)})


class View(BaseModel):
    vw: float = Field(gt=0, le=20000)
    vh: float = Field(gt=0, le=20000)
    dpr: float = Field(1, gt=0, le=10)
    sx: float = Field(0, ge=-1e7, le=1e7)
    sy: float = Field(0, ge=-1e7, le=1e7)


class Point(Owner):
    x: float = Field(ge=0, le=20000)
    y: float = Field(ge=0, le=20000)
    convention: str = Field("rel1000", pattern=r"^(rel1000|px)$")
    image_w: float = Field(0, ge=0, le=20000)
    image_h: float = Field(0, ge=0, le=20000)
    view: View


@app.post("/sessions/{sid}/point", dependencies=[Depends(auth)])
async def point(sid: str, req: Point):
    return await mgr().point(mgr().get(sid, req.owner), req.x, req.y, req.convention, req.view.model_dump(),
                             req.image_w, req.image_h)


@app.post("/sessions/{sid}/download", dependencies=[Depends(auth)])
async def download(sid: str, req: Dl):
    if not req.ref and not req.url:
        raise Error(422, "download", "pass ref or url")
    raw, name, mime = await mgr().download(mgr().get(sid, req.owner), ref=req.ref, url=req.url,
                                           expect=req.expect)
    return Response(raw, media_type=mime, headers={
        "X-Filename": base64.urlsafe_b64encode(name.encode()).decode(), "Cache-Control": "no-store"})


@app.post("/sessions/{sid}/input", dependencies=[Depends(auth)])
async def user_input(sid: str, req: Input):
    s = mgr().get(sid, req.owner)
    if req.kind == "navigate":
        return await mgr().navigate(s, req.text, by="user")
    return await mgr().user_input(s, req.kind, x=req.x, y=req.y, text=req.text, key=req.key, dy=req.dy)


@app.post("/sessions/{sid}/holder", dependencies=[Depends(auth)])
async def holder(sid: str, req: Holder):
    s = mgr().get(sid, req.owner)
    s.holder = req.holder
    return await mgr().state(s)


def _store() -> profiles.Store:
    st: profiles.Store = STATE["profiles"]
    if not st.enabled:
        raise Error(503, "profiles_off", "saved logins are not configured (BROWSER_PROFILE_KEY_FILE)")
    return st


@app.post("/sessions/{sid}/login/save", dependencies=[Depends(auth)])
async def login_save(sid: str, req: Site):
    s = mgr().get(sid, req.owner)
    try:
        n = _store().remember(s.owner, req.site, await mgr().cookies(s))
    except ValueError:
        raise Error(422, "site", "invalid site")
    if not n:
        raise Error(404, "no_cookies", "no cookies of this site in the session: log in first")
    return {"site": profiles.site_of(req.site), "cookies": n}


@app.post("/sessions/{sid}/login/load", dependencies=[Depends(auth)])
async def login_load(sid: str, req: Site):
    s = mgr().get(sid, req.owner)
    try:
        data = _store().load(s.owner, req.site)
    except ValueError:
        raise Error(422, "site", "invalid site")
    if not data:
        raise Error(404, "no_login", "no saved login for this site")
    return {"site": data["site"], "cookies": await mgr().add_cookies(s, data.get("cookies") or []),
            "saved_at": data.get("saved_at")}


@app.get("/logins", dependencies=[Depends(auth)])
async def logins(owner: str):
    st: profiles.Store = STATE["profiles"]
    if not st.enabled:
        return {"enabled": False, "results": []}
    return {"enabled": True, "results": st.sites(check_owner(owner))}


@app.delete("/logins/{site}", dependencies=[Depends(auth)])
async def login_delete(site: str, owner: str):
    try:
        ok = _store().delete(check_owner(owner), site)
    except ValueError:
        raise Error(422, "site", "invalid site")
    return {"deleted": ok}


# ── credential hand-off (SPEC §232): behind CREDENTIAL_HANDOFF, default off ──────────

class CredFill(Owner):
    request_id: str = Field(min_length=32, max_length=32, pattern=r"^[0-9a-f]{32}$")
    envelope: Dict[str, Any]


def _creds() -> "credentials.CredentialService":
    c = mgr().creds
    if not credentials.flag() or c is None:
        raise Error(404, "credential_off", "not available")
    return c


@app.post("/sessions/{sid}/credentials/request", dependencies=[Depends(auth)])
async def cred_request(sid: str, req: Owner):
    c = _creds()
    s = mgr().get(sid, req.owner)
    async with s.lock:
        mgr()._count(s, "agent")
        try:
            return await c.request(credentials.PwDriver(s, mgr()), s.owner, s.id)
        except credcrypto.CredError as e:
            raise Error(429 if e.code == "rate" else 409, "credential", "no credential request now") from None


@app.post("/sessions/{sid}/credentials/fill", dependencies=[Depends(auth)])
async def cred_fill(sid: str, req: CredFill):
    c = _creds()
    s = mgr().get(sid, req.owner)
    async with s.lock:
        try:
            mgr()._count(s, "agent")
        except Error:
            return {"result": "failed"}
        res = await c.fill(credentials.PwDriver(s, mgr()), s.owner, s.id, req.envelope)
        if res in ("logged_in", "failed", "blocked_origin"):
            s.cred_hold = False           # a flow that ended: values and pictures come back (echoes stay scrubbed)
        else:
            s.cred_hold = True            # needs_2fa: the next step follows
        s.refs.clear()
        return {"result": res if res in credcrypto.RESULTS else "failed"}
