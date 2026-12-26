# SPDX-License-Identifier: MPL-2.0
"""Text of Office (OOXML) and OpenDocument files, for the `mail_index` channel ONLY. Runs inside the sandbox.

Standard library only (zipfile + an incremental XML parser). Nothing is executed, rendered or written: the file is
a zip whose few known parts are read as XML and reduced to their text. Limits against a hostile file:

- members in the zip, decompressed bytes per part and in total (checked on the directory AND while reading: the
  directory can lie); an encrypted member refuses the file;
- XML with a DOCTYPE or an ENTITY declaration is refused before it is parsed (no entity expansion, no external ids);
- spreadsheets: sheets, rows and columns are capped; cell VALUES only, never formulas; the sheet part is streamed;
- everything stops once `max_text_chars * 4` characters are produced; the caller cuts the rest and sets `truncated`.

A file that does not look like what its extension says (no signature part) is refused (`office_mismatch`).
"""
from __future__ import annotations

import io
import re
import zipfile
from typing import Callable, Dict, Iterator, List, Optional, Tuple
from xml.etree import ElementTree as ET

from .extractors import Refuse
from .policy import Limits

MAX_MEMBERS = 2000
MAX_PART_BYTES = 24 * 1024 * 1024
MAX_TOTAL_BYTES = 80 * 1024 * 1024
MAX_SHEETS = 20
MAX_ROWS = 20_000
MAX_COLS = 60
MAX_SLIDES = 300
_BAD_XML = re.compile(rb"<!\s*(DOCTYPE|ENTITY)", re.I)

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_T = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"
_TB = "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}"

_MIMES = {"odt": b"application/vnd.oasis.opendocument.text", "ods": b"application/vnd.oasis.opendocument.spreadsheet",
          "odp": b"application/vnd.oasis.opendocument.presentation"}
_SIGNATURE = {"docx": "word/document.xml", "xlsx": "xl/workbook.xml", "pptx": "ppt/presentation.xml"}


class _Full(Exception):
    """`limit` characters reached."""


class _Zip:
    def __init__(self, data: bytes):
        try:
            self.z = zipfile.ZipFile(io.BytesIO(data))
            infos = self.z.infolist()
        except (zipfile.BadZipFile, ValueError, OSError, NotImplementedError):
            raise Refuse("office_unreadable") from None
        if len(infos) > MAX_MEMBERS:
            raise Refuse("office_too_many_parts")
        if sum(i.file_size for i in infos) > MAX_TOTAL_BYTES * 8:
            raise Refuse("office_too_large_unpacked")
        if any(i.flag_bits & 0x1 for i in infos):
            raise Refuse("office_encrypted")
        self.names = {i.filename: i for i in infos}
        self.spent = 0

    def read(self, name: str) -> bytes:
        info = self.names.get(name)
        if info is None:
            raise Refuse("office_mismatch")
        if info.file_size > MAX_PART_BYTES:
            raise Refuse("office_part_too_large")
        try:
            with self.z.open(info) as fh:
                raw = fh.read(MAX_PART_BYTES + 1)
        except (zipfile.BadZipFile, ValueError, OSError, RuntimeError, NotImplementedError):
            raise Refuse("office_unreadable") from None
        if len(raw) > MAX_PART_BYTES:
            raise Refuse("office_part_too_large")
        self.spent += len(raw)
        if self.spent > MAX_TOTAL_BYTES:
            raise Refuse("office_too_large_unpacked")
        if _BAD_XML.search(raw[:4096]) or (b"<!" in raw and _BAD_XML.search(raw)):
            raise Refuse("office_xml_declaration")
        return raw

    def has(self, name: str) -> bool:
        return name in self.names


def _events(raw: bytes) -> Iterator[Tuple[str, ET.Element]]:
    try:
        yield from ET.iterparse(io.BytesIO(raw), events=("start", "end"))
    except ET.ParseError:
        raise Refuse("office_xml_error") from None
    except (RecursionError, MemoryError):
        raise Refuse("office_resource_limit") from None


class _Out:
    def __init__(self, limit: int):
        self.parts: List[str] = []
        self.n = 0
        self.limit = limit

    def add(self, s: str) -> None:
        if not s:
            return
        self.parts.append(s)
        self.n += len(s)
        if self.n > self.limit:
            raise _Full()

    def text(self) -> str:
        return "".join(self.parts)


