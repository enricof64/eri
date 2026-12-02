# SPDX-License-Identifier: AGPL-3.0-only
"""V3-H1: the connector's `user_id` is a path segment of every Open Wearables call
(`/api/v1/users/{id}/...`): it is validated and quoted, never trusted."""
import pytest

from conftest import ALICE, OW_URL, bundle

EVIL = ["../../admin", "..", "a/b", "ow-alice/../../x", "a?x=1", "%2e%2e", "a b"]


@pytest.mark.parametrize("uid", EVIL)
def test_connector_user_id_cannot_leave_the_users_path(client, fake, uid):
    h = {"X-Brain-User": "alice",
         "X-Brain-Connectors": bundle({"wearables": {"url": OW_URL, "token": "tok-alice", "user_id": uid}})}
    r = client.get("/salute/stato?giorni=7", headers=h)
    assert r.status_code in (400, 401, 422), (uid, r.status_code, r.text[:200])
    assert [p for _, p, _ in fake.calls if not p.startswith("/api/v1/users/")] == []
    assert fake.calls == []


def test_a_real_platform_id_still_works(client, fake):
    r = client.get("/salute/stato?giorni=7", headers=ALICE)
    assert r.status_code == 200
    assert fake.calls and all(p.startswith("/api/v1/users/ow-alice/") for _, p, _ in fake.calls)


def _sync(fn):
    """Run an async test with asyncio.run (the CI lock has no pytest-asyncio plugin)."""
    import asyncio
    import functools

    @functools.wraps(fn)
    def run(*a, **kw):
        return asyncio.run(fn(*a, **kw))
    return run


@_sync
async def test_client_quotes_and_refuses_unsafe_ids():
    import httpx
    from health_agent.wearables import OpenWearables, WearablesError
    seen = []

    def handler(req):
        seen.append(req.url.raw_path.decode())
        return httpx.Response(200, json={"data": [], "pagination": {"has_more": False}})
    for bad in ("../../admin", "a/b"):
        with pytest.raises(WearablesError):
            OpenWearables(OW_URL, "t", bad, transport=httpx.MockTransport(handler))
    assert seen == []
    ow = OpenWearables(OW_URL, "t", "3f2c-AB_9", transport=httpx.MockTransport(handler))
    await ow.summaries("sleep", "2026-10-01", "2026-10-02")
    await ow.aclose()
    assert seen[0].startswith("/api/v1/users/3f2c-AB_9/summaries/sleep")
