# SPDX-License-Identifier: AGPL-3.0-only
"""Credential hand-off, the agent's half (SPEC §232; design 2026-11-16).

`CredentialService` holds the per-request ephemeral HPKE keys (process memory
only), signs requests with the agent's identity, and — when the person's device
returns a signed sealed envelope — verifies, opens, re-checks the page and fills
and submits in ONE operation. The model, brain-assist and the logs only ever see
one of `logged_in | failed | needs_2fa | blocked_origin`.

EVERY security check is here. brain-assist is a relay that is NOT trusted: the
flag, the allowlist, the origin rules, expiry, single use and the signatures are
enforced by this module and by nothing upstream.

The page is reached through a small `Driver` (real: `PwDriver`, Playwright; the
tests of brain-assist use a fake one) so the protocol is testable without a
browser; the DOM rules live in `PwDriver` and are exercised in Chromium by
`credential_selftest`.
"""
from __future__ import annotations

import asyncio
import hmac
import logging
import os
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from . import credcrypto as cc
from .credcrypto import CredError

log = logging.getLogger("browser-agent.credentials")


def flag() -> bool:
    return os.getenv("CREDENTIAL_HANDOFF", "").strip().lower() in ("1", "true", "yes", "on")


# ── what must never leave: the registry of live secrets ─────────────────────

class Secrets:
    """The values filled in a session, in every rendering a page or a log may echo.
    Kept for the session's life ONLY to scrub echoes (a failed login that prints the
    user name, a URL with `?password=`); dropped when the session closes. This is the
    last line of defence, not the first (SPEC §232: the trade against zeroizing)."""

    def __init__(self) -> None:
        self._by: Dict[str, List[str]] = {}

    def add(self, sid: str, values: List[str]) -> None:
        cur = self._by.setdefault(sid, [])
        for v in values:
            for x in cc.variants(v):
                if x not in cur:
                    cur.append(x)

    def drop(self, sid: str) -> None:
        self._by.pop(sid, None)

    def active(self) -> bool:
        return bool(self._by)

    def has(self, sid: str) -> bool:
        return sid in self._by

    def contains(self, text: str, sid: Optional[str] = None) -> bool:
        pools = [self._by.get(sid, [])] if sid else list(self._by.values())
        return any(x in text for pool in pools for x in pool)

    def scrub(self, text: str, sids: Optional[Any] = None) -> str:
        """`sids=None`: every live secret (LOGS only: nobody reads a log as an oracle). A response
        to a person passes the session ids it may speak about, so Alice's secrets never decide
        what Bob's response says (V4-H1: a `[redacted]` in Bob's reply would confirm Alice's value)."""
        pools = self._by.values() if sids is None else [self._by.get(x, []) for x in sids]
        for pool in pools:
            for x in sorted(pool, key=len, reverse=True):
                if x in text:
                    text = text.replace(x, "[redacted]")
        return text

    def scrub_obj(self, o: Any, sids: Optional[Any] = None) -> Any:
        if isinstance(o, str):
            return self.scrub(o, sids)
        if isinstance(o, list):
            return [self.scrub_obj(x, sids) for x in o]
        if isinstance(o, dict):
            return {k: self.scrub_obj(v, sids) for k, v in o.items()}
        return o

    def contains_any(self, text: str, sids: Any) -> bool:
        return any(x in text for sid in sids for x in self._by.get(sid, []))


SECRETS = Secrets()


