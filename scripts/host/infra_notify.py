#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Post a signed event to brain-assist's infra webhook (`/v1/internal/push/infra`).

Shared by the host jobs (gitops compose deploy, alert bridge). Same wire format as the shell
jobs: JSON body, header `X-Hub-Signature-256: sha256=<hmac of the body with HERMES_INFRA_SECRET>`.
The old Hermes endpoint is gone: a job still posting there fails silently for weeks.

Settings (environment, or the SB_HOST_ENV file read by the caller): ERI_INFRA_URL (the full
URL of the endpoint), HERMES_INFRA_SECRET (the shared secret; it lives in the token file, never
in the repository).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
import urllib.request
from typing import Optional


def sign(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def build_body(name: str, status: str, text: str, source: str = "cron") -> bytes:
    return json.dumps({"name": name, "status": status, "source": source,
                       "priority_hint": "high" if status == "failed" else "normal",
                       "output": text[-3000:], "error": "" if status == "ok" else text[-500:],
                       "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}).encode()


def post(name: str, status: str, text: str, url: Optional[str] = None, secret: Optional[str] = None,
         timeout: float = 8.0, opener=urllib.request.urlopen) -> bool:
    """True when brain-assist accepted the event. Never raises: an alert path must not take its job down."""
    url = url or os.environ.get("ERI_INFRA_URL", "")
    secret = secret or os.environ.get("HERMES_INFRA_SECRET", "")
    if not url or not secret:
        return False
    body = build_body(name, status, text)
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers={"Content-Type": "application/json",
                                          "X-Hub-Signature-256": sign(secret, body)})
    try:
        opener(req, timeout=timeout).read()
        return True
    except Exception:  # noqa: BLE001
        return False
