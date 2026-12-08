# SPDX-License-Identifier: AGPL-3.0-only
"""`generate_image` (SPEC §711): off by default, who is offered it, the OpenAI-compatible
Images API behind a model alias (b64_json and url), limits, errors, the artifact,
the paid-alias confirmation and an audit line without the prompt. The backend is a
fake route; the picture is a few bytes of a fake PNG."""
import asyncio
import base64
import json
import logging

import httpx
import pytest

from assist import config, http, integrations
from assist.artifacts.store import store
from assist.auth import Principal
from assist.tools import REGISTRY, ToolContext, enabled, image_gen, visible, CANONICAL

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 40
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 40
WEBP = b"RIFF\x00\x00\x00\x00WEBP" + b"\x00" * 20
GIF = b"GIF89a" + b"\x00" * 20
SECRET = "a purple lighthouse at dusk, SECRET-WORDS"

ERIN = Principal(user_id="erin", scopes=("erin",), token_name="app-erin", declared_scope="erin", display_name="Erin")
CLEO = Principal(user_id="cleo", scopes=("cleo",), token_name="app-cleo", declared_scope="cleo", display_name="Cleo")


def b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


class Session:
    id = "s1"


@pytest.fixture
def on(fake, monkeypatch, tmp_path):
    monkeypatch.setenv("IMAGE_GEN", "on")
    monkeypatch.setenv("IMAGE_MODEL", "local-image")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    for k in ("IMAGE_BASE_URL", "IMAGE_API_KEY", "IMAGE_GEN_USERS", "IMAGE_GEN_PAID", "IMAGE_GEN_URL_HOSTS",
              "IMAGE_GEN_MAX_BYTES", "IMAGE_GEN_MAX_PER_HOUR", "IMAGE_GEN_FORMATS", "IMAGE_GEN_RESPONSE_FORMAT"):
        monkeypatch.delenv(k, raising=False)
    config.reset()
    image_gen.reset()
    store()._conn().execute("DELETE FROM artifacts").connection.commit()
    seen = []
    replies = []

    def route(req: httpx.Request) -> httpx.Response:
        seen.append({"body": json.loads(req.content), "auth": req.headers.get("authorization")})
        if replies:
            r = replies.pop(0)
            return r(req) if callable(r) else r
        return httpx.Response(200, json={"data": [{"b64_json": b64(PNG)}]})

    fake.routes["POST llm/v1/images/generations"] = route
    route.seen, route.replies = seen, replies
    yield route
    config.reset()
    image_gen.reset()


def ctx(principal=ERIN, text="draw a lighthouse", turn="t1", conv=True):
    return ToolContext(principal=principal, session=Session(), user_text=text, turn_id=turn,
                       conversation={"id": "c1", "owner": principal.user_id} if conv else None)


def gen(c, **args):
    args.setdefault("prompt", SECRET)
    return asyncio.run(REGISTRY["generate_image"].handler(c, args))


# ── off by default, who is offered it ───────────────────────────────────────

def test_default_off_and_not_offered(fake, monkeypatch):
    monkeypatch.delenv("IMAGE_GEN", raising=False)
    monkeypatch.delenv("IMAGE_MODEL", raising=False)
    assert not image_gen.available()
    import asyncio
    assert "generate_image" not in asyncio.run(enabled(["generate_image", "weather"], ERIN))


def test_flag_without_model_is_not_configured(fake, monkeypatch):
    monkeypatch.setenv("IMAGE_GEN", "on")
    monkeypatch.delenv("IMAGE_MODEL", raising=False)
    assert not image_gen.available()


def test_tool_is_in_the_canonical_order_and_declared():
    t = REGISTRY["generate_image"]
    assert "generate_image" in CANONICAL and t.feature == "image_gen" and t.idempotency == "key"
    assert t.parameters["required"] == ["prompt"]
    assert t.parameters["properties"]["size"]["enum"] == list(image_gen.SIZES)
    assert t.parameters["properties"]["n"]["maximum"] == 2


def test_only_the_owner_by_default(on):
    assert visible(["generate_image"], ERIN) == ["generate_image"]
    assert visible(["generate_image"], CLEO) == []
    assert image_gen.allowed_for(ERIN) and not image_gen.allowed_for(CLEO)


def test_other_person_only_when_named(on, monkeypatch):
    monkeypatch.setenv("IMAGE_GEN_USERS", "cleo")
    assert visible(["generate_image"], CLEO) == ["generate_image"]
    assert visible(["generate_image"], ERIN) == []          # an explicit list replaces the default


