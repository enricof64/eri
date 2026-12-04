#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""check_exposure.py — what does THIS .env publish beyond the machine? (SPEC §788)

    python3 install/check_exposure.py [--env .env] [--strict]

Reads `.env` (and the environment for values it lacks), applies the compose defaults, and
prints one line per finding: port published beyond loopback, REST auth not enforced, the
LAN identity on, CORS `*`, the ERI Code host broker enabled. Standard library only; it
never talks to Docker or the network, so it runs before the stack starts and in CI.

Exit status: 0 = nothing to say, 1 = findings (only with --strict; otherwise always 0 so
that install.sh can print them without failing the install).

The compose file stays the authority: tests/test_compose_exposure.py guards its defaults.
This script guards the VALUES an operator put in `.env`.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Dict, List, Tuple

# variable -> (compose default, what it is, severity when published beyond loopback)
PORTS: Dict[str, Tuple[str, str, str]] = {
    "SB_DASHBOARD_PORT": ("127.0.0.1:8769", "dashboard LAN port (acts as the primary person, NO login)", "critical"),
    "SB_BRAIN_ASSIST_PORT": ("127.0.0.1:8790", "brain-assist (chat, apps; every route needs a token)", "warning"),
    "SB_HOOKS_PUBLISH": ("127.0.0.1:8791", "brain-assist ticket webhooks (HMAC)", "warning"),
    "SB_MEM0_MCP_PORT": ("127.0.0.1:8767", "memory MCP server (bearer token)", "warning"),
    "SB_CODING_MCP_PORT": ("127.0.0.1:8768", "coding MCP server (bearer token)", "warning"),
    "SB_CALENDAR_PORT": ("127.0.0.1:5233", "CalDAV (basic auth)", "warning"),
    "SB_MONICA_PORT": ("127.0.0.1:8092", "Monica CRM (its own login)", "warning"),
    # profile `auth`: meant to sit behind your TLS proxy; open to the network only on purpose
    "SB_AUTH_PORT": ("127.0.0.1:4180", "OIDC login proxy (plain HTTP: needs TLS in front)", "warning"),
    "SB_MEM0_MCP_OAUTH_PORT": ("127.0.0.1:8777", "memory MCP OAuth front (plain HTTP)", "warning"),
    "SB_CODING_MCP_OAUTH_PORT": ("127.0.0.1:8778", "coding MCP OAuth front (plain HTTP)", "warning"),
}


def read_env(path: Path) -> Dict[str, str]:
    out: Dict[str, str] = {}
    if not path.is_file():
        return out
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
            v = v[1:-1]
        out[k.strip()] = v
    return out


def is_loopback_publish(spec: str) -> bool:
    s = (spec or "").strip()
    if s.startswith("["):
        host = s[1:].split("]", 1)[0]
    else:
        host = s.rsplit(":", 1)[0] if ":" in s else ""
    return host == "localhost" or host == "::1" or host.startswith("127.")


def check(env: Dict[str, str]) -> List[Tuple[str, str]]:
    """[(severity, message)], most serious first."""
    get = lambda k, d="": (env.get(k) if env.get(k) is not None else os.environ.get(k, d)) or d  # noqa: E731
    found: List[Tuple[str, str]] = []
    for var, (default, what, sev) in PORTS.items():
        spec = get(var, default)
        if not is_loopback_publish(spec):
            found.append((sev, f"{var}={spec}: {what} is reachable from the network. "
                               "Put TLS and authentication in front of it, or set it back to "
                               f"{default} (docs/operate/hardening.md)."))
    mode = (get("REST_AUTH_MODE", "enforce") or "enforce").lower()
    if mode != "enforce":
        found.append(("warning", f"REST_AUTH_MODE={mode}: requests without a token are not refused. "
                                 "Run ./install.sh --harden before exposing anything."))
    dash_open = not is_loopback_publish(get("SB_DASHBOARD_PORT", PORTS["SB_DASHBOARD_PORT"][0]))
    if dash_open and get("ASSIST_LAN_IDENTITY", "0").lower() in ("1", "true", "yes", "on"):
        found.append(("critical", "ASSIST_LAN_IDENTITY is on while the dashboard port is open to the network: "
                                  "anyone who reaches it chats as the owner."))
    cors = [o.strip() for o in get("CORS_ORIGINS", "").split(",")]
    if "*" in cors:
        found.append(("warning", "CORS_ORIGINS contains `*`: any web page may call the API from a browser."))
    if "code-host" in [p.strip() for p in get("COMPOSE_PROFILES", "").split(",")]:
        found.append(("warning", "profile `code-host` is enabled: code-hostd is a PRIVILEGED root broker "
                                 "for the host (docs/operate/hardening.md, never expose ERI Code)."))
    if "auth" in [p.strip() for p in get("COMPOSE_PROFILES", "").split(",")]:
        dom = get("OIDC_EMAIL_DOMAINS", "")
        if dom.strip() in ("", "*"):
            found.append(("critical" if dom.strip() == "*" else "warning",
                          "profile `auth`: OIDC_EMAIL_DOMAINS is " + ("`*` (any address the provider vouches for)"
                          if dom.strip() == "*" else "unset, so nobody can sign in") + ". Set it to your domain."))
        if get("OIDC_REQUIRE_VERIFIED_EMAIL", "strict").lower() in ("0", "false", "no", "off"):
            found.append(("warning", "OIDC_REQUIRE_VERIFIED_EMAIL=0: a token with an unverified e-mail is accepted by the MCP fronts."))
    if get("ERI_API_DOCS", "0").lower() in ("1", "true", "yes", "on"):
        found.append(("warning", "ERI_API_DOCS=1: /docs and /openapi.json are served without a login."))
    order = {"critical": 0, "warning": 1}
    return sorted(found, key=lambda f: order.get(f[0], 9))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--env", default=str(Path(__file__).resolve().parent.parent / ".env"))
    ap.add_argument("--strict", action="store_true", help="exit 1 when there are findings")
    a = ap.parse_args(argv)
    findings = check(read_env(Path(a.env)))
    for sev, msg in findings:
        print(f"{sev.upper():8} {msg}")
    if not findings:
        print("ok       nothing is published beyond loopback; REST auth is enforced.")
    return 1 if (findings and a.strict) else 0


if __name__ == "__main__":
    sys.exit(main())
