# SPDX-License-Identifier: MPL-2.0
"""More share sources for ERI Share (contract: `share_sources.py`, `docs/dev/share-sources.md`): the second producers and the read-only adapters.

`finance_report`   a rendered report of the person's own finance views (net worth, allocation...), as a Markdown file. Producer `finance`
`brain_export`     a dossier of up to 20 Second Brain documents the person may read, as one Markdown file. Producer `brain`
`mail_attachment`  one attachment of a message in a mailbox of the person. It goes through the attachment gate BEFORE it is copied
`paperless`        the original file of a Paperless document the person may read
`photo`            one photo or video of the person's own photo library

Every adapter is READ-ONLY toward its source: it fetches bytes with the person's own access and hands them to `share_sources.materialize_and_share`,
which copies them into the person's own Files and makes the link through the Files share-link API (expiry, scan, hold and limits are the Files
server's). Nothing here talks to the gateway, and nothing leaves without an explicit act of the person: these kinds are only reached through the
staged-and-approved `share_stage` / `share_create` flow or the authenticated share routes, never from a job.

Each kind is OFF unless its own switch is on (`SHARE_PRODUCER_FINANCE`, `SHARE_PRODUCER_BRAIN`, `SHARE_SOURCE_MAIL`, `SHARE_SOURCE_PAPERLESS`,
`SHARE_SOURCE_PHOTOS`: 1/true/yes/on). A switched-off kind answers 409 `share.source_off`, whatever the caller."""
from __future__ import annotations

import asyncio
import datetime as _dt
import logging
import os
import re
from typing import Any, Dict, List

import httpx

from . import attachment_gate, brain, http, share_sources
from .artifacts import spec
from .errors import ApiError
from .share_sources import Payload, Policy, Resolved

log = logging.getLogger("brain-assist.share-producers")

FLAGS = {"finance_report": "SHARE_PRODUCER_FINANCE", "brain_export": "SHARE_PRODUCER_BRAIN", "mail_attachment": "SHARE_SOURCE_MAIL",
         "paperless": "SHARE_SOURCE_PAPERLESS", "photo": "SHARE_SOURCE_PHOTOS"}
LABELS = {"finance_report": "ERI Finance (a report, saved to ERI Files first)", "brain_export": "the Second Brain (a dossier, saved to ERI Files first)",
          "mail_attachment": "a mail attachment (scanned, then saved to ERI Files first)", "paperless": "Paperless (saved to ERI Files first)",
          "photo": "your photos (saved to ERI Files first)"}
FINANCE_VIEWS = ("net-worth", "allocation", "overview", "cashflow", "goals")
MAX_DOSSIER = 20
_UUID = re.compile(r"^[0-9a-fA-F-]{36}$")
_PL_ID = re.compile(r"^(?:paperless:)?(\d{1,12})$")
_SEG = re.compile(r"^[A-Za-z0-9_.@:+\-]{1,200}$")


def on(kind: str) -> bool:
    return (os.getenv(FLAGS[kind]) or "").strip().lower() in ("1", "true", "yes", "on")


def enabled_kinds() -> List[str]:
    """The kinds a client may offer right now."""
    return [k for k in FLAGS if on(k)]


def _need(kind: str) -> None:
    if not on(kind):
        raise ApiError(409, "share.source_off", "This kind of item cannot be shared with a link on this server.")


def _cap() -> int:
    return share_sources.max_bytes(Policy())


def _title_of(name: str) -> str:
    return name.rsplit(".", 1)[0][:30] or "file"


# ── finance ─────────────────────────────────────────────────────────────────

def _md_escape(v: Any) -> str:
    s = re.sub(r"[\x00-\x1f\x7f]", " ", str(v))
    return re.sub(r"([\\`*_{}\[\]<>#|!~])", r"\\\1", s).strip()[:300]


def _flatten(v: Any, prefix: str, out: List[List[str]], depth: int = 0) -> None:
    if len(out) >= 2000:
        return
    if isinstance(v, dict) and depth < 6:
        for k in sorted(v)[:200]:
            _flatten(v[k], f"{prefix}.{k}" if prefix else str(k), out, depth + 1)
    elif isinstance(v, list) and depth < 6:
        for i, x in enumerate(v[:500]):
            _flatten(x, f"{prefix}[{i + 1}]", out, depth + 1)
    else:
        out.append([prefix or "value", "" if v is None else str(v)])


def render_report(view: str, data: Dict[str, Any], day: str) -> bytes:
    rows: List[List[str]] = []
    _flatten(data, "", rows)
    lines = [f"# Finance report: {_md_escape(view)}", "", f"Date: {day}", "",
             "This report is a snapshot. It contains personal financial data: share it only with people you trust.", "",
             "| Item | Value |", "|---|---|"]
    lines += [f"| {_md_escape(k)} | {_md_escape(v)} |" for k, v in rows]
    return ("\n".join(lines) + "\n").encode()