def test_service_token_is_never_allowed(on):
    svc = Principal(user_id="erin", scopes=("all",), token_name="svc", declared_scope="all", unrestricted=True,
                display_name="svc")
    assert not image_gen.allowed_for(svc)


def test_forced_call_by_a_person_not_enabled_is_refused(on):
    out = gen(ctx(CLEO))
    assert "not enabled" in out and on.seen == []


def test_not_configured_message(fake, monkeypatch):
    monkeypatch.delenv("IMAGE_GEN", raising=False)
    out = gen(ctx())
    assert "not configured" in out


def test_needs_a_saved_conversation(on):
    out = gen(ctx(conv=False))
    assert "saved chat conversation" in out and on.seen == []


# ── the request and the b64 answer ──────────────────────────────────────────

def test_b64_answer_becomes_an_html_image_artifact(on):
    out = gen(ctx(), size="1344x768", seed=7)
    assert out.startswith("Generated 1 image") and "artifact" in out
    body = on.seen[0]["body"]
    assert body["model"] == "local-image" and body["size"] == "1344x768" and body["n"] == 1
    assert body["response_format"] == "b64_json" and body["seed"] == 7 and body["prompt"] == SECRET
    assert on.seen[0]["auth"] == "Bearer k"                  # LiteLLM's own key, to LiteLLM
    arts = store().by_conversation("c1")
    assert len(arts) == 1 and arts[0]["type"] == "html" and arts[0]["title"].startswith("Image: ")
    content = store().version(arts[0]["id"])["content"]
    assert "data:image/png;base64," + b64(PNG) in content
    assert "AI-generated" in content and 'name="generator"' in content


def test_two_images_two_artifacts_and_n_is_capped(on):
    on.replies.append(httpx.Response(200, json={"data": [{"b64_json": b64(PNG)}, {"b64_json": b64(JPEG)},
                                                         {"b64_json": b64(WEBP)}]}))
    out = gen(ctx(), n=9)
    assert on.seen[0]["body"]["n"] == 2
    assert out.startswith("Generated 2 images")
    assert len(store().by_conversation("c1")) == 2


def test_prompt_in_caption_is_escaped(on):
    gen(ctx(), prompt="<script>alert(1)</script> cat")
    a = store().by_conversation("c1")[0]
    content = store().version(a["id"])["content"]
    assert "<script>alert" not in content and "&lt;script&gt;" in content


@pytest.mark.parametrize("args, why", [
    ({"prompt": "  "}, "Nothing to draw"),
    ({"size": "4000x4000"}, "not available"),
    ({"seed": "abc"}, "whole number"),
    ({"seed": -1}, "between"),
    ({"prompt": "x" * 2001}, "too long"),
])
def test_bad_arguments_never_reach_the_backend(on, args, why):
    out = gen(ctx(), **args)
    assert why in out and on.seen == []


def test_seed_unknown_to_the_backend_is_retried_without_it(on):
    on.replies.append(httpx.Response(400, json={"error": {"message": "unknown param seed"}}))
    out = gen(ctx(), seed=3)
    assert out.startswith("Generated") and "ignored the seed" in out
    assert "seed" in on.seen[0]["body"] and "seed" not in on.seen[1]["body"]


def test_custom_base_does_not_get_litellms_key(on, fake, monkeypatch):
    monkeypatch.setenv("IMAGE_BASE_URL", "http://sd.test/v1")
    seen = []

    def route(req):
        seen.append(req.headers.get("authorization"))
        return httpx.Response(200, json={"data": [{"b64_json": b64(PNG)}]})
    fake.routes["POST sd.test/v1/images/generations"] = route
    assert (gen(ctx())).startswith("Generated")
    assert seen == [None]
    monkeypatch.setenv("IMAGE_API_KEY", "own")
    gen(ctx(turn="t2"))
    assert seen[-1] == "Bearer own"


# ── the url answer ──────────────────────────────────────────────────────────

def test_url_answer_from_the_backend_host(on, fake):
    fake.routes["GET llm/files/a.png"] = lambda r: httpx.Response(200, content=PNG)
    on.replies.append(httpx.Response(200, json={"data": [{"url": "http://llm/files/a.png"}]}))
    assert (gen(ctx())).startswith("Generated")


