# SPDX-License-Identifier: AGPL-3.0-only
"""GET /v1/knowledge/tree — the wiki's real parent chain, one fixed SQL, paged."""
from __future__ import annotations

import pytest

from conftest import CALLERS, srv

SEEN: list = []


class _Resp:
    def __init__(self, body):
        self._b, self.status_code, self.headers = body, 200, {}

    def json(self):
        return self._b

    def raise_for_status(self):
        pass


def _rows(n, start=0):
    return [{"id": f"d{start + i:05d}", "content": f"T{start + i}", "hpath": f"/T{start + i}",
             "path": f"/d{start + i:05d}.sy", "box": "nb1", "updated": "20261101120000"}
            for i in range(n)]


class _Fake:
    total = 0
    code = 0

    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *e):
        return False

    async def post(self, url, json=None, **k):
        SEEN.append((url, json))
        if self.code:
            return _Resp({"code": self.code, "msg": "boom"})
        import re
        off = int(re.search(r"OFFSET (\d+)", json["stmt"]).group(1))
        lim = int(re.search(r"LIMIT (\d+)", json["stmt"]).group(1))
        return _Resp({"code": 0, "data": _rows(max(0, min(lim, self.total - off)), off)})


@pytest.fixture
def fake(monkeypatch):
    SEEN.clear()
    _Fake.total, _Fake.code = 0, 0
    monkeypatch.setattr(srv.httpx, "AsyncClient", _Fake)
    return _Fake


def test_shape_and_fixed_statement(client, fake):
    fake.total = 3
    r = client.get("/v1/knowledge/tree?x=1';drop", headers=CALLERS["alice-token"])
    assert r.status_code == 200, r.text[:200]
    j = r.json()
    assert [d["id"] for d in j["docs"]] == ["d00000", "d00001", "d00002"]
    assert set(j["docs"][0]) == {"id", "title", "hpath", "path", "box", "updated"}
    assert j["truncated"] is False
    stmts = [s[1]["stmt"] for s in SEEN]
    assert len(stmts) == 1 and "drop" not in stmts[0] and "type='d'" in stmts[0]


def test_pages_past_the_first_thousand(client, fake):
    fake.total = 2500
    r = client.get("/v1/knowledge/tree", headers=CALLERS["alice-token"])
    assert r.status_code == 200
    assert len(r.json()["docs"]) == 2500 and len(SEEN) == 3
    assert "OFFSET 2000" in SEEN[-1][1]["stmt"]


def test_siyuan_error_is_a_502_not_an_empty_wiki(client, fake):
    fake.code = -1
    r = client.get("/v1/knowledge/tree", headers=CALLERS["alice-token"])
    assert r.status_code == 502


@pytest.mark.parametrize("caller", ["oidc-bob", "bob-token"])
def test_members_do_not_see_the_owners_wiki(client, fake, caller):
    fake.total = 3
    r = client.get("/v1/knowledge/tree", headers=CALLERS[caller])
    assert r.status_code == 403 and not SEEN
