# SPDX-License-Identifier: AGPL-3.0-only
"""GET /v1/me returns the person, not the space (SPEC §53).

When in a work space, the endpoint returns the person's display name from the
registry, and includes the space context in its own field."""
import pytest

from test_spaces_stores import (WS, H, world)  # noqa: F401

pytestmark = pytest.mark.usefixtures("world")


def test_me_in_work_space_returns_person_and_space(client):
    """In a work space, /v1/me returns the person (alice) with her display name
    from the registry, and includes the space in its own field."""
    r = client.get("/v1/me", headers=H("alice", True))
    assert r.status_code == 200, r.text
    body = r.json()

    # The person, never the space
    assert body["user_id"] == "alice"
    assert body["display_name"] == "Alice"  # from registry, not "Lavoro"

    # Space field present only in work space
    assert "space" in body
    assert body["space"]["id"] == WS
    assert body["space"]["name"] == "Lavoro"


def test_me_in_personal_space_returns_person_no_space_field(client):
    """In the personal space, /v1/me returns the person without a space field."""
    r = client.get("/v1/me", headers=H("alice", False))
    assert r.status_code == 200, r.text
    body = r.json()

    # The person
    assert body["user_id"] == "alice"
    assert body["display_name"] == "Alice"

    # No space field in personal space
    assert "space" not in body
