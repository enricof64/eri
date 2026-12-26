#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Create, list, narrow and revoke the personal access tokens of Wealthfolio's native MCP server (SPEC §878).

Standard library only. It talks to Wealthfolio's SESSION API (the one the web app uses; verified on 3.13.1):
`POST /api/v1/auth/login`, then `GET|POST /api/v1/agent-access/tokens`, `PATCH|DELETE /api/v1/agent-access/tokens/{id}`,
`GET /api/v1/agent-access/status|audit`. It prints NOTHING secret: the new token goes only to the file given
with `--out`, created with mode 0600 (never overwritten without `--force`), and the password is read from a file.

  WF_URL=http://wealthfolio:8088 WF_PASSWORD_FILE=~/.wf-password \\
  python3 integrations/portfolio-tracker/scripts/mcp_token.py create --preset read --name eri-finance-read \\
          --out /path/to/secrets/wf_mcp_read

  presets   the three use cases and their scopes
  create    make a token (`--preset read|advisor|bookkeeper|full` or `--scopes a,b`), `--expires-days N` optional
  list      id, name, prefix, scopes, last use, expiry: never a token value
  scopes    change the scopes of an existing token (`<id|name> --preset ...`)
  revoke    delete a token (`<id|name>`)
  status    is the MCP server on (`WF_MCP_ENABLED`), is the audit on
  audit     the latest tool calls (tool, outcome, token fingerprint)

