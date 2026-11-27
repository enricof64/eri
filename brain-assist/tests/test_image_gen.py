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
