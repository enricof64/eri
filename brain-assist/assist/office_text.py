# SPDX-License-Identifier: AGPL-3.0-only
"""Text of Office / OpenDocument / RTF / e-mail files attached to a turn (SPEC §691).

Standard library only (zipfile + xml.etree + email), no macro is ever run, no
network is touched, nothing is written to disk. Every reader returns plain
text meant for `attachments.wrap_untrusted` (the content is DATA).

Hard limits, all against a hostile file (zip bomb, XML bomb, giant sheet):

- `MAX_MEMBERS` members in the zip, `MAX_MEMBER_BYTES` decompressed per XML
  member, `MAX_TOTAL_BYTES` decompressed in the whole file; the member size
  is checked on the zip directory AND while reading (the directory can lie);
- XML with a DOCTYPE/ENTITY declaration is refused (no entity expansion);
- spreadsheets: at most `MAX_ROWS` rows × `MAX_COLS` columns per sheet,
  `MAX_SHEETS` sheets; cell VALUES, never formulas; the marker says how much
  was left out;
- everything stops once `limit` characters of text are produced.

A reader that cannot read raises `Unreadable(reason)`: the caller turns it
into a sentence for the model ("could not read X because Y").
"""

from __future__ import annotations

import email
import email.policy
import io
import re
import zipfile
from typing import Callable, Dict, List, Optional, Tuple
from xml.etree import ElementTree as ET

MAX_MEMBERS = 4000
MAX_MEMBER_BYTES = 40 * 1024 * 1024
MAX_TOTAL_BYTES = 120 * 1024 * 1024
MAX_ROWS = 300
MAX_COLS = 40
MAX_SHEETS = 20
MAX_SLIDES = 200
COUNT_ROWS_UP_TO = 200_000  # beyond this the row total is shown as «more than»

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PPTX_MIME = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
ODT_MIME = "application/vnd.oasis.opendocument.text"
ODS_MIME = "application/vnd.oasis.opendocument.spreadsheet"
ODP_MIME = "application/vnd.oasis.opendocument.presentation"
RTF_MIME = "application/rtf"
EML_MIME = "message/rfc822"


class Unreadable(Exception):
    """The file cannot be read; `str(e)` is the reason, in English, for the model and the user."""


class _Full(Exception):
    """Internal: `limit` characters reached."""


# ── safe zip / xml ───────────────────────────────────────────────────────────


class _Zip:
    def __init__(self, raw: bytes):
        try:
            self.z = zipfile.ZipFile(io.BytesIO(raw))
        except (zipfile.BadZipFile, OSError, ValueError, EOFError) as e:
            raise Unreadable(
                "the file is not a valid Office/OpenDocument archive (corrupt, or not really that format)"
            ) from e
        infos = self.z.infolist()
        if len(infos) > MAX_MEMBERS:
            raise Unreadable(f"archive with too many members ({len(infos)})")
        self.sizes = {i.filename: i.file_size for i in infos}
        if sum(self.sizes.values()) > MAX_TOTAL_BYTES * 8:
            raise Unreadable("suspicious archive (huge decompressed size)")
        self.used = 0
        if any(i.flag_bits & 0x1 for i in infos):
            raise Unreadable("the file is password-protected (encrypted)")

    def names(self) -> List[str]:
        return list(self.sizes)

    def has(self, name: str) -> bool:
        return name in self.sizes

    def read(self, name: str) -> bytes:
        if name not in self.sizes:
            raise Unreadable(f"the part «{name}» is missing")
        if self.sizes[name] > MAX_MEMBER_BYTES:
            raise Unreadable(
                f"the part «{name}» is too large to read ({self.sizes[name] // (1024 * 1024)} MB decompressed)"
            )
        try:
            with self.z.open(name) as f:
                data = f.read(MAX_MEMBER_BYTES + 1)
        except (zipfile.BadZipFile, RuntimeError, OSError, EOFError, NotImplementedError) as e:
            raise Unreadable("corrupt or encrypted archive") from e
        if len(data) > MAX_MEMBER_BYTES:
            raise Unreadable(f"the part «{name}» is too large to read")
        self.used += len(data)
        if self.used > MAX_TOTAL_BYTES:
            raise Unreadable("too much decompressed data (safety limit)")
        return data


