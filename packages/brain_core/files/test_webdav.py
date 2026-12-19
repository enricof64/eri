# SPDX-License-Identifier: MPL-2.0
"""WebDAV adapter specifics: errors, safety and the Nextcloud layout."""
import asyncio

import httpx
import pytest

from brain_core.files import (AccessDenied, NextcloudStore, NoSpace, Unavailable, WebDavStore)
from brain_core.files.testing import FakeDav


def run(coro):
    return asyncio.run(coro)


def test_wrong_password_is_a_typed_access_error_without_the_password():
    srv = FakeDav("/dav/alice")
    st = WebDavStore("http://files.example/dav/alice", "alice", "WRONG-secret", client=srv.client)
    with pytest.raises(AccessDenied) as e:
        run(st.children("/"))
    assert "WRONG-secret" not in str(e.value) and "credentials" in str(e.value)


def test_quota_is_a_typed_no_space_error():
    srv = FakeDav("/dav/alice", quota=10)
    st = WebDavStore("http://files.example/dav/alice", "alice", "pw", client=srv.client)
    with pytest.raises(NoSpace):
        run(st.write_new("/", "big.bin", b"x" * 100))


def test_depth_infinity_is_never_sent():
    srv = FakeDav("/dav/alice")
    st = WebDavStore("http://files.example/dav/alice", "alice", "pw", client=srv.client)
    srv.put_file("/a/b/c.txt")

    async def go():
        return [e.path async for e in st.walk("/")]
    assert "/a/b/c.txt" in run(go())
    assert {h["depth"] for m, u, h in srv.log if m == "PROPFIND"} <= {"0", "1"}


def test_a_server_that_ignores_if_none_match_still_never_overwrites():
    srv = FakeDav("/dav/alice", honour_if_none_match=False)
    st = WebDavStore("http://files.example/dav/alice", "alice", "pw", client=srv.client)
    srv.put_file("/a.txt", b"original")
    assert run(st.write_new("/", "a.txt", b"new")) == "a (2).txt"
    assert srv.files["/a.txt"] == b"original"


def test_a_href_of_another_origin_is_ignored_and_credentials_never_leave():
    srv = FakeDav("/dav/alice", inject_foreign_href=True)
    srv.put_file("/ok.txt")
    st = WebDavStore("http://files.example/dav/alice", "alice", "pw", client=srv.client)
    kids = run(st.children("/"))
    assert [e.name for e in kids] == ["ok.txt"]
    assert all("evil.example" not in u for m, u, h in srv.log)


def test_a_request_to_another_origin_is_refused():
    srv = FakeDav("/dav/alice")
    st = WebDavStore("http://files.example/dav/alice", "alice", "pw", client=srv.client)
    with pytest.raises(Unavailable):
        run(st.request("GET", "http://evil.example/x"))


def test_absolute_same_origin_hrefs_are_accepted():
    srv = FakeDav("/dav/alice", absolute_hrefs=True)
    srv.put_file("/ok.txt")
    st = WebDavStore("http://files.example/dav/alice", "alice", "pw", client=srv.client)
    assert [e.name for e in run(st.children("/"))] == ["ok.txt"]


def test_unreachable_and_timeouts_are_typed():
    def boom(req):
        raise httpx.ConnectTimeout("t")
    st = WebDavStore("http://files.example/dav", "u", "p",
                     client=lambda: httpx.AsyncClient(transport=httpx.MockTransport(boom)))
    with pytest.raises(Unavailable) as e:
        run(st.children("/"))
    assert "timeout" in str(e.value)


def test_new_kind_goes_through_the_ssrf_guard(monkeypatch):
    monkeypatch.setenv("OUTBOUND_GUARD_MODE", "enforce")
    from brain_core import netguard
    monkeypatch.setattr(netguard, "RESOLVER", lambda host, port: ["127.0.0.1"])
    srv = FakeDav("/dav/alice")
    st = WebDavStore("http://files.example/dav/alice", "alice", "pw", client=srv.client, guard_kind="webdav")
    with pytest.raises(Unavailable) as e:
        run(st.children("/"))
    assert "guard" in str(e.value)
    assert srv.log == []                         # nothing was sent


def test_nextcloud_layout_and_quoting_are_unchanged():
    st = NextcloudStore("https://cloud.example/", "al ice", "pw", root="Fam ily")
    assert st.dav("/A b/c&d.pdf") == "https://cloud.example/remote.php/dav/files/al%20ice/Fam%20ily/A%20b/c%26d.pdf"
    assert st.dav("") == "https://cloud.example/remote.php/dav/files/al%20ice/Fam%20ily"
    assert WebDavStore("https://x.example/dav/", "u", "p").dav("/a/b") == "https://x.example/dav/a/b"


def test_deep_link_only_with_a_public_url():
    st = NextcloudStore("http://nc", "u", "p", public_url="")
    assert st.deep_link("/A", "f.pdf") is None
    st = NextcloudStore("http://nc", "u", "p", public_url="https://cloud.example", root="Fam")
    assert st.deep_link("/A", "f b.pdf") == "https://cloud.example/index.php/apps/files/?dir=/Fam/A&scrollto=f%20b.pdf"
    assert st.deep_link("/A") == "https://cloud.example/index.php/apps/files/?dir=/Fam/A"


def test_the_nextcloud_path_is_not_guarded_exactly_as_before(monkeypatch):
    """The owner's server is on the LAN and has always been reached without the guard; only NEW kinds are enforced."""
    monkeypatch.setenv("OUTBOUND_GUARD_MODE", "enforce")
    from brain_core import netguard
    monkeypatch.setattr(netguard, "RESOLVER", lambda host, port: ["192.168.1.20"])
    srv = FakeDav("/remote.php/dav/files/alice", nextcloud_extras=True)
    srv.put_file("/a.txt")
    st = NextcloudStore("http://files.example", "alice", "pw", client=srv.client)
    assert [e.name for e in run(st.children("/"))] == ["a.txt"]
