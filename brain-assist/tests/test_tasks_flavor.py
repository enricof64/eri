# SPDX-License-Identifier: MPL-2.0
"""SPEC §988: what only Nextcloud has (shared lists, who changed a to-do) is a CAPABILITY of the server,
decided per instance, never assumed. No `flavor` keeps the behaviour that always was (Nextcloud layout, sharing on);
`generic` is any other CalDAV server: lists stay personal, no Nextcloud-only request is made, nothing fails.
No network."""
import asyncio
from zoneinfo import ZoneInfo

import httpx
import pytest

from assist import http
from assist.errors import ApiError
from assist.tasks import caldav
from assist.tasks.caldav import CalDavBackend, nextcloud_capabilities
from fake_caldav import FakeCalDav

TZ = ZoneInfo("Europe/Paris")


def run(coro):
    return asyncio.run(coro)


@pytest.mark.parametrize("home,flavor,sharing", [
    ("/remote.php/dav/calendars/alice/", "", True),             # Nextcloud layout, nothing declared: as always
    ("/remote.php/dav/calendars/alice/", "auto", True),
    ("/nextcloud/remote.php/dav/calendars/alice/", "", True),   # Nextcloud under a sub-path
    ("/dav/calendars/erin/", "", False),                        # Radicale / Baikal layout
    ("/", "", False),
    ("/remote.php/dav/calendars/alice/", "generic", False),     # the person says it is not Nextcloud
    ("/dav/calendars/erin/", "nextcloud", True),                # ... or that it is
])
def test_capabilities_follow_the_server_not_the_name(home, flavor, sharing):
    caps = nextcloud_capabilities(home, flavor)
    assert caps == {"sharing": sharing, "attribution": sharing}


def test_without_a_flavor_the_nextcloud_home_is_resolved_exactly_as_before():
    b = CalDavBackend("http://dav", "alice", "pa", TZ)
    assert b.home == "http://dav/remote.php/dav/calendars/alice/"
    assert b.capabilities.sharing and b.capabilities.attribution
    c = CalDavBackend("http://dav/remote.php/dav/", "alice", "pa", TZ)
    assert c.home == "http://dav/remote.php/dav/" and c.capabilities.sharing
    assert CalDavBackend("http://dav/dav/calendars/erin/", "erin", "pe", TZ).capabilities.sharing is False


def test_generic_flavor_uses_the_address_as_typed_and_never_guesses_nextcloud():
    b = CalDavBackend("http://plain/erin/", "erin", "pe", TZ, flavor="generic")
    assert b.home == "http://plain/erin/"
    assert b.capabilities.sharing is False and b.capabilities.attribution is False


def test_a_server_without_the_extensions_is_never_asked_for_them():
    plain = FakeCalDav({"erin": "pe"}, host="plain", plain=True)
    plain.add_calendar("erin", "inbox-tasks", "Inbox")
    http.reset(httpx.MockTransport(plain.httpx_handler))
    b = CalDavBackend("http://plain/dav/calendars/erin/", "erin", "pe", TZ)
    lid = run(b.lists())[0].id
    before = len(plain.requests)
    assert run(b.activities(None)) is None                       # no OCS call
    assert run(b.shares(lid)) == []                              # nobody can be invited
    for call in (lambda: b.share(lid, "dora", True), lambda: b.unshare(lid, "dora")):
        with pytest.raises(ApiError) as e:
            run(call())
        assert e.value.status_code == 501 and e.value.code == "tasks.unsupported"
        assert "Nextcloud" in e.value.message
    assert len(plain.requests) == before                          # not even a request that fails
    assert not [r for r in plain.requests if r[1].startswith("/ocs")]


def test_the_connector_declares_and_validates_the_flavor():
    from brain_core.connectors.caldav import CalDAV, collections_home, dav_root
    from brain_core.connectors.tasks import Tasks
    for cls in (CalDAV, Tasks):
        assert "flavor" in [f["key"] for f in cls.fields]
        assert not cls().problems({"flavor": "generic"}) and not cls().problems({"flavor": ""})
        assert cls().problems({"flavor": "owncloud"})
    assert not Tasks().problems({"backend": "internal"}) and Tasks().problems({"backend": "todoist"})
    # the Nextcloud assumption stays for a plain URL, and only an explicit `generic` turns it off
    assert dav_root("https://h.example") == "https://h.example/remote.php/dav"
    assert dav_root("https://h.example", flavor="generic") == "https://h.example"
    assert collections_home("https://h.example", "a")[0] == "https://h.example/remote.php/dav/calendars/a/"
    assert collections_home("https://h.example/", "a", flavor="generic")[0] == "https://h.example/"
