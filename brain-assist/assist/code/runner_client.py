# SPDX-License-Identifier: AGPL-3.0-only
"""HTTP client of the code-runner: JSON, bytes, file and stream calls, and the runner's event stream."""
from __future__ import annotations

import json
from typing import Any, AsyncIterator, Dict, Optional

from fastapi.responses import Response
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask

from .. import http
from ..errors import ApiError
from .access import cfg


# ── runner client ───────────────────────────────────────────────────────────

class RunnerError(ApiError):
    pass


async def runner(method: str, path: str, json_body: Any = None, params: Optional[Dict[str, Any]] = None,
                 timeout: float = 60.0) -> Any:
    c = cfg()
    try:
        r = await http.client().request(method, f"{c['url']}{path}", json=json_body, params=params,
                                        headers={"Authorization": f"Bearer {c['token']}"}, timeout=timeout)
    except Exception as e:  # noqa: BLE001
        raise RunnerError(502, "code.runner_down", f"code-runner unreachable ({type(e).__name__})")
    try:
        data = r.json()
    except ValueError:
        data = {}
    if r.status_code >= 400:
        err = (data or {}).get("error") or {}
        status = r.status_code if r.status_code in (403, 404, 409, 422, 503) else 502
        raise RunnerError(status, err.get("code") or "code.runner_error",
                          err.get("message") or f"runner HTTP {r.status_code}")
    return data


async def runner_bytes(method: str, path: str, content: bytes,
                       headers: Optional[Dict[str, str]] = None, timeout: float = 120.0) -> Any:
    """Like [runner] but with a raw body (the phone's file uploads, SPEC §25.18)."""
    c = cfg()
    h = {"Authorization": f"Bearer {c['token']}"}
    h.update(headers or {})
    try:
        r = await http.client().request(method, f"{c['url']}{path}", content=content, headers=h,
                                         timeout=timeout)
    except Exception as e:  # noqa: BLE001
        raise RunnerError(502, "code.runner_down", f"code-runner unreachable ({type(e).__name__})")
    try:
        data = r.json()
    except ValueError:
        data = {}
    if r.status_code >= 400:
        err = (data or {}).get("error") or {}
        status = r.status_code if r.status_code in (403, 404, 409, 413, 422, 503) else 502
        raise RunnerError(status, err.get("code") or "code.runner_error",
                          err.get("message") or f"runner HTTP {r.status_code}")
    return data


async def runner_file(path: str) -> Response:
    """One of a session's uploaded files, back to the phone (SPEC §25.18)."""
    c = cfg()
    try:
        r = await http.client().get(f"{c['url']}{path}",
                                    headers={"Authorization": f"Bearer {c['token']}"}, timeout=60)
    except Exception as e:  # noqa: BLE001
        raise RunnerError(502, "code.runner_down", f"code-runner unreachable ({type(e).__name__})")
    if r.status_code >= 400:
        err: Dict[str, Any] = {}
        try:
            err = (r.json() or {}).get("error") or {}
        except ValueError:
            pass
        status = r.status_code if r.status_code in (404, 413, 503) else 502
        raise RunnerError(status, err.get("code") or "code.runner_error",
                          err.get("message") or f"runner HTTP {r.status_code}")
    return Response(content=r.content,
                    media_type=r.headers.get("content-type", "application/octet-stream"))


# headers of a shared file passed through to the client (SPEC §137)
STREAM_HEADERS = ("content-type", "content-length", "content-disposition", "x-content-sha256",
                  "x-content-type-options", "content-security-policy", "cache-control")


async def runner_stream(path: str, params: Optional[Dict[str, Any]] = None) -> StreamingResponse:
    """A file of the runner (one the agent shared, SPEC §137, or one of the
    file browser, §147), streamed chunk by chunk: a 300 MB APK never sits in
    memory here."""
    c = cfg()
    client = http.client()
    try:
        req = client.build_request("GET", f"{c['url']}{path}", params=params,
                                   headers={"Authorization": f"Bearer {c['token']}"})
        r = await client.send(req, stream=True)
    except Exception as e:  # noqa: BLE001
        raise RunnerError(502, "code.runner_down", f"code-runner unreachable ({type(e).__name__})")
    if r.status_code >= 400:
        err: Dict[str, Any] = {}
        try:
            await r.aread()
            err = (r.json() or {}).get("error") or {}
        except Exception:  # noqa: BLE001
            pass
        finally:
            await r.aclose()
        status = r.status_code if r.status_code in (403, 404, 413, 415, 422, 503) else 502
        raise RunnerError(status, err.get("code") or "code.runner_error",
                          err.get("message") or f"runner HTTP {r.status_code}")
    headers = {k: r.headers[k] for k in STREAM_HEADERS if k in r.headers and k != "content-type"}
    headers.setdefault("x-content-type-options", "nosniff")
    return StreamingResponse(r.aiter_bytes(), status_code=200, headers=headers,
                             media_type=r.headers.get("content-type", "application/octet-stream"),
                             background=BackgroundTask(r.aclose))


async def runner_events(sid: str, after: int, keepalive: bool = False) -> AsyncIterator[Dict[str, Any]]:
    """The runner's SSE stream of a session, from seq `after`. With `keepalive`
    the runner's idle pings come through as `{}` (a client stream forwards them,
    so a proxy never closes a quiet connection)."""
    c = cfg()
    async with http.client().stream("GET", f"{c['url']}/sessions/{sid}/events", params={"after": after},
                                    headers={"Authorization": f"Bearer {c['token']}"},
                                    timeout=None) as r:
        if r.status_code != 200:
            raise RunnerError(502, "code.runner_error", f"runner events HTTP {r.status_code}")
        async for line in r.aiter_lines():
            if keepalive and line.startswith(": ping"):
                yield {}
            elif line.startswith("data: "):
                try:
                    yield json.loads(line[6:])
                except ValueError:
                    continue
