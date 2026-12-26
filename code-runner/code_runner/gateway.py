# SPDX-License-Identifier: MPL-2.0
"""code-gateway: the egress gateway of the ERI Code sandboxes (design: docs/dev/eri-code-egress-gateway.md).

Stdlib only (it ships in its own small image, `code-gateway/Dockerfile`). A sandbox on the internal gateway
network has this service as its ONLY peer; it reaches the outside world only through here:

- an HTTP proxy that accepts `CONNECT host:port` and nothing else (no plain-HTTP forwarding, no TLS
  inspection): the host must be in the allowlist, the name is resolved HERE, every returned address must be a
  public one, and the tunnel is opened to the address that was checked (no second lookup: no rebinding gap);
- a per-session token (`Proxy-Authorization`, HMAC with CODE_GATEWAY_KEY, a key the egress proxy does not
  have) and a ledger of connections, denials and bytes per session, with alerts and a hard volume cap;
- `/health` (and `/stats`, which needs the key) for the operator.

What it does NOT do: look inside a tunnel beyond its first bytes. The TLS ClientHello is read once, right after the
CONNECT, and its SNI must equal the CONNECT host (a missing SNI, an Encrypted Client Hello or anything that is not a
TLS handshake closes the tunnel): without that, an allowlisted host on a shared CDN would open every other tenant of
that CDN. After the handshake a tunnel can still carry any bytes, so the allowlist holds only hosts that cannot be
written to anonymously, and the byte counters are the backstop.
The DNS side is `gateway_dns.py`, the vetted page fetch `gateway_fetch.py`.
"""
from __future__ import annotations

import asyncio
import base64
import collections
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import re
import socket
import time
from typing import Any, Awaitable, Callable, Deque, Dict, Iterable, List, Optional, Tuple

log = logging.getLogger("code-gateway")

TOKEN_PREFIX = "ecg1"
# Hosts that sessions need to work: git forge, package registries, language docs. EXACT names only: nothing that
# lets an anonymous party host or receive content (no pastes, no gists, no *.github.io, no bucket domains).
DEFAULT_ALLOW: Tuple[str, ...] = (
    "github.com", "codeload.github.com", "objects.githubusercontent.com", "raw.githubusercontent.com",
    "release-assets.githubusercontent.com",
    "pypi.org", "files.pythonhosted.org",
    "registry.npmjs.org",
    "crates.io", "index.crates.io", "static.crates.io", "static.rust-lang.org", "docs.rs", "doc.rust-lang.org",
    "proxy.golang.org", "sum.golang.org", "go.dev", "pkg.go.dev",
    "repo1.maven.org", "repo.maven.apache.org", "plugins.gradle.org", "services.gradle.org",
    "huggingface.co", "cdn-lfs.hf.co", "cdn-lfs-us-1.hf.co",
    "docs.python.org", "nodejs.org", "developer.mozilla.org",
)
# Operator entries (CODE_GATEWAY_ALLOW) under these suffixes are refused: anyone can publish or receive data there.
USER_CONTENT_SUFFIXES: Tuple[str, ...] = (
    "github.io", "githubusercontent.com", "gist.github.com", "pastebin.com", "paste.ee", "hastebin.com",
    "amazonaws.com", "blob.core.windows.net", "storage.googleapis.com", "r2.dev", "workers.dev", "pages.dev",
    "netlify.app", "vercel.app", "herokuapp.com", "ngrok.io", "ngrok-free.app", "trycloudflare.com",
    "webhook.site", "requestbin.com", "discord.com", "discordapp.com", "telegram.org", "t.me",
    "dropbox.com", "drive.google.com", "docs.google.com", "mega.nz", "transfer.sh", "file.io",
)

_LABEL = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")
_BLOCKED_NETS = tuple(ipaddress.ip_network(n) for n in (
    "0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16", "172.16.0.0/12",
    "192.0.0.0/24", "192.0.2.0/24", "192.168.0.0/16", "198.18.0.0/15", "198.51.100.0/24", "203.0.113.0/24",
    "224.0.0.0/4", "240.0.0.0/4",
    "::/96", "::ffff:0:0/96", "64:ff9b::/96", "64:ff9b:1::/48", "100::/64", "2001::/32", "2001:db8::/32",
    "2002::/16", "fc00::/7", "fe80::/10", "fec0::/10", "ff00::/8"))


