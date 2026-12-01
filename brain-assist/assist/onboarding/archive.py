# SPDX-License-Identifier: AGPL-3.0-only
"""Reading an untrusted export (SPEC §234): a ZIP or a JSON file from ChatGPT, Claude or Google Takeout.

The file is hostile until proven otherwise. So:
- nothing is ever extracted to disk and no member NAME is ever used as a path: a member is opened by
  its `ZipInfo` and only if its name passes `safe_name` AND matches an entry of the whitelist; every
  other member (attachments, images, nested archives) is never opened;
- limits on the member count, on what is READ (counted on the real bytes: the size a ZIP declares can lie),
  on the compression ratio, on one JSON item and on JSON depth;
- JSON arrays are decoded ONE ITEM AT A TIME from a bounded buffer: a 300 MB `conversations.json` never
  sits in memory.
Pure: no network, no model, no mem0.
"""
from __future__ import annotations

import codecs
import json
import re
import zipfile
from typing import IO, Any, Callable, Dict, Iterator, List, Optional, Tuple

MAX_UPLOAD_BYTES = 60 * 1024 * 1024          # the nginx limit of the dashboard's /assist/ location
MAX_MEMBERS = 20_000                         # entries in the central directory (a bomb of tiny files)
MAX_MEMBER_READ = 400 * 1024 * 1024          # bytes decompressed from ONE member
MAX_TOTAL_READ = 600 * 1024 * 1024           # bytes decompressed from all members together
MAX_RATIO = 200                              # declared uncompressed / compressed, per member
MAX_ITEM_BYTES = 8 * 1024 * 1024             # one conversation
MAX_DEPTH = 64                               # nesting of one JSON item
MAX_ITEMS = 50_000                           # conversations per file
CHUNK = 1 << 20


class ArchiveError(Exception):
    """A problem the person reads: `code` is translated by the dashboard."""

    def __init__(self, code: str, **params: Any) -> None:
        super().__init__(code)
        self.code, self.params = code, params


_BAD_NAME = re.compile(r"[\x00-\x1f\\]|^/|^[A-Za-z]:|(^|/)\.\.(/|$)|//")


def safe_name(name: str) -> bool:
    """A member name that cannot point outside an extraction root (we never extract: this keeps hostile
    names out of every log, message and comparison)."""
    return bool(name) and len(name) <= 300 and not _BAD_NAME.search(name)


# source -> [(label, regex over the safe member name)]. Matching is on the WHOLE name.
WHITELIST: Dict[str, List[Tuple[str, "re.Pattern[str]"]]] = {
    "chatgpt": [("conversations", re.compile(r"^(?:[^/]{1,80}/)?conversations(?:-\d{1,4})?\.json$"))],
    "claude": [("conversations", re.compile(r"^(?:[^/]{1,80}/)?conversations\.json$"))],
    # Takeout folder names follow the account's language («Attività personale», «Il mio calendario»…): the
    # shape is matched, not the words. `Gemini` in a folder name + a JSON file; any `.ics` up to 3 levels down.
    "takeout": [("gemini", re.compile(r"^Takeout/[^/]{1,60}/[^/]{0,60}Gemini[^/]{0,60}/[^/]{1,80}\.json$")),
                ("calendar", re.compile(r"^Takeout/(?:[^/]{1,60}/){1,2}[^/]{1,120}\.ics$"))],
    "ics": [("calendar", re.compile(r"^[^/]{1,120}\.ics$"))],
}
SOURCES = tuple(WHITELIST)


def is_zip(head: bytes) -> bool:
    return head[:4] in (b"PK\x03\x04", b"PK\x05\x06")


class Budget:
    """Bytes read so far, shared by every member of one archive."""

    def __init__(self, total: int = MAX_TOTAL_READ, member: int = MAX_MEMBER_READ) -> None:
        self.total, self.member, self.used = total, member, 0

    def take(self, n: int, member_used: int) -> None:
        self.used += n
        if self.used > self.total or member_used > self.member:
            raise ArchiveError("export_too_large")


def _guarded(f: IO[bytes], budget: Budget) -> Iterator[bytes]:
    """The member's bytes, counted as they are READ (the declared size is not trusted)."""
    seen = 0
    while True:
        b = f.read(CHUNK)
        if not b:
            return
        seen += len(b)
        budget.take(len(b), seen)
        yield b


