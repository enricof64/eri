# SPDX-License-Identifier: MPL-2.0
"""SPEC §939: in-app preview of the common documents, drawn into the artifact card (the PDF case is §938).

One entry per kind, chosen from the sniffed MIME and the file name of the version:

| kind | files | how it is shown |
|---|---|---|
| `pdf` | PDF | §938: rasterised pages |
| `office` | doc docx odt rtf, ppt pptx odp, xls ods | LibreOffice (Gotenberg, `convert_file`'s engine) -> PDF -> §938 pages |
| `sheet` | xlsx, csv | native HTML tables with sheet tabs (no JavaScript), capped; if an xlsx holds no cached values, the PDF route |
| `image` | jpeg png webp gif svg (heic: the stored preview) | the picture itself, original bytes when small enough |
| `text` | txt md json yaml, code, logs (never html/xml) | the text as source, capped |

Anything else keeps the plain file card. No client change: everything is an inline `data:` image or static markup, so the CSP and the
WebView policy (§18.3) are untouched. The bytes are an artifact version's: they passed the attachment gate when they entered the
conversation; nothing here reads a file or a URL. A failure never raises: the plain card plus a one-line reason.
"""
from __future__ import annotations

import asyncio
import base64
import csv
import hashlib
import html as _html
import io
import logging
import os
import threading
import time
import zipfile
from collections import OrderedDict
from typing import Any, Dict, Optional, Tuple

from . import pdf_preview

log = logging.getLogger("assist.doc_preview")

OFFICE_EXT = frozenset({"doc", "docx", "odt", "rtf", "ppt", "pptx", "odp", "xls", "ods"})
IMAGE_MIMES = {"image/jpeg", "image/png", "image/webp", "image/gif", "image/svg+xml"}
# html, xhtml and xml are ACTIVE text (attachment_files.ACTIVE_TEXT, §867): such a file is a download, never drawn here
TEXT_EXT = frozenset({"txt", "md", "markdown", "json", "yaml", "yml", "log", "ini", "toml", "py", "js", "ts", "kt", "java",
                      "c", "h", "cpp", "go", "rs", "sh", "sql", "css", "tex", "rst", "conf", "cfg", "env"})
ACTIVE_EXT = frozenset({"html", "htm", "xhtml", "xml"})


def _num(name: str, default: float, lo: float, hi: float) -> float:
    try:
        v = float(os.getenv(name, "") or default)
    except ValueError:
        return default
    return min(max(v, lo), hi)


def settings() -> Dict[str, Any]:
    return {"image_bytes": int(_num("ARTIFACT_PREVIEW_IMAGE_MAX_BYTES", 8_000_000, 100_000, 40_000_000)),
            "image_px": int(_num("ARTIFACT_PREVIEW_IMAGE_MAX_PX", 2400, 400, 8000)),
            "text_chars": int(_num("ARTIFACT_PREVIEW_TEXT_MAX_CHARS", 200_000, 1_000, 5_000_000)),
            "sheets": int(_num("ARTIFACT_PREVIEW_SHEET_MAX_SHEETS", 20, 1, 100)),
            "rows": int(_num("ARTIFACT_PREVIEW_SHEET_MAX_ROWS", 500, 10, 20_000)),
            "cols": int(_num("ARTIFACT_PREVIEW_SHEET_MAX_COLS", 30, 2, 200)),
            "cell_chars": int(_num("ARTIFACT_PREVIEW_SHEET_CELL_CHARS", 120, 20, 2_000)),
            "sheet_time_s": _num("ARTIFACT_PREVIEW_SHEET_TIMEOUT_S", 15, 1, 120),
            "convert_s": _num("ARTIFACT_PREVIEW_CONVERT_TIMEOUT_S", 45, 5, 300),
            "convert_cache": int(_num("ARTIFACT_PREVIEW_CONVERT_CACHE_MB", 64, 1, 1024)) * 1024 * 1024,
            "convert_input": int(_num("ARTIFACT_PREVIEW_CONVERT_MAX_INPUT_MB", 25, 1, 200)) * 1024 * 1024}


