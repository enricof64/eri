# SPDX-License-Identifier: MPL-2.0
"""Host-side break-glass (docs/operate/second-factor.md). Run inside the eri-brain-api container:

    python -m brain_api.admin_cli 2fa-disable <user_id>     remove one person's second factor and unlock them
    python -m brain_api.admin_cli 2fa-status  <user_id>     enrolled / recovery codes left (never a secret)
    python -m brain_api.admin_cli mint-token --preset brain|coding|combined [--slot a|b] [--days N] [--out FILE]
                                                            a dedicated MCP credential; the value is printed ONCE, on stdout
    python -m brain_api.admin_cli revoke-token <name>       revoke a preset token (mcp-brain-a, ...)
    python -m brain_api.admin_cli token-status              the preset tokens: ids and dates, never a value

Possession of the host is the authority, as with the admin secret. One audit row is written (ids only). Idempotent."""
from __future__ import annotations

import sys


def _run(argv, store=None) -> int:
    if argv and argv[0] in ("mint-token", "revoke-token", "token-status"):
        from . import preset_tokens
        return preset_tokens.run(argv)
    from . import second_factor as sf
    if len(argv) != 2 or argv[0] not in ("2fa-disable", "2fa-status") or not argv[1].strip():
        print(__doc__.strip().split("\n\n")[0], file=sys.stderr)
        return 2
    uid = argv[1].strip().lower()
    st_store = store or sf._store
    if argv[0] == "2fa-status":
        st = st_store.get(uid)
        print(f"user={uid} enrolled={bool(st.get('confirmed'))} recovery_left={len(st.get('recovery_hashes') or [])}")
        return 0
    st_store.drop(uid)
    sf.audit("host", uid, "2fa.breakglass")
    print(f"2fa disabled for {uid}; the next sign-in enrols again if the policy requires it")
    return 0


if __name__ == "__main__":
    raise SystemExit(_run(sys.argv[1:]))
