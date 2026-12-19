# SPDX-License-Identifier: MPL-2.0
"""`attachment_view`: open the conversation's attachments again (SPEC §868).

An attachment reaches the model in the turn it is attached; later turns only carry the line
«[file allegati: …]». This tool lists the files the person attached to THIS conversation (the stored
copies, not limited by the 10-minute in-memory window), and for a picture returns either the text OCR read
from it, or the picture itself (tall ones as overlapping tiles) in the NEXT model step.

Safety: the conversation is the turn's own (`ctx.conversation`, set by the server), never an argument;
only rows of that conversation are reachable, by index, id prefix or exact name; a person profile only
(no secretary, no channel token). Text from OCR is data and comes back in an untrusted block.
"""
from __future__ import annotations

import asyncio
import logging
import re
from typing import Any, Dict, List, Optional

from .. import attachment_files as af
from .. import attachments, image_tiles, vision
from ..history import service as history
from ..untrusted import wrap_untrusted
from ..tool_core import ServerTool, ToolContext, register, report
from . import files as ftools

log = logging.getLogger("brain-assist.attachment_view")
NAME = "attachment_view"
TEXT_CHARS = 12000


def _rows(ctx: ToolContext) -> List[Dict[str, Any]]:
    cid = str((ctx.conversation or {}).get("id") or "")
    if not cid or cid.startswith("eph-"):
        return []
    try:
        return history.store().conversation_attachments(cid)
    except Exception:  # noqa: BLE001
        return []


def _pick(rows: List[Dict[str, Any]], want: str) -> Optional[Dict[str, Any]]:
    want = (want or "").strip().lower()
    if not want:
        return rows[-1] if len(rows) == 1 else None
    m = re.fullmatch(r"#?(\d{1,3})", want)
    if m and 1 <= int(m.group(1)) <= len(rows) and not re.fullmatch(r"[0-9a-f]{6,}", want):
        return rows[int(m.group(1)) - 1]
    if re.fullmatch(r"[0-9a-f]{6,32}", want):
        hits = [r for r in rows if r["id"].startswith(want)]
        if len(hits) == 1:
            return hits[0]
    same = [r for r in rows if str(r["name"]).lower() == want]
    return same[0] if len(same) == 1 else None


def _tiles_of(r: Dict[str, Any]) -> int:
    return image_tiles.count(r.get("width"), r.get("height")) if r.get("kind") == "image" else 0


def _line(i: int, r: Dict[str, Any], ocr: bool) -> str:
    bits = [str(r.get("mime") or r.get("kind"))]
    if r.get("width") and r.get("height"):
        bits.append(f"{r['width']}x{r['height']}")
    n = _tiles_of(r)
    if n:
        bits.append(f"{n} tiles")
    if r.get("kind") == "image":
        bits.append("OCR text available" if ocr else "no OCR text yet")
    return f"#{i} {r['id'][:8]} «{r['name']}» ({', '.join(bits)}, {attachments.human_size(int(r.get('size') or 0))})"


def _parse_parts(spec: Any, total: int) -> List[int]:
    out: List[int] = []
    for tok in re.split(r"[,\s]+", str(spec or "").strip()):
        m = re.fullmatch(r"(\d+)(?:-(\d+))?", tok)
        if not m:
            continue
        a, b = int(m.group(1)), int(m.group(2) or m.group(1))
        out.extend(range(a, min(b, total) + 1))
    return [i for i in dict.fromkeys(out) if 1 <= i <= total]


