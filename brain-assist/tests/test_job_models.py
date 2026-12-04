# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC 840: the model and the thinking option of each background job, chosen by the owner (Settings > Models)."""
import asyncio
import json

import pytest

from assist import config, job_models, llm, model_registry
from brain_core import job_models as spec

from conftest import bearer

OWNER = bearer("sbmcp_owner")
OTHER = bearer("sbmcp_other")
SVC = {"Authorization": "Bearer svc-token"}
THINKER = {"id": "local-thinker", "label": "Thinker", "thinking": {"preset": "qwen3.8"}}
PLAIN = {"id": "local-plain", "label": "Plain"}


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.delenv("MODEL_REGISTRY_FILE", raising=False)
    monkeypatch.setenv("JOB_MODELS_STORE", str(tmp_path / "job_models.json"))
    monkeypatch.setenv("LOCAL_MODELS_STORE", str(tmp_path / "local_models.json"))
    monkeypatch.setenv("LOCAL_MODEL_OWNERS", "owner")
    monkeypatch.setenv("INTERNAL_TOKEN", "svc-token")
    monkeypatch.setenv("ASSIST_CHAT_MODELS", json.dumps([THINKER, PLAIN]))
    for v in ("JOBS_MODEL", "MAIL_MODEL", "NEWS_DIGEST_MODEL", "NEWS_MODEL"):
        monkeypatch.delenv(v, raising=False)
    config.reset()
    job_models._CACHE.clear()
    model_registry.reset()
    yield monkeypatch
    config.reset()
    job_models._CACHE.clear()
    model_registry.reset()


@pytest.fixture
def api(fake):
    fake.add_token("sbmcp_owner", "owner+family", ["owner", "family"], name="web:owner")
    fake.add_token("sbmcp_other", "other+family", ["other", "family"], name="web:other")


def _doc(client):
    return client.get("/v1/models/jobs", headers=OWNER).json()


def _job(doc, jid):
    return next(j for j in doc["jobs"] if j["id"] == jid)


def test_nothing_edited_changes_nothing():
    r = job_models.resolve("briefing", "today-model")
    assert (r.model, r.template_kwargs, r.max_tokens_floor, r.source) == ("today-model", None, 0, "default")
    assert job_models.resolve("not-a-job", "x").source == "default"


def test_every_job_of_the_catalogue_is_listed_and_inherits_the_default(client, api, _env):
    d = _doc(client)
    assert [j["id"] for j in d["jobs"]] == [j.id for j in spec.JOBS]
    assert all(j["inherits"] and j["model"] == "default" for j in d["jobs"])
    assert d["default"]["model"] == "default" and d["default"]["builtin_model"] == "role-batch-fixture"
    assert d["default"]["effective"] == {"model": "role-batch-fixture", "option": None, "source": "default", "blocked": False}
    assert _job(d, "distill")["effective"]["source"] == "default"
    ids = {m["id"] for m in d["models"]}
    assert {"local-thinker", "local-plain"} <= ids
    thinker = next(m for m in d["models"] if m["id"] == "local-thinker")
    assert thinker["local"] is True and thinker["reasoning_options_detail"]       # the server's options, not ours


def test_env_pins_are_not_read_at_run_time(_env):
    for v in ("JOBS_MODEL", "MAIL_MODEL", "NEWS_MODEL", "PROACTIVE_MODEL", "SELF_REVIEW_MODEL", "MEMORY_END_SESSION_MODEL"):
        _env.setenv(v, "local-plain")
    job_models._CACHE.clear()
    from assist import jobs, mail_autoreply, memory_end
    from assist.news import digest, rank
    from assist.proactive import engine
    from assist.selfreview import review
    assert {jobs._model(), digest._model(), rank._model(), engine.model(), review.model()} == {"role-batch-fixture"}
    assert memory_end._cfg()["model"] == "role-batch-fixture" and mail_autoreply._cfg()["model"] == "role-batch-fixture"