def install_log_scrub() -> None:
    """Every log record, from any logger, goes through the registry (idempotent)."""
    prev = logging.getLogRecordFactory()
    if getattr(prev, "_eri_scrub", False):
        return

    def clean(x: Any) -> Any:
        if isinstance(x, str):
            return SECRETS.scrub(x)
        if x is None or isinstance(x, (bool, int, float)):
            return x
        return SECRETS.scrub(str(x))

    def factory(*a: Any, **k: Any) -> logging.LogRecord:
        rec = prev(*a, **k)
        if SECRETS.active():
            try:
                rec.msg = clean(rec.msg)
                if isinstance(rec.args, tuple):
                    rec.args = tuple(clean(x) for x in rec.args)
                elif isinstance(rec.args, dict):
                    rec.args = {kk: clean(v) for kk, v in rec.args.items()}
                if rec.exc_info:             # a traceback prints the exception's text: keep the type only
                    rec.exc_text = getattr(rec.exc_info[0], "__name__", "error")
                    rec.exc_info = None
            except Exception:  # noqa: BLE001
                rec.msg, rec.args = "[log line withheld]", ()
        return rec
    factory._eri_scrub = True                 # type: ignore[attr-defined]
    logging.setLogRecordFactory(factory)


# ── the page ────────────────────────────────────────────────────────────────

class Driver:
    """What the service needs of a page. `PwDriver` is the real one."""
    holder_is_user: bool = False

    async def top_url(self) -> str: raise NotImplementedError
    async def has_payment(self) -> bool: raise NotImplementedError
    def mark(self) -> Any: raise NotImplementedError                      # a point in the navigation history
    def urls_since(self, mark: Any) -> Optional[List[str]]: raise NotImplementedError   # None = the page itself changed
    async def probe(self, want: List[str]) -> Dict[str, Any]: raise NotImplementedError
    async def fill(self, name: str, value: str) -> bool: raise NotImplementedError
    async def submit(self, name: str) -> None: raise NotImplementedError
    async def observe(self) -> Dict[str, Any]: raise NotImplementedError
    async def clear(self) -> None: raise NotImplementedError
    # D1: a fingerprint of the page's forms (field names/types, form action path, method; never values)
    async def form_state(self) -> Dict[str, Any]: return {"fp": "fp0"}
    # D2: the submit target is still the one probed, same origin, POST (checked again right before Enter)
    async def recheck_submit(self) -> bool: return True
    # D2: while the form is submitted, no request with a body may go anywhere but the probed target
    async def guard_start(self, origin: str) -> None: return None
    async def guard_stop(self) -> bool: return False            # True = a request was refused
    async def guard_phase(self, phase: str) -> None: return None  # "fill" (default) -> "submit" (V4-H1)


@dataclass
class Pending:
    request_id: str
    owner: str
    sid: str
    origin: str
    blob: bytes
    eph: bytearray
    expires: float
    mark: Any = None
    page_ref: Any = None
    page: str = ""
    form_fp: str = ""


@dataclass
class Limits:
    per_owner: int = 6            # requests per window
    window_s: float = 600.0
    max_pending: int = 20


