# SPDX-License-Identifier: AGPL-3.0-only
"""Import and export of wikis (SPEC §806.10): Obsidian/Markdown folders, SiYuan, PDF-as-wiki, zip export.

Every import is a job with a **dry-run report** and never works in place: when any imported path
would land on an existing page, the whole import goes under `imported-<date>/` instead. Zips are
read defensively (entry count and size caps, no absolute or `..` paths, no symlink entries, no dot
folders such as `.obsidian` or `.git`). Formats only; no code from other projects (SPEC §806.9).
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import struct
import threading
import time
import zipfile
import zlib
from typing import Any, Callable, Dict, List, Optional, Tuple

import asyncio

from fastapi import Body, Depends, Query, Request, Response

from . import fm
from .service import KINDS, WikiError, WikiService, _ULID_RE, _iso
from .vault import MAX_PAGE_BYTES, VaultError, clean_rel, wiki_dir

MAX_ENTRIES = 5000
MAX_UNCOMPRESSED = 64 * 1024 * 1024
MAX_ZIP = 32 * 1024 * 1024
MAX_PDF = 32 * 1024 * 1024                       # a PDF to OCR
MAX_ENTRY = 21 * 1024 * 1024                     # one decompressed zip entry (an attachment is at most 20 MiB)
MAX_RATIO = 200                                  # decompressed bytes per compressed byte: more is a bomb, not a notebook
OCR_SLOTS = threading.BoundedSemaphore(2)        # at most two OCR calls at once for the whole server (ocr-proxy is shared)
OCR_TIMEOUT = 180.0
ASSET_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
               ".webp": "image/webp", ".pdf": "application/pdf"}          # no svg: it can carry script
_SKIP_TOP = {"__MACOSX"}
_SIYUAN_BOX = re.compile(r"^\d{14}-[a-z0-9]{7}$")


MAX_UPLOAD = 10 * 1024 * 1024
_SNIFF = ((b"\x89PNG\r\n\x1a\n", ".png", "image/png"), (b"\xff\xd8\xff", ".jpg", "image/jpeg"),
          (b"GIF87a", ".gif", "image/gif"), (b"GIF89a", ".gif", "image/gif"))


def sniff_image(data: bytes) -> Optional[Tuple[str, str]]:
    """(extension, media type) from the first bytes, never from the name: png, jpeg, gif, webp. No SVG (it can carry script)."""
    for magic, ext, ct in _SNIFF:
        if data.startswith(magic):
            return ext, ct
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp", "image/webp"
    return None


def upload_asset(svc: WikiService, act, space: str, slug: str, data: bytes, filename: str = "") -> Dict[str, Any]:
    """A picture for a page: kept in the wiki's `_assets/uploads/<year-month>/<name>-<hash>.<ext>`. The type comes from the bytes
    (the allow-list of the asset route), the size is capped, the name is reduced to a safe stem, and the same bytes always land on the
    same path (a second paste of one screenshot adds nothing). Needs write access to the wiki."""
    w = svc._wiki(act, space, slug, write=True)
    if not data:
        raise WikiError(422, "wiki.bad_asset", "the file is empty")
    if len(data) > MAX_UPLOAD:
        raise WikiError(413, "wiki.too_large", "a picture is at most 10 MiB")
    kind = sniff_image(data)
    if not kind:
        raise WikiError(415, "wiki.bad_asset", "only png, jpeg, gif and webp pictures can be added")
    ext, ct = kind
    stem = fm.slugify(os.path.splitext(os.path.basename(str(filename or "")))[0], "image")[:40].strip("-") or "image"
    digest = hashlib.sha1(data).hexdigest()[:10]
    rel = f"uploads/{time.strftime('%Y-%m', time.gmtime(svc.clock()))}/{stem}-{digest}{ext}"
    try:
        svc.vault.write_bytes(f"{wiki_dir(w['space'], w['slug'])}/_assets/{clean_rel(rel)}", data)
    except VaultError as e:
        raise WikiError(e.status, e.code, e.message)
    return {"path": rel, "type": ct, "size": len(data), "name": f"{stem}{ext}"}


def asset_type(name: str) -> Optional[str]:
    return ASSET_TYPES.get(os.path.splitext(name)[1].lower())


def asset_matches(name: str, blob: bytes) -> bool:
    """The bytes are what the extension says (the same rule as `upload_asset`, which sniffs): a `.png` that is HTML is refused."""
    ext = os.path.splitext(name)[1].lower()
    if ext == ".pdf":
        return blob.startswith(b"%PDF-")
    kind = sniff_image(blob)
    return bool(kind) and kind[0] == {".jpeg": ".jpg"}.get(ext, ext)


def authorize(svc: WikiService, act, space: str, slug: str, *, create: bool = False) -> Dict[str, Any]:
    """The first statement of every import: write access to the wiki, before one byte of the body is read or parsed.
    `create`: the wiki may not exist yet (PDF-as-wiki), then write access to the space is what counts."""
    if create and svc.index.get_wiki(space, slug) is None:
        if not svc.access.can(act, space, None, write=True):
            if svc.access.can(act, space, None):
                raise WikiError(403, "wiki.forbidden", "you can read this space but not change it")
            raise WikiError(404, "wiki.not_found", "space not found")
        return {}
    return svc._wiki(act, space, slug, write=True)


async def read_body(request: Request, cap: int, what: str) -> bytes:
    """The request body with a hard cap: refuses on the declared length, and again while streaming (a lying or absent
    Content-Length never buffers more than `cap`)."""
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > cap:
        raise WikiError(413, "wiki.too_large", f"{what} is at most {cap // (1024 * 1024)} MiB")
    buf = bytearray()
    async for chunk in request.stream():
        buf += chunk
        if len(buf) > cap:
            raise WikiError(413, "wiki.too_large", f"{what} is at most {cap // (1024 * 1024)} MiB")
    return bytes(buf)


# ── export ───────────────────────────────────────────────────────────────────

def export_zip(svc: WikiService, act, space: str, slug: str) -> bytes:
    """The vault folder as it is (Obsidian opens it) plus `wiki.json` with ids and links."""
    w = svc._wiki(act, space, slug)
    d = wiki_dir(space, slug)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for rel in svc.vault.listing(d):
            name = rel[len(d) + 1:]
            if name.startswith(".trash/"):
                continue
            blob = svc.vault.read_bytes(rel) if asset_type(name) else None
            if blob is None:
                cur = svc.vault.read(rel)
                if cur is None:
                    continue
                blob = cur[0].encode("utf-8")
            z.writestr(name, blob)
        pages = []
        for p in svc.index.list_pages(space, slug):
            pages.append({"id": p["id"], "path": p["path"], "title": p["title"], "tags": p["tags"],
                          "links": [{"kind": ln["kind"], "target_id": ln["target_id"], "text": ln["target_text"]}
                                    for ln in svc.index.links_from(p["id"])]})
        z.writestr("wiki.json", json.dumps({"wiki": {"title": w["title"], "kind": w["kind"], "slug": slug},
                                            "exported": _iso(svc.clock()), "pages": pages}, ensure_ascii=False, indent=1))
    return buf.getvalue()


# ── import ───────────────────────────────────────────────────────────────────

_IAL = re.compile(r"^\{:\s[^}]*\}\s*$")
_IAL_INLINE = re.compile(r"\{:\s[^}]*\}")
_BLOCK_REF = re.compile(r"\(\(\s*\d{14}-[a-z0-9]{7}\s+(?:\"([^\"]*)\"|'([^']*)')\s*\)\)")
_SY_LINK = re.compile(r"\[([^\]]*)\]\(siyuan://[^)]*\)")


def clean_siyuan(text: str) -> str:
    """SiYuan Markdown export → plain Markdown: block attributes dropped, block refs and siyuan:// links become text."""
    out = []
    for ln in text.split("\n"):
        if _IAL.match(ln):
            continue
        ln = _IAL_INLINE.sub("", ln)
        ln = _BLOCK_REF.sub(lambda m: m.group(1) or m.group(2) or "", ln)
        ln = _SY_LINK.sub(lambda m: m.group(1), ln)
        out.append(ln.rstrip())
    return "\n".join(out)


