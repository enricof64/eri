# SPDX-License-Identifier: MPL-2.0
"""Provider suggestions for an address (SPEC §941.2.5): a STUB in slice 1.

Discovery is a SUGGESTION that fills a form, never a connection; every host it names is checked afterwards by the
connection tester exactly like a typed one. Slice 1 implements step 1 only (ERI's own catalog, by address domain) and
leaves the network steps (the domain's autoconfig, DNS SRV, `/.well-known/jmap`, MX) as injected hooks that are OFF
unless a caller passes them: no outbound request is made from here. A discovered endpoint without verified TLS is
dropped.

The catalog is MIRRORED from `packages/brain_core/mail_providers.py` (the brain-assist image carries no brain_core
beyond a few files, SPEC §85); `tests/test_mail_client_discovery.py` fails when the two drift apart.
"""
from __future__ import annotations

import re
from typing import Any, Callable, Dict, List, Optional

# id, name, domains, auth, available, imap (host, port, security), smtp (host, port, security)
CATALOG: List[Dict[str, Any]] = [
    {"id": "gmail", "name": "Gmail / Google Workspace", "domains": ["gmail.com", "googlemail.com"], "auth": ["app_password"],
     "available": True, "imap": {"host": "imap.gmail.com", "port": 993, "security": "tls"},
     "smtp": {"host": "smtp.gmail.com", "port": 465, "security": "tls"}, "api": "gmail_api"},
    {"id": "icloud", "name": "iCloud Mail", "domains": ["icloud.com", "me.com", "mac.com"], "auth": ["app_password"],
     "available": True, "imap": {"host": "imap.mail.me.com", "port": 993, "security": "tls"},
     "smtp": {"host": "smtp.mail.me.com", "port": 587, "security": "starttls"}},
    {"id": "yahoo", "name": "Yahoo Mail", "domains": ["yahoo.com", "yahoo.it", "ymail.com"], "auth": ["app_password"],
     "available": True, "imap": {"host": "imap.mail.yahoo.com", "port": 993, "security": "tls"},
     "smtp": {"host": "smtp.mail.yahoo.com", "port": 465, "security": "tls"}},
    {"id": "fastmail", "name": "Fastmail", "domains": ["fastmail.com", "fastmail.fm"], "auth": ["app_password"],
     "available": True, "imap": {"host": "imap.fastmail.com", "port": 993, "security": "tls"},
     "smtp": {"host": "smtp.fastmail.com", "port": 465, "security": "tls"}},
    {"id": "microsoft", "name": "Outlook.com / Microsoft 365",
     "domains": ["outlook.com", "hotmail.com", "live.com", "outlook.it", "hotmail.it", "msn.com"], "auth": ["oauth2"],
     "available": False, "imap": {"host": "outlook.office365.com", "port": 993, "security": "tls"},
     "smtp": {"host": "smtp.office365.com", "port": 587, "security": "starttls"}},
]
_ADDR = re.compile(r"^[^@\s]{1,64}@([A-Za-z0-9.-]{1,253}\.[A-Za-z]{2,24})$")


def providers() -> List[Dict[str, Any]]:
    """`GET /v1/mail/providers`: what a person may pick, with «coming» for what is not built (Microsoft: OAuth only)."""
    return [{"id": p["id"], "name": p["name"], "auth": p["auth"], "available": p["available"],
             "api": p.get("api"), "imap": p["imap"], "smtp": p["smtp"]} for p in CATALOG]


def discover(address: str, *, autoconfig: Optional[Callable[[str], Optional[Dict[str, Any]]]] = None) -> Dict[str, Any]:
    """`POST /v1/mail/discover`. Returns `{provider, imap, smtp, auth, available, confidence, source, steps}`.
    `autoconfig` is the (off by default) hook of step 2; it must itself be HTTPS-only, size/time-capped and pinned."""
    m = _ADDR.match((address or "").strip())
    if not m:
        return {"provider": None, "confidence": "none", "source": "invalid_address", "steps": []}
    dom = m.group(1).lower()
    for p in CATALOG:
        if dom in p["domains"]:
            return {"provider": p["id"], "imap": p["imap"], "smtp": p["smtp"], "auth": p["auth"], "available": p["available"],
                    "api": p.get("api"), "confidence": "catalog", "source": "eri_catalog", "steps": ["catalog"],
                    "note": None if p["available"] else "coming_later"}
    if autoconfig is not None:
        found = autoconfig(dom)
        if found and found.get("imap", {}).get("security") in ("tls", "starttls"):
            return {"provider": None, "imap": found["imap"], "smtp": found.get("smtp"), "auth": ["app_password", "password"],
                    "available": True, "confidence": "autoconfig", "source": "domain_autoconfig", "steps": ["catalog", "autoconfig"]}
    return {"provider": "generic", "imap": None, "smtp": None, "auth": ["app_password", "password"], "available": True,
            "confidence": "none", "source": "manual", "steps": ["catalog"]}
