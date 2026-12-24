# SPDX-License-Identifier: MPL-2.0
"""The «Test connection» of a mailbox: IMAP login + SMTP login, then logout.

What it does NOT do: select or list any folder, fetch any message, send any
message. It only proves that the server is reachable over verified TLS and
that the credentials are accepted (plus the IMAP capability list that comes
with the greeting/login).

Security properties (each one has a test in test_mail_check.py):

- TLS only. Port 993/465 = implicit TLS, 143/587 = STARTTLS **required**: if the
  server does not offer it the check fails, it never logs in in clear.
  Certificates and host names are verified; there is no switch to turn it off.
- SSRF: the host is resolved ONCE here, every returned address must be a public
  (`is_global`) one, and the connection goes to that pinned IP (SNI and the
  certificate check still use the host name). Re-resolution by the client
  library, and therefore DNS rebinding, cannot happen. Private networks (the
  install's own services live there) are refused unless the OPERATOR lists them
  in `MAIL_ALLOW_PRIVATE_CIDRS`; loopback, link-local (cloud metadata),
  unspecified, multicast, cloud-metadata and site-local addresses are refused even then. Nothing a person
  sends can relax this. No redirects exist in these protocols.
- Hard timeouts on every socket operation; the caller adds an overall deadline.
- Only short codes come back, never server text, never the credential.
  Server text is classified here (`app_password_required`, `rejected`…) and
  dropped. Nothing is logged.

`resolver`, `ssl_context` and `policy` are parameters, not environment, so that
tests can talk to an in-process server while nothing in production can switch
verification off.
"""
from __future__ import annotations

import imaplib
import ipaddress
import os
import re
import smtplib
import socket
import ssl
import threading
from typing import Any, Callable, Dict, List, Optional

from . import mail_auth, mail_providers, netguard

TIMEOUT_S = 10.0
DEADLINE_S = 25.0          # hard cap for the whole test, whatever the server does
IMAP_PORTS = {993, 143}
SMTP_PORTS = {465, 587}
STARTTLS_PORTS = {143, 587}


# ── address policy ──────────────────────────────────────────────────────────

def _unwrap(ip):
    return ip.ipv4_mapped if getattr(ip, "ipv4_mapped", None) else ip


def _operator_private_nets() -> List[Any]:
    out = []
    for part in (os.getenv("MAIL_ALLOW_PRIVATE_CIDRS") or "").split(","):
        part = part.strip()
        if part:
            try:
                out.append(ipaddress.ip_network(part, strict=False))
            except ValueError:
                continue
    return out


def default_policy(ip) -> bool:
    ip = _unwrap(ip)
    if str(ip) in netguard.ALWAYS_BLOCKED:         # cloud metadata: no operator CIDR (CGNAT, ULA) opens it
        return False
    if (ip.is_loopback or ip.is_link_local or ip.is_unspecified or ip.is_multicast
            or ip.is_reserved or getattr(ip, "is_site_local", False)):
        return False
    if ip.is_global:
        return True
    return any(ip in net for net in _operator_private_nets())


def default_resolver(host: str, port: int) -> List[str]:
    return [i[4][0] for i in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)]


def pin(host: str, port: int, resolver, policy) -> str:
    """The one IP to connect to, or raise `_Code('blocked'|'unreachable')`."""
    try:
        raw = resolver(host, port)
    except (OSError, UnicodeError):
        raise _Code("unreachable")
    ips = []
    for a in raw:
        try:
            ips.append(ipaddress.ip_address(a.split("%")[0]))
        except ValueError:
            continue
    if not ips:
        raise _Code("unreachable")
    if not all(policy(ip) for ip in ips):          # one bad answer poisons the lot
        raise _Code("blocked")
    return str(ips[0])


_SAVE_POOL = None


def host_refused(host: str, port: int = 993, *, resolver=None, policy=None, wait: float = 3.0) -> bool:
    """True when `host` resolves to an address the policy forbids (loopback, link-local, metadata, private unless the
    operator listed it). Used when a mailbox is SAVED: an unresolvable host, or a resolver that takes longer than `wait`
    seconds (the caller may be an async handler), is not refused here: it fails on its own when the mailbox connects, and
    the connection checks again (a DNS answer can change in between)."""
    global _SAVE_POOL
    from concurrent.futures import ThreadPoolExecutor, TimeoutError as _Timeout
    if _SAVE_POOL is None:
        _SAVE_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="mail-host-check")

    def one() -> bool:
        try:
            pin(host, port, resolver or default_resolver, policy or default_policy)
        except _Code as e:
            return e.code == "blocked"
        return False
    try:
        return _SAVE_POOL.submit(one).result(timeout=wait)
    except _Timeout:
        return False


