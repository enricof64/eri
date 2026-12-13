# SPDX-License-Identifier: AGPL-3.0-only
"""Browser sessions (SPEC §157.1): one Playwright context per session.

- One Chromium for the process, one isolated BrowserContext per session
  (its own cookies, storage and cache), never shared between owners. A
  session belongs to the owner that created it: any other owner gets «not
  found» (no hint that it exists).
- Every context uses the egress proxy (`proxy.py`); service workers are
  blocked, downloads only through `download()`, dialogs (alert/confirm/
  prompt) are dismissed unless the action was approved, and reported.
- Limits: sessions per owner and in total, idle and maximum age (a reaper
  closes them), actions per session, a timeout on every step.
- Actions run one at a time per session (a lock): the model and the person
  in the live view never interleave half-steps.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import secrets
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

from . import credentials, downloads, grounding, netpolicy
from .snapshot import (CLICKPOINT_JS, CROSS_JS, DEEP_AT_JS, ELEMENT_JS, HIGHLIGHT_JS, PAGE_FLAGS_JS, RESOLVE_JS,
                       SNAPSHOT_JS, STATE_JS, VIEW_JS, fingerprint)

log = logging.getLogger("browser-agent.sessions")

POINT_REF_BASE = 90001      # refs of elements resolved from a point (`Manager.point`)
OWNER_RX = re.compile(r"^[a-z0-9][a-z0-9._@-]{0,63}$")
KEYS = ("Enter", "Tab", "Escape", "Backspace", "Delete", "ArrowUp", "ArrowDown", "ArrowLeft",
        "ArrowRight", "PageUp", "PageDown", "Home", "End", "Space")


class Error(Exception):
    """An error the API returns to brain-assist: `code` + a short message."""

    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def _env_int(name: str, default: int) -> int:
    try:
        return int(float(os.getenv(name, default)))
    except ValueError:
        return default


def limits() -> Dict[str, int]:
    return {"per_owner": max(1, _env_int("BROWSER_MAX_SESSIONS_PER_OWNER", 2)),
            "total": max(1, _env_int("BROWSER_MAX_SESSIONS", 6)),
            "idle_s": max(30, _env_int("BROWSER_IDLE_S", 900)),
            "max_age_s": max(60, _env_int("BROWSER_MAX_AGE_S", 3600)),
            "max_actions": max(5, _env_int("BROWSER_MAX_ACTIONS", 300)),
            "nav_timeout_ms": max(3, _env_int("BROWSER_NAV_TIMEOUT_S", 30)) * 1000,
            "act_timeout_ms": max(2, _env_int("BROWSER_ACT_TIMEOUT_S", 15)) * 1000,
            "pages": max(1, _env_int("BROWSER_MAX_TABS", 5))}


def check_owner(owner: str) -> str:
    o = str(owner or "").strip()
    if not OWNER_RX.match(o):
        raise Error(422, "owner", "invalid owner")
    return o


def check_url(url: str) -> Tuple[str, str]:
    url = str(url or "").strip()
    if not url or len(url) > 2048:
        raise Error(422, "url", "empty or too long URL")
    if not re.match(r"^[a-z][a-z0-9+.-]*://", url, re.I):
        url = "https://" + url
    u = urlsplit(url)
    if u.scheme.lower() not in ("http", "https"):
        raise Error(422, "url", "only http and https URLs")
    if u.username or u.password:
        raise Error(422, "url", "no credentials in the URL")
    if not u.hostname:
        raise Error(422, "url", "missing host")
    return url, u.hostname.lower()


@dataclass
class Session:
    id: str
    owner: str
    context: Any
    attr: str
    created: float = field(default_factory=time.time)
    last: float = field(default_factory=time.time)
    holder: str = "agent"                    # agent | user (live view takeover)
    pages: List[Any] = field(default_factory=list)
    refs: Dict[int, Dict[str, Any]] = field(default_factory=dict)
    page_info: Dict[str, Any] = field(default_factory=dict)   # of the last reading
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    actions: int = 0
    accept_dialogs: bool = False
    events: List[str] = field(default_factory=list)      # dialogs, tabs, stray downloads
    expecting_download: bool = False
    last_view: Dict[str, Any] = field(default_factory=dict)   # viewport + scroll at the last screenshot
    point_seq: int = 0
    nav_log: List[str] = field(default_factory=list)    # main-frame URLs, in order (credential hand-off checks)
    cred_hold: bool = False       # a credential was filled and the flow is not over: values and pictures stay hidden

    def attr_of(self, ref: int) -> str:
        """The data attribute that tags element `ref`: a visual step's element (90001+) has its
        own, so a new reading of the page (which renumbers and re-tags everything else) cannot
        move or erase it while the person's approval is pending."""
        return self.attr + "p" if int(ref) >= POINT_REF_BASE else self.attr

    @property
    def page(self) -> Any:
        self.pages = [p for p in self.pages if not p.is_closed()]
        if not self.pages:
            raise Error(409, "no_page", "the browser has no open page")
        return self.pages[-1]

    def note(self, text: str) -> None:
        self.events.append(credentials.SECRETS.scrub(text, [self.id])[:200])
        del self.events[:-10]

    def take_events(self) -> List[str]:
        out, self.events = self.events, []
        return out

    def public(self) -> Dict[str, Any]:
        try:
            url, title = self.page.url, None
        except Error:
            url, title = "", None
        return {"id": self.id, "url": url, "title": title, "holder": self.holder,
                "created": int(self.created), "last": int(self.last), "actions": self.actions}