`WF_PASSWORD(_FILE)` is the Wealthfolio password; leave it out only for an instance without authentication
(a loopback-only development server). The Wealthfolio server must run with `WF_MCP_ENABLED=true`, and
`WF_MCP_ALLOWED_HOSTS` must list the host name the client will use (e.g. `wealthfolio:8088`).
"""
from __future__ import annotations

import argparse
import datetime
import http.cookiejar
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

READ = ["accounts:read", "holdings:read", "performance:read", "activities:read", "financial-planning:read",
        "health:read", "classification:read", "spending:read"]
ADVISOR = READ + ["activities:draft", "classification:suggest"]
BOOKKEEPER = ADVISOR + ["activities:write", "classification:write", "market-data:write", "spending:write",
                        "budget:write"]
FULL = BOOKKEEPER + ["accounts:write", "holdings:write"]
PRESETS: Dict[str, Dict[str, Any]] = {
    "read": {"scopes": READ, "what": "reads and previews everything; cannot change anything (the safe default)"},
    "advisor": {"scopes": ADVISOR, "what": "read + draft activities and propose classifications; no commits"},
    "bookkeeper": {"scopes": BOOKKEEPER, "what": "advisor + commit activities, prices, categories, spending, budgets"},
    "full": {"scopes": FULL, "what": "everything, also accounts and holdings snapshots (what the packaged ERI Finance preset needs; its allowlist and the phone approval still gate every commit)"},
}
ALL_SCOPES = set(FULL)
# the server refuses a write scope without its matching read/draft/suggest scope (AGENT_SCOPE_DEPENDENCY)
NEEDS = {"accounts:write": "accounts:read", "holdings:write": "holdings:read", "activities:write": "activities:draft",
         "classification:write": "classification:suggest", "spending:write": "spending:read"}


class Fail(Exception):
    pass


def secret(name: str) -> str:
    path = os.environ.get(name + "_FILE", "").strip()
    if path:
        return Path(path).expanduser().read_text(encoding="utf-8").strip()
    return os.environ.get(name, "").strip()


def validate(scopes: List[str]) -> List[str]:
    out = list(dict.fromkeys(s.strip() for s in scopes if s.strip()))
    bad = [s for s in out if s not in ALL_SCOPES]
    if not out or bad:
        raise Fail("unknown or empty scopes: " + (", ".join(bad) or "none given"))
    for s, need in NEEDS.items():
        if s in out and need not in out:
            raise Fail(f"{s} needs {need}")
    return out


def pick_scopes(preset: Optional[str], scopes: Optional[str]) -> List[str]:
    if bool(preset) == bool(scopes):
        raise Fail("give exactly one of --preset and --scopes")
    if preset:
        return list(PRESETS[preset]["scopes"])
    return validate((scopes or "").split(","))


class Api:
    def __init__(self, base: str) -> None:
        self.base = base.rstrip("/") + "/api/v1"
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def call(self, method: str, path: str, body: Any = None) -> Any:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method,
                                     headers={"Content-Type": "application/json"})
        try:
            with self.opener.open(req, timeout=30) as r:
                raw = r.read()
        except urllib.error.HTTPError as e:
            try:
                err = json.loads(e.read().decode("utf-8", "replace"))
                why = f"{err.get('errorCode', '')} {err.get('message', '')}".strip()
            except ValueError:
                why = ""
            raise Fail(f"{method} {path}: HTTP {e.code} {why}"[:300]) from None
        except urllib.error.URLError as e:
            raise Fail(f"{method} {path}: {type(e.reason).__name__}") from None
        return json.loads(raw) if raw else None

    def login(self, password: str) -> None:
        self.call("POST", "/auth/login", {"password": password})


def connect() -> Api:
    url = os.environ.get("WF_URL", "").strip()
    if not url:
        raise Fail("WF_URL is required (e.g. http://wealthfolio:8088)")
    api = Api(url)
    pw = secret("WF_PASSWORD")
    if pw:
        api.login(pw)
    return api


def find(api: Api, ref: str) -> Dict[str, Any]:
    rows = api.call("GET", "/agent-access/tokens") or []
    hit = [t for t in rows if t.get("id") == ref] or [t for t in rows if t.get("name") == ref]
    if len(hit) != 1:
        raise Fail(f"{'no' if not hit else 'several'} token matches «{ref}»: use the id from `list`")
    return hit[0]


def write_secret_file(path: Path, value: str, force: bool) -> None:
    path = path.expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and not force:
        raise Fail(f"{path} exists: use --force to replace it (the old token keeps working until revoked)")
    tmp = path.with_name(path.name + f".new{os.getpid()}")
    fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(value + "\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()


def show(t: Dict[str, Any]) -> str:
    return (f"{t.get('id')}  {t.get('name')}  prefix={t.get('tokenPrefix')}  expires={t.get('expiresAt') or 'never'}  "
            f"last_used={t.get('lastUsedAt') or '-'}\n    scopes: {', '.join(t.get('scopes') or [])}")


def cmd_presets(_a: argparse.Namespace) -> None:
    for name, p in PRESETS.items():
        print(f"{name}: {p['what']}\n    {', '.join(p['scopes'])}")


def cmd_create(a: argparse.Namespace) -> None:
    scopes = pick_scopes(a.preset, a.scopes)
    out = Path(a.out)
    if out.expanduser().exists() and not a.force:           # before creating anything on the server
        raise Fail(f"{out} exists: use --force to replace it")
    body: Dict[str, Any] = {"name": a.name, "scopes": scopes}
    if a.expires_days:
        body["expiresAt"] = (datetime.datetime.now(datetime.timezone.utc)
                             + datetime.timedelta(days=a.expires_days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    created = connect().call("POST", "/agent-access/tokens", body)
    token = str((created or {}).get("token") or "")
    if not token:
        raise Fail("the server returned no token")
    write_secret_file(out, token, a.force)
    print(f"created {created.get('id')}  {created.get('name')}  prefix={created.get('tokenPrefix')}\n"
          f"    scopes: {', '.join(created.get('scopes') or [])}\n    token written to {out} (mode 0600); it is not shown again")


def cmd_list(_a: argparse.Namespace) -> None:
    rows = connect().call("GET", "/agent-access/tokens") or []
    print("\n".join(show(t) for t in rows) if rows else "no tokens")


def cmd_scopes(a: argparse.Namespace) -> None:
    api = connect()
    t = find(api, a.ref)
    new = api.call("PATCH", f"/agent-access/tokens/{t['id']}", {"scopes": pick_scopes(a.preset, a.scopes)})
    print("updated\n" + show(new))


def cmd_revoke(a: argparse.Namespace) -> None:
    api = connect()
    t = find(api, a.ref)
    api.call("DELETE", f"/agent-access/tokens/{t['id']}")
    print(f"revoked {t['id']}  {t.get('name')}")


def cmd_status(_a: argparse.Namespace) -> None:
    print(json.dumps(connect().call("GET", "/agent-access/status")))


def cmd_audit(a: argparse.Namespace) -> None:
    rows = (connect().call("GET", "/agent-access/audit") or {}).get("items", [])[:a.limit]
    for r in rows:
        print(f"{r.get('createdAt')}  {r.get('tool')}  {r.get('outcome')}  {r.get('actorFingerprint')}")
    if not rows:
        print("no audit entries")


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("presets").set_defaults(fn=cmd_presets)
    c = sub.add_parser("create")
    c.add_argument("--name", required=True)
    c.add_argument("--preset", choices=sorted(PRESETS))
    c.add_argument("--scopes")
    c.add_argument("--out", required=True, help="file for the token (created 0600)")
    c.add_argument("--expires-days", type=int, default=0)
    c.add_argument("--force", action="store_true")
    c.set_defaults(fn=cmd_create)
    sub.add_parser("list").set_defaults(fn=cmd_list)
    s = sub.add_parser("scopes")
    s.add_argument("ref")
    s.add_argument("--preset", choices=sorted(PRESETS))
    s.add_argument("--scopes")
    s.set_defaults(fn=cmd_scopes)
    r = sub.add_parser("revoke")
    r.add_argument("ref")
    r.set_defaults(fn=cmd_revoke)
    sub.add_parser("status").set_defaults(fn=cmd_status)
    u = sub.add_parser("audit")
    u.add_argument("--limit", type=int, default=20)
    u.set_defaults(fn=cmd_audit)
    return ap


def main(argv: Optional[List[str]] = None) -> int:
    a = parser().parse_args(argv)
    try:
        a.fn(a)
    except Fail as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