class CredentialService:
    def __init__(self, directory: Optional[str] = None, *, allowlist: Optional[List[str]] = None,
                 allow_loopback_http: bool = False, clock: Callable[[], float] = time.time,
                 limits: Optional[Limits] = None):
        self.dir = directory or cc.cred_dir()
        if allowlist is None:
            allowlist, bad = cc.parse_allowlist(os.getenv("CREDENTIAL_ALLOWED_ORIGINS", ""))
            if bad:
                log.warning("credential allowlist: %d entries ignored (wildcard, not https or a money site)", len(bad))
        self.allowlist = list(allowlist)
        self.allow_paths = cc.parse_allow_paths(os.getenv("CREDENTIAL_ALLOWED_ORIGINS", "")) if allowlist is None else {}
        self.allow_loopback_http = allow_loopback_http
        self.clock = clock
        self.limits = limits or Limits()
        self._pending: Dict[str, Pending] = {}
        self._recent: Dict[str, List[float]] = {}
        self._identity: Any = None

    # ── helpers ─────────────────────────────────────────────────────────────

    def identity(self) -> Any:
        if self._identity is None:
            self._identity = cc.load_identity(self.dir)
        return self._identity

    def _origin_ok(self, url: str) -> str:
        """The exact origin of `url`, if it may receive a credential, else CredError."""
        o = cc.origin_of(url, allow_loopback_http=self.allow_loopback_http)
        if o not in self.allowlist:
            raise CredError("not_allowed")
        if o.startswith("https://") and cc.sensitive_host(o):
            raise CredError("sensitive")
        return o

    def _page_ok(self, url: str, origin: str) -> str:
        """origin + path of the page; if the owner listed paths for this origin, it must be one of them."""
        page = cc.page_of(url, allow_loopback_http=self.allow_loopback_http)
        paths = self.allow_paths.get(origin)
        if paths and page[len(origin):] not in paths:
            raise CredError("path")
        return page

    def _sweep(self) -> None:
        now = self.clock()
        for rid in [r for r, p in self._pending.items() if p.expires < now]:
            self._drop(rid)

    def _drop(self, rid: str, wipe: bool = True) -> Optional[Pending]:
        p = self._pending.pop(rid, None)
        if p is not None and wipe:
            cc.wipe(p.eph)
        return p

    def forget_session(self, sid: str) -> None:
        for rid in [r for r, p in self._pending.items() if p.sid == sid]:
            self._drop(rid)
        SECRETS.drop(sid)

    # ── step 1: the request ─────────────────────────────────────────────────

    async def request(self, drv: Driver, owner: str, sid: str) -> Dict[str, Any]:
        """The signed request for the page the agent is on NOW (the model names nothing)."""
        if not flag():
            raise CredError("off")
        self._sweep()
        try:
            if drv.holder_is_user:
                raise CredError("holder")
            url = await drv.top_url()
            origin = self._origin_ok(url)
            page = self._page_ok(url, origin)
            if await drv.has_payment():
                raise CredError("payment")
            fp = str((await drv.form_state()).get("fp") or "")
            if not fp:
                raise CredError("no_form")
        except CredError:
            return {"result": "blocked_origin"}
        now = self.clock()
        mine = [t for t in self._recent.get(owner, []) if t > now - self.limits.window_s]
        if len(mine) >= self.limits.per_owner or len(self._pending) >= self.limits.max_pending:
            raise CredError("rate")
        self._recent[owner] = mine + [now]
        for rid in [r for r, p in self._pending.items() if p.sid == sid]:      # one live request per page
            self._drop(rid)
        fields, blob, sig, eph = cc.new_request(self.identity(), origin, page=page, form_fp=fp, now=now)
        self._pending[fields["request_id"]] = Pending(
            fields["request_id"], owner, sid, origin, blob, eph, float(fields["expires"]), drv.mark(),
            getattr(drv, "page_ref", None), page, fp)
        return {"request_id": fields["request_id"], "blob": cc.b64e(blob), "sig": sig,
                "agent_kid": fields["agent_kid"], "origin": origin, "page": page, "expires": fields["expires"]}

    # ── step 2: the envelope ────────────────────────────────────────────────

    async def fill(self, drv: Driver, owner: str, sid: str, env: Dict[str, Any]) -> str:
        """One of `cc.RESULTS`. Never raises, never says why (the log has a fixed token)."""
        p: Optional[Pending] = None
        buf: Optional[bytearray] = None
        try:
            if not flag():
                return "failed"
            self._sweep()
            rid = str(env.get("request_id") or "") if isinstance(env, dict) else ""
            cand = self._pending.get(rid)
            if cand is None or cand.owner != owner or cand.sid != sid:
                return self._refuse("unknown_request")
            p = self._drop(rid, wipe=False)   # SINGLE USE: gone from the first attempt, whatever follows
            if p is None or self.clock() > p.expires:
                return self._refuse("expired")
            if not isinstance(env, dict) or env.get("v") != 1 or set(env) - {"v", "request_id", "kid", "sealed", "sig"}:
                return self._refuse("shape")
            der = cc.paired_key(self.dir, owner, str(env.get("kid") or ""))
            if der is None:
                return self._refuse("unpaired")
            sealed, sig = cc.b64d(str(env.get("sealed") or "")), cc.b64d(str(env.get("sig") or ""))
            cc.verify_envelope(der, p.blob, sealed, sig)          # BEFORE opening anything
            # the page must still be the one that was approved (checked again after opening)
            if await self._moved(drv, p):
                return "blocked_origin"
            buf = cc.open_sealed(p.blob, sealed, p.eph)
            cc.wipe(p.eph)                                          # the key has done its one job
            values = cc.parse_plain(buf)
            cc.wipe(buf)
            SECRETS.add(sid, list(values.values()))
            if await self._moved(drv, p):
                return "blocked_origin"
            return await self._do_fill(drv, p, values)
        except CredError as e:
            return self._refuse(e.code)
        except Exception as e:  # noqa: BLE001 - fixed token only: the text may hold page or value
            log.warning("credential fill failed (%s)", type(e).__name__)
            return "failed"
        finally:
            if buf is not None:
                cc.wipe(buf)
            if p is not None:
                cc.wipe(p.eph)

    def _refuse(self, token: str) -> str:
        log.info("credential fill refused: %s", token)
        return "failed"

    async def _moved(self, drv: Driver, p: Pending) -> bool:
        """True if the page is no longer the approved origin (exact), or went anywhere else
        since the request, or the person took over."""
        if drv.holder_is_user:
            return True
        try:
            url = await drv.top_url()
            if self._origin_ok(url) != p.origin or self._page_ok(url, p.origin) != p.page:
                return True
            seen = drv.urls_since(p.mark)
            if seen is None:
                return True
            return any(cc.origin_of(u, allow_loopback_http=self.allow_loopback_http) != p.origin for u in seen)
        except CredError:
            return True

    async def _do_fill(self, drv: Driver, p: Pending, values: Dict[str, str]) -> str:
        want = [k for k in cc.FIELDS if k in values]
        if await drv.has_payment():
            return "blocked_origin"
        gate = await drv.probe(want)
        if gate.get("ok") and str((await drv.form_state()).get("fp") or "") != p.form_fp:
            gate = {"ok": False, "reason": "form"}          # D1: not the page the person approved
        if not gate.get("ok"):
            return "blocked_origin" if gate.get("reason") in ("form", "origin") else self._refuse(str(gate.get("reason") or "gate"))
        guarded = False
        try:
            # V4-H1: the guard goes up BEFORE the first character is typed: while the values sit
            # in the DOM a script of the page (XSS, a third-party tag) can read them, and a GET
            # to another origin is enough to carry them out. The same refusal covers fill and submit.
            await drv.guard_start(p.origin)
            guarded = True
            for name in want:
                if not await drv.fill(name, values[name]):
                    await drv.clear()
                    return self._refuse("fill")
            if await self._moved(drv, p):
                await drv.clear()
                return "blocked_origin"
            if not await drv.recheck_submit():                  # D2: the target moved after the probe
                await drv.clear()
                return "blocked_origin"
            await drv.guard_phase("submit")
            await drv.submit(want[-1])
            obs = await drv.observe()
            guarded = False
            if await drv.guard_stop():                          # D2: a body tried to leave for another target
                await drv.clear()
                return "blocked_origin"
        except BaseException:
            if guarded:
                try:
                    await drv.guard_stop()
                except Exception:  # noqa: BLE001
                    pass
            try:
                await drv.clear()
            finally:
                pass
            raise
        finally:
            if guarded:                                         # an early return left the guard up
                try:
                    await drv.guard_stop()
                except Exception:  # noqa: BLE001
                    pass
        try:
            if not obs.get("same_origin", True) or obs.get("kept"):      # elsewhere, or the form never went
                return "failed"
            if obs.get("has_otp") and not obs.get("has_pw"):
                return "needs_2fa"
            if obs.get("has_pw"):
                return "needs_2fa" if want == ["username"] else "failed"
            return "logged_in"
        finally:
            await drv.clear()


