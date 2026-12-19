# SPDX-License-Identifier: MPL-2.0
"""The file-store interface: what ERI needs from "the place where my files are".

One small async interface (`FileStore`), one adapter per standard: generic WebDAV (RFC 4918), the
Nextcloud preset (WebDAV plus optional extras, declared as capability flags) and a local folder.
Nothing here depends on a service of ERI: stdlib and httpx only, because brain-assist, eri-brain-ingest and
eri-brain-api ship this package in their images.

Paths given to a store are relative to its root, with or without a leading slash, never containing `..`.
Messages of the typed errors are written for the model and the person (Italian, like the rest of the file
tools), carry no secret and no URL with credentials.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, AsyncIterator, List, Optional, Sequence, Tuple


# ── typed errors ─────────────────────────────────────────────────────────────

class StoreError(Exception):
    """An error readable by the model and the person (no secrets). Subclasses say what happened."""
    code = "store.error"

    def __init__(self, message: str, *, status: Optional[int] = None):
        super().__init__(message)
        self.status = status


class NotFound(StoreError):
    code = "store.not_found"


class AccessDenied(StoreError):
    """401/403: the credentials were refused or are not allowed to do that."""
    code = "store.denied"


class Exists(StoreError):
    """The target already exists and the operation must not overwrite (412/409/405 on a create)."""
    code = "store.exists"


class NoSpace(StoreError):
    code = "store.no_space"


class TooLarge(StoreError):
    code = "store.too_large"


class Unavailable(StoreError):
    """Timeout, connection error, a guard refusal: the store could not be reached."""
    code = "store.unavailable"


class BadResponse(StoreError):
    code = "store.bad_response"


class Unsupported(StoreError):
    """The provider does not offer this optional feature (tags, trash, previews, deep links...).
    Callers show the message and carry on: it is never a server error."""
    code = "store.unsupported"

    def __init__(self, capability: str, provider: str = ""):
        who = provider or "questo provider di file"
        super().__init__(f"{who} non offre «{capability}»: la funzione non è disponibile con questo servizio.")
        self.capability = capability


# ── data ─────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Capabilities:
    """What a provider offers beyond the common core. Every flag is a fact about the PROVIDER, never a guess."""
    etag: bool = True            # a version string that changes when the content changes
    tags: bool = False           # system tags on files (Nextcloud)
    trash: bool = False          # a server-side trash bin (Nextcloud)
    preview: bool = False        # server-rendered thumbnails (Nextcloud)
    deep_link: bool = False      # a link that opens the file in the provider's own web UI
    versions: bool = False       # server-side file versions
    write: bool = True           # False for a read-only provider (a local folder mounted read-only)

    def names(self) -> List[str]:
        return [k for k, v in self.__dict__.items() if v]


@dataclass(frozen=True)
class Entry:
    name: str
    path: str                    # "/A/B/file.pdf", relative to the store root, decoded; "/" is the root
    is_dir: bool
    size: int = 0
    mime: str = ""
    modified: str = ""           # as the server wrote it (HTTP date for WebDAV, ISO for a local folder)
    etag: str = ""
    # The server's href exactly as it wrote it in the XML after entity decoding (what an HTTP client sends back).
    href: str = ""
    # The href as the ingest has always stored it as a document id: the RAW text of the XML element, entities
    # NOT decoded (a server that writes `&amp;` leaves `&amp;` here). Never rebuilt, never re-quoted.
    doc_href: str = ""
    tags: Tuple[str, ...] = ()


def norm_path(path: str) -> str:
    """"/A/B" form of any relative path (also "A/B/", "a\\b" is NOT a separator). `..`, `.` and control
    characters are refused (a path is never a way out of the store root)."""
    out = []
    for seg in (path or "").split("/"):
        if not seg:
            continue
        if seg in (".", "..") or re.search(r"[\x00-\x1f\x7f]", seg):
            raise StoreError(f"Percorso non valido: «{seg[:40]}».")
        out.append(seg)
    return "/" + "/".join(out)


def split_path(path: str) -> Tuple[str, str]:
    """("/A/B", "file") of "/A/B/file"; ("/", "") of the root."""
    p = norm_path(path)
    if p == "/":
        return "/", ""
    head, _, tail = p.rpartition("/")
    return head or "/", tail


def variant(name: str, n: int) -> str:
    """«x.pdf» -> «x (2).pdf»."""
    stem, dot, ext = name.rpartition(".")
    if not dot or not stem or len(ext) > 10:
        return f"{name} ({n})"
    return f"{stem} ({n}).{ext}"


class FileStore:
    """The interface. Every method is async; every failure is a `StoreError` subclass."""

    provider = "files"           # short id: "webdav" | "nextcloud" | "local"
    label = "il servizio file"   # how the (Italian) store errors name the service
    service_name = ""            # how English tool text names it («Uploaded to <service_name>»); "" = `label`
    capabilities = Capabilities()

    @property
    def where(self) -> str:
        return self.service_name or self.label

    # ── reading
    async def stat(self, path: str) -> Optional[Entry]:
        raise NotImplementedError

    async def children(self, path: str) -> Optional[List[Entry]]:
        """Direct children (never `Depth: infinity`); None when the folder does not exist."""
        raise NotImplementedError

    def walk(self, path: str = "/", *, max_dirs: int = 5000, skip_dir=None,
             marker: str = "") -> AsyncIterator[Entry]:
        """Bounded breadth-first walk of everything below `path`, yielding files and folders.
        `skip_dir(entry) -> bool` prunes a folder before descending; `marker` (e.g. `.nobrain`) prunes any folder that
        contains a file of that name. More than `max_dirs` folders is an error, never a silent truncation."""
        raise NotImplementedError

    async def read(self, path: str, max_bytes: Optional[int] = None) -> bytes:
        raise NotImplementedError

    async def download_to(self, path: str, dest: str, max_bytes: Optional[int] = None) -> int:
        """Stream a file to the local path `dest`; returns the size. For big files and the indexer."""
        raise NotImplementedError

    async def exists(self, path: str) -> bool:
        return (await self.stat(path)) is not None

    # ── writing
    async def mkdir(self, path: str) -> None:
        """Create ONE folder (its parent must exist). An existing folder is not an error."""
        raise NotImplementedError

    async def mkdirs(self, path: str) -> None:
        cur = ""
        for seg in [s for s in norm_path(path).split("/") if s]:
            cur += "/" + seg
            await self.mkdir(cur)

    async def write_new(self, folder: str, name: str, data: Any, mime: str = "") -> str:
        """Create `folder/name` without ever overwriting: when the name is taken (even by a file that appeared
        meanwhile) the next free «name (2).ext» is used. Returns the final name. `data`: bytes, or an async/sync
        iterable of bytes for big uploads (streamed, not buffered by the store)."""
        raise NotImplementedError

    async def write_replace(self, folder: str, name: str, data: Any, mime: str = "") -> str:
        raise NotImplementedError

    async def move(self, src: str, dst: str, *, overwrite: bool = False) -> None:
        raise NotImplementedError

    async def delete(self, path: str) -> None:
        raise NotImplementedError

    async def free_name(self, folder: str, name: str, known: Optional[Sequence[str]] = None) -> str:
        """A free name in the folder: «x.pdf», then «x (2).pdf»... `known` = names already listed."""
        from .util import fold
        taken = {fold(n) for n in (known or [])}
        for n in range(1, 100):
            cand = name if n == 1 else variant(name, n)
            if known is not None:
                if fold(cand) not in taken:
                    return cand
                continue
            if not await self.exists(norm_path(folder) + "/" + cand):
                return cand
        raise StoreError("Troppi file con lo stesso nome in quella cartella.")

    # ── optional features (capability flags say which exist; the others raise Unsupported)
    async def tags(self, path: str) -> List[str]:
        raise Unsupported("tag", self.label)

    async def preview(self, path: str, width: int = 512, height: int = 512) -> Tuple[bytes, str]:
        raise Unsupported("anteprima", self.label)

    async def list_trash(self) -> List[Entry]:
        raise Unsupported("cestino", self.label)

    def deep_link(self, folder: str, name: str = "") -> Optional[str]:
        """A link that opens the folder/file in the provider's own UI, or None (not an error: a link is a courtesy)."""
        return None

    async def search_names(self, path: str, query: str, *, folders_only: bool = False,
                           levels: int = 4, max_listings: int = 60, limit: int = 10) -> List[Entry]:
        """Best-effort name search below `path` (case- and accent-insensitive, breadth-first, bounded). A hint, not
        an index: the real search of the content is the RAG."""
        from .util import fold
        import asyncio
        want = fold(query)
        found: List[Entry] = []
        level, listings = [norm_path(path)], 0
        for _ in range(levels):
            batch = level[:max(0, max_listings - listings)]
            if not batch:
                break
            listings += len(batch)
            sem = asyncio.Semaphore(8)

            async def one(p: str) -> List[Entry]:
                async with sem:
                    return await self.children(p) or []
            nxt: List[str] = []
            for kids in await asyncio.gather(*(one(p) for p in batch)):
                for e in kids:
                    if want in fold(e.name) and (e.is_dir or not folders_only) and len(found) < limit:
                        found.append(e)
                    if e.is_dir:
                        nxt.append(e.path)
            if len(found) >= limit:
                break
            level = nxt
        return found

    async def aclose(self) -> None:
        return None