class FinanceReportSource:
    kind = "finance_report"
    materializes = True
    policy = Policy(default_days=7, max_days=14, zip_allowed=False)

    async def resolve(self, principal: Any, ref: str, options: Dict[str, Any]) -> Resolved:
        _need(self.kind)
        view = (ref or "").strip().lower()
        if view not in FINANCE_VIEWS:
            raise ApiError(422, "share.ref", "Name a report: " + ", ".join(FINANCE_VIEWS) + ".")
        from .finance import view as fv
        if not fv.enabled():
            raise ApiError(409, "share.source_off", "ERI Finance is not available on this server.")
        data = await fv._call(principal, view, {})           # the person's own identity and connector, never anybody else's
        day = _dt.date.today().isoformat()
        name = f"finance-{view}-{day}.md"
        return Resolved([Payload(name, render_report(view, data, day), "text/markdown")], f"Finance {view}", f"finance:{view}:{day}",
                        ["contains_net_worth"])


# ── brain dossier ───────────────────────────────────────────────────────────

class BrainExportSource:
    kind = "brain_export"
    materializes = True
    policy = Policy(default_days=7, max_days=30, zip_allowed=False)

    async def resolve(self, principal: Any, ref: str, options: Dict[str, Any]) -> Resolved:
        _need(self.kind)
        ids = [x.strip() for x in (ref or "").split(",") if x.strip()]
        if not ids or len(ids) > MAX_DOSSIER or any(len(i) > 500 for i in ids):
            raise ApiError(422, "share.ref", f"Give from 1 to {MAX_DOSSIER} document ids, separated by commas.")
        uid = principal.ensure(options.get("user_id"))
        parts: List[str] = []
        for did in dict.fromkeys(ids):
            doc = await brain.document(did, uid, None)       # the Brain's own check: not readable looks like not found
            text = "\n\n".join(str(c.get("text") or "") for c in (doc.get("chunks") or [])).strip()
            if text:
                title = str(doc.get("title") or "").strip() or did.rsplit("/", 1)[-1]
                parts.append(f"## {title}\n\n{text}")
        if not parts:
            raise ApiError(422, "share.empty", "These documents have no text to share.")
        title = str(options.get("title") or "").strip()[:30] or "Dossier"
        body = f"# {title}\n\n" + "\n\n".join(parts) + "\n"
        name = spec.clean_filename(title, "dossier") + ".md"
        return Resolved([Payload(name, body.encode(), "text/markdown")], title, "brain:" + ",".join(sorted(dict.fromkeys(ids))))


# ── mail attachment ─────────────────────────────────────────────────────────

def parse_mail_ref(ref: str):
    """`<mailbox>/<message id>/<attachment id>`: the message id may contain slashes, the other two never do."""
    parts = (ref or "").strip().split("/")
    if len(parts) < 3 or not _SEG.match(parts[0]) or not re.match(r"^p\d{1,3}$", parts[-1]):
        raise ApiError(422, "share.ref", "Give the attachment as mailbox/message/attachment.")
    mid = "/".join(parts[1:-1])
    if not mid or len(mid) > 500:
        raise ApiError(422, "share.ref", "Give the attachment as mailbox/message/attachment.")
    return parts[0], mid, parts[-1]


class MailAttachmentSource:
    kind = "mail_attachment"
    materializes = True
    policy = Policy(default_days=7, max_days=30, max_bytes=10 * 1024 * 1024)

    async def resolve(self, principal: Any, ref: str, options: Dict[str, Any]) -> Resolved:
        _need(self.kind)
        from .mailclient import backend as B, service as V
        box_id, mid, aid = parse_mail_ref(ref)
        if not attachment_gate.enabled():
            raise ApiError(409, "share.gate_off", "Attachments cannot be shared: the attachment gate is not set up (a file is never shared unscanned).")
        box = await V.box_of(principal.user_id, box_id)       # another person's mailbox does not exist
        if box is None:
            raise ApiError(404, "share.not_found", "No such attachment.")
        try:
            att, data = await V.attachment_bytes(box, mid, aid, min(_cap(), self.policy.max_bytes))
        except B.MailError as e:
            if e.code == "mail.attachment_too_large":
                raise ApiError(413, "share.too_large", "This is bigger than the limit for a link.") from None
            raise ApiError(404, "share.not_found", "No such attachment.") from None
        if not data:
            raise ApiError(422, "share.empty", "This attachment is empty.")
        name = spec.clean_filename(att.name, "attachment")
        verdict = await asyncio.to_thread(attachment_gate.scan, principal.user_id, name, data, sender="", channel="share")
        if verdict.verdict != "delivered":
            raise ApiError(422, "share.blocked", "This attachment did not pass the safety scan, so it cannot be shared.")
        return Resolved([Payload(name, data, att.mime or "application/octet-stream")], _title_of(name), f"mail:{box_id}/{mid}/{aid}")


