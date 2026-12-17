# SPDX-License-Identifier: MPL-2.0
"""Text extraction from document formats (PDF, Office, HTML, e-mail, ebooks, images through OCR)."""

import asyncio
import email
import io
import json
import logging
import os
import re
import tempfile
from email import policy as email_policy

import httpx

from ingest_core.config import OCR_METADATA, OCR_PROXY_URL, PDF_PAGES
from ingest_core.limits import MAX_SHEET_CELLS, MAX_SHEET_CHARS, ExtractionLimit, check_zip
from ingest_core.procs import run_bounded
from ingest_core.files import PDF_CHARS_PER_PAGE, PDF_VISION_MAX_PAGES, _file_ext

log = logging.getLogger("ingest")

#: Cap on the text taken from a LibreOffice conversion (a hostile .doc can expand a lot).
LO_MAX_OUTPUT_CHARS = 20_000_000

# ── PDF extraction (PDFium text + vision fallback) ──────────────────────────
#
# Text and page images come from extractors/pdf.py: PDFium (pypdfium2) with a
# per-page pdfminer.six fallback, no AGPL code in the image. Benchmark against
# the pymupdf this replaced: docs/benchmarks/pdf-epub-msg.md.

async def extract_pdf(pdf_bytes: bytes, fname: str = "") -> str:
    try:
        from extractors import pdf as pdfx
        from extractors.ocr_image import shrink as ocr_shrink
        pages_text = pdfx.page_texts(pdf_bytes)
        page_count = len(pages_text)
        full_text  = "\n".join(pages_text).strip()
        avg_chars  = len(full_text) / max(page_count, 1)

        if avg_chars >= PDF_CHARS_PER_PAGE:
            log.info(f"extract: '{fname}' → {pdfx.engine_name()} ({avg_chars:.0f} chars/page)")
            PDF_PAGES.set([(i + 1, t) for i, t in enumerate(pages_text)])
            return full_text

        if not OCR_PROXY_URL:
            log.warning(f"extract: '{fname}' has no text layer and OCR is off (OCR_PROXY_URL is not set): skipping")
            return ""
        log.info(f"extract: '{fname}' → vision-fallback (sparse {avg_chars:.0f} chars/page)")
        pages_to_do = min(page_count, PDF_VISION_MAX_PAGES)
        extracted   = []
        ocr_pages = []
        numbers = []
        with pdfx.PdfPages(pdf_bytes) as doc:
            async with httpx.AsyncClient(timeout=300) as c:
                for i in range(pages_to_do):
                    png = doc.render_png(i, dpi=150)
                    # a very large page (a poster, a drawing) is capped like a
                    # photo; an A4 at 150 dpi (1240×1754) is never touched
                    png, _ = ocr_shrink(png)
                    try:
                        # ocr-proxy owns prompt + bbox/preamble cleanup (POST /ocr)
                        r = await c.post(f"{OCR_PROXY_URL}/ocr",
                            headers={"X-Filename": f"page-{i+1}.png"},
                            content=png)
                        r.raise_for_status()
                        result = r.json()
                        page_text = (result.get("text") or "").strip()
                        if page_text:
                            extracted.append(page_text)
                            ocr_pages.append(result)
                            numbers.append(i + 1)
                    except Exception as e:
                        log.warning(f"PDF '{fname}' page {i+1} vision error: {e}")

        if extracted:
            confidences = [float(page.get("ocr_confidence") or 0.0) for page in ocr_pages]
            minima = [float(page.get("ocr_min_confidence") or 0.0) for page in ocr_pages]
            OCR_METADATA.set({"ocr_engine": ocr_pages[0].get("ocr_engine", "pp-ocrv6-medium-openvino"), "ocr_confidence": round(sum(confidences) / len(confidences), 4) if confidences else 0.0, "ocr_min_confidence": round(min(minima), 4) if minima else 0.0, "ocr_pages": len(ocr_pages)})
            log.info(f"extract: '{fname}' → paddle-ocr ({len(extracted)}/{pages_to_do} pages ok)")
            PDF_PAGES.set(list(zip(numbers, extracted)))
            return "\n\n".join(extracted)

        log.warning(f"extract: '{fname}' → both PDF text and vision failed, skipping")
        return ""
    except Exception as e:
        log.warning(f"extract_pdf failed '{fname}': {e}")
        return ""

# ── Sync extractors ────────────────────────────────────────────────────────

