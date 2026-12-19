# SPDX-License-Identifier: MPL-2.0
"""What a browser download may be (SPEC §157.4).

The type is read from the BYTES, never from the server's Content-Type or the
file name: a «fattura.pdf» that is a Windows executable is refused. Allowed:
documents (PDF, office formats, OpenDocument, RTF), images, plain text/CSV/
JSON/XML, and ZIP archives whose entries are not programs. Everything else
(executables, scripts, APKs, disk images, unknown binaries) is refused.
Size: `BROWSER_DOWNLOAD_MAX_MB` (default 25).

V4-M3 hardening (audit): documents that can carry macros are refused by default
(legacy OLE2 .doc/.xls/.ppt, OOXML with a `vbaProject.bin`, macro sheets, ActiveX,
OpenDocument `Basic/` or `Scripts/`; `BROWSER_DOWNLOAD_MACROS=allow` lifts it, and even
then a legacy file with VBA markers stays refused); HTML/SVG is never served as such
(it is handed over as plain text); archives are judged on their directory, with bounded
reads and caps on entries, unpacked size and compression ratio (zip bombs).
"""
from __future__ import annotations

import io
import os
import re
import zipfile
from typing import Optional, Tuple

EXEC_EXT = re.compile(r"\.(exe|dll|msi|scr|com|bat|cmd|ps1|vbs|js|jse|wsf|jar|apk|aab|sh|bash|"
                      r"py|pl|rb|app|dmg|pkg|deb|rpm|appimage|iso|img|lnk|reg|hta|cpl|so|dylib|"
                      r"elf|bin|run|xpi|crx)$", re.I)


class Refused(ValueError):
    pass


MAX_ENTRIES = 5000
MAX_UNPACKED = 512 * 1024 * 1024          # declared sum of an archive's entries
MAX_RATIO = 200                           # declared size / compressed size, per entry above 1 MiB and in total
CT_MAX = 256 * 1024                       # what is read of [Content_Types].xml
MACRO_PARTS = re.compile(r"(^|/)(vbaProject\.bin|vbaData\.xml)$|^xl/macrosheets/|^xl/dialogsheets/|"
                         r"(^|/)activeX/|^(Basic|Scripts)/", re.I)


def macros_allowed() -> bool:
    return os.getenv("BROWSER_DOWNLOAD_MACROS", "refuse").strip().lower() == "allow"


def max_bytes() -> int:
    try:
        return max(1, int(float(os.getenv("BROWSER_DOWNLOAD_MAX_MB", "25")))) * 1024 * 1024
    except ValueError:
        return 25 * 1024 * 1024


def _text(raw: bytes) -> bool:
    head = raw[:4096]
    if b"\x00" in head:
        return False
    try:
        head.decode("utf-8")
        return True
    except UnicodeDecodeError:
        try:
            head.decode("latin-1")
        except UnicodeDecodeError:
            return False
        bad = sum(1 for b in head if b < 9 or 13 < b < 32)
        return bad < 3


