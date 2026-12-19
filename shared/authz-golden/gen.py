#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Regenerates the authorisation vectors (D0 of the data plane, rust-plan §7.1).

    python3 shared/authz-golden/gen.py          # rewrite verdicts.jsonl and actors.jsonl
    python3 shared/authz-golden/gen.py --check  # exit 1 when a file is stale

verdicts.jsonl  token row + registry snapshot (+ SPACES_ENABLED) -> brain_core.auth.tokens.verdict()
actors.jsonl    request headers + path -> brain_core.auth.actor.ActorResolver: the Actor, or (status, code)

Any change to the token verdict or the actor resolver must come with regenerated files (CI runs
--check), so a second implementation (a Rust `eri-authz`) can be held to the SAME answers.
Every name is synthetic. Not covered yet: the full cross-product of §7.1 (impersonation,
REST_AUTH_MODE, the proxy secret, project-scoped members); the cases below are the verdict
matrix and the header combinations of the existing unit tests.
"""
from __future__ import annotations

import copy
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent / "packages"))
from brain_core.auth import tokens  # noqa: E402
from brain_core.auth.actor import ActorResolver, AuthConfig  # noqa: E402

NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)
WS = "ws_01JABCDEFGHJKMNPQRSTVWXYZ0"
WS_SEL = "ws_01JZZZZZZZZZZZZZZZZZZZZZZ0"
SC, SC_SEL = "w-7k2m9q4z", "w-aaaaaaaa"
PA = "pr_01JAAAAAAAAAAAAAAAAAAAAAAA"


def _u(kind="human", active=True, admin=False, primary=False, owner=None):
    return {"kind": kind, "emails": [], "is_primary": primary, "active": active, "is_admin": admin,
            "owner_id": owner}


def registry():
    users = {
        "alice": _u(admin=True, primary=True),
        "bob": _u(),
        "carol": _u(active=False),                   # deactivated after her tokens were minted
        "dave": _u(),                                # shares nothing
        "family": _u("shared"),
        "club": _u("shared", active=False),          # a deactivated group
        "bob-agents": _u("agent", owner="bob"),
        "helper": _u("agent", owner="alice"),
        "orphan": _u("agent", owner="carol"),        # owned by a deactivated person
        SC: _u("work"), SC + "-agents": _u("agent", owner=SC),
        SC_SEL: _u("work"), SC_SEL + "-agents": _u("agent", owner=SC_SEL),
    }
    for u, d in users.items():
        d["user_id"] = u
        if d["kind"] == "human":
            d["emails"] = [f"{u}@example.org"]
    grants = [
        ("alice", "family", "member", "alice"), ("bob", "family", "member", "alice"),
        ("carol", "family", "member", "alice"), ("bob-agents", "family", "member", "bob"),
        ("bob", "club", "member", "alice"),
        ("bob", "alice", "reader", "alice"),         # alice lets bob read her documents
        ("dave", "helper", "reader", "alice"),
        ("bob", SC, "member", "legacy"),             # a member grant on a work scope (never a group)
        ("dave", SC + "-agents", "reader", "alice"),  # a reader grant on a work agent scope (never opens it)
        ("bob", "family", "bogus", "x"),             # an unknown mode: ignored
    ]
    return {
        "users": users, "groups": {"alice": ["family"], "bob": ["family"]}, "grants": grants,
        "primary": "alice",
        "spaces": {WS: {"id": WS, "kind": "work", "scope_id": SC, "name": "W", "status": "active"},
                   WS_SEL: {"id": WS_SEL, "kind": "work", "scope_id": SC_SEL, "name": "S", "status": "active"}},
        "space_members": {
            WS: {"bob": {"role": "owner", "project_scope": "all", "expires_at": None, "projects": {}},
                 "dave": {"role": "member", "project_scope": "all", "expires_at": None, "projects": {}}},
            WS_SEL: {"bob": {"role": "member", "project_scope": "selected", "expires_at": None,
                             "projects": {PA: "member"}}}},
        "projects": {PA: {"space_id": WS_SEL, "slug": "acme"}},
    }


def no_primary(reg):
    r = copy.deepcopy(reg)
    r["primary"] = ""
    return r


# (name, row). Row = what fetch_row returns: (name, user_scope, space_id, created_by, project_id, capabilities)
ROWS = [
    ("unknown", None),
    ("empty_scope", ("t", "", None, None, None, None)),
    ("blank_scope", ("t", "  ", None, None, None, None)),
    ("all_service", ("internal-services", "all", None, None, None, None)),
    ("all_personal", ("claude-code-laptop", "ALL", None, "alice", None, None)),
    ("all_with_caps", ("ro", "all", None, None, None, ["memory.read", "docs.read"])),
    ("legacy_two_columns", ("old", "bob")),
    ("legacy_four_columns", ("old", "bob", None, "bob")),
    ("bob", ("app-bob", "bob", "", "bob", "", None)),
    ("bob_family", ("app-bob", "bob+family", None, "bob", None, None)),
    ("bob_family_spaces", ("app-bob", " Bob + family ", None, "bob", None, None)),
    ("bob_double_plus", ("app-bob", "bob++family", None, "bob", None, None)),
    ("alice_family", ("app-alice", "alice+family", None, "alice", None, None)),
    ("dave", ("app-dave", "dave", None, "dave", None, None)),
    ("carol_deactivated", ("app-carol", "carol+family", None, "carol", None, None)),
    ("family_first", ("shared", "family", None, "alice", None, None)),
    ("club_deactivated_group", ("x", "club", None, "bob", None, None)),
    ("agent_first", ("agent", "bob-agents", None, "bob", None, None)),
    ("agent_of_alice", ("agent", "helper", None, "alice", None, None)),
    ("orphan_agent", ("agent", "orphan", None, "carol", None, None)),
    ("unknown_person", ("ghost", "ghost+family", None, "ghost", None, None)),
    ("work_scope_unbound", ("w", SC, None, "bob", None, None)),
    ("bob_with_caps", ("plain", "bob", "", "bob", "", ["memory.read"])),
    ("capture_bob", ("capture-x", "bob+family", "", "bob", "", ["code.capture"])),
    ("capture_carol", ("capture-c", "carol", "", "carol", "", ["code.capture"])),
    ("capture_all", ("capture-a", "all", "", "alice", "", ["code.capture"])),
    ("capture_work_scope", ("capture-w", SC, "", "bob", "", ["code.capture"])),
    ("capture_agent", ("capture-g", "bob-agents", "", "bob", "", ["code.capture"])),
    ("space_owner", ("bob-work", f"{SC}+{SC}-agents", WS, "bob", None, None)),
    ("space_member", ("dave-work", SC, WS, "dave", "", None)),
    ("space_not_member", ("alice-work", SC, WS, "alice", "", None)),
    ("space_owner_caps", ("bob-ro", SC, WS, "bob", None, ["docs.read"])),
    ("space_project", ("bob-proj", SC_SEL, WS_SEL, "bob", PA, None)),
    ("space_unknown", ("bob-x", SC, "ws_01JUNKNOWNUNKNOWNUNKNOWNUN0", "bob", None, None)),
    ("space_owner_deactivated", ("carol-work", SC, WS, "carol", None, None)),
    ("space_four_columns", ("bob-work", SC, WS, "bob")),
]


def verdict_cases():
    out = []
    for reg_name, reg in (("registry", registry()), ("no_primary", no_primary(registry()))):
        for enabled in (False, True):
            for name, row in ROWS:
                if reg_name == "no_primary" and not name.startswith("all_"):
                    continue
                v = tokens.verdict(row, reg, spaces_enabled=enabled, default_primary="owner", now=NOW)
                out.append({"fn": "verdict", "name": name, "registry": reg_name, "spaces_enabled": enabled,
                            "default_primary": "owner", "row": list(row) if row is not None else None, "out": v})
    for tok in ("sbmcp_example", "sbmcp_èé", ""):
        out.append({"fn": "hash_token", "token": tok, "out": tokens.hash_token(tok)})
    return out


# ── the actor resolver, fed by the verdicts above ──────────────────────────────
ADMIN, SERVICE = "admin-token-example", "service-token-example"  # gitleaks:allow
TOKEN_ROWS = {"sbmcp_" + n: r for n, r in ROWS if r is not None}


def _actor_out(act):
    return {"user_id": act.user_id, "is_admin": act.is_admin, "via": act.via, "email": act.email,
            "scopes": list(act.scopes),
            "write_scopes": None if act.write_scopes is None else list(act.write_scopes),
            "space": None if act.space is None else act.space.as_dict(),
            "deny": sorted(act.deny), "bound_space": act.bound_space, "bound_project": act.bound_project,
            "capabilities": None if act.capabilities is None else sorted(act.capabilities),
            "service": act.service}


def actor_cases():
    reg = registry()
    out = []
    for enabled in (False, True):
        def verifier(token, _e=enabled):
            return tokens.verdict(TOKEN_ROWS.get(token), reg, spaces_enabled=_e, default_primary="owner", now=NOW)
        for trust in (False, True):
            cfg = AuthConfig(admin_token=ADMIN, rest_token=SERVICE, trust_identity_header=trust,
                             spaces_enabled=enabled)
            res = ActorResolver(lambda: reg, cfg, mcp_verifier=verifier)
            headers_set = [
                ("anonymous", {}),
                ("admin", {"X-Admin-Token": ADMIN}),
                ("admin_wrong", {"X-Admin-Token": "nope"}),
                ("service", {"Authorization": f"Bearer {SERVICE}"}),
                ("oidc_alice", {"X-Forwarded-Email": "alice@example.org"}),
                ("oidc_over_service", {"X-Forwarded-Email": "bob@example.org", "Authorization": f"Bearer {SERVICE}"}),
                ("unknown_mcp", {"Authorization": "Bearer sbmcp_nope"}),
            ] + [(f"mcp_{n}", {"Authorization": f"Bearer sbmcp_{n}"}) for n, r in ROWS if r is not None] + [
                ("space_header_member", {"Authorization": "Bearer sbmcp_bob_family", "X-Brain-Space": WS}),
                ("space_header_stranger", {"Authorization": "Bearer sbmcp_dave", "X-Brain-Space": WS_SEL}),
                ("lan_origin_service", {"Authorization": f"Bearer {SERVICE}", "X-Brain-Origin": "lan"}),
            ]
            for name, h in headers_set:
                case = {"fn": "resolve_headers", "name": name, "spaces_enabled": enabled,
                        "trust_identity_header": trust, "headers": h, "path": "/v1/search"}
                try:
                    case["out"] = _actor_out(res.resolve_headers(h, "/v1/search"))
                except Exception as e:  # HTTPException: the status and the code, never the message
                    case["error"] = {"status": getattr(e, "status_code", None),
                                     "code": (getattr(e, "headers", None) or {}).get("X-Error-Code")}
                out.append(case)
    return out


def _render(rows):
    return "".join(json.dumps(c, sort_keys=True, ensure_ascii=False) + "\n" for c in rows)


def files():
    return {"verdicts.jsonl": _render(verdict_cases()), "actors.jsonl": _render(actor_cases())}


if __name__ == "__main__":
    out = files()
    if "--check" in sys.argv:
        stale = [n for n, body in out.items() if not (HERE / n).exists() or (HERE / n).read_text(encoding="utf-8") != body]
        for n in stale:
            print(f"stale: shared/authz-golden/{n} (run python3 shared/authz-golden/gen.py and commit it)")
        sys.exit(1 if stale else 0)
    for n, body in out.items():
        (HERE / n).write_text(body, encoding="utf-8")
        print(f"wrote {HERE / n} ({body.count(chr(10))} cases)")
