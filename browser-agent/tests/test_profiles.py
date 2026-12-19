# SPDX-License-Identifier: MPL-2.0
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


# ── V4-M4: no cookie for a whole public suffix ──────────────────────────────

import pytest as _pytest

from browser_agent import profiles as _p


@_pytest.mark.parametrize("domain,site,ok", [
    (".github.io", "alice.github.io", False),        # every tenant of github.io
    ("github.io", "alice.github.io", False),
    (".vercel.app", "shop.vercel.app", False),
    (".co.uk", "shop.co.uk", False),
    (".com.au", "x.com.au", False),
    (".example.com", "shop.example.com", True),      # a parent somebody owns
    ("shop.example.com", "shop.example.com", True),
    ("api.shop.example.com", "shop.example.com", True),
    ("alice.github.io", "alice.github.io", True),    # the tenant's own
    (".bob.github.io", "alice.github.io", False),
    (".com", "shop.example.com", False),
])
def test_v4m4_cookie_matches_psl(domain, site, ok):
    assert _p.cookie_matches(domain, site) is ok


def test_v4m4_a_public_suffix_is_not_a_site_and_labels_are_proper(tmp_path):
    st = _p.Store(str(tmp_path), bytes(range(32)))
    assert st.save("alice", "github.io", [{"domain": ".github.io", "name": "s", "value": "v"}]) == 0
    assert st.save("alice", "alice.github.io", [{"domain": ".github.io", "name": "s", "value": "v"},
                                                {"domain": "alice.github.io", "name": "t", "value": "w"}]) == 1
    for bad in ("..", "a..com", "-a.com", "a-.com", "a/b.com", "%2e%2e"):
        with _pytest.raises(ValueError):
            _p.site_of(bad)


def test_concurrent_remembers_keep_every_site(tmp_path):
    import threading
    st = _store(tmp_path)
    sites = [f"s{i}.example.com" for i in range(12)]
    ts = [threading.Thread(target=st.remember, args=("alice", s, [{"name": "a", "value": "1", "domain": s, "path": "/"}]))
          for s in sites]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(x["site"] for x in st.sites("alice")) == sorted(sites)
    assert not list(tmp_path.rglob("*.tmp"))
