# SPDX-License-Identifier: MPL-2.0
"""Roadmap C3, proactivity about people: settings, the job end to end, dismiss and snooze, who may do what, what is written down and
what is logged. Invented people; fake LLM, fake signals, fake notifications, no network."""
import json
import logging
import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
import pytest

from assist import http, internal, notify, push
from assist.people_proactive import runner, store
from conftest import bearer

TZ = ZoneInfo("Europe/Paris")
H = {"Authorization": "Bearer int-tok"}
TOK = "sbmcp_erin"
CANARY_TEXT = "send Dora the lemon-tree cuttings"
CANARY_NAME = "Dora Zanzibar"
DRAFT = "Ciao Dora, ci sentiamo presto?"
JOB = "/v1/internal/jobs/people-proactive"


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch, fake):
    monkeypatch.setenv("PUSH_STORE", str(tmp_path / "push.json"))
    monkeypatch.setenv("NOTIFY_PREFS_STORE", str(tmp_path / "prefs.json"))
    monkeypatch.setenv("JOBS_STATE", str(tmp_path / "jobs.json"))
    monkeypatch.setenv("PEOPLE_PROACTIVE_STORE", str(tmp_path / "people.sqlite"))
    monkeypatch.setenv("NOTIFY_INBOX_STORE", str(tmp_path / "notifications.sqlite"))
    monkeypatch.setenv("NTFY_PUSH_TOKEN", "tk_test")
    monkeypatch.setenv("INTERNAL_TOKEN", "int-tok")
    store.reset()
    push.reset()
    notify.reset_stats()
    internal.reset_state()
    (tmp_path / "push.json").write_text(json.dumps({"version": 1, "registrations": [
        {"user_id": "erin", "device_id": "d-erin", "instance": "", "endpoint": "https://ntfy.example.com/upErin1?up=1",
         "updated": 1, "created": 1}]}))
    fake.add_token(TOK, "erin", ["erin", "family"], name="phone")
    fake.add_token("sbmcp_cleo", "cleo", ["cleo", "family"], name="phone2")
    yield
    push.reset()


class World:
    """The signals the fake eri-brain-api returns, and the notifications that left."""

    def __init__(self, fake):
        self.fake, self.signal_calls, self.sent = fake, [], []
        self.people = []
        fake.routes["POST mem0/v1/people/signals"] = self._signals
        fake.routes["POST ntfy.example.com/upErin1"] = lambda r: (self.sent.append(json.loads(r.content)), httpx.Response(200))[1]
        fake.routes["GET mem0/v1/crm/contacts/5"] = lambda r: httpx.Response(
            200, json={"contact": {"complete_name": CANARY_NAME, "description": "likes lemon trees"}})

    def _signals(self, req):
        body = json.loads(req.content)
        self.signal_calls.append(body)
        return httpx.Response(200, json={"user_id": "erin", "today": body["today"],
                                         "people": [p for p in self.people if p["id"] in body["people"]]})


def person(i, **k):
    d = {"id": i, "name": f"Person {i}", "days_since": None, "birthday_in": None, "commitments": []}
    d.update(k)
    return d


@pytest.fixture
def world(fake):
    return World(fake)


def at(h, day=23, m=0):
    return datetime(2026, 12, day, h, m, tzinfo=TZ)


def set_prefs(client, **kw):
    r = client.put("/v1/people-proactive/prefs", json=kw, headers=bearer(TOK))
    assert r.status_code == 200, r.text
    return r.json()


def go(client, monkeypatch, when, **params):
    monkeypatch.setattr(runner, "local_now", lambda tz=None: when)
    r = client.post(JOB, json=params or {}, headers=H)
    assert r.status_code == 200, r.text
    return r.json()


# ── settings ────────────────────────────────────────────────────────────────

def test_everything_is_off_until_a_person_turns_it_on(client):
    d = client.get("/v1/people-proactive/prefs", headers=bearer(TOK)).json()
    assert d["enabled"] is False and d["people"] == {}
    assert d["quiet_start"] == "21:00" and d["quiet_end"] == "08:00" and d["max_per_day"] == 2


