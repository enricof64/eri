# SPDX-License-Identifier: MPL-2.0
"""Import a person's OLD mail from a file into a mailbox store, as an `import` source (ERI Mail, "mail from a file").

Reads **mbox / mboxrd**, a **directory of `.eml`** files and a **Google Takeout** zip (read member by member as a stream, never
extracted). A `.pst` file is refused with a stable code: no permissively licensed reader exists for it here (see
`docs/dev/eri-mail-import.md`).

Contract:

* **Dry run first.** `run_import(..., dry_run=True)` (the default) reads everything and writes NOTHING: it returns counts so the
  person sees how much is new, how much is already there and how much space it needs, before a single byte is stored.
* **Idempotent.** A message is identified by its Message-ID and its date (a hash of both, namespaced `f:`; a message without a
  Message-ID by a hash of its bytes). Running the same file twice adds nothing; a message already stored under another id of
  the same mailbox (`MailStore.find_match`) or seen twice in the file is counted as a duplicate and skipped.
* **Counts only.** The report holds numbers. No subject, address, label name or path is in it, in an error or in a log line.
* **Quiet.** Only `MailStore.upsert` / `put_blob` / `tag` are called: no push, no rule, no model, nothing is sent to a provider.
* **Labels become tags.** Google's `X-Gmail-Labels` (and `X-Keywords`) are stored as local tags. `Unread` and `Starred` set the
  flags instead; `Spam` / `Trash` messages are skipped unless the person asks for them. With no unread signal an imported
  message is read (an archive must not flood the unread counters).
* **Bounded.** One message is capped (`max_message_mb`), a zip member by its compression ratio and total size, the store by
  the free space guard and an optional byte quota. A run that hits a limit stops with a stable reason; running again resumes
  because every stored message is skipped.
"""
from __future__ import annotations

import csv
import hashlib
import io
import logging
import os
import re
import zipfile
from dataclasses import dataclass
from datetime import timezone
from email.utils import parsedate_to_datetime
from typing import Any, Callable, Dict, Iterator, List, Optional, Set, Tuple

from . import backend as B
from . import crypto, store as S
from . import threads as T
from .adapters import mime as M
from .adapters.imap import _snippet, thread_id_of
from .. import mail_triage

log = logging.getLogger("brain-assist.mailclient.import_file")

CONTAINER = "import"
SOURCE = "import"
MAX_MESSAGE_MB = 25
BATCH = 200
#: a zip member that inflates more than this is refused (mail compresses ~10:1; a bomb is 1000:1 and up)
MAX_ZIP_RATIO = 500
MAX_ZIP_TOTAL = 200 * 1024 ** 3
#: the longest chunk read at once: a «line» of an mbox with no newline is consumed in pieces of this size, never whole
MAX_LINE = 1024 * 1024
#: a zip member this small is never judged by its ratio (a zero-filled 1 MB member compresses 1000:1 and is harmless);
#: every OTHER member is, whatever its name, and the streams are capped at the declared size
RATIO_FLOOR = 1024 ** 2
MAX_ZIP_MEMBERS = 50_000
_FROM_LINE = re.compile(rb"^From \S+")
_ESCAPED_FROM = re.compile(rb"^>(>*From )")
#: Gmail system labels that carry no tag: they set a flag, or the message is not imported at all
_FLAG_LABELS = {"unread", "opened", "starred"}
_JUNK_LABELS = {"spam", "trash"}


class ImportError_(Exception):
    """A refusal with a stable `code` (`import.*`); the text never holds a path, a name or mail content."""

    def __init__(self, code: str, message: str = ""):
        super().__init__(message or code)
        self.code = code


@dataclass
class Raw:
    raw: bytes                  # b"" when `oversize`
    size: int
    oversize: bool = False
    from_line_date: str = ""    # the mbox `From ` line's date, a last-resort message date


@dataclass
class Report:
    dry_run: bool = True
    sources: int = 0            # mbox files / zip members / directories read
    messages: int = 0           # messages read
    new: int = 0                # would be stored (dry run) / stored (run)
    duplicate_in_store: int = 0
    duplicate_in_file: int = 0
    skipped_junk: int = 0       # Gmail Spam / Trash
    too_large: int = 0
    unreadable: int = 0         # not a message at all
    bytes_new: int = 0          # raw bytes of the new messages (what `full` storage will need, before sealing overhead)
    labels_distinct: int = 0    # how many different labels: the names are never reported
    oldest: str = ""            # dates only (YYYY-MM-DD)
    newest: str = ""
    stopped: str = ""           # "" | disk_low | quota_reached | canceled

    def as_dict(self) -> Dict[str, Any]:
        return dict(self.__dict__)


