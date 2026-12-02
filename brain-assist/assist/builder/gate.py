# SPDX-License-Identifier: AGPL-3.0-only
"""Who may use a builder profile, and from where (SPEC §814.2).

Three independent conditions, all checked server-side and again at execution:

1. the profile's flag (`ARCHITECT_ENABLED`),
2. the OWNER of the installation (`MCP_OWNERS`, else `MAIL_OWNERS`; never a service token, never a work space),
3. the SURFACE: the web dashboard or the desktop app, i.e. a real login through the dashboard's OIDC door
   (`identity_source == "oidc"`). The desktop app carries the same oauth2-proxy session cookies as the browser (SPEC
   §208), so it arrives as the same identity. The Android and iOS apps authenticate with device bearer tokens
   (`identity_source == ""`) and the break-glass LAN door is `lan`: both are refused. The `client` a socket declares
   in its `hello` is NOT used for this: it is self-declared and the apps and the web chat all say `chat`.
"""
from __future__ import annotations

import os
from typing import Any

from .. import authz

SURFACE_MESSAGE = ("ERI Architect is only available in the Studio of the web dashboard or the desktop app, "
                   "signed in as the owner. It is not available in the phone apps.")


def flag(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in ("1", "true", "yes", "on")


def is_owner(p: Any) -> bool:
    if p is None or getattr(p, "space", None) is not None:
        return False
    return authz.is_owner(p, "MCP_OWNERS", "MAIL_OWNERS")


def surface_ok(p: Any) -> bool:
    """A real web or desktop login of this person (not a bearer token, not the LAN door)."""
    return p is not None and getattr(p, "identity_source", "") == "oidc" and not getattr(p, "unrestricted", False)


def allowed(p: Any, flag_name: str) -> bool:
    return flag(flag_name) and is_owner(p) and surface_ok(p)
