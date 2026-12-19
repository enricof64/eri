# SPDX-License-Identifier: MPL-2.0
"""Stored copies of a chat's attachments, so the person can OPEN what they sent (SPEC attachment viewer).

Until this module the bytes of an attachment lived only in memory for
`ATTACH_TTL_S` (see `attachments.py`): the history kept name, type and size.
To open a file or photo later the server must keep it. This is a deliberate
change of the old «never on disk», with these limits:

- one plain file per attachment under `ATTACH_FILES_DIR` (default
  `attachment-files/` next to the history database), named by the history row
  id (`32 hex`), sharded by its first two characters, mode 0600, never a link;
- `ATTACH_STORE=0` turns it off (history rows then say `available: false`);
- files larger than `ATTACH_STORE_MAX_BYTES` (25 MB) are not kept;
- the type kept is the one SNIFFED from the bytes, never the client's label;
- images get `width`/`height` and a lazily generated WebP thumbnail
  (`<id>.thumb.webp`, longest side `ATTACH_THUMB_PX`, 480), EXIF orientation
  applied; HEIC only when the optional `pillow_heif` is installed;
- the files go with their conversation: deleted at purge, and an orphan sweep
  (`sweep`, run by the daily trash purge) removes any file with no history row
  after a grace period of 24 h (the file is written at upload but its row only when the
  turn is recorded, and suspended or background turns can take hours; a turn that failed after the upload);
- never logged: only ids and sizes.
"""
from __future__ import annotations

import hashlib
import hmac
import io
import logging
import os
import re
import secrets
import stat
import threading
import time
from typing import Any, Dict, Iterable, Optional, Tuple

log = logging.getLogger("brain-assist.attachment_files")

try:  # optional, like pypdf: without it HEIC is download/share-sheet only
    from PIL import Image, ImageOps
except Exception:  # noqa: BLE001
    Image = ImageOps = None  # type: ignore
try:
    import pillow_heif  # type: ignore
    pillow_heif.register_heif_opener()
    HEIC_OK = True
except Exception:  # noqa: BLE001
    HEIC_OK = False

MAX_THUMB_PIXELS = 40_000_000
ID_RE = re.compile(r"[0-9a-f]{32}")
KINDS = ("image", "pdf", "text", "audio", "video", "other")
#: shown in place by every client (never SVG/HTML: they can run script)
RASTER = ("image/png", "image/jpeg", "image/gif", "image/webp")
AUDIO = ("audio/mpeg", "audio/ogg", "audio/mp4", "audio/wav", "audio/flac", "audio/webm")
VIDEO = ("video/mp4", "video/webm", "video/quicktime")
#: text that is ACTIVE when rendered: only ever shown as source or downloaded
ACTIVE_TEXT = ("text/html", "application/xml", "application/xhtml+xml", "image/svg+xml", "text/xml")
_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)


def _env_int(name: str, default: int) -> int:
    try:
        return int(float(os.getenv(name, default)))
    except ValueError:
        return default


def enabled() -> bool:
    return os.getenv("ATTACH_STORE", "1").strip().lower() not in ("0", "false", "no", "off")


def max_bytes() -> int:
    return _env_int("ATTACH_STORE_MAX_BYTES", 25 * 1024 * 1024)


def thumb_px() -> int:
    return max(64, min(2048, _env_int("ATTACH_THUMB_PX", 480)))


def files_dir() -> str:
    explicit = os.getenv("ATTACH_FILES_DIR", "").strip()
    if explicit:
        return explicit
    hist = os.getenv("CHAT_HISTORY_STORE", "/data/history.sqlite")
    if hist.startswith("sqlite:///"):
        hist = hist[len("sqlite:///"):]
    return os.path.join(os.path.dirname(hist) or ".", "attachment-files")


def new_id() -> str:
    return secrets.token_hex(16)


def _path(aid: str, thumb: bool = False, suffix: str = "") -> str:
    if not ID_RE.fullmatch(aid or ""):
        raise ValueError("bad attachment id")
    return os.path.join(files_dir(), aid[:2], aid + (".thumb.webp" if thumb else suffix))


# ── type ────────────────────────────────────────────────────────────────────

def sniff(raw: bytes, name: str, declared: str = "") -> str:
    """MIME from the bytes (the client's label is never trusted)."""
    from . import attachments
    if raw[:4] == b"RIFF" and raw[8:12] == b"WAVE":
        return "audio/wav"
    if raw[:4] == b"fLaC":
        return "audio/flac"
    if raw[:4] == b"\x1a\x45\xdf\xa3":
        return "video/webm" if not name.lower().endswith((".weba", ".mka")) else "audio/webm"
    if raw[:12].startswith(b"\x00\x00\x00") and raw[4:12] == b"ftypqt  ":
        return "video/quicktime"
    mime = attachments.sniff(raw[:65536], declared, name)
    if mime == "text/plain" and name.lower().endswith((".svg",)):
        return "image/svg+xml"
    if mime == "application/xml" and name.lower().endswith(".svg"):
        return "image/svg+xml"
    return mime


