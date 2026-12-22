# SPDX-License-Identifier: MPL-2.0
"""The user-defined JSON/CSV quote source (SPEC 942.5.1 item 3): mapping validation, explicit allow-list, hostile responses."""
import json
from datetime import date
from decimal import Decimal

import httpx
import pytest

from finance_agent.market import core, registry as R
from finance_agent.market.budget import MemoryMarketLedger
from finance_agent.market.providers import custom_source as C
from market_p2 import KEY, Net, fx, hosts_reset, install, key_file, ok, run  # noqa: F401

D1, D2 = date(2026, 12, 1), date(2026, 12, 31)
HOSTS = ["quotes.example.org"]
CSV_MAP = {"name": "mine", "url": "https://quotes.example.org/{symbol}.csv?from={from}&to={to}", "format": "csv",
           "date_col": "Date", "close_col": "Close", "delimiter": ";", "date_format": "%d/%m/%Y", "decimal": ",",
           "thousands": ".", "currency": "EUR"}
JSON_MAP = {"name": "js", "url": "https://quotes.example.org/api/{symbol}", "format": "json", "rows_path": "data.prices",
            "date_field": "d", "close_field": "c", "currency": "USD"}


def mapping(d, hosts=HOSTS):
    return C.parse_mapping(d, hosts)


# ── mapping validation ───────────────────────────────────────────────────────

@pytest.mark.parametrize("patch,why", [
    ({"url": "http://quotes.example.org/{symbol}"}, "https"),
    ({"url": "https://other.example.net/{symbol}"}, "allow-list"),
    ({"url": "https://user:pw@quotes.example.org/{symbol}"}, "credentials"),
    ({"url": "https://{symbol}.example.org/x"}, "host"),
    ({"url": "https://10.0.0.1/{symbol}"}, "IP"),
    ({"url": "https://quotes.example.org/{secret}"}, "placeholders"),
    ({"url": "https://quotes.example.org:8443/{symbol}"}, "port"),
    ({"name": "Bad Name"}, "name"), ({"name": ""}, "name"), ({"format": "xml"}, "format"), ({"currency": "EURO"}, "ccy"),
    ({"currency": ""}, "ccy"), ({"kind": "oracle"}, "kind"), ({"kinds": ["nonsense"]}, "kinds"), ({"kinds": []}, "kinds"),
    ({"date_format": "%Q"}, "date"), ({"decimal": ";"}, "decimal"), ({"thousands": ","}, "thousands == decimal"),
    ({"delimiter": "ab"}, "delimiter"), ({"extra_key": 1}, "unknown"),
    ({"header": {"name": "Host", "key_file": "/x"}}, "header"), ({"header": {"name": "X-K", "key_file": "rel/path"}}, "path"),
    ({"header": {"name": "X-K", "key_file": "/x", "value": "inline"}}, "inline secret"),
    ({"rows_path": "a.b.c.d.e.f.g.h.i.j"}, "depth"),
])
def test_invalid_mappings_are_refused(patch, why):
    d = {**CSV_MAP, **patch}
    with pytest.raises(C.MappingError):
        mapping(d)


def test_valid_mapping_and_not_a_dict():
    m = mapping(CSV_MAP)
    assert m.host == "quotes.example.org" and m.kind == "provider" and m.decimal == ","
    for bad in (None, [], "x", 3):
        with pytest.raises(C.MappingError):
            C.parse_mapping(bad, HOSTS)
    with pytest.raises(C.MappingError):
        C.parse_mapping(CSV_MAP, [])                     # nothing is reachable by default


# ── parsing ──────────────────────────────────────────────────────────────────

def test_csv_with_decimal_comma_and_thousands_dot():
    pts = C.parse_quotes(fx("custom_prices.csv"), mapping(CSV_MAP), "L1")
    assert [(p.day, p.close, p.currency, p.source, p.kind, p.adjusted) for p in pts] == [
        (date(2026, 12, 10), Decimal("1200.00"), "EUR", "custom_mine", "provider", False),
        (date(2026, 12, 11), Decimal("1234.50"), "EUR", "custom_mine", "provider", False)]        # «n/a» row skipped


def test_json_rows_and_columns():
    pts = C.parse_quotes(fx("custom_prices.json"), mapping(JSON_MAP), "L1")
    assert [(p.day.day, p.close) for p in pts] == [(9, Decimal("20.5")), (10, Decimal("21.25"))]   # «bad» date skipped
    cols = {**JSON_MAP, "rows_path": "", "dates_path": "x.dates", "closes_path": "x.closes"}
    pts = C.parse_quotes('{"x": {"dates": ["2026-12-09", "2026-12-10"], "closes": [1, "2.5"]}}', mapping(cols), "L")
    assert [p.close for p in pts] == [1, Decimal("2.5")]
    with pytest.raises(ValueError):
        C.parse_quotes('{"x": {"dates": ["2026-12-09"], "closes": [1, 2]}}', mapping(cols), "L")     # arrays disagree


