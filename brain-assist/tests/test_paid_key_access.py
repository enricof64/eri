"""The chat key must be able to use every paid model (regression 2026-11-16: LiteLLM 403 «not available for
this API key», because `/model/new` never touched the key's `models`). A stateful in-process LiteLLM stub:
deployments with access groups, a key with a `models` list, `/v1/models` that expands groups like the real one."""
import asyncio
import json

import httpx
import pytest

from assist import llm, model_registry, paid_models
from assist.errors import ApiError

from conftest import bearer
from test_code import APP, code_env  # noqa: F401 (fixture)
from test_code_p3 import WEB, _add_model, _add_provider, paid_env  # noqa: F401 (fixture)

GROUP = "eri-paid"
LOCAL = ["eri-high", "eri-nothink", "jarvis"]


class StubLiteLLM:
    def __init__(self, fake, key_models=None, patch_ok=True):
        self.deploy = {}                       # litellm id -> body
        self.key_models = list(LOCAL if key_models is None else key_models)
        self.updates = []
        self.patch_ok = patch_ok
        self.admin_ok = True
        r = fake.routes
        r["POST llm/model/new"] = self.new
        r["POST llm/model/delete"] = self.delete
        r["GET llm/model/info"] = self.info
        r["GET llm/key/info"] = self.key_info
        r["POST llm/key/update"] = self.key_update
        r["GET llm/v1/models"] = self.v1_models
        r["PATCH llm/model/{id}/update"] = self.noop
        self.fake = fake

    def _auth(self, req):
        return req.headers["authorization"] == "Bearer admin-fake" and self.admin_ok

    drop_groups = False

    def new(self, req):
        if not self._auth(req):
            return httpx.Response(401, json={"error": {"message": "bad key"}})
        body = json.loads(req.content)
        if self.drop_groups:                    # a LiteLLM that does not keep access_groups
            body["model_info"].pop("access_groups", None)
        self.news = getattr(self, "news", 0) + 1
        self.deploy[body["model_info"]["id"]] = body
        return httpx.Response(200, json={})

    def delete(self, req):
        self.deploy.pop(json.loads(req.content)["id"], None)
        return httpx.Response(200, json={})

    def info(self, req):
        if not self._auth(req):
            return httpx.Response(401, json={})
        return httpx.Response(200, json={"data": [{"model_name": b["model_name"], "model_info": b["model_info"]}
                                                  for b in self.deploy.values()]})

    def key_info(self, req):
        assert "key" not in req.url.params and req.headers["authorization"] == "Bearer k"   # asks as itself
        return httpx.Response(200, json={"info": {"models": list(self.key_models)}})

    def key_update(self, req):
        body = json.loads(req.content)
        self.updates.append(body)
        self.key_models = body["models"]
        return httpx.Response(200, json={})

    def noop(self, req):
        return httpx.Response(404)

    def v1_models(self, req):
        ids = set(self.key_models) if self.key_models else {b["model_name"] for b in self.deploy.values()}
        for b in self.deploy.values():
            if set(b["model_info"].get("access_groups") or []) & set(self.key_models):
                ids.add(b["model_name"])
        return httpx.Response(200, json={"data": [{"id": i} for i in sorted(ids)]})

    def patch(self, lid, req):
        if not self.patch_ok:
            return httpx.Response(500, json={})
        self.patched = json.loads(req.content)["model_info"]
        self.deploy[lid]["model_info"].update(self.patched)
        return httpx.Response(200, json={})


@pytest.fixture
def stub(fake, code_env, paid_env):  # noqa: F811
    s = StubLiteLLM(fake)
    # PATCH has the deployment id in the path: route by prefix through the fake's handler
    orig = fake.handler

    def handler(req):
        if req.method == "PATCH" and req.url.path.startswith("/model/") and req.url.path.endswith("/update"):
            fake.calls.append(req)
            return s.patch(req.url.path.split("/")[2], req)
        return orig(req)
    from assist import http
    http.reset(httpx.MockTransport(handler))
    return s


