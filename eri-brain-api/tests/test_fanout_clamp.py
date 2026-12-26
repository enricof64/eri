# SPDX-License-Identifier: MPL-2.0
"""Fan-out lists (`merge_scopes`) are narrowed to what the caller may read, and a job with no request keeps its list."""
from conftest import CALLERS
from brain_api import graph as G
from brain_api import identity as I


def test_the_graph_fan_out_is_clamped_to_the_caller(client, monkeypatch):
    from brain_api import knowledge_wiki as KW
    seen = []
    monkeypatch.setattr(G, "merge_scopes", lambda u: ["alice", "bob", "family"])    # wider than the caller's grant
    monkeypatch.setattr(G._gw, "source_on", lambda: True)
    monkeypatch.setattr(KW, "ctx", lambda: (None, None))
    monkeypatch.setattr(G._gw, "docs_for_graph", lambda svc, act, scopes, **kw: seen.append(list(scopes)) or [])
    r = client.get("/v1/graph/reference?user_id=alice", headers=CALLERS["alice-token"])      # alice+family
    assert r.status_code == 200, r.text
    assert seen == [["alice", "family"]]


def test_a_job_with_no_request_keeps_its_list():
    assert I.clamp_in_request(["alice", "bob"]) == ["alice", "bob"]
