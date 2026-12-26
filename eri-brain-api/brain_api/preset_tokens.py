# SPDX-License-Identifier: MPL-2.0
"""Host-side minting of the dedicated MCP credentials (docs/dev/mcp-token-scoping.md, docs/operate/mcp-tokens.md).

A preset token is an `sbmcp_` row of `mcp_tokens` with a RESERVED name (`mcp-brain-a`, `mcp-brain-b`, `mcp-coding-a`, ...),
scope `all`, `created_by = system`, an expiry (default 90 days) and no idle timeout. The REST front door holds it to the
routes of its preset (shared/rest_auth.py). Possession of the host is the authority, as with the admin secret: this is run
through `scripts/eri-admin`, not exposed over HTTP.

The token value is printed ONCE, on stdout, alone on its line (everything else goes to stderr, so `> file` captures exactly the
value). It is never logged, never audited (the audit row has ids and names only) and only its SHA-256 is stored."""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import sys
from typing import List, Optional

from brain_core.auth.actor import MCP_PRESET_NAMES

PRESETS = ("brain", "coding", "combined")
SLOTS = ("a", "b")
DEFAULT_DAYS = 90
MAX_DAYS = 365


def preset_name(preset: str, slot: str) -> str:
    return f"mcp-{preset}-{slot}"


def _conn():
    from .store import get_pg_conn
    return get_pg_conn()


def _audit(action: str, target: str, **detail) -> None:
    """Names and ids only, never the value. Never fails the command (the change is already made)."""
    try:
        from .audit import _ensure_audit_table
        _ensure_audit_table()
        conn = _conn()
        try:
            with conn, conn.cursor() as cur:
                cur.execute("INSERT INTO brain_admin_audit(actor,via,target,action,detail) VALUES(%s,%s,%s,%s,%s)",
                            ("host", "cli", target, action, json.dumps(detail, default=str)))
        finally:
            conn.close()
    except Exception:  # noqa: BLE001
        print("warning: the audit row could not be written", file=sys.stderr)


def _taken(cur) -> List[str]:
    cur.execute("SELECT name FROM mcp_tokens WHERE name = ANY(%s)", (list(MCP_PRESET_NAMES),))
    return [r[0] for r in cur.fetchall()]


