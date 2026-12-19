# SPDX-License-Identifier: MPL-2.0
"""Map tiles proxy (SPEC §102): forward XYZ vector-tile requests from sandboxed
artifact pages to the upstream tiler. The page can only reach this server, not
external tile services. No authentication: the tiles are public OpenStreetMap
data. The upstream URL is fixed at deploy time via MAP_TILES_URL.

No authentication on purpose: a map artifact is shown in a sandboxed frame
with an opaque origin, which can send neither the session cookie nor the
token; the tiles are public OpenStreetMap data and only z/x/y of the
operator's own upstream can be asked for.
"""
from __future__ import annotations

import os

import httpx

from fastapi import APIRouter
from fastapi.responses import Response

from . import http
from .errors import ApiError

router = APIRouter()


@router.get("/v1/map/tiles/{z}/{x}/{y}.mvt")
async def tiles(z: int, x: int, y: int) -> Response:
    """Forward a map tile request to the upstream tiler, with coordinate validation and a size cap.
    No server-side cache: the client caches (Cache-Control)."""
    # Validate z, x, y: z 0-15, x and y 0 to 2^z - 1
    if not (0 <= z <= 15):
        raise ApiError(404, "tiles.out_of_range", "zoom out of range")
    max_xy = 2 ** z
    if not (0 <= x < max_xy and 0 <= y < max_xy):
        raise ApiError(404, "tiles.out_of_range", "tile coordinates out of range")

    upstream = (os.getenv("MAP_TILES_URL") or "").strip()
    if not upstream:
        raise ApiError(404, "tiles.no_tiles", "map tiles not configured")

    # Substitute {z}, {x}, {y} in the template
    url = upstream.replace("{z}", str(z)).replace("{x}", str(x)).replace("{y}", str(y))

    try:
        r = await http.client().get(url, timeout=6)
    except httpx.HTTPError as e:
        raise ApiError(502, "tiles.upstream_error", f"upstream unreachable ({type(e).__name__})")

    # 204 (no content) and 404 (out of coverage) are normal for sea tiles
    if r.status_code in (204, 404):
        return Response(status_code=204)

    if r.status_code != 200:
        raise ApiError(502, "tiles.upstream_error", f"upstream returned {r.status_code}")

    # Size limit: 2 MB
    if len(r.content) > 2 * 1024 * 1024:
        raise ApiError(502, "tiles.tile_too_large", "tile exceeds size limit")

    # Pass through the tile with caching headers and CORS
    headers = {
        "Cache-Control": "public, max-age=86400",
        "Access-Control-Allow-Origin": "*",
        "X-Content-Type-Options": "nosniff",
    }
    # httpx has already decoded any Content-Encoding: the body goes out as is
    return Response(
        content=r.content,
        media_type="application/x-protobuf",
        headers=headers
    )
