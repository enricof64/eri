# SPDX-License-Identifier: AGPL-3.0-only
"""Dispatch of a file to the right extractor, including archives (zip/tar) that recurse into it."""

import hashlib
import io
import logging
import os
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
from ingest_core.text import scrub_text

log = logging.getLogger("ingest")

async def _extract_archive_members(tmpdir: str) -> str:
    """Recursively extract text from all supported files in a directory."""
    parts = []
    for root, _, files in os.walk(tmpdir):
        for fn in sorted(files):
            if not _is_supported(fn):
                continue
            fpath = os.path.join(root, fn)
            with open(fpath, 'rb') as f:
                fdata = f.read()
            if len(fdata) < 500:
                continue
            text = await extract_text(fdata, fn)
            if text:
                parts.append(f"[{fn}]\n{text}")
    return '\n\n'.join(parts)

async def _extract_zip(data: bytes, fname: str) -> str:
    with tempfile.TemporaryDirectory() as tmpdir:
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                zf.extractall(tmpdir)
        except Exception as e:
            log.warning(f"ZIP extract failed for '{fname}': {e}")
            return ""
        return await _extract_archive_members(tmpdir)

async def _extract_tar(data: bytes, fname: str) -> str:
    with tempfile.TemporaryDirectory() as tmpdir:
        try:
            with tarfile.open(fileobj=io.BytesIO(data)) as tf:
                tf.extractall(tmpdir)
        except Exception as e:
            log.warning(f"TAR extract failed for '{fname}': {e}")
            return ""
        return await _extract_archive_members(tmpdir)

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