def mint(preset: str, slot: str = "", days: int = DEFAULT_DAYS, out: str = "") -> int:
    """Create the token, print its value once. Returns the exit status (0 ok, 2 refused)."""
    preset = (preset or "").strip().lower().removeprefix("mcp-")
    if preset not in PRESETS:
        print(f"error: --preset must be one of {', '.join(PRESETS)}", file=sys.stderr)
        return 2
    if not 1 <= days <= MAX_DAYS:
        print(f"error: --days must be between 1 and {MAX_DAYS}", file=sys.stderr)
        return 2
    slot = (slot or "").strip().lower()
    if slot and slot not in SLOTS:
        print("error: --slot must be a or b", file=sys.stderr)
        return 2
    from .tokens import _ensure_mcp_tokens_table
    _ensure_mcp_tokens_table()
    token = "sbmcp_" + secrets.token_hex(24)
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    conn = _conn()
    try:
        with conn, conn.cursor() as cur:
            taken = _taken(cur)
            free = [s for s in SLOTS if preset_name(preset, s) not in taken]
            if slot and slot not in free:
                print(f"error: {preset_name(preset, slot)} already exists: revoke it first "
                      f"(eri-admin revoke-token {preset_name(preset, slot)}) or use the other slot", file=sys.stderr)
                return 2
            if not slot:
                if not free:
                    print(f"error: both slots of {preset} are in use: revoke the old one first "
                          "(eri-admin token-status shows which)", file=sys.stderr)
                    return 2
                slot = free[0]
            name = preset_name(preset, slot)
            cur.execute("INSERT INTO mcp_tokens (name, token_hash, token_prefix, user_scope, created_by, expires_at) "
                        "VALUES (%s,%s,%s,'all','system', now() + (%s || ' days')::interval) "
                        "RETURNING id, expires_at", (name, token_hash, token[:6], str(days)))
            tid, expires_at = cur.fetchone()
    except Exception as e:  # noqa: BLE001 - a unique violation is two runs at once; say so, print no value
        print(f"error: the token was not created ({type(e).__name__})", file=sys.stderr)
        return 2
    finally:
        conn.close()
    if out:
        try:
            fd = os.open(out, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write(token + "\n")
        except OSError as e:
            print(f"error: the token was created ({name}) but {out} could not be written ({type(e).__name__}); "
                  f"revoke it and mint again: eri-admin revoke-token {name}", file=sys.stderr)
            return 2
    else:
        print(token)
    _audit("mcp-token.mint", name, id=tid, preset=preset, slot=slot, days=days)
    print(f"minted {name} (id {tid}), scope all, expires {expires_at:%Y-%m-%d}; the value is shown only once"
          + (f", written to {out} (mode 0600)" if out else ""), file=sys.stderr)
    return 0


def revoke(name: str) -> int:
    name = (name or "").strip().lower()
    if name not in MCP_PRESET_NAMES:
        print(f"error: only the preset tokens can be revoked here ({', '.join(MCP_PRESET_NAMES)})", file=sys.stderr)
        return 2
    conn = _conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("DELETE FROM mcp_tokens WHERE name=%s RETURNING id", (name,))
            row = cur.fetchone()
    finally:
        conn.close()
    if not row:
        print(f"{name}: no such token (already revoked)", file=sys.stderr)
        return 0
    _audit("mcp-token.revoke", name, id=row[0])
    print(f"revoked {name} (id {row[0]}); a service still holding it answers 401 within a minute", file=sys.stderr)
    return 0


def status(out=None) -> int:
    """One line per preset token: ids, dates, last use. No value, no prefix."""
    out = out or sys.stdout
    conn = _conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("SELECT name, id, created_at, expires_at, last_used_at FROM mcp_tokens WHERE name = ANY(%s) "
                        "ORDER BY name", (list(MCP_PRESET_NAMES),))
            rows = cur.fetchall()
    finally:
        conn.close()
    if not rows:
        print("no preset token exists", file=out)
    for name, tid, created, expires, used in rows:
        print(f"{name} id={tid} created={created:%Y-%m-%d} expires={expires:%Y-%m-%d}" if expires else
              f"{name} id={tid} created={created:%Y-%m-%d} expires=never", f"last_used={used:%Y-%m-%d %H:%M}" if used
              else "last_used=never", file=out)
    return 0


def run(argv: List[str]) -> Optional[int]:
    """`mint-token --preset P [--slot a|b] [--days N] [--out FILE]`, `revoke-token NAME`, `token-status`; None = not ours."""
    if not argv or argv[0] not in ("mint-token", "revoke-token", "token-status"):
        return None
    import argparse
    ap = argparse.ArgumentParser(prog=f"eri-admin {argv[0]}", add_help=True)
    if argv[0] == "mint-token":
        ap.add_argument("--preset", required=True, help="brain | coding | combined (the single-process eri-mcp)")
        ap.add_argument("--slot", default="", help="a | b (default: the first free one)")
        ap.add_argument("--days", type=int, default=DEFAULT_DAYS)
        ap.add_argument("--out", default="", help="write the value to this file (mode 0600) instead of stdout")
    elif argv[0] == "revoke-token":
        ap.add_argument("name")
    try:
        ns = ap.parse_args(argv[1:])
    except SystemExit as e:
        return int(e.code or 0) if isinstance(e.code, int) else 2
    if argv[0] == "mint-token":
        return mint(ns.preset, ns.slot, ns.days, ns.out)
    if argv[0] == "revoke-token":
        return revoke(ns.name)
    return status()