def test_settings_validation(client):
    def put(**kw):
        return client.put("/v1/people-proactive/prefs", json=kw, headers=bearer(TOK))
    assert put(max_per_day=3).status_code == 422                      # no setting raises the ceiling
    assert put(max_per_day=0).status_code == 422
    assert put(quiet_start="9pm").status_code == 422
    assert put(people={"abc": {}}).status_code == 422
    assert put(people={"5": {"cadence_days": 3}}).status_code == 422
    assert put(people={"5": {"kinds": ["spam"]}}).status_code == 422
    assert put(enabled="yes").status_code == 422
    assert put(unknown=1).status_code == 422
    ok = put(enabled=True, people={"5": {"cadence_days": 45, "kinds": ["silence"]}, "6": {}})
    assert ok.status_code == 200 and ok.json()["people"]["5"] == {"cadence_days": 45, "kinds": ["silence"]}
    assert ok.json()["people"]["6"] == {"cadence_days": 60, "kinds": ["birthday", "commitment", "silence"]}
    assert put(people={"5": None}).json()["people"].keys() == {"6"}   # removing a person opts them out


def test_only_a_person_can_use_the_routes(client):
    svc = bearer("master")
    fake_tok = client.get("/v1/people-proactive/prefs", headers=svc)
    assert fake_tok.status_code in (401, 403)
    assert client.get("/v1/people-proactive/prefs").status_code == 401


# ── the job ─────────────────────────────────────────────────────────────────

def test_job_off_does_nothing_and_asks_nobody(client, fake, world, monkeypatch):
    d = go(client, monkeypatch, at(10))
    assert d["delivered"] == 0 and not world.signal_calls and not world.sent
    assert all("people/signals" not in p for p in fake.paths())


def test_no_contact_opted_in_asks_nobody(client, fake, world, monkeypatch):
    set_prefs(client, enabled=True)
    d = go(client, monkeypatch, at(10))
    assert d["users"]["erin"]["people"] == 0 and not world.signal_calls and fake.llm_requests == []


@pytest.mark.parametrize("hour,minute", [(21, 0), (23, 30), (0, 30), (7, 59)])
def test_quiet_hours_hold_everything_without_reading_anything(client, fake, world, monkeypatch, hour, minute):
    set_prefs(client, enabled=True, people={"5": {}})
    world.people = [person(5, days_since=200)]
    d = go(client, monkeypatch, at(hour, 24 if hour < 8 else 23, minute))
    assert d["users"]["erin"] == {"status": "held", "reason": "quiet", "sent": 0}
    assert not world.signal_calls and fake.llm_requests == [] and not world.sent


def test_a_proposal_is_a_draft_nothing_is_sent_and_it_waits_for_the_morning(client, fake, world, monkeypatch):
    set_prefs(client, enabled=True, people={"5": {"cadence_days": 30}})
    world.people = [person(5, name=CANARY_NAME, days_since=75, commitments=[{"id": 3, "text": CANARY_TEXT, "due": "2026-12-24"}])]
    fake.llm_reply(DRAFT)
    assert go(client, monkeypatch, at(22))["users"]["erin"]["status"] == "held"        # the evening: held, not dropped
    assert world.sent == []
    fake.llm_reply(DRAFT)
    d = go(client, monkeypatch, at(8, 24))                                                # the window opens: it comes out
    assert d["delivered"] == 1
    assert len(world.sent) == 1 and len(fake.llm_requests) == 1 and "tools" not in fake.llm_requests[0]
    n = world.sent[0]
    assert CANARY_TEXT in n["body"] and DRAFT in n["body"]                                # the commitment outranks the silence
    assert "Dora" in n["title"] or "Person" in n["title"] or n["title"]
    # the only requests that left: the signals, the card, the model, the push, the user registry. Nobody was written to.
    allowed = {"POST mem0/v1/people/signals", "GET mem0/v1/crm/contacts/5", "POST llm/v1/chat/completions",
               "POST ntfy.example.com/upErin1", "GET mem0/v1/users/",
               "POST mem0/v1/mcp-tokens/verify", "GET mem0/v1/internal/settings/context", "GET mem0/v1/internal/users/stamp"}
    assert set(fake.paths()) <= allowed, set(fake.paths()) - allowed
    assert not any(r.method in ("DELETE", "PATCH", "PUT") for r in fake.calls)
    assert world.signal_calls[-1]["user_id"] == "erin" and world.signal_calls[-1]["people"] == [5]


