# SPDX-License-Identifier: AGPL-3.0-only
"""The phases of /v1/ask are plain functions: the pure ones are testable without HTTP."""
from __future__ import annotations

import asyncio

from conftest import srv  # noqa: F401  (importing conftest wires the mem0api package)
from mem0api import ask


def _layers():
    return {k: [] for k in ("memory", "journal", "coding_session", "document", "knowledge",
                            "task", "crm", "finance", "graph", "calendar")}


def test_fuse_layers_dedups_by_id_and_content_and_drops_norm():
    layers = _layers()
    layers["memory"] = [
        {"layer": "memory", "id": "a", "user_id": "u", "text": "Nato il 1 maggio", "score": 0.9, "date": "", "_norm": 1.0},
        {"layer": "memory", "id": "b", "user_id": "u", "text": "nato il 1 maggio", "score": 0.8, "date": "", "_norm": 0.5},
        {"layer": "memory", "id": "c", "user_id": "u", "text": "altro fatto", "score": 0.7, "date": "", "_norm": 0.4},
    ]
    layers["document"] = [{"layer": "document", "id": "d", "user_id": "u", "text": "un documento", "score": 0.5,
                           "date": "", "_norm": 1.0}]
    merged = ask._fuse_layers(layers)
    assert [m["id"] for m in merged if m["layer"] == "memory"] == ["a", "c"]
    assert all("_norm" not in m and "rank_score" in m for m in merged)
    assert [m["rank_score"] for m in merged] == sorted((m["rank_score"] for m in merged), reverse=True)


def test_fuse_layers_empty():
    assert ask._fuse_layers(_layers()) == []


def test_timed_records_timing_and_swallows_errors():
    timings: dict = {}

    async def boom():
        raise RuntimeError("down")

    asyncio.run(ask._timed(timings, "x", boom()))
    assert "x" in timings
