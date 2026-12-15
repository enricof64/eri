# SPDX-License-Identifier: MPL-2.0
"""brain_core.job_models: the job list and the client the non-brain-assist services use (SPEC 840)."""
import httpx
import pytest

from brain_core import job_models as jm


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    jm.reset_cache()
    monkeypatch.setenv("ASSIST_URL", "http://assist.test")
    monkeypatch.setenv("ASSIST_INTERNAL_TOKEN", "tok")
    monkeypatch.delenv("ASSIST_INTERNAL_TOKEN_FILE", raising=False)
    yield
    jm.reset_cache()


def test_the_list_is_well_formed():
    ids = [j.id for j in jm.JOBS]
    assert len(ids) == len(set(ids)) and jm.BY_ID.keys() == set(ids)
    assert {j.data for j in jm.JOBS} <= {"private", "public"}
    assert {j.service for j in jm.JOBS} <= {"brain-assist", "eri-brain-api", "eri-brain-ingest"}


def test_env_pin_is_the_first_variable_set():
    job = jm.BY_ID["mail_autoreply"]
    assert jm.env_pin(job, {}) == ("", "")
    assert jm.env_pin(job, {"JOBS_MODEL": "b", "MAIL_MODEL": " a "}) == ("MAIL_MODEL", "a")      # the one-time seed only


def test_the_default_choice_changes_nothing():
    body = {"model": "own", "max_tokens": 100, "chat_template_kwargs": {"enable_thinking": False}}
    assert jm.Choice().body(body) == body and body["model"] == "own"


def test_a_stored_choice_replaces_the_jobs_own_thinking_and_raises_the_token_floor():
    local = jm.Choice("m", {"chat_template_kwargs": {"enable_thinking": True, "reasoning_effort": "high"}}, 16384, True, "stored")
    out = local.body({"model": "own", "max_tokens": 700, "chat_template_kwargs": {"enable_thinking": False}})
    assert out["model"] == "m" and out["max_tokens"] == 16384
    assert out["chat_template_kwargs"] == {"enable_thinking": True, "reasoning_effort": "high"}
    api = jm.Choice("p/x", {"reasoning_effort": "low"}, 4096, False, "stored")
    out = api.body({"model": "own", "max_tokens": 9000, "chat_template_kwargs": {"enable_thinking": False}})
    assert out == {"model": "p/x", "max_tokens": 9000, "reasoning_effort": "low"}     # no template kwargs next to it
    inherited = jm.Choice("m", {"chat_template_kwargs": {"enable_thinking": True}}, 8192, True, "inherited")
    assert inherited.body({"model": "own", "chat_template_kwargs": {"enable_thinking": False}}) == {
        "model": "m", "chat_template_kwargs": {"enable_thinking": True}}              # the UI default replaces it too
    assert jm.Choice("m", {}, 0, True, "stored").body({"model": "own", "chat_template_kwargs": {"a": 1}}) == {"model": "m"}


def _transport(status=200, payload=None, calls=None):
    def h(req):
        if calls is not None:
            calls.append(req)
        return httpx.Response(status, json=payload or {})
    return httpx.MockTransport(h)


def test_fetch_reads_the_choice_and_caches_it():
    calls = []
    t = _transport(payload={"source": "stored", "model": "m", "extras": {"reasoning_effort": "low"},
                            "max_tokens_floor": 4096, "local": False}, calls=calls)
    c = jm.fetch("distill", transport=t)
    assert (c.model, c.extras, c.max_tokens_floor, c.local, c.source) == ("m", {"reasoning_effort": "low"}, 4096, False, "stored")
    assert calls[0].url.path == "/v1/internal/job-models/distill" and calls[0].headers["authorization"] == "Bearer tok"
    assert jm.fetch("distill", transport=t) is c and len(calls) == 1


@pytest.mark.parametrize("status", [401, 404, 500, 503])
def test_any_failure_is_the_default_choice(status):
    assert jm.fetch("distill", transport=_transport(status)) == jm.Choice()


def test_unreachable_unknown_job_and_no_token_are_the_default(monkeypatch):
    def boom(req):
        raise httpx.ConnectError("down")
    assert jm.fetch("distill", transport=httpx.MockTransport(boom)) == jm.Choice()
    assert jm.fetch("no-such-job", transport=_transport(payload={"model": "m"})) == jm.Choice()
    jm.reset_cache()
    monkeypatch.delenv("ASSIST_INTERNAL_TOKEN")
    assert jm.fetch("distill", transport=_transport(payload={"model": "m"})) == jm.Choice()
