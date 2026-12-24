# SPDX-License-Identifier: MPL-2.0
"""Shared helpers of the module exporters (standard library only). Loaded by the exporter files next to it.

Rules every exporter keeps: a secret (token, headers) comes only from a file the config names, with mode 0600 or
stricter, and is never printed, never put in an error or a manifest; an error text is written here and never carries
data (the exporter's own `ExporterError` is marked public for scripts/eri-export.py); every network answer is size-capped.
"""
from __future__ import annotations

import fcntl
import hashlib
import ipaddress
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

FICLONE = 0x40049409          # linux ioctl: clone a file's blocks (a reflink); not a hardlink, not a shared inode
MAX_ANSWER = 8 * 1024 * 1024 * 1024
NAME_RE = re.compile(r"[^A-Za-z0-9._-]")


class ExporterError(Exception):
    """An error whose text is safe to show (no data in it): scripts/eri-export.py prints it in the manifest."""
    eri_export_public = True


def fail(msg: str) -> "ExporterError":
    return ExporterError(msg)


def safe_name(s: str, limit: int = 80) -> str:
    out = NAME_RE.sub("_", str(s))[:limit].strip(".")
    return out or "_"


def read_secret_file(path: str, what: str = "secret file") -> str:
    """Read a one-line secret. The file must not be readable by group or others."""
    if not path or not os.path.isfile(path):
        raise fail(f"{what} missing")
    if os.stat(path).st_mode & 0o077:
        raise fail(f"{what} must have mode 0600 or stricter")
    with open(path, encoding="utf-8") as f:
        v = f.read().strip()
    if not v:
        raise fail(f"{what} is empty")
    return v


def read_headers_file(path: str) -> dict:
    """A JSON object of HTTP headers (a service credential) from a 0600 file."""
    raw = read_secret_file(path, "headers file")
    try:
        d = json.loads(raw)
    except ValueError:
        raise fail("headers file is not JSON") from None
    if not isinstance(d, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in d.items()):
        raise fail("headers file must be an object of strings")
    return d


def check_url(url: str, allow_insecure_http: bool = False) -> str:
    """https, or http only to a loopback or private address (a token over a clear link leaves the machine otherwise)."""
    u = urllib.parse.urlsplit(url or "")
    if u.scheme not in ("http", "https") or not u.hostname:
        raise fail("url must be http(s)://host/...")
    if u.scheme == "http" and not allow_insecure_http:
        try:
            ip = ipaddress.ip_address(u.hostname)
            local = ip.is_loopback or ip.is_private
        except ValueError:
            local = u.hostname == "localhost" or ("." not in u.hostname)   # a Docker service name
        if not local:
            raise fail("plain http is allowed only to a loopback or private address")
    return url.rstrip("/")


def http(method: str, url: str, headers: dict, body: bytes | None = None, timeout: int = 600,
         max_bytes: int = MAX_ANSWER) -> tuple[int, bytes]:
    """One request. Returns (status, body). Never follows a redirect (a token must not travel to another host)."""
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    opener = urllib.request.build_opener(NoRedirect)
    try:
        with opener.open(req, timeout=timeout) as r:
            data = r.read(max_bytes + 1)
            status = r.status
    except urllib.error.HTTPError as e:
        data, status = b"", e.code
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise fail(f"service unreachable ({type(e).__name__})") from None
    if len(data) > max_bytes:
        raise fail("answer larger than the limit")
    return status, data


def http_json(method: str, url: str, headers: dict, payload=None, timeout: int = 120):
    h = {"Accept": "application/json", **headers}
    body = None
    if payload is not None:
        body = json.dumps(payload).encode()
        h["Content-Type"] = "application/json"
    status, data = http(method, url, h, body, timeout, max_bytes=256 * 1024 * 1024)
    if status in (404, 501):
        raise fail("the export route is not present on this server")
    if status in (401, 403):
        raise fail(f"the service refused the credential (HTTP {status})")
    if status >= 400:
        raise fail(f"the service answered HTTP {status}")
    try:
        return json.loads(data) if data else {}
    except ValueError:
        raise fail("the service answer is not JSON") from None