class Manager:
    def __init__(self, proxy_url: str, *, headless: bool = True, proxy_secret: str = ""):
        self.proxy_url = proxy_url
        self.proxy_secret = proxy_secret
        self.headless = headless
        self.sessions: Dict[str, Session] = {}
        self._pw = None
        self._browser = None
        self._reaper: Optional[asyncio.Task] = None
        self.user_agent = ""
        self.proxy = None              # in-process EgressProxy, when there is one
        self.creds: Optional[credentials.CredentialService] = None   # credential hand-off (flag CREDENTIAL_HANDOFF)

    async def start(self) -> None:
        from playwright.async_api import async_playwright
        self._pw = await async_playwright().start()
        args = ["--disable-quic", "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
                "--webrtc-ip-handling-policy=disable_non_proxied_udp", "--disable-background-networking",
                "--no-pings", "--disable-breakpad", "--disable-crash-reporter", "--password-store=basic",
                "--disable-save-password-bubble",
                "--disable-features=DnsOverHttps,AutofillServerCommunication,PasswordLeakDetection"]
        self._browser = await self._pw.chromium.launch(
            headless=self.headless, args=args,
            # EVERY request through the proxy, localhost included (`<-loopback>`
            # removes Chromium's implicit loopback bypass)
            proxy={"server": self.proxy_url, "bypass": "<-loopback>",
                   # V4-H2: Chromium answers the proxy's 407 with these (Basic); the user name is not checked
                   **({"username": "eri", "password": self.proxy_secret} if self.proxy_secret else {})})
        ver = self._browser.version.split(".")[0]
        self.user_agent = os.getenv("BROWSER_USER_AGENT") or (
            f"Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
            f"Chrome/{ver}.0.0.0 Safari/537.36")
        self._reaper = asyncio.create_task(self._reap())

    async def stop(self) -> None:
        if self._reaper is not None:
            self._reaper.cancel()
        for s in list(self.sessions.values()):
            await self._close(s)
        if self._browser is not None:
            await self._browser.close()
        if self._pw is not None:
            await self._pw.stop()

    @property
    def ready(self) -> bool:
        return self._browser is not None and self._browser.is_connected()

    async def _reap(self) -> None:
        while True:
            await asyncio.sleep(15)
            lim = limits()
            now = time.time()
            for s in list(self.sessions.values()):
                if now - s.last > lim["idle_s"] or now - s.created > lim["max_age_s"]:
                    log.info("session %s closed (idle/age)", s.id[:8])
                    await self._close(s)

    async def _close(self, s: Session) -> None:
        self.sessions.pop(s.id, None)
        if getattr(self, "creds", None) is not None:
            self.creds.forget_session(s.id)
        credentials.SECRETS.drop(s.id)
        try:
            await s.context.close()
        except Exception:  # noqa: BLE001
            pass

    # ── lifecycle ──────────────────────────────────────────────────────────

    async def create(self, owner: str, *, context_overrides: Optional[Dict[str, Any]] = None) -> Session:
        owner = check_owner(owner)
        lim = limits()
        mine = [s for s in self.sessions.values() if s.owner == owner]
        if len(mine) >= lim["per_owner"]:
            # the oldest idle one makes room (a forgotten session must not lock
            # the owner out for an hour)
            oldest = min(mine, key=lambda s: s.last)
            await self._close(oldest)
        if len(self.sessions) >= lim["total"]:
            raise Error(429, "busy", "too many browser sessions on this server")
        opts: Dict[str, Any] = dict(
            viewport={"width": 1280, "height": 800}, user_agent=self.user_agent,
            locale=os.getenv("BROWSER_LOCALE", "en-US"),
            timezone_id=os.getenv("BROWSER_TIMEZONE") or os.getenv("TZ") or "Europe/Rome",
            accept_downloads=True, service_workers="block", java_script_enabled=True,
            permissions=[], ignore_https_errors=False)
        # tests only (device pixel ratio, a phone viewport): the API never passes these
        opts.update(context_overrides or {})
        ctx = await self._browser.new_context(**opts)
        await ctx.add_init_script(credentials.INIT_SCRIPT)
        ctx.set_default_timeout(lim["act_timeout_ms"])
        ctx.set_default_navigation_timeout(lim["nav_timeout_ms"])
        s = Session(id=secrets.token_hex(16), owner=owner, context=ctx,
                    attr="data-eri-" + secrets.token_hex(8))
        ctx.on("page", lambda p: self._adopt(s, p))
        page = await ctx.new_page()
        if page not in s.pages:
            self._adopt(s, page)
        self.sessions[s.id] = s
        log.info("session %s created", s.id[:8])
        return s

    def _adopt(self, s: Session, page: Any) -> None:
        if page in s.pages:
            return
        if s.pages:
            s.note("a new tab opened (it is now the current page)")
        s.pages.append(page)
        lim = limits()
        while len([p for p in s.pages if not p.is_closed()]) > lim["pages"]:
            old = next(p for p in s.pages if not p.is_closed())
            s.pages.remove(old)
            asyncio.ensure_future(old.close())

        async def on_dialog(d: Any) -> None:
            msg = (d.message or "")[:150]
            if d.type == "alert" or s.accept_dialogs:
                s.note(f"the page showed a {d.type}: «{msg}» (accepted)")
                await d.accept()
            else:
                s.note(f"the page asked a {d.type}: «{msg}» (dismissed: not approved)")
                await d.dismiss()

        def on_download(dl: Any) -> None:
            if not s.expecting_download:
                s.note(f"a click started a download («{dl.suggested_filename[:80]}»): cancelled; "
                       "use browser_download on that element")
                asyncio.ensure_future(dl.cancel())

        def on_nav(fr: Any) -> None:
            if fr == page.main_frame:
                s.nav_log.append(fr.url)
                del s.nav_log[:-200]

        page.on("framenavigated", on_nav)
        page.on("dialog", on_dialog)
        page.on("download", on_download)

    def get(self, sid: str, owner: str) -> Session:
        owner = check_owner(owner)
        s = self.sessions.get(str(sid or ""))
        if s is None or s.owner != owner:
            raise Error(404, "not_found", "browser session not found")
        s.last = time.time()
        return s

    def list(self, owner: str) -> List[Dict[str, Any]]:
        owner = check_owner(owner)
        return [s.public() for s in self.sessions.values() if s.owner == owner]

    async def close(self, sid: str, owner: str) -> None:
        await self._close(self.get(sid, owner))

    def _count(self, s: Session, by: str) -> None:
        if by == "agent" and s.holder == "user":
            raise Error(409, "user_control", "the person is controlling the browser now")
        s.actions += 1
        if s.actions > limits()["max_actions"]:
            raise Error(429, "budget", "this browser session reached its action limit")

    # ── reading ────────────────────────────────────────────────────────────

    async def state(self, s: Session, status: Optional[int] = None) -> Dict[str, Any]:
        p = s.page
        try:
            title = await p.title()
        except Exception:  # noqa: BLE001
            title = ""
        out: Dict[str, Any] = {"url": p.url, "title": title[:150], "events": s.take_events(),
                               "holder": s.holder}
        if status is not None:
            out["status"] = status
        return out

    async def precheck(self, url: str, host: str) -> None:
        """A clear «blocked» before Chromium tries. Not the enforcement (the
        proxy is): with a separate egress container this one has no DNS for
        public names, so only literal addresses are checked here then."""
        port = urlsplit(url).port or (443 if url.lower().startswith("https") else 80)
        try:
            if self.proxy is not None:
                await asyncio.to_thread(netpolicy.resolve, host, port)
            elif netpolicy.is_ip(netpolicy.clean_host(host)):
                netpolicy.check_ip(netpolicy.clean_host(host), host, port)
        except netpolicy.Blocked as e:
            raise Error(403, "blocked", str(e))

    async def navigate(self, s: Session, url: str, by: str = "agent") -> Dict[str, Any]:
        url, host = check_url(url)
        await self.precheck(url, host)
        async with s.lock:
            self._count(s, by)
            s.refs.clear()
            try:
                resp = await s.page.goto(url, wait_until="domcontentloaded")
            except Exception as e:  # noqa: BLE001
                raise self._nav_error(e, host)
            await self._settle(s)
            return await self.state(s, resp.status if resp is not None else None)

    def _nav_error(self, e: Exception, host: str) -> Error:
        msg = str(e).split("\n", 1)[0][:200]
        why = self.proxy.last_refusal(host) if self.proxy is not None else None
        if why:
            return Error(403, "blocked", why)
        if "ERR_TUNNEL_CONNECTION_FAILED" in msg or "ERR_PROXY" in msg:
            return Error(502, "unreachable", f"{host} could not be reached (or is not allowed)")
        if "Timeout" in msg:
            return Error(504, "timeout", f"{host} did not answer in time")
        if "Download is starting" in msg:
            return Error(409, "download", "this URL is a download: use browser_download with url")
        return Error(502, "navigation", msg)

    async def _settle(self, s: Session, quick: bool = False) -> None:
        p = s.page
        try:
            await p.wait_for_load_state("domcontentloaded", timeout=5000)
        except Exception:  # noqa: BLE001
            pass
        if not quick:
            try:
                await p.wait_for_load_state("networkidle", timeout=1500)
            except Exception:  # noqa: BLE001
                pass

    async def snapshot(self, s: Session, *, find: str = "", max_elements: int = 60,
                       text_chars: int = 2500, text_offset: int = 0) -> Dict[str, Any]:
        async with s.lock:
            p = s.page
            for k in [k for k in s.refs if k < POINT_REF_BASE]:     # a pending visual step's ref stays
                del s.refs[k]
            main: Dict[str, Any] = {}
            elements: List[Dict[str, Any]] = []
            nxt, total, frames, canvases = 1, 0, [], 0
            for i, fr in enumerate(p.frames[:12]):
                try:
                    r = await fr.evaluate(SNAPSHOT_JS, {
                        "attr": s.attr, "start": nxt, "maxEls": max(0, max_elements - len(elements)),
                        "textChars": text_chars if i == 0 else 0, "textOffset": max(0, text_offset),
                        "find": (find or "")[:60]})
                except Exception:  # noqa: BLE001 - a detached or cross-process frame
                    continue
                if i == 0:
                    main = r
                fhost = (urlsplit(r.get("url") or "").hostname or "").lower()
                for el in r.get("elements") or []:
                    el["frame"] = i
                    if i:
                        el["frame_host"] = fhost
                    forms = r.get("forms") or []
                    fi = int(el.get("form", -1))
                    form = forms[fi] if 0 <= fi < len(forms) else None
                    s.refs[el["ref"]] = {"frame": fr, "el": el, "form": form, "frame_url": r.get("url")}
                    elements.append(el)
                total += int(r.get("total") or 0)
                canvases += int(r.get("canvases") or 0)
                nxt = int(r.get("next") or nxt)
                if i and r.get("elements"):
                    frames.append({"index": i, "host": fhost})
            if not main:
                raise Error(502, "read", "the page could not be read")
            if s.cred_hold or await credentials.sensitive_state(p):
                for el in elements:                         # what was typed is not for the model to read back
                    el.pop("value", None)
            main["elements"] = elements
            main["total"] = total
            main["frames"] = frames
            main["canvases"] = canvases
            main["events"] = s.take_events()
            main["holder"] = s.holder
            s.page_info = {k: main.get(k) for k in ("url", "title", "headings", "has_password",
                                                     "has_payment")}
            return main

    async def inspect(self, s: Session, ref: int) -> Dict[str, Any]:
        """The facts the policy judges a click/type on: the element as read,
        its form, the page, and the fingerprint of what is there NOW."""
        async with s.lock:
            r = s.refs.get(int(ref))
            if r is None:
                raise Error(404, "ref", f"no element [{ref}] on the last reading: read the page again")
            now = await self._facts(s, r, int(ref))
            return {"element": r["el"], "form": r["form"], "frame_url": r["frame_url"],
                    "page": dict(s.page_info, url=s.page.url), "fingerprint": fingerprint(now),
                    "visible": bool(now.get("visible")), "disabled": bool(now.get("disabled"))}

    async def _facts(self, s: Session, r: Dict[str, Any], ref: int) -> Dict[str, Any]:
        try:
            now = await r["frame"].evaluate(ELEMENT_JS, [s.attr_of(ref), int(ref)])
        except Exception:  # noqa: BLE001
            now = None
        if not now:
            raise Error(409, "gone", f"element [{ref}] is no longer on the page: read the page again")
        return now

    # ── helpers of the click path (SPEC §223) ───────────────────────────────

    async def _page_hash(self, s: Session) -> str:
        parts = []
        for fr in list(s.page.frames)[:6]:
            try:
                parts.append(str(await fr.evaluate(STATE_JS)))
            except Exception:  # noqa: BLE001
                parts.append("-")
        return "|".join(parts)

    async def _click(self, r: Dict[str, Any], loc: Any, ref: int, attr: str,
                     position: Optional[List[float]], timeout_ms: int) -> None:
        """Click a point that REALLY reaches the element: scrolled into view,
        hit-tested through shadow roots, nearest the visible centre. A covered
        element is reported at once (`obstructed`) instead of timing out after
        15 s (a sticky header over a half-hidden button)."""
        want = [float(position[0]), float(position[1])] if position and len(position) == 2 else None
        cp = await r["frame"].evaluate(CLICKPOINT_JS, [attr, ref, want])
        if cp is None:
            raise Error(409, "gone", f"element [{ref}] is no longer on the page: read the page again")
        if float(cp.get("frac") or 0) <= 0:
            why = f" (a {cp['obstructor']} is over it)" if cp.get("obstructor") else ""
            raise Error(409, "obstructed", f"element [{ref}] is covered by another element{why}: nothing was "
                        "clicked. Close or scroll the overlay away, or hand the page to the person")
        # a point reached through the control's <label> (a visually-hidden checkbox, an overlaid
        # label) is a real hit but Playwright's own actionability check refuses it: the hit test
        # above already did that job, so the mouse click is forced
        await loc.click(position={"x": float(cp["pos"][0]), "y": float(cp["pos"][1])}, timeout=timeout_ms,
                        force=cp.get("via") == "label")

    # ── acting ─────────────────────────────────────────────────────────────

    async def act(self, s: Session, action: str, *, ref: Optional[int] = None, text: str = "",
                  option: str = "", submit: bool = False, direction: str = "down",
                  seconds: float = 0, expect: str = "", approved: bool = False,
                  by: str = "agent", position: Optional[List[float]] = None) -> Dict[str, Any]:
        lim = limits()
        async with s.lock:
            self._count(s, by)
            p = s.page
            before = p.url
            before_hash = ""
            s.accept_dialogs = approved
            try:
                if action in ("click", "type", "select", "check"):
                    r = s.refs.get(int(ref or 0))
                    if r is None:
                        raise Error(404, "ref", f"no element [{ref}] on the last reading: read the page again")
                    now = await self._facts(s, r, int(ref))
                    if expect and fingerprint(now) != expect:
                        raise Error(409, "changed", f"element [{ref}] changed since it was checked: "
                                    "nothing was done; read the page again")
                    loc = r["frame"].locator(f'[{s.attr_of(ref)}="{int(ref)}"]').first
                    if action == "click" or action == "check":
                        before_hash = await self._page_hash(s)
                        await self._click(r, loc, int(ref), s.attr_of(ref), position, lim["act_timeout_ms"])
                    elif action == "type":
                        if r["el"].get("password"):
                            raise Error(403, "password", "the model never types into password fields")
                        await loc.fill(str(text)[:4000], timeout=lim["act_timeout_ms"])
                        if submit:
                            await loc.press("Enter", timeout=lim["act_timeout_ms"])
                    else:
                        try:
                            await loc.select_option(label=str(option), timeout=lim["act_timeout_ms"])
                        except Exception:  # noqa: BLE001 - by value as a fallback
                            await loc.select_option(value=str(option), timeout=lim["act_timeout_ms"])
                elif action == "scroll":
                    dy = {"down": 650, "up": -650}.get(direction)
                    if direction == "top":
                        await p.evaluate("window.scrollTo(0, 0)")
                    elif direction == "bottom":
                        await p.evaluate("window.scrollTo(0, document.documentElement.scrollHeight)")
                    else:
                        await p.mouse.wheel(0, dy or 650)
                elif action == "wait":
                    if text:
                        await p.get_by_text(str(text)[:100]).first.wait_for(
                            timeout=min(lim["act_timeout_ms"], max(1.0, seconds or 10) * 1000))
                    else:
                        await asyncio.sleep(min(10.0, max(0.2, seconds or 1)))
                elif action == "back":
                    await p.go_back(wait_until="domcontentloaded")
                else:
                    raise Error(422, "action", f"unknown action {action!r}")
            except Error:
                raise
            except Exception as e:  # noqa: BLE001
                msg = str(e).split("\n", 1)[0][:200]
                if "Timeout" in msg and action == "wait":
                    raise Error(504, "timeout", f"«{text[:60]}» did not appear in time")
                raise Error(409, "failed", f"{action} did not work: {msg}")
            finally:
                # a click may start a navigation a moment later; typing and
                # scrolling do not (but an Enter may submit: settle anyway)
                await asyncio.sleep(0.25 if action in ("click", "check", "back") or submit else 0.02)
                if action in ("click", "check", "back") or submit:
                    await self._settle(s)
                s.accept_dialogs = False
            out = await self.state(s)
            out["navigated"] = out["url"] != before
            if before_hash:
                # did the page react at all? (a click on nothing is the signal that
                # the DOM path failed and a visual one may be tried, SPEC §223)
                out["changed"] = bool(out["navigated"]) or before_hash != await self._page_hash(s)
            if out["navigated"]:
                # numbers of the old page mean nothing on the new one; on the
                # same page they stay (a gone element fails the facts check)
                s.refs.clear()
            return out

    async def _sensitive(self, s: Session) -> bool:
        """Is a secret on this page right now? A credential flow in progress, a password input
        with a value in ANY frame (whoever filled it), or the page's own text echoing a filled value."""
        if s.cred_hold or await credentials.sensitive_state(s.page):
            return True
        if credentials.SECRETS.has(s.id):
            try:
                text = await s.page.evaluate("() => document.body ? document.body.innerText : ''")
            except Exception:  # noqa: BLE001
                return True
            return credentials.SECRETS.contains(str(text), s.id)
        return False

    async def _masks(self, s: Session) -> List[Any]:
        p = s.page
        sel = "input[type=password],input[data-eri-was-pw]"
        if s.cred_hold:
            sel += ',input:not([type=checkbox]):not([type=radio]):not([type=button]):not([type=submit]),textarea'
        return [fr.locator(sel) for fr in list(p.frames)[:12]] + [p.locator(f"[{s.attr}c]")]

    async def screenshot(self, s: Session, ref: Optional[int] = None, quality: int = 70,
                         cross: Optional[List[float]] = None, audience: str = "model") -> bytes:
        async with s.lock:
            p = s.page
            if audience != "person" and await self._sensitive(s):
                raise Error(409, "sensitive_page", "a credential is on this page: no picture is available for the model")
            masks = await self._masks(s)
            r = s.refs.get(int(ref)) if ref else None
            if r is not None:
                try:
                    await r["frame"].evaluate(HIGHLIGHT_JS, [s.attr_of(ref), int(ref), True])
                except Exception:  # noqa: BLE001
                    r = None
            if cross:
                try:
                    await p.evaluate(CROSS_JS, [float(cross[0]), float(cross[1]), True])
                except Exception:  # noqa: BLE001
                    cross = None
            try:
                # where the picture was taken: a point on it is a spot of THIS viewport and scroll
                s.last_view = await p.evaluate(VIEW_JS)
            except Exception:  # noqa: BLE001
                s.last_view = {}
            try:
                return await p.screenshot(type="jpeg", quality=max(30, min(90, quality)),
                                          timeout=limits()["act_timeout_ms"], mask=masks)
            finally:
                if cross:
                    try:
                        await p.evaluate(CROSS_JS, [0, 0, False])
                    except Exception:  # noqa: BLE001
                        pass
                if r is not None:
                    try:
                        await r["frame"].evaluate(HIGHLIGHT_JS, [s.attr_of(ref), int(ref), False])
                    except Exception:  # noqa: BLE001
                        pass

    async def download(self, s: Session, *, ref: Optional[int] = None, url: str = "",
                       expect: str = "") -> Tuple[bytes, str, str]:
        lim = limits()
        cap = downloads.max_bytes()
        async with s.lock:
            self._count(s, "agent")
            p = s.page
            s.expecting_download = True
            try:
                async with p.expect_download(timeout=max(lim["nav_timeout_ms"], 30000)) as info:
                    if ref:
                        r = s.refs.get(int(ref))
                        if r is None:
                            raise Error(404, "ref", f"no element [{ref}] on the last reading")
                        now = await self._facts(s, r, int(ref))
                        if expect and fingerprint(now) != expect:
                            raise Error(409, "changed", f"element [{ref}] changed: read the page again")
                        await r["frame"].locator(f'[{s.attr_of(ref)}="{int(ref)}"]').first.click()
                    else:
                        u, host = check_url(url)
                        await self.precheck(u, host)
                        try:
                            await p.goto(u)
                        except Exception as e:  # noqa: BLE001 - «Download is starting» is expected
                            if "Download is starting" not in str(e) and "net::ERR_ABORTED" not in str(e):
                                raise
                dl = await info.value
            except Error:
                raise
            except Exception as e:  # noqa: BLE001
                raise Error(409, "download", f"no download started ({str(e).splitlines()[0][:120]})")
            finally:
                s.expecting_download = False
            path = await dl.path()
            if path is None:
                raise Error(502, "download", f"download failed ({await dl.failure() or 'unknown'})")
            size = os.path.getsize(path)
            if size > cap:
                await dl.delete()
                raise Error(413, "too_large", f"the file is {size // 1024} KB, over the "
                            f"{cap // (1024 * 1024)} MB limit")
            with open(path, "rb") as f:
                raw = f.read(cap + 1)
            await dl.delete()
        try:
            mime, _kind = downloads.sniff(raw, dl.suggested_filename)
        except downloads.Refused as e:
            raise Error(415, "type", f"download refused: {e}")
        return raw, downloads.safe_name(dl.suggested_filename, mime), mime

    # ── a point on a screenshot → an element (SPEC §223) ────────────────────

    async def point(self, s: Session, x: float, y: float, convention: str, view: Dict[str, Any],
                    image_w: float = 0, image_h: float = 0) -> Dict[str, Any]:
        """The visual fallback's «resolve»: the model's point on the picture it
        saw → the real element under it (shadow roots and frames pierced), with
        the facts the policy judges. The caller clicks THAT element (`act` on
        the returned `ref` + `expect`), never the coordinates. Nothing resolved
        (blank space) → `resolved: false`."""
        async with s.lock:
            self._count(s, "agent")
            p = s.page
            if await self._sensitive(s):
                raise Error(409, "sensitive_page", "a credential is on this page: no visual step is available")
            try:
                cx, cy = grounding.to_client(x, y, convention, view, image_w, image_h)
                now = await p.evaluate(VIEW_JS)
                cur = grounding.to_current(cx, cy, view, now)
            except ValueError as e:
                raise Error(422, "point", str(e))
            if cur is None:
                raise Error(409, "stale", "the page scrolled or resized since the screenshot: look again")
            cx, cy = cur
            frame, ox, oy, el = p.main_frame, 0.0, 0.0, None
            for _ in range(5):
                h = await frame.evaluate_handle(DEEP_AT_JS, [cx - ox, cy - oy])
                el = h.as_element()
                if el is None:
                    break
                tag = await el.evaluate("e => e.tagName.toLowerCase()")
                if tag not in ("iframe", "frame"):
                    break
                child, box = await el.content_frame(), await el.bounding_box()
                if child is None or box is None:
                    el = None
                    break
                ins = await el.evaluate("e => [e.clientLeft, e.clientTop]")
                ox, oy = box["x"] + ins[0], box["y"] + ins[1]
                frame, el = child, None
            flags = await self._page_flags(p)
            page = {"url": p.url, "title": (await p.title())[:150], **flags}
            s.page_info = {k: page.get(k) for k in ("url", "title", "headings", "has_password", "has_payment")}
            base = {"client": [round(cx, 1), round(cy, 1)], "page": page}
            if el is None:
                return {**base, "resolved": False, "reason": "nothing there"}
            ref = POINT_REF_BASE + (s.point_seq % 9000)
            s.point_seq += 1
            res = await el.evaluate(RESOLVE_JS, {"attr": s.attr_of(ref), "ref": ref, "x": cx - ox, "y": cy - oy})
            if not res.get("resolved"):
                return {**base, "resolved": False, "reason": f"a {res.get('hit_tag') or 'non-interactive'} "
                        "element, nothing to click"}
            item = res["item"]
            idx = p.frames.index(frame) if frame in p.frames else 0
            item["frame"] = idx
            if idx:
                item["frame_host"] = (urlsplit(res.get("url") or "").hostname or "").lower()
            s.refs[ref] = {"frame": frame, "el": item, "form": res.get("form"), "frame_url": res.get("url")}
            return {**base, "resolved": True, "opaque": bool(res.get("opaque")), "ref": ref, "element": item,
                    "form": res.get("form"), "frame_url": res.get("url"), "position": res["pos"],
                    "fingerprint": fingerprint(res["fingerprint_facts"])}

    async def _page_flags(self, p: Any) -> Dict[str, Any]:
        out: Dict[str, Any] = {"has_password": False, "has_payment": False, "headings": []}
        for i, fr in enumerate(list(p.frames)[:12]):
            try:
                f = await fr.evaluate(PAGE_FLAGS_JS)
            except Exception:  # noqa: BLE001
                continue
            out["has_password"] = out["has_password"] or bool(f.get("has_password"))
            out["has_payment"] = out["has_payment"] or bool(f.get("has_payment"))
            if i == 0:
                out["headings"] = f.get("headings") or []
        return out

    # ── the person in the live view ────────────────────────────────────────

    async def user_input(self, s: Session, kind: str, *, x: float = 0, y: float = 0, text: str = "",
                         key: str = "", dy: float = 0) -> Dict[str, Any]:
        async with s.lock:
            s.last = time.time()
            p = s.page
            s.refs.clear()
            if kind == "click":
                vp = p.viewport_size or {"width": 1280, "height": 800}
                await p.mouse.click(max(0, min(vp["width"] - 1, float(x))),
                                    max(0, min(vp["height"] - 1, float(y))))
            elif kind == "type":
                await p.keyboard.type(str(text)[:2000])
            elif kind == "key":
                if key not in KEYS:
                    raise Error(422, "key", "key not allowed")
                await p.keyboard.press(" " if key == "Space" else key)
            elif kind == "scroll":
                await p.mouse.wheel(0, max(-3000, min(3000, float(dy))))
            elif kind == "back":
                await p.go_back()
            else:
                raise Error(422, "kind", "unknown input")
            await asyncio.sleep(0.2)
            await self._settle(s, quick=True)
            return await self.state(s)

    async def cookies(self, s: Session) -> List[Dict[str, Any]]:
        return await s.context.cookies()

    async def add_cookies(self, s: Session, cookies: List[Dict[str, Any]]) -> int:
        keep = ("name", "value", "domain", "path", "expires", "httpOnly", "secure", "sameSite")
        clean = [{k: c[k] for k in keep if k in c} for c in cookies if c.get("name") and c.get("domain")]
        if clean:
            await s.context.add_cookies(clean)
        return len(clean)
