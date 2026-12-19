# SPDX-License-Identifier: MPL-2.0
"""Text helpers: date normalisation, sanitising text for Postgres `jsonb`, hashing."""

import codecs
import hashlib
import logging
import re
from datetime import datetime

from ingest_core.config import PLACEHOLDERS

log = logging.getLogger("ingest")

def _siyuan_date(v) -> str:
    """SiYuan uses YYYYMMDDHHMMSS -> '2026-07-28'.

    This is the wiki page's last-modified date. For a page that describes a
    stable fact ("the home oven is a Bosch HBG634") it is not the date on which
    the fact became true, but it is the only temporal evidence available and is
    still better than the ingest timestamp. It is only a fallback: if the text
    contains a date of its own, that one wins.
    """
    v = str(v or "").strip()
    if len(v) < 8 or not v[:8].isdigit():
        return ""
    try:
        return datetime.strptime(v[:8], "%Y%m%d").date().isoformat()
    except ValueError:
        return ""

def _http_date_to_iso(v: str) -> str:
    """WebDAV returns RFC 1123: 'Mon, 26 Jul 2026 20:12:16 GMT' -> '2026-07-26'.

    It is not the date on which the fact became true, it is the file's LAST
    MODIFIED date: a document from 2016 uploaded yesterday will report yesterday.
    It is still strictly better than the ingest timestamp, which carries no
    information, and is used only as a fallback when the text has no date of its own.
    """
    v = (v or "").strip()
    if not v:
        return ""
    for fmt in ("%a, %d %b %Y %H:%M:%S %Z", "%a, %d %b %Y %H:%M:%S GMT"):
        try:
            return datetime.strptime(v, fmt).date().isoformat()
        except ValueError:
            continue
    return ""

def _iso_day(v) -> str:
    """'YYYY-MM-DD' from an ISO date or date-time, or '' if unusable.

    Mirrors eri-rag-api's `normalize_doc_date` (same 1900-2100 sanity window)
    so eri-brain-ingest never SENDS a `doc_date` the server would 422 on — it is
    cheaper and safer to drop a bad value here than to let the server reject
    the whole ingest request for a date field nobody asked for. Never invents
    a date: anything it cannot parse comes back empty, same as absent.
    """
    if v is None:
        return ""
    s = str(v).strip()
    if not s:
        return ""
    try:
        from datetime import date as _date
        d = _date.fromisoformat(s[:10])
    except ValueError:
        return ""
    if not 1900 <= d.year <= 2100:
        return ""
    return d.isoformat()

def _doc_date(source_date) -> str:
    """Normalise a document's own date to YYYY-MM-DD, or '' if unusable.

    Fallback for valid_from when the document states no date for the fact itself.
    It is weaker evidence than the document's content — a payslip scanned late
    dates the memory to the scan-era, not the pay period — but it is strictly
    better than the ingestion timestamp, which carries no information at all.
    """
    if not source_date:
        return ""
    s = str(source_date).strip()
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", s)
    if not m:
        return ""
    try:
        datetime.strptime(m.group(0), "%Y-%m-%d")
    except ValueError:
        return ""
    return m.group(0)

# ── Helpers ────────────────────────────────────────────────────────────────

def is_configured(*values):
    return all(v and v not in PLACEHOLDERS for v in values)

def _md5(text: str) -> str:
    return hashlib.md5(text.encode()).hexdigest()

def md5_utf8_ignore_file(path: str, chunk: int = 1 << 20) -> str:
    """`_md5(open(path, 'rb').read().decode(errors='ignore'))`, computed in 1 MiB steps.

    It is the content_hash of every non-media Nextcloud file (the identity of 520k indexed chunks): it must be
    bit-identical to the whole-file formula, and it is (golden vectors T1, every chunk boundary). An incremental
    UTF-8 decoder with errors='ignore' carries a sequence split across two chunks to the next one and drops the
    same invalid bytes the one-shot decode drops; UTF-8 encoding of the pieces concatenates to the encoding of the
    whole. What it saves: the whole file as bytes AND as str in the resident process (up to 150 MB each)."""
    dec = codecs.getincrementaldecoder("utf-8")("ignore")
    h = hashlib.md5()
    with open(path, "rb") as f:
        while True:
            block = f.read(chunk)
            if not block:
                break
            h.update(dec.decode(block).encode())
    h.update(dec.decode(b"", final=True).encode())
    return h.hexdigest()

# Characters that Postgres cannot fit into `jsonb`, and those that make no sense
# inside an indexed document.
#
# The NUL byte is the ONLY Unicode character `jsonb` cannot represent:
# `json.dumps` serialises it correctly as the sequence `\u0000`, the JSON string
# is valid, but the cast to `jsonb` rejects it with `unsupported Unicode escape
# sequence`. Along with it I strip lone surrogates (U+D800..U+DFFF), which come
# from decodes with `errors='surrogateescape'`/`ignore` on badly encoded files
# and which `jsonb` rejects in exactly the same way.
#
# The typical case: some PDFs (course material, scanned books) contain NULs in
# the text extracted by pymupdf. The INSERT into `ingest_jobs` failed on every
# cycle, and failed BEFORE the job row existed: so the `attempts >= 8 -> failed`
# backoff never kicked in, `ingest_jobs` showed 0 failed and 0 queued,
# `ingest_source_status.nextcloud` said `complete` with an empty `last_error`
# and Healthchecks stayed green. Endless retry, no document indexed, no visible
# trace: silent data loss.
#
# Why I do NOT strip more: the temptation would be to force everything to ASCII
# or remove every "odd" character. That would corrupt the corpus — accents,
# ideograms, mathematical symbols and emoji are legitimate text and `jsonb`
# represents them without trouble, so they stay. I limit myself to the C0
# controls, which carry no information in a document, and keep `\t`, `\n`, `\r`
# because they are the structure of the text. `\x0b` and `\x0c` (form feed, the
# page break some PDF extractors really emit) I do not delete: I convert them to
# `\n`, because there a line break does exist and throwing it away would glue the
# end of one page to the start of the next, creating non-existent sentences in
# the chunks.
_JSONB_HOSTILE_RE = re.compile(r"[\x00-\x08\x0e-\x1f\x7f\ud800-\udfff]")

def scrub_text(value: str, where: str = "") -> str:
    """Make a string representable in `jsonb` without impoverishing its content.

    Call it on the *prepared* text, not around the INSERT: a try/except on the
    INSERT would hide the document instead of saving it, which is exactly how
    this defect stayed invisible for two cycles.
    """
    if not isinstance(value, str) or not value:
        return value
    cleaned = _JSONB_HOSTILE_RE.sub("", value.replace("\x0b", "\n").replace("\x0c", "\n"))
    if len(cleaned) != len(value) and where:
        # Not an error, but worth saying: a document that loses characters here
        # is the same one that previously never entered the queue at all.
        log.info(f"scrub: '{where}' — rimossi {len(value) - len(cleaned)} caratteri di controllo non rappresentabili in jsonb")
    return cleaned

def scrub_json(value):
    """Same sanitising, applied recursively to an already-built payload.

    Needed on the branches where the text is not the only field coming from
    outside (titles taken from the file name, OCR metadata): a NUL in any leaf
    of the JSON is enough to make the whole INSERT fail.
    """
    if isinstance(value, str):
        return scrub_text(value)
    if isinstance(value, dict):
        return {scrub_text(k) if isinstance(k, str) else k: scrub_json(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [scrub_json(v) for v in value]
    return value