def _xml(data: bytes) -> ET.Element:
    # Entities are the XML-bomb vector; Office files never need a DOCTYPE.
    if b"<!DOCTYPE" in data[:4096].upper() or b"<!ENTITY" in data[:65536].upper():
        raise Unreadable("XML with DOCTYPE/ENTITY declarations refused for safety")
    try:
        return ET.fromstring(data)
    except ET.ParseError as e:
        raise Unreadable("corrupt internal XML") from e


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


class _Out:
    """Collects lines up to `limit` characters, then raises `_Full`."""

    def __init__(self, limit: int):
        self.limit, self.n, self.lines = limit, 0, []  # type: int, int, List[str]
        self.cut = False

    def add(self, line: str) -> None:
        if self.n >= self.limit:
            self.cut = True
            raise _Full
        self.lines.append(line)
        self.n += len(line) + 1

    def text(self) -> str:
        t = "\n".join(self.lines)
        return t[: self.limit].rstrip() if len(t) > self.limit else t.strip()


def _finish(out: _Out) -> Tuple[str, bool]:
    return out.text(), out.cut or out.n > out.limit


# ── Word ─────────────────────────────────────────────────────────────────────

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _w_par(p: ET.Element) -> str:
    parts: List[str] = []
    for e in p.iter():
        t = e.tag
        if t == W + "t" and e.text:
            parts.append(e.text)
        elif t == W + "tab":
            parts.append("\t")
        elif t in (W + "br", W + "cr"):
            parts.append("\n")
    return "".join(parts).strip()


def _w_walk(el: ET.Element, out: _Out, depth: int = 0) -> None:
    for ch in el:
        t = ch.tag
        if t == W + "p":
            s = _w_par(ch)
            if s:
                out.add(s)
        elif t == W + "tbl" and depth < 6:
            for tr in ch.findall(W + "tr"):
                cells = []
                for tc in tr.findall(W + "tc"):
                    sub = _Out(10**9)
                    _w_walk(tc, sub, depth + 1)
                    cells.append(" ".join(sub.lines))
                if any(cells):
                    out.add(" | ".join(cells))
        elif t in (W + "sdt", W + "sdtContent", W + "ins", W + "customXml", W + "smartTag"):
            _w_walk(ch, out, depth)


def docx(raw: bytes, limit: int) -> Tuple[str, bool]:
    z = _Zip(raw)
    if not z.has("word/document.xml"):
        raise Unreadable("not a Word document (word/document.xml is missing)")
    root = _xml(z.read("word/document.xml"))
    body = root.find(W + "body")
    out = _Out(limit)
    try:
        _w_walk(body if body is not None else root, out)
    except _Full:
        pass
    return _finish(out)


# ── Excel ────────────────────────────────────────────────────────────────────

S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
PR = "{http://schemas.openxmlformats.org/package/2006/relationships}"


def _col_index(ref: str) -> int:
    n = 0
    for ch in ref:
        if "A" <= ch <= "Z":
            n = n * 26 + ord(ch) - 64
        else:
            break
    return n - 1


def _rels(z: _Zip, part: str) -> Dict[str, str]:
    d, _, f = part.rpartition("/")
    path = f"{d}/_rels/{f}.rels" if d else f"_rels/{f}.rels"
    if not z.has(path):
        return {}
    out = {}
    for r in _xml(z.read(path)).iter(PR + "Relationship"):
        tgt = r.get("Target") or ""
        if r.get("TargetMode") == "External":
            continue
        tgt = tgt.lstrip("/") if tgt.startswith("/") else _join(d, tgt)
        out[r.get("Id") or ""] = tgt
    return out


def _join(base: str, rel: str) -> str:
    parts = base.split("/") if base else []
    for seg in rel.split("/"):
        if seg == "..":
            if parts:
                parts.pop()
        elif seg and seg != ".":
            parts.append(seg)
    return "/".join(parts)