def test_adding_a_model_tags_it_and_grants_the_key_the_group_once(client, stub):
    pid = _add_provider(client).json()["id"]
    assert _add_model(client, pid).status_code == 200
    dep = next(iter(stub.deploy.values()))
    assert dep["model_info"]["access_groups"] == [GROUP]
    assert stub.key_models == LOCAL + [GROUP]                       # appended, nothing dropped, no list per model
    # a second model reuses the group: no second key update
    _add_model(client, pid, upstream="claude-test-2")
    assert stub.key_models.count(GROUP) == 1 and len(stub.updates) == 1
    mid = f"{pid}/claude-test-1"
    h = client.get("/v1/models/paid/health", headers=WEB).json()
    row = next(m for m in h["models"] if m["id"] == mid)
    assert row["registered"] is True and row["key_allowed"] is True


def test_the_key_is_never_replaced_by_an_empty_list(client, stub):
    stub.key_models = []                                             # no list = every model: left alone
    pid = _add_provider(client).json()["id"]
    _add_model(client, pid)
    assert stub.key_models == [] and stub.updates == []


def test_reconcile_after_a_key_reset_and_old_deployments(client, stub):
    pid = _add_provider(client).json()["id"]
    _add_model(client, pid)
    lid = next(iter(stub.deploy))
    stub.deploy[lid]["model_info"].pop("access_groups")             # a deployment from before the fix
    stub.key_models = list(LOCAL)                                   # the key was reset
    r = client.post("/v1/models/paid/reconcile", headers=WEB).json()
    assert r["ok"] is True and r["key"] == "granted" and r["deployments"]["fixed"] == 1
    assert stub.patched["eri_paid"] is True and stub.patched["id"] == lid and stub.patched["eri_provider"] == pid
    assert stub.deploy[lid]["model_info"]["access_groups"] == [GROUP] and GROUP in stub.key_models
    assert client.post("/v1/models/paid/reconcile", headers=WEB).json()["key"] == "ok"      # idempotent


def test_patch_refused_falls_back_to_reregistering(client, stub):
    pid = _add_provider(client).json()["id"]
    _add_model(client, pid)
    lid = next(iter(stub.deploy))
    stub.deploy[lid]["model_info"].pop("access_groups")
    stub.patch_ok = False
    r = client.post("/v1/models/paid/reconcile", headers=WEB).json()
    assert r["deployments"]["fixed"] == 1
    (new,) = stub.deploy.values()
    assert new["model_info"]["access_groups"] == [GROUP] and new["model_info"]["id"] != lid
    assert paid_models.models()[0]["litellm_id"] == new["model_info"]["id"]


def test_reregister_adds_the_new_deployment_before_deleting_the_old_one(client, stub, fake):
    pid = _add_provider(client).json()["id"]
    _add_model(client, pid)
    lid = next(iter(stub.deploy))
    stub.deploy[lid]["model_info"].pop("access_groups")
    stub.patch_ok = False
    order = []
    orig_new, orig_del = stub.new, stub.delete
    fake.routes["POST llm/model/new"] = lambda req: (order.append("new"), orig_new(req))[1]
    fake.routes["POST llm/model/delete"] = lambda req: (order.append("delete"), orig_del(req))[1]
    asyncio.run(paid_models.reconcile())
    assert order == ["new", "delete"]
    # and when the new registration fails nothing is lost: the old deployment stays, the row says why
    paid_models._regrouped.clear()
    (cur,) = stub.deploy.values()
    cur["model_info"].pop("access_groups")
    fake.routes["POST llm/model/new"] = lambda req: httpx.Response(500, json={})
    r = asyncio.run(paid_models.reconcile())
    assert r["ok"] is False and len(stub.deploy) == 1
    assert paid_models.models()[0]["synced"] == 0 and paid_models.models()[0]["last_error"].startswith("re-register")


