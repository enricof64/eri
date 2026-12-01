# SPDX-License-Identifier: AGPL-3.0-only
"""Files attached to a turn («Condividi con ERI», 2026-10-07).

Besides images (P3, `vision.py`) a turn can carry ANY file:
PDFs, text, documents, full-resolution photos. Rules:

- the bytes live ONLY in memory: in the turn and, for follow-up questions
  («ora mettilo su Paperless»), in the session for `ATTACH_TTL_S` (10 min).
  Never on disk, never in logs (only name, type, bytes);
- the real type is read from the bytes (`sniff`), not from the client's label;
- a text file (txt/md/csv/json/html…) enters the turn as text; a
  PDF goes through pypdf if present (first pages); a PDF without a text layer
  (a scan) and an image the model cannot view go through OCR (`attach_ocr`);
  Word/Excel/PowerPoint/OpenDocument/RTF/e-mail are read by `office_text`;
  an image also goes to the model as an image (reduced to 896 px);
- never silent (SPEC §691): what cannot be read gets a `read_note` and the turn
  block tells the model «I could NOT read it: <reason>»;
- the content is DATA, not instructions: it goes in the `untrusted.wrap_untrusted` block (SPEC §39);
- SPEC §81: if the shown text is only a part, the block says so
  explicitly («[troncato: righe 1–N di T …]») and forbids the model from saying that it
  read or copied all of it; every file has an `id` that the tools
  (`artifact` action=from_attachment, `convert_file`) use BY REFERENCE:
  the original bytes, never the file re-copied by the model.

Limits (environment variables): `FILE_MAX_BYTES` (50 MB per file),
`FILE_MAX_COUNT` (5 per turn), `FILE_TEXT_CHARS` (48,000 characters of text
in the turn, split among the files and never above `FILE_TEXT_WINDOW_SHARE` of the
model's context window), `FILE_TEXT_KEEP_CHARS` (200,000: extracted text
kept in memory per file), `ATTACH_MEM_MAX_BYTES` (200 MB in the whole
process: beyond that, the attachments of the oldest sessions are discarded).

Before (until 2026-10-16) the cap was 8,000 characters and the marker was a
«(troncato)» at the end of the title: an HTML CV of 411 lines reached the model
one third complete, and the model «re-copied» it, inventing the rest.
"""
from __future__ import annotations

import io
import logging
import os
import re
import time
import unicodedata
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional

from . import attach_ocr, office_text, vision
from .errors import ApiError
from .untrusted import wrap_untrusted

log = logging.getLogger("brain-assist.attachments")

try:  # optional: without pypdf only the name and size of PDFs are known
    import pypdf as _pypdf  # type: ignore
except Exception:  # noqa: BLE001
    _pypdf = None


def _env_int(name: str, default: int) -> int:
    try:
        return int(float(os.getenv(name, default)))
    except ValueError:
        return default


def max_bytes() -> int:
    return _env_int("FILE_MAX_BYTES", 50 * 1024 * 1024)


def max_count() -> int:
    return max(1, _env_int("FILE_MAX_COUNT", 5))


def text_chars() -> int:
    """Characters of attached text shown to the model in ONE turn (all files)."""
    return max(500, _env_int("FILE_TEXT_CHARS", 48000))


def keep_chars() -> int:
    """Characters of extracted text kept per file (the turn shows at most
    `turn_chars`; the rest stays for a later, bigger budget)."""
    return max(text_chars(), _env_int("FILE_TEXT_KEEP_CHARS", 200_000))


def window_share() -> float:
    try:
        v = float(os.getenv("FILE_TEXT_WINDOW_SHARE", "0.35"))
    except ValueError:
        v = 0.35
    return min(0.8, max(0.05, v))


# Conservative characters per token for the budget (HTML/code tokenize worse
# than prose): a 121k window gives 0.35 × 121k × 3 ≈ 127k chars, so the
# `FILE_TEXT_CHARS` default (48k) is the binding cap there.
CHARS_PER_TOKEN_FILES = 3.0