# ── readers: each yields `Raw` and never loads more than one message ─────────────────────────────────────────────

def iter_mbox(fh: Any, *, max_bytes: int) -> Iterator[Raw]:
    """mbox / mboxrd from a binary stream. A message starts at a `From ` line at the top of the file or after a blank line;
    inside a message `>From ` lines lose one `>` (mboxrd). Line endings are kept as they are."""
    buf: List[bytes] = []
    size, over, prev_blank, started, fdate = 0, False, True, False, ""

    def done() -> Raw:
        return Raw(b"" if over else b"".join(buf), size, over, fdate)

    cont = False                # the previous chunk was a piece of a line longer than MAX_LINE: this one is not a line start
    while True:
        line = fh.readline(MAX_LINE)
        if not line:
            break
        was_cont, cont = cont, len(line) >= MAX_LINE and not line.endswith(b"\n")
        if was_cont:
            if started:
                size += len(line)
                if size > max_bytes:
                    over, buf = True, []
                elif not over:
                    buf.append(line)
            continue
        if prev_blank and _FROM_LINE.match(line):
            if started and (buf or over):
                yield done()
            buf, size, over, started = [], 0, False, True
            fdate = line.split(None, 2)[2].decode("ascii", "replace").strip() if len(line.split(None, 2)) > 2 else ""
            prev_blank = False
            continue
        if not started:
            prev_blank = line.strip() == b"" and not cont
            continue            # junk before the first `From ` line
        prev_blank = line.strip() == b"" and not cont
        line = _ESCAPED_FROM.sub(rb"\1", line)
        size += len(line)
        if size > max_bytes:
            over, buf = True, []
        elif not over:
            buf.append(line)
    if started and (buf or over):
        yield done()


def iter_eml_dir(root: str, *, max_bytes: int) -> Iterator[Raw]:
    """Every `.eml` below `root`, sorted, symlinks never followed (a link could point out of the directory)."""
    for base, dirs, files in os.walk(root, followlinks=False):
        dirs.sort()
        for name in sorted(files):
            if not name.lower().endswith(".eml"):
                continue
            p = os.path.join(base, name)
            if os.path.islink(p):
                continue
            try:
                n = os.path.getsize(p)
                if n > max_bytes:
                    yield Raw(b"", n, True)
                    continue
                with open(p, "rb") as fh:
                    data = fh.read(max_bytes + 1)               # a file that grew since getsize cannot exceed the cap
                if len(data) > max_bytes:
                    yield Raw(b"", len(data), True)
                    continue
                yield Raw(data, len(data))
            except OSError:
                yield Raw(b"", 0, False)       # unreadable: counted, never named


def iter_takeout(path: str, *, max_bytes: int) -> Iterator[Tuple[int, Iterator[Raw]]]:
    """A Takeout zip: one `(1, messages)` per `.mbox` member, read as a stream. The archive is never extracted."""
    try:
        zf = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError):
        raise ImportError_("import.bad_archive", "the archive could not be read") from None
    with zf:
        members = [i for i in zf.infolist() if not i.is_dir()]
        if len(members) > MAX_ZIP_MEMBERS:
            raise ImportError_("import.bad_archive", "the archive has too many entries")
        if sum(i.file_size for i in members) > MAX_ZIP_TOTAL:
            raise ImportError_("import.archive_too_large", "the archive is too large")
        for i in members:              # EVERY member, not only the mbox ones and not only the big ones
            if i.file_size > RATIO_FLOOR and (not i.compress_size or i.file_size / i.compress_size > MAX_ZIP_RATIO):
                raise ImportError_("import.bad_archive", "the archive looks like a decompression bomb")
        for i in members:
            if not i.filename.lower().endswith(".mbox"):
                continue
            with zf.open(i) as fh:
                yield 1, iter_mbox(_Capped(fh, i.file_size), max_bytes=max_bytes)


class _Capped:
    """A zip member stream that refuses to inflate past the size its header declared (a lying header is a bomb)."""

    def __init__(self, fh: Any, limit: int):
        self._fh, self._left = fh, int(limit) + 1

    def readline(self, n: int = -1) -> bytes:
        n = MAX_LINE if n is None or n < 0 else n
        line = self._fh.readline(min(n, self._left))
        self._left -= len(line)
        if self._left <= 0:
            raise ImportError_("import.bad_archive", "the archive looks like a decompression bomb")
        return line


def _is_pst(path: str) -> bool:
    try:
        with open(path, "rb") as fh:
            return fh.read(4) == b"!BDN"
    except OSError:
        return False