def test_a_litellm_that_drops_access_groups_is_reregistered_once_not_every_hour(client, stub):
    pid = _add_provider(client).json()["id"]
    _add_model(client, pid)
    lid = next(iter(stub.deploy))
    stub.deploy[lid]["model_info"].pop("access_groups")
    stub.patch_ok = False
    stub.drop_groups = True
    before = stub.news
    r1 = asyncio.run(paid_models.reconcile())
    r2 = asyncio.run(paid_models.reconcile())
    r3 = asyncio.run(paid_models.reconcile())
    assert stub.news - before == 1                                   # one re-registration, ever, in this process
    assert r1["deployments"]["not_kept"] == 1 and r1["ok"] is False and "access_groups" in r1["error"]
    assert r3["ok"] is False


def test_a_failed_reconcile_does_not_paint_every_model_red(client, stub, fake):
    pid = _add_provider(client).json()["id"]
    _add_model(client, pid)
    stub.admin_ok = False                                            # startup race / master-key install
    stub.key_models = list(LOCAL)
    r = asyncio.run(paid_models.reconcile())
    assert r["ok"] is False and "admin key" in r["error"]
    assert paid_models.models()[0]["last_error"] is None


def test_a_key_that_already_sees_the_paid_models_is_not_touched(client, stub):
    pid = _add_provider(client).json()["id"]
    _add_model(client, pid)
    stub.updates.clear()
    stub.key_models = ["some-other-group-that-covers-it"]
    for b in stub.deploy.values():
        b["model_info"]["access_groups"] = ["some-other-group-that-covers-it"]
    assert asyncio.run(paid_models.ensure_key_group()) == "ok" and stub.updates == []


def test_concurrent_adds_grant_the_group_once(client, stub):
    pid = _add_provider(client).json()["id"]
    _add_model(client, pid)
    stub.key_models = list(LOCAL)

    async def go():
        return await asyncio.gather(*[paid_models.ensure_key_group() for _ in range(6)])
    res = asyncio.run(go())
    assert sorted(res) == ["granted"] + ["ok"] * 5
    assert stub.key_models == LOCAL + [GROUP]


def test_a_failing_admin_key_is_a_clear_error_and_nothing_is_stored(client, stub):
    stub.admin_ok = False
    pid = _add_provider(client).json()["id"]
    r = _add_model(client, pid)
    assert r.status_code == 502 and r.json()["error"]["code"] == "models.litellm_admin"
    assert "admin key" in r.json()["error"]["message"] and paid_models.models() == []


def test_key_update_refused_is_visible_in_the_model_row(client, stub, fake):
    fake.routes["POST llm/key/update"] = lambda req: httpx.Response(500, json={})
    pid = _add_provider(client).json()["id"]
    assert _add_model(client, pid).status_code == 200
    row = paid_models.models()[0]
    assert row["last_error"].startswith("key access:")
    h = client.get("/v1/models/paid/health", headers=WEB).json()
    assert h["models"][0]["key_allowed"] is False and h["models"][0]["last_error"].startswith("key access:")
    assert "sk-ant" not in json.dumps(h) and "admin-fake" not in json.dumps(h)


def test_health_is_for_the_web_owner_only(client, stub, fake):
    assert client.get("/v1/models/paid/health", headers=APP).status_code == 403
    fake.add_token("sbmcp_cleo", "cleo+family", ["cleo", "family"], name="app-cleo")
    assert client.get("/v1/models/paid/health", headers=bearer("sbmcp_cleo")).status_code == 403


def test_another_person_still_cannot_use_a_paid_model_through_the_key(client, stub, fake):
    """The group widens what the KEY may call, not who may ask: the per-person gate is ours."""
    pid = _add_provider(client).json()["id"]
    _add_model(client, pid, uses=("chat",))
    mid = f"{pid}/claude-test-1"
    fake.add_token("sbmcp_cleo", "cleo+family", ["cleo", "family"], name="app-cleo")
    fake.llm_reply("ciao")
    r = client.post("/v1/assist", json={"text": "ciao", "model": mid}, headers=bearer("sbmcp_cleo"))
    assert r.status_code == 200 and fake.llm_requests[-1]["model"] != mid
    assert not model_registry.chat_model_ok("cleo", mid, "cleo")
    assert not any(m["id"] == mid for m in client.get("/v1/models/registry?use=code",
                                                       headers=bearer("sbmcp_cleo")).json()["results"])


