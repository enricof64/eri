# SPDX-License-Identifier: AGPL-3.0-only
"""POST /v1/mcp-tokens/verify is public: a flood of unknown hashes must not become a flood of database work."""
import hashlib

import pytest

from conftest import FAKE_DB
from mem0api import tokens


@pytest.fixture(autouse=True)
def _fresh():
    tokens._verify_neg.clear()
    tokens._verify_fail._d.clear()
    yield
    tokens._verify_neg.clear()
    tokens._verify_fail._d.clear()


def _h(i):
    return hashlib.sha256(f"sbmcp_x{i}".encode()).hexdigest()


def _verify(client, h):
    return client.post("/v1/mcp-tokens/verify", json={"token_hash": h})


def test_malformed_hash_is_invalid_without_a_query(client):
    FAKE_DB.executed.clear()
    for bad in ("", "h1", "g" * 64, "a" * 63, "a" * 5000):
        r = _verify(client, bad)
        assert r.status_code == 200 and r.json()["valid"] is False
    assert not FAKE_DB.executed


def test_denial_is_answered_from_memory(client):
    h = _h(1)
    FAKE_DB.executed.clear()
    assert _verify(client, h).json()["valid"] is False
    n = len(FAKE_DB.executed)
    assert n > 0
    for _ in range(5):
        assert _verify(client, h).json()["valid"] is False
    assert len(FAKE_DB.executed) == n


def test_peer_that_keeps_guessing_gets_429_and_the_database_is_left_alone(client):
    limit = tokens._verify_fail.limit
    for i in range(limit):
        assert _verify(client, _h(i)).status_code == 200
    FAKE_DB.executed.clear()
    r = _verify(client, _h(10_000))
    assert r.status_code == 429 and r.headers.get("Retry-After")
    assert not FAKE_DB.executed
    # malformed input is still answered cheaply, not with a 429-driven side effect on the counter
    assert _verify(client, "zz").status_code == 200