def members(path: str, source: str, budget: Optional[Budget] = None) -> Iterator[Tuple[str, Iterator[bytes]]]:
    """(label, byte-chunks) of every whitelisted member, or of the file itself when it is not a ZIP."""
    if source not in WHITELIST:
        raise ArchiveError("bad_source")
    budget = budget or Budget()
    with open(path, "rb") as raw:
        head = raw.read(4)
        raw.seek(0)
        if not is_zip(head):
            # a bare JSON / ICS the person unpacked themselves: the first whitelist entry's kind
            label = "calendar" if source == "ics" else WHITELIST[source][0][0]
            yield label, _guarded(raw, budget)
            return
        try:
            zf = zipfile.ZipFile(raw)
        except (zipfile.BadZipFile, OSError, ValueError, NotImplementedError) as e:
            raise ArchiveError("bad_zip") from e
        with zf:
            infos = zf.infolist()
            if len(infos) > MAX_MEMBERS:
                raise ArchiveError("too_many_members", limit=MAX_MEMBERS)
            wanted: List[Tuple[str, zipfile.ZipInfo]] = []
            for info in infos:
                if info.is_dir() or not safe_name(info.filename):
                    continue                      # never opened, never named in a message
                for label, rx in WHITELIST[source]:
                    if rx.match(info.filename):
                        if info.flag_bits & 0x1:
                            raise ArchiveError("encrypted")
                        if info.file_size > MAX_MEMBER_READ or (
                                info.compress_size and info.file_size / info.compress_size > MAX_RATIO
                                and info.file_size > 1024 * 1024):
                            raise ArchiveError("export_too_large")
                        wanted.append((label, info))
                        break
            wanted.sort(key=lambda t: t[1].filename)
            for label, info in wanted:
                try:
                    with zf.open(info) as f:
                        yield label, _guarded(f, budget)
                except (zipfile.BadZipFile, OSError, RuntimeError, NotImplementedError) as e:
                    raise ArchiveError("bad_zip") from e


# ── a JSON array, one item at a time ────────────────────────────────────────
_STRUCT = re.compile(r'["\\{}\[\]]')
_STR_END = re.compile(r'["\\]')
_BETWEEN = re.compile(r'[\{\]\[\"]|[^\s,]')


def iter_json_array(chunks: Iterator[bytes], max_item: int = MAX_ITEM_BYTES, max_items: int = MAX_ITEMS,
                    max_depth: int = MAX_DEPTH) -> Iterator[Any]:
    """The elements of a top-level JSON array, decoded one by one. A malformed file, an item over `max_item`
    bytes or nesting deeper than `max_depth` raises ArchiveError; an item that is not valid JSON is skipped."""
    dec = codecs.getincrementaldecoder("utf-8")(errors="replace")
    state = {"started": False, "depth": 0, "in_str": False, "esc": False}
    buf: List[str] = []
    size, count = 0, 0
    item_start_in_buf = False
    pending = ""
    for chunk in chunks:
        text = pending + dec.decode(chunk)
        pending = ""
        pos = 0
        n = len(text)
        while pos < n:
            if not state["started"]:
                s = text[pos:].lstrip("\ufeff \t\r\n")
                if not s:
                    pos = n
                    break
                if s[0] != "[":
                    raise ArchiveError("not_a_list")
                state["started"] = True
                pos = n - len(s) + 1
                continue
            if state["depth"] == 0:
                # between items: skip separators until the next `{` (or `]` ends the array)
                m = _BETWEEN.search(text, pos)
                if not m:
                    pos = n
                    break
                c = m.group(0)
                if c == "]":
                    return
                if c != "{":
                    raise ArchiveError("not_a_list_of_objects")
                state["depth"], state["in_str"], state["esc"] = 1, False, False
                buf, size = ["{"], 1
                item_start_in_buf = True
                pos = m.end()
                continue
            # inside an item: jump from structural character to structural character
            seg_start = pos
            done = False
            while pos < n:
                if state["in_str"]:
                    if state["esc"]:                  # the character after a backslash, whatever it is
                        state["esc"] = False
                        pos += 1
                        continue
                    m = _STR_END.search(text, pos)
                    if not m:
                        pos = n
                        break
                    if m.group(0) == "\\":
                        state["esc"] = True
                        pos = m.end()
                        continue
                    state["in_str"] = False
                    pos = m.end()
                    continue
                m = _STRUCT.search(text, pos)
                if not m:
                    pos = n
                    break
                c = m.group(0)
                pos = m.end()
                if c == '"':
                    state["in_str"] = True
                elif c in "{[":
                    state["depth"] += 1
                    if state["depth"] > max_depth:
                        raise ArchiveError("too_deep")
                else:
                    state["depth"] -= 1
                    if state["depth"] == 0:
                        done = True
                        break
            piece = text[seg_start:pos]
            size += len(piece)
            if size > max_item:
                raise ArchiveError("item_too_large")
            buf.append(piece)
            if done:
                raw = "".join(buf)
                buf, size, item_start_in_buf = [], 0, False
                count += 1
                if count > max_items:
                    raise ArchiveError("too_many_items", limit=max_items)
                try:
                    yield json.loads(raw)
                except (ValueError, RecursionError):
                    pass
    if not state["started"] or state["depth"] != 0 or item_start_in_buf:
        raise ArchiveError("truncated")
    raise ArchiveError("truncated")


def read_text(chunks: Iterator[bytes], limit: int) -> str:
    """A small text member (an .ics) read whole, capped."""
    out, n = [], 0
    for c in chunks:
        n += len(c)
        if n > limit:
            raise ArchiveError("item_too_large")
        out.append(c)
    return b"".join(out).decode("utf-8", "replace")
