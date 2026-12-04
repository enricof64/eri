# SPDX-License-Identifier: AGPL-3.0-only
"""The HTTP surface of brain-assist: a route may be added freely, but never disappear or be renamed by accident.

The Android, iOS and desktop clients and the web UI are written by hand against these paths; a rename breaks them
silently, with no compile error. `tests/api_routes.snapshot.txt` holds the sorted `METHOD path` lines. This test
fails when a line DISAPPEARS (a removal or a rename: update the clients, then the snapshot). A new route does not
fail the test (a reminder in the failure of the other direction would make every feature PR red).

Regenerate after an intended change:   UPDATE_ROUTE_SNAPSHOT=1 python -m pytest tests/test_api_routes_snapshot.py
"""
import os
from pathlib import Path

SNAPSHOT = Path(__file__).with_name("api_routes.snapshot.txt")


def _routes():
    from assist.main import app
    out = set()
    # The OpenAPI document is the one view that expands every included router (the route list of a recent FastAPI
    # holds them lazily). Routes hidden from the schema (include_in_schema=False) are not part of the contract.
    for path, item in app.openapi().get("paths", {}).items():
        for method in item:
            if method.lower() in {"get", "post", "put", "patch", "delete"}:
                out.add(f"{method.upper()} {path}")
    for r in app.routes:
        if type(r).__name__ == "APIWebSocketRoute":
            out.add(f"WS {r.path}")
    return out


def test_no_route_disappeared():
    now = _routes()
    assert len(now) > 500, "the app lists no routes: the scan is broken"
    if os.environ.get("UPDATE_ROUTE_SNAPSHOT") == "1":
        SNAPSHOT.write_text("\n".join(sorted(now)) + "\n", encoding="utf-8")
        return
    want = {ln for ln in SNAPSHOT.read_text(encoding="utf-8").splitlines() if ln.strip()}
    gone = sorted(want - now)
    assert not gone, (
        "routes removed or renamed (the mobile/desktop/web clients call them): "
        f"{gone[:20]}{' ...' if len(gone) > 20 else ''}. If intended, fix the clients and regenerate with "
        "UPDATE_ROUTE_SNAPSHOT=1.")
