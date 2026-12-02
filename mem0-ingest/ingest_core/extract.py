# SPDX-License-Identifier: AGPL-3.0-only
"""Dispatch of a file to the right extractor, including archives (zip/tar) that recurse into it."""

import hashlib
import io
import logging
import os
import re
import stat
import tarfile
import tempfile
import zipfile

import httpx

from ingest_core.config import OCR_METADATA, PDF_PAGES
from ingest_core.extract_docs import (
    _extract_docx,
    _extract_eml,
    _extract_epub,
    _extract_html,
    _extract_image_ocr,
    _extract_ipynb,
    _extract_libreoffice,
    _extract_msg,
    _extract_pptx,
    _extract_rtf,
    _extract_xls,
    _extract_xlsx,
    _extract_xml,
    extract_pdf,
)
from ingest_core.files import _is_supported
from ingest_core.limits import ExtractionLimit, check_zip, read_member
from ingest_core.text import scrub_text

log = logging.getLogger("ingest")

# ── Archives ──────────────────────────────────────────────────────────────
#
# Nothing is ever extracted to disk: members are read into memory, bounded, and handed to
# `extract_text` under their BASENAME. So there is no path to escape (`../`, absolute
# names, backslashes), no symlink/hardlink/device to follow (they are skipped) and the
# decompressed size is capped by what is actually read, not by what the header claims.
# (Before: `zf.extractall(tmpdir)` / `tf.extractall(tmpdir)` with no check at all.)
# `.zip`/`.tar` are not in SUPPORTED_EXTS for the connectors; this stays for any caller
# that hands `extract_text` an archive anyway.

ARCHIVE_MAX_MEMBERS = 500            # entries looked at (skipped ones included)
ARCHIVE_MAX_MEMBER_BYTES = 50 * 1024 * 1024
ARCHIVE_MAX_TOTAL_BYTES = 100 * 1024 * 1024   # bytes read or declared, whole archive
ARCHIVE_MAX_RATIO = 200              # declared uncompressed / archive size, above ARCHIVE_RATIO_FLOOR
ARCHIVE_RATIO_FLOOR = 16 * 1024 * 1024


def _safe_member_name(name: str) -> str | None:
    """Basename of a member, or None when the NAME is hostile (absolute, `..`, NUL, backslash path)."""
    if not name or "\x00" in name or name.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", name):
        return None
    parts = name.replace("\\", "/").split("/")
    if ".." in parts:
        return None
    base = parts[-1]
    return base or None   # a trailing "/" is a directory entry


async def _extract_members(members) -> str:
    """Text of the supported files in `members`, an iterable of (basename, bytes)."""
    parts = []
    for fn, fdata in members:
        if not _is_supported(fn) or len(fdata) < 500:
            continue
        text = await extract_text(fdata, fn)
        if text:
            parts.append(f"[{fn}]\n{text}")
    return '\n\n'.join(parts)


def _zip_members(data: bytes, fname: str):
    infos = check_zip(data, f"zip '{fname}'")
    if len(infos) > ARCHIVE_MAX_MEMBERS:
        raise ExtractionLimit(f"zip '{fname}': {len(infos)} entries > {ARCHIVE_MAX_MEMBERS}")
    if sum(i.file_size for i in infos) > ARCHIVE_MAX_TOTAL_BYTES:
        raise ExtractionLimit(f"zip '{fname}': declares more than {ARCHIVE_MAX_TOTAL_BYTES} bytes")
    read_total = 0
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        for info in infos:
            if info.is_dir() or info.flag_bits & 0x1:        # directory / encrypted
                continue
            if stat.S_ISLNK(info.external_attr >> 16):       # symlink stored in the zip
                log.warning(f"zip '{fname}': symlink member {info.filename!r} skipped")
                continue
            base = _safe_member_name(info.filename)
            if base is None:
                log.warning(f"zip '{fname}': hostile member name {info.filename!r} skipped")
                continue
            if not _is_supported(base) or info.file_size > ARCHIVE_MAX_MEMBER_BYTES:
                continue
            buf = read_member(zf, info, ARCHIVE_MAX_MEMBER_BYTES)
            read_total += len(buf)
            if read_total > ARCHIVE_MAX_TOTAL_BYTES:
                raise ExtractionLimit(f"zip '{fname}': more than {ARCHIVE_MAX_TOTAL_BYTES} bytes read")
            yield base, buf


def _tar_members(data: bytes, fname: str):
    declared = read_total = 0
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as tf:
        for n, member in enumerate(tf):                      # sequential: nothing is extracted
            if n >= ARCHIVE_MAX_MEMBERS:
                raise ExtractionLimit(f"tar '{fname}': more than {ARCHIVE_MAX_MEMBERS} entries")
            declared += max(member.size, 0)
            if declared > ARCHIVE_MAX_TOTAL_BYTES or (
                    declared > ARCHIVE_RATIO_FLOOR and declared > ARCHIVE_MAX_RATIO * max(len(data), 1)):
                raise ExtractionLimit(f"tar '{fname}': declares {declared} bytes, over the bound")
            if not member.isreg():                           # dirs, symlinks, hardlinks, devices, fifos
                if not member.isdir():
                    log.warning(f"tar '{fname}': non-regular member {member.name!r} skipped")
                continue
            base = _safe_member_name(member.name)
            if base is None:
                log.warning(f"tar '{fname}': hostile member name {member.name!r} skipped")
                continue
            if not _is_supported(base) or member.size > ARCHIVE_MAX_MEMBER_BYTES:
                continue
            f = tf.extractfile(member)
            if f is None:
                continue
            buf = f.read(ARCHIVE_MAX_MEMBER_BYTES + 1)
            if len(buf) > ARCHIVE_MAX_MEMBER_BYTES:
                raise ExtractionLimit(f"tar '{fname}': member {member.name!r} over the size bound")
            read_total += len(buf)
            if read_total > ARCHIVE_MAX_TOTAL_BYTES:
                raise ExtractionLimit(f"tar '{fname}': more than {ARCHIVE_MAX_TOTAL_BYTES} bytes read")
            yield base, buf


