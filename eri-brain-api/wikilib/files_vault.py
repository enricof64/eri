# SPDX-License-Identifier: MPL-2.0
"""`FilesVault`: the wiki vault contract (`vault.py`) over the ERI Files API (SPEC 1001.3, slice W1).

ERI Files is the storage of the wiki (one wiki space per scope); a managed Files space accepts no outside writer, so
the vault writes THROUGH the Files API, server as the only writer. The index stays rebuildable from the tree.

Layout: a vault path is `<space dir>/<wiki slug>/<page>.md` (as `FsVault`); in Files the space is the wiki space of
the scope, so the first component (the space dir) is dropped: `<wiki slug>/<page>.md`.

`FilesClient` is a thin sync client on an injected `httpx` transport (tests use `httpx.MockTransport`); the bearer
is the person's own short-lived Files session, so Files' own grants decide what is visible (a 404 is «not there»).
Not wired anywhere yet: a wiki switches to this store explicitly (W2), flag off.
"""
from __future__ import annotations

import hashlib
import uuid
from typing import Any, Dict, List, Optional, Tuple

import httpx

from .vault import MAX_ASSET_BYTES, MAX_FILES, MAX_PAGE_BYTES, VaultError, clean_rel


class FilesClient:
    def __init__(self, base: str, token: str, space: str, transport: Optional[httpx.BaseTransport] = None):
        if not base.startswith(("http://", "https://")):
            raise VaultError(422, "wiki.bad_store", "the Files address must be http(s)")
        self.space = space
        self._c = httpx.Client(base_url=base.rstrip("/"), headers={"Authorization": f"Bearer {token}"},
                               timeout=30.0, transport=transport, follow_redirects=False)

    def _req(self, method: str, path: str, **kw: Any) -> httpx.Response:
        try:
            return self._c.request(method, f"/v1/files/{self.space}{path}", **kw)
        except httpx.HTTPError:
            raise VaultError(502, "wiki.store_unreachable", "the Files server did not answer") from None

    def get(self, rel: str) -> Optional[Tuple[bytes, str]]:
        r = self._req("GET", "/content", params={"path": rel})
        if r.status_code == 404:
            return None
        if r.status_code >= 400:
            raise VaultError(502, "wiki.store_error", f"Files answered {r.status_code}")
        return r.content, r.headers.get("etag", "")

    def put(self, rel: str, data: bytes) -> str:
        self.mkdirs(rel.rsplit("/", 1)[0] if "/" in rel else "")
        r = self._req("PUT", "/content", params={"path": rel}, content=data,
                      headers={"X-Op-Id": uuid.uuid4().hex, "Content-Type": "application/octet-stream"})
        if r.status_code >= 400:
            raise VaultError(507 if r.status_code == 507 else 502, "wiki.store_error", f"Files answered {r.status_code}")
        if r.headers.get("etag"):
            return r.headers["etag"]
        try:
            return str(r.json().get("etag", "")) if r.content else ""
        except ValueError:
            return ""

    def ops(self, ops: List[Dict[str, Any]]) -> httpx.Response:
        return self._req("POST", "/ops", json={"ops": [{**o, "op_id": uuid.uuid4().hex} for o in ops]})

    def mkdirs(self, folder: str) -> None:
        acc = ""
        for part in [p for p in folder.split("/") if p]:
            acc = f"{acc}/{part}" if acc else part
            self.ops([{"op": "mkdir", "path": acc}])        # an existing folder is not an error worth stopping for

    def folder_uid(self, path: str) -> Optional[str]:
        """The Files id of the folder at `path` (names, from the space root), or None."""
        uid: Optional[str] = None
        for part in [p for p in path.split("/") if p]:
            hit = next((i for i in self.tree(uid) if i.get("name") == part and i.get("is_dir")), None)
            if hit is None:
                return None
            uid = hit["id"]
        return uid

    def tree(self, parent: Optional[str]) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        after: Optional[str] = None
        while True:
            q: Dict[str, Any] = {"limit": 500}
            if parent:
                q["parent"] = parent
            if after:
                q["after"] = after
            r = self._req("GET", "/tree", params=q)
            if r.status_code == 404:
                return out
            if r.status_code >= 400:
                raise VaultError(502, "wiki.store_error", f"Files answered {r.status_code}")
            body = r.json()
            out += list(body.get("items") or [])
            after = body.get("next") or body.get("after")
            if not after:
                return out


