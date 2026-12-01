# SPDX-License-Identifier: AGPL-3.0-only
"""Pure builders of .docx / .xlsx / .pptx from a compact spec (SPEC §435).

No I/O, no network: bytes in memory. The spec is DATA written by the model
(possibly from untrusted text it was shown): nothing in it is ever executed or
fetched. The only active content a spreadsheet can carry is a formula, so
formulas that reach outside the workbook (external links, web/DDE functions)
are refused. Every failure raises `OfficeInvalid`, a message for the MODEL with
what failed, the probable cause and one action.
"""
from __future__ import annotations

import io
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

FORMATS = ("docx", "xlsx", "pptx")
AUTHOR = "ERI"

_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


class OfficeInvalid(ValueError):
    """A message for the MODEL (it can fix the call)."""


def limits() -> Dict[str, int]:
    import os

    def env(name: str, default: int) -> int:
        try:
            return max(1, int(os.getenv(name, str(default))))
        except ValueError:
            return default
    return {"max_chars": env("OFFICE_MAX_CHARS", 200_000),
            "max_sheets": env("OFFICE_MAX_SHEETS", 20),
            "max_cells": env("OFFICE_MAX_CELLS", 100_000),
            "max_slides": env("OFFICE_MAX_SLIDES", 60),
            "max_bullets": 30,
            "max_table_rows": 500}


def _s(v: Any) -> str:
    return _CTRL.sub("", str(v if v is not None else ""))


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


# ── docx ────────────────────────────────────────────────────────────────────
_INLINE = re.compile(r"(\*\*[^*\n]+\*\*|__[^_\n]+__|\*[^*\s][^*\n]*\*|`[^`\n]+`)")
_HEAD = re.compile(r"^(#{1,4})\s+(.*\S)\s*$")
_BULLET = re.compile(r"^(\s*)[-*+]\s+(.*)$")
_NUMBER = re.compile(r"^(\s*)\d{1,3}[.)]\s+(.*)$")
_ROW = re.compile(r"^\s*\|.*\|\s*$")
_SEP = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")


def _runs(par: Any, text: str) -> None:
    for part in _INLINE.split(text):
        if not part:
            continue
        if part.startswith(("**", "__")) and part.endswith(part[:2]) and len(part) > 4:
            par.add_run(part[2:-2]).bold = True
        elif part.startswith("`") and part.endswith("`") and len(part) > 2:
            r = par.add_run(part[1:-1])
            r.font.name = "Consolas"
        elif part.startswith("*") and part.endswith("*") and len(part) > 2:
            par.add_run(part[1:-1]).italic = True
        else:
            par.add_run(part)


def _cells(line: str) -> List[str]:
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|"):
        line = line[:-1]
    return [c.strip() for c in line.split("|")]


