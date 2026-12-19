# SPDX-License-Identifier: MPL-2.0
"""Saved logins (SPEC §157.3): a site's cookies per owner, encrypted at rest.

ERI never sees a password. To log in to a site the person opens the live
view, logs in THEMSELVES, and presses «Salva accesso»: the cookies of that
site (the registrable part of the host and its subdomains) are stored here.
A later session may load them, after a phone approval in brain-assist.

- key: `BROWSER_PROFILE_KEY_FILE` or `BROWSER_PROFILE_KEY` (32 random bytes,
  hex; e.g. `openssl rand -hex 32`). Without it saved logins are off (503).
- per owner: AES-256-GCM with a key derived by HKDF(master, owner); the
  associated data binds the file to owner and site, so a file copied to
  another owner's folder or renamed does not decrypt.
- file names are an HMAC of the site: the folder does not list the sites.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

# Proper labels only (V4-M4): no empty label (`a..b`), none starting or ending with `-`, so `..` and
# the like can never pass for a site.
_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
SITE_RX = re.compile(rf"^(?:{_LABEL}\.)*{_LABEL}$")

# Public suffixes (V4-M4): domains under which strangers register their own names. A cookie for
# `.github.io` would reach every tenant, so it is never a parent a login may borrow. NOT the full
# Public Suffix List (no dependency, no MPL data copy): the ICANN multi-label shapes by rule below
# plus the multi-tenant hosts people actually log in to. A host missing here only loses the
# protection, never gains reach.
PUBLIC_SUFFIXES = frozenset("""
github.io gitlab.io bitbucket.io githubusercontent.com github.dev githubpreview.dev gitpod.io
vercel.app vercel.dev now.sh netlify.app pages.dev workers.dev web.app firebaseapp.com
herokuapp.com herokudns.com appspot.com run.app azurewebsites.net azurestaticapps.net cloudfront.net
amazonaws.com elasticbeanstalk.com blogspot.com blogspot.it blogspot.fr onrender.com fly.dev
repl.co replit.app replit.dev glitch.me surge.sh ngrok.io ngrok-free.app ngrok.app trycloudflare.com
myshopify.com shopifypreview.com wixsite.com weebly.com squarespace.com webflow.io framer.app
readthedocs.io rtfd.io notion.site duckdns.org no-ip.org no-ip.biz dyndns.org dynu.net
tk ml ga cf gq
""".split())
_SLD = frozenset({"co", "com", "org", "net", "gov", "edu", "ac", "or", "ne", "go", "gob", "nom", "mil"})


def is_public_suffix(domain: str) -> bool:
    d = (domain or "").strip(".").lower()
    if not d or "." not in d:
        return True                        # a bare TLD
    if d in PUBLIC_SUFFIXES:
        return True
    a, _, b = d.partition(".")
    # co.uk, com.au, or.jp ...: a generic second level under a two-letter country code
    return "." not in b and len(b) == 2 and a in _SLD


def registrable_domain_ok(domain: str) -> bool:
    """True when `domain` is a name someone owns (not a public suffix)."""
    return not is_public_suffix(domain)
MAX_COOKIES = 300


class NotConfigured(RuntimeError):
    pass


def site_of(host: str) -> str:
    """The cookie site of a host: without a leading `www.` (good enough for
    the login of one site; a public-suffix list is not worth a dependency)."""
    h = (host or "").strip().lower().rstrip(".")
    if h.startswith("www."):
        h = h[4:]
    if not SITE_RX.match(h):
        raise ValueError("invalid site")
    return h


def cookie_matches(cookie_domain: str, site: str) -> bool:
    d = (cookie_domain or "").lstrip(".").lower()
    # the site itself, its subdomains, and a parent domain it logs in through
    # (`.example.com` for `shop.example.com`), never a bare suffix (`com`)
    if d == site or d.endswith("." + site):
        return True
    # a parent domain the site logs in through, but only one somebody owns: never `.github.io`,
    # `.co.uk` or `.vercel.app`, which would be shared with every sibling tenant (V4-M4)
    return site.endswith("." + d) and registrable_domain_ok(d)


_INDEX_LOCK = threading.RLock()       # the index is read-modify-written: one writer at a time


def _write_private(f: Path, data: bytes) -> None:
    """Atomic replace through a unique temp file created 0600 (never briefly world-readable)."""
    tmp = f.with_name(f.name + "." + secrets.token_hex(4) + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)
    tmp.replace(f)


class Store:
    def __init__(self, root: str, key: Optional[bytes]):
        self.root = Path(root)
        self.key = key

    @classmethod
    def from_env(cls) -> "Store":
        root = os.getenv("BROWSER_PROFILES_DIR", "/data/profiles")
        path = os.getenv("BROWSER_PROFILE_KEY_FILE", "")
        key = None
        raw = b""
        if path and os.path.isfile(path):
            raw = Path(path).read_bytes().strip()
        elif os.getenv("BROWSER_PROFILE_KEY"):
            raw = os.environ["BROWSER_PROFILE_KEY"].strip().encode()
        if raw:
            try:
                key = bytes.fromhex(raw.decode("ascii"))
            except (UnicodeDecodeError, ValueError):
                key = raw
            if len(key) < 32:
                key = None
        return cls(root, key)

    @property
    def enabled(self) -> bool:
        return self.key is not None

    def _owner_key(self, owner: str) -> bytes:
        if self.key is None:
            raise NotConfigured("saved logins are not configured (BROWSER_PROFILE_KEY_FILE)")
        return HKDF(algorithm=hashes.SHA256(), length=32, salt=b"eri-browser-profiles-v1",
                    info=owner.encode()).derive(self.key[:64])

    def _dir(self, owner: str) -> Path:
        return self.root / hashlib.sha256(b"owner:" + owner.encode()).hexdigest()[:24]

    def _file(self, owner: str, site: str) -> Path:
        name = hmac.new(self._owner_key(owner), b"site:" + site.encode(), hashlib.sha256).hexdigest()[:32]
        return self._dir(owner) / f"{name}.bin"

    def save(self, owner: str, site: str, cookies: List[Dict[str, Any]]) -> int:
        site = site_of(site)
        if is_public_suffix(site):
            return 0                       # a login is for a site, not for a whole suffix
        mine = [c for c in cookies if cookie_matches(str(c.get("domain") or ""), site)][:MAX_COOKIES]
        if not mine:
            return 0
        body = json.dumps({"site": site, "saved_at": int(time.time()), "cookies": mine}).encode()
        nonce = secrets.token_bytes(12)
        ct = AESGCM(self._owner_key(owner)).encrypt(nonce, body, f"{owner}|{site}".encode())
        d = self._dir(owner)
        d.mkdir(parents=True, exist_ok=True, mode=0o700)
        f = self._file(owner, site)
        _write_private(f, b"EB1" + nonce + ct)
        return len(mine)

    def _read(self, owner: str, f: Path, site: str) -> Optional[Dict[str, Any]]:
        raw = f.read_bytes()
        if raw[:3] != b"EB1":
            return None
        try:
            body = AESGCM(self._owner_key(owner)).decrypt(raw[3:15], raw[15:], f"{owner}|{site}".encode())
        except Exception:  # noqa: BLE001 - tampered, or another owner's file
            return None
        return json.loads(body)

    def load(self, owner: str, site: str) -> Optional[Dict[str, Any]]:
        site = site_of(site)
        f = self._file(owner, site)
        if not f.is_file():
            return None
        return self._read(owner, f, site)

    def delete(self, owner: str, site: str) -> bool:
        site = site_of(site)
        f = self._file(owner, site)
        if f.is_file():
            f.unlink()
            self._index(owner, remove=site)
            return True
        return False

    # The list of an owner's sites is itself one encrypted file (the file
    # names do not say which site they hold).
    def _index_file(self, owner: str) -> Path:
        return self._dir(owner) / "index.bin"

    def _index(self, owner: str, add: Optional[str] = None, remove: Optional[str] = None) -> List[Dict[str, Any]]:
        with _INDEX_LOCK:
            return self._index_locked(owner, add, remove)

    def _index_locked(self, owner: str, add: Optional[str], remove: Optional[str]) -> List[Dict[str, Any]]:
        key = self._owner_key(owner)
        f = self._index_file(owner)
        items: Dict[str, int] = {}
        if f.is_file():
            raw = f.read_bytes()
            try:
                items = json.loads(AESGCM(key).decrypt(raw[3:15], raw[15:], f"{owner}|index".encode()))
            except Exception:  # noqa: BLE001
                items = {}
        if add:
            items[add] = int(time.time())
        if remove:
            items.pop(remove, None)
        if add or remove:
            nonce = secrets.token_bytes(12)
            ct = AESGCM(key).encrypt(nonce, json.dumps(items).encode(), f"{owner}|index".encode())
            self._dir(owner).mkdir(parents=True, exist_ok=True, mode=0o700)
            _write_private(f, b"EB1" + nonce + ct)
        return [{"site": s, "saved_at": t} for s, t in sorted(items.items())
                if self._file(owner, s).is_file()]

    def remember(self, owner: str, site: str, cookies: List[Dict[str, Any]]) -> int:
        n = self.save(owner, site, cookies)
        if n:
            self._index(owner, add=site_of(site))
        return n

    def sites(self, owner: str) -> List[Dict[str, Any]]:
        if not self._dir(owner).is_dir():
            return []
        return self._index(owner)