def download(url: str, headers: dict, path: str, timeout: int = 3600, max_bytes: int = MAX_ANSWER) -> int:
    """GET into a new 0600 file, streaming (a mailbox can be many GB). Returns the bytes written."""
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None
    req = urllib.request.Request(url, method="GET", headers=headers)
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    n = 0
    try:
        with urllib.request.build_opener(NoRedirect).open(req, timeout=timeout) as r:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as f:
                for block in iter(lambda: r.read(1 << 20), b""):
                    n += len(block)
                    if n > max_bytes:
                        raise fail("download larger than the limit")
                    f.write(block)
    except urllib.error.HTTPError as e:
        raise fail(f"the service answered HTTP {e.code}") from None
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise fail(f"service unreachable ({type(e).__name__})") from None
    return n


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def write_private(path: str, data: bytes) -> None:
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)


def clone_or_copy(src: str, dst: str) -> str:
    """Copy one file: a reflink when the filesystem has them, else a real copy. NEVER a hardlink: a hardlink would share
    the inode with the live tree, and a program writing in place (a shell redirect, rsync --inplace) would change the
    export behind the manifest. Returns "reflink" or "copy"."""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    with open(src, "rb") as s, open(dst, "xb") as d:
        try:
            fcntl.ioctl(d.fileno(), FICLONE, s.fileno())
            return "reflink"
        except OSError:
            shutil.copyfileobj(s, d, 1 << 20)
            return "copy"


# ------------------------------------------------------------------ encryption at rest (age, PUBLIC recipients only)
def check_recipients(path: str) -> str:
    """The recipients file must hold public keys only. A private identity in it is refused: the server must not be able to
    open what it encrypts."""
    if not path or not os.path.isfile(path):
        raise fail("recipients file missing")
    with open(path, encoding="utf-8") as f:
        text = f.read()
    if "AGE-SECRET-KEY" in text or "PRIVATE KEY" in text:
        raise fail("the recipients file holds a private key: refused")
    if not re.search(r"^\s*(age1|ssh-)", text, re.M):
        raise fail("the recipients file holds no recipient")
    return path


def encrypt_tree(root: str, recipients: str, age: str = "") -> int:
    """Replace every file under `root` by `<name>.age` (age, to the public recipients). Returns the number of files."""
    age = age or shutil.which("age") or ""
    if not age or not os.path.isfile(age):
        raise fail("age binary not found")
    check_recipients(recipients)
    n = 0
    for dirpath, _dirs, files in os.walk(root):
        for name in files:
            if name.endswith(".age"):
                continue
            src = os.path.join(dirpath, name)
            r = subprocess.run([age, "-R", recipients, "-o", src + ".age", src], stdin=subprocess.DEVNULL,
                               capture_output=True)
            if r.returncode != 0:
                raise fail("age failed to encrypt a file")
            os.chmod(src + ".age", 0o600)
            os.remove(src)
            n += 1
    return n


def finish(out: str, options: dict, info: dict) -> dict:
    """Optional encryption at rest (`age_recipients_file`). Encrypted content can no longer be counted by the host, so the
    source's own `records` figure is dropped from `info` (the exporter has already checked it)."""
    rec = options.get("age_recipients_file")
    if rec:
        encrypt_tree(out, rec, options.get("age", ""))
        info = {k: v for k, v in info.items() if k != "records"}
        info["encrypted"] = True
    return info


# ------------------------------------------------------------------ restore hooks
def hook_env() -> tuple[str, bool]:
    """(module folder of the verified generation, apply?) from the variables scripts/eri-export.py sets."""
    d = os.environ.get("ERI_EXPORT_MODULE_DIR", "")
    if not d or not os.path.isdir(d):
        print("restore hook: ERI_EXPORT_MODULE_DIR missing (run it through eri-export.py restore)", file=sys.stderr)
        raise SystemExit(2)
    return d, os.environ.get("ERI_EXPORT_APPLY", "0") == "1"