def _ext(name: str) -> str:
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def kind_of(type_: str, filename: str, mime: str) -> Optional[str]:
    """pdf | office | sheet | image | text | None (plain card). `mime` was sniffed from the bytes when the file was sent."""
    ext, mime = _ext(filename or ""), (mime or "").lower()
    if type_ == "pdf" or mime == "application/pdf":
        return "pdf"
    if type_ == "xlsx" or ext in ("xlsx", "csv") or mime == "text/csv":
        return "sheet"
    if type_ in ("docx", "pptx") or ext in OFFICE_EXT:
        return "office"
    if mime in IMAGE_MIMES or ext in ("jpg", "jpeg", "png", "webp", "gif", "svg", "heic", "heif"):
        return "image"
    if ext in ACTIVE_EXT or mime in ("text/html", "text/xml", "application/xml", "application/xhtml+xml"):
        return None
    if mime.startswith("text/") or mime in ("application/json", "application/yaml") or ext in TEXT_EXT:
        return "text"
    return None


# ── LibreOffice conversion (async: Gotenberg is reached by the server's shared HTTP client) ──────────────────────────
class _ConvCache:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.ok: "OrderedDict[str, bytes]" = OrderedDict()
        self.size = 0
        self.bad: Dict[str, Tuple[float, str]] = {}          # failures are remembered for a minute only (a timeout may be transient)

    def get(self, key: str) -> Tuple[Optional[bytes], Optional[str]]:
        with self.lock:
            if key in self.ok:
                self.ok.move_to_end(key)
                return self.ok[key], None
            b = self.bad.get(key)
            if b and time.monotonic() - b[0] < 60:
                return None, b[1]
        return None, None

    def put(self, key: str, pdf: bytes, cap: int) -> None:
        if len(pdf) > cap:
            return
        with self.lock:
            old = self.ok.pop(key, None)
            if old is not None:
                self.size -= len(old)
            self.ok[key] = pdf
            self.size += len(pdf)
            while self.size > cap and self.ok:
                _k, v = self.ok.popitem(last=False)
                self.size -= len(v)

    def fail(self, key: str, reason: str) -> None:
        with self.lock:
            self.bad[key] = (time.monotonic(), reason)
            if len(self.bad) > 256:
                self.bad.pop(next(iter(self.bad)))


_conv = _ConvCache()


def clear_cache() -> None:
    with _conv.lock:
        _conv.ok.clear()
        _conv.bad.clear()
        _conv.size = 0


async def prepare(version: Dict[str, Any]) -> Dict[str, Any]:
    """Async step before `render.document`: an `office` file (and an xls/ods sheet) is converted to PDF here, and the PDF is put in
    the returned copy of the version as `_pdf` (or `_pdf_reason`). Everything else is returned unchanged. Never raises."""
    type_ = str(version.get("type") or "")
    data = version.get("data")
    if data is None or type_ not in ("docx", "xlsx", "pptx", "file"):
        return version
    name = str(version.get("filename") or version.get("title") or "")
    kind = kind_of(type_, name, str(version.get("mime") or ""))
    ext = _ext(name) or {"docx": "docx", "xlsx": "xlsx", "pptx": "pptx"}.get(type_, "")
    if kind == "sheet" and ext in ("xlsx", "csv"):
        # native table (reads best on a phone). Parsed here, off the loop, and kept for `body`; an xlsx that holds no cached
        # values (written by a library that never calculated it) or that cannot be parsed goes the PDF way: LibreOffice recalculates.
        sheets = await asyncio.to_thread(_sheets, version)
        if sheets is not None and any(r for sh in sheets if sh[2] >= 0 for r in sh[1]):
            out = dict(version)
            out["_sheets"] = sheets
            return out
        if ext == "csv":
            return version
    elif kind not in ("office", "sheet"):
        return version
    return await _convert(version, bytes(data), ext)