def _declared_entries(data: bytes) -> int:
    """Entry count from the end-of-central-directory record, read before the zip is parsed (parsing a million-entry directory is itself the cost)."""
    at = data.rfind(b"PK\x05\x06", max(0, len(data) - 65557))
    if at < 0 or len(data) < at + 22:
        return 0
    return struct.unpack("<H", data[at + 10:at + 12])[0]


def _entries(data: bytes) -> List[Tuple[str, bytes]]:
    if len(data) > MAX_ZIP:
        raise WikiError(413, "wiki.too_large", "the zip is too large (32 MiB)")
    if _declared_entries(data) > MAX_ENTRIES:                      # 0xFFFF (zip64) is over the cap as well
        raise WikiError(413, "wiki.too_large", "the zip has too many files")
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise WikiError(422, "wiki.bad_zip", "not a zip file")
    out: List[Tuple[str, bytes]] = []
    total, ceiling = 0, min(MAX_UNCOMPRESSED, MAX_RATIO * max(len(data), 1) + 1024 * 1024)
    with z:
        infos = z.infolist()
        if len(infos) > MAX_ENTRIES or sum(i.file_size for i in infos) > MAX_UNCOMPRESSED:
            raise WikiError(413, "wiki.too_large", "the zip has too many or too large files")
        for i in infos:
            if i.is_dir() or ((i.external_attr >> 16) & 0o170000) == 0o120000:      # directories, symlinks
                continue
            name = i.filename.replace("\\", "/").lstrip("/")
            parts = name.split("/")
            if any(p in ("", ".", "..") or p.startswith(".") for p in parts) or parts[0] in _SKIP_TOP:
                continue
            # the declared sizes are the archive's own claim: count what really comes out, chunk by chunk
            buf = bytearray()
            try:
                with z.open(i) as fh:
                    while True:
                        chunk = fh.read(64 * 1024)
                        if not chunk:
                            break
                        buf += chunk
                        total += len(chunk)
                        if len(buf) > MAX_ENTRY or total > ceiling:
                            raise WikiError(413, "wiki.too_large", "the zip expands to too much data")
            except (zipfile.BadZipFile, RuntimeError, NotImplementedError, zlib.error, EOFError, OSError):
                raise WikiError(422, "wiki.bad_zip", "the zip is damaged, encrypted or uses an unsupported method")
            out.append((name, bytes(buf)))
    return out


