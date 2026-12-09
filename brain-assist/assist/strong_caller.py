# SPDX-License-Identifier: AGPL-3.0-only
"""Who is the person's OWN client (SPEC §771.1.2, §854.4, §857): the rules shared by everything that must not be done by a LAN
identity, an agent's token, a machine token or an unrestricted token: driving a machine, confirming an automatic crew, changing the
safety settings. Kept apart from the remote-control module so that other modules can use the rule without importing it (§580.2)."""
from __future__ import annotations

import re

from .auth import Principal
from .errors import ApiError

# a CLI machine's token names (`eri-cli-<owner>-<machine>`, `app-<owner>-eri-cli-*`): a machine does not act for the person
CLI_NAME = re.compile(r"^(eri-cli-[a-z0-9_.-]+-.+|app-[a-z0-9_.-]+-eri-cli-.+)$")


def web_login(p: Principal) -> bool:
    """The owner's browser with a real login: `web:<owner>` + `identity_source == "oidc"` (the rule of
    `approvals.web_approver`, SPEC §26.3, without its OPS_OWNERS list: who may use ERI Code is `require_code`'s call).
    Never `lan:`, never an unrestricted principal."""
    return (not p.unrestricted and p.token_name == f"web:{p.user_id}"
            and getattr(p, "identity_source", "") == "oidc")


def names_ok(p: Principal, code: str = "remote.not_allowed", what: str = "drive a machine") -> None:
    """The client rules of `driver`, without the feature switch and ERI Code's gate (SPEC §771.1.2): not `lan:`, not an unrestricted
    token, a browser only with the identity provider, never a CLI machine token. `code` and `what` word the refusal for the caller."""
    name = (p.token_name or "").strip().lower()
    if p.unrestricted or not name or name.startswith("lan:") or getattr(p, "identity_source", "") == "lan":
        raise ApiError(403, code, f"this client may not {what}")
    if name.startswith("web:"):
        if not web_login(p):
            raise ApiError(403, code, "a browser must be signed in with the identity provider")
        return
    if CLI_NAME.match(name):
        raise ApiError(403, code, f"a machine token cannot {what}")
