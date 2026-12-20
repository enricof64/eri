# SPDX-License-Identifier: MPL-2.0
"""The ERI Files provider: the native WebDAV root of an `eri-files` server (`/dav/<space>/`).

It is the generic WebDAV adapter pointed at one space, with the device or Second Brain token as the Basic password
(the user name is ignored by the server). Nothing in it is specific to Nextcloud or Paperless, and nothing of ERI
Files leaks into the other providers: when the server is not there this provider is simply not configured.

The server answers the standard (RFC 4918) and keeps the revision of a file as its ETag, so `If-Match` and
`If-None-Match: *` mean what they say.
"""
from __future__ import annotations

from typing import Any, Callable, Optional
from urllib.parse import quote

import httpx

from .base import Capabilities
from .webdav import WebDavStore


class ERIFilesStore(WebDavStore):
    provider = "eri-files"
    capabilities = Capabilities()

    def __init__(self, url: str, space: str, token: str, root: str = "", *,
                 client: Optional[Callable[[], httpx.AsyncClient]] = None, tls_verify: Any = True,
                 guard_kind: Optional[str] = None, **kw):
        base = f"{(url or '').strip().rstrip('/')}/dav/{quote(space, safe='')}"
        super().__init__(base, "eri-files", token, root, flavor="generic", client=client, tls_verify=tls_verify,
                         guard_kind=guard_kind, label=kw.pop("label", "ERI Files"), **kw)
        self.space = space