def test_url_answer_from_a_listed_host(on, fake, monkeypatch):
    monkeypatch.setenv("IMAGE_GEN_URL_HOSTS", "cdn.example")
    fake.routes["GET img.cdn.example/a.png"] = lambda r: httpx.Response(200, content=JPEG)
    on.replies.append(httpx.Response(200, json={"data": [{"url": "https://img.cdn.example/a.png"}]}))
    assert (gen(ctx())).startswith("Generated")


@pytest.mark.parametrize("url", ["https://evil.example/a.png", "http://127.0.0.1:9/a.png",
                                 "file:///etc/passwd", "https://user:pw@llm/a.png"])
def test_url_answer_from_another_host_is_not_fetched(on, fake, url):
    on.replies.append(httpx.Response(200, json={"data": [{"url": url}]}))
    out = gen(ctx())
    assert out.startswith("Not generated") and "not allowed" in out
    assert not any(c.url.path.endswith("a.png") or "passwd" in c.url.path for c in fake.calls)


def test_url_redirect_is_a_refusal(on, fake):
    fake.routes["GET llm/files/r.png"] = lambda r: httpx.Response(302, headers={"location": "http://evil.example/x"})
    on.replies.append(httpx.Response(200, json={"data": [{"url": "http://llm/files/r.png"}]}))
    assert (gen(ctx())).startswith("Not generated")
    assert not any(c.url.host == "evil.example" for c in fake.calls)


def test_url_download_is_capped(on, fake, monkeypatch):
    monkeypatch.setenv("IMAGE_GEN_MAX_BYTES", str(64 * 1024))
    fake.routes["GET llm/files/big.png"] = lambda r: httpx.Response(200, content=PNG + b"\x00" * (70 * 1024))
    on.replies.append(httpx.Response(200, json={"data": [{"url": "http://llm/files/big.png"}]}))
    out = gen(ctx())
    assert out.startswith("Not generated") and "more than" in out


# ── formats, size, errors ───────────────────────────────────────────────────

def test_format_not_allowed(on):
    on.replies.append(httpx.Response(200, json={"data": [{"b64_json": b64(GIF)}]}))
    out = gen(ctx())
    assert "format" in out and not store().by_conversation("c1")


def test_format_allowlist_is_configurable(on, monkeypatch):
    monkeypatch.setenv("IMAGE_GEN_FORMATS", "jpeg")
    assert "format" in gen(ctx())                      # the default fake answer is a PNG
    on.replies.append(httpx.Response(200, json={"data": [{"b64_json": b64(JPEG)}]}))
    assert (gen(ctx(turn="t2"))).startswith("Generated")


def test_response_too_large(on, monkeypatch):
    monkeypatch.setenv("IMAGE_GEN_MAX_BYTES", str(64 * 1024))
    on.replies.append(httpx.Response(200, json={"data": [{"b64_json": b64(PNG + b"\x00" * (80 * 1024))}]}))
    out = gen(ctx())
    assert out.startswith("Not generated") and "larger than" in out or "more than" in out


def test_garbage_answer(on):
    on.replies.append(httpx.Response(200, content=b"<html>nope</html>"))
    assert "without an image" in gen(ctx())
    on.replies.append(httpx.Response(200, json={"data": []}))
    assert "without an image" in gen(ctx(turn="t2"))


@pytest.mark.parametrize("status, text", [(401, "credentials"), (404, "not found"), (429, "rate-limiting"),
                                          (500, "failed (HTTP 500)")])
def test_backend_errors(on, status, text):
    on.replies.append(httpx.Response(status, json={"error": {"message": "boom"}}))
    out = gen(ctx())
    assert out.startswith("Not generated") and text in out


def test_provider_refusal_is_explained(on):
    on.replies.append(httpx.Response(400, json={"error": {"message": "content policy violation"}}))
    out = gen(ctx())
    assert "refused" in out and "content policy violation" in out


def test_timeout_mentions_model_loading(on):
    def boom(req):
        raise httpx.ReadTimeout("slow", request=req)
    on.replies.append(boom)
    out = gen(ctx())
    assert "did not answer within" in out and "loads" in out


def test_unreachable_backend(on):
    def boom(req):
        raise httpx.ConnectError("down", request=req)
    on.replies.append(boom)
    assert "not reachable" in gen(ctx())


# ── rate limit ──────────────────────────────────────────────────────────────

def test_no_limit_by_default(on):
    """SPEC §712: 0 = no limit, and it is the default."""
    assert image_gen.max_per_hour() == 0
    for i in range(12):
        assert (gen(ctx(turn=f"u{i}"))).startswith("Generated")
    assert len(on.seen) == 12