def _strip_root(entries: List[Tuple[str, bytes]]) -> List[Tuple[str, bytes]]:
    firsts = {n.split("/")[0] for n, _ in entries if "/" in n}
    if len(firsts) == 1 and all("/" in n for n, _ in entries):
        root = next(iter(firsts)) + "/"
        return [(n[len(root):], b) for n, b in entries]
    return entries


def import_zip(svc: WikiService, act, space: str, slug: str, data: bytes, *, dry_run: bool = True,
               flavor: str = "obsidian") -> Dict[str, Any]:
    w = authorize(svc, act, space, slug)                 # before the zip is even opened
    entries = _strip_root(_entries(data))
    existing = {p["path"] for p in svc.index.list_pages(space, slug)}
    pages: List[Tuple[str, str]] = []
    assets: List[Tuple[str, bytes]] = []
    skipped: List[Dict[str, str]] = []
    for name, blob in entries:
        low = name.lower()
        if low.endswith(".md"):
            if len(blob) > MAX_PAGE_BYTES:
                skipped.append({"path": name, "why": "too_large"})
                continue
            text = blob.decode("utf-8", "replace")
            pages.append((name, clean_siyuan(text) if flavor == "siyuan" else text))
        elif asset_type(name):
            if asset_matches(name, blob):
                assets.append((name, blob))
            else:
                skipped.append({"path": name, "why": "bad_asset"})      # the bytes are not what the extension claims
        elif low.endswith((".view.yml", ".canvas", ".base")) or name.startswith("_"):
            skipped.append({"path": name, "why": "not_imported"})
        else:
            skipped.append({"path": name, "why": "unsupported_type"})
    for n, _t in pages:
        try:
            clean_rel(n)
        except VaultError:
            skipped.append({"path": n, "why": "bad_path"})
    pages = [(n, t) for n, t in pages if not any(s["path"] == n and s["why"] == "bad_path" for s in skipped)]
    prefix = ""
    if any(n in existing for n, _t in pages):
        prefix = f"imported-{_iso(svc.clock())}/"
    report = {"dry_run": dry_run, "pages": len(pages), "assets": len(assets), "skipped": skipped,
              "into": prefix or "", "collisions": bool(prefix)}
    if dry_run:
        return report
    with svc.lock:
        batch_ids: set = set()
        d = wiki_dir(space, slug)
        for name, blob in assets:
            try:
                svc.vault.write_bytes(f"{d}/_assets/{prefix}{name}", blob)
            except VaultError:
                report["skipped"].append({"path": name, "why": "vault_limit"})
        for name, text in pages:
            front, body = fm.parse(text)
            fid = str(front.get("id") or "")
            # an id from the file is kept only when NO page anywhere holds it (any space, the trash included): ids are the
            # key of the page's whole history, so a file can never name an existing page (SEC V6-C1). A fresh ULID otherwise.
            if not _ULID_RE.match(fid) or fid in batch_ids or svc.index.get_page(fid) is not None:
                front.pop("id", None)
            else:
                batch_ids.add(fid)
            if w["kind"] == "reference" or w["graph"] == "exclude":
                front["graph"] = False
            try:
                svc.vault.write(f"{d}/{prefix}{name}", fm.render(front, body))
            except VaultError as e:
                report["skipped"].append({"path": name, "why": e.code})
        stats = svc._scan(w, force=False)
        report["scan"] = stats
    return report