def iter_source(path: str, *, max_bytes: int) -> Iterator[Tuple[int, Iterator[Raw]]]:
    """`(sources, messages)` chunks for a path: a directory, a Takeout `.zip`, a single `.eml`, an mbox. `.pst` is refused."""
    if os.path.isdir(path):
        yield 1, iter_eml_dir(path, max_bytes=max_bytes)
    elif not os.path.isfile(path):
        raise ImportError_("import.not_found", "nothing to import there")
    elif path.lower().endswith(".pst") or _is_pst(path):
        raise ImportError_("import.pst_unsupported", "Outlook .pst files are not supported: export to mbox first")
    elif path.lower().endswith(".zip"):
        yield from iter_takeout(path, max_bytes=max_bytes)
    elif path.lower().endswith(".eml"):
        yield 1, iter_eml_dir_file(path, max_bytes=max_bytes)
    else:
        def mbox() -> Iterator[Raw]:
            with open(path, "rb") as fh:
                yield from iter_mbox(fh, max_bytes=max_bytes)
        yield 1, mbox()


def iter_eml_dir_file(path: str, *, max_bytes: int) -> Iterator[Raw]:
    n = os.path.getsize(path)
    if n > max_bytes:
        yield Raw(b"", n, True)
        return
    with open(path, "rb") as fh:
        data = fh.read(max_bytes + 1)
    yield Raw(b"" if len(data) > max_bytes else data, len(data), len(data) > max_bytes)


# ── one message → an Envelope ────────────────────────────────────────────────────────────────────────────────

def parse_labels(value: str) -> List[str]:
    """Google's `X-Gmail-Labels`: comma separated, a name with a comma is double-quoted. Garbled input yields what could be read."""
    out: List[str] = []
    try:
        for row in csv.reader(io.StringIO(value or ""), skipinitialspace=True):
            out.extend(x.strip() for x in row)
    except csv.Error:
        out = [x.strip() for x in (value or "").split(",")]
    return [re.sub(r"[\x00-\x1f]", "", x)[:60] for x in out if x.strip()]


def _head(raw: bytes) -> bytes:
    m = re.search(rb"\r?\n\r?\n", raw)
    return raw[: m.start()] if m else raw


def _date_of(hdr: Dict[str, str], from_line: str) -> str:
    d = M.iso_date(hdr.get("date", ""))
    if d:
        return d
    rec = hdr.get("received", "")
    if ";" in rec:
        d = M.iso_date(rec.rsplit(";", 1)[1].strip())
        if d:
            return d
    try:
        dt = parsedate_to_datetime(from_line) if from_line else None
        if dt is not None:
            return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00")
    except (TypeError, ValueError, IndexError):
        pass
    return ""


def message_key(message_id: str, date: str, raw: bytes) -> str:
    """The stable id of an imported message: Message-ID + date, or the bytes when there is no Message-ID."""
    basis = f"{message_id.strip().lower()}|{date}".encode() if message_id.strip() else b"raw|" + hashlib.sha256(raw).digest()
    return "f:" + hashlib.sha256(basis).hexdigest()[:32]


def to_envelope(item: Raw) -> Tuple[B.Envelope, List[str], bool]:
    """`(envelope, tags, junk)` (junk: Gmail Spam or Trash). Raises `ValueError` for bytes that are not a message (no header at all)."""
    head = _head(item.raw)
    if b":" not in head[:2000]:
        raise ValueError("no header")
    hdr = M.headers_of(head + b"\r\n\r\n")
    if not (hdr.get("from") or hdr.get("subject") or hdr.get("message-id") or hdr.get("date")):
        raise ValueError("no header")
    date = _date_of(hdr, item.from_line_date)
    fname, faddr = M.from_parts(hdr.get("from", ""))
    labels = parse_labels(hdr.get("x-gmail-labels", ""))
    low = {x.lower() for x in labels}
    status = hdr.get("status", "") + hdr.get("x-status", "")
    moz = 0
    try:
        moz = int(hdr.get("x-mozilla-status", "0").strip() or "0", 16)
    except ValueError:
        pass
    unread = ("unread" in low or ("status" in hdr and "R" not in hdr["status"].upper())
              or ("x-mozilla-status" in hdr and not moz & 0x0001))
    flagged = "starred" in low or "F" in status.upper() or bool(moz & 0x0004)
    tags = [x for x in labels if x.lower() not in _FLAG_LABELS]
    tags += [k for k in re.split(r"[,\s]+", hdr.get("x-keywords", "")) if k][:20]
    tags = list(dict.fromkeys(t[:60] for t in tags))
    ctype = hdr.get("content-type", "").lower()
    mid = hdr.get("message-id", "")
    msg = mail_triage.Msg(headers=hdr, folder="spam" if "spam" in low else "all", thrid="", uid=0)
    env = B.Envelope(
        id=message_key(mid, date, item.raw), thread_id=thread_id_of(hdr), from_name=fname, from_addr=faddr,
        to=M.addrs(hdr.get("to", "")), cc=M.addrs(hdr.get("cc", "")), subject=hdr.get("subject", ""),
        snippet=_snippet(head, item.raw[len(head):].lstrip(b"\r\n")[:2048]), date=date, seen=not unread, flagged=flagged,
        has_attachment=("multipart/mixed" in ctype or "multipart/report" in ctype), containers=[CONTAINER], size=item.size,
        message_id=mid, in_reply_to=hdr.get("in-reply-to", ""), list_id=hdr.get("list-id", ""),
        references=T.message_ids(hdr.get("references", "")), msg=msg)
    return env, tags, bool(low & _JUNK_LABELS)