# ── Playwright driver ───────────────────────────────────────────────────────

_COMMON_JS = r"""
const proto = (C, k) => Object.getOwnPropertyDescriptor(C.prototype, k).get;
const formOf = (el) => proto(HTMLInputElement, 'form').call(el);
const gattr = (n, k) => Element.prototype.getAttribute.call(n, k);
const same = (u) => { try { return new URL(u, location.href).origin === location.origin; } catch (e) { return false; } };
const cheap = (el) => {
  if (!el.isConnected || el.disabled || el.readOnly) return false;
  for (let n = el; n; n = n.parentElement) {
    const st = getComputedStyle(n);
    if (st.display === 'none' || (n === el && st.visibility !== 'visible') || parseFloat(st.opacity) < 0.5) return false;
  }
  const r = el.getBoundingClientRect();
  // off the page to the left or above cannot be scrolled to: not there for a person
  return r.width >= 12 && r.height >= 12 && r.right + scrollX > 0 && r.bottom + scrollY > 0;
};
const OTP_RX = /otp|totp|2fa|mfa|one.?time|verif|authenticator|codice|security.?code|passcode|token/i;
const isOtp = (e) => (gattr(e, 'autocomplete') || '').toLowerCase().includes('one-time-code') ||
  OTP_RX.test([gattr(e, 'name'), gattr(e, 'id'), gattr(e, 'aria-label'), gattr(e, 'placeholder')].join(' '));
const TEXTISH = ['text', 'email', 'tel'];
const formOk = (f) => {
  if (!f) return false;
  if ((gattr(f, 'method') || 'get').toLowerCase() !== 'post') return false;
  if (!same(gattr(f, 'action') || '')) return false;
  if (!['', '_self'].includes((gattr(f, 'target') || '').toLowerCase())) return false;
  const els = Array.from(proto(HTMLFormElement, 'elements').call(f));
  return els.every(b => !['submit', 'image', 'button'].includes(b.type) ||
    ((!b.hasAttribute('formaction') || (same(gattr(b, 'formaction')) &&
       new URL(gattr(b, 'formaction'), location.href).pathname === new URL(gattr(f, 'action') || '', location.href).pathname)) &&
     (!b.hasAttribute('formmethod') || (gattr(b, 'formmethod') || '').toLowerCase() === 'post') &&
     (!b.hasAttribute('formtarget') || ['', '_self'].includes((gattr(b, 'formtarget') || '').toLowerCase()))));
};
const target = (f) => { const u = new URL(gattr(f, 'action') || '', location.href); return u.origin + u.pathname; };
"""