async def _convert(version: Dict[str, Any], data: bytes, ext: str) -> Dict[str, Any]:
    from ..convert import engine
    cfg = settings()
    out = dict(version)
    if not engine.enabled():
        out["_pdf_reason"] = "unavailable"
        return out
    if len(data) > cfg["convert_input"]:
        out["_pdf_reason"] = "too_large"
        return out
    key = hashlib.sha256(data).hexdigest()
    pdf, why = _conv.get(key)
    if pdf is None and why is None:
        try:
            pdf = await asyncio.wait_for(
                engine.office_to_pdf("document." + (ext if ext.isalnum() and len(ext) <= 5 else "bin"), data,
                                     timeout=cfg["convert_s"]), cfg["convert_s"] + 30)
            _conv.put(key, pdf, cfg["convert_cache"])
        except asyncio.TimeoutError:
            why = "too_slow"
            _conv.fail(key, why)
        except Exception as e:  # noqa: BLE001 — ConvertError and anything else: the card, never an error
            msg = str(e)
            why = "too_slow" if "within" in msg else "unreadable" if "refused" in msg else "unavailable"
            log.info("doc preview: conversion failed (%s)", why)
            _conv.fail(key, why)
    if pdf is not None:
        out["_pdf"] = pdf
    else:
        out["_pdf_reason"] = why or "unavailable"
    return out


# ── texts of the notes (it/en/fr, like PDF_HINT) ─────────────────────────────────────────────────────────────────────
NOTES = {
    "text_cut": {"it": "Mostrati i primi {n} caratteri di {total}: scarica il file per leggerlo tutto.",
                 "en": "Showing the first {n} characters of {total}: download the file to read all of it.",
                 "fr": "Les {n} premiers caractères sur {total} : téléchargez le fichier pour tout lire."},
    "rows_cut": {"it": "Prime {n} righe di {total}.", "en": "First {n} rows of {total}.", "fr": "{n} premières lignes sur {total}."},
    "sheets_cut": {"it": "Mostrati {n} fogli su {total}.", "en": "Showing {n} sheets of {total}.", "fr": "{n} feuilles sur {total}."},
    "cols_cut": {"it": "Prime {n} colonne.", "en": "First {n} columns.", "fr": "{n} premières colonnes."},
    "empty_sheet": {"it": "Foglio vuoto.", "en": "Empty sheet.", "fr": "Feuille vide."},
    "image_big": {"it": "Immagine ridotta per l'anteprima: scarica il file per l'originale.",
                  "en": "Image reduced for the preview: download the file for the original.",
                  "fr": "Image réduite pour l'aperçu : téléchargez le fichier pour l'original."},
    "no_image": {"it": "Anteprima non disponibile: l'immagine non si può leggere.", "en": "No preview: the image cannot be read.",
                 "fr": "Aperçu indisponible : l'image est illisible."},
    "no_sheet": {"it": "Anteprima non disponibile: il foglio non si può leggere.", "en": "No preview: the spreadsheet cannot be read.",
                 "fr": "Aperçu indisponible : la feuille est illisible."},
}


def note(key: str, lang: str, **kw: Any) -> str:
    d = NOTES[key]
    return d.get(lang, d["en"]).format(**kw)


DOC_CSS = """
.view{max-width:1000px;margin:0 auto 24px}
.view img.big{display:block;width:100%;height:auto;margin:0 auto;background:#fff;border:1px solid var(--line);border-radius:4px}
.view .note{color:var(--muted);font-size:13px;margin:8px 0}
.view pre{background:var(--code);padding:12px 14px;border-radius:8px;overflow:auto;white-space:pre-wrap;word-break:break-word;
font:13px/1.5 ui-monospace,SFMono-Regular,Menlo,monospace;margin:0}
.sh{position:relative}.sh>input{position:absolute;opacity:0;pointer-events:none}
.sh .tabs{display:flex;gap:6px;overflow-x:auto;padding:0 0 8px}
.sh .tabs label{flex:none;padding:6px 12px;border:1px solid var(--line);border-radius:999px;font-size:13px;white-space:nowrap}
.sh .panel{display:none;overflow:auto;max-height:78vh;border:1px solid var(--line);border-radius:8px}
.sh table{border-collapse:collapse;font-size:13px;min-width:100%}
.sh th,.sh td{border:1px solid var(--line);padding:4px 8px;text-align:left;vertical-align:top;white-space:pre-wrap;
word-break:break-word;max-width:260px}
.sh tr:first-child td{font-weight:600;background:var(--code);position:sticky;top:0}
.sh td.n{text-align:right;font-variant-numeric:tabular-nums}
"""


