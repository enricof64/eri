# SPDX-License-Identifier: MPL-2.0
"""How the plan's VISIBLE agent reads join the app (SPEC 943.10, 943.12).

The finance agent builds its tool list from the OpenAPI document, so a read that is always listed would change the agent's tool surface
(and the host's tool cap) the day this code is merged, flags off. These routes are always registered (each answers 404 until the master
flag, its slice flag and the caller's switch are on) but are LISTED in the document only while `FINANCE_PLAN_ENABLED` and its
prerequisites are on: with the plan off the document, the tools and the agent are byte-identical to before."""
from __future__ import annotations

from typing import Any

from fastapi.routing import APIRoute

from ..plan import flags


class MasterRoute(APIRoute):
    @property
    def include_in_schema(self) -> bool:                      # read each time the document is generated
        return bool(self._listed) and flags.master()

    @include_in_schema.setter
    def include_in_schema(self, value: bool) -> None:
        self._listed = value


def install(app: Any, router: Any) -> None:
    """Register `router`'s routes on the app itself (the connector-optional marker derives from the app's own routes)."""
    for r in router.routes:
        app.router.add_api_route(r.path, r.endpoint, methods=sorted(r.methods or {"GET"}), operation_id=r.operation_id, summary=r.summary,
                          dependencies=list(r.dependencies), response_class=r.response_class, route_class_override=MasterRoute)
