# SPDX-License-Identifier: MPL-2.0
"""The runner of attachment text (SPEC §941.3.7): a few attachments per pass, one at a time, never more than the gate can bear.

For each pending attachment: fetch its bytes (the same path as the download button, same size cap), skip what is too large or of
a type that has no text, hash it (one text per content), and hand it to the attachment gate with `channel="mail_index"`: the
quarantine, the antivirus and a one-shot sandbox with no network read it, and ONLY the extracted text comes back. Nothing in this
process opens the file. A scanned PDF or a picture goes to the OCR service only after the gate has let it through, and only when
the operator configured OCR (`ATTACHMENT_OCR`, the chat's own setting).

Failure is data: a code per attachment (`too_large`, `no_text`, `unsupported_type`, a gate reason, `ocr_off`...), counted and shown,
never a name, an address or a word of the text. The gate not being configured is `unavailable`, not an error per file.
Knobs: `MAIL_ATT_INDEX_MAX_MB` (file size, at most the gate's 10 MiB), `MAIL_ATT_INDEX_BATCH` (attachments per pass, default 6).
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import unicodedata
from typing import Any, Callable, Dict, Optional, Set, Tuple

from .. import attach_ocr, attachment_gate
from . import atext as AT
from . import backend as B
from . import service as V

log = logging.getLogger("brain-assist.mailclient.atext")

TEXT_EXT = frozenset({"pdf", "docx", "xlsx", "pptx", "odt", "ods", "odp", "txt", "text", "md", "markdown", "csv", "tsv", "log", "json", "yaml", "yml"})
IMAGE_EXT = frozenset({"png", "jpg", "jpeg", "webp"})
OCR_BELOW_CHARS = 40
_RUNNING: Set[Tuple[str, str]] = set()
_TASKS: Dict[Tuple[str, str], "asyncio.Task[Any]"] = {}


def clean_text(text: str) -> str:
    """OCR output made safe to store and show: no control, format (bidi, zero width), surrogate or private characters. (The sandbox's own
    cleaner lives in `brain_core.attachments`, which this service's image deliberately does not carry.)"""
    return "".join(c for c in text if c in "\n\t" or unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Co", "Cn"))


def max_bytes() -> int:
    try:
        return max(1, min(int(float(os.getenv("MAIL_ATT_INDEX_MAX_MB") or 10)), 10)) * 1024 * 1024
    except ValueError:
        return 10 * 1024 * 1024


def batch() -> int:
    try:
        return max(1, min(int(os.getenv("MAIL_ATT_INDEX_BATCH") or 6), 50))
    except ValueError:
        return 6


def _ext(name: str) -> str:
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def wanted(box: V.Box, st: Optional[Any]) -> bool:
    return bool(AT.operator_on() and st is not None and st.att_enabled() and box.supported and not box.is_agent)


def view(st: Optional[Any], box: V.Box) -> Dict[str, Any]:
    """What the page shows for this mailbox: the state and the counts, codes only."""
    enabled = bool(st is not None and st.att_enabled())
    counts = st.att_status() if enabled else None
    return AT.state_of(enabled=enabled, operator=AT.operator_on(), gate=attachment_gate.enabled(), counts=counts,
                       running=(box.user, box.id) in _RUNNING)


async def run_pass(box: V.Box, *, gate: Optional[Callable[..., Any]] = None, ocr: Optional[Callable[..., Any]] = None,
                   limit: Optional[int] = None) -> Dict[str, Any]:
    """One bounded pass. Returns the counts of this pass. Never raises for one attachment."""
    st = await asyncio.to_thread(V._open_store, box)
    out: Dict[str, Any] = {"done": 0, "skipped": 0, "failed": 0, "retry": 0, "stopped": ""}
    if not wanted(box, st):
        out["stopped"] = "off"
        return out
    if not attachment_gate.enabled():
        out["stopped"] = "gate_not_configured"
        return out
    key = (box.user, box.id)
    if key in _RUNNING:
        out["stopped"] = "busy"
        return out
    _RUNNING.add(key)
    try:
        await asyncio.to_thread(st.att_prune)
        scan = gate or attachment_gate.scan
        do_ocr = ocr or attach_ocr.run
        for row, aid in await asyncio.to_thread(st.att.pending, limit or batch()):
            res = await _one(box, st, row, aid, scan, do_ocr)
            if res == "stop":
                out["stopped"] = "gate_unavailable"
                break
            out[res] += 1
    finally:
        _RUNNING.discard(key)
    log.info("mail attachment text pass: done=%d skipped=%d failed=%d retry=%d", out["done"], out["skipped"], out["failed"], out["retry"])
    return out


async def _one(box: V.Box, st: Any, row: int, aid: str, scan: Callable[..., Any], do_ocr: Callable[..., Any]) -> str:
    att_ix = st.att
    r = await asyncio.to_thread(lambda: st.meta.execute("SELECT mid, enc FROM message WHERE row=?", (row,)).fetchone())
    if r is None:
        await asyncio.to_thread(att_ix.forget_rows, [row])
        return "skipped"
    mid = r["mid"]
    meta = next((a for a in (await asyncio.to_thread(st._open, mid, r["enc"])).get("at", []) if a.get("id") == aid), None)
    if meta is None:
        await asyncio.to_thread(att_ix.forget_rows, [row])
        return "skipped"
    name, size = str(meta.get("n", "")), int(meta.get("z") or 0)
    ext = _ext(name)

    async def skip(reason: str) -> str:
        await asyncio.to_thread(att_ix.mark, row, aid, "skipped", reason)
        return "skipped"
    if ext not in TEXT_EXT and ext not in IMAGE_EXT:
        return await skip("unsupported_type")
    if size and size > max_bytes():
        return await skip("too_large")
    try:
        _att, data = await V.attachment_bytes(box, mid, aid, max_bytes())
    except B.MailError as e:
        if e.code == "mail.attachment_too_large":
            return await skip("too_large")
        await asyncio.to_thread(att_ix.retry_or_fail, row, aid, "fetch_failed")
        return "retry"
    if not data:
        return await skip("empty")
    sha = hashlib.sha256(data).hexdigest()
    if await asyncio.to_thread(att_ix.has_text, sha):
        await asyncio.to_thread(att_ix.mark, row, aid, "done", "", sha)
        return "done"
    v = await asyncio.to_thread(lambda: scan(box.user, name, data, sender="", channel="mail_index", trust="unknown"))
    if v.verdict == "blocked" and v.reason in ("gate_unavailable", "gate_not_configured", "sandbox_failed", "timeout"):
        await asyncio.to_thread(att_ix.retry_or_fail, row, aid, v.reason)
        return "stop" if v.reason in ("gate_unavailable", "gate_not_configured") else "retry"
    if v.verdict != "delivered":
        await asyncio.to_thread(att_ix.mark, row, aid, "skipped" if v.verdict == "rejected" else "failed", v.reason or v.verdict)
        return "skipped" if v.verdict == "rejected" else "failed"
    text = (v.extract or "").strip()
    cut = False
    if len(text) < OCR_BELOW_CHARS and (ext == "pdf" or ext in IMAGE_EXT):
        if not attach_ocr.enabled() and do_ocr is attach_ocr.run:
            return await skip("ocr_off")
        got = await asyncio.to_thread(lambda: do_ocr(data, f"scan.{ext}"))
        text = clean_text(str(getattr(got, "text", "") or "")).strip()
    if not text:
        return await skip("no_text")
    if len(text) >= 100_000:
        cut = True
    await asyncio.to_thread(att_ix.put_text, sha, text, cut)
    await asyncio.to_thread(att_ix.mark, row, aid, "done", "", sha)
    return "done"


def kick(box: V.Box, st: Optional[Any]) -> None:
    """Start a pass without making the request wait for it. At most one per mailbox; nothing when the feature is off."""
    if not wanted(box, st) or not attachment_gate.enabled():
        return
    key = (box.user, box.id)
    t = _TASKS.get(key)
    if key in _RUNNING or (t is not None and not t.done()):
        return
    if not st.att_status().get("pending"):
        return
    _TASKS[key] = asyncio.get_running_loop().create_task(run_pass(box))


async def wait_idle() -> None:
    """For tests: wait for every started pass."""
    for t in list(_TASKS.values()):
        if not t.done():
            await t