def test_first_start_seeds_the_store_once_from_the_environment(_env, tmp_path):
    _env.setenv("BATCH_MODEL", "local-thinker")
    _env.setenv("BATCH_THINKING", "off")
    _env.setenv("MAIL_MODEL", "local-plain")
    _env.setenv("PROACTIVE_MODEL", "unknown-alias")              # not in the registry: not seeded
    config.reset()
    job_models._CACHE.clear()
    assert job_models.default_state() == {"model": "local-thinker", "reasoning": "off"}
    assert job_models.state() == {"mail_autoreply": {"model": "local-plain", "reasoning": ""}}
    assert job_models.resolve("briefing").model == "local-thinker"
    assert job_models.resolve("briefing").template_kwargs == {"enable_thinking": False}     # today's default thinking
    assert job_models.resolve("mail_autoreply").model == "local-plain"
    assert job_models.resolve("proactive").model == "local-thinker"
    # once: later changes of the variables are ignored, and the file stays
    _env.setenv("BATCH_MODEL", "local-plain")
    config.reset()
    job_models._CACHE.clear()
    assert job_models.default_state()["model"] == "local-thinker"
    assert json.load(open(job_models._path()))["seeded"] is True


def test_a_seed_with_nothing_to_copy_still_marks_the_store(_env):
    job_models._CACHE.clear()
    assert job_models.default_state() is None and job_models.state() == {}
    assert json.load(open(job_models._path()))["seeded"] is True


def test_the_default_applies_to_every_job_and_a_job_override_beats_it(client, api):
    r = client.put("/v1/models/jobs/default", json={"model": "local-thinker", "reasoning": "off"}, headers=OWNER)
    assert r.status_code == 200 and r.json()["default"]["model"] == "local-thinker"
    got = job_models.resolve("proactive", "x")
    assert got.model == "local-thinker" and got.source == "inherited" and got.template_kwargs == {"enable_thinking": False}
    row = _job(r.json(), "proactive")
    assert row["inherits"] and row["effective"]["model"] == "local-thinker" and row["effective"]["source"] == "inherited"
    client.put("/v1/models/jobs/proactive", json={"model": "local-plain"}, headers=OWNER)
    assert job_models.resolve("proactive", "x").source == "stored" and job_models.resolve("proactive", "x").model == "local-plain"
    assert job_models.resolve("briefing", "x").model == "local-thinker"                   # others still inherit
    client.put("/v1/models/jobs/proactive", json={"model": "default"}, headers=OWNER)       # back to inheriting
    assert job_models.resolve("proactive", "x").source == "inherited"
    client.put("/v1/models/jobs/default", json={"model": "default"}, headers=OWNER)          # default cleared: built-in
    assert job_models.resolve("proactive", "x").source == "default" and job_models.resolve("proactive", "x").model == "x"


def test_only_an_owner_edits(client, api):
    assert client.get("/v1/models/jobs", headers=OTHER).status_code == 403
    assert client.put("/v1/models/jobs/briefing", json={"model": "local-plain"}, headers=OTHER).status_code == 403


def test_a_saved_choice_drives_the_job_and_back_to_default_forgets_it(client, api):
    opts = [o["id"] for o in next(m for m in _doc(client)["models"] if m["id"] == "local-thinker")["reasoning_options_detail"]]
    assert "off" in opts and len(opts) > 2
    high = next(o for o in opts if o not in ("off", "on"))
    r = client.put("/v1/models/jobs/briefing", json={"model": "local-thinker", "reasoning": high}, headers=OWNER)
    assert r.status_code == 200, r.text
    row = _job(r.json(), "briefing")
    assert row["model"] == "local-thinker" and row["reasoning"] == high and row["effective"]["source"] == "stored"
    got = job_models.resolve("briefing", "today-model")
    assert got.model == "local-thinker" and got.source == "stored" and got.option == high
    assert got.template_kwargs.get("enable_thinking") is True and got.max_tokens_floor >= 4096
    assert job_models.resolve("birthdays", "today-model").source == "default"       # another job: untouched
    client.put("/v1/models/jobs/briefing", json={"model": "default"}, headers=OWNER)
    assert job_models.resolve("briefing", "today-model").source == "default"


