# SPDX-License-Identifier: MPL-2.0
"""`GET /v1/mail/events`: off by default, person-only, event-stream headers (ERI Mail M3). Invented data only."""
import pytest

from assist.mailclient import events
from test_mail_client_routes import env  # noqa: F401 - their fixture (fake providers, a store, the people), used by every test below
from test_mail_client_routes import get

pytestmark = pytest.mark.usefixtures("env")


def test_the_events_route_is_off_by_default_person_only_and_streams_with_the_right_headers(client, monkeypatch):
    assert client.get("/v1/mail/events").status_code in (401, 403)
    r = get(client, "/events")
    assert r.status_code == 404 and r.json()["error"]["code"] == "mail.events_disabled"
    monkeypatch.setenv("MAIL_EVENTS_ENABLED", "1")

    async def finite(person, stores, last, **kw):
        assert person == "erin" and last == {"box": 4}
        yield events.frame("new_mail", {"mailbox": "box", "n": 1, "at": 1}, "x")
    monkeypatch.setattr(events, "stream", finite)
    from conftest import bearer
    r = client.get("/v1/mail/events", headers=dict(bearer("sbmcp_erin"), **{"Last-Event-ID": events.encode_id({"box": 4})}))
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    assert r.headers["cache-control"] == "no-cache" and r.headers["x-accel-buffering"] == "no"
    assert "event: new_mail" in r.text