# ── image ─────────────────────────────────────────────────────────────────────────────────────────────────────────────
def _image(version: Dict[str, Any], lang: str) -> Tuple[str, str]:
    """(html, reason). Original bytes when they are a browser image and small; else a bounded re-encode (EXIF rotation applied)."""
    cfg = settings()
    data = bytes(version.get("data") or b"")
    mime = str(version.get("mime") or "").lower()
    if not data:
        return "", ""
    if mime == "image/svg+xml" or data[:512].lstrip().startswith((b"<svg", b"<?xml")) and b"<svg" in data[:4096]:
        # drawn in an <img>: no script runs, no resource loads (the same way the `svg` artifact type is shown)
        if len(data) > 1_500_000:
            return "", note("no_image", lang)
        return _img("image/svg+xml", data, lang), ""
    sig = {b"\xff\xd8\xff": "image/jpeg", b"\x89PNG": "image/png", b"GIF8": "image/gif"}
    real = next((m for s, m in sig.items() if data.startswith(s)), "image/webp" if data[:4] == b"RIFF" and data[8:12] == b"WEBP" else "")
    if real and len(data) <= cfg["image_bytes"]:
        return _img(real, data, lang), ""              # untouched: no recompression, EXIF orientation honoured by the WebView
    try:
        from PIL import Image, ImageOps
        with Image.open(io.BytesIO(data)) as im:
            if im.size[0] * im.size[1] > 80_000_000:
                return "", note("no_image", lang)
            im.seek(0)
            im = ImageOps.exif_transpose(im) or im
            im.thumbnail((cfg["image_px"], cfg["image_px"]))
            out = io.BytesIO()
            if "A" in im.getbands() or im.mode == "P":
                im.convert("RGBA").save(out, "PNG", optimize=True)
                m = "image/png"
            else:
                im.convert("RGB").save(out, "JPEG", quality=85)
                m = "image/jpeg"
        h = _img(m, out.getvalue(), lang)
        return h + f'<p class="note">{_html.escape(note("image_big", lang))}</p>', ""
    except Exception:  # noqa: BLE001 — HEIC without a decoder, a broken file
        raw, pm = version.get("preview"), str(version.get("preview_mime") or "")
        if raw and pm in ("image/jpeg", "image/png"):   # the source's own rendering made when the file was sent (§867)
            return _img(pm, bytes(raw), lang), ""
        return "", note("no_image", lang)


def _img(mime: str, data: bytes, lang: str) -> str:
    return f'<img class="big" alt="" src="data:{mime};base64,{base64.b64encode(data).decode("ascii")}">'


# ── text ──────────────────────────────────────────────────────────────────────────────────────────────────────────────
def _text(version: Dict[str, Any], lang: str) -> str:
    cfg = settings()
    data = bytes(version.get("data") or b"")
    if not data or b"\x00" in data[:4096]:
        return ""
    s = data.decode("utf-8", "replace")
    total = len(s)
    cut = total > cfg["text_chars"]
    s = s[:cfg["text_chars"]]
    h = f"<pre>{_html.escape(s)}</pre>"
    if cut:
        h += f'<p class="note">{_html.escape(note("text_cut", lang, n=cfg["text_chars"], total=total))}</p>'
    return h


