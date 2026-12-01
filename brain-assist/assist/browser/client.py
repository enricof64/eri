# SPDX-License-Identifier: AGPL-3.0-only
"""Client of the browser service (`browser-agent`, SPEC §157.1).

`BROWSER_URL` (empty = no browser tools are offered) and `BROWSER_TOKEN` /
`BROWSER_TOKEN_FILE` (the service's `BROWSER_AGENT_TOKEN`). Every call names
the owner (the caller's user id): the service isolates sessions by it.
Errors become `BrowserError(status, code, message)`; the message is short
and safe to show the model (no page content, no secrets).
"""
from __future__ import annotations

import base64
import json
import os
from typing import Any, Dict, Optional, Tuple

import httpx

from .. import http


class BrowserError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def base_url() -> str:
    return (os.getenv("BROWSER_URL") or "").strip().rstrip("/")


def token() -> str:
    path = os.getenv("BROWSER_TOKEN_FILE", "")
    if path and os.path.isfile(path):
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    return (os.getenv("BROWSER_TOKEN") or "").strip()


def enabled() -> bool:
    return bool(base_url() and token())


def _timeout(default: float) -> float:
    try:
        return float(os.getenv("BROWSER_CALL_TIMEOUT_S", default))
    except ValueError:
        return default


async def _request(method: str, path: str, *, json: Optional[Dict[str, Any]] = None,
                   params: Optional[Dict[str, Any]] = None, timeout: float = 45.0) -> httpx.Response:
    if not enabled():
        raise BrowserError(503, "not_configured", "the browser is not configured on this server")
    try:
        r = await http.client().request(method, base_url() + path, json=json, params=params,
                                        headers={"Authorization": f"Bearer {token()}"},
                                        timeout=httpx.Timeout(_timeout(timeout), connect=5.0))
    except httpx.TimeoutException:
        raise BrowserError(504, "timeout", "the browser did not answer in time")
    except httpx.HTTPError:
        raise BrowserError(502, "unreachable", "the browser service is not reachable")
    if r.status_code >= 400:
        code, msg = "error", f"browser error {r.status_code}"
        try:
            e = r.json().get("error") or {}
            code, msg = str(e.get("code") or code), str(e.get("message") or msg)
        except ValueError:
            pass
        raise BrowserError(r.status_code, code, msg[:300])
    return r


async def call(method: str, path: str, owner: str, body: Optional[Dict[str, Any]] = None,
               timeout: float = 45.0) -> Dict[str, Any]:
    if method == "GET" or method == "DELETE":
        r = await _request(method, path, params={"owner": owner}, timeout=timeout)
    else:
        r = await _request(method, path, json={"owner": owner, **(body or {})}, timeout=timeout)
    return r.json()


async def image(sid: str, owner: str, ref: Optional[int] = None, quality: int = 70,
                cross: Optional[Any] = None, audience: str = "model") -> bytes:
    return (await image_view(sid, owner, ref=ref, quality=quality, cross=cross, audience=audience))[0]


async def image_view(sid: str, owner: str, ref: Optional[int] = None, quality: int = 70,
                     cross: Optional[Any] = None, audience: str = "model") -> Tuple[bytes, Dict[str, Any]]:
    """The screenshot and what the page was at that moment (`vw`, `vh`, `dpr`, `sx`, `sy`:
    viewport in CSS px and scroll), which is what a point on the picture is relative to (SPEC §223)."""
    body: Dict[str, Any] = {"owner": owner, "quality": quality, "audience": audience}
    if ref:
        body["ref"] = int(ref)
    if cross:
        body["cross"] = [float(cross[0]), float(cross[1])]
    r = await _request("POST", f"/sessions/{sid}/screenshot", json=body, timeout=30)
    try:
        view = json.loads(r.headers.get("x-view") or "{}")
    except ValueError:
        view = {}
    return r.content, view if isinstance(view, dict) else {}


async def download(sid: str, owner: str, body: Dict[str, Any]) -> Tuple[bytes, str, str]:
    r = await _request("POST", f"/sessions/{sid}/download", json={"owner": owner, **body}, timeout=90)
    try:
        name = base64.urlsafe_b64decode(r.headers.get("x-filename", "")).decode("utf-8", "replace")
    except (ValueError, UnicodeDecodeError):
        name = "download"
    return r.content, name or "download", (r.headers.get("content-type") or "").split(";")[0]