def test_limit_from_the_dashboard_value_and_env_wins(on, monkeypatch):
    from assist import instance
    instance._apply({"stored": {"image_gen_max_per_hour": 1}})
    try:
        assert image_gen.max_per_hour() == 1
        assert (gen(ctx(turn="a"))).startswith("Generated")
        assert "hourly limit of 1" in gen(ctx(turn="b"))
        monkeypatch.setenv("IMAGE_GEN_MAX_PER_HOUR", "0")         # the environment pins it: no limit
        assert image_gen.max_per_hour() == 0
        assert (gen(ctx(turn="c"))).startswith("Generated")
    finally:
        instance.reset()


def test_hourly_limit_per_person(on, monkeypatch):
    monkeypatch.setenv("IMAGE_GEN_MAX_PER_HOUR", "2")
    assert (gen(ctx(turn="a"))).startswith("Generated")
    assert (gen(ctx(turn="b"))).startswith("Generated")
    out = gen(ctx(turn="c"))
    assert "hourly limit of 2" in out and len(on.seen) == 2
    monkeypatch.setenv("IMAGE_GEN_USERS", "erin,cleo")
    assert (gen(ctx(CLEO, turn="d"))).startswith("Generated")      # another person has their own hour


def test_n_counts_as_images(on, monkeypatch):
    monkeypatch.setenv("IMAGE_GEN_MAX_PER_HOUR", "2")
    on.replies.append(httpx.Response(200, json={"data": [{"b64_json": b64(PNG)}, {"b64_json": b64(PNG)}]}))
    assert (gen(ctx(), n=2)).startswith("Generated")
    assert "hourly limit" in gen(ctx(turn="t2"))


# ── a paid alias ────────────────────────────────────────────────────────────

@pytest.fixture
def paid(on, monkeypatch):
    from assist import paid_models
    calls = {"budget": [], "record": []}
    monkeypatch.setenv("IMAGE_GEN_PAID", "1")
    monkeypatch.setattr(paid_models, "ensure_budget", lambda m, p: calls["budget"].append((m, p)))
    monkeypatch.setattr(paid_models, "record", lambda *a, **k: calls["record"].append(a))
    return calls


def test_paid_alias_asks_first(paid, on):
    c = ctx(text="draw a lighthouse")
    out = gen(c)
    assert out.startswith("NOT DONE YET") and on.seen == [] and c.confirm["tool"] == "generate_image"
    cid = c.confirm["id"]
    same_turn = gen(ctx(text="yes", turn="t1"), confirm_id=cid)
    assert "NEXT message" in same_turn and on.seen == []
    maybe = gen(ctx(text="what does it cost?", turn="t2"), confirm_id=cid)
    assert "not an explicit confirmation" in maybe and on.seen == []
    done = gen(ctx(text="yes", turn="t3"), confirm_id=cid)
    assert done.startswith("Generated") and len(on.seen) == 1
    assert paid["budget"] == [("local-image", "erin")] and len(paid["record"]) == 1
    assert paid["record"][0][:3] == ("erin", "local-image", "image_gen")
    again = gen(ctx(text="yes", turn="t4"), confirm_id=cid)
    assert "expired" in again and len(on.seen) == 1          # single use


def test_confirmation_of_someone_else_is_unknown(paid, on, monkeypatch):
    monkeypatch.setenv("IMAGE_GEN_USERS", "erin,cleo")
    c = ctx()
    gen(c)
    out = gen(ctx(CLEO, text="yes", turn="t2"), confirm_id=c.confirm["id"])
    assert "expired" in out and on.seen == []


def test_paid_budget_used_up(paid, on, monkeypatch):
    from assist import paid_models
    from assist.errors import ApiError

    def over(m, p):
        raise ApiError(402, "models.budget_exceeded", "monthly budget used up")
    c = ctx()
    gen(c)
    monkeypatch.setattr(paid_models, "ensure_budget", over)
    out = gen(ctx(text="yes", turn="t2"), confirm_id=c.confirm["id"])
    assert "monthly budget used up" in out and on.seen == []


def test_registered_paid_model_is_detected(on, monkeypatch):
    from assist import paid_models
    monkeypatch.setattr(paid_models, "is_paid", lambda m: m == "local-image")
    assert image_gen.is_paid()


# ── audit ───────────────────────────────────────────────────────────────────