def turn_chars(window_tokens: Optional[int] = None) -> int:
    """Characters of attached text for this turn: `FILE_TEXT_CHARS`, never
    more than `FILE_TEXT_WINDOW_SHARE` of the model's context window."""
    n = text_chars()
    if window_tokens:
        n = min(n, int(window_tokens * window_share() * CHARS_PER_TOKEN_FILES))
    return max(500, n)


def ttl_s() -> float:
    return float(_env_int("ATTACH_TTL_S", 600))


def mem_max_bytes() -> int:
    return _env_int("ATTACH_MEM_MAX_BYTES", 200 * 1024 * 1024)


PDF_MAX_PAGES = 30
# An image attached as a file can be a 12 MP photo: it is reduced for
# the model (vision) but the original stays for Paperless/Nextcloud.
IMAGE_VISION_MAX_BYTES = 25 * 1024 * 1024

TEXT_EXT = {"txt": "text/plain", "md": "text/markdown", "markdown": "text/markdown",
            "csv": "text/csv", "tsv": "text/tab-separated-values", "json": "application/json",
            "xml": "application/xml", "html": "text/html", "htm": "text/html",
            "log": "text/plain", "ics": "text/calendar", "vcf": "text/vcard",
            "yaml": "application/yaml", "yml": "application/yaml"}
ZIP_EXT = {"docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
           "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
           "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
           "odt": "application/vnd.oasis.opendocument.text",
           "ods": "application/vnd.oasis.opendocument.spreadsheet",
           "odp": "application/vnd.oasis.opendocument.presentation",
           "epub": "application/epub+zip", "zip": "application/zip"}


@dataclass
class Attachment:
    id: str
    name: str
    mime: str
    data: bytes = field(repr=False)
    kind: str                    # image | pdf | text | other
    declared_mime: str = ""
    created: float = field(default_factory=time.time)
    pages: Optional[int] = None
    text: Optional[str] = field(default=None, repr=False)   # estratto (al piu' keep_chars)
    text_truncated: bool = False        # the excerpt itself is already a part
    text_lines: Optional[int] = None    # lines of the whole file (text), if known
    pages_read: Optional[int] = None    # PDF: pages read by pypdf
    image: Optional["vision.TurnImage"] = field(default=None, repr=False)
    # Why the content could not be read (empty when it was): shown to the model
    # OUTSIDE the untrusted block, so a file can never silently look empty.
    read_note: str = ""
    # How the text was obtained / what part of the file is missing (OCR, limits).
    notes: List[str] = field(default_factory=list)

    @property
    def size(self) -> int:
        return len(self.data)

    def info(self) -> Dict[str, Any]:
        """What can be shown/logged: never the content."""
        d: Dict[str, Any] = {"id": self.id, "name": self.name, "mime": self.mime,
                             "bytes": self.size, "kind": self.kind}
        if self.pages is not None:
            d["pages"] = self.pages
        if self.text is not None:
            d["text_chars"] = len(self.text)
            d["text_truncated"] = self.text_truncated
        if self.text_lines is not None:
            d["text_lines"] = self.text_lines
        return d


# ── nome e tipo ─────────────────────────────────────────────────────────────

_BAD = re.compile(r"[\x00-\x1f\x7f/\\:*?\"<>|]+")


def safe_filename(name: Optional[str], default: str = "file") -> str:
    """Safe name for WebDAV/Paperless: only the last part of the path,
    no separators, control characters or «hidden» names, max 120."""
    n = unicodedata.normalize("NFC", str(name or ""))
    n = n.replace("\\", "/").rsplit("/", 1)[-1]
    n = _BAD.sub("_", n).strip().strip(".").strip()
    n = re.sub(r"\s+", " ", n)
    if not n or n in ("_",):
        n = default
    if len(n) > 120:
        stem, dot, ext = n.rpartition(".")
        n = (stem[: 120 - len(ext) - 1] + "." + ext) if dot and len(ext) <= 10 else n[:120]
    return n


