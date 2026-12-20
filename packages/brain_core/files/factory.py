# SPDX-License-Identifier: MPL-2.0
"""Build a FileStore from a connection (the connector registry row of a person) or from the environment."""
from __future__ import annotations

from typing import Any, Callable, Dict, Optional

from .base import FileStore
from .eri_files import ERIFilesStore
from .local import LocalDirStore
from .nextcloud import NextcloudStore
from .webdav import FLAVORS, WebDavStore

PROVIDERS = ("nextcloud", "webdav", "local", "eri-files")
# The SSRF guard kind per provider. `nextcloud` is the pre-guard connection and stays exactly as it was (no guard on
# this path: the owner's server is on the LAN); every NEW kind is enforced (SPEC 784.2e).
GUARD_KIND = {"nextcloud": None, "webdav": "webdav", "eri-files": "webdav"}


def make_store(provider: str, cfg: Dict[str, Any], *, client: Optional[Callable] = None,
               tls_verify: Any = True, root: str = "") -> FileStore:
    """`cfg`: the connection fields (`url`, `user`, `password`, and for `webdav` an optional `flavor`; for `local`
    `root` and `writable`)."""
    if provider == "nextcloud":
        return NextcloudStore(str(cfg["url"]), str(cfg["user"]), str(cfg["password"]), root, client=client,
                              tls_verify=tls_verify)
    if provider == "webdav":
        flavor = str(cfg.get("flavor") or "generic").lower()
        flavor = flavor if flavor in FLAVORS else "generic"
        return WebDavStore(str(cfg["url"]), str(cfg["user"]), str(cfg["password"]), root, flavor=flavor,
                           client=client, tls_verify=tls_verify, guard_kind=GUARD_KIND["webdav"])
    if provider == "eri-files":
        # `url` is the server (http://eri-files:8795), `space` the space name, `token` a device token or a Second Brain one
        space = str(cfg.get("space") or "").strip()
        if not space or not str(cfg.get("url") or "").strip():
            raise ValueError("an eri-files connection needs `url` and `space`")
        return ERIFilesStore(str(cfg["url"]), space, str(cfg.get("token") or cfg.get("password") or ""), root,
                             client=client, tls_verify=tls_verify, guard_kind=GUARD_KIND["eri-files"])
    if provider == "local":
        return LocalDirStore(str(cfg["root"]), writable=str(cfg.get("writable", "")).lower() in ("1", "true", "yes", "on"))
    raise ValueError(f"unknown file provider {provider!r}")
