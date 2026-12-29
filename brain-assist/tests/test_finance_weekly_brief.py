# SPDX-License-Identifier: MPL-2.0
"""The weekly portfolio brief (`finance-weekly` job): flag, schedule, idempotency, privacy and the no-advice rules.
Invented instruments only (Nova, Luna); every external call is replaced."""
import json
from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from assist import brain, jobs, notify, websearch
from assist.errors import ApiError
from assist import finance as finance_area, finance_weekly_brief as wb

TZ = ZoneInfo("UTC")
SUNDAY_EVENING = datetime(2026, 12, 27, 19, 30, tzinfo=TZ)     # 2026-12-27 is a Sunday


def _nw(period, ab, ra):
    return {"meta": {"provider": "native", "as_of": "2026-12-27", "currency": "EUR"},
            "totals": [{"view": "net", "value": 120000.0}], "change_abs": ab, "change_ratio": ra,
            "contributions_in_period": 0, "stale": [{"label": "Old manual asset", "days": 12}]}


ROUTES = {
    "net-worth": lambda p: _nw(p["period"], {"7D": 1200.0, "1M": 2500.0, "YTD": 9000.0}[p["period"]], {"7D": 0.01, "1M": 0.021, "YTD": 0.08}[p["period"]]),
    "movers": lambda p: {"best": [{"symbol": "NOVA", "name": "Nova World ETF", "value": 40000, "change_abs": 700, "change_ratio": 0.018}],
                         "worst": [{"symbol": "LUNA", "name": "Luna Bond 2031", "value": 5000, "change_abs": -50, "change_ratio": -0.01}]},
    "allocation": lambda p: {"slices": {"currency": [{"key": "EUR", "label": "EUR", "ratio": 0.4}, {"key": "USD", "label": "USD", "ratio": 0.6}],
                                         "region": [{"key": "us", "label": "USA", "ratio": 0.7}, {"key": "eu", "label": "Europe", "ratio": 0.3}],
                                         "class": [{"key": "etf", "label": "ETF", "ratio": 0.9}]}[p["dimension"]]},
    "accounts": lambda p: {"accounts": [{"id": "inv1", "kind": "investment", "value": 90000.0, "active": True},
                                        {"id": "b1", "kind": "bank", "value": 1000.0}]},
    "attention": lambda p: {"cards": [{"kind": "stale_prices", "severity": "warn", "title": "Stale prices", "detail": ""}]},
    "accounts/inv1/investment": lambda p: {"positions": [{"symbol": "NOVA", "name": "Nova World ETF", "value": 70000.0, "currency": "USD"},
                                                          {"symbol": "LUNA", "name": "Luna Bond 2031", "value": 20000.0, "currency": "EUR"}],
                                           "dividends": [{"date": "2026-12-20", "symbol": "NOVA", "amount": 30.0}],
                                           "movements": [{"date": "2026-12-15", "type": "INTEREST", "symbol": "LUNA", "amount": 50.0}]},
}


class FakeClient:
    async def get(self, url, headers=None, timeout=None):
        from urllib.parse import parse_qsl, urlsplit
        u = urlsplit(url)
        path = u.path.split("/app/view/v1/")[1]
        body = ROUTES[path](dict(parse_qsl(u.query)))
        return SimpleNamespace(status_code=200, json=lambda: body)


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("FINANCE_WEEKLY_BRIEF", "1")
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    monkeypatch.setenv("FINANCE_WEEKLY_BRIEF_USERS", "erin")
    monkeypatch.setenv("FINANCE_WEEKLY_BRIEF_STATE", str(tmp_path / "state.json"))
    monkeypatch.setenv("FINANCE_WEEKLY_BRIEF_MACRO_QUERIES", "central bank rates this week")
    rec = SimpleNamespace(queries=[], docs=[], notes=[], llm=[], now=SUNDAY_EVENING)

    async def view_target(uid):
        return "http://fin/app/view/v1", {}

    async def search(q, **kw):
        rec.queries.append(q)
        return SimpleNamespace(results=[{"title": f"Story about {q}", "url": f"https://news.example.org/{len(rec.queries)}",
                                         "content": "A short snippet."}], fetched_at=1798000000)

    async def chat(job, model, messages, max_tokens, **kw):
        rec.llm.append((job, messages))
        items = [{"source": "S1", "positions": [0], "impact": "high", "direction": "negative", "fact": "Nova fund cuts a fee.",
                  "why": "Potrebbe ridurre i costi."},
                 {"source": "S2", "positions": [1], "impact": "low", "direction": "unclear", "fact": "Luna issuer reports.",
                  "why": "You should sell Luna now."},
                 {"source": "S99", "positions": [0], "impact": "high", "direction": "positive", "fact": "unknown source", "why": "x"}]
        return {"message": {"content": json.dumps({"items": items})}}

    async def enqueue(payload):
        rec.docs.append(payload)
        return {}

    async def send(uid, payload, **kw):
        rec.notes.append((uid, payload, kw))
        return SimpleNamespace(delivered=True)

    monkeypatch.setattr(finance_area, "view_target", view_target)
    monkeypatch.setattr(wb.http, "client", lambda: FakeClient())
    monkeypatch.setattr(websearch, "search", search)
    monkeypatch.setattr(wb.job_models, "chat", chat)
    monkeypatch.setattr(brain, "documents_enqueue", enqueue)
    monkeypatch.setattr(notify, "notify", send)
    monkeypatch.setattr(wb, "_now", lambda: rec.now)
    monkeypatch.setattr(wb, "person_language", lambda uid=None: "it")
    return rec