def import_siyuan_notebook(svc: WikiService, act, space: str, slug: str, box: str,
                           fetch: Callable[[str], List[Tuple[str, str]]], *, dry_run: bool = True) -> Dict[str, Any]:
    """`fetch(box)` → [(human path `/A/B`, Markdown)]: the read-only SiYuan connector. The notebook becomes a wiki."""
    authorize(svc, act, space, slug)
    if not _SIYUAN_BOX.match(box or ""):
        raise WikiError(422, "wiki.bad_box", "notebook id looks like 20240101120000-abcdefg")
    docs = fetch(box)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for hpath, md in docs:
            parts = [fm.slugify(p, "page") for p in hpath.strip("/").split("/") if p]
            if parts:
                title = re.sub(r"\s+", " ", hpath.strip("/").split("/")[-1]).strip()[:200] or "Untitled"
                z.writestr("/".join(parts) + ".md", fm.render({"title": title}, md))     # quoted by the dumper: never raw YAML
    return import_zip(svc, act, space, slug, buf.getvalue(), dry_run=dry_run, flavor="siyuan")


def import_pdf(svc: WikiService, act, space: str, slug: str, data: bytes, filename: str, title: str, *,
               ocr: Callable[[bytes, str], str], dry_run: bool = True) -> Dict[str, Any]:
    """PDF as a wiki (a manual, a handbook): OCR, split by headings into pages, original kept as an attachment.
    The wiki is `reference` and its pages `graph: false` (SPEC §808.4)."""
    authorize(svc, act, space, slug, create=True)        # first: no OCR, not even a dry run, for someone who cannot write here
    if len(data) > MAX_PDF:
        raise WikiError(413, "wiki.too_large", "a PDF is at most 32 MiB")
    if not data.startswith(b"%PDF"):
        raise WikiError(422, "wiki.bad_pdf", "not a PDF file")
    if ocr is None:
        raise WikiError(503, "wiki.no_ocr", "OCR is not configured on this server")
    if not OCR_SLOTS.acquire(blocking=False):
        raise WikiError(429, "wiki.busy", "the OCR service is busy: try again in a few minutes")
    try:
        text = ocr(data, filename or "document.pdf") or ""
    finally:
        OCR_SLOTS.release()
    chunks = split_text(text, title or "Manual")
    report = {"dry_run": dry_run, "pages": len(chunks), "reference": True, "titles": [c[0] for c in chunks][:50]}
    if dry_run:
        return report
    with svc.lock:
        w = svc.index.get_wiki(space, slug)
        if w is None:
            svc.create_wiki(act, space, slug, title or "Manual", "reference", graph="exclude")
        wiki = svc._wiki(act, space, slug, write=True)
        d = wiki_dir(space, slug)
        pdf_rel = f"_assets/original/{fm.slugify(os.path.splitext(filename or 'document')[0], 'document')}.pdf"
        svc.vault.write_bytes(f"{d}/{pdf_rel}", data)
        root = svc.create_page(act, {"space": space, "wiki": slug, "title": title or "Manual",
                                      "body": f"Imported from a PDF. Original: `{pdf_rel}`.\n", "graph": False,
                                      "type": "reference", "props": {"import_kind": "pdf"}}, source="import")
        for t, body in chunks:
            svc.create_page(act, {"space": space, "wiki": slug, "title": t, "body": body, "parent": root["id"],
                                   "graph": False, "type": "reference", "props": {"import_kind": "pdf"}}, source="import")
        report["wiki_kind"] = wiki["kind"]
    return report


def split_text(text: str, fallback: str) -> List[Tuple[str, str]]:
    """Pages from OCR text: by `#` headings, else by form feed (page breaks), else ~4000-character blocks."""
    lines = text.split("\n")
    heads = [i for i, ln in enumerate(lines) if re.match(r"^#{1,2}\s+\S", ln)]
    out: List[Tuple[str, str]] = []
    if heads:
        for n, i in enumerate(heads):
            end = heads[n + 1] if n + 1 < len(heads) else len(lines)
            out.append((re.sub(r"^#+\s+", "", lines[i]).strip()[:200], "\n".join(lines[i + 1:end]).strip()))
        return [(t, b) for t, b in out if t]
    blocks = [b.strip() for b in text.split("\f") if b.strip()] if "\f" in text else []
    if not blocks:
        blocks, cur = [], ""
        for para in text.split("\n\n"):
            if len(cur) + len(para) > 4000 and cur:
                blocks.append(cur.strip())
                cur = ""
            cur += para + "\n\n"
        if cur.strip():
            blocks.append(cur.strip())
    return [(f"{fallback} - part {i + 1}", b) for i, b in enumerate(blocks)]


