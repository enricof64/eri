# SPDX-License-Identifier: AGPL-3.0-only
"""Which calendars can be written: RFC 3744 privileges and ICS subscriptions (SPEC §362.5)."""
import conftest  # noqa: F401  (puts the service on sys.path)
from mem0api import calendar as srv

HOME = "/remote.php/dav/calendars/alice/"


def resp(name, rtype="", privs=None):
    ps = ""
    if privs is not None:
        ps = "<d:current-user-privilege-set>" + "".join(f"<d:privilege><d:{p}/></d:privilege>" for p in privs) + "</d:current-user-privilege-set>"
    return f"<d:response><d:href>{HOME}{name}/</d:href><d:propstat><d:prop><d:resourcetype><d:collection/>{rtype}</d:resourcetype>{ps}</d:prop></d:propstat></d:response>"


XML = ('<?xml version="1.0"?><d:multistatus xmlns:d="DAV:" xmlns:cs="http://calendarserver.org/ns/">'
       + resp("personal", "<c:calendar xmlns:c='urn:ietf:params:xml:ns:caldav'/>", ["read", "write", "bind", "unbind"])
       + resp("shared-ro", "<c:calendar xmlns:c='urn:ietf:params:xml:ns:caldav'/>", ["read", "read-acl"])
       + resp("feed", "<c:calendar xmlns:c='urn:ietf:params:xml:ns:caldav'/><cs:subscribed/>", ["read"])
       + resp("old-server", "<c:calendar xmlns:c='urn:ietf:params:xml:ns:caldav'/>")
       + resp("work%20%28x%29", "", ["all"])
       + "</d:multistatus>")


def test_privileges_and_subscriptions_are_told_apart():
    a = srv.parse_calendar_access(XML)
    assert a[HOME + "personal"] == (True, "")
    assert a[HOME + "shared-ro"] == (False, "read_only")
    assert a[HOME + "feed"] == (False, "subscribed")
    assert a[HOME + "old-server"] == (None, "")                  # no privilege set: unknown, callers fail open
    assert a[HOME + "work (x)"] == (True, "")                    # the key is decoded like the collection URL


def test_listing_carries_writable_and_survives_a_failed_probe(monkeypatch):
    class C:
        def __init__(self, n):
            self.name, self.url = n, f"https://nc.example.com{HOME}{n}/"

    monkeypatch.setattr(srv, "norm_user", lambda u: u)
    monkeypatch.setattr(srv, "_caldav_sources", lambda u: [("alice", ("https://nc.example.com", "alice", "pw"))])
    monkeypatch.setattr(srv, "_caldav_calendars", lambda creds, only=None: [C("personal"), C("feed")])
    monkeypatch.setattr(srv, "_caldav_access", lambda creds, only=None: srv.parse_calendar_access(XML))
    got = {c["name"]: c for c in srv.calendar_list_calendars("alice")["calendars"]}
    assert got["personal"]["writable"] is True and got["feed"]["writable"] is False
    assert got["feed"]["read_only_reason"] == "subscribed"
    monkeypatch.setattr(srv, "_caldav_access", lambda creds, only=None: {})
    got = {c["name"]: c for c in srv.calendar_list_calendars("alice")["calendars"]}
    assert got["feed"]["writable"] is None                       # unknown: never invented
