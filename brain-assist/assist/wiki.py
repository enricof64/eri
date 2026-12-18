# SPDX-License-Identifier: MPL-2.0
"""`/v1/wiki/*` for the apps and the web client (SPEC §806): a thin proxy to eri-brain-api.

The wiki's rules, its vault and its index live in eri-brain-api (`wikilib`); this module only
authenticates the caller (`require_principal`, one `sbmcp_` token like every other route here)
and forwards the call to `/v1/internal/wiki/*` **as that person** (service credential +
`as_user`). Nothing here decides who may read a page: eri-brain-api answers 404 for anything the
person may not see, and that answer is passed through unchanged, with its `ETag` and its
`{error:{code,message}}` body (the 412 body carries the current page).

Off until `WIKI_ENABLED=1` (the same switch as eri-brain-api); then the routes answer 404
`wiki.disabled`.
"""
from __future__ import annotations

import os
from typing import Any, Dict

import httpx
from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse

from . import brain, http
from .auth import Principal, require_principal
from .errors import ApiError
from . import instance as _inst

router = APIRouter(prefix="/v1/wiki")
TIMEOUT_S = 60.0
MAX_BODY = 4 * 1024 * 1024
MAX_IMPORT = 33 * 1024 * 1024           # imports (zip, PDF) are large bodies (SPEC §806.10)
MAX_UPLOAD = 11 * 1024 * 1024           # one picture for a page (`POST …/assets`, at most 10 MiB; SPEC §806.15)
_PASS_IN = ("if-match", "if-none-match", "content-type")
_PASS_OUT = ("etag", "content-type", "content-disposition")


def enabled() -> bool:
    return str(_inst.getenv("WIKI_ENABLED", "")).strip().lower() in ("1", "true", "yes", "on")


@router.api_route("/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
async def forward(rest: str, request: Request, p: Principal = Depends(require_principal)) -> Response:
    if not enabled():
        return JSONResponse({"error": {"code": "wiki.disabled", "message": "the wiki is not enabled on this server"}},
                            status_code=404)
    body = await request.body()
    last = rest.rsplit('/', 1)[-1]
    cap = MAX_IMPORT if last.startswith('import') else MAX_UPLOAD if (request.method == 'POST' and last == 'assets') else MAX_BODY
    if len(body) > cap:
        raise ApiError(413, "wiki.too_large", "request too large")
    params: Dict[str, Any] = {k: v for k, v in request.query_params.multi_items() if k not in ("as_user", "via")}
    params["as_user"] = p.user_id                      # the caller, never a parameter of the client
    params["via"] = "eri"
    headers = {**brain._h(), **{k: v for k, v in request.headers.items() if k.lower() in _PASS_IN},
               "X-Wiki-Source": "app"}               # a person's own edit: the internal mount otherwise treats a write as the assistant's
    try:
        r = await http.client().request(request.method, brain._m(f"/v1/internal/wiki/{rest}"), params=params,
                                        content=body or None, headers=headers, timeout=TIMEOUT_S)
    except httpx.TimeoutException:
        raise ApiError(504, "wiki.timeout", "the wiki did not answer in time")
    except httpx.HTTPError as e:
        raise ApiError(502, "wiki.provider_error", f"the wiki is unreachable ({type(e).__name__})")
    if r.status_code in (401, 403) and not _is_wiki_error(r):
        raise ApiError(502, "wiki.provider_error", "the wiki store refused the service credential")
    out = Response(content=r.content, status_code=r.status_code)
    for k, v in r.headers.items():
        if k.lower() in _PASS_OUT:
            out.headers[k] = v
    return out


def _is_wiki_error(r: httpx.Response) -> bool:
    try:
        d = r.json()
        return isinstance(d, dict) and isinstance(d.get("error"), dict) and str(d["error"].get("code", "")).startswith("wiki.")
    except ValueError:
        return False