def test_off_is_explicit_so_the_batch_roles_thinking_cannot_turn_it_back_on(client, api):
    client.put("/v1/models/jobs/proactive", json={"model": "local-thinker", "reasoning": "off"}, headers=OWNER)
    r = job_models.resolve("proactive", "today-model")
    assert r.template_kwargs == {"enable_thinking": False} and r.max_tokens_floor == 0
    # a model with no thinking record: an explicit empty dict (never None: None lets `llm._payload` inject the batch level)
    client.put("/v1/models/jobs/proactive", json={"model": "local-plain", "reasoning": "high"}, headers=OWNER)
    r = job_models.resolve("proactive", "today-model")
    assert r.model == "local-plain" and r.template_kwargs == {} and r.option is None


def test_an_option_the_model_does_not_offer_resolves_to_its_default(client, api):
    for junk in ("xhigh", "turbo", "on"):
        r = client.put("/v1/models/jobs/proactive", json={"model": "local-thinker", "reasoning": junk}, headers=OWNER)
        assert r.status_code == 200
        assert _job(r.json(), "proactive")["reasoning"] in ("", junk)
    # a stale option in the store (an older server's level) is clamped at run time, never an error
    store = job_models._path()
    with open(store, "w", encoding="utf-8") as f:
        json.dump({"jobs": {"proactive": {"model": "local-thinker", "reasoning": "minimal"}}}, f)
    job_models._CACHE.clear()
    d = model_registry.caps(model_registry.thinking_of("local-thinker"))["default_reasoning_option"]
    assert job_models.resolve("proactive", "x").option == d


def test_bad_requests(client, api):
    assert client.put("/v1/models/jobs/nope", json={"model": "local-plain"}, headers=OWNER).status_code == 422
    assert client.put("/v1/models/jobs/briefing", json={"model": "no-such-model"}, headers=OWNER).status_code == 422
    assert client.put("/v1/models/jobs/briefing", json={"model": "local-plain", "x": 1}, headers=OWNER).status_code == 422
    assert client.put("/v1/models/jobs/default", json={"model": "no-such-model"}, headers=OWNER).status_code == 422


def test_a_model_that_left_the_registry_falls_back_to_the_default(client, api, _env):
    client.put("/v1/models/jobs/briefing", json={"model": "local-plain"}, headers=OWNER)
    _env.setenv("ASSIST_CHAT_MODELS", json.dumps([THINKER]))
    model_registry.reset()
    assert job_models.resolve("briefing", "today-model").source == "default"
    row = _job(_doc(client), "briefing")
    assert row["effective"]["blocked"] is True and row["effective"]["model"] == "role-batch-fixture"


def test_an_api_model_is_refused_for_private_text_unless_the_install_allows_cloud(client, api, _env, monkeypatch):
    monkeypatch.setattr(model_registry, "is_paid", lambda m: m == "local-plain")      # pretend this one is an API model
    d = _doc(client)
    r = client.put("/v1/models/jobs/briefing", json={"model": "local-plain"}, headers=OWNER)
    assert r.status_code == 422 and "local" in r.text
    assert client.put("/v1/models/jobs/news_digest", json={"model": "local-plain"}, headers=OWNER).status_code == 200  # public feeds
    assert client.put("/v1/models/jobs/default", json={"model": "local-plain"}, headers=OWNER).status_code == 422   # default = private jobs too
    _env.setenv("PRIVATE_DATA_MODELS", "allow_cloud")
    assert client.put("/v1/models/jobs/default", json={"model": "local-plain"}, headers=OWNER).status_code == 200
    assert client.put("/v1/models/jobs/briefing", json={"model": "local-plain"}, headers=OWNER).status_code == 200
    _env.delenv("PRIVATE_DATA_MODELS")
    assert job_models.resolve("briefing", "today-model").source == "default"       # policy changed later: not honoured
    assert job_models.resolve("proactive", "today-model").source == "default"      # nor through the default