# ── the run ──────────────────────────────────────────────────────────────────────────────────────────────────

def run_import(st: S.MailStore, path: str, *, dry_run: bool = True, keep_raw: bool = True, include_junk: bool = False,
               max_message_mb: int = MAX_MESSAGE_MB, max_bytes: int = 0,
               verdict: Optional[Callable[[B.Envelope], Tuple[str, float, str, int]]] = None,
               check_space: Callable[[], Any] = S.check_dir,
               should_stop: Optional[Callable[[], bool]] = None,
               on_progress: Optional[Callable[[Report], None]] = None) -> Report:
    """Read `path` and (unless `dry_run`) store what is new. Returns counts only. `keep_raw` stores the sealed message bytes (the
    only copy of the body, since there is no provider to fetch it from): switch it off only for an index-only import.
    `max_bytes` stops the run when the stored blobs reach it (0 = no quota). `should_stop` is asked between batches (and every
    `BATCH` messages of a dry run): true ends the run with `stopped="canceled"`. `on_progress` gets the live report at the same
    points (counts only); both are for a caller that runs this in a thread and shows progress or offers a cancel button."""
    cap = max(1, int(max_message_mb)) * 1024 * 1024
    rep = Report(dry_run=dry_run)
    seen_ids: Set[str] = set()
    labels: Set[str] = set()
    batch: List[Tuple[B.Envelope, List[str], bytes]] = []

    def flush() -> None:
        if not batch:
            return
        with st.bulk():
            for env, tags, raw in batch:
                st.upsert(env, verdict(env) if verdict else None)
                for t in tags:
                    st.tag(env.id, t)
                if keep_raw:
                    st.put_blob(env.id, raw)
        batch.clear()

    try:
        for n_src, items in iter_source(path, max_bytes=cap):
            rep.sources += n_src
            for item in items:
                rep.messages += 1
                if dry_run and rep.messages % BATCH == 0:
                    if on_progress:
                        on_progress(rep)
                    if should_stop and should_stop():
                        rep.stopped = "canceled"
                        break
                if item.oversize:
                    rep.too_large += 1
                    continue
                try:
                    env, tags, junk = to_envelope(item)
                except ValueError:
                    rep.unreadable += 1
                    continue
                if junk and not include_junk:
                    rep.skipped_junk += 1
                    continue
                if env.id in seen_ids:
                    rep.duplicate_in_file += 1
                    continue
                seen_ids.add(env.id)
                if st.known([env.id]) or st.find_match(env):
                    rep.duplicate_in_store += 1
                    continue
                rep.new += 1
                rep.bytes_new += item.size
                labels.update(t.lower() for t in tags)
                day = env.date[:10]
                if day:
                    rep.oldest = min(rep.oldest or day, day)
                    rep.newest = max(rep.newest, day)
                if dry_run:
                    continue
                batch.append((env, tags, item.raw))
                if len(batch) >= BATCH:
                    try:
                        check_space()
                    except crypto.StoreUnavailable:
                        rep.stopped = "disk_low"
                        break
                    flush()
                    if on_progress:
                        on_progress(rep)
                    if max_bytes and st.blob_totals()["bytes"] >= max_bytes:
                        rep.stopped = "quota_reached"
                        break
                    if should_stop and should_stop():
                        rep.stopped = "canceled"
                        break
            if rep.stopped:
                break
        if not dry_run:
            if not rep.stopped and should_stop and should_stop():
                rep.stopped = "canceled"
            if not rep.stopped:
                try:
                    check_space()
                except crypto.StoreUnavailable:
                    rep.stopped = "disk_low"
            if not rep.stopped:
                flush()
            st.set_state(import_last=str(rep.new))
            st.audit("import.done", rep.new)
    finally:
        rep.labels_distinct = len(labels)
    if on_progress:
        on_progress(rep)
    log.info("mail import: dry_run=%s messages=%d new=%d dup=%d", dry_run, rep.messages, rep.new,
             rep.duplicate_in_store + rep.duplicate_in_file)
    return rep
