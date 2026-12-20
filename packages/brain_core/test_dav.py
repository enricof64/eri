# SPDX-License-Identifier: MPL-2.0
"""RFC 6764 discovery and the outbound guard modes. No network: servers are
`httpx.MockTransport` fakes that mimic the layouts that matter."""
import os
import sys
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from brain_core import dav, netguard  # noqa: E402
from brain_core.connectors import caldav as caldav_conn  # noqa: E402
from brain_core.connectors.carddav import CardDAV  # noqa: E402

PASSWORD = "s3cret-pass-word"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("OUTBOUND_GUARD_MODE", "off")
    monkeypatch.delenv("DAV_DISCOVERY", raising=False)
    dav.forget()
    yield
    dav.forget()


def multistatus(*responses: str) -> httpx.Response:
    body = ('<?xml version="1.0"?><d:multistatus xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav" '
            'xmlns:card="urn:ietf:params:xml:ns:carddav">' + "".join(responses) + "</d:multistatus>")
    return httpx.Response(207, content=body.encode(), headers={"Content-Type": "application/xml"})


def resp(href: str, props: str) -> str:
    return (f"<d:response><d:href>{href}</d:href><d:propstat><d:prop>{props}</d:prop>"
            "<d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>")


def server(layout: dict, *, require_auth=True, seen=None):
    """layout: {(method-less) path: ('207', responses) | ('redirect', location)}"""
    def handler(req: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append((req.method, req.url.path, req.headers.get("host", "")))
        if require_auth and req.headers.get("authorization", "") == "":
            return httpx.Response(401)
        depth = req.headers.get("depth", "")
        item = layout.get((req.url.path, depth)) or layout.get((req.url.path, None))
        if item is None:
            return httpx.Response(404)
        kind, val = item
        if kind == "redirect":
            return httpx.Response(301, headers={"Location": val})
        if kind == "status":
            return httpx.Response(val)
        return multistatus(*val)
    return httpx.Client(transport=httpx.MockTransport(handler))


def radicale_like():
    """Radicale served at the root: well-known redirects to «/», principal /alice/, home /alice/."""
    cup = "<d:current-user-principal><d:href>/alice/</d:href></d:current-user-principal>"
    return {
        ("/.well-known/carddav", None): ("redirect", "/"),
        ("/.well-known/caldav", None): ("redirect", "/"),
        ("/", "0"): ("207", [resp("/", cup)]),
        ("/alice/", "0"): ("207", [resp("/alice/", "<card:addressbook-home-set><d:href>/alice/</d:href></card:addressbook-home-set>"
                                        "<c:calendar-home-set><d:href>/alice/</d:href></c:calendar-home-set>")]),
        ("/alice/", "1"): ("207", [
            resp("/alice/", "<d:resourcetype><d:collection/></d:resourcetype>"),
            resp("/alice/contacts/", "<d:resourcetype><d:collection/><card:addressbook/></d:resourcetype><d:displayname>Contacts</d:displayname>"),
            resp("/alice/family/", "<d:resourcetype><d:collection/><card:addressbook/></d:resourcetype><d:displayname>Family</d:displayname>"),
            resp("/alice/personal/", "<d:resourcetype><d:collection/><c:calendar/></d:resourcetype><d:displayname>Personal</d:displayname>")]),
    }


def nextcloud_like():
    cup = "<d:current-user-principal><d:href>/remote.php/dav/principals/users/alice/</d:href></d:current-user-principal>"
    return {
        ("/.well-known/carddav", None): ("redirect", "https://dav.example/remote.php/dav"),
        ("/.well-known/caldav", None): ("redirect", "https://dav.example/remote.php/dav"),
        ("/remote.php/dav", "0"): ("207", [resp("/remote.php/dav/", cup)]),
        ("/remote.php/dav/principals/users/alice/", "0"): ("207", [resp(
            "/remote.php/dav/principals/users/alice/",
            "<c:calendar-home-set><d:href>/remote.php/dav/calendars/alice/</d:href></c:calendar-home-set>"
            "<card:addressbook-home-set><d:href>/remote.php/dav/addressbooks/users/alice/</d:href></card:addressbook-home-set>")]),
        ("/remote.php/dav/addressbooks/users/alice/", "1"): ("207", [
            resp("/remote.php/dav/addressbooks/users/alice/contacts/",
                 "<d:resourcetype><d:collection/><card:addressbook/></d:resourcetype><d:displayname>Contacts</d:displayname>")]),
    }


def test_radicale_root_layout_carddav_and_caldav():
    c = server(radicale_like())
    f = dav.discover("carddav", "http://dav.example:5233", "alice", PASSWORD, client=c)
    assert f.home == "http://dav.example:5233/alice/" and f.via == "well-known"
    assert [n for _u, n in f.collections] == ["Contacts", "Family"]
    assert dav.pick_collection(f)[0].endswith("/alice/contacts/")        # the usual name wins
    assert dav.pick_collection(f, "family")[1] == "Family"
    with pytest.raises(dav.DavError):
        dav.pick_collection(f, "nope")
    g = dav.discover("caldav", "http://dav.example:5233", "alice", PASSWORD, client=c)
    assert g.home == "http://dav.example:5233/alice/"


def test_nextcloud_layout_found_by_well_known_not_guessed():
    c = server(nextcloud_like())
    f = dav.discover("caldav", "https://dav.example", "alice", PASSWORD, client=c)
    assert f.home == "https://dav.example/remote.php/dav/calendars/alice/"
    f = dav.discover("carddav", "https://dav.example/", "alice", PASSWORD, client=c)
    assert f.collections == [("https://dav.example/remote.php/dav/addressbooks/users/alice/contacts/", "Contacts")]


def test_a_dav_php_layout_is_found_from_the_typed_url():
    """The defect of §784.1: a DAV root that is neither `/dav/` nor Nextcloud's."""
    cup = "<d:current-user-principal><d:href>/dav.php/principals/alice/</d:href></d:current-user-principal>"
    lay = {("/dav.php/", "0"): ("207", [resp("/dav.php/", cup)]),
           ("/dav.php/principals/alice/", "0"): ("207", [resp("/dav.php/principals/alice/",
                "<c:calendar-home-set><d:href>/dav.php/calendars/alice/</d:href></c:calendar-home-set>")])}
    f = dav.discover("caldav", "https://dav.example/dav.php/", "alice", PASSWORD, client=server(lay))
    assert f.home == "https://dav.example/dav.php/calendars/alice/" and f.via == "url"


def test_a_typed_collection_wins():
    lay = {("/alice/contacts/", "0"): ("207", [resp("/alice/contacts/",
           "<d:resourcetype><d:collection/><card:addressbook/></d:resourcetype><d:displayname>Mine</d:displayname>")])}
    f = dav.discover("carddav", "http://dav.example/alice/contacts", "alice", PASSWORD, client=server(lay))
    assert f.via == "collection" and f.collections == [("http://dav.example/alice/contacts/", "Mine")]


def test_credentials_are_never_sent_to_another_origin():
    seen = []
    lay = {("/.well-known/carddav", None): ("redirect", "https://evil.example/steal")}
    with pytest.raises(dav.DavError) as e:
        dav.discover("carddav", "https://dav.example", "alice", PASSWORD, client=server(lay, seen=seen))
    assert "another address" in str(e.value)
    assert all("evil" not in h for _m, _p, h in seen)


def test_home_set_on_another_origin_is_refused():
    cup = "<d:current-user-principal><d:href>/p/</d:href></d:current-user-principal>"
    lay = {("/.well-known/caldav", None): ("redirect", "/"),
           ("/", "0"): ("207", [resp("/", cup)]),
           ("/p/", "0"): ("207", [resp("/p/", "<c:calendar-home-set><d:href>https://evil.example/c/</d:href></c:calendar-home-set>")])}
    with pytest.raises(dav.DavError, match="another address"):
        dav.discover("caldav", "https://dav.example", "alice", PASSWORD, client=server(lay))


def test_refused_password_is_a_result_and_nothing_leaks():
    lay = {("/.well-known/carddav", None): ("status", 401)}
    with pytest.raises(dav.DavError) as e:
        dav.discover("carddav", "https://dav.example", "alice", PASSWORD, client=server(lay, require_auth=False))
    assert e.value.code == "bad_credentials"
    for secret in (PASSWORD, "alice"):
        assert secret not in str(e.value)


def test_no_service_and_dtd_and_oversize():
    with pytest.raises(dav.DavError) as e:
        dav.discover("carddav", "https://dav.example", "alice", PASSWORD, client=server({}))
    assert e.value.code == "no_service" and "dav.example" in str(e.value)
    bomb = b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><d:multistatus xmlns:d="DAV:"/>'
    with pytest.raises(dav.DavError, match="DTD"):
        dav._parse(bomb, "https://dav.example/", "carddav")
    with pytest.raises(dav.DavError, match="too large"):
        dav._parse(b"x" * (dav.MAX_BODY + 1), "https://dav.example/", "carddav")


def test_transport_errors_hide_the_address():
    def boom(req):
        raise httpx.ConnectError("secret detail user:pw@host")
    c = httpx.Client(transport=httpx.MockTransport(boom))
    with pytest.raises(dav.DavError) as e:
        dav.discover("carddav", "https://dav.example/alice/?token=abc", "alice", PASSWORD, client=c)
    assert "token" not in str(e.value) and "secret detail" not in str(e.value) and e.value.code == "unreachable"


def test_caldav_url_helpers_use_the_discovered_home_and_fall_back():
    url = "https://dav.example/dav.php"
    assert caldav_conn.collections_home(url, "alice")[0].endswith("/remote.php/dav/calendars/alice/")   # legacy, nothing cached
    cup = "<d:current-user-principal><d:href>/dav.php/principals/alice/</d:href></d:current-user-principal>"
    lay = {("/dav.php/", "0"): ("207", [resp("/dav.php/", cup)]),
           ("/dav.php/principals/alice/", "0"): ("207", [resp("/x", "<c:calendar-home-set><d:href>/dav.php/calendars/alice/</d:href></c:calendar-home-set>")])}
    f = dav.discover("caldav", url, "alice", PASSWORD, client=server(lay))
    dav._CACHE[dav._key("caldav", url, "alice")] = (10**12, f, "")
    assert caldav_conn.collections_home(url, "alice") == ("https://dav.example/dav.php/calendars/alice/", "https://dav.example")
    assert caldav_conn.dav_root(url, "alice") == url
    # an explicit /dav/ URL is never discovered
    assert dav.resolve("caldav", "https://x.example/dav/alice/", "alice", PASSWORD)[1] == "discovery not applicable"


def test_kill_switch(monkeypatch):
    monkeypatch.setenv("DAV_DISCOVERY", "off")
    assert dav.resolve("carddav", "https://dav.example", "alice", PASSWORD) == (None, "discovery not applicable")


# ── outbound guard modes ───────────────────────────────────────────────────────────────
def test_guard_modes(monkeypatch, caplog):
    monkeypatch.setenv("OUTBOUND_GUARD_MODE", "auto")
    monkeypatch.delenv("OUTBOUND_ALLOWED_NETWORKS", raising=False)
    monkeypatch.delenv("MCP_ALLOWED_NETWORKS", raising=False)
    monkeypatch.setattr(netguard, "RESOLVER", lambda h, p: ["192.168.1.20"])
    netguard._OK.clear()
    # `auto` enforces every kind, legacy ones included; warn is an explicit opt-in
    with pytest.raises(netguard.BlockedURL):
        netguard.guard_sync("http://nas.example/dav", "caldav")
    monkeypatch.setenv("OUTBOUND_GUARD_LEGACY_WARN", "1")
    with caplog.at_level("WARNING", logger="brain_core.netguard"):
        assert netguard.guard_sync("http://nas.example/dav", "caldav") is None
    monkeypatch.delenv("OUTBOUND_GUARD_LEGACY_WARN")
    netguard._OK.clear(); netguard._WARNED.clear()
    assert "nas.example" in caplog.text and "/dav" not in caplog.text and "192.168" in caplog.text
    with pytest.raises(netguard.BlockedURL):
        netguard.guard_sync("http://nas.example/dav", "carddav")
    # the allowlist (new names win, old names still count) lets it through
    monkeypatch.setenv("OUTBOUND_ALLOWED_NETWORKS", "192.168.0.0/16")
    netguard._OK.clear()
    assert netguard.guard_sync("http://nas.example/dav", "carddav").ip == "192.168.1.20"
    monkeypatch.delenv("OUTBOUND_ALLOWED_NETWORKS")
    monkeypatch.setenv("MCP_ALLOWED_HOSTS", "nas.example")
    netguard._OK.clear()
    assert netguard.guard_sync("http://nas.example/dav", "carddav") is not None
    # metadata is refused even when allowed
    monkeypatch.setattr(netguard, "RESOLVER", lambda h, p: ["169.254.169.254"])
    netguard._OK.clear()
    with pytest.raises(netguard.BlockedURL):
        netguard.guard_sync("http://meta.example/", "carddav")
    monkeypatch.setenv("OUTBOUND_GUARD_MODE", "enforce")
    with pytest.raises(netguard.BlockedURL):
        netguard.guard_sync("http://meta.example/", "caldav")


def test_discovery_goes_through_the_guard(monkeypatch):
    monkeypatch.setenv("OUTBOUND_GUARD_MODE", "auto")
    monkeypatch.setattr(netguard, "RESOLVER", lambda h, p: ["10.0.0.5"])
    netguard._OK.clear()
    with pytest.raises(dav.DavError) as e:
        dav.discover("carddav", "http://nas.example", "alice", PASSWORD, client=server(radicale_like()))
    assert e.value.code == "refused_address"


def test_carddav_connector_check_and_validation(monkeypatch):
    import asyncio
    monkeypatch.setattr(dav, "discover", lambda *a, **k: dav.Found("carddav", home="http://h/", via="well-known",
                        collections=[("http://h/alice/contacts/", "Contacts")]))
    r = asyncio.run(CardDAV().check({"url": "http://h", "user": "alice", "password": PASSWORD}))
    assert r == {"ok": True, "reason": "ok", "via": "well-known", "count": 1}
    assert asyncio.run(CardDAV().check({"url": "http://h"}))["reason"] == "incomplete"
    assert CardDAV().problems({"master": "both"}) and not CardDAV().problems({"master": "monica"})


def test_nextcloud_only_features_follow_the_server_layout_or_the_flavor():
    f = dav.nextcloud_features
    assert f("https://h.example/remote.php/dav/calendars/a/") == {"sharing": True, "attribution": True}
    assert f("https://h.example/sub/remote.php/dav/") == {"sharing": True, "attribution": True}
    assert f("https://h.example/alice/") == {"sharing": False, "attribution": False}      # Radicale
    assert f("https://h.example/dav.php/calendars/a/") == {"sharing": False, "attribution": False}   # Baikal
    assert f("https://h.example/remote.php/dav/calendars/a/", "generic")["sharing"] is False
    assert f("https://h.example/alice/", "nextcloud")["sharing"] is True
    assert f("", "") == {"sharing": False, "attribution": False}