# ── spreadsheets ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _cell(v: Any, cap: int) -> Tuple[str, bool]:
    """(text, is_number). Escaped later; cut at `cap` characters with an ellipsis."""
    if v is None:
        return "", False
    num = isinstance(v, (int, float)) and not isinstance(v, bool)
    if hasattr(v, "isoformat"):
        try:
            v = v.date().isoformat() if getattr(v, "hour", 1) == 0 and getattr(v, "minute", 1) == 0 and hasattr(v, "date") else v.isoformat()
        except Exception:  # noqa: BLE001
            v = str(v)
    s = ("%g" % v if isinstance(v, float) and abs(v) < 1e15 else str(v)) if num or isinstance(v, float) else str(v)
    return (s[:cap] + "…" if len(s) > cap else s), num


def _grid(rows_iter: Any, cfg: Dict[str, Any], deadline: float) -> Tuple[list, int, bool]:
    """([[ (text, num), ...], ...] capped, rows seen, cut by columns)."""
    out, seen, colcut = [], 0, False
    for row in rows_iter:
        seen += 1
        if len(out) < cfg["rows"]:
            r = list(row)
            while r and r[-1] in (None, ""):
                r.pop()
            if len(r) > cfg["cols"]:
                r, colcut = r[:cfg["cols"]], True
            out.append([_cell(v, cfg["cell_chars"]) for v in r])
        if seen > cfg["rows"] + 100_000 or time.monotonic() > deadline:
            seen = max(seen, cfg["rows"] + 1)          # keep reading only to count, but never past the budget
            break
    return out, seen, colcut


def _sheets(version: Dict[str, Any]) -> Optional[list]:
    """[(name, grid, rows_seen, colcut)] or None when it cannot be read."""
    cfg = settings()
    data = bytes(version.get("data") or b"")
    name = str(version.get("filename") or version.get("title") or "")
    deadline = time.monotonic() + cfg["sheet_time_s"]
    if _ext(name) == "csv" or str(version.get("mime") or "") == "text/csv":
        txt = data[:20_000_000].decode("utf-8-sig", "replace")
        try:
            dialect = csv.Sniffer().sniff(txt[:8192], delimiters=",;\t|")
        except csv.Error:
            dialect = csv.excel
        g, n, cc = _grid(csv.reader(io.StringIO(txt), dialect), cfg, deadline)
        return [("CSV", g, n, cc)]
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
        if sum(i.file_size for i in zf.infolist()) > 200 * 1024 * 1024 or len(zf.infolist()) > 5000:
            return None                                  # a zip bomb: no parse
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        res = []
        try:
            for ws in wb.worksheets[:cfg["sheets"]]:
                if getattr(ws, "sheet_state", "visible") != "visible":
                    continue
                g, n, cc = _grid(ws.iter_rows(values_only=True), cfg, deadline)
                res.append((ws.title, g, n, cc))
            total_sheets = len(wb.worksheets)
        finally:
            wb.close()
        return [(*r,) for r in res] + ([("", [], -total_sheets, False)] if total_sheets > cfg["sheets"] else [])
    except Exception:  # noqa: BLE001
        return None