# ── what the person sees ──

def _llm_says(fake, status, text):
    from assist import http
    orig = fake.handler

    def handler(req):
        if req.url.path == "/v1/chat/completions":
            return httpx.Response(status, text=text)
        return orig(req)
    http.reset(httpx.MockTransport(handler))

RAW = ('{"error":{"message":"The requested model \'pb609/deepseek/x\' is not available for this API key, or '
       'the model name is invalid. Check the models available to you and try again.","type":"invalid_request"}}')


def test_a_403_becomes_a_short_message_not_the_provider_json(client, fake):
    _llm_says(fake, 403, RAW)
    with pytest.raises(ApiError) as e:
        asyncio.run(llm.chat([{"role": "user", "content": "x"}], None, "pb609/deepseek/x"))
    assert e.value.code == "llm.model_unavailable"
    assert "invalid_request" not in e.value.message and "LiteLLM" not in e.value.message
    assert "Impostazioni" in e.value.message
    assert paid_models._call_errors["pb609/deepseek/x"]["status"] == 403


def test_the_same_in_a_stream_and_in_english(client, fake, monkeypatch):
    monkeypatch.setenv("ASSIST_LANG", "en")
    _llm_says(fake, 400, RAW)

    async def go():
        async for _ in llm.chat_stream([{"role": "user", "content": "x"}], None, "pb609/deepseek/x"):
            pass
    with pytest.raises(ApiError) as e:
        asyncio.run(go())
    assert e.value.code == "llm.model_unavailable" and "Settings" in e.value.message and "{" not in e.value.message


def test_other_errors_carry_no_provider_text_and_context_errors_keep_theirs(fake):
    _llm_says(fake, 429, '{"secret":"provider json"}')
    with pytest.raises(ApiError) as e:
        asyncio.run(llm.chat([{"role": "user", "content": "x"}], None, "m"))
    assert e.value.code == "llm.error" and "provider json" not in e.value.message and "429" in e.value.message
    _llm_says(fake, 400, "request (9000 tokens) exceeds the available context size (4096 tokens)")
    with pytest.raises(ApiError) as e:
        asyncio.run(llm.chat([{"role": "user", "content": "x"}], None, "m"))
    assert e.value.code == "llm.context" and "4096" in e.value.message


def test_selecting_models_enables_them_and_removing_disables_them(client, stub, fake):
    """The owner's rule: what is ticked in Settings -> Models is usable by ERI's key; what is unticked is not."""
    fake.routes["GET openrouter.test/api/v1/models"] = lambda req: httpx.Response(200, json={"data": [
        {"id": f"vendor/m{i}", "name": f"M{i}", "context_length": 100000,
         "pricing": {"prompt": "0.000003", "completion": "0.000015"}} for i in (1, 2)]})
    pid = _add_provider(client, kind="openrouter", key="sk-or-FAKE-000000000000000000000").json()["id"]
    sel = lambda ups: client.post(f"/v1/models/paid/providers/{pid}/selection", headers=WEB, json={"upstreams": ups})
    assert sel(["vendor/m1", "vendor/m2"]).status_code == 200
    seen = lambda: {m["id"] for m in client.get("/v1/models/paid/health", headers=WEB).json()["models"]
                    if m["key_allowed"] and m["registered"]}
    assert seen() == {f"{pid}/vendor/m1", f"{pid}/vendor/m2"}
    assert sel(["vendor/m1"]).status_code == 200
    assert seen() == {f"{pid}/vendor/m1"}
    assert {b["model_name"] for b in stub.deploy.values()} == {f"{pid}/vendor/m1"}
