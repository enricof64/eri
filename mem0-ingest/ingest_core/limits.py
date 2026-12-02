# SPDX-License-Identifier: AGPL-3.0-only
"""Bounds for extracting UNTRUSTED documents: zip-based Office files and archives.

An .xlsx/.docx/.pptx is a zip: a 50 KB file can declare gigabytes of XML or a sheet
`A1:XFD1048576` (17 billion cells). Nothing here is tuned to refuse a real document: the
numbers are ~10x what a large real-world file needs. A file over a bound is SKIPPED with a
warning (`ExtractionLimit`), never indexed truncated by surprise.
"""

import io
import logging
import zipfile

log = logging.getLogger("ingest")

#: entries in one zip (an Excel with thousands of images still has far fewer)
MAX_ZIP_ENTRIES = 10_000
#: declared uncompressed bytes of the whole zip
MAX_ZIP_UNCOMPRESSED = 256 * 1024 * 1024
#: declared uncompressed / compressed, checked once the zip is bigger than ZIP_RATIO_FLOOR
MAX_ZIP_RATIO = 200
ZIP_RATIO_FLOOR = 16 * 1024 * 1024

#: cells visited in a spreadsheet (empty ones included) and characters kept from it
MAX_SHEET_CELLS = 5_000_000
MAX_SHEET_CHARS = 20_000_000


class ExtractionLimit(Exception):
    """The file exceeds a safety bound and is skipped."""


def check_zip(data: bytes, what: str = "zip") -> list:
    """Validate the central directory of a zip WITHOUT decompressing; return its infolist.

    Declared sizes can lie, so extractors that read members must still cap what they read
    (see `read_member`); this stops the honest-header bombs cheaply and early.
    """
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        raise ExtractionLimit(f"{what}: not a readable zip ({e})") from e
    with zf:
        infos = zf.infolist()
    if len(infos) > MAX_ZIP_ENTRIES:
        raise ExtractionLimit(f"{what}: {len(infos)} entries > {MAX_ZIP_ENTRIES}")
    total = sum(i.file_size for i in infos)
    if total > MAX_ZIP_UNCOMPRESSED:
        raise ExtractionLimit(f"{what}: declares {total} uncompressed bytes > {MAX_ZIP_UNCOMPRESSED}")
    if total > ZIP_RATIO_FLOOR and total > MAX_ZIP_RATIO * max(len(data), 1):
        raise ExtractionLimit(f"{what}: compression ratio {total // max(len(data), 1)}:1 > {MAX_ZIP_RATIO}:1")
    return infos


def read_member(zf: zipfile.ZipFile, info: zipfile.ZipInfo, limit: int) -> bytes:
    """Read a zip member, never more than `limit` bytes (the header size may lie)."""
    with zf.open(info) as f:
        buf = f.read(limit + 1)
    if len(buf) > limit:
        raise ExtractionLimit(f"member {info.filename!r} is larger than {limit} bytes")
    return buf
