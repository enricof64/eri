#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Create the ERI Finance price providers (bf-isin, bf-isin-frac) in a Wealthfolio 3.x instance.

Dry run by default: it logs in, lists the providers the instance already has and says what it WOULD create. Nothing is
written without --apply. A provider that already exists is left alone (never overwritten).

    WEALTHFOLIO_PASSWORD_FILE=/path/to/file python3 install_providers.py --url http://wealthfolio:8088
    ... --apply

The password comes from WEALTHFOLIO_PASSWORD or WEALTHFOLIO_PASSWORD_FILE, never from the command line.
Standard library only. See README.md for what the providers do and the terms-of-use caveat.
"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
CODES = ("bf-isin", "bf-isin-frac")


def load_definitions(directory: Path = HERE) -> list:
    return [json.loads((directory / f"{c}.json").read_text(encoding="utf-8")) for c in CODES]


def password() -> str:
    path = os.environ.get("WEALTHFOLIO_PASSWORD_FILE", "").strip()
    if path:
        return Path(path).expanduser().read_text(encoding="utf-8").strip()
    return os.environ.get("WEALTHFOLIO_PASSWORD", "").strip()


def call(base: str, method: str, path: str, body=None, cookie: str = ""):
    """(status, parsed json or None, Set-Cookie header). Never raises on an HTTP error status."""
    headers = {"Content-Type": "application/json"}
    if cookie:
        headers["Cookie"] = cookie
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(base.rstrip("/") + "/api/v1" + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            raw, status, setc = r.read(), r.status, r.headers.get("Set-Cookie", "")
    except urllib.error.HTTPError as e:
        raw, status, setc = e.read(), e.code, ""
    try:
        return status, (json.loads(raw) if raw else None), setc
    except ValueError:
        return status, None, setc


def run(base: str, pw: str, apply: bool, directory: Path = HERE, out=print) -> int:
    status, _, setc = call(base, "POST", "/auth/login", {"password": pw})
    if status >= 400 or "wf_session=" not in setc:
        out(f"login refused (HTTP {status})")
        return 1
    cookie = setc.split(";")[0]
    status, have, _ = call(base, "GET", "/custom-providers", cookie=cookie)
    if status >= 400 or not isinstance(have, list):
        out(f"cannot list custom providers (HTTP {status}): is this Wealthfolio 3.x?")
        return 1
    existing = {str(p.get("code") or p.get("id")) for p in have}      # 3.13.1 lists a custom provider by `id` (the code POSTed)
    failed = 0
    for d in load_definitions(directory):
        code = d["code"]
        if code in existing:
            out(f"{code}: already there, left alone")
        elif not apply:
            out(f"{code}: would create (dry run, add --apply)")
        else:
            status, _, _ = call(base, "POST", "/custom-providers", d, cookie)
            out(f"{code}: " + ("created" if status < 300 else f"FAILED (HTTP {status})"))
            failed += status >= 300
    return 1 if failed else 0


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--url", required=True, help="Wealthfolio base URL, e.g. http://wealthfolio:8088")
    ap.add_argument("--apply", action="store_true", help="really create the providers (default: dry run)")
    a = ap.parse_args()
    pw = password()
    if not pw:
        sys.exit("set WEALTHFOLIO_PASSWORD or WEALTHFOLIO_PASSWORD_FILE")
    sys.exit(run(a.url, pw, a.apply))


if __name__ == "__main__":
    main()
