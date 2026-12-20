# SPDX-License-Identifier: MPL-2.0
"""File-type rules (supported extensions, size limits, exclusions) and the Markdown mirror of the corpus."""

import glob
import json
import logging
import mimetypes
import os
import re
from datetime import datetime
from urllib.parse import unquote

from ingest_core.config import INGEST_USER, MARKDOWN_DIR, MIN_DOC_CHARS
from ingest_core.private import makedirs_private, open_private
from ingest_core.text import _md5

log = logging.getLogger("ingest")

AUDIO_EXTS      = ('.mp3', '.m4a', '.wav', '.mpa', '.mpa4')

VIDEO_EXTS      = ('.mp4', '.mov')

MEDIA_EXTS      = AUDIO_EXTS + VIDEO_EXTS

MEDIA_MAX_SECONDS = int(os.getenv("MEDIA_MAX_SECONDS", "1800"))

VIDEO_FRAME_COUNT = int(os.getenv("VIDEO_FRAME_COUNT", "6"))

VIDEO_FRAME_INTERVAL_SECONDS = int(os.getenv("VIDEO_FRAME_INTERVAL_SECONDS", "30"))

MEDIA_TRANSCRIBE_TIMEOUT = int(os.getenv("MEDIA_TRANSCRIBE_TIMEOUT", "900"))

# PDF hybrid extraction
PDF_VISION_PROMPT     = "Free OCR."

PDF_VISION_MAX_PAGES  = 10

PDF_CHARS_PER_PAGE    = 100

# Image OCR
IMAGE_OCR_PROMPT = "Free OCR."

VIDEO_FRAME_PROMPT = (
    "These are sampled frames from a video. Extract any visible text and "
    "summarize the important visual content, people, places, events, and "
    "objects. Return concise notes only."
)

# All extensions handled by ingest_nextcloud
SUPPORTED_EXTS = (
    '.md', '.txt', '.csv', '.json', '.yaml', '.yml',
    '.pdf',
    '.docx', '.xlsx', '.xls', '.pptx', '.doc',
    '.html', '.htm', '.rtf', '.xml',
    '.ipynb', '.epub', '.eml', '.msg',
    '.pages', '.numbers', '.key',
    '.jpg', '.jpeg', '.png', '.webp', '.tiff',
    '.mp3', '.m4a', '.wav', '.mpa', '.mpa4', '.mp4', '.mov',
    # REMOVED '.zip' and '.tar' (and with them .tar.gz/.tgz, see _is_supported).
    # An archive is not a document: it is a container, and the ingest used to
    # open it and index EVERY file inside. The zip of an application, a bundle of
    # web themes or a website backup alone are worth tens of thousands of chunks
    # of licences, diagnostic JSON and source code, all of which dilutes semantic
    # search without answering any question. Whoever wants the contents of an
    # archive extracts it: then the files enter on their own.
)

# Size cap for ingest.
#
# Why two thresholds and not one. TABULAR formats explode into chunks linearly
# with bytes, and a dataset is not a personal document: a single CSV of public
# data downloaded out of curiosity can be worth hundreds of thousands of
# chunks, a third of the RAG. A PDF, on the other hand, can legitimately weigh
# a lot — a 200-page scan is a real document — so it deserves a much higher cap.
#
# Without this, 57% of the corpus was junk and every semantic search competed
# with movie reviews and Chromium licence notes.
DATA_EXTS      = ('.csv', '.json', '.xml', '.yaml', '.yml', '.html', '.htm', '.txt')

MAX_DATA_MB    = int(os.getenv("INGEST_MAX_DATA_MB", "10"))

MAX_DOC_MB     = int(os.getenv("INGEST_MAX_DOC_MB", "150"))

def _max_bytes_for(name: str) -> int:
    return (MAX_DATA_MB if _file_ext(name) in DATA_EXTS else MAX_DOC_MB) * 1024 * 1024

_skipped_big: list = []   # (name, bytes) of the files skipped in the current round

# Folders excluded from indexing.
#
# The size cap and the ban on archives are not enough: in a personal archive the
# junk tends to be CONCENTRATED in a few folders (a never-sorted download
# folder, downloaded exercises or manuals, themes and websites, unpacked macOS
# applications), and many of the files inside are small taken one by one. A few
# such folders can be worth an enormous fraction of the whole RAG.
#
# The comparison is on the lowercased, URL-decoded path, so "download%20to%20sort"
# and "Download To Sort" are equivalent. Substring, not prefix: the folder can
# be at any depth. Installation-specific folders are added with
# INGEST_EXCLUDED_PATHS (comma-separated; the value replaces the default list,
# so that one must be repeated too). A list of patterns must be validated against
# the REAL paths, not against what one imagines they are called: a typo in a
# folder name is enough to keep it in.
EXCLUDED_PATHS = tuple(
    p.strip().lower() for p in os.getenv(
        "INGEST_EXCLUDED_PATHS",
        ".app/contents/,/wp-content/,/public_html/,"
        "/node_modules/,/.git/,/venv/,/__pycache__/"
    ).split(",") if p.strip()
)