def test_chat_uses_the_choice_and_makes_room_for_the_thought(client, api, monkeypatch):
    seen = []

    async def fake_chat(messages, tools, model, max_tokens=None, timeout=None, **kw):
        seen.append((model, max_tokens, timeout, kw))
        return {"message": {"content": "ok", "reasoning_content": "the thought"}}

    monkeypatch.setattr(llm, "chat", fake_chat)
    asyncio.run(job_models.chat("briefing", "today-model", [], 600))
    assert seen[-1] == ("today-model", 600, None, {"template_kwargs": {"enable_thinking": False}})   # default: thinking OFF, said explicitly (Q4-1)
    client.put("/v1/models/jobs/briefing", json={"model": "local-thinker", "reasoning": "high"}, headers=OWNER)
    asyncio.run(job_models.chat("briefing", "today-model", [], 600, response_format={"type": "json_object"}))
    model, tokens, timeout, kw = seen[-1]
    assert model == "local-thinker" and tokens >= 4096 and timeout >= 300
    assert kw["template_kwargs"]["enable_thinking"] is True and kw["response_format"] == {"type": "json_object"}


def test_internal_endpoint_for_the_other_services(client, api):
    assert client.get("/v1/internal/job-models/distill").status_code == 401
    d = client.get("/v1/internal/job-models/distill", headers=SVC).json()
    assert d["source"] == "default" and d["model"] == "" and d["extras"] == {}
    assert client.get("/v1/internal/job-models/nope", headers=SVC).status_code == 404
    client.put("/v1/models/jobs/distill", json={"model": "local-thinker", "reasoning": "off"}, headers=OWNER)
    d = client.get("/v1/internal/job-models/distill", headers=SVC).json()
    assert d["source"] == "stored" and d["model"] == "local-thinker" and d["max_tokens_floor"] == 0
    assert d["extras"] == {"chat_template_kwargs": {"enable_thinking": False}} and d["local"] is True
    high = next(o["id"] for o in next(m for m in _doc(client)["models"] if m["id"] == "local-thinker")["reasoning_options_detail"]
                if o["id"] not in ("off", "on"))
    client.put("/v1/models/jobs/distill", json={"model": "local-thinker", "reasoning": high}, headers=OWNER)
    d = client.get("/v1/internal/job-models/distill", headers=SVC).json()
    assert d["extras"]["chat_template_kwargs"]["enable_thinking"] is True and d["max_tokens_floor"] >= 4096


def test_an_api_model_gets_a_top_level_reasoning_effort(monkeypatch):
    plan = {"kwargs": {"reasoning_effort": "high"}, "option": "high", "floor": 16384, "model": "p/x"}
    monkeypatch.setattr(model_registry, "is_paid", lambda m: True)
    assert job_models.extras_for("p/x", plan) == {"reasoning_effort": "high"}
    monkeypatch.setattr(model_registry, "is_paid", lambda m: False)
    assert job_models.extras_for("p/x", plan) == {"chat_template_kwargs": {"reasoning_effort": "high"}}


def test_internal_endpoint_serves_the_default_to_jobs_without_their_own(client, api):
    high = next(o["id"] for o in next(m for m in _doc(client)["models"] if m["id"] == "local-thinker")["reasoning_options_detail"]
                if o["id"] not in ("off", "on"))
    client.put("/v1/models/jobs/default", json={"model": "local-thinker", "reasoning": high}, headers=OWNER)
    d = client.get("/v1/internal/job-models/autotag", headers=SVC).json()
    assert d["source"] == "inherited" and d["model"] == "local-thinker" and d["max_tokens_floor"] >= 4096
    client.put("/v1/models/jobs/autotag", json={"model": "local-plain"}, headers=OWNER)
    assert client.get("/v1/internal/job-models/autotag", headers=SVC).json()["source"] == "stored"