def test_csv_by_column_number_without_header():
    m = mapping({**CSV_MAP, "date_col": 0, "close_col": 2, "has_header": False, "delimiter": ",", "decimal": ".", "thousands": "",
                 "date_format": "%Y-%m-%d"})
    pts = C.parse_quotes("2026-12-09,x,3.5\n2026-12-10,y,4.5\n", m, "L")
    assert [p.close for p in pts] == [Decimal("3.5"), Decimal("4.5")]


@pytest.mark.parametrize("text", [
    '{"data": {"prices": [{"d": "2026-12-09", "c": "1e999"}]}}', '{"data": {"prices": [{"d": "2026-12-09", "c": "NaN"}]}}',
    '{"data": {"prices": [{"d": "2026-12-09", "c": -3}]}}', '{"data": {"prices": [{"d": "2026-12-09", "c": 0}]}}',
    '{"data": {"prices": [{"d": "2026-12-09", "c": true}]}}', '{"data": {"prices": [{"d": "2026-12-09", "c": [1]}]}}',
    '{"data": {"prices": [{"d": "2026-12-09", "c": {"x": 1}}]}}', '{"data": {"prices": [{"d": 20261209, "c": 1}]}}',
    '{"data": {"prices": "nope"}}', '{"data": 5}', '[]', '"s"', "not json", '{"data": {"prices": [{"d": "2026-12-09", "c": "1e5"}]}}',
    '{"data": {"prices": [{"d": "2026-12-09", "c": 1e30}]}}',
])
def test_hostile_or_garbage_json_is_malformed_never_a_price(text):
    with pytest.raises((ValueError, TypeError, KeyError)):
        C.parse_quotes(text, mapping(JSON_MAP), "L")


def test_deeply_nested_json_does_not_crash_the_process():
    text = "[" * 100_000 + "]" * 100_000
    with pytest.raises(ValueError):
        C.parse_quotes(text, mapping(JSON_MAP), "L")
    deep = '{"data": {"prices": [{"d": "2026-12-09", "c": ' + "[" * 5000 + "]" * 5000 + "}]}}"
    with pytest.raises((ValueError, TypeError)):
        C.parse_quotes(deep, mapping(JSON_MAP), "L")


def test_size_and_row_caps():
    with pytest.raises(ValueError):
        C.parse_quotes("a" * (C.MAX_BYTES + 1), mapping(CSV_MAP), "L")
    rows = "\n".join(f"01/01/2026;1" for _ in range(C.MAX_ROWS + 5))
    with pytest.raises(ValueError):
        C.parse_quotes("Date;Close\n" + rows, mapping(CSV_MAP), "L")


def test_csv_missing_columns_is_malformed():
    with pytest.raises(ValueError):
        C.parse_quotes("A;B\n1;2\n", mapping(CSV_MAP), "L")


# ── file import: the same mapping, kind manual or derived ───────────────────

def test_file_source_reads_a_bounded_file_as_manual_rows(tmp_path):
    f = tmp_path / "q.csv"
    f.write_text(fx("custom_prices.csv"))
    pts = C.read_quote_file(str(f), mapping(CSV_MAP), "L1")
    assert {p.kind for p in pts} == {"manual"} and len(pts) == 2
    assert {p.kind for p in C.read_quote_file(str(f), mapping(CSV_MAP), "L1", kind="derived")} == {"derived"}
    with pytest.raises(C.MappingError):
        C.read_quote_file(str(f), mapping(CSV_MAP), "L1", kind="provider")
    big = tmp_path / "big.csv"
    big.write_bytes(b"x" * (C.MAX_BYTES + 10))
    with pytest.raises(ValueError):
        C.read_quote_file(str(big), mapping(CSV_MAP), "L1")


# ── the provider behind the registry ─────────────────────────────────────────

@pytest.fixture
def cfg(tmp_path, monkeypatch):
    path = tmp_path / "custom.json"
    path.write_text(json.dumps({"sources": [CSV_MAP, JSON_MAP, {**CSV_MAP, "name": "evil", "url": "https://evil.example.net/{symbol}"}]}))
    monkeypatch.setenv("FINANCE_PRICE_CUSTOM_CONFIG_FILE", str(path))
    monkeypatch.setenv("FINANCE_PRICE_CUSTOM_ALLOWED_HOSTS", "quotes.example.org")
    return path


def test_load_keeps_only_valid_sources_with_a_listed_host(cfg):
    ids = [p.id for p in C.load_custom_providers()]
    assert ids == ["custom_mine", "custom_js"]


def test_no_config_means_no_custom_provider(monkeypatch):
    monkeypatch.delenv("FINANCE_PRICE_CUSTOM_CONFIG_FILE", raising=False)
    assert C.load_custom_providers() == []
    monkeypatch.setenv("FINANCE_PRICE_CUSTOM_CONFIG_FILE", "/nonexistent/file.json")
    assert C.load_custom_providers() == []


