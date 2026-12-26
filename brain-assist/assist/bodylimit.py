# SPDX-License-Identifier: MPL-2.0
"""Size limits on the audio upload routes, applied BEFORE the body is parsed.

A multipart part is spooled to a temporary file by the framework as soon as the route's form is read, so a limit
checked after `UploadFile.read(MAX + 1)` still lets a multi-gigabyte upload fill the disk first. This middleware
refuses by the declared `Content-Length`, and, when the client does not declare one (chunked), counts the bytes as
they arrive and stops at the limit. Only the listed POST routes are looked at; everything else passes untouched.
The routes keep their own checks (exact limit, error text): these are the outer wall, with 1 MiB of slack for the
multipart framing.
"""
from __future__ import annotations

import json
import os
from typing import Callable, Dict, Optional

from .errors import body as _err_body

SLACK = 1024 * 1024
MB = 1024 * 1024


def _calls_max() -> int:
    try:
        return int(float(os.getenv("CALLS_MAX_BYTES") or 150 * MB))
    except ValueError:
        return 150 * MB


def _messaging_max() -> int:
    try:
        return int(float(os.getenv("MESSAGING_AUDIO_MAX_BYTES") or 25 * MB))
    except ValueError:
        return 25 * MB


#: path -> limit in bytes (a callable when it follows an environment variable)
LIMITS: Dict[str, "int | Callable[[], int]"] = {
    "/v1/app/journal/audio": 25 * MB,
    "/v1/app/transcribe": 10 * MB,
    "/v1/notes/transcribe": 25 * MB,
    "/v1/messaging/transcribe": _messaging_max,
    "/v1/calls": _calls_max,
    "/v1/calls/notes": _calls_max,
}


def limit_for(method: str, path: str) -> Optional[int]:
    if method != "POST":
        return None
    v = LIMITS.get(path.rstrip("/") or "/")
    if v is None:
        return None
    return (v() if callable(v) else v) + SLACK


class _TooLarge(Exception):
    pass


class AudioBodyLimit:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        limit = limit_for(scope.get("method", ""), scope.get("path", "")) if scope["type"] == "http" else None
        if limit is None:
            return await self.app(scope, receive, send)
        declared = dict(scope.get("headers") or []).get(b"content-length", b"")
        if declared.isdigit() and int(declared) > limit:
            return await self._refuse(send)
        seen = 0
        started = False

        async def counted():
            nonlocal seen
            msg = await receive()
            if msg["type"] == "http.request":
                seen += len(msg.get("body") or b"")
                if seen > limit:
                    raise _TooLarge()
            return msg

        async def tracked(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, counted, tracked)
        except _TooLarge:
            if not started:
                await self._refuse(send)

    @staticmethod
    async def _refuse(send) -> None:
        payload = json.dumps(_err_body("audio.too_large", "the upload is too large")).encode()
        await send({"type": "http.response.start", "status": 413,
                    "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(payload)).encode()),
                                (b"connection", b"close")]})
        await send({"type": "http.response.body", "body": payload})
