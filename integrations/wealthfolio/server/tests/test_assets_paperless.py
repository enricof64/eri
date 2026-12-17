# SPDX-License-Identifier: MPL-2.0
"""SPEC 922.7: the Paperless adapter of the DocumentReader. Fake HTTP only; ids, titles and amounts are invented."""
import httpx
from assets_support import run

from finance_agent.assets import paperless as P


def reader(handler):
    return P.PaperlessReader("http://paperless.test/", "tok", transport=httpx.MockTransport(handler))


def ok(req):
    if req.url.path == "/api/custom_fields/":
        return httpx.Response(200, json={"results": [{"id": 5, "name": "amount"}, {"id": 6, "name": "due_date"}, {"id": 7, "name": "other"}]})
    ids = req.url.params["id__in"].split(",")
    rows = [{"id": int(i), "title": f"Doc {i}", "created": "2026-09-01T10:00:00Z", "tags": [1, 2], "custom_fields": [{"field": 5, "value": "EUR12.30"}, {"field": 6, "value": "2026-09-30"}, {"field": 7, "value": "x"}]}
            for i in ids if i != "99"]
    return httpx.Response(200, json={"results": rows})


def test_reads_title_dates_tags_amount_and_due_date_and_nothing_else():
    got = run(reader(ok).refs(["paperless:1", "paperless:99", "paperless:3", "paperless:3", "nope", "paperless:x"]))
    assert sorted(got) == ["paperless:1", "paperless:3"]
    d = got["paperless:1"]
    assert (d.title, str(d.day), d.amount, str(d.due_date), d.tags) == ("Doc 1", "2026-09-01", 12.3, "2026-09-30", ("1", "2")) and run(reader(ok).refs([])) == {}


def test_only_metadata_endpoints_are_ever_called_and_the_token_goes_in_the_header_only():
    seen = []

    def spy(req):
        seen.append((req.url.path, req.headers["authorization"], str(req.url)))
        return ok(req)
    run(reader(spy).refs(["paperless:1"]))
    assert {p for p, _, _ in seen} == {"/api/custom_fields/", "/api/documents/"}
    assert all(h == "Token tok" and "tok" not in u for _, h, u in seen)


def test_any_failure_is_no_reference_and_never_raises_or_leaks():
    for h in (lambda r: httpx.Response(500), lambda r: httpx.Response(200, text="not json"), lambda r: httpx.Response(200, json={"results": "x"}),
              lambda r: (_ for _ in ()).throw(httpx.ConnectError("boom http://paperless.test tok"))):
        assert run(reader(h).refs(["paperless:1"])) == {}


def test_money_formats_and_off_by_default(tmp_path, monkeypatch):
    assert [P._amount(v) for v in ("EUR80.00", "80", 3, "-5.5", "abc", None, True)] == [80.0, 80.0, 3.0, -5.5, None, None, None]
    for k in ("FINANCE_ASSETS_PAPERLESS_URL", "FINANCE_ASSETS_PAPERLESS_TOKEN_FILE"):
        monkeypatch.delenv(k, raising=False)
    assert P.from_env() is None
    monkeypatch.setenv("FINANCE_ASSETS_PAPERLESS_URL", "http://paperless.test")
    assert P.from_env() is None                                              # a URL alone is not an opt-in
    monkeypatch.setenv("FINANCE_ASSETS_PAPERLESS_TOKEN_FILE", str(tmp_path / "missing"))
    assert P.from_env() is None