def test_two_a_day_for_everything_together_and_one_per_person(client, fake, world, monkeypatch):
    set_prefs(client, enabled=True, people={"5": {}, "6": {}, "7": {}})
    world.people = [person(5, days_since=300, birthday_in=2), person(6, days_since=200), person(7, days_since=100)]
    for _ in range(3):
        fake.llm_reply(DRAFT)
    d = go(client, monkeypatch, at(10))
    assert d["delivered"] == 2 and len(fake.llm_requests) == 2                            # the model is asked for what survives the cap only
    assert go(client, monkeypatch, at(11))["users"]["erin"] == {"status": "held", "reason": "ceiling", "sent": 0}
    assert len(world.sent) == 2
    kinds = [r["kind"] for r in store.recent("erin")]
    assert sorted(kinds) == ["birthday", "silence"]                                       # person 5: the birthday, not also the silence


def test_the_same_thing_is_not_proposed_again_and_a_dismissal_is_remembered(client, fake, world, monkeypatch):
    set_prefs(client, enabled=True, people={"6": {"cadence_days": 30}})
    world.people = [person(6, days_since=90)]
    fake.llm_reply(DRAFT)
    assert go(client, monkeypatch, at(10))["delivered"] == 1
    assert go(client, monkeypatch, at(10, 24))["delivered"] == 0                          # next day: still quiet (a cooldown)
    assert go(client, monkeypatch, at(10, 28))["delivered"] == 0
    pid = store.recent("erin")[0]["id"]
    r = client.post(f"/v1/people-proactive/proposals/{pid}/dismiss", headers=bearer(TOK))
    assert r.status_code == 200 and r.json()["state"] == "dismissed"
    fake.llm_reply(DRAFT)
    d = go(client, monkeypatch, datetime(2027, 1, 20, 10, tzinfo=TZ))                     # 28 days after the first: the cooldown is over, the dismissal is not
    assert d["delivered"] == 0
    fake.llm_reply(DRAFT)
    assert go(client, monkeypatch, datetime(2027, 3, 1, 10, tzinfo=TZ))["delivered"] == 1  # twice the cadence passed


def test_snooze_postpones_for_the_days_asked(client, fake, world, monkeypatch):
    set_prefs(client, enabled=True, people={"6": {"cadence_days": 7}})
    world.people = [person(6, days_since=90)]
    fake.llm_reply(DRAFT)
    go(client, monkeypatch, at(10))
    pid = store.recent("erin")[0]["id"]
    r = client.post(f"/v1/people-proactive/proposals/{pid}/snooze", json={"days": 20}, headers=bearer(TOK))
    assert r.json()["quiet_until"] == "2027-01-12"
    assert go(client, monkeypatch, datetime(2027, 1, 11, 10, tzinfo=TZ))["delivered"] == 0
    fake.llm_reply(DRAFT)
    assert go(client, monkeypatch, datetime(2027, 1, 12, 10, tzinfo=TZ))["delivered"] == 1
    assert client.post(f"/v1/people-proactive/proposals/{pid}/snooze", json={"days": 0}, headers=bearer(TOK)).status_code == 422


def test_only_the_owner_of_a_proposal_can_dismiss_it(client, fake, world, monkeypatch):
    set_prefs(client, enabled=True, people={"6": {}})
    world.people = [person(6, days_since=300)]
    fake.llm_reply(DRAFT)
    go(client, monkeypatch, at(10))
    pid = store.recent("erin")[0]["id"]
    assert client.post(f"/v1/people-proactive/proposals/{pid}/dismiss", headers=bearer("sbmcp_cleo")).status_code == 404
    assert client.post(f"/v1/people-proactive/proposals/{pid}/dismiss").status_code == 401
    assert client.post(f"/v1/people-proactive/proposals/{pid}/dismiss", headers=bearer("master")).status_code in (401, 403)
    assert store.get("erin", pid)["state"] == "sent"                                      # nothing but the owner moved it
    assert client.post(f"/v1/people-proactive/proposals/{pid}/dismiss", headers=bearer(TOK)).status_code == 200


