# SPDX-License-Identifier: MPL-2.0
"""Paid scraping link of the read chain: dynamic daily budget, private-URL guard, fail closed."""
import asyncio
from datetime import date

import httpx
import pytest

from assist import config, read_paid, research_read
from assist.mcp_client import netguard

TEXT = "Monstera care: water when the topsoil is dry. " * 20


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("BG_STORE", str(tmp_path / "t.sqlite"))
    monkeypatch.setenv("FIRECRAWL_URL", "")
    monkeypatch.setenv("FIRECRAWL_API_KEY", "k-test")
    monkeypatch.setenv("SEARCH_FIRECRAWL_API_URL", "http://paid")
    monkeypatch.setenv("SEARCH_FIRECRAWL_MONTHLY_CREDITS", "300")
    monkeypatch.setenv("SEARCH_FIRECRAWL_RENEWAL_DAY", "25")
    monkeypatch.setenv("READ_PAID_STORE", str(tmp_path / "paid.json"))
    monkeypatch.setattr(netguard, "RESOLVER", lambda host, port: (
        ["93.184.216.34"] if host.endswith(".example") else ["10.0.0.5"]))
    config.reset()
    yield
    config.reset()


def test_cycle_and_allowance():
    assert read_paid.cycle(date(2026, 12, 26), 25) == (date(2026, 12, 25), date(2027, 1, 25))
    assert read_paid.cycle(date(2026, 12, 10), 25) == (date(2026, 11, 25), date(2026, 12, 25))
    assert read_paid.cycle(date(2026, 2, 28), 31) == (date(2026, 2, 28), date(2026, 3, 31))
    # 300 credits, 30 days to renewal: 10 a day; later days share what is left
    assert read_paid.daily_allowance(300, 0, date(2026, 12, 26), 25) == 10
    assert read_paid.daily_allowance(300, 100, date(2026, 12, 26), 25) == 7
    assert read_paid.daily_allowance(300, 300, date(2026, 12, 26), 25) == 0
    assert read_paid.daily_allowance(300, 0, date(2027, 1, 24), 25) == 300   # last day: all that is left


def test_budget_daily_rollover_and_persistence(tmp_path):
    day = [date(2026, 12, 26)]
    b = read_paid.Budget(str(tmp_path / "b.json"), lambda: day[0])
    assert all(b.reserve(1, 300, 25) for _ in range(10))
    assert not b.reserve(1, 300, 25)                       # today's share is gone
    b2 = read_paid.Budget(str(tmp_path / "b.json"), lambda: day[0])   # survives a restart
    assert not b2.reserve(1, 300, 25)
    day[0] = date(2026, 12, 27)                            # tomorrow: 290 left over 29 days = 10
    assert b2.state(300, 25)["allowance_today"] == 10
    assert b2.reserve(1, 300, 25)
    day[0] = date(2027, 1, 25)                             # renewal: fresh cycle
    assert b2.state(300, 25)["used_cycle"] == 0


def test_unwritable_store_fails_closed(tmp_path):
    b = read_paid.Budget(str(tmp_path / "f" / "b.json"), lambda: date(2026, 12, 26))
    (tmp_path / "f").write_text("a file, not a directory")
    assert not b.reserve(1, 300, 25)


@pytest.mark.parametrize("url", [
    "http://localhost/a", "https://127.0.0.1/", "https://10.1.2.3/x", "https://192.168.1.5/", "https://169.254.169.254/",
    "https://100.100.1.1/", "https://[::1]/", "https://[fd00::1]/", "https://nas.local/a", "https://svc.internal/a",
    "https://box.tail1234.ts.net/a", "https://intranet/a", "https://2130706433/", "https://127.1/", "https://a.example:8080/",
    "https://user:pw@a.example/", "ftp://a.example/", "https://a.b.home.arpa/"])
def test_private_urls_are_refused_by_name(url):
    assert read_paid.public_host_ok(url) == "private_url"


