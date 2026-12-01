# SPDX-License-Identifier: AGPL-3.0-only
"""«Prova» of a connected module (SPEC §31.3): POST /v1/users/<u>/services/<s>/test.

One authenticated request declared by the connector (`probe`, brain_core) with
the SAVED configuration; the answer is only ok + HTTP status, never the body.
Self or admin only, like the rest of /v1/users/<u>/services.
"""
from __future__ import annotations

import httpx
import pytest

from conftest import CALLERS, srv


class _Resp:
    def __init__(self, status, body):
        self.status_code = status
        self._body = body
        self.text = str(body)

    def json(self):
        if isinstance(self._body, (dict, list)):
            return self._body
        raise ValueError("not json")


@pytest.fixture
def probe(monkeypatch):
    sent = []
    answer = {"status": 200, "body": {"message": "API running."}, "raise": None}

    class FakeClient:
        def __init__(self, **kw):
            sent.append(("client", kw))

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def request(self, method, url, headers=None, params=None, json=None):
            sent.append((method, url, headers, params, json))
            if answer["raise"]:
                raise answer["raise"]
            return _Resp(answer["status"], answer["body"])

    monkeypatch.setattr(srv.httpx, "AsyncClient", FakeClient)
    srv._REG_CACHE["services"] = {
        ("bob", "home_assistant"): {"url": "http://ha:8123", "token": "chi-secret"},
        ("alice", "home_assistant"): {"url": "http://ha:8123", "token": "enr-secret"},
        ("bob", "radarr"): {"api_key": "no-url"},
    }
    return {"sent": sent, "answer": answer}


def _test(client, caller, user, svc):
    return client.post(f"/v1/users/{user}/services/{svc}/test", headers=CALLERS[caller])


def test_member_tests_her_own_connector(client, probe):
    r = _test(client, "oidc-bob", "bob", "home_assistant")
    assert r.status_code == 200, r.text
    assert r.json() == {"ok": True, "status": 200, "reason": "ok"}
    method, url, headers, _params, _json = probe["sent"][-1]
    assert (method, url, headers) == ("GET", "http://ha:8123/api/", {"Authorization": "Bearer chi-secret"})
    assert probe["sent"][0][1]["follow_redirects"] is False
    assert "chi-secret" not in r.text


def test_member_cannot_test_someone_else(client, probe):
    assert _test(client, "oidc-bob", "alice", "home_assistant").status_code == 403
    assert not [s for s in probe["sent"] if s[0] != "client"]


def test_admin_may_test_a_member_connector(client, probe):
    assert _test(client, "oidc-alice", "bob", "home_assistant").json()["ok"] is True


def test_rejected_token_and_unreachable(client, probe):
    probe["answer"].update(status=401, body={"message": "401: Unauthorized"})
    assert _test(client, "oidc-bob", "bob", "home_assistant").json() == \
        {"ok": False, "status": 401, "reason": "rejected"}
    probe["answer"]["raise"] = httpx.ConnectError("boom")
    d = _test(client, "oidc-bob", "bob", "home_assistant").json()
    assert d["ok"] is False and d["reason"] == "unreachable" and d["status"] is None


def test_incomplete_and_not_testable(client, probe):
    # no URL saved: the server's default instance is only known by the service using it
    assert _test(client, "oidc-bob", "bob", "radarr").json()["reason"] == "incomplete"
    assert _test(client, "oidc-bob", "bob", "aurral").status_code == 422
    assert _test(client, "oidc-bob", "bob", "paperless").status_code == 404   # shared connector