PROBE_JS = r"""
(a) => {
""" + _COMMON_JS + r"""
  const attr = a.attr, want = a.want;
  document.querySelectorAll('[' + attr + ']').forEach(e => e.removeAttribute(attr));
  const fail = (reason) => ({ok: false, reason});
  const inputs = Array.from(document.querySelectorAll('input'));
  const pws = inputs.filter(e => e.type === 'password' && cheap(e));
  const hit = (el) => {
    el.scrollIntoView({block: 'center', inline: 'center'});
    const r = el.getBoundingClientRect();
    if (r.right <= 0 || r.bottom <= 0 || r.left >= innerWidth || r.top >= innerHeight) return false;
    return [[.5, .5], [.15, .5], [.85, .5]].every(([fx, fy]) => document.elementFromPoint(r.left + r.width * fx, r.top + r.height * fy) === el);
  };
  let tgt = '';
  const pick = (el, name) => { if (!el || !hit(el)) return false; el.setAttribute(attr, name); tgt = target(formOf(el)); return true; };
  let pw = null;
  if (want.includes('password')) {
    if (pws.length !== 1) return fail('password_field');
    pw = pws[0];
    if (!formOk(formOf(pw))) return fail('form');
    if (!pick(pw, 'password')) return fail('hidden');
  }
  if (want.includes('username')) {
    let un = null;
    if (pw) {
      const f = formOf(pw);
      const els = Array.from(proto(HTMLFormElement, 'elements').call(f));
      const before = els.slice(0, els.indexOf(pw)).filter(e => e.tagName === 'INPUT' && TEXTISH.includes(e.type) && cheap(e));
      un = before.length ? before[before.length - 1] : null;
    } else {
      if (pws.length) return fail('password_field');
      const c = inputs.filter(e => TEXTISH.includes(e.type) && cheap(e) && !isOtp(e));
      if (c.length !== 1) return fail('username_field');
      un = c[0];
      if (!formOk(formOf(un))) return fail('form');
    }
    if (!un) return fail('username_field');
    if (!pick(un, 'username')) return fail('hidden');
  }
  if (want.includes('totp')) {
    if (pws.length) return fail('password_field');
    const c = inputs.filter(e => ['text', 'tel', 'number'].includes(e.type) && cheap(e) && isOtp(e));
    if (c.length !== 1) return fail('totp_field');
    if (!formOk(formOf(c[0]))) return fail('form');
    if (!pick(c[0], 'totp')) return fail('hidden');
  }
  return {ok: true, target: tgt};
}
"""