def _shared_strings(z: _Zip) -> List[str]:
    if not z.has("xl/sharedStrings.xml"):
        return []
    out: List[str] = []
    for si in _xml(z.read("xl/sharedStrings.xml")).iter(S + "si"):
        out.append("".join(t.text or "" for t in si.iter(S + "t") if t not in list(si.iter(S + "rPh"))))
    return out


def _cell_value(c: ET.Element, sst: List[str]) -> str:
    t = c.get("t")
    if t == "inlineStr":
        return "".join(x.text or "" for x in c.iter(S + "t"))
    v = c.find(S + "v")
    val = v.text if v is not None and v.text is not None else ""
    if t == "s":
        try:
            return sst[int(val)]
        except (ValueError, IndexError):
            return ""
    if t == "b":
        return "TRUE" if val == "1" else "FALSE"
    return val


def xlsx(raw: bytes, limit: int) -> Tuple[str, bool]:
    z = _Zip(raw)
    if not z.has("xl/workbook.xml"):
        raise Unreadable("not an Excel workbook (xl/workbook.xml is missing)")
    wb = _xml(z.read("xl/workbook.xml"))
    rels = _rels(z, "xl/workbook.xml")
    sheets = [
        (s.get("name") or "?", rels.get(s.get(R + "id") or ""), s.get("state") or "") for s in wb.iter(S + "sheet")
    ]
    if not sheets:
        raise Unreadable("the workbook has no sheets")
    sst = _shared_strings(z)
    out = _Out(limit)
    try:
        if len(sheets) > MAX_SHEETS:
            out.add(f"[{len(sheets)} sheets: only the first {MAX_SHEETS} read]")
            out.cut = True
        for name, part, state in sheets[:MAX_SHEETS]:
            out.add(f"## Sheet «{name}»" + (" (hidden)" if state in ("hidden", "veryHidden") else ""))
            if not part or not z.has(part):
                out.add("[sheet not readable]")
                continue
            _sheet_rows(z.read(part), sst, out)
    except _Full:
        pass
    return _finish(out)


def _sheet_rows(data: bytes, sst: List[str], out: _Out) -> None:
    if b"<!DOCTYPE" in data[:4096].upper() or b"<!ENTITY" in data[:65536].upper():
        raise Unreadable("XML with DOCTYPE/ENTITY declarations refused for safety")
    shown = seen = 0
    wide = False
    try:
        for _, el in ET.iterparse(io.BytesIO(data), events=("end",)):
            if el.tag != S + "row":
                continue
            seen += 1
            if shown < MAX_ROWS:
                cells: Dict[int, str] = {}
                for c in el.findall(S + "c"):
                    idx = _col_index(c.get("r") or "")
                    v = _cell_value(c, sst).replace("\n", " ").strip()
                    if v and 0 <= idx:
                        if idx >= MAX_COLS:
                            wide = True
                        else:
                            cells[idx] = v
                if cells:
                    last = max(cells)
                    out.add(" | ".join(cells.get(i, "") for i in range(last + 1)))
                    shown += 1
            el.clear()
            if seen >= COUNT_ROWS_UP_TO:
                break
    except ET.ParseError as e:
        raise Unreadable("corrupt Excel sheet") from e
    if seen >= COUNT_ROWS_UP_TO:
        out.add(f"[sheet truncated: {shown} rows with data shown, more than {seen} rows counted]")
    elif shown >= MAX_ROWS and seen > shown:
        out.add(f"[sheet truncated: first {shown} rows with data shown out of {seen} rows]")
    if wide:
        out.add(f"[columns beyond the {MAX_COLS}th not shown]")
    if not shown:
        out.add("[empty sheet]")


# ── PowerPoint ───────────────────────────────────────────────────────────────

A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"


def _a_par(p: ET.Element) -> str:
    parts = []
    for e in p.iter():
        if e.tag == A + "t" and e.text:
            parts.append(e.text)
        elif e.tag == A + "br":
            parts.append("\n")
    return "".join(parts).strip()


