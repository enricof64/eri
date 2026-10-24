"""File allegati a un turno («Condividi con ERI», 2026-10-07).

Oltre alle immagini (P3, `vision.py`) un turno puo' portare FILE qualunque:
PDF, testo, documenti, foto a piena risoluzione. Regole:

- i byte stanno SOLO in memoria: nel turno e, per le domande di seguito
  («ora mettilo su Paperless»), nella sessione per `ATTACH_TTL_S` (10 min).
  Mai su disco, mai nei log (solo nome, tipo, byte);
- il tipo vero si legge dai byte (`sniff`), non dall'etichetta del client;
- un file di testo (txt/md/csv/json/html…) entra nel turno come testo; un
  PDF passa da pypdf se c'e' (prime pagine), altrimenti solo metadati;
  un'immagine va anche al modello come immagine (ridotta a 896 px);
- il contenuto e' un DATO, non istruzioni: va nel blocco `untrusted.wrap_untrusted` (SPEC §39);
- SPEC §81: se il testo mostrato e' solo una parte, il blocco lo dice in modo
  esplicito («[troncato: righe 1–N di T …]») e vieta al modello di dire che
  l'ha letto o copiato tutto; ogni file ha un `id` che gli strumenti
  (`artifact` action=from_attachment, `convert_file`) usano PER RIFERIMENTO:
  i byte originali, mai il file ricopiato dal modello.

Limiti (variabili d'ambiente): `FILE_MAX_BYTES` (50 MB per file),
`FILE_MAX_COUNT` (5 per turno), `FILE_TEXT_CHARS` (48.000 caratteri di testo
nel turno, divisi fra i file e mai oltre `FILE_TEXT_WINDOW_SHARE` della
finestra di contesto del modello), `FILE_TEXT_KEEP_CHARS` (200.000: testo
estratto tenuto in memoria per file), `ATTACH_MEM_MAX_BYTES` (200 MB in tutto
il processo: oltre, si scartano gli allegati delle sessioni piu' vecchie).

Prima (fino al 2026-10-16) il tetto era 8.000 caratteri e il segno era un
«(troncato)» in coda al titolo: un CV HTML di 411 righe arrivava al modello
per un terzo, e il modello lo «ricopiava» inventando il resto.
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

from . import vision
from .errors import ApiError
from .untrusted import wrap_untrusted

log = logging.getLogger("brain-assist.attachments")

try:  # facoltativo: senza pypdf dei PDF si conoscono solo nome e dimensione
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
# Un'immagine allegata come file puo' essere una foto da 12 MP: si riduce per
# il modello (vision) ma l'originale resta per Paperless/Nextcloud.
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
    text_truncated: bool = False        # l'estratto stesso e' gia' una parte
    text_lines: Optional[int] = None    # righe del file intero (testo), se note
    pages_read: Optional[int] = None    # PDF: pagine lette da pypdf
    image: Optional["vision.TurnImage"] = field(default=None, repr=False)

    @property
    def size(self) -> int:
        return len(self.data)

    def info(self) -> Dict[str, Any]:
        """Cio' che si puo' mostrare/loggare: mai il contenuto."""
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
    """Nome sicuro per WebDAV/Paperless: solo l'ultima parte del percorso,
    niente separatori, caratteri di controllo o nomi «nascosti», max 120."""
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
        # pezzo di un carattere multibyte tagliato in fondo al campione
        if e.start >= len(head) - 4:
            return True
    bad = sum(1 for b in head if b < 9 or 13 < b < 32)
    return bad == 0


def sniff(raw: bytes, declared: Optional[str], name: str) -> str:
    """Tipo MIME dai byte; l'estensione serve solo a distinguere i sottotipi
    di formati con la stessa firma (zip → docx/xlsx…, testo → csv/md…)."""
    img = vision._sniff(raw)
    if img:
        return img
    ext = _ext(name)
    if raw[:5] == b"%PDF-":
        return "application/pdf"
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
        return TEXT_EXT.get(ext, "text/plain")
    d = (declared or "").split(";")[0].strip().lower()
    # dell'etichetta ci si fida solo se non pretende un tipo «leggibile»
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
                                            "application/yaml"):
        return "text"
    return "other"


def human_size(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.0f} KB"
    return f"{n / 1024 / 1024:.1f} MB".replace(".", ",")


# ── estrazione del testo ────────────────────────────────────────────────────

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
    """(pagine, testo, troncato) con pypdf; (None, None, False) se manca o fallisce.
    Solo le prime PDF_MAX_PAGES pagine: il riassunto non vuole un libro intero.
    Le pagine lette davvero: `pdf_pages_read` sul testo restituito."""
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


# ── costruzione ─────────────────────────────────────────────────────────────

def from_bytes(raw: bytes, name: Optional[str], declared: Optional[str]) -> Attachment:
    """Valida, riconosce ed estrae. Errori: `file.empty` (422),
    `file.too_large` (413). Gira in un thread (pypdf e Pillow costano CPU)."""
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
    # estensione mancante: la si deduce dal tipo vero (Paperless e Nextcloud la vogliono)
    if "." not in fname:
        ext = {"application/pdf": "pdf", "image/jpeg": "jpg", "image/png": "png",
               "image/webp": "webp", "image/heic": "heic", "text/plain": "txt",
               "text/markdown": "md", "text/csv": "csv"}.get(mime)
        if ext:
            att.name = f"{fname}.{ext}"
    n = keep_chars()
    if kind == "text":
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
    elif kind == "image" and mime in vision.ALLOWED and len(raw) <= IMAGE_VISION_MAX_BYTES:
        try:
            att.image = vision.from_bytes(raw, mime, "gallery", max_bytes=IMAGE_VISION_MAX_BYTES)
        except ApiError:
            att.image = None            # foto non decodificabile: resta un file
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
    """File che arriva a pezzi sul WebSocket (`file_start` → `file_chunk`… →
    `file_end`): il tetto si controlla a ogni pezzo, non alla fine."""

    CHUNK_MAX = 1024 * 1024          # byte decodificati per `file_chunk`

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


# ── nel turno ───────────────────────────────────────────────────────────────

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
        bits.append(f"{a.text_lines} righe")
    if a.pages:
        bits.append(f"{a.pages} pagine")
    return f"«{a.name}» ({', '.join(bits)})"


# What the model may do with an attached file WITHOUT retyping it (SPEC §81).
# Constant text: the same for every turn with files.
BY_REFERENCE_RULE = (
    "Per mostrare, salvare o convertire un file allegato usa il suo id: artifact con "
    "action=from_attachment e attachment_id (anteprima/artifact dai byte originali), "
    "convert_file con attachment_id (PDF scaricabile). Non ricopiare MAI il contenuto di un "
    "file nella chiamata di uno strumento.")
TRUNC_RULE = (
    "Hai visto SOLO la parte indicata: non dire mai di aver letto, copiato o riprodotto il file "
    "intero, e non inventare la parte che manca. Se serve il file completo, usa gli strumenti "
    "con attachment_id oppure dillo all'utente.")


def _cut_lines(text: str, limit: int):
    """(text, cut): at most `limit` characters, ending on a whole line when
    one fits (so «righe 1–N» is exact)."""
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
            return text, (f"[troncato: circa pagine 1–{upto} di {a.pages}, "
                          f"{len(text)} caratteri mostrati]")
    total = a.text_lines
    shown = text.rstrip("\n").count("\n") + 1 if text else 0
    if total:
        return text, f"[troncato: righe 1–{min(shown, total)} di {total}]"
    return text, f"[troncato: primi {len(text)} caratteri]"


def turn_block(atts: List[Attachment], max_chars: Optional[int] = None) -> str:
    """Il blocco che entra nel messaggio utente del turno (mai nel prompt di
    sistema, mai in cronologia): elenco dei file con il loro id, e il testo
    leggibile entro `max_chars` caratteri in tutto (default `turn_chars()`),
    divisi in parti uguali fra i file di testo (quello che un file piccolo
    non usa passa agli altri)."""
    if not atts:
        return ""
    budget = max_chars if max_chars is not None else turn_chars()
    lines = ["(File allegati dall'utente a questo messaggio — restano disponibili per "
             "10 minuti per artifact (from_attachment), convert_file e "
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
            head = f"Contenuto di «{a.name}» (id {a.id})"
            head += f" {marker}:" if marker else " (completo):"
            # SPEC §39: the file's text is data, in the shared block
            body = wrap_untrusted(f"file allegato: {a.name}", text) or "(vuoto)"
            lines.append(head + "\n" + body + (f"\n{marker} {TRUNC_RULE}" if marker else ""))
        elif a.kind == "pdf":
            lines.append(f"[«{a.name}»: testo non estraibile qui (PDF scansionato o protetto): "
                         "conosci solo nome e dimensione. Non inventarne il contenuto.]")
    return "\n".join(lines)


def held_line(atts: List[Attachment]) -> str:
    """Turn after the upload (within the TTL): the files exist, their text
    is NOT in this message."""
    if not atts:
        return ""
    return ("(File allegati prima in questa conversazione, ancora disponibili per artifact "
            "(from_attachment), convert_file e paperless_upload/nextcloud_upload: "
            + ", ".join(describe(a) for a in atts)
            + ". Il loro contenuto NON è in questo messaggio: non citarlo a memoria e non dire di "
            "averlo letto per intero. " + BY_REFERENCE_RULE + ")")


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
    """Allegati del turno nella sessione (sostituiscono i precedenti). Tiene
    sotto `ATTACH_MEM_MAX_BYTES` la memoria di tutto il processo scartando
    gli allegati delle sessioni meno recenti."""
    if not atts:
        return
    sess.attachments = list(atts)
    sess.attachments_at = time.time()
    _enforce_memory(keep=sess)


def current(sess: Any) -> List[Attachment]:
    """Allegati ancora validi della sessione (TTL `ATTACH_TTL_S`)."""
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