@pytest.mark.asyncio
async def test_off_by_default(env, monkeypatch):
    monkeypatch.delenv("FINANCE_WEEKLY_BRIEF")
    r = await wb.job_finance_weekly({})
    assert r["status"] == "ok" and "off" in r["detail"]
    assert not env.queries and not env.docs and not env.notes


@pytest.mark.asyncio
async def test_not_due_on_a_tuesday_and_after_the_grace(env):
    env.now = datetime(2026, 12, 29, 10, 0, tzinfo=TZ)
    assert (await wb.job_finance_weekly({}))["detail"] == "not due"
    env.now = datetime(2026, 12, 27, 18, 59, tzinfo=TZ)        # before 19:00 the slot is last week's: 7 days late
    assert (await wb.job_finance_weekly({}))["detail"] == "not due"
    assert not env.docs


@pytest.mark.asyncio
async def test_due_sends_page_and_one_notification_then_is_idempotent(env):
    r = await wb.job_finance_weekly({})
    assert r["status"] == "ok" and r["delivered"] == 1
    assert len(env.docs) == 1 and env.docs[0]["doc_id"] == "finance-week-2026-W52" and env.docs[0]["user_id"] == "erin"
    page = env.docs[0]["text"]
    assert "In breve" in page and "Valutazione del modello (ipotesi)" in page and "Non disponibili" in page
    assert "https://news.example.org/1" in page and "S99" not in page and "unknown source" not in page
    assert "pesa il" in page          # Nova is 78% of the positions: the concentration risk is raised
    note = env.notes[0]
    assert note[0] == "erin" and note[2]["category"] == "job"
    assert "€" not in note[1]["body"] and "120" not in note[1]["body"]        # percentages and counts only
    # second run in the same week: nothing more
    again = await wb.job_finance_weekly({})
    assert len(env.docs) == 1 and len(env.notes) == 1 and "already sent" in again["detail"]


@pytest.mark.asyncio
async def test_undelivered_notification_is_retried_without_rewriting_the_page(env, monkeypatch):
    calls = []

    async def send(uid, payload, **kw):
        calls.append(1)
        return SimpleNamespace(delivered=len(calls) > 1)

    monkeypatch.setattr(notify, "notify", send)
    assert (await wb.job_finance_weekly({}))["status"] == "undelivered"
    assert (await wb.job_finance_weekly({}))["status"] == "ok"
    assert len(env.docs) == 1 and len(calls) == 2


@pytest.mark.asyncio
async def test_queries_carry_names_only_and_the_model_sees_no_amounts(env):
    await wb.job_finance_weekly({})
    assert env.queries[:2] == ["Nova World ETF news", "Luna Bond 2031 news"]
    assert env.queries[2] == "central bank rates this week"
    sent = json.dumps(env.llm[0][1])
    for secret in ("70000", "20000", "120000", "1200", "0.77"):
        assert secret not in sent
    assert env.llm[0][0] == "finance_brief"


@pytest.mark.asyncio
async def test_advice_wording_is_removed(env):
    await wb.job_finance_weekly({})
    page = env.docs[0]["text"]
    assert "should sell" not in page and "Da valutare" in page


@pytest.mark.asyncio
async def test_search_down_still_delivers_the_figures(env, monkeypatch):
    async def boom(q, **kw):
        raise websearch.SearchError("no_key", "")

    monkeypatch.setattr(websearch, "search", boom)
    r = await wb.job_finance_weekly({})
    assert r["status"] == "ok"
    assert "ricerca non disponibile" in env.docs[0]["text"] and "Patrimonio" in env.docs[0]["text"]
    assert not env.llm


@pytest.mark.asyncio
async def test_model_down_lists_the_news_unrated(env, monkeypatch):
    async def down(*a, **kw):
        raise ApiError(502, "llm.down", "x")

    monkeypatch.setattr(wb.job_models, "chat", down)
    assert (await wb.job_finance_weekly({}))["status"] == "ok"
    page = env.docs[0]["text"]
    assert "non valutata" in page and "Valutazione del modello" not in page


@pytest.mark.asyncio
async def test_net_worth_unreadable_is_an_error_not_silence(env, monkeypatch):
    async def view_target(uid):
        raise ApiError(501, "finance.unavailable", "x")

    monkeypatch.setattr(finance_area, "view_target", view_target)
    r = await wb.job_finance_weekly({})
    assert r["status"] == "error" and not env.docs and not env.notes


@pytest.mark.asyncio
async def test_dry_run_writes_nothing_and_first_week_of_month_adds_the_month(env):
    env.now = datetime(2026, 12, 6, 19, 30, tzinfo=TZ)          # Sunday 6 December: first brief of the month
    r = await wb.job_finance_weekly({"dry_run": True})
    assert r["users"]["erin"]["status"] == "dry_run" and "Riepilogo del mese" in r["users"]["erin"]["text"]
    assert not env.docs and not env.notes and not wb._load_state()


def test_risks_thresholds_and_missing_data():
    d = {"currency": "EUR", "positions": [{"symbol": "N", "name": "Nova", "weight": 0.3}], "alloc": {}, "accounts": [
        {"kind": "bank", "value": 10.0}, {"kind": "investment", "value": 990.0}], "periods": {"7D": {"change_ratio": -0.05, "stale": []}},
        "attention": []}
    kinds = [r["kind"] for r in wb.risks(d)]
    assert kinds == ["concentration", "liquidity", "performance"]


def test_job_is_registered_and_private():
    from brain_core import job_models as spec
    assert "finance-weekly" in jobs.JOBS
    assert spec.BY_ID["finance_brief"].data == "private"
