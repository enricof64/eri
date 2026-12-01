# SPDX-License-Identifier: AGPL-3.0-only
"""`POST /v1/app/pair` (assist/pairing.py): a phone exchanges a one-time QR
code for its token through brain-assist (audit 2026-10-11, finding 21)."""
import json

import httpx
import pytest

from assist import pairing

CODE = "sbpair_" + "A" * 32


@pytest.fixture(autouse=True)
def _fresh_limits():
    pairing.reset()
    yield
    pairing.reset()


def test_code_is_forwarded_with_the_service_token(client, fake):
    seen = []

    def redeem(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(200, json={"token": "sbmcp_" + "t" * 48, "name": "app-cleo-pixel",
                                         "label": "Cleo · Pixel"})

    fake.routes["POST mem0/v1/app-pairing/redeem"] = redeem
    r = client.post("/v1/app/pair", json={"code": CODE})   # no bearer: the phone has no token yet
    assert r.status_code == 200
    assert r.json() == {"token": "sbmcp_" + "t" * 48, "name": "app-cleo-pixel", "label": "Cleo · Pixel"}
    assert r.headers["cache-control"] == "no-store"
    assert seen[0].headers["authorization"] == "Bearer svc"
    assert json.loads(seen[0].content) == {"code": CODE}


def test_used_or_expired_code_is_one_generic_error(client, fake):
    fake.routes["POST mem0/v1/app-pairing/redeem"] = lambda req: httpx.Response(404, json={"detail": "x"})
    r = client.post("/v1/app/pair", json={"code": CODE})
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "pairing.invalid"


def test_malformed_codes_never_reach_mem0(client, fake):
    for bad in ["", "sbmcp_" + "A" * 32, "sbpair_short", "sbpair_" + "A" * 20 + "/../x"]:
        r = client.post("/v1/app/pair", json={"code": bad})
        assert r.status_code == 404, bad
    assert not [p for p in fake.paths() if "app-pairing" in p]


def test_refused_service_token_is_not_blamed_on_the_phone(client, fake):
    fake.routes["POST mem0/v1/app-pairing/redeem"] = lambda req: httpx.Response(403)
    r = client.post("/v1/app/pair", json={"code": CODE})
    assert r.status_code == 502
    assert r.json()["error"]["code"] == "pairing.unavailable"


def test_attempts_are_rate_limited(client, fake):
    fake.routes["POST mem0/v1/app-pairing/redeem"] = lambda req: httpx.Response(404)
    codes = [client.post("/v1/app/pair", json={"code": CODE}).status_code for _ in range(pairing.PER_IP + 1)]
    assert codes[:pairing.PER_IP] == [404] * pairing.PER_IP
    assert codes[-1] == 429
