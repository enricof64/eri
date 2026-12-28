# SPDX-License-Identifier: MPL-2.0
"""Audit P-10: `private_data_models` is enforced where every model call goes through (assist/llm.py)."""
import ast
import json
from pathlib import Path

import pytest

from assist import config, job_models, llm, model_registry
from assist.errors import ApiError

CLOUD = {"id": "cloud-big", "label": "Big", "paid": True}
LOCAL = {"id": "local-small", "label": "Small"}


@pytest.fixture(autouse=True)
def _world(monkeypatch, tmp_path):
    monkeypatch.delenv("MODEL_REGISTRY_FILE", raising=False)
    monkeypatch.setenv("JOB_MODELS_STORE", str(tmp_path / "job_models.json"))
    monkeypatch.setenv("LOCAL_MODELS_STORE", str(tmp_path / "local_models.json"))
    monkeypatch.setenv("ASSIST_CHAT_MODELS", json.dumps([LOCAL]))
    for v in ("PRIVATE_DATA_MODELS", "CAPTURE_LLM_ALLOW_CLOUD", "CLOUD_MODELS", "LOCAL_MODELS"):
        monkeypatch.delenv(v, raising=False)
    config.reset()
    model_registry.reset()
    job_models._CACHE.clear()
    monkeypatch.setattr(model_registry, "is_paid", lambda m: m == "cloud-big")
    yield
    config.reset()
    model_registry.reset()


class _Seen:
    def __init__(self, fake):
        self.fake = fake

    def __bool__(self):
        return bool(self.fake.llm_requests)

    def __eq__(self, other):
        return [r["model"] for r in self.fake.llm_requests] == other


def _ok_transport(fake):
    return _Seen(fake)


def test_a_private_call_to_a_paid_model_is_refused_before_anything_is_sent(fake):
    seen = _ok_transport(fake)
    with pytest.raises(ApiError) as e:
        llm_run(llm.chat([{"role": "user", "content": "call transcript"}], None, "cloud-big", 50))
    assert e.value.code == "privacy.cloud_model_blocked" and not seen


def test_the_policy_allow_cloud_lets_it_through(monkeypatch):
    monkeypatch.setenv("PRIVATE_DATA_MODELS", "allow_cloud")
    llm.assert_private_ok("cloud-big")


def test_cloud_means_paid_byok_or_named_by_the_owner(monkeypatch):
    s = config.settings()
    for ok in (s.model_default, s.model_deep, "local-small", "an-alias-the-registry-does-not-list"):
        assert llm.is_local_model(ok), ok
    assert not llm.is_local_model("cloud-big") and not llm.is_local_model("")
    monkeypatch.setenv("CLOUD_MODELS", "local-small")                 # an alias LiteLLM routes off the machine
    assert not llm.is_local_model("local-small")
    monkeypatch.delenv("CLOUD_MODELS")
    monkeypatch.setenv("LOCAL_MODELS", "cloud-big")                   # the owner's word wins over the registry
    assert llm.is_local_model("cloud-big")


def test_the_model_the_person_chose_for_their_turn_passes_but_only_that_one(monkeypatch):
    monkeypatch.setenv("CLOUD_MODELS", "another-cloud")
    with llm.turn_model("cloud-big"):
        llm.assert_private_ok("cloud-big")
        with pytest.raises(ApiError):
            llm.assert_private_ok("another-cloud")
    with pytest.raises(ApiError):
        llm.assert_private_ok("cloud-big")                              # and only inside the turn


def test_public_jobs_are_exempt():
    with llm.public_data():
        llm.assert_private_ok("cloud-big")


def test_job_models_checks_the_model_that_is_about_to_run_including_the_default(fake):
    seen = _ok_transport(fake)
    with pytest.raises(ApiError) as e:
        llm_run(job_models.chat("memory_end", "cloud-big", [{"role": "user", "content": "x"}], 50))
    assert e.value.code == "privacy.cloud_model_blocked" and not seen
    llm_run(job_models.chat("news_digest", "cloud-big", [{"role": "user", "content": "x"}], 50))   # public feed
    assert seen == ["cloud-big"]


def test_every_call_to_the_provider_goes_through_the_gate():
    src = Path(llm.__file__).read_text()
    tree = ast.parse(src)
    for name in ("chat", "chat_stream"):
        fn = next(n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name == name)
        stmts = [s for s in fn.body if not (isinstance(s, ast.Expr) and isinstance(getattr(s, "value", None), ast.Constant))]
        first_calls = [ast.unparse(s) for s in stmts[:1]]
        assert first_calls == ["assert_private_ok(model)"], name       # the very first statement, before any request
    root = Path(llm.__file__).parent
    # health.py probes each model alias with a one-word body ("ok"): no personal data, so it is not a bypass.
    allowed = {"llm.py", "health.py"}
    offenders = [str(p.relative_to(root)) for p in root.rglob("*.py")
                 if p.name not in allowed and "/chat/completions\"" in p.read_text() and "litellm_base" in p.read_text()]
    assert not offenders, f"these post to the model endpoint directly, around the gate: {offenders}"


