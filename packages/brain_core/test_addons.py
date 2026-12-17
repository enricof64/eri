# SPDX-License-Identifier: MPL-2.0
import io
import json

import pytest

from brain_core import addons as a

GOOD = {"schema": 1, "id": "demo", "name": "Demo", "version": "1.2.3", "kind": "agent",
        "transport": {"type": "openapi", "path": "/openapi.json"},
        "tools": [{"name": "do_thing", "description": "does a thing"}],
        "capabilities": ["demo_mod"], "needs": ["assist"],
        "pages": [{"id": "demo", "module": "demo_mod"}], "hooks": {"health": "/health"}}


def test_valid_manifest_roundtrips():
    m = a.validate(GOOD)
    assert m.id == "demo" and m.capabilities == ["demo_mod"] and m.public()["tools"] == 1


@pytest.mark.parametrize("patch", [
    {"schema": 2}, {"id": "Bad Id"}, {"id": ""}, {"kind": "daemon"}, {"transport": {"type": "soap", "path": "/x"}},
    {"transport": {"type": "mcp", "path": "mcp"}}, {"tools": [{"nope": 1}]}, {"tools": "x"},
    {"capabilities": ["Bad-Name"]}, {"needs": "assist"}, {"pages": [{"id": "x"}]}, {"hooks": {"boom": "/x"}},
    {"version": ""}, {"name": 5}])
def test_invalid_manifests_are_refused(patch):
    with pytest.raises(a.ManifestError):
        a.validate({**GOOD, **patch})


def test_not_an_object():
    with pytest.raises(a.ManifestError):
        a.validate([1])


def test_registry_from_env():
    env = {"ERI_ADDONS": "finance, health;Bad Id,nourl",
           "ERI_ADDON_FINANCE_URL": "http://finance-agent:8000/", "ERI_ADDON_FINANCE_TOKEN": "t1",
           "ERI_ADDON_HEALTH_URL": "https://h.example.test", "ERI_ADDON_NOURL_URL": "ftp://x"}
    r = a.registry(env)
    assert [(x.id, x.url, x.token) for x in r] == [("finance", "http://finance-agent:8000", "t1"),
                                                   ("health", "https://h.example.test", "")]
    assert a.registry({}) == []


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *x):
        return False


def test_fetch_ok_cached_and_token_sent():
    a.reset_cache()
    seen = []

    def opener(req, timeout):
        seen.append((req.full_url, req.get_header("Authorization")))
        return _Resp(json.dumps(GOOD).encode())
    reg = a.Registered("demo", "http://demo:8000", "tok")
    r1 = a.fetch(reg, opener=opener)
    r2 = a.fetch(reg, opener=opener)
    assert r1["ok"] and r1 is r2 and len(seen) == 1
    assert seen[0] == ("http://demo:8000/.well-known/eri-addon.json", "Bearer tok")
    assert a.capabilities_of([r1]) == ["demo_mod"]


def test_fetch_failures_never_raise():
    a.reset_cache()

    def boom(req, timeout):
        raise OSError("down")
    r = a.fetch(a.Registered("demo", "http://demo:1"), opener=boom)
    assert not r["ok"] and r["manifest"] is None and r["error"] == "OSError"
    a.reset_cache()
    r = a.fetch(a.Registered("demo", "http://demo:2"), opener=lambda req, timeout: _Resp(b"{not json"))
    assert not r["ok"] and "JSONDecodeError" in r["error"]
    a.reset_cache()
    r = a.fetch(a.Registered("other", "http://demo:3"), opener=lambda req, timeout: _Resp(json.dumps(GOOD).encode()))
    assert not r["ok"] and "registry says" in r["error"]
    assert a.capabilities_of([r]) == []
