# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §909: tiered rate limits. Fictional people only (`erin`, `frank`); no network, no clock sleeps."""
import pytest

from assist import ratelimit
from assist.ratelimit import RateLimited


def _bearer(t):
    return {"Authorization": f"Bearer {t}"}


def test_a_tier_refuses_the_request_over_its_budget_and_reports_the_wait(monkeypatch):
    monkeypatch.setenv("ASSIST_RATE_EXPENSIVE", "3")
    for _ in range(3):
        ratelimit.check("expensive", "erin", now=100.0)
    with pytest.raises(RateLimited) as e:
        ratelimit.check("expensive", "erin", now=130.0)
    assert e.value.status_code == 429 and e.value.headers["Retry-After"] == "30"
    ratelimit.check("expensive", "erin", now=161.0)          # the window ended: allowed again


def test_keys_and_tiers_are_independent(monkeypatch):
    monkeypatch.setenv("ASSIST_RATE_EXPENSIVE", "1")
    monkeypatch.setenv("ASSIST_RATE_USER", "1")
    ratelimit.check("expensive", "erin", now=0)
    ratelimit.check("expensive", "frank", now=0)              # another person has their own bucket
    ratelimit.check("user", "erin", now=0)                    # another tier too
    with pytest.raises(RateLimited):
        ratelimit.check("expensive", "erin", now=1)


def test_refused_requests_do_not_extend_the_wait(monkeypatch):
    monkeypatch.setenv("ASSIST_RATE_EXPENSIVE", "1")
    ratelimit.check("expensive", "erin", now=0)
    for t in (1, 20, 59):
        with pytest.raises(RateLimited):
            ratelimit.check("expensive", "erin", now=t)
    ratelimit.check("expensive", "erin", now=60.5)


def test_zero_turns_a_tier_off_and_a_bad_value_falls_back_to_the_default(monkeypatch):
    monkeypatch.setenv("ASSIST_RATE_EXPENSIVE", "0")
    for _ in range(100):
        ratelimit.check("expensive", "erin", now=0)
    monkeypatch.setenv("ASSIST_RATE_EXPENSIVE", "lots")
    assert ratelimit.budget("expensive") == ratelimit.TIERS["expensive"]
    assert ratelimit.budget("ip") == 0                         # the per-address tier is opt-in


def test_memory_is_bounded_and_an_empty_key_is_never_counted(monkeypatch):
    monkeypatch.setattr(ratelimit, "_windows", ratelimit._Windows(max_keys=8))
    for i in range(100):
        ratelimit.check("user", f"u{i}", now=0)
    assert len(ratelimit._windows._d) == 8
    ratelimit.check("user", "", now=0)
    assert len(ratelimit._windows._d) == 8


def test_the_user_tier_sits_inside_authentication(client, fake, monkeypatch):
    """A request with no valid token never reaches the per-person bucket (it has no person), and a verified
    person's requests are counted per person: erin is throttled, frank is not."""
    fake.add_token("sbmcp_erin", "erin", ["erin"])
    fake.add_token("sbmcp_frank", "frank", ["frank"])
    monkeypatch.setenv("ASSIST_RATE_USER", "2")
    assert client.get("/v1/me", headers=_bearer("sbmcp_nope")).status_code == 401
    assert client.get("/v1/me").status_code == 401
    assert ratelimit._windows._d == {}
    for _ in range(2):
        assert client.get("/v1/me", headers=_bearer("sbmcp_erin")).status_code == 200
    r = client.get("/v1/me", headers=_bearer("sbmcp_erin"))
    assert r.status_code == 429
    assert r.headers["Retry-After"].isdigit() and int(r.headers["Retry-After"]) >= 1
    assert r.json()["error"]["code"] == "rate.limited"
    assert client.get("/v1/me", headers=_bearer("sbmcp_frank")).status_code == 200


def test_the_ip_tier_is_off_by_default_and_never_limits_health(client, monkeypatch):
    for _ in range(20):
        assert client.get("/health").status_code == 200
    monkeypatch.setenv("ASSIST_RATE_IP", "2")
    codes = [client.get("/v1/me").status_code for _ in range(4)]
    assert codes == [401, 401, 429, 429]
    assert all(client.get("/health").status_code == 200 for _ in range(10))
