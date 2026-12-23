# SPDX-License-Identifier: MPL-2.0
"""ERI Mail M0: the access token for Gmail comes per USE (read | modify): separate cache entries, the request names the use
only for a write, and the server's «not released» / «not granted» answers become `ScopeMissing`. No network."""
import asyncio

import pytest

from assist import brain, gmail_errors, gmail_token
from assist.errors import ApiError


def run(c):
    return asyncio.run(c)


@pytest.fixture(autouse=True)
def _clean():
    gmail_token.reset()
    yield
    gmail_token.reset()


def fake_req(monkeypatch, answers):
    calls = []

    async def req(method, url, **kw):
        calls.append((method, url.rsplit("/google/mail/", 1)[1], kw.get("json")))
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a
    monkeypatch.setattr(brain, "_req", req)
    return calls


def test_read_and_modify_tokens_are_cached_apart_and_only_a_write_names_its_use(monkeypatch):
    calls = fake_req(monkeypatch, [{"access_token": "R", "expires_in": 3000}, {"access_token": "M", "expires_in": 3000}])
    assert run(gmail_token.fetch_token("erin", "a1")) == "R"
    assert run(gmail_token.fetch_token("erin", "a1", use="modify")) == "M"
    assert run(gmail_token.fetch_token("erin", "a1")) == "R" and run(gmail_token.fetch_token("erin", "a1", use="modify")) == "M"
    assert len(calls) == 2, "the second round came from the cache"
    assert calls[0][2] is None and calls[1][2] == {"use": "modify"}


def test_forgetting_one_use_keeps_the_other_and_forgetting_all_drops_both(monkeypatch):
    fake_req(monkeypatch, [{"access_token": "R", "expires_in": 3000}, {"access_token": "M", "expires_in": 3000},
                           {"access_token": "M2", "expires_in": 3000}, {"access_token": "R2", "expires_in": 3000},
                           {"access_token": "M3", "expires_in": 3000}])
    run(gmail_token.fetch_token("erin", "a1"))
    run(gmail_token.fetch_token("erin", "a1", use="modify"))
    gmail_token.forget_token("erin", "a1", "modify")
    assert run(gmail_token.fetch_token("erin", "a1")) == "R"
    assert run(gmail_token.fetch_token("erin", "a1", use="modify")) == "M2"
    gmail_token.forget_token("erin", "a1")
    assert run(gmail_token.fetch_token("erin", "a1")) == "R2"


def test_the_servers_write_refusals_are_scope_missing_and_an_unknown_use_is_a_bug(monkeypatch):
    for code in ("google.write_not_released", "google.write_not_granted"):
        e = ApiError(403, code, "no")
        e.upstream_code = code
        fake_req(monkeypatch, [e])
        with pytest.raises(gmail_errors.ScopeMissing):
            run(gmail_token.fetch_token("erin", "a1", use="modify"))
    with pytest.raises(ValueError):
        run(gmail_token.fetch_token("erin", "a1", use="delete"))