def _version(etag: str) -> int:
    return int(hashlib.sha1(etag.encode()).hexdigest()[:12], 16)


class FilesVault:
    """Same contract as `FsVault` / `MemVault`."""

    def __init__(self, client: FilesClient, max_files: int = MAX_FILES, base_dir: str = ""):
        self.c, self.max_files = client, max_files
        self.base = "/".join(clean_rel(base_dir).split("/")) if base_dir else ""   # e.g. `Projects/acme-kitchen` (SPEC 1001.3)

    def _files_path(self, rel: str) -> str:
        parts = clean_rel(rel).split("/")
        if len(parts) < 2:
            raise VaultError(422, "wiki.bad_path", "a page lives in a wiki folder")
        inner = "/".join(parts[1:])                        # drop the space dir
        return f"{self.base}/{inner}" if self.base else inner

    def read(self, rel: str) -> Optional[Tuple[str, int]]:
        got = self.c.get(self._files_path(rel))
        if got is None:
            return None
        data, etag = got
        if len(data) > MAX_PAGE_BYTES * 2:
            raise VaultError(422, "wiki.bad_path", "not a regular file or too large")
        return data.decode("utf-8", "replace"), _version(etag)

    def write(self, rel: str, text: str) -> int:
        raw = text.encode("utf-8")
        if len(raw) > MAX_PAGE_BYTES:
            raise VaultError(413, "wiki.too_large", "a page is at most 512 KiB")
        return _version(self.c.put(self._files_path(rel), raw))

    def delete(self, rel: str) -> bool:
        r = self.c.ops([{"op": "delete", "path": self._files_path(rel)}])
        return r.status_code < 400

    def write_bytes(self, rel: str, data: bytes) -> None:
        if len(data) > MAX_ASSET_BYTES:
            raise VaultError(413, "wiki.too_large", "an attachment is at most 20 MiB")
        self.c.put(self._files_path(rel), data)

    def read_bytes(self, rel: str) -> Optional[bytes]:
        got = self.c.get(self._files_path(rel))
        return None if got is None else got[0]

    def move(self, src: str, dst: str) -> None:
        s, d = self._files_path(src), self._files_path(dst)
        if self.c.get(s) is None:
            raise VaultError(404, "wiki.not_found", "file not found")
        if self.c.get(d) is not None:
            raise VaultError(409, "wiki.exists", "the target path is taken")
        self.c.mkdirs(d.rsplit("/", 1)[0] if "/" in d else "")
        r = self.c.ops([{"op": "move", "from": s, "to": d}])
        if r.status_code >= 400:
            raise VaultError(502, "wiki.store_error", f"Files answered {r.status_code}")

    def listing(self, prefix: str) -> List[str]:
        pre = clean_rel(prefix).rstrip("/")
        space_dir, _, folder = pre.partition("/")
        uid: Optional[str] = None
        if self.base:
            folder = f"{self.base}/{folder}" if folder else self.base
        for part in [p for p in folder.split("/") if p]:
            hit = next((i for i in self.c.tree(uid) if i.get("name") == part and i.get("is_dir")), None)
            if hit is None:
                return []
            uid = hit["id"]
        out: List[str] = []
        stack = [(uid, pre)]
        while stack:
            parent, path = stack.pop()
            for it in self.c.tree(parent):
                name = str(it.get("name") or "")
                if name.startswith(".tmp-"):
                    continue
                if it.get("is_dir"):
                    stack.append((it["id"], f"{path}/{name}"))
                else:
                    out.append(f"{path}/{name}")
        return sorted(out)

    def count(self) -> int:
        return len(self.listing_all())

    def listing_all(self) -> List[str]:
        out: List[str] = []
        stack: List[Tuple[Optional[str], str]] = [(None, "")]
        while stack:
            parent, path = stack.pop()
            for it in self.c.tree(parent):
                name = str(it.get("name") or "")
                if it.get("is_dir"):
                    stack.append((it["id"], f"{path}/{name}" if path else name))
                else:
                    out.append(f"{path}/{name}" if path else name)
        return out