def kind_of_mime(mime: str) -> str:
    m = (mime or "").lower()
    if m in RASTER or m == "image/heic" or m == "image/svg+xml":
        return "image"
    if m == "application/pdf":
        return "pdf"
    if m in AUDIO:
        return "audio"
    if m in VIDEO:
        return "video"
    if m.startswith("text/") or m in ("application/json", "application/xml", "application/yaml",
                                      "application/xhtml+xml"):
        return "text"
    return "other"


def policy(mime: str) -> Dict[str, Any]:
    """How a sniffed type is SERVED. `inline` False = download only;
    `as_text` True = shown (when asked) as `text/plain` source."""
    m = (mime or "").lower()
    if m in RASTER:
        return {"serve": m, "inline": True, "as_text": False, "sandbox": True}
    if m == "application/pdf":
        return {"serve": m, "inline": True, "as_text": False, "sandbox": False}
    if m in AUDIO or m in VIDEO:
        return {"serve": m, "inline": True, "as_text": False, "sandbox": True}
    if kind_of_mime(m) == "text" or m == "image/svg+xml":
        # active text (HTML, SVG, XML) is never served as itself: the source, or a download
        return {"serve": "text/plain; charset=utf-8", "inline": False, "as_text": True, "sandbox": True}
    return {"serve": "application/octet-stream", "inline": False, "as_text": False, "sandbox": True}


# ── dimensions and thumbnails ───────────────────────────────────────────────

def _open(raw_or_path: Any):
    if Image is None:
        return None
    im = Image.open(io.BytesIO(raw_or_path) if isinstance(raw_or_path, (bytes, bytearray)) else raw_or_path)
    return im


def dims(raw: bytes, mime: str) -> Tuple[Optional[int], Optional[int], bool]:
    """(width, height, thumbnail possible) of a raster image, EXIF orientation applied."""
    if Image is None or mime not in RASTER + (("image/heic",) if HEIC_OK else ()):
        return None, None, False
    try:
        with _open(raw) as im:
            w, h = im.size
            if w * h > MAX_THUMB_PIXELS:      # a decompression bomb is kept, never decoded
                return None, None, False
            try:
                if (im.getexif().get(0x0112) or 1) in (5, 6, 7, 8):
                    w, h = h, w
            except Exception:  # noqa: BLE001
                pass
        return int(w), int(h), True
    except Exception:  # noqa: BLE001 — undecodable, or beyond the pixel cap
        return None, None, False


def _make_thumb(raw: bytes) -> bytes:
    with _open(raw) as im:
        im.seek(0)
        if im.format == "JPEG":
            im.draft("RGB", (thumb_px() * 2, thumb_px() * 2))     # decode at reduced size
        im = ImageOps.exif_transpose(im) or im
        im.thumbnail((thumb_px(), thumb_px()))
        if im.mode not in ("RGB", "RGBA"):
            im = im.convert("RGBA" if "A" in im.getbands() or im.mode == "P" else "RGB")
        out = io.BytesIO()
        im.save(out, "WEBP", quality=78, method=4)
        return out.getvalue()


# ── the files ───────────────────────────────────────────────────────────────

def put(aid: str, raw: bytes) -> bool:
    """Keep the bytes under `aid`. False when disabled, empty or too large."""
    if not enabled() or not raw or len(raw) > max_bytes():
        return False
    try:
        p = _path(aid)
        d = os.path.dirname(p)
        os.makedirs(d, mode=0o700, exist_ok=True)
        tmp = p + ".part"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | _NOFOLLOW, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
        os.replace(tmp, p)
        return True
    except (OSError, ValueError):
        log.warning("attachment %s: not stored", aid[:8], exc_info=True)
        return False


OCR_SUFFIX = ".ocr.txt"
OCR_MAX_CHARS = 200_000


def put_text(aid: str, text: str) -> bool:
    """Keep the OCR text of a picture next to it (sidecar `<id>.ocr.txt`), so a later turn reads it without a new OCR."""
    text = (text or "")[:OCR_MAX_CHARS]
    if not enabled() or not text.strip():
        return False
    try:
        p = _path(aid, suffix=OCR_SUFFIX)
        os.makedirs(os.path.dirname(p), mode=0o700, exist_ok=True)
        tmp = p + ".part"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | _NOFOLLOW, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(text.encode("utf-8"))
        os.replace(tmp, p)
        return True
    except (OSError, ValueError):
        log.warning("attachment %s: OCR text not stored", aid[:8], exc_info=True)
        return False


def get_text(aid: str) -> Optional[str]:
    try:
        fd = os.open(_path(aid, suffix=OCR_SUFFIX), os.O_RDONLY | _NOFOLLOW | getattr(os, "O_CLOEXEC", 0))
    except (OSError, ValueError):
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        with os.fdopen(fd, "rb") as f:
            fd = -1
            return f.read(OCR_MAX_CHARS * 4).decode("utf-8", "replace")
    finally:
        if fd >= 0:
            os.close(fd)