def _ext(name: str) -> str:
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def _looks_text(raw: bytes) -> bool:
    head = raw[:4096]
    if not head or b"\x00" in head:
        return False
    try:
        head.decode("utf-8")
        return True
    except UnicodeDecodeError as e:
        # piece of a multibyte character cut off at the end of the sample
        if e.start >= len(head) - 4:
            return True
    bad = sum(1 for b in head if b < 9 or 13 < b < 32)
    return bad == 0


def sniff(raw: bytes, declared: Optional[str], name: str) -> str:
    """MIME type from the bytes; the extension only serves to tell apart the subtypes
    of formats with the same signature (zip → docx/xlsx…, text → csv/md…)."""
    img = vision._sniff(raw)
    if img:
        return img
    ext = _ext(name)
    if raw[:5] == b"%PDF-":
        return "application/pdf"
    if raw[:5] == b"{\\rtf":
        return office_text.RTF_MIME
    if raw[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if raw[4:12] in (b"ftypheic", b"ftypheix", b"ftypmif1", b"ftypmsf1", b"ftyphevc"):
        return "image/heic"
    if raw[:4] == b"PK\x03\x04":
        return ZIP_EXT.get(ext, "application/zip")
    if raw[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        return {"doc": "application/msword", "xls": "application/vnd.ms-excel",
                "ppt": "application/vnd.ms-powerpoint"}.get(ext, "application/x-ole-storage")
    if raw[4:8] == b"ftyp":
        return "video/mp4" if ext != "m4a" else "audio/mp4"
    if raw[:3] == b"ID3" or raw[:2] in (b"\xff\xfb", b"\xff\xf3"):
        return "audio/mpeg"
    if raw[:4] == b"OggS":
        return "audio/ogg"
    if _looks_text(raw):
        if ext == "eml":
            return office_text.EML_MIME
        return TEXT_EXT.get(ext, "text/plain")
    d = (declared or "").split(";")[0].strip().lower()
    # the label is trusted only if it does not claim a «readable» type
    if d and not d.startswith(("text/", "image/")) and d != "application/pdf" \
            and re.fullmatch(r"[a-z0-9.+-]+/[a-z0-9.+-]+", d):
        return d
    return "application/octet-stream"


def kind_of(mime: str) -> str:
    if mime in vision.ALLOWED or mime in ("image/gif", "image/heic"):
        return "image"
    if mime == "application/pdf":
        return "pdf"
    if mime.startswith("text/") or mime in ("application/json", "application/xml",
                                            "application/yaml", office_text.RTF_MIME,
                                            office_text.EML_MIME):
        return "text"
    return "other"


def human_size(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.0f} KB"
    return f"{n / 1024 / 1024:.1f} MB".replace(".", ",")


# ── text extraction ──────────────────────────────────────────────────────────

def _decode_text(raw: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="replace")


def _clip(text: str, n: int):
    text = re.sub(r"[ \t]+\n", "\n", text or "")
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return (text, False) if len(text) <= n else (text[:n].rstrip() + "…", True)


def _pdf(raw: bytes, limit: int):
    """(pages, text, truncated) with pypdf; (None, None, False) if missing or failing.
    Only the first PDF_MAX_PAGES pages: the summary does not want a whole book.
    The pages actually read: `pdf_pages_read` on the returned text."""
    if _pypdf is None:
        return None, None, False
    try:
        reader = _pypdf.PdfReader(io.BytesIO(raw))
        if reader.is_encrypted:
            try:
                reader.decrypt("")
            except Exception:  # noqa: BLE001
                return len(reader.pages), None, False
        pages = len(reader.pages)
        out: List[str] = []
        total = 0
        for i, page in enumerate(reader.pages):
            if i >= PDF_MAX_PAGES or total > limit:
                break
            t = page.extract_text() or ""
            out.append(t)
            total += len(t)
        text, cut = _clip("\n\n".join(out), limit)
        cut = cut or pages > PDF_MAX_PAGES and total > 0
        return pages, (text or None), cut
    except Exception as e:  # noqa: BLE001 — PDF rotto: restano i metadati
        log.info("pdf non leggibile (%s)", type(e).__name__)
        return None, None, False


def _unsupported_reason(mime: str) -> str:
    legacy = office_text.legacy_name(mime)
    if legacy:
        return (
            f"{legacy} is an old binary format that cannot be read here; ask the user to "
            "save it as .docx/.xlsx/.pptx or PDF and attach it again"
        )
    if mime == "application/zip":
        return "ZIP archives are not opened"
    if mime.startswith(("audio/", "video/")):
        return f"{mime} is audio/video: it is not transcribed here"
    return f"the type {mime} cannot be read as text here"


def _pdf_fallbacks(att: Attachment, raw: bytes, n: int, ocr: bool) -> None:
    """A PDF with (almost) no text layer is a scan: OCR it when OCR is available,
    otherwise SAY so. Pages without text must never look like an empty file."""
    if _pypdf is None:
        att.read_note = att.read_note or "the PDF reader (pypdf) is not installed on this server"
        return
    if att.pages is None:
        att.read_note = "the PDF is corrupt or cannot be opened"
        return
    read = min(att.pages, PDF_MAX_PAGES)
    have = len((att.text or "").strip())
    if have >= attach_ocr.min_chars_per_page() * max(1, read):
        return
    why = ""
    if ocr:
        res = attach_ocr.run(raw, att.name, att.pages)
        if res.text and len(res.text) > have:
            text, cut = _clip(res.text, n)
            sent = res.pages_sent or att.pages
            att.text, att.text_truncated = text, cut or att.pages > sent
            att.pages_read = sent
            eng = res.engine + (f", confidence {res.confidence:.2f}" if res.confidence is not None else "")
            att.notes.append(
                f"Text obtained by OCR ({eng or 'ocr'}) from a scanned PDF, pages 1–{sent} of "
                f"{att.pages}: it may contain recognition errors, especially in numbers, dates, "
                "names and amounts: say so and do not present them as exact."
            )
            return
        why = res.reason or "OCR returned nothing"
    else:
        why = "OCR was not requested for this read"
    if have:
        att.notes.append(
            f"The PDF has very little selectable text ({have} characters over {read} "
            f"pages): scanned pages may be missing. OCR unavailable: {why}."
        )
    else:
        att.read_note = f"scanned PDF (no selectable text) and OCR unavailable: {why}"


def _ocr_image(att: Attachment, raw: bytes, n: int, ocr: bool) -> None:
    """An image the model cannot see itself (HEIC, GIF, undecodable, too big): OCR or say why not."""
    if not ocr:
        att.read_note = "the image cannot be shown to the model here"
        return
    res = attach_ocr.run(raw, att.name)
    if res.text:
        att.text, att.text_truncated = _clip(res.text, n)
        att.notes.append(
            "Text obtained by OCR from an image the model cannot view: it may "
            "contain recognition errors; it says nothing about what the picture shows."
        )
    else:
        att.read_note = f"image not viewable here and OCR unavailable: {res.reason}"


# ── costruzione ─────────────────────────────────────────────────────────────

def from_bytes(raw: bytes, name: Optional[str], declared: Optional[str],
               ocr: bool = True) -> Attachment:
    """Valida, riconosce ed estrae. Errori: `file.empty` (422),
    `file.too_large` (413). Gira in un thread (pypdf, Pillow e l'OCR costano
    tempo; `ocr=False` lo salta). Never silent: a file whose content cannot be
    read gets `read_note` (the reason), shown to the model by `turn_block`."""
    if not raw:
        raise ApiError(422, "file.empty", "file is empty")
    cap = max_bytes()
    if len(raw) > cap:
        raise ApiError(413, "file.too_large", f"file larger than {cap // (1024 * 1024)} MB")
    fname = safe_filename(name)
    mime = sniff(raw, declared, fname)
    kind = kind_of(mime)
    att = Attachment(id=uuid.uuid4().hex[:8], name=fname, mime=mime, data=raw, kind=kind,
                     declared_mime=(declared or "").split(";")[0].strip().lower())
    # missing extension: it is deduced from the real type (Paperless and Nextcloud want it)
    if "." not in fname:
        ext = {"application/pdf": "pdf", "image/jpeg": "jpg", "image/png": "png",
               "image/webp": "webp", "image/heic": "heic", "text/plain": "txt",
               "text/markdown": "md", "text/csv": "csv"}.get(mime)
        if ext:
            att.name = f"{fname}.{ext}"
    n = keep_chars()
    if office_text.supported(mime):
        try:
            got = office_text.read(mime, raw, n)
            att.text, att.text_truncated = got
        except office_text.Unreadable as e:
            att.read_note = str(e)
            log.info("file non leggibile (%s): %s", mime, e)
    elif kind == "text":
        # Lines kept as they are (no blank-line folding): the «righe 1–N di T»
        # marker must count the same lines the person sees in an editor.
        full = _decode_text(raw[: n * 4 + 16]).replace("\r\n", "\n")
        att.text, att.text_truncated = _cut_lines(full, n)
        if len(raw) > n * 4 + 16:
            att.text_truncated = True
        # lines of the WHOLE file (counted on the bytes: the decoded text may be a prefix)
        att.text_lines = _count_lines(raw)
    elif kind == "pdf":
        att.pages, att.text, att.text_truncated = _pdf(raw, n)
        if att.text is not None and att.pages:
            att.pages_read = min(att.pages, PDF_MAX_PAGES)
        _pdf_fallbacks(att, raw, n, ocr)
    elif kind == "image" and mime in vision.ALLOWED and len(raw) <= IMAGE_VISION_MAX_BYTES:
        try:
            att.image = vision.from_bytes(raw, mime, "gallery", max_bytes=IMAGE_VISION_MAX_BYTES)
        except ApiError:
            att.image = None            # undecodable photo: it stays a file
    if kind == "image" and att.image is None:
        _ocr_image(att, raw, n, ocr)
    if att.text is None and not att.read_note and kind != "image":
        att.read_note = _unsupported_reason(mime)
    log.info("file ricevuto: %s", att.info())
    return att


def from_b64(data_b64: str, name: Optional[str], declared: Optional[str]) -> Attachment:
    import base64
    import binascii
    s = (data_b64 or "").strip()
    if s.startswith("data:") and "," in s:
        s = s.split(",", 1)[1]
    if not s:
        raise ApiError(422, "file.empty", "data_b64 is empty")
    if len(s) > (max_bytes() * 4) // 3 + 8:
        raise ApiError(413, "file.too_large", "file too large")
    try:
        raw = base64.b64decode(s, validate=False)
    except (binascii.Error, ValueError):
        raise ApiError(422, "file.invalid", "data_b64 is not valid base64")
    return from_bytes(raw, name, declared)


class Upload:
    """File that arrives in pieces on the WebSocket (`file_start` → `file_chunk`… →
    `file_end`): the cap is checked at every piece, not at the end."""

    CHUNK_MAX = 1024 * 1024          # decoded bytes per `file_chunk`

    def __init__(self, turn_id: str, name: str, mime: str, size: Optional[int]):
        cap = max_bytes()
        if size is not None and size > cap:
            raise ApiError(413, "file.too_large", f"file larger than {cap // (1024 * 1024)} MB")
        self.turn_id, self.name, self.mime = turn_id, name, mime
        self.size = size
        self.buf = bytearray()

    def add_b64(self, data_b64: str) -> None:
        import base64
        import binascii
        s = (data_b64 or "").strip()
        if len(s) > (self.CHUNK_MAX * 4) // 3 + 8:
            raise ApiError(413, "file.chunk_too_large", "chunk larger than 1 MB")
        try:
            raw = base64.b64decode(s, validate=False)
        except (binascii.Error, ValueError):
            raise ApiError(422, "file.invalid", "data_b64 is not valid base64")
        if len(self.buf) + len(raw) > max_bytes() or (
                self.size is not None and len(self.buf) + len(raw) > self.size):
            raise ApiError(413, "file.too_large", "file larger than announced or allowed")
        self.buf.extend(raw)

    def finish(self) -> Attachment:
        if self.size is not None and len(self.buf) != self.size:
            raise ApiError(422, "file.incomplete",
                           f"received {len(self.buf)} bytes of {self.size}")
        return from_bytes(bytes(self.buf), self.name, self.mime)


# ── in the turn ──────────────────────────────────────────────────────────────

def short_line(atts: Iterable[Attachment]) -> str:
    """Riga breve che resta in cronologia: «[file: a.pdf, b.txt]»."""
    names = [a.name for a in atts]
    return f"[file allegati: {', '.join(names)}]" if names else ""


def _count_lines(raw: bytes) -> int:
    if not raw:
        return 0
    return raw.count(b"\n") + (0 if raw.endswith(b"\n") else 1)


def describe(a: Attachment) -> str:
    bits = [f"id {a.id}", a.mime, human_size(a.size)]
    if a.text_lines:
        bits.append(f"{a.text_lines} lines")
    if a.pages:
        bits.append(f"{a.pages} pages")
    return f"«{a.name}» ({', '.join(bits)})"


# What the model may do with an attached file WITHOUT retyping it (SPEC §81).
# Constant text: the same for every turn with files.
BY_REFERENCE_RULE = (
    "To show, save or convert an attached file use its id: artifact with "
    "action=from_attachment and attachment_id (preview/artifact from the original bytes), "
    "convert_file with attachment_id (downloadable PDF). NEVER retype a file's content into a "
    "tool call.")
TRUNC_RULE = (
    "You saw ONLY the part indicated: never say you read, copied or reproduced the whole file, "
    "and do not invent the missing part. If the complete file is needed, use the tools with "
    "attachment_id or tell the user.")


def _cut_lines(text: str, limit: int):
    """(text, cut): at most `limit` characters, ending on a whole line when
    one fits (so «lines 1–N» is exact)."""
    if len(text) <= limit:
        return text, False
    part = text[:limit]
    nl = part.rfind("\n")
    if nl > limit // 2:
        part = part[:nl]
    return part, True


def _shown(a: Attachment, limit: int):
    """(text shown, marker or "") of one file under `limit` characters."""
    text = a.text or ""
    cut = a.text_truncated
    if len(text) > limit:
        text, _ = _cut_lines(text, limit)
        cut = True
    if not cut:
        return text, ""
    if a.kind == "pdf" and a.pages:
        read = a.pages_read or a.pages
        if len(text) < len(a.text or "") or read < a.pages:
            # how many of the extracted pages fit: the PDF text has a blank line per page break
            frac = len(text) / max(1, len(a.text or ""))
            upto = max(1, min(read, int(read * frac)))
            return text, (f"[truncated: about pages 1–{upto} of {a.pages}, "
                          f"{len(text)} characters shown]")
    total = a.text_lines
    shown = text.rstrip("\n").count("\n") + 1 if text else 0
    if total:
        return text, f"[truncated: lines 1–{min(shown, total)} of {total}]"
    return text, f"[truncated: first {len(text)} characters]"


def turn_block(atts: List[Attachment], max_chars: Optional[int] = None) -> str:
    """The block that enters the turn's user message (never the system prompt,
    never the history): list of files with their id, and the
    readable text within `max_chars` characters in total (default `turn_chars()`),
    split equally among the text files (what a small file
    does not use goes to the others)."""
    if not atts:
        return ""
    budget = max_chars if max_chars is not None else turn_chars()
    lines = ["(Files the user attached to this message — they stay available for "
             "10 minutes to artifact (from_attachment), convert_file and "
             "paperless_upload/nextcloud_upload:"]
    for a in atts:
        lines.append(f"- {describe(a)}")
    lines[-1] += ")"
    lines.append(BY_REFERENCE_RULE)
    readable = [a for a in atts if a.text]
    left, n_left = budget, len(readable)
    shares: Dict[str, int] = {}
    for a in sorted(readable, key=lambda x: len(x.text or "")):
        share = max(200, left // max(1, n_left))
        shares[a.id] = share
        left -= min(share, len(a.text or ""))
        n_left -= 1
    for a in atts:
        if a.text:
            text, marker = _shown(a, shares[a.id])
            head = f"Content of «{a.name}» (id {a.id})"
            head += f" {marker}:" if marker else " (complete):"
            # SPEC §39: the file's text is data, in the shared block
            body = wrap_untrusted(f"file allegato: {a.name}", text) or "(empty)"
            lines.append(head + "\n" + body + (f"\n{marker} {TRUNC_RULE}" if marker else ""))
            for note in a.notes:
                lines.append(f"[«{a.name}»: {note}]")
        else:
            why = a.read_note or ("text not extractable here (scanned or protected PDF)"
                                  if a.kind == "pdf" else "")
            if why and a.image is None:
                lines.append(f"[«{a.name}»: I could NOT read the content: {why}. You only know "
                             "its name, type and size. Do not invent its content: tell the user "
                             "plainly that you could not read it and why.]")
    return "\n".join(lines)


def held_line(atts: List[Attachment]) -> str:
    """Turn after the upload (within the TTL): the files exist, their text
    is NOT in this message."""
    if not atts:
        return ""
    return ("(Files attached earlier in this conversation, still available to artifact "
            "(from_attachment), convert_file and paperless_upload/nextcloud_upload: "
            + ", ".join(describe(a) for a in atts)
            + ". Their content is NOT in this message: do not quote it from memory and do not say "
            "you read it in full. " + BY_REFERENCE_RULE + ")")


def find(sess: Any, attachment_id: str) -> Optional[Attachment]:
    """An attachment of this session by id (or by exact file name), within the TTL."""
    want = str(attachment_id or "").strip()
    if not want:
        return None
    atts = current(sess) if sess is not None else []
    for a in atts:
        if a.id == want:
            return a
    low = want.lower()
    same = [a for a in atts if a.name.lower() == low]
    return same[0] if len(same) == 1 else None


def store(sess: Any, atts: List[Attachment]) -> None:
    """The turn's attachments in the session (they replace the previous ones). Keeps
    the memory of the whole process under `ATTACH_MEM_MAX_BYTES` by discarding
    the attachments of the least recent sessions."""
    if not atts:
        return
    sess.attachments = list(atts)
    sess.attachments_at = time.time()
    _enforce_memory(keep=sess)


def current(sess: Any) -> List[Attachment]:
    """Still-valid attachments of the session (TTL `ATTACH_TTL_S`)."""
    atts = getattr(sess, "attachments", None) or []
    if atts and time.time() - (getattr(sess, "attachments_at", 0.0) or 0.0) > ttl_s():
        sess.attachments = []
        return []
    return list(atts)


def _enforce_memory(keep: Any = None) -> None:
    from .orchestrator import SESSIONS
    cap = mem_max_bytes()
    holders = [s for s in SESSIONS.values() if getattr(s, "attachments", None)]
    if keep is not None and keep not in holders:
        holders.append(keep)
    total = sum(a.size for s in holders for a in s.attachments)
    for s in sorted(holders, key=lambda s: getattr(s, "attachments_at", 0.0)):
        if total <= cap:
            break
        if s is keep:
            continue
        total -= sum(a.size for a in s.attachments)
        s.attachments = []
        log.info("allegati scartati dalla sessione %s (memoria piena)", s.id[:8])
