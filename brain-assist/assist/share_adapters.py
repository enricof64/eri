# SPDX-License-Identifier: MPL-2.0
"""The share-source adapters (contract and design: `share_sources.py`, `docs/dev/share-sources.md`).

`artifact`        a version of an artifact of a chat (a document, code, a page, a file ERI made)
`files`           an item already in ERI Files: no copy. It is the existing `share_stage files=["<space>/<path>"]` path of the tool
                  (`tools/share.py`, `share_eri.Client`), registered here so the registry names every kind of item
`brain_document`  a document of the Second Brain the person may read (its text, as Markdown)

Each `resolve` applies the person's own access first: `visible()` for an artifact (the conversation's rules), `Principal.ensure` for a Brain
document. Nothing here talks to the Files server."""
from __future__ import annotations

import logging
from typing import Any, Dict, List

from . import brain, share_sources
from .artifacts import spec
from .artifacts.store import is_ephemeral
from .errors import ApiError
from .share_sources import Payload, Policy, Resolved

log = logging.getLogger("brain-assist.share-adapters")

MIME_BY_TYPE = {"markdown": "text/markdown", "html": "text/html"}


class ArtifactSource:
    kind = "artifact"
    materializes = True
    policy = Policy(default_days=7, max_days=90, zip_allowed=True, scan_required=True)

    async def resolve(self, principal: Any, ref: str, options: Dict[str, Any]) -> Resolved:
        from .artifacts import routes
        art = await routes.visible(ref, principal)
        if is_ephemeral(art["conversation_id"]):
            raise ApiError(409, "share.ephemeral", "A temporary chat keeps nothing: its artifacts cannot be shared with a link.")
        ver = options.get("version")
        v = routes._version(art, int(ver) if ver else None)
        options["version"] = int(v["version"])
        type_ = str(v["type"])
        content = v.get("content")
        if type_ in ("ui", "map") or spec.is_mail_view(content):
            raise ApiError(422, "share.not_shareable", "This kind of artifact cannot be shared with a link.")
        name = spec.file_name(v, art)
        title = str(v.get("title") or art["title"] or name)
        if spec.is_binary(type_):
            data = bytes(v.get("data") or b"")
            payloads = [Payload(name, data, spec.served_mime(v.get("mime"), type_))]
        else:
            payloads = [Payload(name, str(content or "").encode(), MIME_BY_TYPE.get(type_, "text/plain"))]
        extras: List[str] = []
        if type_ == "markdown" and not options.get("preview"):
            pdf = await _pdf_of(title, str(content or ""), v.get("language"))
            if pdf:
                payloads.append(Payload(name.rsplit(".", 1)[0] + ".pdf", pdf, "application/pdf"))
            else:
                extras.append("pdf_unavailable")
        elif type_ == "markdown":
            from .convert import engine
            if engine.enabled():
                extras.append("pdf")
        if not any(p.data for p in payloads):
            raise ApiError(422, "share.empty", "There is nothing to share in this version.")
        return Resolved(payloads, title, art["id"], extras)


async def _pdf_of(title: str, content: str, language: Any) -> bytes:
    """A rendered PDF of a document, when the converter is set up. Best effort: the Markdown alone is still a good link."""
    from .convert import engine, tool as ctool
    if not engine.enabled():
        return b""
    try:
        return await engine.html_to_pdf(ctool._rendered("markdown", title, content, language), ctool.WAIT_MS.get("markdown", 0))
    except Exception as e:  # noqa: BLE001  (a converter that is down must not stop the share)
        log.warning("share pdf export failed: %s", type(e).__name__)
        return b""


class FilesSource:
    kind = "files"
    materializes = False
    policy = Policy(default_days=7, max_days=90)

    async def resolve(self, principal: Any, ref: str, options: Dict[str, Any]) -> Resolved:      # pragma: no cover - never copied
        raise ApiError(422, "share.source", "Items of ERI Files are shared in place (share_stage with files=[...]).")


class BrainDocumentSource:
    """A document of the Second Brain, by its id. Authorised by the Brain's own check (`brain.document` with a user the person may read)."""
    kind = "brain_document"
    materializes = True
    policy = Policy(default_days=7, max_days=30, zip_allowed=False)

    async def resolve(self, principal: Any, ref: str, options: Dict[str, Any]) -> Resolved:
        ref = (ref or "").strip()
        if not ref or len(ref) > 500:
            raise ApiError(422, "share.ref", "Give the document id.")
        uid = principal.ensure(options.get("user_id"))
        doc = await brain.document(ref, uid, options.get("source") or None)
        chunks = doc.get("chunks") or []
        text = "\n\n".join(str(c.get("text") or "") for c in chunks).strip()
        if not text:
            raise ApiError(422, "share.empty", "This document has no text to share.")
        title = str(doc.get("title") or "").strip() or ref.rsplit("/", 1)[-1] or "document"
        name = spec.clean_filename(title.rsplit(".", 1)[0] if title.lower().endswith((".pdf", ".md", ".txt")) else title, "document") + ".md"
        return Resolved([Payload(name, f"# {title}\n\n{text}\n".encode(), "text/markdown")], title, str(doc.get("doc_id") or ref))


def register_all() -> None:
    for s in (ArtifactSource(), FilesSource(), BrainDocumentSource()):
        share_sources.register(s)


register_all()