def _sheet_html(sheets: list, lang: str) -> str:
    more = [s for s in sheets if s[2] < 0]
    sheets = [s for s in sheets if s[2] >= 0]
    n = len(sheets)
    inputs, tabs, panels = [], [], []
    for i, (title, grid, seen, colcut) in enumerate(sheets):
        inputs.append(f'<input type="radio" name="sh" id="sh{i}"{" checked" if i == 0 else ""}>')
        tabs.append(f'<label for="sh{i}">{_html.escape(str(title)[:40])}</label>')
        if not grid:
            body = f'<p class="note">{_html.escape(note("empty_sheet", lang))}</p>'
        else:
            trs = "".join("<tr>" + "".join(f'<td class="n">{_html.escape(t)}</td>' if num else f"<td>{_html.escape(t)}</td>"
                                           for t, num in r) + "</tr>" for r in grid)
            body = f"<table>{trs}</table>"
        notes = ""
        if seen > len(grid):
            notes += _html.escape(note("rows_cut", lang, n=len(grid), total=f"{seen:,}" if seen < 100_000 else "100,000+")) + " "
        if colcut:
            notes += _html.escape(note("cols_cut", lang, n=settings()["cols"]))
        panels.append(f'<div class="panel" id="p{i}">{body}</div>' + (f'<p class="note">{notes}</p>' if notes else ""))
    # the note of a panel must show only with its panel: wrap each in one div so the radio rule can hide the pair
    wrapped = []
    for i, p in enumerate(panels):
        wrapped.append(f'<div class="pp" id="w{i}">{p}</div>')
    show = "".join(f"#sh{i}:checked~.panels #w{i}{{display:block}}" for i in range(n))
    style = f"<style>.sh .pp{{display:none}}.sh .pp .panel{{display:block}}{show}"
    style += "".join(f"#sh{i}:checked~.tabs label[for=sh{i}]{{background:var(--accent);color:var(--bg);border-color:var(--accent)}}"
                     for i in range(n)) + "</style>"
    tail = ""
    if more:
        tail = f'<p class="note">{_html.escape(note("sheets_cut", lang, n=n, total=-more[0][2]))}</p>'
    return (f'<div class="sh">{style}{"".join(inputs)}<div class="tabs">{"".join(tabs)}</div>'
            f'<div class="panels">{"".join(wrapped)}</div>{tail}</div>')


# ── the entry used by render.document ────────────────────────────────────────────────────────────────────────────────
def body(version: Dict[str, Any], lang: str) -> Tuple[str, str, str, bool]:
    """(html under the card, extra css, one-line reason, replaces_the_card_thumbnail). Empty html + reason = the plain card.
    Never raises."""
    try:
        return _body(version, lang)
    except Exception:  # noqa: BLE001
        log.warning("doc preview failed", exc_info=True)
        return "", "", pdf_preview.reason_text("unreadable", lang), False


def _pdf(pdf: Optional[bytes], lang: str, reason: str = "") -> Tuple[str, str, str, bool]:
    if pdf is None:
        return "", "", pdf_preview.reason_text(reason, lang) if reason and reason != "off" else "", False
    res = pdf_preview.preview(pdf)
    if res.pages:
        return pdf_preview.pages_html(res, lang), pdf_preview.PREVIEW_CSS, "", True
    return "", "", pdf_preview.reason_text(res.reason or "", lang) if res.reason != "off" else "", False


def _body(version: Dict[str, Any], lang: str) -> Tuple[str, str, str, bool]:
    type_ = str(version.get("type") or "")
    data = version.get("data")
    if data is None:
        return "", "", "", False
    name = str(version.get("filename") or version.get("title") or "")
    kind = kind_of(type_, name, str(version.get("mime") or ""))
    if kind == "pdf":
        return _pdf(bytes(data), lang)
    if kind == "office":
        return _pdf(version.get("_pdf"), lang, str(version.get("_pdf_reason") or ""))
    if kind == "sheet":
        if "_pdf" in version or "_pdf_reason" in version:                   # xls/ods, or the fallback of `prepare`
            return _pdf(version.get("_pdf"), lang, str(version.get("_pdf_reason") or ""))
        sheets = version.get("_sheets")
        if sheets is None:                                                  # render.document called without `prepare`
            sheets = _sheets(version)
        if not sheets or not any(r for s in sheets if s[2] >= 0 for r in s[1]):
            return "", "", note("no_sheet", lang), False
        return f'<div class="view">{_sheet_html(sheets, lang)}</div>', DOC_CSS, "", True
    if kind == "image":
        h, why = _image(version, lang)
        return (f'<div class="view">{h}</div>', DOC_CSS, "", True) if h else ("", "", why, False)
    if kind == "text":
        h = _text(version, lang)
        return (f'<div class="view">{h}</div>', DOC_CSS, "", True) if h else ("", "", "", False)
    return "", "", "", False