class _Code(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


# ── classification of server text (never returned) ──────────────────────────

_APP_PW = re.compile(r"application[- ]specific password|app password|InvalidSecondFactor", re.I)
_IMAP_OFF = re.compile(r"imap.{0,40}(disabled|not enabled)|(disabled|not enabled).{0,40}imap", re.I)


def classify_auth(text: Any) -> str:
    s = text.decode("utf-8", "replace") if isinstance(text, (bytes, bytearray)) else str(text)
    if _APP_PW.search(s):
        return "app_password_required"
    if _IMAP_OFF.search(s):
        return "imap_disabled"
    return "rejected"


def _net_code(e: BaseException) -> str:
    if isinstance(e, ssl.SSLError):                 # before OSError: it is one
        return "tls"
    if isinstance(e, (TimeoutError, socket.timeout)):
        return "timeout"
    return "unreachable"


class _Tracker:
    """Sockets of one test run: a watchdog closes them at the deadline, so a
    server that drips one byte at a time cannot keep a thread alive (the
    per-operation socket timeout alone does not bound that)."""

    def __init__(self):
        self.socks, self.fired, self._lock = [], False, threading.Lock()

    def add(self, s):
        """Track a socket (also each TLS-wrapped one: wrapping detaches the raw
        socket, so closing the raw one would not stop anything)."""
        with self._lock:
            self.socks.append(s)
            if self.fired:
                s.close()
                raise TimeoutError("deadline")
        return s

    def connect(self, ip, port, timeout):
        return self.add(socket.create_connection((ip, port), timeout))

    def kill(self):
        with self._lock:
            self.fired = True
            for s in self.socks:
                try:
                    s.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                try:
                    s.close()
                except OSError:
                    pass


# ── pinned clients ──────────────────────────────────────────────────────────

class _IMAP(imaplib.IMAP4):
    def __init__(self, host, ip, port, timeout, tr):
        self._ip, self._tr = ip, tr
        super().__init__(host, port, timeout)

    def _create_socket(self, timeout):
        return self._tr.connect(self._ip, self.port, timeout)


class _IMAPS(imaplib.IMAP4_SSL):
    def __init__(self, host, ip, port, ctx, timeout, tr):
        self._ip, self._tr = ip, tr
        super().__init__(host, port, ssl_context=ctx, timeout=timeout)

    def _create_socket(self, timeout):
        sock = self._tr.connect(self._ip, self.port, timeout)
        return self._tr.add(self.ssl_context.wrap_socket(sock, server_hostname=self.host))


class _SMTP(smtplib.SMTP):
    def __init__(self, host, ip, port, timeout, tr):
        self._ip, self._tr = ip, tr
        super().__init__(host, port, local_hostname="localhost", timeout=timeout)

    def _get_socket(self, host, port, timeout):
        return self._tr.connect(self._ip, port, timeout)


class _SMTPS(smtplib.SMTP_SSL):
    def __init__(self, host, ip, port, ctx, timeout, tr):
        self._ip, self._tr = ip, tr
        super().__init__(host, port, local_hostname="localhost", timeout=timeout, context=ctx)

    def _get_socket(self, host, port, timeout):
        sock = self._tr.connect(self._ip, port, timeout)
        return self._tr.add(self.context.wrap_socket(sock, server_hostname=self._host))


def _context(given: Optional[ssl.SSLContext]) -> ssl.SSLContext:
    if given is not None:
        return given
    ctx = ssl.create_default_context()
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    return ctx


# ── the two protocol checks ─────────────────────────────────────────────────

def check_imap(r: Dict[str, Any], cred: mail_auth.Credential, *, resolver, policy,
               ctx, timeout: float, tr) -> str:
    host, port = r["imap_host"], int(r["imap_port"])
    try:
        ip = pin(host, port, resolver, policy)
    except _Code as e:
        return e.code
    c = None
    try:
        try:
            if port in STARTTLS_PORTS or r.get("imap_security") == "starttls":
                c = _IMAP(host, ip, port, timeout, tr)
                if "STARTTLS" not in c.capabilities:
                    return "tls"
                c.starttls(ssl_context=ctx)
                tr.add(c.sock)
            else:
                c = _IMAPS(host, ip, port, ctx, timeout, tr)
        except (OSError, imaplib.IMAP4.error) as e:
            return _net_code(e) if isinstance(e, OSError) else "tls"
        try:
            c.login(cred.login, cred.secret)
        except imaplib.IMAP4.error as e:
            return classify_auth(e.args[0] if e.args else "")
        except UnicodeError:
            return "rejected"
        except OSError as e:
            return _net_code(e)
        caps = {x.upper() for x in (getattr(c, "capabilities", ()) or ())}
        if not caps & {"IMAP4REV1", "IMAP4REV2"}:
            return "unreachable"
        return "ok"
    finally:
        if c is not None:
            try:
                c.logout()
            except Exception:  # noqa: BLE001
                pass


def check_smtp(r: Dict[str, Any], cred: mail_auth.Credential, *, resolver, policy,
               ctx, timeout: float, tr) -> str:
    host, port = r["smtp_host"], int(r["smtp_port"])
    try:
        ip = pin(host, port, resolver, policy)
    except _Code as e:
        return e.code
    c = None
    try:
        try:
            if port in STARTTLS_PORTS or r.get("smtp_security") == "starttls":
                c = _SMTP(host, ip, port, timeout, tr)
                c.ehlo()
                if not c.has_extn("starttls"):
                    return "tls"
                c.starttls(context=ctx)
                tr.add(c.sock)
                c.ehlo()
            else:
                c = _SMTPS(host, ip, port, ctx, timeout, tr)
        except (OSError, smtplib.SMTPException) as e:
            return _net_code(e) if isinstance(e, OSError) else "unreachable"
        try:
            c.login(cred.login, cred.secret)
        except smtplib.SMTPAuthenticationError as e:
            return classify_auth(e.smtp_error or b"")
        except UnicodeError:
            return "rejected"
        except smtplib.SMTPNotSupportedError:
            return "rejected"
        except (OSError, smtplib.SMTPException) as e:
            return _net_code(e) if isinstance(e, OSError) else "unreachable"
        return "ok"
    finally:
        if c is not None:
            try:
                c.quit()
            except Exception:  # noqa: BLE001
                pass


def _validate(r: Dict[str, Any]) -> bool:
    return (int(r.get("imap_port") or 0) in IMAP_PORTS | _extra("MAIL_EXTRA_IMAP_PORTS")
            and int(r.get("smtp_port") or 0) in SMTP_PORTS | _extra("MAIL_EXTRA_SMTP_PORTS"))


def _extra(var: str) -> set:
    return {int(p) for p in (os.getenv(var) or "").replace(" ", "").split(",") if p.isdigit()}


def run(r: Dict[str, Any], *, resolver: Callable = default_resolver,
        policy: Callable = default_policy, ssl_context: Optional[ssl.SSLContext] = None,
        timeout: float = TIMEOUT_S, deadline: float = DEADLINE_S) -> Dict[str, Any]:
    """Blocking. `r` is a RESOLVED mailbox config (Email.resolve). Returns
    `{ok, reason, imap, smtp, hint}`; `hint` is the failure code to explain."""
    try:
        cred = mail_auth.resolve_credentials(r)
    except mail_auth.AuthUnavailable as e:
        return {"ok": False, "reason": "incomplete" if e.code == "incomplete" else "bad_config",
                "hint": e.code if e.code != "incomplete" else "incomplete"}
    if not r.get("imap_host") or not r.get("smtp_host"):
        return {"ok": False, "reason": "incomplete", "missing": "host", "hint": "incomplete"}
    if not _validate(r):
        return {"ok": False, "reason": "bad_config", "hint": "bad_config"}
    ctx = _context(ssl_context)
    tr = _Tracker()
    kw = dict(resolver=resolver, policy=policy, ctx=ctx, timeout=timeout, tr=tr)
    from concurrent.futures import ThreadPoolExecutor
    dog = threading.Timer(deadline, tr.kill)
    dog.daemon = True
    dog.start()
    try:
        with ThreadPoolExecutor(max_workers=2) as ex:
            fi = ex.submit(check_imap, r, cred, **kw)
            fs = ex.submit(check_smtp, r, cred, **kw)
            imap, smtp = fi.result(), fs.result()
    finally:
        dog.cancel()
    if tr.fired:                       # the watchdog cut the connection: say so
        imap = imap if imap == "ok" else "timeout"
        smtp = smtp if smtp == "ok" else "timeout"
    ok = imap == "ok" and smtp == "ok"
    bad = [x for x in (imap, smtp) if x != "ok"]
    # the most useful code first: a specific provider message beats a generic one
    order = ["app_password_required", "imap_disabled", "rejected", "blocked", "tls", "timeout",
             "unreachable"]
    hint = next((c for c in order if c in bad), bad[0] if bad else "")
    reason = "ok" if ok else ("rejected" if hint in ("app_password_required", "rejected", "imap_disabled")
                              else hint if hint in ("blocked", "tls", "timeout") else "unreachable")
    return {"ok": ok, "reason": reason, "imap": imap, "smtp": smtp, "hint": hint}


def explain(result: Dict[str, Any], provider_id: str, lang: str) -> str:
    return mail_providers.hint(provider_id, result.get("hint") or "", lang)