def _word_like(raw: bytes, para: str, text_tags: Tuple[str, ...], out: _Out, extra: Optional[Callable[[ET.Element], str]] = None) -> None:
    for ev, el in _events(raw):
        if ev != "end":
            continue
        if el.tag in text_tags:
            out.add(el.text or "")
        elif extra is not None:
            out.add(extra(el))
        if el.tag == para:
            out.add("\n")
        el.clear()


def _docx(z: _Zip, out: _Out) -> None:
    _word_like(z.read("word/document.xml"), _W + "p", (_W + "t",), out, lambda e: " " if e.tag in (_W + "tab", _W + "br") else "")
    for name in sorted(n for n in z.names if re.fullmatch(r"word/(header|footer|footnotes|endnotes)\d*\.xml", n)):
        _word_like(z.read(name), _W + "p", (_W + "t",), out)


def _pptx(z: _Zip, out: _Out) -> None:
    slides = sorted((n for n in z.names if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)), key=lambda n: int(re.findall(r"\d+", n)[0]))
    for name in slides[:MAX_SLIDES]:
        _word_like(z.read(name), _A + "p", (_A + "t",), out)
        out.add("\n")


def _shared_strings(z: _Zip) -> List[str]:
    if not z.has("xl/sharedStrings.xml"):
        return []
    out, cur, strings = [], [], []                  # type: List[str], List[str], List[str]
    for ev, el in _events(z.read("xl/sharedStrings.xml")):
        if ev == "end" and el.tag == _S + "t":
            cur.append(el.text or "")
        elif ev == "end" and el.tag == _S + "si":
            strings.append("".join(cur))
            cur = []
            el.clear()
        if sum(len(s) for s in strings) > 8_000_000:
            raise Refuse("office_resource_limit")
    return strings


def _xlsx(z: _Zip, out: _Out) -> None:
    strings = _shared_strings(z)
    sheets = sorted((n for n in z.names if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n)), key=lambda n: int(re.findall(r"\d+", n)[0]))
    for name in sheets[:MAX_SHEETS]:
        rows, row, ctype, val = 0, [], "", ""
        for ev, el in _events(z.read(name)):
            if ev == "start" and el.tag == _S + "c":
                ctype, val = el.get("t", ""), ""
            elif ev == "end" and el.tag in (_S + "v", _S + "t") and el.text:
                val += el.text
            elif ev == "end" and el.tag == _S + "c":
                if val:
                    if ctype == "s":
                        try:
                            val = strings[int(val)]
                        except (ValueError, IndexError):
                            val = ""
                    if val and len(row) < MAX_COLS:
                        row.append(val)
                el.clear()
            elif ev == "end" and el.tag == _S + "row":
                if row:
                    out.add("\t".join(row) + "\n")
                row = []
                rows += 1
                el.clear()
                if rows >= MAX_ROWS:
                    break
        out.add("\n")


def _odf(z: _Zip, out: _Out, kind: str) -> None:
    if not z.has("mimetype") or z.read("mimetype").strip() != _MIMES[kind]:
        raise Refuse("office_mismatch")
    cells = 0
    for ev, el in _events(z.read("content.xml")):
        if ev != "end":
            continue
        if el.tag in (_T + "p", _T + "h"):
            out.add("".join(el.itertext()) + "\n")
            el.clear()
        elif el.tag == _TB + "table-cell":
            cells += 1
            if cells > MAX_ROWS * MAX_COLS:
                raise Refuse("office_resource_limit")


def extract_office(kind: str, data: bytes, limits: Limits) -> Tuple[str, bool, Dict[str, int]]:
    """(text, truncated, stats) of an OOXML / OpenDocument file. Raises `Refuse`."""
    z = _Zip(data)
    sig = _SIGNATURE.get(kind)
    if sig and not z.has(sig):
        raise Refuse("office_mismatch")
    out = _Out(limits.max_text_chars * 4)
    truncated = False
    try:
        if kind == "docx":
            _docx(z, out)
        elif kind == "pptx":
            _pptx(z, out)
        elif kind == "xlsx":
            _xlsx(z, out)
        else:
            _odf(z, out, kind)
    except _Full:
        truncated = True
    except (RecursionError, MemoryError):
        raise Refuse("office_resource_limit") from None
    return out.text(), truncated, {"parts": len(z.names)}
