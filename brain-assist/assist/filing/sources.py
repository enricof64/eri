# SPDX-License-Identifier: MPL-2.0
"""What the filer looks at (SPEC §999.3): which things are filing ITEMS at all, and how an item is built from where it came from.

`skip_reason` is the one gate for «is this a filing item»: folders, system files, the filer's own files, oversized files and, above all,
PHOTOS. The filer is not a photo library: a picture is filed only when the Files pipeline says it is document-like (a scan, a receipt, a
screenshot of a letter: `doc_type`). Everything else is left where it is, for the photo service.

Provenance is ids only (mail id, upload id), never text. Text read from a document is DATA for the decision and is never stored.
"""
from __future__ import annotations

import os
import re
from typing import Any, Awaitable, Callable, Dict, Mapping, Optional, Tuple

from . import decide as D

SETTLE_S = int(os.getenv("FILING_SETTLE_S", "120") or 120)         # a scan or upload still being written is not touched
D_TEXT = 4000
MAX_MB = int(os.getenv("FILING_MAX_MB", "200") or 200)
SYSTEM_NAMES = frozenset({".ds_store", "thumbs.db", "desktop.ini", ".nobrain"})
IMAGE_EXT = frozenset({"jpg", "jpeg", "png", "heic", "heif", "webp", "gif", "tif", "tiff", "bmp", "raw", "dng", "cr2", "nef", "arw"})
MEDIA_EXT = frozenset({"mp4", "mov", "m4v", "avi", "mkv", "webm", "mp3", "m4a", "flac", "wav", "ogg", "opus"})
# the pipeline's classes of a picture that IS a document
DOCUMENT_IMAGE_TYPES = frozenset({"receipt", "invoice", "scan", "scanned_document", "document", "letter", "form", "id_card", "passport",
                                  "payslip", "bank_statement", "contract", "medical_report", "prescription", "tax_notice", "bill"})
SOURCES = ("mail_attachment", "eri_mailbox", "chat_export", "inbox", "phone_upload", "import_backlog")


def ext_of(name: str) -> str:
    return name.rsplit(".", 1)[-1].lower() if "." in name.lstrip(".") else ""


def is_image(name: str, mime: str = "") -> bool:
    return mime.lower().startswith("image/") or ext_of(name) in IMAGE_EXT


def skip_reason(name: str, *, mime: str = "", doc_type: str = "", is_dir: bool = False, size: int = 0, locked: bool = False,
                hidden: bool = False, doc_known: bool = True) -> Optional[str]:
    """None when the thing is a filing item, else a stable code for why it is not. `doc_known=False`: the pipeline has not been asked about this
    file yet, so a picture is not judged (a receipt photographed and a holiday photo look the same by name): ask again once `doc_type` is known."""
    low = name.lower()
    if is_dir:
        return "folder"                                  # a dropped folder is one batch card of the weekly session, never a single decision
    if low.startswith(".eri-") or low in SYSTEM_NAMES or low.startswith("~$") or low.endswith(".tmp") or low.endswith(".part"):
        return "system"
    if hidden or locked:
        return "locked"
    if size > MAX_MB * 1024 * 1024:
        return "too_big"
    if ext_of(name) in MEDIA_EXT or mime.lower().startswith(("video/", "audio/")):
        return "media"
    if doc_known and is_image(name, mime) and doc_type.lower() not in DOCUMENT_IMAGE_TYPES:
        return "photo"                                   # photos stay out of the filer: only documents, receipts and scans are filed
    return None


def settled(entry: Mapping[str, Any], now: float) -> bool:
    """Quiet for `SETTLE_S`: a file still being written is not touched. An entry with no timestamp is not settled (fail closed)."""
    t = entry.get("mtime") or entry.get("modified") or entry.get("updated_at")
    try:
        return now - float(t) >= SETTLE_S
    except (TypeError, ValueError):
        return False


def item_from_files(entry: Mapping[str, Any], space: str, doc: Optional[Mapping[str, Any]] = None, *, source: str = "inbox",
                    nobrain: Optional[bool] = None) -> D.Item:
    """An item already in Files: its entry (id, name, parent, hash, size) and the pipeline's own result for it (never re-read, never re-OCRed).
    `nobrain`: the file sits in a `.nobrain` subtree NOW. Files says so on the item (`nobrain`, inherited from the folders above); an entry
    without the field (an older server, a list row) counts as not known, i.e. not marked, as before."""
    doc = doc or {}
    if nobrain is None:
        nobrain = entry.get("nobrain") is True
    return D.Item(source=source, name=str(entry.get("name") or ""), space_from=space, folder_from=str(entry.get("parent") or "") or None,
                  doc_type=str(doc.get("doc_type") or ""), correspondent=str(doc.get("correspondent") or ""), mime=str(entry.get("mime") or ""),
                  text=str(doc.get("text") or "")[:D_TEXT], nobrain_from=nobrain, uid=str(entry.get("id") or ""), content_hash=str(entry.get("hash") or ""))



def item_from_mail(name: str, sender: str, *, text: str = "", doc_type: str = "", mime: str = "", ref: str = "") -> D.Item:
    """A mail attachment (outside Files). `ref` is `mailbox\\0message\\0attachment`: ids only. `text` is the mail index's text for it."""
    return D.Item(source="mail_attachment", name=name, sender=sender, doc_type=doc_type, mime=mime, text=text[:D_TEXT], uid=ref)


# ── fetching the bytes of an item that is not in Files yet ──────────────────

Fetcher = Callable[[str, str], Awaitable[Tuple[str, bytes]]]            # (person, ref) -> (name, bytes)
FETCHERS: Dict[str, Fetcher] = {}


class FetchError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


async def fetch_mail(person: str, ref: str) -> Tuple[str, bytes]:
    """The attachment again, through the attachment gate (nothing is saved that the gate did not deliver). Same path as SPEC §941.3.8."""
    from .. import attachment_gate
    from ..mailclient import atext_run, service as V
    from ..mailclient.routes_common import _box
    parts = ref.split("\0")
    if len(parts) != 3 or not all(re.match(r"^[A-Za-z0-9_.:~=-]{1,300}$", x) for x in parts):
        raise FetchError("bad_ref")
    if not attachment_gate.enabled():
        raise FetchError("gate_needed")
    box = await _box(person, parts[0])
    att, data = await V.attachment_bytes(box, parts[1], parts[2], atext_run.max_bytes())
    v = attachment_gate.scan(person, att.name, data, sender="", channel="share")
    if v.verdict != "delivered":
        raise FetchError("blocked")
    return att.name, data


FETCHERS["mail_attachment"] = fetch_mail


def outside(source: str) -> bool:
    """True when an item of this source is not in Files yet: its card carries a reference and the bytes are fetched again on the person's yes."""
    return source in D.OUTSIDE_SOURCES


def fetcher(source: str) -> Optional[Fetcher]:
    """The fetcher of an outside source. The adapters register theirs (`eri_mailbox`, ...) when imported; the import is here, inside the
    function, because adapters -> proposer -> sources would close an import cycle at module level."""
    from . import adapters as _adapters  # noqa: F401
    return FETCHERS.get(source)
