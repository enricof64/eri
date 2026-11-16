"""Event funnel (SPEC §226): phase 0 (today's behaviour pinned on the design's
golden set, schema migration, news gate, «day N» for a standing failure).
Fake LLM, fake notifications, no network."""
import asyncio
import sqlite3
import time

import pytest

import funnel_fixtures as fx
from assist import llm, notify
from assist.news import poll as news_poll
from assist.proactive import engine, prefs, rules, store
from test_proactive import LLM, Sent, U, at, put  # noqa: F401  (helpers shared with the §164 suite)
from test_proactive import env as proactive_env  # noqa: F401  (fixture, re-exported below)


@pytest.fixture()
def env(proactive_env):  # noqa: F811
    return proactive_env


# ── flags off = today's behaviour, pinned on the design's golden set ───────

def _run_rules(prefs_):
    ds = fx.dataset()
    out = []
    for i in range(len(ds.MAILS)):
        v, rule, _ = rules.mail(fx.mail_headers(i), prefs_, own=fx.OWN)
        out.append((f"m{i}", v, rule))
    for j in range(len(ds.INFRA)):
        d = rules.infra(fx.infra_payload(j), prefs_)
        out.append((f"i{j}", d["verdict"], d["rule"]))
    return out


def test_stage0_matches_the_design_measurements():
    exp = fx.stage0_expected()
    for name, p in (("with_keywords", fx.PREFS), ("no_keywords", {**fx.PREFS, "important_keywords": []})):
        got = _run_rules(p)
        want = [(x["id"], x["verdict"], x["rule"]) for x in exp[name]]
        assert got == want, name


def test_stage0_urgent_recall_is_the_documented_one():
    ds = fx.dataset()
    labels = [m[0] for m in ds.MAILS] + [x[0] for x in ds.INFRA]
    for p, want in ((fx.PREFS, 25), ({**fx.PREFS, "important_keywords": []}, 22)):
        ok = sum(1 for (lab, (_, v, _r)) in zip(labels, _run_rules(p))
                 if lab == "U" and v not in ("drop", "digest", "resolve"))
        assert (ok, labels.count("U")) == (want, 27)


# ── the store: an old file is migrated, not replaced ────────────────────────

def test_old_schema_file_gets_the_new_columns(tmp_path, monkeypatch):
    path = tmp_path / "old.sqlite"
    c = sqlite3.connect(path)
    c.executescript("""CREATE TABLE events (id TEXT PRIMARY KEY, user_id TEXT NOT NULL, source TEXT NOT NULL,
        key TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL DEFAULT '', data TEXT NOT NULL DEFAULT '{}',
        severity TEXT NOT NULL DEFAULT 'info', status TEXT NOT NULL, rule TEXT NOT NULL DEFAULT '',
        count INTEGER NOT NULL DEFAULT 1, created REAL NOT NULL, updated REAL NOT NULL, due REAL NOT NULL,
        outcome TEXT NOT NULL DEFAULT '', action TEXT, notified INTEGER NOT NULL DEFAULT 0, digested REAL);
        INSERT INTO events (id,user_id,source,key,title,status,created,updated,due)
        VALUES ('old','u','infra','k','t','queued',1,1,1);""")
    c.commit()
    c.close()
    monkeypatch.setenv("PROACTIVE_STORE", str(path))
    store._READY.clear()
    old = store.get("old")
    assert old["shadow"] == 0 and old["why"] == {} and old["feedback"] == ""
    ev, _ = store.ingest("u", "mail", "k2", "t", "", status="shadow", shadow=True, verdict="batch",
                         why={"x": 1}, sender_class="person")
    assert store.get(ev["id"])["why"] == {"x": 1} and store.get(ev["id"])["shadow"] == 1
    store._READY.clear()
    assert store.get("old")["title"] == "t"          # a second open does not fail on existing columns


# ── the news classifier yields to a person ──────────────────────────────────

def _news_setup(monkeypatch, busy_until):
    calls = []
    monkeypatch.setattr(news_poll.store, "unclassified",
                        lambda uid, n: [{"item_id": i, "title": "t", "excerpt": ""} for i in range(3)])

    async def ctx(uid):
        return {"name": "n", "interests": [], "liked": [], "disliked": []}

    async def classify(chunk, **kw):
        calls.append(len(chunk))
        return {}

    monkeypatch.setattr(news_poll, "_context", ctx)
    monkeypatch.setattr(news_poll.rank, "classify", classify)
    monkeypatch.setattr(news_poll.prefs, "model_rules", lambda p: None)

    async def group(uid, done):
        return None
    monkeypatch.setattr(news_poll, "_group", group)
    state = {"n": 0}

    def busy():
        state["n"] += 1
        return state["n"] <= busy_until

    async def nosleep(_):
        return None
    monkeypatch.setattr(llm, "interactive_busy", busy)
    monkeypatch.setattr(news_poll.asyncio, "sleep", nosleep)
    return calls