FORM_STATE_JS = r"""
() => {
""" + _COMMON_JS + r"""
  const out = [];
  document.querySelectorAll('form').forEach(f => {
    const els = Array.from(proto(HTMLFormElement, 'elements').call(f)).filter(e => e.tagName === 'INPUT' && e.type !== 'hidden' && e.type !== 'submit' && e.type !== 'button' && cheap(e));
    if (!els.length) return;
    out.push([target(f), (gattr(f, 'method') || 'get').toLowerCase(), els.map(e => e.type + ':' + (gattr(e, 'name') || '') + ':' + (gattr(e, 'autocomplete') || ''))]);
  });
  // visible inputs outside any form (a decoy password box) count too
  const loose = Array.from(document.querySelectorAll('input')).filter(e => !formOf(e) && e.type !== 'hidden' && cheap(e)).map(e => e.type + ':' + (gattr(e, 'name') || ''));
  return JSON.stringify([out, loose]);
}
"""

RECHECK_JS = r"""
(a) => {
""" + _COMMON_JS + r"""
  const els = Array.from(document.querySelectorAll('[' + a.attr + ']'));
  if (!els.length) return false;
  return els.every(e => { const f = formOf(e); return f && formOk(f) && target(f) === a.target; });
}
"""

PREP_JS = r"""
([attr, name]) => {
  const el = document.querySelector('[' + attr + '="' + name + '"]');
  if (!el || !el.isConnected) return false;
  const r = el.getBoundingClientRect();
  const t = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
  if (t !== el) return false;
  el.focus();
  if (document.activeElement !== el) return false;
  el.value = '';
  return true;
}
"""

CHECK_JS = r"""
([attr, name, n]) => {
  const el = document.querySelector('[' + attr + '="' + name + '"]');
  return !!el && document.activeElement === el && el.value.length === n;
}
"""

OBSERVE_JS = r"""
(a) => {
""" + _COMMON_JS + r"""
  const inputs = Array.from(document.querySelectorAll('input'));
  const kept = a && a.attr ? Array.from(document.querySelectorAll('[' + a.attr + ']')).some(e => cheap(e)) : false;
  return {kept, has_pw: inputs.some(e => e.type === 'password' && cheap(e)),
          has_otp: inputs.some(e => ['text', 'tel', 'number'].includes(e.type) && cheap(e) && isOtp(e)),
          origin: location.origin, url: location.href};
}
"""

CLEAR_JS = r"""
(attr) => {
  document.querySelectorAll('[' + attr + ']').forEach(e => { try { e.value = ''; e.dispatchEvent(new Event('input', {bubbles: true})); } catch (x) {} });
  document.querySelectorAll('input[type=password],input[data-eri-was-pw]').forEach(e => { try { e.value = ''; } catch (x) {} });
}
"""

# An input that was ever a password field (the init script marks it on its first `input` event) counts
# even if the page flipped it to type=text («show password»).
SENSITIVE_JS = r"""
() => Array.from(document.querySelectorAll('input[type=password],input[data-eri-was-pw]')).some(e => e.value && e.value.length > 0)
"""

