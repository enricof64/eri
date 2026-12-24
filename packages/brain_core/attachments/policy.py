# SPDX-License-Identifier: MPL-2.0
"""The central attachment policy: a declarative allowlist, nothing else decides.

`decide(name, data)` looks at the file NAME and the first bytes only (magic numbers), never opens or parses
the content, and returns an `Accept(kind)` or a `Reject(reason)`. Everything not in `FORMATS` is refused.

The extension is a claim, the magic bytes are the evidence: they must agree. Reasons are stable machine codes
that end up in the audit log.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Dict, FrozenSet, Optional, Tuple

# Reason codes (audit vocabulary)
R_TOO_LARGE = "too_large"
#: the antivirus stopped at one of ITS limits (StreamMaxLength, MaxFileSize, MaxScanSize, MaxScanTime): the file was not scanned
R_AV_LIMIT = "av_size_limit"
R_EMPTY = "empty_file"
R_BAD_NAME = "unsafe_filename"
R_TRAVERSAL = "path_traversal"
R_DOUBLE_EXT = "double_extension"
R_MISMATCH = "extension_mismatch"
R_ARCHIVE = "archive"
R_OFFICE = "office_document"
R_EXEC = "executable"
R_SCRIPT = "script_with_shebang"
R_DISK = "disk_image"
R_HTML = "active_html"
R_SVG = "svg"
R_XML = "xml"
R_EMAIL = "nested_email"
R_UNKNOWN = "unsupported_type"
R_TEXT_EXT = "unsupported_text_extension"


@dataclass(frozen=True)
class Limits:
    """Every number the pipeline enforces. Defaults are conservative; the env can only change them in `from_env`."""
    max_bytes: int = 10 * 1024 * 1024          # any attachment
    max_text_bytes: int = 1024 * 1024          # text / code / data input
    max_text_chars: int = 20000                # text handed to the agent
    max_pdf_pages: int = 50
    max_pdf_objects: int = 100_000
    max_pdf_decompressed: int = 16 * 1024 * 1024
    max_image_pixels: int = 24_000_000         # declared width*height
    max_image_side: int = 12_000
    out_image_side: int = 1024                 # re-encoded image is at most this on its longest side
    max_images: int = 1
    max_output_bytes: int = 1_500_000          # the whole JSON line from the sandbox
    max_data_depth: int = 32                   # json / yaml / toml nesting
    max_data_nodes: int = 100_000
    max_csv_rows: int = 200_000
    max_csv_cols: int = 1000
    share_max_bytes: int = 2000 * 1024 * 1024   # `share` channel only (the gate's "maxscan"): the owner's own files, scanned before publication; ClamAV cannot scan a file above 2 GB; keep <= clamd StreamMaxLength/MaxFileSize
    allow_office: bool = False                 # `mail_index` channel only: OOXML / OpenDocument text for the search index

    @staticmethod
    def from_env(env: Optional[Dict[str, str]] = None) -> "Limits":
        e = os.environ if env is None else env
        base = Limits()

        def num(key: str, default: int) -> int:
            try:
                v = int(str(e.get(key, "")).strip() or default)
            except ValueError:
                return default
            return v if v > 0 else default

        return Limits(
            max_bytes=num("ATTACH_MAX_BYTES", base.max_bytes),
            max_text_bytes=num("ATTACH_MAX_TEXT_BYTES", base.max_text_bytes),
            max_text_chars=num("ATTACH_MAX_TEXT_CHARS", base.max_text_chars),
            max_pdf_pages=num("ATTACH_MAX_PDF_PAGES", base.max_pdf_pages),
            max_image_pixels=num("ATTACH_MAX_IMAGE_PIXELS", base.max_image_pixels),
            share_max_bytes=num("ATTACH_MAXSCAN_BYTES", num("ATTACH_SHARE_MAX_BYTES", base.share_max_bytes)),
            allow_office=str(e.get("ATTACH_ALLOW_OFFICE", "")).strip() == "1",
        )


@dataclass(frozen=True)
class Format:
    kind: str                      # id used everywhere
    family: str                    # "image" | "pdf" | "text" | "data"
    extensions: FrozenSet[str]
    magic: bool                    # True: identified by magic bytes; False: plain text, identified by extension


def _fmt(kind: str, family: str, exts: str, magic: bool) -> Format:
    return Format(kind, family, frozenset(exts.split()), magic)


#: THE allowlist. Add a format here (and an extractor) or it does not exist.
FORMATS: Dict[str, Format] = {f.kind: f for f in (
    _fmt("png", "image", "png", True),
    _fmt("jpeg", "image", "jpg jpeg jpe", True),
    _fmt("webp", "image", "webp", True),
    _fmt("gif", "image", "gif", True),
    _fmt("pdf", "pdf", "pdf", True),
    _fmt("markdown", "text", "md markdown", False),
    _fmt("text", "text", "txt text log out", False),
    _fmt("code", "text",
         "py pyi js mjs cjs ts tsx jsx kt kts java go rs c h cc cpp hpp cs rb php swift sql sh bash css gradle "
         "cmake dockerfile makefile mk ini cfg conf properties lock", False),
    _fmt("json", "data", "json jsonl ndjson", False),
    _fmt("yaml", "data", "yaml yml", False),
    _fmt("toml", "data", "toml", False),
    _fmt("csv", "data", "csv tsv", False),
)}

#: Office formats the sandbox may open ONLY when `Limits.allow_office` is set (the `mail_index` channel: text for a search
#: index, nothing else). They are zip containers: the gate sniffs `PK\x03\x04` plus the extension, and the extractor checks
#: the container's own signature part. Every other channel keeps refusing them as `archive`.
OFFICE_FORMATS: Dict[str, str] = {"docx": "docx", "xlsx": "xlsx", "pptx": "pptx", "odt": "odt", "ods": "ods", "odp": "odp"}
OFFICE_KINDS: FrozenSet[str] = frozenset(OFFICE_FORMATS.values())

#: extension -> kind, derived (a duplicate would be a bug: asserted at import)
_EXT_KIND: Dict[str, str] = {}
for _f in FORMATS.values():
    for _e in _f.extensions:
        assert _e not in _EXT_KIND, _e
        _EXT_KIND[_e] = _f.kind

#: extensions that must never hide in the middle of a name ("report.exe.txt")
DANGEROUS_EXT: FrozenSet[str] = frozenset((
    "exe dll scr com pif msi msp bat cmd ps1 psm1 vbs vbe js jse wsf wsh hta jar apk app dmg iso img vhd vhdx vmdk "
    "lnk url reg cpl sys so dylib elf bin run zip rar 7z tar gz tgz bz2 xz zst cab arj lz docm xlsm pptm dotm "
    "doc docx xls xlsx ppt pptx odt ods odp rtf html htm xhtml svg svgz xml eml msg ics chm swf class pyc pyd"
).split())
_BINARY_EXT = frozenset(e for k in ("png", "jpeg", "webp", "gif", "pdf") for e in FORMATS[k].extensions)
_BIDI = re.compile("[\u202a-\u202e\u2066-\u2069\u200e\u200f\u061c]")


@dataclass(frozen=True)
class Accept:
    kind: str
    family: str
    safe_name: str


@dataclass(frozen=True)
class Reject:
    reason: str
    detail: str = ""




def check_name(name: str) -> Tuple[Optional[str], Optional[Reject]]:
    """Validate a client-supplied file name. Returns (name, None) or (None, Reject). The name is only ever a
    label: files are stored by hash and never opened by name."""
    raw = name if isinstance(name, str) else ""
    if not raw.strip():
        return None, Reject(R_BAD_NAME, "empty name")
    if "/" in raw or "\\" in raw or raw in (".", ".."):
        return None, Reject(R_TRAVERSAL)
    if raw.startswith(("~", "$")) or re.match(r"^[A-Za-z]:", raw):
        return None, Reject(R_TRAVERSAL)
    if "\x00" in raw or any(ord(c) < 32 or ord(c) == 127 for c in raw) or _BIDI.search(raw):
        return None, Reject(R_BAD_NAME, "control or bidi character")
    if len(raw) > 200:
        return None, Reject(R_BAD_NAME, "too long")
    if raw != raw.strip() or raw.endswith("."):
        return None, Reject(R_BAD_NAME, "leading or trailing space or dot")
    return raw, None


def _extensions(name: str) -> Tuple[str, ...]:
    parts = name.lower().split(".")
    return tuple(parts[1:]) if len(parts) > 1 else ()


def sniff(data: bytes) -> Optional[str]:
    """Identify an ALLOWED binary format by its magic bytes (None: not one of them)."""
    h = data[:16]
    if h.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if h.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if h.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if h[:4] == b"RIFF" and h[8:12] == b"WEBP":
        return "webp"
    if h.startswith(b"%PDF-"):
        return "pdf"
    return None


# (prefix at offset 0, reason)
_DENY_PREFIX = (
    (b"PK\x03\x04", R_ARCHIVE), (b"PK\x05\x06", R_ARCHIVE), (b"PK\x07\x08", R_ARCHIVE),
    (b"7z\xbc\xaf\x27\x1c", R_ARCHIVE), (b"\x1f\x8b", R_ARCHIVE), (b"BZh", R_ARCHIVE),
    (b"\xfd7zXZ\x00", R_ARCHIVE), (b"Rar!\x1a\x07", R_ARCHIVE), (b"\x28\xb5\x2f\xfd", R_ARCHIVE),
    (b"\x1f\x9d", R_ARCHIVE), (b"MSCF", R_ARCHIVE), (b"xar!", R_ARCHIVE),
    (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", R_OFFICE), (b"{\\rtf", R_OFFICE),
    (b"MZ", R_EXEC), (b"\x7fELF", R_EXEC), (b"\xca\xfe\xba\xbe", R_EXEC), (b"\xfe\xed\xfa", R_EXEC),
    (b"\xcf\xfa\xed\xfe", R_EXEC), (b"\xce\xfa\xed\xfe", R_EXEC), (b"\x00asm", R_EXEC), (b"dex\n", R_EXEC),
    (b"#!", R_SCRIPT),
    (b"KDMV", R_DISK), (b"QFI\xfb", R_DISK), (b"conectix", R_DISK), (b"vhdxfile", R_DISK), (b"hsqs", R_DISK),
    (b"\x78\x01\x73\x0d\x62\x62\x60", R_DISK),
)
_HTML = re.compile(rb"^\s*(?:<!doctype\s+html|<html|<head|<body|<script|<iframe|<meta|<object|<embed|<a\s)", re.I)
_SVG = re.compile(rb"<svg[\s>]", re.I)
_XML = re.compile(rb"^\s*<\?xml", re.I)
_EMAIL = re.compile(rb"^(?:Received|Return-Path|From|MIME-Version|Message-ID|Delivered-To|X-[A-Za-z-]+):[ \t]", re.I)


def _deny_by_content(data: bytes, size: Optional[int] = None) -> Optional[Reject]:
    """`data` may be just the first bytes of the file (at least `body.HEAD`) when `size` gives the full length."""
    n = len(data) if size is None else size
    head = data[:4096]
    for prefix, reason in _DENY_PREFIX:
        if head.startswith(prefix):
            return Reject(reason)
    if head[257:262] == b"ustar":
        return Reject(R_ARCHIVE)
    if n > 0x8005 and data[0x8001:0x8006] == b"CD001":
        return Reject(R_DISK)
    if _HTML.match(head):
        return Reject(R_HTML)
    if _SVG.search(head):
        return Reject(R_SVG)
    if _XML.match(head):
        return Reject(R_XML)
    if _EMAIL.match(head):
        return Reject(R_EMAIL)
    return None


def decide(name: str, data: bytes, limits: Limits = Limits(), size: Optional[int] = None) -> "Accept | Reject":
    """The one entry point. Never raises on hostile input.

    `data` is the whole file, or only its first `body.HEAD` bytes with `size` = the full length: every check below
    reads at most the first 0x8006 bytes, so the verdict is the same (a test keeps it so)."""
    n = len(data) if size is None else size
    safe, bad = check_name(name)
    if bad:
        return bad
    if n == 0:
        return Reject(R_EMPTY)
    if n > limits.max_bytes:
        return Reject(R_TOO_LARGE, f"{n} > {limits.max_bytes}")

    exts = _extensions(safe)
    final = exts[-1] if exts else ""
    # An extensionless "Makefile"/"Dockerfile" is the whole name.
    if not exts and safe.lower() in ("makefile", "dockerfile", "gnumakefile"):
        final = safe.lower()
        exts = (final,)

    for mid in exts[:-1]:
        if mid in DANGEROUS_EXT:
            return Reject(R_DOUBLE_EXT, mid)
        if mid in _BINARY_EXT and _EXT_KIND.get(final) != _EXT_KIND.get(mid):
            return Reject(R_DOUBLE_EXT, mid)

    # Office text for the search index: only when the plan asked for it, only a zip whose extension says so.
    if limits.allow_office and final in OFFICE_FORMATS and data[:4] == b"PK\x03\x04" and n <= limits.max_bytes:
        return Accept(OFFICE_FORMATS[final], "office", safe)

    # Content first: a denylisted signature wins over any extension.
    denied = _deny_by_content(data, n)
    if denied:
        return denied

    magic = sniff(data)
    if magic:
        fmt = FORMATS[magic]
        if final not in fmt.extensions:
            return Reject(R_MISMATCH, f"{final or 'none'} vs {magic}")
        return Accept(magic, fmt.family, safe)

    # Not a known binary: only plain text formats are left, identified by extension, and the bytes must be text.
    kind = _EXT_KIND.get(final)
    if kind is None:
        return Reject(R_UNKNOWN, final)
    fmt = FORMATS[kind]
    if fmt.magic:
        return Reject(R_MISMATCH, f"{final} but no {kind} signature")
    if n > limits.max_text_bytes:
        return Reject(R_TOO_LARGE, "text input")
    if b"\x00" in data[:8192]:
        return Reject(R_MISMATCH, f"{final} but binary content")
    return Accept(kind, fmt.family, safe)
