# SPDX-License-Identifier: MPL-2.0
"""mem0's search cap is `top_k`. `limit=` used to land in its **kwargs and was ignored: every search fetched exactly
20 candidates whatever the caller asked for. Synthetic data only."""
from __future__ import annotations

from conftest import CALLERS, srv  # noqa: F401


def _asked(client, **body):
    srv.memory.search_args.clear()
    r = client.post("/v1/memories/search/", headers=CALLERS["oidc-alice"], json={"query": "x", "user_id": "alice", **body})
    assert r.status_code == 200, r.text
    return srv.memory.search_args[-1]


def test_search_asks_the_store_for_more_than_twenty_when_the_caller_wants_more(client):
    got = _asked(client, limit=30)
    assert got["top_k"] == 60 and "limit" not in got


def test_filtered_search_over_fetches_five_times_the_limit_up_to_the_cap(client):
    assert _asked(client, limit=20, tags=["a"])["top_k"] == 100
    assert _asked(client, limit=100, tags=["a"])["top_k"] == 300       # capped: not the 500 of limit*5


def test_a_small_limit_still_fetches_enough_candidates_for_the_recency_re_sort(client):
    assert _asked(client, limit=3)["top_k"] == 15


def test_results_never_exceed_the_limit(client):
    for i in range(12):
        srv.memory.store[f"m{i}"] = {"id": f"m{i}", "memory": f"fact {i}", "user_id": "alice", "metadata": {}}
    r = client.post("/v1/memories/search/", headers=CALLERS["oidc-alice"], json={"query": "x", "user_id": "alice", "limit": 4})
    assert r.status_code == 200 and len(r.json()["results"]) <= 4


def test_no_call_site_still_passes_limit_to_memory_search():
    """A `memory.search(..., limit=N)` would be swallowed again: grep the sources, as the fake cannot see a typo."""
    import re
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    bad = []
    for p in root.rglob("*.py"):
        if "tests" in p.parts:
            continue
        for m in re.finditer(r"memory\.search\([^\n]*\blimit\s*=", p.read_text()):
            bad.append(f"{p.relative_to(root)}: {m.group(0)[:80]}")
    assert not bad, bad