INIT_SCRIPT = """
document.addEventListener('input', function (e) {
  var t = e.target;
  if (t && t.tagName === 'INPUT' && t.type === 'password') t.setAttribute('data-eri-was-pw', '1');
}, true);
"""


def _raw_origin(url: str) -> str:
    from urllib.parse import urlsplit
    u = urlsplit(url)
    return f"{u.scheme}://{u.netloc}".lower()


def decide_login_request(method: str, url: str, origin: str, target: str, rtype: str, phase: str,
                         leaks: bool = False) -> str:
    """What the login window does with one request of the page: "ok" | "block" | "violation".
    `origin` is the approved origin, `target` the lower-cased `scheme://host/path` the form posts
    to, `phase` "fill" (values typed, nothing sent yet) or "submit". "violation" aborts the login
    (a body tried to leave for another target, or a secret is in the URL); "block" refuses the
    request quietly (a harmless same-origin or third-party ping is not worth failing the login)."""
    from urllib.parse import urlsplit
    u = urlsplit(url)
    if u.scheme in ("data", "blob", "about"):
        return "ok"                                   # inline, no network
    same = f"{u.scheme}://{u.netloc}".lower() == origin.lower()
    full = f"{u.scheme}://{u.netloc}{u.path}".lower()
    if leaks:
        return "violation"
    if method.upper() in ("GET", "HEAD", "OPTIONS"):
        if same:
            return "ok"
        if phase == "submit" and rtype == "Document" and method.upper() == "GET":
            return "ok"                               # the redirect a login legitimately follows
        return "block"
    if full == target:
        return "ok"
    return "violation" if (phase == "submit" or not same) else "block"