def test_the_model_down_still_gives_a_draft(client, fake, world, monkeypatch):
    set_prefs(client, enabled=True, people={"6": {}})
    world.people = [person(6, name="Gino", days_since=300)]
    orig = fake.handler

    def broken(req):
        return httpx.Response(500, text="boom") if req.url.host == "llm" else orig(req)
    http.reset(httpx.MockTransport(broken))
    d = go(client, monkeypatch, at(10))
    assert d["delivered"] == 1 and "Gino" in world.sent[0]["body"]


def test_without_the_pim_backend_it_is_inert_not_an_alarm(client, fake, world, monkeypatch):
    set_prefs(client, enabled=True, people={"6": {}})
    fake.routes["POST mem0/v1/people/signals"] = lambda r: httpx.Response(
        503, json={"detail": "x"}, headers={"X-Error-Code": "people.pim_required"})
    d = go(client, monkeypatch, at(10))
    assert d["status"] == "ok" and d["users"]["erin"]["status"] == "inert" and not world.sent


def test_a_failing_signal_source_is_an_error_not_a_silence(client, fake, world, monkeypatch):
    set_prefs(client, enabled=True, people={"6": {}})
    fake.routes["POST mem0/v1/people/signals"] = lambda r: httpx.Response(500)
    monkeypatch.setattr(runner, "local_now", lambda tz=None: at(10))
    r = client.post(JOB, json={}, headers=H)
    assert r.status_code == 500 and r.json()["status"] == "error" and not world.sent


def test_dry_run_sends_and_records_nothing(client, fake, world, monkeypatch):
    set_prefs(client, enabled=True, people={"6": {}})
    world.people = [person(6, days_since=300)]
    fake.llm_reply(DRAFT)
    d = go(client, monkeypatch, at(10), dry_run=True)
    assert d["delivered"] == 0 and not world.sent and store.recent("erin") == []


# ── privacy canaries ────────────────────────────────────────────────────────

def test_no_name_text_or_draft_in_the_logs_or_the_state_file(client, fake, world, monkeypatch, caplog, tmp_path):
    caplog.set_level(logging.DEBUG)
    set_prefs(client, enabled=True, people={"5": {}})
    world.people = [person(5, name=CANARY_NAME, days_since=75, commitments=[{"id": 3, "text": CANARY_TEXT, "due": "2026-12-24"}])]
    fake.llm_reply(DRAFT)
    assert go(client, monkeypatch, at(10))["delivered"] == 1
    pid = store.recent("erin")[0]["id"]
    client.post(f"/v1/people-proactive/proposals/{pid}/dismiss", headers=bearer(TOK))
    client.post(f"/v1/people-proactive/proposals/{pid}/snooze", json={"days": 3}, headers=bearer(TOK))
    for canary in (CANARY_TEXT, CANARY_NAME, DRAFT, "Zanzibar", "lemon"):
        assert canary not in caplog.text, canary
    raw = sqlite3.connect(str(tmp_path / "people.sqlite"))
    dump = "\n".join(str(r) for t in ("proposals", "suppress") for r in raw.execute(f"SELECT * FROM {t}"))
    for canary in (CANARY_TEXT, CANARY_NAME, DRAFT, "Zanzibar", "lemon"):
        assert canary not in dump, canary


def test_the_signal_error_path_does_not_log_values(client, fake, world, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    set_prefs(client, enabled=True, people={"5": {}})
    fake.routes["POST mem0/v1/people/signals"] = lambda r: httpx.Response(500, text=f"{CANARY_NAME} {CANARY_TEXT}")
    monkeypatch.setattr(runner, "local_now", lambda tz=None: at(10))
    client.post(JOB, json={}, headers=H)
    assert CANARY_NAME not in caplog.text and CANARY_TEXT not in caplog.text