def test_audit_line_has_no_prompt(on, caplog):
    caplog.set_level(logging.INFO, logger="brain-assist.image_gen")
    gen(ctx())
    on.replies.append(httpx.Response(500))
    gen(ctx(turn="t2"))
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "outcome=ok" in text and "outcome=backend_error" in text
    assert f"prompt_chars={len(SECRET)}" in text and "model=local-image" in text and "size=1024x1024" in text
    assert "SECRET-WORDS" not in text and "lighthouse" not in text
    assert "SECRET-WORDS" not in caplog.text


# ── the dashboard row and the packs ─────────────────────────────────────────

def test_dashboard_row_states(fake, monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("IMAGE_GEN", raising=False)
    row = integrations._image_gen_item()
    assert row["id"] == "image_gen" and row["name"] == "Generazione immagini" and row["state"] == "off"
    monkeypatch.setenv("IMAGE_GEN", "on")
    monkeypatch.delenv("IMAGE_MODEL", raising=False)
    assert integrations._image_gen_item()["state"] == "needs_action"
    monkeypatch.setenv("IMAGE_MODEL", "local-image")
    row = integrations._image_gen_item()
    assert row["state"] == "provided_by_server" and "local-image" in row["note"] and "mai usata" in row["note"]
    image_gen._note_use("local-image", True)
    row = integrations._image_gen_item()
    assert "riuscito" in row["note"] and row["checked_at"]
    assert "http" not in json.dumps(row) and "llm" not in json.dumps(row)


def test_the_integrations_route_lists_it(client, fake, monkeypatch):
    from conftest import bearer
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    monkeypatch.setenv("IMAGE_GEN", "on")
    monkeypatch.setenv("IMAGE_MODEL", "local-image")
    r = client.get("/v1/integrations", headers=bearer("sbmcp_alice"))
    assert r.status_code == 200
    assert any(i["id"] == "image_gen" for i in r.json()["items"])


def test_pack_words():
    from assist.tools import packs
    assert packs.pack_id_of("generate_image") == "images"
    rx = packs.PACKS["images"].words
    assert rx.search("Genera un'immagine di un faro") and rx.search("please generate an image of a cat")
    assert not rx.search("Come sto con le immagini del telefono?")


# ── SPEC §712: the composer's image mode ────────────────────────────────────

def test_allowed_models_lists_default_and_extras_only(on, monkeypatch):
    monkeypatch.setenv("IMAGE_MODELS", "cloud-img, local-image ,other")
    monkeypatch.setenv("IMAGE_MODELS_PAID", "cloud-img")
    rows = image_gen.allowed_models()
    assert [r["id"] for r in rows] == ["local-image", "cloud-img", "other"]
    assert [r["paid"] for r in rows] == [False, True, False]
    assert rows[0]["default"] and not rows[1]["default"]
    assert set(rows[0]) == {"id", "label", "paid", "default"}          # no key, URL or price


def test_resolve_model_refuses_arbitrary_alias(on):
    assert image_gen.resolve_model("") == ("local-image", "")
    alias, err = image_gen.resolve_model("gpt-whatever")
    assert alias == "" and "not available" in err


def test_the_chosen_model_is_sent_and_default_otherwise(on, monkeypatch):
    monkeypatch.setenv("IMAGE_MODELS", "alt-img")
    c = ctx()
    c.image_model = "alt-img"
    assert gen(c).startswith("Generated")
    assert on.seen[-1]["body"]["model"] == "alt-img"
    assert gen(ctx(turn="t2")).startswith("Generated")
    assert on.seen[-1]["body"]["model"] == "local-image"
    assert image_gen.model() == "local-image"                          # the override never leaks out of the call


def test_a_model_not_in_the_list_is_refused_before_any_request(on):
    c = ctx()
    c.image_model = "evil-alias"
    out = gen(c)
    assert out.startswith("Not generated") and on.seen == []


def test_the_language_model_cannot_pick_the_model_through_arguments(on, monkeypatch):
    monkeypatch.setenv("IMAGE_MODELS", "alt-img")
    assert gen(ctx(), model="alt-img").startswith("Generated")
    assert on.seen[-1]["body"]["model"] == "local-image"


def test_paid_alias_chosen_in_the_composer_needs_confirmation_and_keeps_its_model(on, monkeypatch):
    from assist import paid_models
    monkeypatch.setenv("IMAGE_MODELS", "cloud-img")
    monkeypatch.setenv("IMAGE_MODELS_PAID", "cloud-img")
    monkeypatch.setattr(paid_models, "ensure_budget", lambda *a, **k: None)
    monkeypatch.setattr(paid_models, "record", lambda *a, **k: None)
    c = ctx(turn="t1")
    c.image_model = "cloud-img"
    out = gen(c)
    assert out.startswith("NOT DONE YET") and on.seen == [] and c.confirm["tool"] == "generate_image"
    c2 = ctx(text="sì", turn="t2")
    assert gen(c2, confirm_id=c.confirm["id"]).startswith("Generated")
    assert on.seen[-1]["body"]["model"] == "cloud-img"


def test_offer_follows_flag_user_and_space(on, monkeypatch):
    got = image_gen.offer(ERIN)
    assert got["enabled"] and got["default"] == "local-image" and [m["id"] for m in got["models"]] == ["local-image"]
    assert image_gen.offer(CLEO) == {"enabled": False, "default": "", "models": []}
    monkeypatch.setenv("IMAGE_GEN", "off")
    assert image_gen.offer(ERIN)["enabled"] is False


def _app_user(fake, monkeypatch, tmp_path, user="erin"):
    monkeypatch.setenv("IMAGE_GEN", "on")
    monkeypatch.setenv("IMAGE_MODEL", "local-image")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("IMAGE_GEN_USERS", raising=False)
    image_gen.reset()
    fake.add_token("sbmcp_img", user, [user], name="app-" + user)
    return {"Authorization": "Bearer sbmcp_img"}


def test_image_models_endpoint(client, fake, monkeypatch, tmp_path):
    h = _app_user(fake, monkeypatch, tmp_path)
    d = client.get("/v1/app/image-models", headers=h).json()
    assert d["enabled"] and d["models"][0]["id"] == "local-image"
    monkeypatch.setenv("IMAGE_GEN", "off")
    assert client.get("/v1/app/image-models", headers=h).json() == {"enabled": False, "default": "", "models": []}
    assert client.get("/v1/app/image-models").status_code in (401, 403)


def test_image_mode_draws_without_the_model_deciding(client, fake, monkeypatch, tmp_path):
    h = _app_user(fake, monkeypatch, tmp_path)
    monkeypatch.setenv("IMAGE_MODELS", "alt-img")
    seen = []

    def route(req):
        seen.append(json.loads(req.content))
        return httpx.Response(200, json={"data": [{"b64_json": b64(PNG)}]})
    fake.routes["POST llm/v1/images/generations"] = route
    store()._conn().execute("DELETE FROM artifacts").connection.commit()
    fake.llm_reply("Fatto, eccola.")
    r = client.post("/v1/assist", json={"text": "un faro viola al tramonto", "mode": "image",
                                        "image_model": "alt-img"}, headers=h)
    assert r.status_code == 200, r.text
    d = r.json()
    assert seen and seen[0]["model"] == "alt-img" and seen[0]["prompt"] == "un faro viola al tramonto"
    assert d["timings"]["mode"] == "image" and d.get("artifacts")
    last = fake.llm_requests[-1]
    assert "ALREADY generated" in last["messages"][-1]["content"]
    msgs = client.get(f"/v1/history/conversations/{d['conversation_id']}", headers=h).json()["messages"]
    assert msgs[0]["mode"] == "image"


def test_image_mode_with_an_arbitrary_model_draws_nothing(client, fake, monkeypatch, tmp_path):
    h = _app_user(fake, monkeypatch, tmp_path)
    seen = []
    fake.routes["POST llm/v1/images/generations"] = lambda req: seen.append(1) or httpx.Response(200, json={})
    fake.llm_reply("Non posso.")
    r = client.post("/v1/assist", json={"text": "un faro", "mode": "image", "image_model": "gpt-x"}, headers=h)
    assert r.status_code == 200 and seen == []
    assert "no picture was made" in fake.llm_requests[-1]["messages"][-1]["content"]


def test_image_mode_when_off_says_so_and_draws_nothing(client, fake, monkeypatch, tmp_path):
    h = _app_user(fake, monkeypatch, tmp_path)
    monkeypatch.setenv("IMAGE_GEN", "off")
    seen = []
    fake.routes["POST llm/v1/images/generations"] = lambda req: seen.append(1) or httpx.Response(200, json={})
    fake.llm_reply("Non disponibile.")
    client.post("/v1/assist", json={"text": "un faro", "mode": "image"}, headers=h)
    assert seen == []
    assert "no picture was made" in fake.llm_requests[-1]["messages"][-1]["content"]


def test_image_mode_for_a_person_not_enabled_draws_nothing(client, fake, monkeypatch, tmp_path):
    h = _app_user(fake, monkeypatch, tmp_path, user="alice")
    seen = []
    fake.routes["POST llm/v1/images/generations"] = lambda req: seen.append(1) or httpx.Response(200, json={})
    fake.llm_reply("No.")
    client.post("/v1/assist", json={"text": "un faro", "mode": "image"}, headers=h)
    assert seen == []


def test_ws_image_mode_and_model_are_whitelisted():
    from assist.ws import _turn_image_model, _turn_mode
    assert _turn_mode({"mode": "image"}) == "image" and _turn_mode({"mode": "IMAGE"}) is None
    assert _turn_image_model({"image_model": " alt-img "}) == "alt-img"
    assert _turn_image_model({"image_model": ["x"]}) is None and _turn_image_model({}) is None


def test_image_mode_a_second_call_by_the_model_draws_nothing(client, fake, monkeypatch, tmp_path):
    h = _app_user(fake, monkeypatch, tmp_path)
    seen = []

    def route(req):
        seen.append(json.loads(req.content))
        return httpx.Response(200, json={"data": [{"b64_json": b64(PNG)}]})
    fake.routes["POST llm/v1/images/generations"] = route
    fake.llm_reply("", tool_calls=[("generate_image", {"prompt": "another one"})])   # the model insists
    fake.llm_reply("Fatto.")
    r = client.post("/v1/assist", json={"text": "un faro", "mode": "image"}, headers=h)
    assert r.status_code == 200, r.text
    assert len(seen) == 1 and seen[0]["prompt"] == "un faro"
    assert "already asked for its picture" in json.dumps(fake.llm_requests[-1], ensure_ascii=False)


def test_paid_image_mode_round_trip_through_real_turns(client, fake, monkeypatch, tmp_path):
    """First message in image mode with a paid alias: the Yes card. The person's «sì» (a normal message)
    reaches generate_image with the confirm_id and draws with that alias."""
    from assist import paid_models
    h = _app_user(fake, monkeypatch, tmp_path)
    monkeypatch.setenv("IMAGE_MODELS", "cloud-img")
    monkeypatch.setenv("IMAGE_MODELS_PAID", "cloud-img")
    monkeypatch.setattr(paid_models, "ensure_budget", lambda *a, **k: None)
    monkeypatch.setattr(paid_models, "record", lambda *a, **k: None)
    seen = []

    def route(req):
        seen.append(json.loads(req.content))
        return httpx.Response(200, json={"data": [{"b64_json": b64(PNG)}]})
    fake.routes["POST llm/v1/images/generations"] = route
    fake.llm_reply("Genero con il modello a pagamento. Procedo?")
    d = client.post("/v1/assist", json={"text": "un faro", "mode": "image", "image_model": "cloud-img"},
                    headers=h).json()
    assert seen == [] and d["confirm"]["tool"] == "generate_image"
    fake.llm_reply("", tool_calls=[("generate_image", {"confirm_id": d["confirm"]["id"]})])
    fake.llm_reply("Fatto.")
    r = client.post("/v1/assist", json={"text": "sì", "session_id": d["session_id"],
                                        "conversation_id": d["conversation_id"]}, headers=h)
    assert r.status_code == 200, r.text
    offered = [t["function"]["name"] for t in (fake.llm_requests[-2].get("tools") or [])]
    assert "generate_image" in offered, offered
    assert len(seen) == 1 and seen[0]["model"] == "cloud-img" and seen[0]["prompt"] == "un faro"


def test_models_saved_in_the_dashboard_feed_the_picker_and_the_environment_wins(on, monkeypatch):
    """SPEC §713: default, extra and paid aliases come from System > Instance when the environment
    does not pin them; an unset value falls back to the environment-free default (nothing)."""
    from assist import instance
    for k in ("IMAGE_MODEL", "IMAGE_MODELS", "IMAGE_MODELS_PAID"):
        monkeypatch.delenv(k, raising=False)
    assert image_gen.allowed_models() == []
    instance._apply({"stored": {"image_model": "local-image", "image_models": "cloud-img,alt",
                                "image_models_paid": "cloud-img"}})
    try:
        rows = {m["id"]: m for m in image_gen.allowed_models()}
        assert list(rows) == ["local-image", "cloud-img", "alt"]
        assert rows["cloud-img"]["paid"] and not rows["alt"]["paid"] and rows["local-image"]["default"]
        assert image_gen.resolve_model("cloud-img")[0] == "cloud-img"
        assert image_gen.resolve_model("not-listed")[0] == ""
        monkeypatch.setenv("IMAGE_MODEL", "pinned")          # the environment wins over the saved value
        assert image_gen.default_model() == "pinned"
    finally:
        instance._apply({"stored": {}})


# ── editing: `source_image` → POST /images/edits (SPEC §711.4) ───────────────

@pytest.fixture
def edit(on, fake, monkeypatch):
    monkeypatch.setenv("IMAGE_EDIT_MODEL", "local-image-edit")
    seen = []

    def route(req: httpx.Request) -> httpx.Response:
        seen.append({"content": req.content, "ctype": req.headers.get("content-type", ""),
                     "auth": req.headers.get("authorization")})
        return httpx.Response(200, json={"data": [{"b64_json": b64(PNG)}]})

    fake.routes["POST llm/v1/images/edits"] = route
    route.seen = seen
    return route


def photo(raw=JPEG):
    from assist import vision
    return vision.TurnImage(mime="image/jpeg", b64=b64(raw), source="upload", width=64, height=48,
                            nbytes=len(raw), ms=0.0)


def test_editing_is_off_without_an_edit_model(on):
    c = ctx()
    c.user_image = photo()
    out = gen(c, source_image="attached")
    assert "editing is not configured" in out and on.seen == []


def test_edit_the_attached_photo(edit, on):
    c = ctx(text="make the sky pink")
    c.user_image = photo()
    out = gen(c, prompt="make the sky pink, keep everything else", source_image="attached")
    assert out.startswith("Generated") and "edited from the attached photo" in out
    assert on.seen == [] and len(edit.seen) == 1                       # never the generations endpoint
    req = edit.seen[0]
    assert req["ctype"].startswith("multipart/form-data")
    assert b'name="image[]"' in req["content"] and JPEG in req["content"]
    assert b'name="model"' in req["content"] and b"local-image-edit" in req["content"]
    assert b'name="size"' not in req["content"]                        # the photo keeps its own shape
    assert len(store().by_conversation("c1")) == 1


def test_edit_without_a_photo(edit):
    out = gen(ctx(), source_image="attached")
    assert "no photo attached" in out and edit.seen == []


def test_composer_image_mode_with_a_photo_edits_it(edit, on):
    c = ctx(text="same but at night")
    c.image_mode, c.user_image = True, photo()
    out = gen(c, prompt="same scene at night")
    assert "edited from the attached photo" in out and len(edit.seen) == 1 and on.seen == []


def test_edit_an_earlier_picture_of_this_conversation(edit):
    out1 = gen(ctx(turn="t1"), n=1)
    assert out1.startswith("Generated")
    art = store().by_conversation("c1")[0]
    out2 = gen(ctx(turn="t2"), prompt="make it red", source_image=art["id"])
    assert "edited from an earlier picture" in out2 and len(edit.seen) == 1
    assert len(store().by_conversation("c1")) == 2


def test_another_conversations_picture_is_not_found(edit):
    other = store().create("c2", "erin", "html", "x", '<img src="data:image/png;base64,%s">' % b64(PNG))
    out = gen(ctx(), source_image=other["id"])
    assert "not found in this conversation" in out and edit.seen == []


def test_bad_source_image_value(edit):
    assert "source_image must be" in gen(ctx(), source_image="../../etc/passwd") and edit.seen == []


def test_paid_edit_keeps_the_photo_until_the_yes(edit, on, monkeypatch):
    from assist import paid_models
    monkeypatch.setenv("IMAGE_MODELS_PAID", "local-image-edit")
    monkeypatch.setattr(paid_models, "ensure_budget", lambda m, p: None)
    monkeypatch.setattr(paid_models, "record", lambda *a, **k: None)
    c = ctx(text="edit my photo")
    c.user_image = photo()
    out = gen(c, source_image="attached")
    assert out.startswith("NOT DONE YET") and "foto viene inviata" in c.confirm["text"] and edit.seen == []
    done = gen(ctx(text="yes", turn="t2"), confirm_id=c.confirm["id"])         # no photo on this turn
    assert done.startswith("Generated") and len(edit.seen) == 1 and JPEG in edit.seen[0]["content"]


def test_the_tool_declares_source_image():
    p = REGISTRY["generate_image"].parameters["properties"]
    assert "source_image" in p and "source_image" in REGISTRY["generate_image"].idem_fields