def _is_excluded_path(href: str) -> bool:
    p = unquote(href).lower()
    if not p.endswith('/'):
        p += '/'
    return any(x in p for x in EXCLUDED_PATHS)

# Exclusion by Nextcloud TAG.
#
# EXCLUDED_PATHS works but is a list that lives in here: to take a folder out of
# indexing you have to touch the server configuration. The tag flips the
# control — it is assigned from the Nextcloud client, on any folder, without
# going through here. The typical case: a website backup that ended up in
# Nextcloud, thousands of files almost all junk (thumbnails, plugin
# package.json, License.txt), which then keep the GPUs busy for hours during the
# weekly distill.
#
# The tag is NOT inherited in Nextcloud, but here it does not need to be: the
# walk is top-down and prunes the folder before descending into it, so tagging
# the root effectively excludes the whole subtree.
EXCLUDED_TAGS = tuple(
    t.strip().lower() for t in os.getenv("INGEST_EXCLUDED_TAGS", "nobrain").split(",")
    if t.strip()
)

_tagged_out: list = []    # paths pruned by the tag in the current round

def _block_tags(block: str) -> list:
    """The system-tag names (lower case) of one PROPFIND response block. Only inside <nc:system-tags> with status 200:
    a 404 propstat for `oc:system-tags` appears in the response anyway and means nothing."""
    m = re.search(r'<[^:]*:system-tags>(.*?)</[^:]*:system-tags>', block, re.DOTALL)
    if not m:
        return []
    return [n.strip().lower()
            for n in re.findall(r'<[^:]*:system-tag[^>]*>([^<]*)</[^:]*:system-tag>', m.group(1))]

def tags_excluded(names) -> bool:
    """`_has_excluded_tag` for tag NAMES already read from the parsed PROPFIND answer."""
    return bool(EXCLUDED_TAGS) and any(n in EXCLUDED_TAGS for n in names)

def _has_excluded_tag(block: str) -> bool:
    """True if the PROPFIND response carries one of the exclusion tags."""
    if not EXCLUDED_TAGS:
        return False
    return any(n in EXCLUDED_TAGS for n in _block_tags(block))

# `nodistill` (SPEC: memories from documents, B3): keep a document OUT OF THE DISTILLER ONLY. `nobrain` removes it from the
# RAG as well; `nodistill` leaves it searchable and just never turns it into memories or proposals (a folder of design
# exports, a university course full of quizzes). Same mechanics as the exclusion tag: assigned from the Nextcloud client
# on a folder or a file, a folder covers its whole subtree. Plus DISTILL_EXCLUDE_PATHS (server side, substring of the
# path) for whoever cannot tag. Applies to documents queued from now on AND, by path, to candidates already queued.
NODISTILL_TAGS = tuple(t.strip().lower() for t in os.getenv("INGEST_NODISTILL_TAGS", "nodistill").split(",") if t.strip())
_nodistill: set = set()      # hrefs (folders end with "/") tagged `nodistill` in the current Nextcloud round

def tags_nodistill(names) -> bool:
    return bool(NODISTILL_TAGS) and any(n in NODISTILL_TAGS for n in names)

def _has_nodistill_tag(block: str) -> bool:
    return bool(NODISTILL_TAGS) and any(n in NODISTILL_TAGS for n in _block_tags(block))

def mark_nodistill(href: str, is_dir: bool) -> None:
    p = unquote(href)
    _nodistill.add(p if not is_dir else p.rstrip('/') + '/')

def is_nodistill(path: str) -> bool:
    """True when the Nextcloud path is tagged `nodistill` itself or lies under a folder that is."""
    p = unquote(str(path or ""))
    return any(p == x or (x.endswith('/') and p.startswith(x)) for x in _nodistill)

def _is_too_big(name: str, size) -> bool:
    """True if the file must be skipped for size. size None = unknown, let it through."""
    try:
        size = int(size)
    except (TypeError, ValueError):
        return False
    return size > _max_bytes_for(name)

def _file_ext(name: str) -> str:
    """Return the canonical extension, handling .tar.gz as a unit."""
    n = name.lower()
    if n.endswith('.tar.gz'): return '.tar.gz'
    if n.endswith('.tgz'):    return '.tgz'
    return os.path.splitext(n)[1]

def _is_supported(name: str) -> bool:
    # 2026-09-02: dropped the `e in ('.tar.gz', '.tgz')` branch. Archives are no
    # longer supported — see the comment on SUPPORTED_EXTS. `_file_ext` still
    # recognises .tar.gz as a unit because it is needed elsewhere, but it no
    # longer passes here.
    return _file_ext(name) in SUPPORTED_EXTS