def build_docx(title: str, markdown: str) -> bytes:
    from docx import Document

    lim = limits()
    text = _s(markdown).replace("\r\n", "\n").strip()
    if not text:
        raise OfficeInvalid("docx needs `markdown` (the document body) and it is empty: "
                            "pass the full text of the document in `markdown`.")
    if len(text) > lim["max_chars"]:
        raise OfficeInvalid(f"the document is {len(text)} characters, over the limit "
                            f"({lim['max_chars']}): shorten it or split it into several files.")
    doc = Document()
    now = _now()
    cp = doc.core_properties
    cp.title, cp.author, cp.created, cp.modified, cp.last_modified_by = title, AUTHOR, now, now, AUTHOR
    if title:
        doc.add_heading(title, level=0)
    lines = text.split("\n")
    i, para_buf = 0, []

    def flush() -> None:
        if para_buf:
            _runs(doc.add_paragraph(), " ".join(x.strip() for x in para_buf))
            para_buf.clear()

    def style(base: str, indent: str) -> str:
        lvl = min(3, len(indent.replace("\t", "    ")) // 2 + 1)
        return base if lvl == 1 else f"{base} {lvl}"

    while i < len(lines):
        ln = lines[i]
        if ln.strip().startswith("```"):                      # code block
            flush()
            i += 1
            code = []
            while i < len(lines) and not lines[i].strip().startswith("```"):
                code.append(lines[i])
                i += 1
            p = doc.add_paragraph()
            r = p.add_run("\n".join(code))
            r.font.name = "Consolas"
            i += 1
            continue
        if _ROW.match(ln) and i + 1 < len(lines) and _SEP.match(lines[i + 1]):   # table
            flush()
            rows = [_cells(ln)]
            i += 2
            while i < len(lines) and _ROW.match(lines[i]):
                rows.append(_cells(lines[i]))
                i += 1
            if len(rows) > lim["max_table_rows"] + 1:
                raise OfficeInvalid(f"a table has {len(rows)} rows, over {lim['max_table_rows']}: "
                                    "for large tables use format=xlsx.")
            n = max(len(r) for r in rows)
            t = doc.add_table(rows=len(rows), cols=n)
            t.style = "Table Grid"
            for ri, r in enumerate(rows):
                for ci in range(n):
                    par = t.cell(ri, ci).paragraphs[0]
                    _runs(par, r[ci] if ci < len(r) else "")
                    if ri == 0:
                        for run in par.runs:
                            run.bold = True
            doc.add_paragraph()
            continue
        m = _HEAD.match(ln)
        if m:
            flush()
            doc.add_heading(m.group(2), level=len(m.group(1)))
        elif (m := _BULLET.match(ln)):
            flush()
            _runs(doc.add_paragraph(style=style("List Bullet", m.group(1))), m.group(2))
        elif (m := _NUMBER.match(ln)):
            flush()
            _runs(doc.add_paragraph(style=style("List Number", m.group(1))), m.group(2))
        elif ln.startswith(">"):
            flush()
            _runs(doc.add_paragraph(style="Quote"), ln.lstrip("> ").strip())
        elif re.match(r"^\s*(-{3,}|\*{3,}|_{3,})\s*$", ln):
            flush()
            doc.add_page_break()
        elif not ln.strip():
            flush()
        else:
            para_buf.append(ln)
        i += 1
    flush()
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


# ── xlsx ────────────────────────────────────────────────────────────────────
# A formula may calculate, never reach out: external workbooks ([1]Sheet!A1,
# 'file.xlsx'!A1, paths), web and DDE functions.
_BAD_FORMULA = re.compile(r"(?i)\b(WEBSERVICE|FILTERXML|HYPERLINK|DDE|CALL|REGISTER|EXEC|RTD|"
                          r"IMPORTDATA|IMPORTXML|IMPORTHTML|IMPORTRANGE|IMAGE)\s*\(|\[[^\]]*\]|"
                          r"\.xls[xmb]?\b|https?:|file:|\\\\|\|")
_BAD_SHEET = re.compile(r"[\[\]:*?/\\]")


def _sheet_name(raw: Any, used: List[str], n: int) -> str:
    name = _BAD_SHEET.sub(" ", _s(raw)).strip().strip("'")[:31] or f"Sheet{n}"
    base, k = name, 2
    while name.lower() in (u.lower() for u in used):
        name = f"{base[:28]}_{k}"
        k += 1
    used.append(name)
    return name


def build_xlsx(title: str, sheets: Any) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    lim = limits()
    if not isinstance(sheets, list) or not sheets:
        raise OfficeInvalid("xlsx needs `sheets`: a list of {name, rows} with at least one sheet.")
    if len(sheets) > lim["max_sheets"]:
        raise OfficeInvalid(f"{len(sheets)} sheets, over {lim['max_sheets']}: merge some of them.")
    wb = Workbook()
    wb.remove(wb.active)
    now = _now()
    wb.properties.title, wb.properties.creator = title, AUTHOR
    wb.properties.created = wb.properties.modified = now
    used: List[str] = []
    total = 0
    head_font, head_fill = Font(bold=True), PatternFill("solid", fgColor="D9E2F3")
    for si, sh in enumerate(sheets, 1):
        if not isinstance(sh, dict) or not isinstance(sh.get("rows"), list):
            raise OfficeInvalid(f"sheet {si} must be an object {{name, rows: [[cell, ...], ...]}}.")
        ws = wb.create_sheet(_sheet_name(sh.get("name"), used, si))
        header = sh.get("header", True) is not False
        widths: Dict[int, int] = {}
        for ri, row in enumerate(sh["rows"], 1):
            if not isinstance(row, list):
                raise OfficeInvalid(f"sheet «{ws.title}» row {ri} is not a list of cells: "
                                    "`rows` is a list of lists.")
            total += len(row)
            if total > lim["max_cells"]:
                raise OfficeInvalid(f"over {lim['max_cells']} cells in total: send fewer rows or "
                                    "ask the user for a smaller extract.")
            for ci, v in enumerate(row, 1):
                if isinstance(v, (dict, list)):
                    raise OfficeInvalid(f"sheet «{ws.title}» row {ri} column {ci}: a cell is a "
                                        "string, number, boolean or null, not a list or object.")
                if isinstance(v, str):
                    v = _s(v)
                    if v.startswith("="):
                        if _BAD_FORMULA.search(v):
                            raise OfficeInvalid(
                                f"sheet «{ws.title}» {get_column_letter(ci)}{ri}: the formula "
                                "reaches outside the workbook (external link, web or DDE function): "
                                "use only formulas over this workbook's own cells.")
                        if len(v) > 8000:
                            raise OfficeInvalid(f"sheet «{ws.title}» {get_column_letter(ci)}{ri}: "
                                                "formula too long (8000 characters max).")
                if v is None or v == "":
                    continue
                c = ws.cell(row=ri, column=ci, value=v)
                if header and ri == 1:
                    c.font, c.fill = head_font, head_fill
                shown = len(str(v)) if not str(v).startswith("=") else 10
                widths[ci] = max(widths.get(ci, 0), min(shown, 60))
        for ci, w in widths.items():
            ws.column_dimensions[get_column_letter(ci)].width = max(8, w + 2)
        if header and sh["rows"]:
            ws.freeze_panes = "A2"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ── pptx ────────────────────────────────────────────────────────────────────
def build_pptx(title: str, slides: Any) -> bytes:
    from pptx import Presentation
    from pptx.util import Inches, Pt

    lim = limits()
    if not isinstance(slides, list) or not slides:
        raise OfficeInvalid("pptx needs `slides`: a list of {title, bullets, ...} with at least one slide.")
    if len(slides) > lim["max_slides"]:
        raise OfficeInvalid(f"{len(slides)} slides, over {lim['max_slides']}: split the deck.")
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)        # 16:9
    now = _now()
    prs.core_properties.title, prs.core_properties.author = title, AUTHOR
    prs.core_properties.created = prs.core_properties.modified = now
    for si, sd in enumerate(slides, 1):
        if not isinstance(sd, dict):
            raise OfficeInvalid(f"slide {si} must be an object {{title, bullets, notes}}.")
        stitle = _s(sd.get("title"))[:200]
        bullets = sd.get("bullets") or []
        table = sd.get("table")
        if not isinstance(bullets, list) or len(bullets) > lim["max_bullets"]:
            raise OfficeInvalid(f"slide {si}: `bullets` is a list of at most {lim['max_bullets']} "
                                "short strings: move the rest to another slide.")
        if sd.get("subtitle") is not None and not bullets and not table:        # title slide
            s = prs.slides.add_slide(prs.slide_layouts[0])
            s.shapes.title.text = stitle
            s.placeholders[1].text = _s(sd.get("subtitle"))[:300]
        else:
            s = prs.slides.add_slide(prs.slide_layouts[5 if table and not bullets else 1])
            s.shapes.title.text = stitle
            if bullets:
                body = s.placeholders[1]
                body.left, body.top = Inches(0.8), Inches(1.7)
                body.width, body.height = Inches(11.7), Inches(5.2)
                tf = body.text_frame
                tf.word_wrap = True
                for bi, b in enumerate(bullets):
                    level = 0
                    if isinstance(b, dict):
                        level, b = min(3, max(0, int(b.get("level") or 0))), b.get("text")
                    b = _s(b)
                    m = re.match(r"^(\s*)[-*•]\s+", b)
                    if m:
                        level, b = min(3, len(m.group(1)) // 2), b[m.end():]
                    p = tf.paragraphs[0] if bi == 0 else tf.add_paragraph()
                    p.text, p.level = b[:500], level
                    p.font.size = Pt(24 - 3 * level)
        if table:
            if (not isinstance(table, list) or not all(isinstance(r, list) for r in table)
                    or len(table) > 30):
                raise OfficeInvalid(f"slide {si}: `table` is a list of at most 30 rows, each a "
                                    "list of cell strings.")
            n = max(len(r) for r in table)
            top = Inches(1.7 if not bullets else 5.0)
            gt = s.shapes.add_table(len(table), n, Inches(0.8), top, Inches(11.7),
                                    Inches(0.4) * len(table))
            for ri, r in enumerate(table):
                for ci in range(n):
                    cell = gt.table.cell(ri, ci)
                    cell.text = _s(r[ci] if ci < len(r) else "")[:200]
                    for p in cell.text_frame.paragraphs:
                        p.font.size = Pt(14)
        if sd.get("notes"):
            s.notes_slide.notes_text_frame.text = _s(sd["notes"])[:5000]
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


def build(fmt: str, title: str, args: Dict[str, Any]) -> bytes:
    if fmt == "docx":
        return build_docx(title, args.get("markdown"))
    if fmt == "xlsx":
        return build_xlsx(title, args.get("sheets"))
    if fmt == "pptx":
        return build_pptx(title, args.get("slides"))
    raise OfficeInvalid(f"unknown format '{fmt}': use one of {', '.join(FORMATS)}.")


def count(fmt: str, data: bytes) -> Optional[int]:
    """Sheets of a workbook / slides of a deck (None for a document)."""
    try:
        if fmt == "xlsx":
            from openpyxl import load_workbook
            return len(load_workbook(io.BytesIO(data)).sheetnames)
        if fmt == "pptx":
            from pptx import Presentation
            return len(Presentation(io.BytesIO(data)).slides)
    except Exception:  # noqa: BLE001 — a nicety
        pass
    return None