def test_speech_to_text_goes_through_the_same_gate(fake, monkeypatch):
    """Private audio (a call, a voice note) is not sent to a cloud STT alias unless the install allowed cloud models."""
    monkeypatch.setenv("CLOUD_MODELS", "cloud-stt")
    monkeypatch.setenv("STT_MODEL", "cloud-stt")
    config.reset()
    assert config.settings().stt_model == "cloud-stt"
    sent = len(fake.calls)
    with pytest.raises(ApiError) as e:
        llm_run(llm.transcribe(b"RIFFfake", "call.wav"))
    assert e.value.code == "privacy.cloud_model_blocked" and len(fake.calls) == sent      # nothing left the machine
    with pytest.raises(ApiError) as e:
        llm_run(llm.transcribe_speech(b"RIFFfake", "turn.wav"))
    assert e.value.code == "privacy.cloud_model_blocked" and len(fake.calls) == sent
    with llm.public_data():                                                              # public material is exempt
        llm.assert_private_ok(config.settings().stt_model)


def test_a_local_stt_alias_is_unchanged(fake):
    assert isinstance(llm_run(llm.transcribe(b"RIFFfake", "a.wav")), str)
    assert [c for c in fake.calls if c.url.path == "/v1/audio/transcriptions"]


def test_the_stt_calls_start_with_the_gate():
    tree = ast.parse(Path(llm.__file__).read_text())
    for name in ("transcribe", "_transcribe_direct"):
        fn = next(n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name == name)
        assert any(ast.unparse(n).startswith("assert_private_ok(") for n in ast.walk(fn)), name


def llm_run(coro):
    import asyncio
    return asyncio.get_event_loop_policy().new_event_loop().run_until_complete(coro)


def test_finance_and_health_tools_are_refused_on_a_non_local_turn_model(monkeypatch):
    """SPEC 73.9: finance and health stay local; the person's own cloud model does not lift it."""
    from assist.mcp_client import registry, templates
    slugs = {t["slug"] for t in templates.TEMPLATES if t["id"] in ("eri-finance", "eri-health")} \
        if hasattr(templates, "TEMPLATES") else {"finance", "health"}
    assert slugs == {"finance", "health"}
    for slug in slugs:
        for kind in ("openapi", "mcp"):
            for tool in ("list_accounts", "x" * 90):                     # a long name is truncated, the prefix stays
                assert llm.sensitive_tool(registry.exposed_name(slug, tool, kind)), (slug, kind, tool)
    assert not llm.sensitive_tool(registry.exposed_name("chef", "menu", "openapi"))
    for name in ("oapi__finance__list_accounts", "oapi__health__labs", "mcp__health__x", "aderenza_terapia"):
        assert llm.sensitive_tool(name), name
    assert not llm.sensitive_tool("weather") and not llm.sensitive_tool("oapi__chef__menu")
    assert llm.tool_blocked_for_model("oapi__finance__list_accounts", "cloud-big")
    assert not llm.tool_blocked_for_model("oapi__finance__list_accounts", "local-small")
    assert not llm.tool_blocked_for_model("weather", "cloud-big")
    with llm.turn_model("cloud-big"):                                  # choosing the model for the turn is not enough
        assert llm.tool_blocked_for_model("oapi__health__labs", "cloud-big")
    monkeypatch.setenv("PRIVATE_DATA_MODELS", "allow_cloud")
    assert not llm.tool_blocked_for_model("oapi__health__labs", "cloud-big")


def test_exec_tool_refuses_before_the_handler_runs():
    from assist.orchestration import tooling
    src = Path(tooling.__file__).read_text()
    assert src.index("tool_blocked_for_model") < src.index("idempotency.plan_for")      # before any key is claimed or handler run


def test_chosen_models_are_exempt_only_where_a_person_or_an_owner_chose_them():
    """The advisor and a schedule that runs on an AGENT's own model take the exemption (scoped to the run); the shared
    unattended loop, the research brief and the screenshot grounding model get none: a server-configured background
    model is checked like any other job."""
    root = Path(llm.__file__).parent
    assert "allow_chosen_model" in (root / "advisor.py").read_text()
    assert "llm.turn_model(agent.model)" in (root / "schedules" / "runner.py").read_text()
    for f in ("unattended.py", "research.py", "browser/grounding.py"):
        assert "allow_chosen_model" not in (root / f).read_text(), f
    assert "ctx.model = rec.get(\"model\")" in (root / "suspended.py").read_text()      # a resumed turn keeps its model


def test_a_background_task_on_a_paid_configured_model_is_refused(fake):
    """The audit's scenario: BG_MODEL pointed at a cloud model must not receive the mail and memories a task reads."""
    import asyncio
    from types import SimpleNamespace
    from assist import unattended
    ctx = SimpleNamespace(background=[], speculative={})
    sent = len(fake.llm_requests)
    try:
        asyncio.run(unattended.run(ctx, [{"role": "user", "content": "x"}], [], set(), "cloud-big", 3, 100))
    except ApiError as e:
        assert e.code == "privacy.cloud_model_blocked"
    else:                                                           # or the loop reports it as its own failure: nothing is sent
        pass
    assert len(fake.llm_requests) == sent and all(r.get("model") != "cloud-big" for r in fake.llm_requests)