async def _extract_zip(data: bytes, fname: str) -> str:
    try:
        members = list(_zip_members(data, fname))
    except Exception as e:
        log.warning(f"ZIP extract failed for '{fname}': {e}")
        return ""
    return await _extract_members(members)

async def _extract_tar(data: bytes, fname: str) -> str:
    try:
        members = list(_tar_members(data, fname))
    except Exception as e:
        log.warning(f"TAR extract failed for '{fname}': {e}")
        return ""
    return await _extract_members(members)

async def _download_to_temp(c: httpx.AsyncClient, file_url: str, suffix: str) -> tuple[str, int, str, int]:
    fd, tmp_path = tempfile.mkstemp(suffix=suffix)
    os.close(fd)
    digest = hashlib.md5()
    total = 0
    status = 0
    try:
        async with c.stream('GET', file_url) as r:
            status = r.status_code
            if status != 200:
                return tmp_path, total, digest.hexdigest(), status
            with open(tmp_path, 'wb') as f:
                async for chunk in r.aiter_bytes():
                    if not chunk:
                        continue
                    total += len(chunk)
                    digest.update(chunk)
                    f.write(chunk)
        return tmp_path, total, digest.hexdigest(), status
    except Exception:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise

# ── Dispatcher ─────────────────────────────────────────────────────────────

async def extract_text(data: bytes, fname: str) -> str:
    """Route file bytes to the right extractor, and return the scrubbed text.

    The scrubbing lives here and not only in `rag_ingest` because callers ALSO derive the
    content_hash and the Markdown mirror from this text: if the NUL were removed only at
    enqueue time, the hash and the .md file would be computed on a different text from
    the one that gets indexed, and every cycle would see the document as changed.
    Scrubbing upstream makes the three copies coincide.
    """
    text = scrub_text(await _extract_text_raw(data, fname), fname)
    if not fname.lower().endswith('.pdf'):
        # an archive's member PDF must not lend its pages to the archive
        PDF_PAGES.set([])
    return text

async def _extract_text_raw(data: bytes, fname: str) -> str:
    """Route file bytes to the right extractor. Returns plain text or ''."""
    OCR_METADATA.set({})
    PDF_PAGES.set([])
    fn = fname.lower()
    try:
        # Plain text — read directly
        if fn.endswith(('.md', '.txt', '.csv', '.json', '.yaml', '.yml')):
            log.info(f"extract: '{fname}' → plain-text")
            return data.decode(errors='ignore').strip()

        if fn.endswith('.pdf'):
            return await extract_pdf(data, fname)

        if fn.endswith(('.html', '.htm')):
            log.info(f"extract: '{fname}' → html")
            return _extract_html(data)

        if fn.endswith('.xml'):
            log.info(f"extract: '{fname}' → xml")
            return _extract_xml(data)

        if fn.endswith('.rtf'):
            log.info(f"extract: '{fname}' → rtf")
            return _extract_rtf(data)

        if fn.endswith('.docx'):
            log.info(f"extract: '{fname}' → docx")
            return _extract_docx(data)

        if fn.endswith('.xlsx'):
            log.info(f"extract: '{fname}' → xlsx")
            return _extract_xlsx(data)

        if fn.endswith('.xls'):
            log.info(f"extract: '{fname}' → xls")
            return _extract_xls(data)

        if fn.endswith('.pptx'):
            log.info(f"extract: '{fname}' → pptx")
            return _extract_pptx(data)

        if fn.endswith('.doc'):
            log.info(f"extract: '{fname}' → libreoffice/doc")
            return await _extract_libreoffice(data, fname)

        if fn.endswith(('.pages', '.numbers', '.key')):
            log.info(f"extract: '{fname}' → libreoffice/apple")
            return await _extract_libreoffice(data, fname)

        if fn.endswith('.ipynb'):
            log.info(f"extract: '{fname}' → ipynb")
            return _extract_ipynb(data)

        if fn.endswith('.epub'):
            log.info(f"extract: '{fname}' → epub")
            return _extract_epub(data)

        if fn.endswith('.eml'):
            log.info(f"extract: '{fname}' → eml")
            return _extract_eml(data)

        if fn.endswith('.msg'):
            log.info(f"extract: '{fname}' → msg")
            return _extract_msg(data)

        if fn.endswith(('.jpg', '.jpeg', '.png', '.webp', '.tiff')):
            log.info(f"extract: '{fname}' → vision-ocr")
            return await _extract_image_ocr(data, fname)

        if fn.endswith('.zip'):
            log.info(f"extract: '{fname}' → zip")
            return await _extract_zip(data, fname)

        if fn.endswith(('.tar', '.tar.gz', '.tgz')):
            log.info(f"extract: '{fname}' → tar")
            return await _extract_tar(data, fname)

    except Exception as e:
        log.warning(f"extract_text error for '{fname}': {e}")
    return ""