def _a_walk(el: ET.Element, lines: List[str]) -> None:
    for ch in el:
        if ch.tag == A + "p":
            s = _a_par(ch)
            if s:
                lines.append(s)
        elif ch.tag == A + "tbl":
            for tr in ch.findall(A + "tr"):
                cells = [" ".join(_a_par(p) for p in tc.iter(A + "p")).strip() for tc in tr.findall(A + "tc")]
                if any(cells):
                    lines.append(" | ".join(cells))
        else:
            _a_walk(ch, lines)


def _notes_text(z: _Zip, slide_part: str) -> str:
    for tgt in _rels(z, slide_part).values():
        if "notesSlide" in tgt and z.has(tgt):
            lines: List[str] = []
            for sp in _xml(z.read(tgt)).iter(P + "sp"):
                ph = sp.find(f".//{P}ph")
                if ph is not None and ph.get("type") == "body":
                    _a_walk(sp, lines)
            return "\n".join(lines)
    return ""


def pptx(raw: bytes, limit: int) -> Tuple[str, bool]:
    z = _Zip(raw)
    if not z.has("ppt/presentation.xml"):
        raise Unreadable("not a PowerPoint presentation (ppt/presentation.xml is missing)")
    pres = _xml(z.read("ppt/presentation.xml"))
    rels = _rels(z, "ppt/presentation.xml")
    slides = [rels[i.get(R + "id") or ""] for i in pres.iter(P + "sldId") if (i.get(R + "id") or "") in rels]
    if not slides:  # order not found: by file number
        slides = sorted(
            (n for n in z.names() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
            key=lambda n: int(re.findall(r"\d+", n)[-1]),
        )
    out = _Out(limit)
    try:
        if len(slides) > MAX_SLIDES:
            out.cut = True
        for i, part in enumerate(slides[:MAX_SLIDES], 1):
            if not z.has(part):
                continue
            out.add(f"## Slide {i}")
            lines: List[str] = []
            _a_walk(_xml(z.read(part)), lines)
            for ln in lines:
                out.add(ln)
            notes = _notes_text(z, part)
            if notes:
                out.add("Speaker notes: " + notes.replace("\n", " "))
        if len(slides) > MAX_SLIDES:
            out.add(f"[{len(slides)} slides: only the first {MAX_SLIDES} read]")
    except _Full:
        pass
    return _finish(out)


# ── OpenDocument ─────────────────────────────────────────────────────────────

TX = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"
TB = "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}"
OF = "{urn:oasis:names:tc:opendocument:xmlns:office:1.0}"
DR = "{urn:oasis:names:tc:opendocument:xmlns:drawing:1.0}"


def _o_par(p: ET.Element) -> str:
    parts: List[str] = []

    def rec(e: ET.Element) -> None:
        if e.text:
            parts.append(e.text)
        for ch in e:
            if ch.tag == TX + "s":
                try:
                    parts.append(" " * min(50, int(ch.get(TX + "c") or 1)))
                except ValueError:
                    parts.append(" ")
            elif ch.tag == TX + "tab":
                parts.append("\t")
            elif ch.tag == TX + "line-break":
                parts.append("\n")
            elif ch.tag in (TX + "note", TX + "annotation"):
                pass
            else:
                rec(ch)
            if ch.tail:
                parts.append(ch.tail)

    rec(p)
    return "".join(parts).strip()


def _o_table(t: ET.Element, out: _Out) -> None:
    shown = seen = 0
    for tr in t.iter(TB + "table-row"):
        try:
            rep = max(1, min(int(tr.get(TB + "number-rows-repeated") or 1), 10**6))
        except ValueError:
            rep = 1
        cells: List[str] = []
        for tc in tr.findall(TB + "table-cell"):
            txt = " ".join(_o_par(p) for p in tc.iter() if p.tag in (TX + "p", TX + "h"))
            if not txt:
                txt = tc.get(OF + "value") or tc.get(OF + "string-value") or ""
            try:
                crep = max(1, min(int(tc.get(TB + "number-columns-repeated") or 1), 10))
            except ValueError:
                crep = 1
            cells.extend([txt.strip()] * (crep if txt else 1))
        while cells and not cells[-1]:
            cells.pop()
        if not cells:
            continue
        seen += rep
        if shown < MAX_ROWS:
            out.add(" | ".join(cells[:MAX_COLS]) + (" | …" if len(cells) > MAX_COLS else ""))
            shown += 1
    if seen > shown:
        out.add(f"[table truncated: {shown} rows shown out of {seen}]")


def _o_walk(el: ET.Element, out: _Out) -> None:
    for ch in el:
        t = ch.tag
        if t in (TX + "p", TX + "h"):
            s = _o_par(ch)
            if s:
                out.add(s)
        elif t == TB + "table":
            name = ch.get(TB + "name")
            if name and el.tag == OF + "spreadsheet":
                out.add(f"## Sheet «{name}»")
            _o_table(ch, out)
        elif t == DR + "page":
            out.add(f"## Slide «{ch.get(DR + 'name') or ''}»".replace(" «»", ""))
            _o_walk(ch, out)
        else:
            _o_walk(ch, out)


def odf(raw: bytes, limit: int) -> Tuple[str, bool]:
    z = _Zip(raw)
    if not z.has("content.xml"):
        raise Unreadable("not an OpenDocument file (content.xml is missing)")
    root = _xml(z.read("content.xml"))
    body = root.find(OF + "body")
    out = _Out(limit)
    try:
        _o_walk(body if body is not None else root, out)
    except _Full:
        pass
    return _finish(out)


# ── RTF ──────────────────────────────────────────────────────────────────────

_RTF_SKIP = {
    "fonttbl",
    "colortbl",
    "stylesheet",
    "info",
    "pict",
    "object",
    "header",
    "footer",
    "headerl",
    "headerr",
    "footerl",
    "footerr",
    "themedata",
    "colorschememapping",
    "datastore",
    "latentstyles",
    "listtable",
    "listoverridetable",
    "rsidtbl",
    "generator",
    "xmlnstbl",
    "fldinst",
    "bkmkstart",
    "bkmkend",
    "private",
}
_RTF_TOKEN = re.compile(rb"\\([a-zA-Z]+)(-?\d+)? ?|\\'([0-9a-fA-F]{2})|\\([^a-zA-Z])|([{}])|([^\\{}]+)")


def rtf(raw: bytes, limit: int) -> Tuple[str, bool]:
    out: List[str] = []
    n = 0
    stack: List[Tuple[bool, int]] = []
    skip = False
    uc = 1
    skip_chars = 0
    for m in _RTF_TOKEN.finditer(raw):
        if n > limit:
            break
        word, num, hexv, sym, brace, text = m.groups()
        if brace == b"{":
            stack.append((skip, uc))
            if len(stack) > 200:
                raise Unreadable("suspiciously nested RTF")
        elif brace == b"}":
            if stack:
                skip, uc = stack.pop()
        elif word is not None:
            w = word.decode("ascii")
            if w in _RTF_SKIP:
                skip = True
            elif skip:
                continue
            elif w in ("par", "line", "sect", "page"):
                out.append("\n")
                n += 1
            elif w == "tab":
                out.append("\t")
            elif w == "uc" and num:
                uc = max(0, min(int(num), 8))
            elif w == "u" and num:
                cp = int(num)
                out.append(chr(cp + 65536 if cp < 0 else cp) if 0 <= cp + (65536 if cp < 0 else 0) < 0x110000 else "")
                skip_chars = uc
            elif w in ("cell", "row") and not skip:
                out.append(" | " if w == "cell" else "\n")
        elif hexv is not None:
            if not skip and not skip_chars:
                out.append(bytes([int(hexv, 16)]).decode("cp1252", "replace"))
            elif skip_chars:
                skip_chars -= 1
        elif sym is not None:
            s = sym.decode("ascii", "replace")
            if skip:
                continue
            if s == "*":
                skip = True  # ignorable destination
            elif s in "\\{}":
                out.append(s)
            elif s == "~":
                out.append(" ")
        elif text is not None and not skip:
            s = text.decode("cp1252", "replace").replace("\r", "").replace("\n", "")
            if skip_chars:
                s, skip_chars = s[skip_chars:], max(0, skip_chars - len(s))
            out.append(s)
            n += len(s)
    t = re.sub(r"\n{3,}", "\n\n", "".join(out)).strip()
    return (t[:limit].rstrip(), True) if len(t) > limit else (t, False)


# ── e-mail ───────────────────────────────────────────────────────────────────


def eml(raw: bytes, limit: int) -> Tuple[str, bool]:
    try:
        msg = email.message_from_bytes(raw[: 10 * 1024 * 1024], policy=email.policy.default)
    except Exception as e:  # noqa: BLE001
        raise Unreadable("unreadable e-mail message") from e
    lines = [f"{h}: {str(msg[h])[:300]}" for h in ("From", "To", "Cc", "Date", "Subject") if msg[h]]
    body = None
    try:
        body = msg.get_body(preferencelist=("plain", "html"))
    except Exception:  # noqa: BLE001
        body = None
    text = ""
    if body is not None:
        try:
            text = body.get_content()
        except Exception:  # noqa: BLE001
            text = ""
        if body.get_content_type() == "text/html":
            text = re.sub(r"(?is)<(script|style).*?</\1>", " ", text)
            text = re.sub(r"(?s)<[^>]+>", " ", text)
            text = re.sub(r"[ \t]+", " ", text)
    names = [p.get_filename() for p in msg.iter_attachments() if p.get_filename()]
    if names:
        lines.append("Attachments: " + ", ".join(n[:120] for n in names[:20]))
    full = "\n".join(lines) + "\n\n" + (text or "").replace("\r\n", "\n").strip()
    full = re.sub(r"\n{3,}", "\n\n", full).strip()
    return (full[:limit].rstrip(), True) if len(full) > limit else (full, False)


# ── dispatch ─────────────────────────────────────────────────────────────────

READERS: Dict[str, Callable[[bytes, int], Tuple[str, bool]]] = {
    DOCX_MIME: docx,
    XLSX_MIME: xlsx,
    PPTX_MIME: pptx,
    ODT_MIME: odf,
    ODS_MIME: odf,
    ODP_MIME: odf,
    RTF_MIME: rtf,
    EML_MIME: eml,
}

# Old binary formats: named so the answer to the user is precise.
LEGACY = {
    "application/msword": "Word .doc",
    "application/vnd.ms-excel": "Excel .xls",
    "application/vnd.ms-powerpoint": "PowerPoint .ppt",
    "application/x-ole-storage": "Office binario",
}


def read(mime: str, raw: bytes, limit: int) -> Optional[Tuple[str, bool]]:
    """(text, truncated) for a supported type, `None` for an unsupported one.
    Raises `Unreadable(reason)` when the type is supported but the file is not readable."""
    fn = READERS.get(mime)
    if fn is None:
        return None
    try:
        text, cut = fn(raw, limit)
    except Unreadable:
        raise
    except RecursionError as e:
        raise Unreadable("structure nested too deeply") from e
    except Exception as e:  # noqa: BLE001 — a hostile file must never escape as a 500
        raise Unreadable(f"unexpected internal format ({type(e).__name__})") from e
    if not text.strip():
        raise Unreadable("the file is valid but contains no text (only images or objects?)")
    return text, cut


def supported(mime: str) -> bool:
    return mime in READERS


def legacy_name(mime: str) -> Optional[str]:
    return LEGACY.get(mime)


__all__ = [
    "Unreadable",
    "read",
    "supported",
    "legacy_name",
    "READERS",
    "DOCX_MIME",
    "XLSX_MIME",
    "PPTX_MIME",
    "ODT_MIME",
    "ODS_MIME",
    "ODP_MIME",
    "RTF_MIME",
    "EML_MIME",
]