class Denied(Exception):
    """A destination or request the gateway refuses (the message is safe to show and to log)."""

    def __init__(self, code: str, message: str = ""):
        super().__init__(message or code)
        self.code = code


# ── pure checks ──────────────────────────────────────────────────────────────

def blocked_reason(addr: str) -> str:
    """'' when `addr` is a public unicast address the gateway may connect to; else why not."""
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError:
        return "not an address"
    if any(ip in n for n in _BLOCKED_NETS):
        return "private, loopback, link-local, shared, translated or reserved address"
    if not ip.is_global or ip.is_multicast or ip.is_unspecified:
        return "not a public address"
    return ""


def normalize_host(raw: str) -> str:
    """The lower-case DNS name, or raises Denied. IP literals in any spelling (dotted, decimal, hex, octal,
    bracketed v6, IPv4-mapped) are refused: only names that the allowlist knows can be tunnelled to."""
    h = (raw or "").strip().lower().rstrip(".")
    if not h or len(h) > 253:
        raise Denied("host", "bad host name")
    if h.startswith("[") or ":" in h:
        raise Denied("ip_literal", "IP addresses are not accepted: use the host name")
    labels = h.split(".")
    last = labels[-1]
    if last.isdigit() or last.startswith("0x"):                  # 2130706433, 0x7f000001, 1.2.3.4, 0177.0.0.1
        raise Denied("ip_literal", "IP addresses are not accepted: use the host name")
    if len(labels) < 2 or not all(_LABEL.match(x) for x in labels):
        raise Denied("host", "bad host name")
    return h


def _under(host: str, suffix: str) -> bool:
    return host == suffix or host.endswith("." + suffix)


class Allowlist:
    """Exact host names, plus `*.example.org` entries (subdomains only, never the apex). Operator entries under
    a user-content suffix, a one-label wildcard or an IP are dropped and reported in `rejected`."""

    def __init__(self, defaults: Iterable[str] = DEFAULT_ALLOW, extra: Iterable[str] = ()):
        self.exact: set = set()
        self.wild: set = set()
        self.rejected: List[str] = []
        for h in defaults:
            self.exact.add(h.lower())
        for raw in extra:
            e = (raw or "").strip().lower().rstrip(".")
            if not e:
                continue
            base = e[2:] if e.startswith("*.") else e
            try:
                base = normalize_host(base)
            except Denied:
                self.rejected.append(e)
                continue
            if any(_under(base, s) for s in USER_CONTENT_SUFFIXES):
                self.rejected.append(e)
            elif e.startswith("*."):
                if base.count(".") < 1:
                    self.rejected.append(e)
                else:
                    self.wild.add(base)
            else:
                self.exact.add(base)

    def allows(self, host: str) -> bool:
        if host in self.exact:
            return True
        return any(host.endswith("." + w) for w in self.wild)


def parse_ports(raw: str) -> frozenset:
    out = set()
    for x in (raw or "443").split(","):
        x = x.strip()
        if x.isdigit() and 0 < int(x) < 65536:
            out.add(int(x))
    return frozenset(out or {443})


# ── session token (its own key and prefix: an egress token is useless here and the other way round) ──────────

def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def mint_token(key: str, sid: str, ttl_s: float, now: Optional[float] = None, bind: bool = False) -> str:
    """`bind`: the token works from one network peer only, the first one that uses it (the sandbox's address).
    Every token carries its own random `n`, so a new run of the same session (a new container, another address)
    is bound on its own."""
    if len(key) < 32:
        raise ValueError("gateway key must be at least 32 characters")
    claims: Dict[str, Any] = {"sid": str(sid), "gw": 1, "exp": int((now or time.time()) + ttl_s),
                              "n": _b64(os.urandom(9))}
    if bind:
        claims["bind"] = 1
    body = _b64(json.dumps(claims, separators=(",", ":"), sort_keys=True).encode())
    sig = hmac.new(key.encode(), f"{TOKEN_PREFIX}.{body}".encode(), hashlib.sha256).digest()
    return f"{TOKEN_PREFIX}.{body}.{_b64(sig)}"