def test_news_classifier_waits_for_a_person_then_runs(monkeypatch):
    calls = _news_setup(monkeypatch, busy_until=3)
    asyncio.run(news_poll.classify_pending("u", {"sections": ["a"], "subtopics": None}))
    assert calls, "after the person's turn the batch ran"


def test_news_classifier_leaves_the_rest_when_the_budget_runs_out_busy(monkeypatch):
    calls = _news_setup(monkeypatch, busy_until=10 ** 9)
    monkeypatch.setenv("NEWS_POLL_BUDGET_S", "0")
    asyncio.run(news_poll.classify_pending("u", {"sections": ["a"], "subtopics": None}))
    assert calls == []


def test_news_gate_can_be_turned_off(monkeypatch):
    calls = _news_setup(monkeypatch, busy_until=10 ** 9)
    monkeypatch.setenv("NEWS_YIELD_TO_INTERACTIVE", "0")
    asyncio.run(news_poll.classify_pending("u", {"sections": ["a"], "subtopics": None}))
    assert calls


# ── a standing failure: «giorno N», one diagnosis ───────────────────────────

def _daily(day):
    return {"name": "nightly-backup", "status": "failed", "source": "cron", "output": "disk full on /mnt/x"}


def _three_days(env):
    fake_llm, sent = env
    for d in (10, 11, 12):
        engine.ingest_infra(_daily(d), now=at(9, 10, day=d) + d * 0)
        asyncio.run(engine.stage2(U, prefs.get(U), at(9, 20, day=d)))
    return fake_llm, sent


def test_daily_failure_default_is_one_diagnosis_per_day(env):
    put()
    fake_llm, sent = _three_days(env)
    assert len([c for c in fake_llm.calls if c[0] == "infra"]) == 3 and len(sent.items) == 3


def test_daily_failure_with_dedup_is_one_call_and_three_pushes(env):
    put(infra_daily_dedup=True)
    fake_llm, sent = _three_days(env)
    assert len([c for c in fake_llm.calls if c[0] == "infra"]) == 1
    assert len(sent.items) == 3
    assert "giorno" not in sent.items[0]["title"] and "Causa probabile" in sent.items[0]["body"]
    assert sent.items[1]["title"].endswith("(giorno 2)") and sent.items[2]["title"].endswith("(giorno 3)")
    assert "Causa probabile" in sent.items[2]["body"]


def test_failure_every_eight_hours_is_one_push_per_day_and_day_is_calendar_days(env):
    put(infra_daily_dedup=True)
    fake_llm, sent = env
    for day in (10, 11):
        for hour in (9, 17, 20):
            engine.ingest_infra(_daily(day), now=at(hour, 10, day=day))
            asyncio.run(engine.stage2(U, prefs.get(U), at(hour, 20, day=day)))
    assert len([c for c in fake_llm.calls if c[0] == "infra"]) == 1
    assert len(sent.items) == 2 and sent.items[1]["title"].endswith("(giorno 2)")


def test_standing_failure_with_changed_text_is_looked_at_again(env):
    put(infra_daily_dedup=True)
    fake_llm, sent = env
    engine.ingest_infra(_daily(10), now=at(9, 10, day=10))
    asyncio.run(engine.stage2(U, prefs.get(U), at(9, 20, day=10)))
    engine.ingest_infra({**_daily(11), "output": "permission denied on the repository"}, now=at(9, 10, day=11))
    asyncio.run(engine.stage2(U, prefs.get(U), at(9, 20, day=11)))
    assert len([c for c in fake_llm.calls if c[0] == "infra"]) == 2


def test_standing_failure_gap_longer_than_the_window_starts_over(env):
    put(infra_daily_dedup=True)
    fake_llm, sent = env
    engine.ingest_infra(_daily(10), now=at(9, 10, day=10))
    asyncio.run(engine.stage2(U, prefs.get(U), at(9, 20, day=10)))
    engine.ingest_infra(_daily(13), now=at(9, 10, day=13))
    asyncio.run(engine.stage2(U, prefs.get(U), at(9, 20, day=13)))
    assert len([c for c in fake_llm.calls if c[0] == "infra"]) == 2


def test_dedup_is_an_owner_infra_setting_defaulting_off():
    assert prefs.DEFAULTS["infra_daily_dedup"] is False


def test_engine_docstring_states_the_real_default():
    assert prefs.DEFAULTS["batch_minutes"] == 120
    assert "default 120" in engine.__doc__ and "default 60" not in engine.__doc__
    assert time  # (module used by helpers)