def _is_media(name: str) -> bool:
    return _file_ext(name) in MEDIA_EXTS

def _guess_mime(name: str, fallback: str = "application/octet-stream") -> str:
    return mimetypes.guess_type(name)[0] or fallback

# ── Markdown mirror ────────────────────────────────────────────────────────
# Every ingested document is also written as a .md file with YAML frontmatter
# under MARKDOWN_DIR/<source>/, so the whole knowledge base stays readable and
# greppable outside the vector DB.

def _safe_name(s: str) -> str:
    return re.sub(r'[^\w\-. ]', '_', s or '').strip()[:150] or "untitled"

def md_path(source: str, title: str, doc_id: str, user: str = "") -> str:
    # the primary user keeps the original markdown/<source>/ layout; others get
    # their own markdown/<user>/<source>/ subtree
    user = user or INGEST_USER
    base = os.path.join(MARKDOWN_DIR, source) if user == INGEST_USER \
        else os.path.join(MARKDOWN_DIR, user, source)
    # Title changes must not change the mirror identity: they otherwise look
    # like missing files and cause unnecessary RAG writes.
    return os.path.join(base, f"{_md5(str(doc_id))[:16]}.md")

def _legacy_md_paths(source: str, doc_id: str, user: str = "") -> list[str]:
    user = user or INGEST_USER
    base = os.path.join(MARKDOWN_DIR, source) if user == INGEST_USER else os.path.join(MARKDOWN_DIR, user, source)
    return glob.glob(os.path.join(base, f"*--{_md5(str(doc_id))[:8]}.md"))

def md_find_path(source: str, doc_id: str, user: str = "") -> str:
    canonical = md_path(source, "", doc_id, user)
    if os.path.exists(canonical):
        return canonical
    legacy = _legacy_md_paths(source, doc_id, user)
    return legacy[0] if legacy else ""

def md_exists(source: str, title: str, doc_id: str, user: str = "") -> bool:
    return bool(md_find_path(source, doc_id, user))

def write_markdown(text: str, source: str, title: str, doc_id: str,
                   content_hash: str, file_type: str = "text", user: str = ""):
    # `MIN_DOC_CHARS` and not 40: the Markdown mirror must accept everything the
    # RAG accepts, otherwise `md_exists` stays false forever for those documents
    # and the cycle reworks them every night without ever concluding anything.
    if not text or len(text.strip()) < MIN_DOC_CHARS:
        return
    user = user or INGEST_USER
    try:
        path = md_path(source, title, doc_id, user)
        makedirs_private(os.path.dirname(path), MARKDOWN_DIR)
        fm = ("---\n"
              f"title: {json.dumps(title)}\n"
              f"source: {source}\n"
              f"doc_id: {json.dumps(str(doc_id))}\n"
              f"file_type: {file_type}\n"
              f"user: {user}\n"
              f"content_hash: {content_hash}\n"
              f"exported: {datetime.now().isoformat()}\n"
              "---\n\n")
        with open_private(path, "w", encoding="utf-8") as f:
            f.write(fm + text.strip() + "\n")
        # One-way migration from the old title-based filenames.
        for old in _legacy_md_paths(source, doc_id, user):
            if old != path:
                os.unlink(old)
    except Exception as e:
        log.warning(f"markdown export failed '{title}': {e}")

def delete_markdown(source: str, doc_id: str, user: str = ""):
    """Empty `user` = all trees, which is the historical behaviour and remains
    correct for single-owner connectors.

    For a PER-USER connector it must be passed. The same doc_id can exist under
    two owners (same CalDAV UID on a shared calendar): one person's pruning round
    would also delete the other's mirror. The RAG does not have the problem,
    because `rag_delete_known_owners` already filters by owner; here the
    wildcard on `MARKDOWN_DIR/*/` introduces it. The damage repairs itself on
    the next cycle (`md_exists` fails and the document is rewritten), but in the
    meantime the Markdown mirror — the readable copy of the corpus — has a hole
    that nobody reports."""
    try:
        short = _md5(str(doc_id))[:8]
        canonical = _md5(str(doc_id))[:16] + ".md"
        if user:
            base = (os.path.join(MARKDOWN_DIR, source) if user == INGEST_USER
                    else os.path.join(MARKDOWN_DIR, user, source))
            patterns = (os.path.join(base, canonical),
                        os.path.join(base, f"*--{short}.md"))
        else:
            patterns = (os.path.join(MARKDOWN_DIR, source, canonical),
                        os.path.join(MARKDOWN_DIR, "*", source, canonical),
                        os.path.join(MARKDOWN_DIR, source, f"*--{short}.md"),
                        os.path.join(MARKDOWN_DIR, "*", source, f"*--{short}.md"))
        for pattern in patterns:
            for p in glob.glob(pattern):
                os.unlink(p)
    except Exception as e:
        log.warning(f"markdown delete failed '{doc_id}': {e}")
