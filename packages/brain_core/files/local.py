# SPDX-License-Identifier: MPL-2.0
"""A folder of the server as a file store: no service, no account, no network.

The operator mounts a directory (a bind mount) and declares it; a person's store is that root or a sub-folder of it.
Read-only unless the operator declared it writable. Every path is resolved with `realpath` and must stay inside the
root (a symlink pointing out is refused), and secret-looking files and folders are never listed or read. The rules for
secret names are copied from `connectors/local_folder.py` (a library cannot import a connector: the brain-assist image
carries this package but not the connectors); keep the two lists equal.
"""
from __future__ import annotations

import asyncio
import fnmatch
import mimetypes
import os
import shutil
from datetime import datetime, timezone
from typing import Any, AsyncIterator, List, Optional

from .base import (AccessDenied, Capabilities, Entry, Exists, FileStore, NoSpace, NotFound, StoreError, TooLarge,
                   norm_path, variant)

SECRET_FILES = (".env", ".env.*", "*.env", "*.pem", "*.key", "id_*", "*.keystore", "*.jks",
                "*.p12", "*.pfx", "credentials*", "*.kdbx", ".netrc", ".pgpass", ".npmrc",
                ".pypirc", "*.tfstate", "*.tfstate.*", "*secret*.json", "*.ppk",
                "service-account*.json", "*token*.txt", ".htpasswd",
                "*password*", "*passwd*")
SECRET_DIRS = {"secrets", ".secrets", ".ssh", ".gnupg", ".aws", ".docker", ".kube"}


def secret_name(name: str) -> bool:
    low = name.lower()
    return any(fnmatch.fnmatchcase(low, pat) for pat in SECRET_FILES)