def test_public_url_passes():
    assert read_paid.public_host_ok("https://one.example/a") is None
    assert read_paid.public_host_ok("https://93.184.216.34/a") is None


def test_dns_rebinding_name_resolving_private_is_refused(fake):
    fake.routes["GET evil.test/a"] = lambda req: httpx.Response(403)
    paid_calls = []
    fake.routes["POST paid/v1/scrape"] = lambda req: paid_calls.append(1) or httpx.Response(200, json={})
    text, why, reader = asyncio.run(research_read.read_chain("https://evil.test/a", 4000))
    assert text == "" and "paid_private_url" in why and not paid_calls
    assert read_paid.budget().state(300, 25)["used_cycle"] == 0       # nothing was spent


def test_chain_uses_paid_after_direct_fails_and_counts(fake):
    fake.routes["GET one.example/a"] = lambda req: httpx.Response(403)
    seen = {}
    def scrape(req):
        seen["auth"] = req.headers.get("authorization")
        return httpx.Response(200, json={"data": {"markdown": TEXT, "metadata": {"sourceURL": "https://one.example/a"}}})
    fake.routes["POST paid/v1/scrape"] = scrape
    text, why, reader = asyncio.run(research_read.read_chain("https://one.example/a", 4000))
    assert reader == "paid" and text == TEXT and seen["auth"] == "Bearer k-test"
    assert read_paid.status()["used_today"] == 1


def test_budget_exhausted_is_named_and_no_call_is_made(fake, monkeypatch):
    monkeypatch.setenv("SEARCH_FIRECRAWL_MONTHLY_CREDITS", "0")
    config.reset()
    assert not read_paid.configured()
    monkeypatch.setenv("SEARCH_FIRECRAWL_MONTHLY_CREDITS", "300")
    config.reset()
    while read_paid.budget().reserve(1, 300, 25):     # use up today's share, whatever the date
        pass
    calls = []
    fake.routes["GET one.example/a"] = lambda req: httpx.Response(403)
    fake.routes["POST paid/v1/scrape"] = lambda req: calls.append(1) or httpx.Response(200, json={})
    text, why, reader = asyncio.run(research_read.read_chain("https://one.example/a", 4000))
    assert text == "" and "paid_budget" in why and not calls


def test_redirect_to_a_private_final_url_drops_the_answer(fake):
    fake.routes["GET one.example/a"] = lambda req: httpx.Response(403)
    fake.routes["POST paid/v1/scrape"] = lambda req: httpx.Response(200, json={"data": {
        "markdown": TEXT, "metadata": {"sourceURL": "http://192.168.1.9/admin"}}})
    text, why, reader = asyncio.run(research_read.read_chain("https://one.example/a", 4000))
    assert text == "" and "paid_thin" in why


def test_no_key_means_off(monkeypatch):
    monkeypatch.setenv("FIRECRAWL_API_KEY", "")
    config.reset()
    assert not read_paid.configured()


def test_status_shape_and_unconfigured(monkeypatch):
    st = read_paid.status()
    assert st["configured"] is True and st["allowance_today"] >= 1 and st["left_cycle"] == 300
    monkeypatch.setenv("SEARCH_FIRECRAWL_MONTHLY_CREDITS", "0")
    config.reset()
    assert read_paid.status() == {"configured": False}


def test_chain_without_paid_config_makes_no_outside_call(fake, monkeypatch):
    monkeypatch.setenv("FIRECRAWL_API_KEY", "")
    config.reset()
    calls = []
    fake.routes["GET one.example/a"] = lambda req: httpx.Response(403)
    fake.routes["POST paid/v1/scrape"] = lambda req: calls.append(1) or httpx.Response(200, json={})
    text, why, reader = asyncio.run(research_read.read_chain("https://one.example/a", 4000))
    assert text == "" and not calls and "paid" not in why
