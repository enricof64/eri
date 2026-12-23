# SPDX-License-Identifier: MPL-2.0
"""The part of the ERI Files API that "file an attachment" (SPEC §941.3.8) needs, as a small port and its HTTP client. Kept out of
`mailclient/` on purpose: nothing in that package may issue an HTTP write verb, and this one writes to the person's OWN Files, never to a mailbox."""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Protocol

import httpx


class FilesError(Exception):
    """The Files server refused or could not answer. `code` is stable; the text never carries a name or a path."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


# ── the Files API, as ERI Mail needs it ─────────────────────────────────────

class FilesPort(Protocol):
    async def spaces(self) -> List[Dict[str, Any]]: ...
    async def children(self, space: str, parent: Optional[str], after: Optional[str] = None) -> Dict[str, Any]: ...
    async def put(self, space: str, folder: str, name: str, data: bytes, op_id: str) -> Dict[str, Any]: ...
    async def delete(self, space: str, folder: str, name: str, op_id: str) -> None: ...


class HttpFilesPort:
    """ERI Files' native API with the person's own short-lived session (`files_session.mint`). Operator-configured base URL, plain
    http on the installation network like the Files server's other internal clients."""

    def __init__(self, base: str, token: str, transport: Optional[httpx.AsyncBaseTransport] = None):
        if not re.match(r"^https?://", base):
            raise FilesError("files_url_invalid")
        self.base, self._h, self._t = base.rstrip("/"), {"Authorization": f"Bearer {token}"}, transport

    async def _req(self, method: str, path: str, **kw: Any) -> httpx.Response:
        try:
            async with httpx.AsyncClient(timeout=30.0, transport=self._t, follow_redirects=False) as c:
                r = await c.request(method, self.base + path, headers={**self._h, **kw.pop("headers", {})}, **kw)
        except httpx.HTTPError:
            raise FilesError("files_unreachable") from None
        if r.status_code in (401, 403):
            raise FilesError("files_forbidden")
        if r.status_code == 409:
            raise FilesError("files_conflict")
        if r.status_code >= 400:
            raise FilesError("files_error")
        return r

    async def spaces(self) -> List[Dict[str, Any]]:
        return list((await self._req("GET", "/v1/files/spaces")).json().get("spaces") or [])

    async def children(self, space: str, parent: Optional[str], after: Optional[str] = None) -> Dict[str, Any]:
        q: Dict[str, Any] = {"limit": 500}
        if parent:
            q["parent"] = parent
        if after:
            q["after"] = after
        return (await self._req("GET", f"/v1/files/{space}/tree", params=q)).json()

    async def put(self, space: str, folder: str, name: str, data: bytes, op_id: str) -> Dict[str, Any]:
        r = await self._req("PUT", f"/v1/files/{space}/content", params={"root": folder, "path": name}, content=data,
                            headers={"X-Op-Id": op_id, "If-None-Match": "*", "Content-Type": "application/octet-stream"})
        try:
            return r.json() if r.content else {}
        except ValueError:
            return {}

    async def delete(self, space: str, folder: str, name: str, op_id: str) -> None:
        await self._req("POST", f"/v1/files/{space}/ops", json={"ops": [{"op": "delete", "path": name, "root": folder, "op_id": op_id}]})