class LocalDirStore(FileStore):
    provider = "local"
    label = "la cartella del server"
    service_name = "the server folder"

    def __init__(self, root: str, *, writable: bool = False, label: str = ""):
        self.root = os.path.realpath(root)
        self.writable = writable
        self.capabilities = Capabilities(write=writable)
        if label:
            self.label = label

    # ── containment
    def _abs(self, path: str) -> str:
        rel = norm_path(path).lstrip("/")
        for seg in rel.split("/"):
            if seg and (seg.lower() in SECRET_DIRS or secret_name(seg)):
                raise AccessDenied("Questo percorso è escluso (sembra contenere segreti).")
        full = os.path.realpath(os.path.join(self.root, rel))
        if full != self.root and not full.startswith(self.root + os.sep):
            raise AccessDenied("Percorso fuori dalla cartella consentita.")
        return full

    def _need_write(self) -> None:
        if not self.writable:
            raise AccessDenied(f"{self.label.capitalize()} è in sola lettura: non si può modificare.")

    def _entry(self, full: str, st: os.stat_result) -> Entry:
        rel = os.path.relpath(full, self.root)
        path = "/" if rel == "." else "/" + rel.replace(os.sep, "/")
        is_dir = os.path.isdir(full)
        mime = "" if is_dir else (mimetypes.guess_type(full)[0] or "")
        return Entry(name=os.path.basename(full) if rel != "." else "", path=path, is_dir=is_dir,
                     size=0 if is_dir else st.st_size, mime=mime,
                     modified=datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat(),
                     etag=f"{st.st_mtime_ns}-{st.st_size}")

    # ── reading
    async def stat(self, path: str) -> Optional[Entry]:
        full = self._abs(path)
        try:
            return self._entry(full, os.stat(full))
        except FileNotFoundError:
            return None

    async def children(self, path: str) -> Optional[List[Entry]]:
        full = self._abs(path)
        if not os.path.isdir(full):
            return None
        out = []
        for name in sorted(os.listdir(full)):
            if (os.path.isdir(os.path.join(full, name)) and name.lower() in SECRET_DIRS) or secret_name(name):
                continue
            child = os.path.join(full, name)
            real = os.path.realpath(child)
            if real != self.root and not real.startswith(self.root + os.sep):
                continue                                   # a symlink pointing out is invisible
            try:
                out.append(self._entry(real, os.stat(real)))
            except OSError:
                continue
        return out

    async def walk(self, path: str = "/", *, max_dirs: int = 5000, skip_dir=None,
                   marker: str = "") -> AsyncIterator[Entry]:
        queue, seen = [norm_path(path)], 0
        while queue:
            cur = queue.pop(0)
            seen += 1
            if seen > max_dirs:
                raise StoreError(f"{self.label.capitalize()}: troppe cartelle (limite {max_dirs}), passata interrotta.")
            kids = await self.children(cur)
            if kids is None:
                continue
            if marker and any((not e.is_dir) and e.name == marker for e in kids):
                continue
            for e in kids:
                if e.is_dir:
                    if (skip_dir is not None and skip_dir(e)) or e.name.startswith("."):
                        continue
                    queue.append(e.path)
                yield e

    async def read(self, path: str, max_bytes: Optional[int] = None) -> bytes:
        full = self._abs(path)
        if not os.path.isfile(full):
            raise NotFound("File non trovato.")
        if max_bytes is not None and os.path.getsize(full) > max_bytes:
            raise TooLarge(f"File troppo grande ({os.path.getsize(full)} byte).")
        return await asyncio.to_thread(lambda: open(full, "rb").read())

    async def download_to(self, path: str, dest: str, max_bytes: Optional[int] = None) -> int:
        full = self._abs(path)
        if not os.path.isfile(full):
            raise NotFound("File non trovato.")
        size = os.path.getsize(full)
        if max_bytes is not None and size > max_bytes:
            raise TooLarge("File troppo grande.")
        await asyncio.to_thread(shutil.copyfile, full, dest)
        return size

    async def exists(self, path: str) -> bool:
        return os.path.lexists(self._abs(path))

    # ── writing
    async def mkdir(self, path: str) -> None:
        self._need_write()
        try:
            os.mkdir(self._abs(path))
        except FileExistsError:
            return
        except FileNotFoundError:
            raise NotFound("La cartella superiore non esiste.")
        except OSError as e:
            raise StoreError(f"{self.label.capitalize()}: cartella non creata ({type(e).__name__}).")

    @staticmethod
    async def _bytes(data: Any) -> bytes:
        if isinstance(data, (bytes, bytearray)):
            return bytes(data)
        buf = bytearray()
        if hasattr(data, "__aiter__"):
            async for c in data:
                buf += c
        else:
            for c in data:
                buf += c
        return bytes(buf)

    async def write_new(self, folder: str, name: str, data: Any, mime: str = "") -> str:
        self._need_write()
        raw = await self._bytes(data)
        f = norm_path(folder)
        for n in range(1, 100):
            cand = name if n == 1 else variant(name, n)
            full = self._abs(f"{f}/{cand}")
            try:
                fd = os.open(full, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)    # never over an existing file
            except FileExistsError:
                continue
            except FileNotFoundError:
                raise NotFound("La cartella non esiste.")
            except OSError as e:
                raise self._oserr(e)
            with os.fdopen(fd, "wb") as fh:
                fh.write(raw)
            return cand
        raise Exists("Troppi file con lo stesso nome in quella cartella.")

    @staticmethod
    def _oserr(e: OSError) -> StoreError:
        import errno
        if e.errno == errno.ENOSPC:
            return NoSpace("Spazio esaurito.")
        return StoreError(f"Scrittura non riuscita ({type(e).__name__}).")

    async def write_replace(self, folder: str, name: str, data: Any, mime: str = "") -> str:
        self._need_write()
        raw = await self._bytes(data)
        full = self._abs(f"{norm_path(folder)}/{name}")
        tmp = full + ".eri-tmp"
        try:
            with open(tmp, "wb") as fh:
                fh.write(raw)
            os.replace(tmp, full)
        except FileNotFoundError:
            raise NotFound("La cartella non esiste.")
        except OSError as e:
            raise self._oserr(e)
        return name

    async def move(self, src: str, dst: str, *, overwrite: bool = False) -> None:
        self._need_write()
        a, b = self._abs(src), self._abs(dst)
        if not os.path.lexists(a):
            raise NotFound("File non trovato.")
        if os.path.lexists(b) and not overwrite:
            raise Exists("La destinazione esiste già.")
        try:
            os.replace(a, b)
        except OSError as e:
            raise self._oserr(e)

    async def delete(self, path: str) -> None:
        self._need_write()
        full = self._abs(path)
        if full == self.root:
            raise AccessDenied("La cartella radice non si elimina.")
        if not os.path.lexists(full):
            raise NotFound("File non trovato.")
        try:
            shutil.rmtree(full) if os.path.isdir(full) and not os.path.islink(full) else os.unlink(full)
        except OSError as e:
            raise self._oserr(e)