# ── paperless ───────────────────────────────────────────────────────────────

class PaperlessSource:
    kind = "paperless"
    materializes = True
    policy = Policy(default_days=7, max_days=30)

    async def resolve(self, principal: Any, ref: str, options: Dict[str, Any]) -> Resolved:
        _need(self.kind)
        from . import doc_files, docstores
        m = _PL_ID.match((ref or "").strip())
        if not m:
            raise ApiError(422, "share.ref", "Give the Paperless document number.")
        n = m.group(1)
        uid = principal.ensure(options.get("user_id"))
        doc = await brain.document(f"paperless:{n}", uid)         # the Brain's own check: not readable looks like not found
        if not isinstance(doc, dict) or str(doc.get("source") or "").lower() != "paperless":
            raise ApiError(404, "share.not_found", "No such document.")
        conf = await docstores.paperless_conf()
        if conf is None:
            raise ApiError(409, "share.source_off", "Paperless is not configured on this server.")
        try:
            r = await docstores._pl(conf, "GET", f"/api/documents/{n}/metadata/")
            meta = r.json() if r.status_code == 200 else {}
            data = await doc_files._get(f"{conf.url}/api/documents/{n}/download/", cap=_cap(), params={"original": "true"},
                                        headers={"Authorization": f"Token {conf.token}"})
        except docstores.StoreError:
            raise ApiError(502, "share.source_error", "Paperless did not answer.") from None
        except ApiError as e:
            if e.status_code == 413:
                raise ApiError(413, "share.too_large", "This is bigger than the limit for a link.") from None
            raise
        if not data:
            raise ApiError(422, "share.empty", "This document has no file.")
        name = spec.clean_filename(meta.get("original_filename") or doc.get("title") or f"document-{n}", f"document-{n}")
        return Resolved([Payload(name, data, "application/octet-stream")], _title_of(name), f"paperless:{n}")


# ── photos ──────────────────────────────────────────────────────────────────

async def _photo_meta(url: str, key: str, aid: str) -> Dict[str, Any]:
    try:
        r = await http.client().get(f"{url}/api/assets/{aid}", headers={"x-api-key": key, "Accept": "application/json"}, timeout=20)
    except httpx.HTTPError as e:
        raise ApiError(502, "share.source_error", f"The photo library did not answer ({type(e).__name__}).") from None
    if r.status_code in (400, 404):
        raise ApiError(404, "not_found", "photo not found")
    if r.status_code >= 400:
        raise ApiError(502, "share.source_error", "The photo library refused the request.")
    try:
        d = r.json()
    except ValueError:
        return {}
    return d if isinstance(d, dict) else {}


class PhotoSource:
    kind = "photo"
    materializes = True
    policy = Policy(default_days=7, max_days=30)

    async def resolve(self, principal: Any, ref: str, options: Dict[str, Any]) -> Resolved:
        _need(self.kind)
        from . import brain_app, doc_files
        aid = (ref or "").strip()
        if not _UUID.match(aid):
            raise ApiError(422, "share.ref", "Give the photo id.")
        url, key = await brain_app.immich_conf(principal.user_id)     # the person's own key: another person's photos are out of reach
        try:
            meta = await _photo_meta(url, key, aid)
            data = await doc_files._get(f"{url}/api/assets/{aid}/original", cap=_cap(), headers={"x-api-key": key})
        except ApiError as e:
            if e.status_code == 413:
                raise ApiError(413, "share.too_large", "This is bigger than the limit for a link.") from None
            if e.status_code == 404:
                raise ApiError(404, "share.not_found", "No such photo.") from None
            raise
        if not data:
            raise ApiError(422, "share.empty", "This photo has no file.")
        name = spec.clean_filename(meta.get("originalFileName") or f"photo-{aid[:8]}", f"photo-{aid[:8]}")
        return Resolved([Payload(name, data, str(meta.get("originalMimeType") or "application/octet-stream"))], _title_of(name), f"photo:{aid.lower()}")


def register_all() -> None:
    for s in (FinanceReportSource(), BrainExportSource(), MailAttachmentSource(), PaperlessSource(), PhotoSource()):
        share_sources.register(s)


register_all()