def test_host_joins_the_allow_list_only_when_the_source_is_registered(cfg):
    assert not core.host_allowed("quotes.example.org")
    R.build_registry(MemoryMarketLedger())
    assert core.host_allowed("quotes.example.org") and not core.host_allowed("evil.example.net")


def test_the_provider_is_asked_only_when_chosen_and_fetches_with_the_mapping(cfg):
    net = Net().reply(ok(fx("custom_prices.csv")))
    install(net)
    reg = R.build_registry(MemoryMarketLedger())
    lst = R.Listing("L1", "ZZTEST", R.EQUITY, currency="EUR")
    assert "custom_mine" not in reg.plan(lst, historical=True)                  # explicit only
    reg.settings.preferred_instrument["L1"] = "custom_mine"
    assert reg.plan(lst, historical=True)[0] == "custom_mine"
    res = run(reg.range(lst, D1, D2))
    assert res.provider == "custom_mine" and [p.close for p in res.points] == [Decimal("1200.00"), Decimal("1234.50")]
    req = net.requests[0]
    assert req.url.host == "quotes.example.org" and req.url.path == "/ZZTEST.csv"
    assert req.url.params["from"] == "2026-12-01" and req.url.params["to"] == "2026-12-31"


def test_a_host_not_on_the_allow_list_is_unreachable_even_if_forced(cfg):
    m = mapping({**CSV_MAP, "url": "https://quotes.example.org/{symbol}"})
    p = C.CustomQuoteProvider(m)                                      # NOT opened: its host was never added
    install(Net().reply(ok("x")))
    with pytest.raises(core.MarketError):
        run(p.quote_range(R.Listing("L", "ZZ", R.EQUITY), D1, D2))


def test_header_comes_from_a_key_file_and_never_leaks(tmp_path):
    m = mapping({**CSV_MAP, "header": {"name": "X-Api-Key", "key_file": key_file(tmp_path)}})
    p = C.CustomQuoteProvider(m)
    p.open_hosts()
    net = Net().reply(ok(fx("custom_prices.csv")))
    h = install(net)
    run(p.quote_range(R.Listing("L", "ZZ", R.EQUITY), D1, D2))
    assert net.requests[0].headers["x-api-key"] == KEY and KEY not in str(net.requests[0].url)
    assert all(KEY not in repr(s) for s in h.sent) and p.secret_values() == (KEY,)
    missing = C.CustomQuoteProvider(mapping({**CSV_MAP, "header": {"name": "X-Api-Key", "key_file": str(tmp_path / "gone")}}))
    missing.open_hosts()
    with pytest.raises(core.NotConfigured) as e:
        run(missing.quote_range(R.Listing("L", "ZZ", R.EQUITY), D1, D2))
    assert KEY not in str(e.value)


def test_oversized_answer_is_cut_off_while_reading(tmp_path):
    p = C.CustomQuoteProvider(mapping(CSV_MAP))
    p.open_hosts()
    install(Net().reply(ok("x" * (C.MAX_BYTES + 1000))))
    with pytest.raises(core.ProviderUnavailable):
        run(p.quote_range(R.Listing("L", "ZZ", R.EQUITY), D1, D2))


def test_malformed_answer_is_a_penalty_and_is_not_cached():
    p = C.CustomQuoteProvider(mapping(JSON_MAP))
    p.open_hosts()
    net = Net().reply(ok('{"data": {"prices": "x"}}'), ok(fx("custom_prices.json")))
    install(net)
    lst = R.Listing("L", "ZZ", R.EQUITY)
    with pytest.raises(R.FailoverPenalty):
        run(p.quote_range(lst, D1, D2))
    assert len(run(p.quote_range(lst, D1, D2))) == 2 and len(net.requests) == 2


def test_symbol_is_url_encoded_and_validated():
    p = C.CustomQuoteProvider(mapping(JSON_MAP))
    p.open_hosts()
    install(Net().reply(ok(fx("custom_prices.json"))))
    with pytest.raises(R.Terminal):
        run(p.quote_range(R.Listing("L", "../../etc", R.EQUITY), D1, D2))
    with pytest.raises(R.Terminal):
        run(p.quote_range(R.Listing("L", "A&b=c", R.EQUITY), D1, D2))


def test_a_huge_csv_field_is_malformed_not_an_escaping_exception():
    text = "Date;Close\n01/12/2026;" + "9" * 200_000 + "\n"
    with pytest.raises(ValueError):
        C.parse_quotes(text, mapping(CSV_MAP), "L")


def test_the_registry_never_raises_even_for_a_provider_bug(clean=None):
    class Bug(R.QuoteProvider):
        id, label = "bug", "bug"
        capabilities = R.Capabilities(frozenset({R.EQUITY}))

        async def quote_range(self, listing, start, end):
            raise csv_error()

    import csv

    def csv_error():
        return csv.Error("field larger than field limit (131072)")

    install(Net())
    res = run(R.Registry([Bug()], resolver=R.SymbolResolver({})).range(R.Listing("L", "ZZ", R.EQUITY), D1, D2))
    assert res.status == "missing" and res.attempts[0].outcome == "failed"
