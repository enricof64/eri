# SPDX-License-Identifier: AGPL-3.0-only
"""Quality loop wiring (SPEC §111): clarify rule, big-request hint, artifact review, long-job ledger."""
import asyncio
import json

import pytest

from conftest import bearer
from test_mcp import FakeNotify

from assist import bgtasks, longjob, notify, prompt, quality
from assist.artifacts.store import store

H = bearer("sbmcp_q")
BIG = "fammi un piano completo e dettagliato per una nuova app, con analisi delle alternative"
DRAFT = "# Piano\n\n" + "Fase uno: preparare il progetto e le schermate principali.\n" * 15
REVISED = ("# Piano\n\n" + "Fase uno: preparare il progetto e le schermate principali.\n" * 15
           + "\n## Interfaccia\n\nSchermate curate, tema chiaro e scuro.\n")
LEDGER = json.dumps({"requirements": [
    {"req": "interfaccia curata", "weight": "high", "quote": "bella UI"}]})
REVIEW_GAP = json.dumps({"coverage": [{"req": "interfaccia curata", "where": "", "status": "missing"}],
                         "gaps": [{"issue": "manca la UI", "weight": "high", "fix": "aggiungi una sezione"}]})
REVISION = REVISED + '\n```json\n{"coverage":[{"req":"interfaccia curata","where":"Interfaccia","status":"ok"}]}\n```'
PLAN = [{"title": "Raccogli i requisiti"}, {"title": "Confronta le alternative"}, {"title": "Scrivi il piano"}]


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch, fake):
    monkeypatch.setenv("BG_STORE", str(tmp_path / "bg.sqlite"))
    fake.add_token("sbmcp_q", "erin", ["erin"], name="app-erin")
    longjob.reset()
    yield
    longjob.reset()


def _turn(client, text, client_name="chat"):
    r = client.post("/v1/assist", headers=H, json={"text": text, "client": client_name})
    assert r.status_code == 200, r.text
    return r.json()


def _system(req):
    return req["messages"][0]["content"]


def _last_user(req):
    return [m for m in req["messages"] if m["role"] == "user"][-1]["content"]


# ── 1. clarify first ────────────────────────────────────────────────────────

def test_clarify_rule_in_chat_system_prompt_only(client, fake):
    fake.llm_reply("Ciao!")
    _turn(client, "ciao")
    assert prompt.CLARIFY_RULE in _system(fake.llm_requests[-1])
    fake.llm_reply("Ciao!")
    _turn(client, "ciao", client_name="assist")
    assert prompt.CLARIFY_RULE not in _system(fake.llm_requests[-1])


# ── 2. the big-request hint ─────────────────────────────────────────────────

def test_hint_for_big_request_only(client, fake):
    fake.llm_reply("Va bene.")
    _turn(client, BIG)
    assert quality.HINT_BLOCK in _last_user(fake.llm_requests[-1])
    fake.llm_reply("Sole.")
    _turn(client, "che tempo fa?")
    assert quality.HINT_BLOCK not in _last_user(fake.llm_requests[-1])


def test_lavoro_command_wins_over_hint(client, fake):
    fake.llm_reply("Va bene.")
    _turn(client, "/lavoro " + BIG)
    user = _last_user(fake.llm_requests[-1])
    assert longjob.COMMAND_BLOCK in user and quality.HINT_BLOCK not in user


def test_hint_flag_off(client, fake, monkeypatch):
    monkeypatch.setenv("QUALITY_HINT", "0")
    fake.llm_reply("Va bene.")
    _turn(client, BIG)
    assert quality.HINT_BLOCK not in _last_user(fake.llm_requests[-1])


# ── 3+4. artifact: ledger, review, revision, table ──────────────────────────

def _art(client, fake, content, *replies):
    fake.llm_reply("", tool_calls=[("artifact", {"action": "create", "type": "markdown",
                                                  "title": "Piano", "content": content})])
    for r in replies:
        fake.llm_reply(r)
    fake.llm_reply("Fatto.")
    res = _turn(client, "voglio un piano per l'app, con una bella UI")
    [ref] = res["artifacts"]
    return ref["id"], client.get(f"/v1/artifacts/{ref['id']}", headers=H).json()["content"]


def test_long_markdown_artifact_is_reviewed_and_revised(client, fake, monkeypatch):
    monkeypatch.setenv("QUALITY_LOOP", "1")
    monkeypatch.setenv("QUALITY_MIN_CHARS", "500")
    n = len(fake.llm_requests)
    aid, content = _art(client, fake, DRAFT, LEDGER, REVIEW_GAP, REVISION)
    assert len(fake.llm_requests) - n == 5          # step, ledger, review, revision, answer
    assert "## Interfaccia" in content and "## Richieste coperte" in content
    assert "| ★ interfaccia curata | Interfaccia | ✅ |" in content and "```json" not in content
    rec = store().get_review(aid)
    assert rec["revised"] is True and rec["ledger"][0]["weight"] == "high"


def test_short_artifact_not_reviewed(client, fake, monkeypatch):
    monkeypatch.setenv("QUALITY_LOOP", "1")
    n = len(fake.llm_requests)
    aid, content = _art(client, fake, "# Nota\n\nbreve.")
    assert len(fake.llm_requests) - n == 2 and "Richieste coperte" not in content
    assert store().get_review(aid) is None


def test_loop_off_no_review(client, fake):
    n = len(fake.llm_requests)
    _aid, content = _art(client, fake, DRAFT)          # conftest: QUALITY_LOOP=0
    assert len(fake.llm_requests) - n == 2 and content == DRAFT


# ── 3. long job: ledger once, in the synthesis prompt ───────────────────────

def test_long_job_ledger_reaches_synthesis(client, fake, monkeypatch):
    monkeypatch.setenv("QUALITY_LOOP", "1")
    monkeypatch.setenv("QUALITY_REVIEW", "0")
    monkeypatch.setattr(notify, "notify", FakeNotify())
    fake.llm_reply("", tool_calls=[("piano_lavoro", {"goal": "piano dell'app", "subtasks": PLAN})])
    fake.llm_reply("Ecco il piano, parto.")
    _turn(client, "/lavoro voglio un piano per l'app, con una bella UI")
    tid = client.get("/v1/app/tasks-bg", headers=H).json()["tasks"][0]["id"]
    n = len(fake.llm_requests)
    for r in (LEDGER, "Requisiti.", "Alternative.", "Piano.", "Finito. Fatto: tutto. Non fatto: niente."):
        fake.llm_reply(r)
    assert asyncio.run(bgtasks.process_next()) == tid
    reqs = fake.llm_requests[n:]
    assert len(reqs) == 5
    assert "bella UI" in reqs[0]["messages"][1]["content"]          # the ledger call saw the ask
    synth = _last_user(reqs[-1])
    assert "The user's explicit requests to cover" in synth and "- ★ interfaccia curata" in synth
    assert "explicit requests to cover" not in _last_user(reqs[1])          # subtasks: no ledger