def verify_token(key: str, token: str, now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    if not key or len(key) < 32 or not token:
        return None
    try:
        prefix, body, sig = token.split(".")
        if prefix != TOKEN_PREFIX:
            return None
        want = hmac.new(key.encode(), f"{TOKEN_PREFIX}.{body}".encode(), hashlib.sha256).digest()
        if not hmac.compare_digest(want, _unb64(sig)):
            return None
        claims = json.loads(_unb64(body))
    except (ValueError, TypeError):
        return None
    if not isinstance(claims, dict) or claims.get("gw") != 1 or int(claims.get("exp", 0)) < int(now or time.time()):
        return None
    return claims


def token_from_proxy_auth(header: str) -> str:
    """`Proxy-Authorization: Basic base64(user:token)` -> token ('' when absent or malformed)."""
    parts = (header or "").split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "basic":
        return ""
    try:
        return base64.b64decode(parts[1].strip(), validate=True).decode().partition(":")[2]
    except (ValueError, UnicodeDecodeError):
        return ""


def proxy_url(host: str, port: int, token: str) -> str:
    """The `HTTPS_PROXY` value for a sandbox: the token is the password (user name is a fixed label)."""
    return f"http://eri:{token}@{host}:{port}"


# ── destination vetting (also used by the DNS forwarder and the fetch helper) ───────────────────────────────

Resolver = Callable[[str], Awaitable[List[str]]]


async def system_resolver(host: str) -> List[str]:
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    seen: List[str] = []
    for fam, _t, _p, _c, sa in infos:
        a = sa[0]
        if a not in seen:
            seen.append(a)
    return seen


async def vet_destination(host_raw: str, port: int, allow: Allowlist, ports: frozenset,
                          resolver: Resolver) -> Tuple[str, List[str]]:
    """(host, addresses to connect to). Raises Denied. EVERY resolved address must be public: a name with one
    public and one private address is refused, not filtered."""
    host = normalize_host(host_raw)
    if port not in ports:
        raise Denied("port", f"port {port} is not allowed")
    if not allow.allows(host):
        raise Denied("host_not_allowed", f"{host} is not in the allowlist")
    try:
        addrs = await asyncio.wait_for(resolver(host), 8.0)
    except (OSError, asyncio.TimeoutError):
        raise Denied("resolve", "name does not resolve") from None
    if not addrs:
        raise Denied("resolve", "name does not resolve")
    for a in addrs:
        why = blocked_reason(a)
        if why:
            raise Denied("address_blocked", f"{host} resolves to a {why}")
    # IPv4 first: the sandbox network has no v6 route anyway
    addrs = sorted(addrs, key=lambda a: ":" in a)
    return host, addrs


# ── TLS ClientHello: the SNI must name the host that was allowed ─────────────────────────────────────────────

MAX_HELLO = 20000                      # a ClientHello is one handshake message (< 2^24) but real ones are a few KB
_EXT_SNI = 0
_EXT_ECH = (0xFE0D, 0xFFCE)            # encrypted_client_hello (RFC 9849 draft codepoints in use)


def _u(b: bytes, i: int, n: int) -> int:
    if i + n > len(b):
        raise Denied("not_tls", "truncated ClientHello")
    return int.from_bytes(b[i:i + n], "big")


def parse_client_hello(msg: bytes) -> Tuple[str, bool]:
    """(sni, has_ech) from the handshake message bytes (type 1 + length + body). Raises Denied("not_tls")."""
    if len(msg) < 4 or msg[0] != 1 or _u(msg, 1, 3) != len(msg) - 4:
        raise Denied("not_tls", "not a ClientHello")
    i = 4 + 2 + 32                                              # legacy_version, random
    i += 1 + _u(msg, i, 1)                                      # session id
    i += 2 + _u(msg, i, 2)                                      # cipher suites
    i += 1 + _u(msg, i, 1)                                      # compression methods
    if i == len(msg):                                           # TLS without extensions: no SNI at all
        return "", False
    end = i + 2 + _u(msg, i, 2)
    i += 2
    if end != len(msg):
        raise Denied("not_tls", "bad extensions length")
    names: List[str] = []
    ech = False
    seen_sni = False
    while i < end:
        etype, elen = _u(msg, i, 2), _u(msg, i + 2, 2)
        body = msg[i + 4:i + 4 + elen]
        if len(body) != elen:
            raise Denied("not_tls", "truncated extension")
        i += 4 + elen
        if etype in _EXT_ECH:
            ech = True
        elif etype == _EXT_SNI:
            if seen_sni:
                raise Denied("sni_mismatch", "more than one server_name extension")
            seen_sni = True
            if elen < 2 or _u(body, 0, 2) != elen - 2:
                raise Denied("not_tls", "bad server_name list")
            j = 2
            while j < elen:
                ntype, nlen = _u(body, j, 1), _u(body, j + 1, 2)
                raw = body[j + 3:j + 3 + nlen]
                if len(raw) != nlen:
                    raise Denied("not_tls", "bad server_name entry")
                j += 3 + nlen
                if ntype == 0:
                    try:
                        names.append(raw.decode("ascii").lower())
                    except UnicodeDecodeError:
                        raise Denied("sni_mismatch", "server_name is not ASCII") from None
                else:
                    raise Denied("sni_mismatch", "unknown server_name type")
    if len(names) > 1:
        raise Denied("sni_mismatch", "more than one server name")
    return (names[0] if names else ""), ech


def check_sni(sni: str, ech: bool, host: str) -> None:
    if ech:
        raise Denied("ech", "Encrypted Client Hello is not accepted")
    if not sni:
        raise Denied("sni_missing", "the ClientHello has no server name")
    if sni != host:
        raise Denied("sni_mismatch", "the server name differs from the CONNECT host")


async def read_client_hello(r: asyncio.StreamReader, timeout: float = 10.0) -> Tuple[bytes, bytes]:
    """(raw bytes read, handshake message). Reads exactly the TLS record(s) that carry the ClientHello, no more,
    so the bytes can be replayed upstream unchanged. Raises Denied("not_tls") on anything else."""
    raw = b""
    msg = b""

    async def rd(n: int) -> bytes:
        try:
            return await asyncio.wait_for(r.readexactly(n), timeout)
        except (asyncio.IncompleteReadError, asyncio.TimeoutError, ConnectionError, OSError):
            raise Denied("not_tls", "no ClientHello") from None

    while True:
        hdr = await rd(5)
        if hdr[0] != 0x16 or hdr[1] != 3:
            raise Denied("not_tls", "not a TLS handshake")
        n = int.from_bytes(hdr[3:5], "big")
        if n == 0 or n > 16384 + 256 or len(raw) + 5 + n > MAX_HELLO:
            raise Denied("not_tls", "bad TLS record length")
        body = await rd(n)
        raw += hdr + body
        msg += body
        if len(msg) >= 4:
            need = 4 + int.from_bytes(msg[1:4], "big")
            if need > MAX_HELLO:
                raise Denied("not_tls", "ClientHello too large")
            if len(msg) >= need:
                return raw, msg[:need]


# ── ledger: per-session counters, alerts, the volume cap ─────────────────────────────────────────────────

class Ledger:
    def __init__(self, alert_up: int, max_up: int, deny_burst: int = 20, deny_window_s: float = 60.0,
                 clock: Callable[[], float] = time.monotonic, sink: Optional[Callable[[Dict[str, Any]], None]] = None):
        self.alert_up, self.max_up = alert_up, max_up
        self.deny_burst, self.deny_window_s = deny_burst, deny_window_s
        self.clock = clock
        self.sink = sink or (lambda ev: log.info(json.dumps(ev, sort_keys=True)))
        self.sessions: Dict[str, Dict[str, Any]] = {}
        self.alerts: Deque[Dict[str, Any]] = collections.deque(maxlen=100)

    def _s(self, sid: str) -> Dict[str, Any]:
        s = self.sessions.get(sid)
        if s is None:
            if len(self.sessions) > 2000:                     # bounded: drop the oldest
                self.sessions.pop(next(iter(self.sessions)))
            s = self.sessions[sid] = {"up": 0, "down": 0, "connects": 0, "denies": 0, "open": 0,
                                      "deny_times": collections.deque(maxlen=200), "alerted": set()}
        return s

    def event(self, **kw: Any) -> None:
        self.sink({"ts": int(time.time()), "component": "code-gateway", **kw})

    def _alert(self, sid: str, kind: str, **kw: Any) -> None:
        s = self._s(sid)
        if kind in s["alerted"]:
            return
        s["alerted"].add(kind)
        a = {"ts": int(time.time()), "sid": sid, "kind": kind, **kw}
        self.alerts.append(a)
        self.event(event="alert", sid=sid, kind=kind, **kw)

    def allow(self, sid: str, host: str, port: int) -> None:
        s = self._s(sid)
        s["connects"] += 1
        self.event(event="connect", sid=sid, host=host, port=port)

    def deny(self, sid: str, code: str, host: str = "") -> None:
        s = self._s(sid)
        s["denies"] += 1
        now = self.clock()
        s["deny_times"].append(now)
        self.event(event="deny", sid=sid, code=code, host=host[:100])
        recent = sum(1 for t in s["deny_times"] if now - t <= self.deny_window_s)
        if recent >= self.deny_burst:
            self._alert(sid, "deny_burst", denies=recent, window_s=self.deny_window_s)

    def add(self, sid: str, up: int = 0, down: int = 0) -> None:
        s = self._s(sid)
        s["up"] += up
        s["down"] += down
        if s["up"] >= self.alert_up:
            self._alert(sid, "volume_up", bytes_up=s["up"], threshold=self.alert_up)
        if s["up"] >= self.max_up:
            self._alert(sid, "volume_cap", bytes_up=s["up"], cap=self.max_up)

    def capped(self, sid: str) -> bool:
        return self._s(sid)["up"] >= self.max_up

    def snapshot(self) -> Dict[str, Any]:
        return {"sessions": {k: {x: v[x] for x in ("up", "down", "connects", "denies", "open")}
                             for k, v in self.sessions.items()},
                "alerts": list(self.alerts)}


# ── server ───────────────────────────────────────────────────────────────────────────────────────────────

MAX_HEAD = 8192


def gcfg(env: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    e = env if env is not None else os.environ
    key = e.get("CODE_GATEWAY_KEY", "")
    kf = e.get("CODE_GATEWAY_KEY_FILE", "")
    if not key and kf:
        try:
            with open(kf, encoding="utf-8") as f:
                key = f.read().strip()
        except OSError:
            key = ""

    def num(name: str, default: float) -> float:
        try:
            return float(e.get(name, default))
        except ValueError:
            return default

    extra = [x for x in e.get("CODE_GATEWAY_ALLOW", "").split(",") if x.strip()]
    return {"key": key, "bind": e.get("CODE_GATEWAY_BIND", "0.0.0.0"), "port": int(num("CODE_GATEWAY_PORT", 3128)),
            "ports": parse_ports(e.get("CODE_GATEWAY_PORTS", "443")),
            "allow": Allowlist(DEFAULT_ALLOW if e.get("CODE_GATEWAY_NO_DEFAULTS", "") not in ("1", "true") else (),
                               extra),
            "alert_up": int(num("CODE_GATEWAY_ALERT_UP_MB", 50) * 1024 * 1024),
            "max_up": int(num("CODE_GATEWAY_MAX_UP_MB", 200) * 1024 * 1024),
            "deny_burst": int(num("CODE_GATEWAY_DENY_BURST", 20)),
            "max_per_session": int(num("CODE_GATEWAY_MAX_CONNS", 64)),
            "max_total": int(num("CODE_GATEWAY_MAX_TOTAL_CONNS", 512)),
            "max_per_peer": int(num("CODE_GATEWAY_MAX_PEER_CONNS", 96)),
            "require_sni": e.get("CODE_GATEWAY_REQUIRE_SNI", "1") not in ("0", "false"),
            "idle_s": num("CODE_GATEWAY_IDLE_S", 120), "max_tunnel_s": num("CODE_GATEWAY_MAX_TUNNEL_S", 3600)}


class Gateway:
    def __init__(self, conf: Dict[str, Any], resolver: Resolver = system_resolver,
                 ledger: Optional[Ledger] = None, opener: Optional[Callable[..., Awaitable[Any]]] = None):
        self.c = conf
        self.resolver = resolver
        self.opener = opener or asyncio.open_connection          # tests inject a fake upstream
        self.ledger = ledger or Ledger(conf["alert_up"], conf["max_up"], conf["deny_burst"])
        self.conns = 0                                    # every open client connection, before and after auth
        self.peers: Dict[str, int] = {}                   # open client connections per source address
        self.bound: Dict[str, str] = {}                   # token id (sid.n) -> the peer it is bound to
        self.refused = 0

    # -- HTTP front -----------------------------------------------------------------------------------
    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        peer = self._peer(writer)
        # connection caps BEFORE anything is read: a peer that opens connections and sends nothing costs one
        # slot each until the 10 s head timeout, and cannot take the slots of the others
        if self.conns >= self.c.get("max_total", 512) or self.peers.get(peer, 0) >= self.c.get("max_per_peer", 96):
            self.refused += 1
            if self.refused in (1, 100) or self.refused % 1000 == 0:
                self.ledger.event(event="conn_refused", peer=peer, total=self.conns, count=self.refused)
            try:
                writer.close()
            except Exception:                                       # noqa: BLE001
                pass
            return
        self.conns += 1
        self.peers[peer] = self.peers.get(peer, 0) + 1
        try:
            await self._handle(reader, writer, peer)
        finally:
            self.conns -= 1
            left = self.peers.get(peer, 1) - 1
            if left > 0:
                self.peers[peer] = left
            else:
                self.peers.pop(peer, None)

    @staticmethod
    def _peer(writer: asyncio.StreamWriter) -> str:
        pn = writer.get_extra_info("peername")
        return str(pn[0]) if pn else ""

    def _bind_ok(self, claims: Dict[str, Any], peer: str) -> bool:
        """A `bind` token is tied to the first peer that presents it; any other peer is refused afterwards."""
        if not claims.get("bind"):
            return True
        key = f"{claims.get('sid')}.{claims.get('n', '')}"
        if len(self.bound) > 4000 and key not in self.bound:         # bounded: drop the oldest
            self.bound.pop(next(iter(self.bound)))
        return self.bound.setdefault(key, peer) == peer

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, peer: str) -> None:
        try:
            try:
                head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 10.0)
            except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, asyncio.TimeoutError):
                return
            if len(head) > MAX_HEAD:
                return await self._reply(writer, 431, "head too large")
            lines = head.decode("latin-1").split("\r\n")
            parts = lines[0].split(" ")
            if len(parts) != 3 or not parts[2].startswith("HTTP/1."):
                return await self._reply(writer, 400, "bad request")
            method, target = parts[0].upper(), parts[1]
            hdrs: Dict[str, str] = {}
            for ln in lines[1:]:
                k, sep, v = ln.partition(":")
                if sep:
                    hdrs[k.strip().lower()] = v.strip()
            if method == "GET" and target.startswith("/"):
                return await self._operator(writer, target, hdrs)
            if method != "CONNECT":
                return await self._reply(writer, 405, "only CONNECT is supported (use https)")
            await self._connect(reader, writer, target, hdrs, peer)
        except Exception:                                           # noqa: BLE001 - a bad client never kills the server
            log.exception("gateway handler failed")
        finally:
            try:
                writer.close()
            except Exception:                                       # noqa: BLE001
                pass

    async def _reply(self, w: asyncio.StreamWriter, code: int, reason: str, extra: str = "") -> None:
        body = json.dumps({"error": reason}).encode()
        w.write(f"HTTP/1.1 {code} {reason[:60]}\r\nContent-Type: application/json\r\nContent-Length: {len(body)}\r\n"
                f"Connection: close\r\n{extra}\r\n".encode() + body)
        try:
            await w.drain()
        except ConnectionError:
            pass

    async def _operator(self, w: asyncio.StreamWriter, target: str, hdrs: Dict[str, str]) -> None:
        if target == "/health":
            ok = len(self.c["key"]) >= 32
            return await self._reply(w, 200 if ok else 503, "ok" if ok else "not configured")
        if target == "/stats":
            tok = hdrs.get("authorization", "")[7:] if hdrs.get("authorization", "").lower().startswith("bearer ") else ""
            if not (self.c["key"] and hmac.compare_digest(tok.encode(), self.c["key"].encode())):
                return await self._reply(w, 401, "unauthorized")
            body = json.dumps(self.ledger.snapshot()).encode()
            w.write(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: %d\r\nConnection: close\r\n\r\n"
                    % len(body) + body)
            await w.drain()
            return
        await self._reply(w, 404, "not found")

    # -- CONNECT --------------------------------------------------------------------------------------
    async def _connect(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, target: str,
                       hdrs: Dict[str, str], peer: str = "") -> None:
        claims = verify_token(self.c["key"], token_from_proxy_auth(hdrs.get("proxy-authorization", "")))
        if claims is None:
            self.ledger.event(event="deny", sid="", code="auth")
            return await self._reply(writer, 407, "proxy authentication required",
                                     'Proxy-Authenticate: Basic realm="code-gateway"\r\n')
        sid = str(claims["sid"])
        if not self._bind_ok(claims, peer):
            self.ledger.deny(sid, "peer_mismatch")
            return await self._reply(writer, 403, "this token belongs to another peer", "X-Gateway-Deny: peer_mismatch\r\n")
        host_raw, _, port_s = target.rpartition(":")
        try:
            port = int(port_s)
        except ValueError:
            self.ledger.deny(sid, "bad_target")
            return await self._reply(writer, 400, "bad target")
        try:
            if self.ledger.capped(sid):
                raise Denied("volume_cap", "this session reached its upload cap")
            if self.ledger._s(sid)["open"] >= self.c["max_per_session"]:
                raise Denied("too_many", "too many open tunnels")
            host, addrs = await vet_destination(host_raw, port, self.c["allow"], self.c["ports"], self.resolver)
        except Denied as d:
            self.ledger.deny(sid, d.code, host_raw)
            return await self._reply(writer, 403, str(d), f"X-Gateway-Deny: {d.code}\r\n")
        up = None
        for a in addrs:                               # the address that was checked, never a second lookup
            try:
                up = await asyncio.wait_for(self.opener(a, port), 10.0)
                break
            except (OSError, asyncio.TimeoutError):
                continue
        if up is None:
            self.ledger.deny(sid, "unreachable", host)
            return await self._reply(writer, 502, "upstream unreachable")
        ur, uw = up
        led = self.ledger._s(sid)
        led["open"] += 1
        writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
        try:
            await writer.drain()
            if self.c.get("require_sni", True):
                try:
                    raw, msg = await read_client_hello(reader)
                    sni, ech = parse_client_hello(msg)
                    check_sni(sni, ech, host)
                except Denied as d:                           # the 200 is out already: the only answer left is to close
                    self.ledger.deny(sid, d.code, host)
                    return
                self.ledger.add(sid, up=len(raw))
                uw.write(raw)
                await uw.drain()
            self.ledger.allow(sid, host, port)
            await asyncio.wait_for(asyncio.gather(
                self._pump(reader, uw, sid, True), self._pump(ur, writer, sid, False)), self.c["max_tunnel_s"])
        except (asyncio.TimeoutError, ConnectionError, OSError):
            pass
        finally:
            led["open"] -= 1
            try:
                uw.close()
            except Exception:                                       # noqa: BLE001
                pass

    async def _pump(self, r: asyncio.StreamReader, w: asyncio.StreamWriter, sid: str, upstream: bool) -> None:
        try:
            while True:
                data = await asyncio.wait_for(r.read(65536), self.c["idle_s"])
                if not data:
                    break
                self.ledger.add(sid, up=len(data) if upstream else 0, down=0 if upstream else len(data))
                if upstream and self.ledger.capped(sid):
                    break
                w.write(data)
                await w.drain()
        except (asyncio.TimeoutError, ConnectionError, OSError):
            pass
        finally:
            try:
                w.close()
            except Exception:                                       # noqa: BLE001
                pass


async def serve(conf: Optional[Dict[str, Any]] = None) -> None:
    from . import gateway_dns
    conf = conf or gcfg()
    gw = Gateway(conf)
    for r in conf["allow"].rejected:
        gw.ledger.event(event="allowlist_rejected", entry=r)
    server = await asyncio.start_server(gw.handle, conf["bind"], conf["port"], limit=MAX_HEAD)
    gw.ledger.event(event="start", port=conf["port"], hosts=len(conf["allow"].exact) + len(conf["allow"].wild),
                    configured=len(conf["key"]) >= 32)
    dns = await gateway_dns.start(conf, gw.resolver, gw.ledger)
    async with server:
        await server.serve_forever()
    del dns


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    asyncio.run(serve())


if __name__ == "__main__":
    main()