def http_ocr(url: str, timeout: float = OCR_TIMEOUT) -> Callable[[bytes, str], str]:
    """OCR through `ocr-proxy` (SPEC §OCR topology). `url` is the configured base URL only, never a user value."""
    def run(data: bytes, filename: str) -> str:
        import httpx
        r = httpx.post(url.rstrip("/") + "/ocr", content=data, headers={"X-Filename": filename or "document.pdf"},
                       timeout=timeout)
        r.raise_for_status()
        return str((r.json() or {}).get("text") or "")
    return run


# ── routes ───────────────────────────────────────────────────────────────────

def add_routes(router, guarded, B: str, svc: Callable[[], WikiService], any_actor) -> None:
    @router.get(B + "/wikis/{space}/{slug}/export")
    @guarded
    def export(space: str, slug: str, act=Depends(any_actor)):
        data = export_zip(svc(), act, space, slug)
        return Response(data, media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="{slug}.zip"'})

    @router.post(B + "/wikis/{space}/{slug}/import")
    @guarded
    async def import_(space: str, slug: str, request: Request, dry_run: bool = Query(True),
                      flavor: str = Query("obsidian"), act=Depends(any_actor)):
        s = svc()
        await asyncio.to_thread(authorize, s, act, space, slug)      # before the body is read
        data = await read_body(request, MAX_ZIP, "a zip")
        return await asyncio.to_thread(import_zip, s, act, space, slug, data, dry_run=dry_run,
                                       flavor="siyuan" if flavor == "siyuan" else "obsidian")

    @router.post(B + "/wikis/{space}/{slug}/import-pdf")
    @guarded
    async def import_pdf_(space: str, slug: str, request: Request, dry_run: bool = Query(True),
                          filename: str = Query("document.pdf"), title: str = Query(""), act=Depends(any_actor)):
        s = svc()
        await asyncio.to_thread(authorize, s, act, space, slug, create=True)
        data = await read_body(request, MAX_PDF, "a PDF")
        # OCR is a blocking HTTP call of minutes: never on the event loop that serves everyone else
        return await asyncio.to_thread(import_pdf, s, act, space, slug, data, filename, title, ocr=s.ocr, dry_run=dry_run)

    @router.post(B + "/wikis/{space}/{slug}/import-siyuan")
    @guarded
    def import_siyuan(space: str, slug: str, d: Dict[str, Any] = Body(...), dry_run: bool = Query(True),
                      act=Depends(any_actor)):
        s = svc()
        fetch = getattr(s, "siyuan", None)
        if fetch is None or not s.siyuan_allowed(act):
            raise WikiError(404, "wiki.not_found", "SiYuan is not connected for you")
        return import_siyuan_notebook(s, act, space, slug, str(d.get("box") or ""), fetch, dry_run=dry_run)

    @router.post(B + "/wikis/{space}/{slug}/assets", status_code=201)
    @guarded
    async def upload(space: str, slug: str, request: Request, filename: str = Query("", max_length=200),
                     act=Depends(any_actor)):
        s = svc()
        await asyncio.to_thread(authorize, s, act, space, slug)
        data = await read_body(request, MAX_UPLOAD + 1024, "a picture")
        return upload_asset(s, act, space, slug, data, filename)

    @router.get(B + "/wikis/{space}/{slug}/assets/{path:path}")
    @guarded
    def asset(space: str, slug: str, path: str, act=Depends(any_actor)):
        s = svc()
        s._wiki(act, space, slug)
        ct = asset_type(path)
        if not ct:
            raise WikiError(404, "wiki.not_found", "not found")
        try:
            blob = s.vault.read_bytes(f"{wiki_dir(space, slug)}/_assets/{clean_rel(path)}")
        except VaultError as e:
            raise WikiError(e.status, e.code, e.message)
        if blob is None:
            raise WikiError(404, "wiki.not_found", "not found")
        return Response(blob, media_type=ct, headers={"X-Content-Type-Options": "nosniff",
                                                       "Content-Security-Policy": "sandbox"})