class PwDriver(Driver):
    """The real page: a Playwright page of one browser session (top frame only)."""

    def __init__(self, s: Any, mgr: Any):
        self.s, self.mgr = s, mgr
        self.page = s.page
        self.page_ref = self.page
        self.attr = s.attr + "c"
        self.target = ""
        self._start_origin = _raw_origin(self.page.url)

    @property
    def holder_is_user(self) -> bool:                      # type: ignore[override]
        return self.s.holder == "user"

    async def top_url(self) -> str:
        if self.s.page is not self.page:
            raise CredError("page_changed")
        return self.page.url

    async def has_payment(self) -> bool:
        return bool((await self.mgr._page_flags(self.page)).get("has_payment"))

    def mark(self) -> Any:
        return len(self.s.nav_log)

    def urls_since(self, mark: Any) -> Optional[List[str]]:
        if self.s.page is not self.page or self.page.is_closed():
            return None
        return list(self.s.nav_log[int(mark):])

    async def probe(self, want: List[str]) -> Dict[str, Any]:
        r = await self.page.main_frame.evaluate(PROBE_JS, {"attr": self.attr, "want": want})
        self.target = str(r.get("target") or "")
        return r

    async def form_state(self) -> Dict[str, Any]:
        import hashlib
        raw = await self.page.main_frame.evaluate(FORM_STATE_JS)
        return {"fp": hashlib.sha256(str(raw).encode()).hexdigest()[:32] if raw != '[[],[]]' else ""}

    async def recheck_submit(self) -> bool:
        return bool(await self.page.main_frame.evaluate(RECHECK_JS, {"attr": self.attr, "target": self.target}))

    async def guard_start(self, origin: str) -> None:
        """CDP Fetch interception on the page for the whole login window: the typing AND the submit.
        (Playwright's `route` does NOT see the hops of a redirect, so a 307/308 would resend the body
        unseen: measured, SPEC §232.) V4-H1: a GET is no longer a free pass. Cross-origin reads are
        refused (a beacon `new Image().src=…?p=` carries a password as well as a POST does); the only
        cross-origin request let through is the top-level GET navigation of the submit phase (the
        redirect to the identity provider a login needs), and never with a secret in its URL."""
        self._viol = False
        self._phase = "fill"
        self._guard = decide_login_request
        want = self.target.lower()
        sid = getattr(self.s, "id", None)
        cdp = await self.page.context.new_cdp_session(self.page)
        self._cdp = cdp

        async def paused(ev: Any) -> None:
            req = ev.get("request") or {}
            verdict = decide_login_request(
                str(req.get("method") or "GET"), str(req.get("url") or ""), origin, want,
                str(ev.get("resourceType") or ""), self._phase,
                leaks=SECRETS.contains(str(req.get("url") or ""), sid) if SECRETS.has(sid or "") else False)
            try:
                if verdict == "ok":
                    await cdp.send("Fetch.continueRequest", {"requestId": ev["requestId"]})
                else:                              # another origin, another path, a redirect that kept the body
                    if verdict == "violation":
                        self._viol = True
                    await cdp.send("Fetch.failRequest", {"requestId": ev["requestId"], "errorReason": "BlockedByClient"})
            except Exception:  # noqa: BLE001 - the page went away
                pass
        cdp.on("Fetch.requestPaused", lambda ev: asyncio.ensure_future(paused(ev)))
        await cdp.send("Fetch.enable", {"patterns": [{"urlPattern": "*", "requestStage": "Request"}]})

    async def guard_phase(self, phase: str) -> None:
        self._phase = phase

    async def guard_stop(self) -> bool:
        cdp = getattr(self, "_cdp", None)
        if cdp is not None:
            self._cdp = None
            try:
                await cdp.send("Fetch.disable")
                await cdp.detach()
            except Exception:  # noqa: BLE001
                pass
        return bool(getattr(self, "_viol", False))

    async def fill(self, name: str, value: str) -> bool:
        fr = self.page.main_frame
        if not await fr.evaluate(PREP_JS, [self.attr, name]):
            return False
        await self.page.keyboard.insert_text(value)       # CDP Input.insertText: no argument logging
        ok = await fr.evaluate(CHECK_JS, [self.attr, name, len(value)])
        self.s.cred_hold = True
        return bool(ok)

    async def submit(self, name: str) -> None:
        before = self.page.url
        first = await self.observe()
        start = (first["has_pw"], first["has_otp"])
        await self.page.keyboard.press("Enter")
        deadline = time.monotonic() + 4.0
        while time.monotonic() < deadline:
            await asyncio.sleep(0.2)
            if self.page.is_closed() or self.page.url != before:
                break
            try:
                o = await self.page.main_frame.evaluate(OBSERVE_JS, {"attr": self.attr})
            except Exception:  # noqa: BLE001 - a navigation in flight
                continue
            if (bool(o.get("has_pw")), bool(o.get("has_otp"))) != start:
                break
        await self.mgr._settle(self.s)

    async def observe(self) -> Dict[str, Any]:
        o: Dict[str, Any] = {}
        for _ in range(4):                                  # a navigation may still be in flight
            try:
                o = await self.page.main_frame.evaluate(OBSERVE_JS, {"attr": self.attr})
                break
            except Exception:  # noqa: BLE001
                await asyncio.sleep(0.3)
        if not o:
            return {"has_pw": True, "has_otp": False, "same_origin": False}
        return {"has_pw": bool(o.get("has_pw")), "has_otp": bool(o.get("has_otp")), "kept": bool(o.get("kept")),
                "same_origin": _raw_origin(o.get("url") or "") == self._start_origin}

    async def clear(self) -> None:
        try:
            await self.page.main_frame.evaluate(CLEAR_JS, self.attr)
        except Exception:  # noqa: BLE001 - the page navigated away: nothing left to clear
            pass


async def sensitive_state(page: Any) -> bool:
    """A password input with a value in ANY frame, whoever filled it."""
    for fr in list(page.frames)[:12]:
        try:
            if await fr.evaluate(SENSITIVE_JS):
                return True
        except Exception:  # noqa: BLE001 - a detached frame has nothing
            continue
    return False