def _extract_docx(data: bytes) -> str:
    check_zip(data, "docx")
    import docx
    doc   = docx.Document(io.BytesIO(data))
    parts = [p.text for p in doc.paragraphs if p.text.strip()]
    for tbl in doc.tables:
        for row in tbl.rows:
            row_txt = '\t'.join(c.text for c in row.cells if c.text.strip())
            if row_txt:
                parts.append(row_txt)
    return '\n'.join(parts)

def _extract_xlsx(data: bytes) -> str:
    check_zip(data, "xlsx")
    import openpyxl
    wb    = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    parts = []
    cells = chars = 0
    try:
        for name in wb.sheetnames:
            ws = wb[name]
            # The <dimension> tag is attacker-controlled: a 50 KB file can declare
            # A1:XFD1048576 and read_only mode then pads 17 billion empty cells.
            # Forget it: dimensions follow the cells that really exist.
            ws.reset_dimensions()
            parts.append(f"[Sheet: {name}]")
            for row in ws.iter_rows(values_only=True):
                cells += len(row)
                if cells > MAX_SHEET_CELLS:
                    raise ExtractionLimit(f"xlsx: more than {MAX_SHEET_CELLS} cells")
                row_txt = '\t'.join(str(v) for v in row if v is not None)
                if row_txt.strip():
                    chars += len(row_txt)
                    if chars > MAX_SHEET_CHARS:
                        raise ExtractionLimit(f"xlsx: more than {MAX_SHEET_CHARS} characters of text")
                    parts.append(row_txt)
    finally:
        wb.close()
    return '\n'.join(parts)

def _extract_xls(data: bytes) -> str:
    import xlrd
    wb    = xlrd.open_workbook(file_contents=data)
    parts = []
    cells = chars = 0
    for name in wb.sheet_names():
        ws = wb.sheet_by_name(name)
        parts.append(f"[Sheet: {name}]")
        cells += ws.nrows * ws.ncols
        if cells > MAX_SHEET_CELLS:
            raise ExtractionLimit(f"xls: more than {MAX_SHEET_CELLS} cells")
        for i in range(ws.nrows):
            row_txt = '\t'.join(str(ws.cell_value(i, j)) for j in range(ws.ncols))
            if row_txt.strip():
                chars += len(row_txt)
                if chars > MAX_SHEET_CHARS:
                    raise ExtractionLimit(f"xls: more than {MAX_SHEET_CHARS} characters of text")
                parts.append(row_txt)
    return '\n'.join(parts)

def _extract_pptx(data: bytes) -> str:
    check_zip(data, "pptx")
    from pptx import Presentation
    prs   = Presentation(io.BytesIO(data))
    parts = []
    for slide in prs.slides:
        for shape in slide.shapes:
            if shape.has_text_frame:
                for para in shape.text_frame.paragraphs:
                    t = para.text.strip()
                    if t:
                        parts.append(t)
    return '\n'.join(parts)

def _extract_html(data: bytes) -> str:
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(data, 'html.parser')
    for tag in soup(['script', 'style']):
        tag.decompose()
    return soup.get_text(separator='\n').strip()

def _extract_xml(data: bytes) -> str:
    import xml.etree.ElementTree as ET
    try:
        root  = ET.fromstring(data)
        texts = [t.strip() for t in root.itertext() if t.strip()]
        return '\n'.join(texts)
    except ET.ParseError:
        return re.sub(r'<[^>]+>', ' ', data.decode(errors='ignore')).strip()

def _extract_rtf(data: bytes) -> str:
    from striprtf.striprtf import rtf_to_text
    return rtf_to_text(data.decode(errors='ignore')).strip()

def _extract_ipynb(data: bytes) -> str:
    nb    = json.loads(data)
    parts = []
    for cell in nb.get('cells', []):
        src = ''.join(cell.get('source', []))
        if not src.strip():
            continue
        if cell.get('cell_type') == 'markdown':
            parts.append(src)
        elif cell.get('cell_type') == 'code':
            parts.append(f"```\n{src}\n```")
    return '\n\n'.join(parts)

def _extract_epub(data: bytes) -> str:
    # zipfile + OPF spine + BeautifulSoup (extractors/epub.py); was ebooklib (AGPL).
    from extractors.epub import epub_text
    return epub_text(data)

def _extract_eml(data: bytes) -> str:
    msg   = email.message_from_bytes(data, policy=email_policy.default)
    parts = [
        f"Subject: {msg.get('Subject', '')}",
        f"From: {msg.get('From', '')}",
        f"To: {msg.get('To', '')}",
    ]
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_type() == 'text/plain':
                try:
                    parts.append(part.get_payload(decode=True).decode(errors='ignore'))
                except Exception:
                    pass
    else:
        try:
            parts.append(msg.get_payload(decode=True).decode(errors='ignore'))
        except Exception:
            pass
    return '\n'.join(parts).strip()

