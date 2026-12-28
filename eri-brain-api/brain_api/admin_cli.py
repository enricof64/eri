# SPDX-License-Identifier: MPL-2.0
"""Host-side break-glass (docs/operate/second-factor.md). Run inside the eri-brain-api container:

    python -m brain_api.admin_cli 2fa-disable <user_id>     remove one person's second factor and unlock them
    python -m brain_api.admin_cli 2fa-status  <user_id>     enrolled / recovery codes left (never a secret)
    python -m brain_api.admin_cli mint-token --preset brain|coding|combined [--slot a|b] [--days N] [--out FILE]
                                                            a dedicated MCP credential; the value is printed ONCE, on stdout
    python -m brain_api.admin_cli revoke-token <name>       revoke a preset token (mcp-brain-a, ...)
    python -m brain_api.admin_cli token-status              the preset tokens: ids and dates, never a value
    python -m brain_api.admin_cli rag-purge-source <source> [--user ID] [--apply --confirm <source>]
                                                            count (default) or remove every indexed document of one source
    python -m brain_api.admin_cli rag-relink-source --from <src> --to <src> --mapping FILE [--user ID] [--allow-scope-change]
                                                    [--batch N] [--apply --confirm <src>]
    python -m brain_api.admin_cli rag-relink-source --revert BACKUP_FILE [--apply]
                                                            move indexed documents to their new identity IN PLACE (no re-embedding);
                                                            counts by default (docs/operate/rag-relink-source.md)

Possession of the host is the authority, as with the admin secret. One audit row is written (ids only). Idempotent."""
from __future__ import annotations

import sys


def _rag_purge(argv) -> int:
    """Counts by default; `--apply --confirm <source>` removes. Counts only on stdout."""
    import json

    from fastapi import HTTPException

    from . import erase
    src = argv[0].strip().lower() if argv and not argv[0].startswith("--") else ""
    rest = argv[1:] if src else argv

    def opt(name):
        return rest[rest.index(name) + 1] if name in rest and rest.index(name) + 1 < len(rest) else ""
    if not src:
        print(__doc__.strip().split("\n\n")[0], file=sys.stderr)
        return 2
    live = "--apply" in rest
    if live and opt("--confirm").strip().lower() != src:
        print("refused: --apply needs --confirm <the exact source name>", file=sys.stderr)
        return 2
    try:
        rep = erase.purge_source(src, opt("--user"), live, actor="host", via="cli")
    except HTTPException as e:
        print(f"failed: {e.detail}", file=sys.stderr)
        return 1
    print(json.dumps(rep, indent=1, ensure_ascii=False))
    return 0


def _relink(argv) -> int:
    """Counts only on stdout. Dry run unless `--apply`; `--apply` needs `--confirm <from source>` (or, for a revert, nothing else)."""
    import json

    from . import rag_relink
    from .store import get_pg_conn

    def opt(name):
        return argv[argv.index(name) + 1] if name in argv and argv.index(name) + 1 < len(argv) else ""
    live = "--apply" in argv
    conn = None
    try:
        if "--revert" in argv:
            conn = get_pg_conn(long_running=True, pooled=False)
            rep = {"mode": "revert" if live else "revert_dry_run",
                   "restored": rag_relink.revert_file(conn, opt("--revert"), live)}
        else:
            src, dst, mp = opt("--from"), opt("--to"), opt("--mapping")
            if not (src and dst and mp):
                print(__doc__.strip().split("\n\n")[0], file=sys.stderr)
                return 2
            batch = int(opt("--batch") or rag_relink.BATCH_DEFAULT)
            if live and opt("--confirm").strip().lower() != src.strip().lower():
                raise rag_relink.RelinkError("--apply needs --confirm <the exact FROM source name>")
            conn = get_pg_conn(long_running=True, pooled=False)
            rep = rag_relink.run(conn, src, dst, mp, opt("--user"), live, opt("--confirm"), batch,
                                 "--allow-scope-change" in argv, opt("--out-dir"))
    except (rag_relink.RelinkError, ValueError) as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    finally:
        if conn is not None:
            conn.close()
    print(json.dumps(rep, indent=1, ensure_ascii=False))
    return 0


def _run(argv, store=None) -> int:
    if argv and argv[0] in ("mint-token", "revoke-token", "token-status"):
        from . import preset_tokens
        return preset_tokens.run(argv)
    if argv and argv[0] == "rag-purge-source":
        return _rag_purge(argv[1:])
    if argv and argv[0] == "rag-relink-source":
        return _relink(argv[1:])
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
