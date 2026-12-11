# SPDX-License-Identifier: AGPL-3.0-only
import asyncio

import httpx
import pytest

from finance_agent.market import core


def run(c):
    return asyncio.run(c)


def mk(handler, **kw):
    clock = kw.pop("clock", None)
    return core.MarketHttp(core.Cache(":memory:"), transport=httpx.MockTransport(handler), backoff=0.0,
                           **({"clock": clock} if clock else {}))


def test_cache_hit_then_expiry():
    calls = []

    def h(req):
        calls.append(req)
        return httpx.Response(200, text="v%d" % len(calls))
    now = [1000.0]
    http = mk(h, clock=lambda: now[0])
    url = "https://data-api.ecb.europa.eu/service/data/X"
    assert run(http.fetch("ecb", url, ttl=60))[0] == "v1"
    t, prov = run(http.fetch("ecb", url, ttl=60))
    assert t == "v1" and prov.cached and len(calls) == 1
    now[0] += 61
    assert run(http.fetch("ecb", url, ttl=60))[0] == "v2" and len(calls) == 2


def test_retry_on_503_then_success_and_backoff_cap():
    seq = iter([503, 429, 200])

    def h(req):
        c = next(seq)
        return httpx.Response(c, text="ok", headers={"retry-after": "0"})
    http = mk(h)
    assert run(http.fetch("ecb", "https://data-api.ecb.europa.eu/x"))[0] == "ok"
    assert len(http.sent) == 3


def test_stale_answer_served_when_provider_down():
    state = {"up": True}

    def h(req):
        return httpx.Response(200, text="fresh") if state["up"] else httpx.Response(503)
    now = [0.0]
    http = mk(h, clock=lambda: now[0])
    url = "https://data-api.ecb.europa.eu/x"
    run(http.fetch("ecb", url, ttl=10))
    state["up"] = False
    now[0] = 100.0
    t, prov = run(http.fetch("ecb", url, ttl=10))
    assert t == "fresh" and prov.stale and "STALE" in prov.line()
    now[0] = 100.0 + core.STALE_MAX + 10          # too old to serve
    with pytest.raises(core.ProviderUnavailable):
        run(http.fetch("ecb", url, ttl=10))


def test_unreachable_without_cache_is_a_clean_error():
    def h(req):
        raise httpx.ConnectTimeout("t", request=req)
    with pytest.raises(core.ProviderUnavailable):
        run(mk(h).fetch("ecb", "https://data-api.ecb.europa.eu/x"))


def test_404_is_not_found_and_other_4xx_unavailable():
    http = mk(lambda r: httpx.Response(404))
    with pytest.raises(core.NotFound):
        run(http.fetch("yahoo", "https://query1.finance.yahoo.com/x"))
    http = mk(lambda r: httpx.Response(401))
    with pytest.raises(core.ProviderUnavailable):
        run(http.fetch("yahoo", "https://query1.finance.yahoo.com/x"))


def test_host_allow_list_blocks_anything_else():
    http = mk(lambda r: httpx.Response(200, text="x"))
    with pytest.raises(core.MarketError, match="allow-list"):
        run(http.fetch("yahoo", "https://evil.example.com/steal?amount=1"))
    assert len(http.sent) == 0


def test_rate_limit_spaces_requests(monkeypatch):
    monkeypatch.setitem(core.LIMITS, "ecb", core.Limits(0.5))
    sleeps = []
    real = asyncio.sleep

    async def fake_sleep(s):
        sleeps.append(s)
        await real(0)
    monkeypatch.setattr(core.asyncio, "sleep", fake_sleep)
    http = mk(lambda r: httpx.Response(200, text=str(r.url)))

    async def go():
        for i in range(3):
            await http.fetch("ecb", f"https://data-api.ecb.europa.eu/x{i}")
    run(go())
    # the fake sleep does not advance the clock, so the 3rd slot is a full two intervals away
    assert len(sleeps) == 2 and 0.4 < sleeps[0] <= 0.5 and 0.9 < sleeps[1] <= 1.0


def test_secrets_are_sent_but_never_cached_keyed_or_recorded():
    seen = {}

    def h(req):
        seen["q"] = dict(req.url.params)
        seen["hdr"] = req.headers.get("x-token")
        return httpx.Response(200, text="ok")
    http = mk(h)
    url = "https://api.stlouisfed.org/fred/series/observations"
    run(http.fetch("fred", url, params={"series_id": "DGS10"}, secret_params={"api_key": "K1"},
                   secret_headers={"X-Token": "H1"}))
    assert seen["q"]["api_key"] == "K1" and seen["hdr"] == "H1"
    assert "api_key" not in http.sent[0][2]
    # a different key hits the same cache entry: the key is not part of it
    t, prov = run(http.fetch("fred", url, params={"series_id": "DGS10"}, secret_params={"api_key": "K2"}))
    assert prov.cached


def test_switch_off_and_secret_files(tmp_path, monkeypatch):
    http = mk(lambda r: httpx.Response(200, text="x"))
    monkeypatch.setenv("FINANCE_MARKET_ENABLED", "0")
    with pytest.raises(core.NotConfigured):
        run(http.fetch("ecb", "https://data-api.ecb.europa.eu/x"))
    monkeypatch.delenv("FINANCE_MARKET_ENABLED")
    f = tmp_path / "k"
    f.write_text("  filekey\n")
    monkeypatch.setenv("FINANCE_FRED_KEY_FILE", str(f))
    assert core.env_secret("FINANCE_FRED_KEY") == "filekey"
    monkeypatch.setenv("FINANCE_FRED_KEY", "envkey")
    assert core.env_secret("FINANCE_FRED_KEY") == "envkey"
    monkeypatch.delenv("FINANCE_FRED_KEY")
    monkeypatch.delenv("FINANCE_FRED_KEY_FILE")
    with pytest.raises(core.NotConfigured) as e:
        core.need_key("FRED", "FINANCE_FRED_KEY")
    assert "FINANCE_FRED_KEY" in str(e.value)


def test_unwritable_cache_falls_back_to_memory(tmp_path):
    c = core.Cache("/proc/nope/cache.sqlite")
    c.put("k", "v", 10, 0.0)
    assert c.get("k", 1.0)[0] == "v"


def test_isin_check_digit():
    assert core.isin_ok("IE00B4L5Y983") and core.isin_ok("US0378331005")
    assert not core.isin_ok("IE00B4L5Y984") and not core.isin_ok("nonsense")


def test_clean_text_strips_control_chars_and_clips():
    s = core.clean_text("a\x00b\n\tc " + "x" * 500, 40)
    assert "\x00" not in s and "\n" not in s and len(s) == 40 and s.endswith("…")