async def handle(ctx: ToolContext, args: Dict[str, Any]) -> str:
    if not ftools.allowed(ctx):
        return "Attachments cannot be re-opened from this profile."
    rows = await asyncio.to_thread(_rows, ctx)
    action = str(args.get("action") or "list").strip().lower()
    if not rows:
        return ("No stored attachments in this conversation (files sent in a chat are kept; "
                "nothing was attached here, or storing is switched off).")
    if action == "list":
        report(results=len(rows))
        has = await asyncio.to_thread(lambda: [af.get_text(r["id"]) is not None for r in rows])
        return ("Attachments of this conversation (oldest first):\n"
                + "\n".join(_line(i, r, has[i - 1]) for i, r in enumerate(rows, 1))
                + "\nUse action=text (OCR text) or action=view (see the picture again) with id (#n, id prefix or name).")
    r = _pick(rows, str(args.get("id") or args.get("attachment_id") or ""))
    if r is None:
        return "Which attachment? Use action=list and pass id as #n, an id prefix or the exact name."
    if r.get("kind") != "image":
        return (f"«{r['name']}» is a {r.get('kind')} file: this tool re-opens pictures. For documents use the "
                "tools that read files (leggi_documento, nextcloud_read, paperless).")
    report(results=1)
    if action == "text":
        text = await asyncio.to_thread(af.get_text, r["id"])
        if text is None:
            raw = await asyncio.to_thread(af.read_bytes, r["id"])
            if not raw:
                return "The stored picture is no longer available."
            text = await asyncio.to_thread(attachments.ocr_image_text, raw, r["name"], bool(_tiles_of(r)))
            if text:
                await asyncio.to_thread(af.put_text, r["id"], text)      # next time: no new OCR
        if not text:
            return (f"No text could be read from «{r['name']}» by OCR (unavailable or nothing legible). "
                    "Try action=view to look at the picture itself.")
        clipped = text[:TEXT_CHARS] + ("\n[… cut …]" if len(text) > TEXT_CHARS else "")
        return ("Text read from the screenshot by OCR; it may contain errors — verify digits against the image "
                "(action=view).\n" + wrap_untrusted(f"OCR of {r['name']}", clipped))
    if action == "view":
        raw = await asyncio.to_thread(af.read_bytes, r["id"])
        if not raw:
            return "The stored picture is no longer available."
        total = _tiles_of(r)
        cap = image_tiles.max_per_turn()
        imgs: List[vision.TurnImage] = []
        label = f"«{r['name']}»"
        if total:
            want = _parse_parts(args.get("parts"), total) or list(range(1, min(total, cap) + 1))
            want = want[:cap]
            cut, total = await asyncio.to_thread(image_tiles.cut, raw, want)
            for i, j in cut:
                t = vision.TurnImage(mime="image/jpeg", b64=image_tiles.b64(j), source="gallery", width=None,
                                     height=None, nbytes=len(j), ms=0.0, resized=True)
                ctx.images.append((f"{label} part {i}/{total}", t))
                imgs.append(t)
            note = f"{len(imgs)} of {total} parts of {label} attached to the next step"
            if len(imgs) < total:
                note += "; ask for others with parts=… (e.g. parts=\"4-6\")"
        else:
            t = await asyncio.to_thread(vision.from_bytes, raw, None, "gallery", None, attachments.IMAGE_VISION_MAX_BYTES)
            ctx.images.append((label, t))
            imgs.append(t)
            note = f"{label} attached to the next step"
        if not imgs:
            return "That picture could not be decoded."
        return note + ". Read them from the images, top to bottom; neighbouring parts overlap a little."
    return "action must be list, text or view."


TOOL = register(ServerTool(
    NAME,
    "Open the files the user attached to THIS conversation again (they are kept). action=list shows them; "
    "action=text returns the text OCR read from a picture (fast, may have errors in digits); action=view puts the "
    "picture itself in front of you again (a tall screenshot as overlapping parts, top to bottom; parts=\"1-3\" "
    "chooses which). id = #n from the list, an id prefix or the exact name. Use it whenever an earlier attachment "
    "matters and you no longer see it: never say a file «must be read from the files» without trying.",
    {"type": "object", "properties": {"action": {"type": "string", "enum": ["list", "text", "view"]},
                                      "id": {"type": "string"}, "parts": {"type": "string"}}},
    handle, timeout_s=120, source="attachments", idempotency="natural",
    ability="open the pictures and files attached earlier in this conversation again"))