def read_bytes(aid: str) -> Optional[bytes]:
    """The stored bytes (bounded by `max_bytes()`), None when absent."""
    got = open_fd(aid)
    if not got:
        return None
    fd, _ = got
    with os.fdopen(fd, "rb") as f:
        return f.read(max_bytes() + 1)


def open_fd(aid: str, thumb: bool = False) -> Optional[Tuple[int, int]]:
    """(fd, size) of a stored file: a regular file, never a link; None if absent."""
    try:
        fd = os.open(_path(aid, thumb), os.O_RDONLY | _NOFOLLOW | getattr(os, "O_CLOEXEC", 0))
    except (OSError, ValueError):
        return None
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode):
        os.close(fd)
        return None
    return fd, st.st_size


_thumb_lock = threading.Lock()


def thumb(aid: str) -> Optional[Tuple[int, int]]:
    """(fd, size) of the thumbnail, generated on first use; None when impossible."""
    got = open_fd(aid, True)
    if got:
        return got
    src = open_fd(aid)
    if not src or Image is None:
        if src:
            os.close(src[0])
        return None
    fd, size = src
    try:
        with os.fdopen(fd, "rb") as f:
            raw = f.read(max_bytes() + 1)
        with _thumb_lock:
            data = _make_thumb(raw)
            p = _path(aid, True)
            tmp = p + ".part"
            wfd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | _NOFOLLOW, 0o600)
            with os.fdopen(wfd, "wb") as f:
                f.write(data)
            os.replace(tmp, p)
    except Exception:  # noqa: BLE001
        log.warning("attachment %s: no thumbnail", aid[:8], exc_info=True)
        return None
    return open_fd(aid, True)


def delete(aids: Iterable[str]) -> int:
    n = 0
    for aid in aids:
        for t, sfx in ((False, ""), (True, ""), (False, OCR_SUFFIX)):
            try:
                os.remove(_path(aid, t, sfx))
                n += 1
            except (OSError, ValueError):
                pass
    return n


def sweep(known: Iterable[str], grace_s: float = 86400.0, now: Optional[float] = None) -> int:
    """Remove files no history row references (older than `grace_s`)."""
    root = files_dir()
    if not os.path.isdir(root):
        return 0
    keep = set(known)
    now = now or time.time()
    n = 0
    for sd in os.listdir(root):
        d = os.path.join(root, sd)
        if len(sd) != 2 or os.path.islink(d) or not os.path.isdir(d):
            continue
        for fn in os.listdir(d):
            m = re.fullmatch(r"([0-9a-f]{32})(\.thumb\.webp|\.ocr\.txt|\.part)?", fn)
            p = os.path.join(d, fn)
            if not m or os.path.islink(p) or m.group(1) in keep:
                continue
            try:
                if now - os.lstat(p).st_mtime >= grace_s:
                    os.remove(p)
                    n += 1
            except OSError:
                pass
    return n


# ── short-lived signed links ────────────────────────────────────────────────
# Native clients send `Authorization: Bearer`; a WebView, `<video>`, a PDF
# viewer or the system share sheet cannot. The route `…/signed` therefore
# accepts an HMAC over (id, variant, expiry) instead. The secret is per
# process (one worker) unless `ATTACH_LINK_SECRET` is set: a restart simply
# invalidates the links. They live `LINK_TTL_S` (5 min).
_SECRET = secrets.token_bytes(32)
LINK_TTL_S = 300


def _key() -> bytes:
    s = os.getenv("ATTACH_LINK_SECRET", "").strip()
    return s.encode() if s else _SECRET


def sign(aid: str, variant: str, exp: int, disp: str) -> str:
    msg = f"{aid}|{variant}|{int(exp)}|{disp}".encode()
    return hmac.new(_key(), msg, hashlib.sha256).hexdigest()[:40]


def verify(aid: str, variant: str, exp: int, disp: str, sig: str, now: Optional[float] = None) -> bool:
    if (now or time.time()) > exp:
        return False
    return hmac.compare_digest(sign(aid, variant, exp, disp).encode(), (sig or "").encode())


# ── rate limit (per person, sliding minute) ─────────────────────────────────
_hits: Dict[str, list] = {}
_hits_lock = threading.Lock()


def rate_ok(who: str, limit: Optional[int] = None, now: Optional[float] = None) -> bool:
    limit = limit or _env_int("ATTACH_RATE_PER_MIN", 600)
    now = now or time.time()
    with _hits_lock:
        q = [t for t in _hits.get(who, []) if now - t < 60.0]
        if len(q) >= limit:
            _hits[who] = q
            return False
        q.append(now)
        _hits[who] = q
        if len(_hits) > 5000:
            for k in [k for k, v in _hits.items() if not v or now - v[-1] > 60]:
                _hits.pop(k, None)
    return True
