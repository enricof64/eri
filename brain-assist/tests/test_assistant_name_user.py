# SPDX-License-Identifier: MPL-2.0
"""The assistant's name per person: user > instance > ERI, on /v1/me, PUT /v1/me/assistant-name and config.assistant_name().
Fictional people and names only."""
import httpx
import pytest

from assist import brain, config, instance
from test_proxy_identity import EMAILS, SECRET, hdr

USERS = [
    {"user_id": "alice", "display_name": "Alice", "kind": "human", "memberships": [], "assistant_name": "Nova"},
    {"user_id": "bob", "display_name": "Bob", "kind": "human", "memberships": []},
    {"user_id": "carl", "display_name": "Carl", "kind": "human", "memberships": [], "assistant_name": "<b>Luna</b>"},
]


@pytest.fixture
def world(fake, monkeypatch):
    monkeypatch.setenv("ASSIST_PROXY_SECRET", SECRET)
    monkeypatch.delenv("ASSISTANT_NAME", raising=False)
    fake.users = USERS
    puts = []
    for e, v in EMAILS.items():
        fake.routes[f"GET mem0/v1/users/by-email/{e}"] = lambda req, v=v: httpx.Response(200, json=v)

    def put(req: httpx.Request) -> httpx.Response:
        import json
        body = json.loads(req.content)
        puts.append((req.url.path, body))
        if body["name"] == "Zed":
            return httpx.Response(422, json={"detail": "x"}, headers={"X-Error-Code": "assistant_name.reserved"})
        for u in USERS:
            if req.url.path.endswith(f"/{u['user_id']}/assistant-name"):
                u["assistant_name"] = body["name"]
        return httpx.Response(200, json={"assistant_name": body["name"]})

    fake.routes["PUT mem0/v1/internal/users/bob/assistant-name"] = put
    fake.routes["PUT mem0/v1/internal/users/alice/assistant-name"] = put
    fake.puts = puts
    brain._REG.update(exp=0.0, users={}, primary="")
    instance.reset()
    config.reset()
    yield fake
    for u in USERS:
        if u["user_id"] == "alice":
            u["assistant_name"] = "Nova"
        if u["user_id"] == "bob":
            u.pop("assistant_name", None)


def me(client, email="alice@example.org"):
    return client.get("/v1/me", headers=hdr(email)).json()


def test_user_beats_instance_beats_default(client, world, monkeypatch):
    assert (me(client)["assistant_name"], me(client)["assistant_name_source"]) == ("Nova", "user")
    assert (me(client, "bob@example.org")["assistant_name"], me(client, "bob@example.org")["assistant_name_source"]) == ("ERI", "default")
    monkeypatch.setenv("ASSISTANT_NAME", "Ada")
    config.reset()
    b = me(client, "bob@example.org")
    assert (b["assistant_name"], b["assistant_name_source"]) == ("Ada", "instance")
    assert me(client)["assistant_name"] == "Nova"              # the person's own still wins


def test_a_stored_name_that_is_not_clean_is_never_served(client, world):
    brain._REG.update(exp=0.0)
    import asyncio
    asyncio.run(brain.registry())
    assert config.assistant_name("carl") == "ERI" and config.assistant_name_source("carl") == "default"


def test_assistant_name_follows_the_current_person(client, world):
    import asyncio
    asyncio.run(brain.registry())
    assert config.assistant_name() == "ERI"                    # nobody in particular
    tok = config.use_person("Alice")
    try:
        assert config.assistant_name() == "Nova"
        assert config.assistant_name("bob") == "ERI"            # an explicit person wins over the current one
    finally:
        config.CURRENT_PERSON.reset(tok)


def test_put_sets_the_callers_own_name(client, world):
    r = client.put("/v1/me/assistant-name", headers=hdr("bob@example.org"), json={"name": "  Mary  Ann "})
    assert r.status_code == 200, r.text
    assert world.puts == [("/v1/internal/users/bob/assistant-name", {"name": "Mary Ann"})]
    assert r.json() == {"user_id": "bob", "assistant_name": "Mary Ann", "assistant_name_source": "user"}
    assert me(client, "bob@example.org")["assistant_name"] == "Mary Ann"


