# SPDX-License-Identifier: AGPL-3.0-only
import pytest

from browser_agent.profiles import Store, cookie_matches, site_of

COOKIES = [{"name": "sid", "value": "s3cr3t", "domain": ".shop.example.com", "path": "/"},
           {"name": "pref", "value": "1", "domain": "example.com", "path": "/"},
           {"name": "trk", "value": "x", "domain": ".tracker.example.net", "path": "/"}]


def _store(tmp_path, key=b"k" * 32):
    return Store(str(tmp_path), key)


def test_save_load_only_that_site(tmp_path):
    st = _store(tmp_path)
    assert st.remember("alice", "www.shop.example.com", COOKIES) == 2
    got = st.load("alice", "shop.example.com")
    assert {c["name"] for c in got["cookies"]} == {"sid", "pref"}
    assert st.sites("alice")[0]["site"] == "shop.example.com"


def test_encrypted_at_rest_and_names_hidden(tmp_path):
    st = _store(tmp_path)
    st.remember("alice", "shop.example.com", COOKIES)
    for f in tmp_path.rglob("*"):
        if f.is_file():
            assert b"s3cr3t" not in f.read_bytes() and b"shop.example" not in f.read_bytes()
            assert "shop" not in f.name


def test_other_owner_cannot_read(tmp_path):
    st = _store(tmp_path)
    st.remember("alice", "shop.example.com", COOKIES)
    assert st.load("bob", "shop.example.com") is None
    assert st.sites("bob") == []
    # alice's file copied under bob's name does not decrypt
    a = st._file("alice", "shop.example.com")
    b = st._file("bob", "shop.example.com")
    b.parent.mkdir(parents=True, exist_ok=True)
    b.write_bytes(a.read_bytes())
    assert st.load("bob", "shop.example.com") is None


def test_tampered_file_refused(tmp_path):
    st = _store(tmp_path)
    st.remember("alice", "shop.example.com", COOKIES)
    f = st._file("alice", "shop.example.com")
    raw = bytearray(f.read_bytes())
    raw[-1] ^= 1
    f.write_bytes(bytes(raw))
    assert st.load("alice", "shop.example.com") is None


def test_delete_and_disabled(tmp_path):
    st = _store(tmp_path)
    st.remember("alice", "shop.example.com", COOKIES)
    assert st.delete("alice", "shop.example.com")
    assert st.sites("alice") == []
    off = Store(str(tmp_path), None)
    assert not off.enabled
    with pytest.raises(RuntimeError):
        off.remember("alice", "shop.example.com", COOKIES)


def test_site_and_cookie_rules():
    assert site_of("WWW.Example.COM.") == "example.com"
    with pytest.raises(ValueError):
        site_of("bad host/")
    assert cookie_matches(".a.example.com", "example.com")
    assert cookie_matches(".example.com", "shop.example.com")
    assert not cookie_matches("com", "example.com")
    assert not cookie_matches("evil-example.com", "example.com")