def _extract_msg(data: bytes) -> str:
    # olefile (extractors/msg.py); extract-msg (GPL) only if installed and chosen.
    from extractors.msg import msg_text
    return msg_text(data)

# ── Async extractors ───────────────────────────────────────────────────────

#: Extensions LibreOffice is asked to open. The file name itself is NEVER used on disk.
_LO_EXTS = frozenset({'.doc', '.pages', '.numbers', '.key'})


async def _extract_libreoffice(data: bytes, fname: str) -> str:
    """Convert a legacy/Apple office file to text with a throw-away LibreOffice.

    `fname` comes from a remote system (Nextcloud path, Paperless title) and is untrusted:
    it is only used to pick an extension from an allowlist, the file on disk is always
    `<tmpdir>/input<ext>`. (Before, `os.path.join(tmpdir, fname)` let `../x` or an
    absolute `/etc/x` write the document anywhere, and a name starting with `-` reached
    soffice as an option.) The profile is private to the call, the command is killed with
    its whole process group on timeout and the output file name is fixed.
    """
    ext = os.path.splitext(os.path.basename(str(fname)).lower())[1]
    if ext not in _LO_EXTS:
        log.warning("LibreOffice: extension %r not allowed, skipping %r", ext, os.path.basename(str(fname))[:80])
        return ""
    with tempfile.TemporaryDirectory(prefix="lo-") as tmpdir:
        infile = os.path.join(tmpdir, f"input{ext}")
        outdir = os.path.join(tmpdir, "out")
        os.makedirs(outdir)
        with open(infile, 'wb') as f:
            f.write(data)
        profile = "file://" + os.path.join(tmpdir, "profile")
        try:
            # infile is absolute (starts with "/"), so it can never be read as an option
            returncode, _out, _err = await run_bounded([
                'libreoffice', f'-env:UserInstallation={profile}',
                '--headless', '--norestore', '--nolockcheck', '--nodefault',
                '--convert-to', 'txt:Text', '--outdir', outdir, infile,
            ], timeout=30)
        except asyncio.TimeoutError:
            log.warning(f"LibreOffice timeout for '{fname}' (process group killed)")
            return ""
        except FileNotFoundError:
            log.warning(f"LibreOffice not found, skipping '{fname}'")
            return ""
        outfile = os.path.join(outdir, 'input.txt')
        if os.path.exists(outfile):
            with open(outfile, 'r', errors='ignore') as f:
                return f.read(LO_MAX_OUTPUT_CHARS).strip()
        log.warning(f"LibreOffice produced no output for '{fname}' (exit {returncode})")
        return ""

async def _extract_image_ocr(data: bytes, fname: str) -> str:
    if not OCR_PROXY_URL:
        log.warning(f"image OCR is off (OCR_PROXY_URL is not set): '{fname}' is indexed without text")
        return ""
    # the proxy treats unknown extensions as plain text — force a known image ext
    if _file_ext(fname) not in {'.jpg', '.jpeg', '.png', '.webp', '.tif', '.tiff'}:
        fname = f"{fname}.jpg"
    # OCR_MAX_SIDE: a phone photo is capped before it reaches paddle-ocr
    # (memory and time; benchmark in docs/benchmarks/ocr-max-side.md)
    from extractors.ocr_image import shrink as ocr_shrink
    data, resized = ocr_shrink(data)
    if resized:
        log.info("OCR image shrunk %dx%d -> %dx%d", *resized)
    try:
        async with httpx.AsyncClient(timeout=180) as c:
            # ocr-proxy owns prompt + bbox/preamble cleanup (POST /ocr)
            r = await c.post(f"{OCR_PROXY_URL}/ocr",
                headers={"X-Filename": fname},
                content=data)
            r.raise_for_status()
            result = r.json()
            OCR_METADATA.set({"ocr_engine": result.get("ocr_engine", "pp-ocrv6-medium-openvino"), "ocr_confidence": float(result.get("ocr_confidence") or 0.0), "ocr_min_confidence": float(result.get("ocr_min_confidence") or 0.0), "ocr_pages": 1})
            return (result.get("text") or "").strip()
    except Exception as e:
        log.warning(f"Image OCR failed for '{fname}': {e}")
        return ""