def test_put_null_or_empty_clears(client, world):
    for body in ({"name": None}, {"name": "  "}, {}):
        r = client.put("/v1/me/assistant-name", headers=hdr("alice@example.org"), json=body)
        assert r.status_code == 200 and world.puts[-1][1] == {"name": None}
        assert r.json()["assistant_name"] == "ERI" and r.json()["assistant_name_source"] == "default"
        for u in USERS:
            if u["user_id"] == "alice":
                u["assistant_name"] = "Nova"
        brain._REG["exp"] = 0.0


@pytest.mark.parametrize("bad,code", [("<x>", "invalid_chars"), ("No\u202eva", "invalid_chars"), ("a" * 25, "too_long"),
                                      ("42", "no_letter"), ("Admin", "reserved")])
def test_put_refuses_bad_names_with_a_stable_code_and_never_calls_upstream(client, world, bad, code):
    r = client.put("/v1/me/assistant-name", headers=hdr("bob@example.org"), json={"name": bad})
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == f"assistant_name.{code}"
    assert world.puts == []


def test_an_upstream_refusal_keeps_its_code(client, world):
    # the validator here and in eri-brain-api are the same file; if eri-brain-api still refuses, the code is passed on
    r = client.put("/v1/me/assistant-name", headers=hdr("bob@example.org"), json={"name": "Zed"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "assistant_name.reserved"


def test_put_needs_a_signed_in_person(client, world):
    assert client.put("/v1/me/assistant-name", json={"name": "Nova"}).status_code == 401


def test_the_dependency_makes_the_person_current_inside_an_endpoint(client, world):
    """A route that never names the person still words things under theirs: assistant_name() with no argument."""
    from fastapi import Depends, FastAPI
    from fastapi.testclient import TestClient
    from assist.auth import require_principal

    probe = FastAPI()

    @probe.get("/probe")
    async def _probe(_p=Depends(require_principal)):
        return {"name": config.assistant_name(), "who": config.CURRENT_PERSON.get()}

    c = TestClient(probe)
    assert c.get("/probe", headers=hdr("alice@example.org")).json() == {"name": "Nova", "who": "alice"}
    assert c.get("/probe", headers=hdr("bob@example.org")).json() == {"name": "ERI", "who": "bob"}


def test_a_voice_connection_speaks_under_the_persons_name(client, world, monkeypatch):
    import json
    from assist import orchestrator
    seen = []

    async def fake_prewarm(p, sess, car=False):
        seen.append((config.CURRENT_PERSON.get(), config.assistant_name()))

    monkeypatch.setattr(orchestrator, "prewarm", fake_prewarm)
    with client.websocket_connect("/v1/assist/ws", headers=hdr("alice@example.org")) as ws:
        ws.send_text(json.dumps({"type": "hello", "client": "chat", "tts": False}))
        assert json.loads(ws.receive_text())["type"] == "ready"
    assert seen == [("alice", "Nova")]


def test_a_rename_made_elsewhere_shows_within_seconds_not_ten_minutes(client, world):
    """An admin edit in eri-brain-api never passes through PUT /v1/me/assistant-name: the stamp probe catches it."""
    import asyncio
    stamp = {"v": "s1"}
    world.routes["GET mem0/v1/internal/users/stamp"] = lambda req: httpx.Response(200, json={"stamp": stamp["v"]})
    asyncio.run(brain.registry())
    assert config.assistant_name("alice") == "Nova"
    for u in USERS:
        if u["user_id"] == "alice":
            u["assistant_name"] = "Luna"
    asyncio.run(brain.registry())                       # inside the probe interval: still the cached one
    assert config.assistant_name("alice") == "Nova"
    brain._REG["chk"] = 0.0
    asyncio.run(brain.registry())                       # same stamp: no re-read
    assert config.assistant_name("alice") == "Nova"
    stamp["v"] = "s2"
    brain._REG["chk"] = 0.0
    asyncio.run(brain.registry())                       # stamp moved: re-read at once
    assert config.assistant_name("alice") == "Luna"


def test_a_missing_stamp_route_keeps_the_ttl_behaviour(client, world):
    import asyncio
    asyncio.run(brain.registry())
    brain._REG["chk"] = 0.0
    asyncio.run(brain.registry())
    assert config.assistant_name("alice") == "Nova"