def sniff(raw: bytes, name: str = "") -> Tuple[str, str]:
    """(mime, kind) of an allowed download, else Refused (with the reason)."""
    if raw[:2] == b"MZ" or raw[:4] in (b"\x7fELF", b"\xca\xfe\xba\xbe", b"\xcf\xfa\xed\xfe",
                                        b"\xce\xfa\xed\xfe", b"\xfe\xed\xfa\xcf"):
        raise Refused("executable program")
    if raw[:2] == b"#!":
        raise Refused("script")
    if raw[:5] == b"%PDF-":
        return "application/pdf", "pdf"
    if raw[:3] == b"\xff\xd8\xff":
        return "image/jpeg", "image"
    if raw[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png", "image"
    if raw[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif", "image"
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "image/webp", "image"
    if raw[:5] == b"{\\rtf":
        return "application/rtf", "document"
    if raw[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        # .doc/.xls/.ppt: a compound file whose macros cannot be told apart cheaply
        if not macros_allowed():
            raise Refused("legacy Office file (may carry macros); set BROWSER_DOWNLOAD_MACROS=allow to accept")
        if any(m in raw for m in ("VBA".encode("utf-16-le"), "Macros".encode("utf-16-le"), b"_VBA_PROJECT")):
            raise Refused("Office file with macros")
        return "application/x-ole-storage", "document"
    if raw[:4] == b"PK\x03\x04":
        return _zip(raw)
    if _text(raw):
        low = raw[:512].lstrip().lower()
        # HTML/SVG is handed over as plain text, never as something a viewer would render (V4-M3)
        return "text/plain", "text"
    raise Refused("unknown binary type")

OFFICE_EXEC_EXT = re.compile(EXEC_EXT.pattern.replace("|bin|", "|"), re.I)


def _zip(raw: bytes) -> Tuple[str, str]:
    try:
        z = zipfile.ZipFile(io.BytesIO(raw))
        names = z.namelist()
        infos = z.infolist()
    except zipfile.BadZipFile:
        raise Refused("damaged archive")
    if len(infos) > MAX_ENTRIES:
        raise Refused("archive with too many entries")
    total = 0
    for i in infos:
        total += i.file_size
        if i.file_size > (1 << 20) and i.file_size > MAX_RATIO * max(1, i.compress_size):
            raise Refused("archive entry with an implausible compression ratio")
    if total > MAX_UNPACKED or (total > (10 << 20) and total > MAX_RATIO * max(1, len(raw))):
        raise Refused("archive unpacks to too much data")
    if not macros_allowed():
        if any(MACRO_PARTS.search(n) for n in names):
            raise Refused("Office/OpenDocument file with macros")
        if "[Content_Types].xml" in names:
            try:
                with z.open("[Content_Types].xml") as f:
                    ct = f.read(CT_MAX)
            except (KeyError, zipfile.BadZipFile, RuntimeError):
                ct = b""
            if b"macroEnabled" in ct or b"vbaProject" in ct:
                raise Refused("Office file with macros")
    if "AndroidManifest.xml" in names or any(n.startswith("META-INF/MANIFEST.MF") for n in names) \
            and any(n.endswith(".class") for n in names):
        raise Refused("application package")
    if "[Content_Types].xml" in names:
        # an OOXML-looking zip still must not carry programs ('.bin' is legitimate inside Office files)
        if any(OFFICE_EXEC_EXT.search(n) for n in names):
            raise Refused("archive containing programs or scripts")
        if any(n.startswith("word/") for n in names):
            return "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "document"
        if any(n.startswith("xl/") for n in names):
            return "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "document"
        if any(n.startswith("ppt/") for n in names):
            return "application/vnd.openxmlformats-officedocument.presentationml.presentation", "document"
        return "application/zip", "document"
    if "mimetype" in names:
        try:
            with z.open("mimetype") as f:               # bounded: an entry is never inflated whole (V4-M3)
                mt = f.read(100).decode("ascii", "replace").strip()
        except (KeyError, zipfile.BadZipFile, RuntimeError):
            mt = ""
        if mt.startswith("application/vnd.oasis.opendocument") or mt == "application/epub+zip":
            return mt, "document"
    bad = [n for n in names if EXEC_EXT.search(n)]
    if bad:
        raise Refused("archive containing programs or scripts")
    return "application/zip", "archive"


def safe_name(name: Optional[str], mime: str) -> str:
    n = re.sub(r"[\x00-\x1f\x7f/\\:*?\"<>|]+", "_", os.path.basename(str(name or "")).strip())[:120]
    n = n.lstrip(".") or "download"
    ext = {"application/pdf": ".pdf", "image/jpeg": ".jpg", "image/png": ".png", "image/gif": ".gif",
           "image/webp": ".webp", "text/plain": ".txt"}.get(mime)
    if mime == "text/plain" and re.search(r"\.(html?|xhtml|svg|mht|mhtml)$", n, re.I):
        n = n.rsplit(".", 1)[0] + ".txt"                # never a name a viewer would render (V4-M3)
    if EXEC_EXT.search(n):
        n = n.rsplit(".", 1)[0] + (ext or ".bin")
    if ext and "." not in n:
        n += ext
    return n
