# SPDX-License-Identifier: AGPL-3.0-only
"""Multi-user isolation in brain-assist (audit 2026-10-11, PR 7).

Findings 11 (readable vs writable scopes), 12 (location routes), 14 (shared
conversations), 18 (ERI Code clients), 24 (push endpoints), 25 (partner home
perimeter), 26 (/v1/app/system errors, stored principals).

Registry of these tests: erin (admin, member of family), cleo (member of
family), carol (no group), family (shared), assistant (agent). Cleo's token
carries a `reader` grant on assistant, like the live cleo -> assistant grant.
"""
import asyncio
import json

import httpx
import pytest

from conftest import bearer
from assist import brain
from assist.auth import Principal, current_scope, writable_scopes
from assist.errors import ApiError

USERS = [
    {"user_id": "erin", "display_name": "Erin", "kind": "human", "is_admin": True,
     "memberships": ["family"]},
    {"user_id": "cleo", "display_name": "Cleo", "kind": "human", "memberships": ["family"]},
    {"user_id": "carol", "display_name": "Carol", "kind": "human", "memberships": []},
    {"user_id": "family", "display_name": "Famiglia", "kind": "shared"},
    {"user_id": "assistant", "display_name": "Assistant", "kind": "agent"},
]
E, C, K, ALL, FAM = (bearer("sbmcp_erin"), bearer("sbmcp_cleo"), bearer("sbmcp_carol"),
                     bearer("sbmcp_all"), bearer("sbmcp_fam"))


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def reg(fake):
    fake.users = USERS
    fake.add_token("sbmcp_erin", "erin+family", ["erin", "family"], name="app-erin-pixel9")
    fake.add_token("sbmcp_cleo", "cleo+family", ["cleo", "family", "assistant"], name="app-cleo-s24")
    # carol's token lists family, but the registry says she is not a member
    fake.add_token("sbmcp_carol", "carol+family", ["carol", "family"], name="app-carol")
    fake.add_token("sbmcp_all", "all", ["all"], name="internal")
    fake.add_token("sbmcp_fam", "family", ["family"], name="wa-famiglia")
    return fake


def _record(fake, key, body=None):
    seen = []

    def h(req):
        seen.append(req)
        return httpx.Response(200, json=body if body is not None else {"results": [], "id": "x"})
    fake.routes[key] = h
    return seen


# ── finding 11: readable vs writable ────────────────────────────────────────

def test_writable_scopes_rule():
    r = {"users": {u["user_id"]: u for u in USERS}}
    assert writable_scopes("cleo", ("cleo", "family", "assistant"), r) == ("cleo", "family")
    assert writable_scopes("carol", ("carol", "family"), r) == ("carol",)
    assert writable_scopes("erin", ("erin", "family"), r) == ("erin", "family")
    assert writable_scopes("family", ("family",), r) == ("family",)
    assert writable_scopes("cleo", ("cleo", "family"), {}) == ("cleo",)   # cold registry


def test_owner_writes_own_agent_scope_reader_does_not():
    users = {u["user_id"]: dict(u) for u in USERS}
    users["assistant"]["owner_id"] = "erin"
    users["cleo-agents"] = {"user_id": "cleo-agents", "kind": "agent", "owner_id": "cleo"}
    r = {"users": users}
    assert writable_scopes("erin", ("erin", "family", "assistant"), r) == ("erin", "family", "assistant")
    assert writable_scopes("cleo", ("cleo", "assistant", "cleo-agents"), r) == ("cleo", "cleo-agents")


@pytest.mark.parametrize("tok,uid,code", [
    (C, "cleo", 200), (C, "family", 200), (C, "assistant", 403), (C, "erin", 403),
    (E, "erin", 200), (E, "family", 200), (E, "cleo", 403),
    (K, "carol", 200), (K, "family", 403),
    (ALL, "cleo", 200), (ALL, "assistant", 200),
    (FAM, "family", 200), (FAM, "erin", 403),
])
def test_memory_write_needs_a_writable_scope(client, reg, tok, uid, code):
    seen = _record(reg, "POST mem0/v1/memories/")
    _record(reg, "POST mem0/v1/journal/")
    r = client.post("/v1/app/memories", headers=tok, json={"text": "x", "user_id": uid})
    assert r.status_code == code, r.text
    assert len(seen) == (1 if code == 200 else 0)
    r = client.post("/v1/app/journal", headers=tok, json={"text": "x", "user_id": uid})
    assert r.status_code == code, r.text


def test_reader_grant_still_reads(client, reg):
    seen = _record(reg, "GET mem0/v1/memories/")
    r = client.get("/v1/app/memories?user_id=assistant", headers=C)
    assert r.status_code == 200 and seen[0].url.params["user_id"] == "assistant"
    r = client.post("/v1/app/memories", headers=C, json={"text": "x", "user_id": "assistant"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "scope.read_only"


@pytest.mark.parametrize("owner,code", [("assistant", 403), ("cleo", 200), ("family", 200),
                                        ("erin", 404)])
def test_memory_patch_delete_by_owner(client, reg, owner, code):
    reg.routes["GET mem0/v1/memories/m1"] = lambda r: httpx.Response(
        200, json={"id": "m1", "memory": "x", "user_id": owner})
    acted = _record(reg, "PATCH mem0/v1/memories/m1", {"status": "ok"})
    reg.routes["DELETE mem0/v1/memories/m1"] = reg.routes["PATCH mem0/v1/memories/m1"]
    assert client.patch("/v1/app/memories/m1", headers=C, json={"text": "y"}).status_code == code
    assert client.delete("/v1/app/memories/m1", headers=C).status_code == code
    assert len(acted) == (2 if code == 200 else 0)
    # reading it is still allowed for a readable owner
    assert client.get("/v1/app/memories/m1", headers=C).status_code == (404 if owner == "erin" else 200)


def test_remember_and_journal_tools_refuse_read_only_scopes(reg):
    from assist.tools import REGISTRY, ToolContext
    run(brain.registry())
    p = run(_principal("sbmcp_cleo"))
    assert p.writable == ("cleo", "family")
    for name, args in (("remember", {"fact": "x", "user_id": "assistant"}),
                       ("journal_note", {"text": "x", "user_id": "assistant"})):
        with pytest.raises(ApiError) as e:
            run(REGISTRY[name].handler(ToolContext(principal=p), args))
        assert e.value.code == "scope.read_only"


async def _principal(tok):
    from assist.auth import verify_token
    return await verify_token(tok)


def test_app_tasks_resolve_the_callers_own_store(client, reg, monkeypatch):
    # /v1/app/tasks reads the store of the token's OWN user, never the primary's:
    # a reader grant on the primary user does not reach the primary's tasks
    from assist.tasks import resolve
    seen = []

    async def _resolve(user_id):
        seen.append(user_id)
        return resolve.Resolved(None, "", "not_linked")
    monkeypatch.setattr(resolve, "resolve", _resolve)
    reg.add_token("sbmcp_cr", "cleo+family", ["cleo", "family", "erin"], name="app-cleo-x")
    assert client.get("/v1/app/tasks", headers=bearer("sbmcp_cr")).status_code == 503
    assert client.get("/v1/app/tasks", headers=C).status_code == 503
    assert seen and set(seen) == {"cleo"}


# ── finding 12: location app routes ─────────────────────────────────────────

@pytest.fixture
def where(reg, monkeypatch, tmp_path):
    from assist import location, notify
    monkeypatch.setenv("LOCATION_SHARING_STORE", str(tmp_path / "sharing.json"))
    monkeypatch.setenv("LOCATION_LOOKUP_LOG", str(tmp_path / "lookups.jsonl"))
    monkeypatch.delenv("LOCATION_SHARE_DEFAULT_USERS", raising=False)
    location.reset_state()
    cur = _record(reg, "GET mem0/v1/location/current",
                  {"found": True, "lat": 1, "lon": 2, "age_seconds": 60})
    pts = _record(reg, "GET mem0/v1/location/points", {"points": []})
    sent = []

    async def fake_notify(user_id, payload, channel=None, *, category=None, source=None, app=None):
        sent.append(user_id)
        return notify.DeliveryResult(user_id, "message", "push", delivered=True, channels={})
    monkeypatch.setattr(notify, "notify", fake_notify)
    return {"current": cur, "points": pts, "notified": sent}


def test_location_routes_self_always(client, where):
    assert client.get("/v1/app/location/current", headers=C).status_code == 200
    assert client.get("/v1/app/location/points", headers=C).status_code == 200
    assert where["notified"] == []


def test_location_routes_group_has_no_position(client, where):
    for path in ("/v1/app/location/current?user_id=family", "/v1/app/location/points?user_id=family"):
        r = client.get(path, headers=C)
        assert r.status_code == 403 and r.json()["error"]["code"] == "location.not_personal"
    assert where["current"] == [] and where["points"] == []


def test_location_routes_all_token_still_needs_consent(client, where):
    """Even an `all` token (whose primary is erin) needs cleo's consent."""
    from assist import location
    assert client.get("/v1/app/location/current?user_id=cleo", headers=ALL).status_code == 403
    run(location.set_sharing("cleo", "cleo", ["family"]))
    assert client.get("/v1/app/location/current?user_id=cleo", headers=ALL).status_code == 200


@pytest.mark.parametrize("consent,history,cur_code,pts_code", [
    (None, False, 403, 403),
    (["family"], False, 200, 403),
    (["family"], True, 200, 200),
])
def test_location_other_person_matrix(client, where, reg, consent, history, cur_code, pts_code):
    from assist import location
    # a token that can NAME cleo (reader grant): consent is still required
    reg.add_token("sbmcp_er", "erin+family", ["erin", "family", "cleo"], name="app-erin-x")
    if consent is not None:
        run(location.set_sharing("cleo", "cleo", consent, share_history=history))
    h = bearer("sbmcp_er")
    assert client.get("/v1/app/location/current?user_id=cleo", headers=h).status_code == cur_code
    assert client.get("/v1/app/location/points?user_id=cleo", headers=h).status_code == pts_code
    assert len(where["current"]) == (1 if cur_code == 200 else 0)
    assert len(where["points"]) == (1 if pts_code == 200 else 0)
    shown = (cur_code == 200) + (pts_code == 200)
    assert where["notified"][:1] == (["cleo"] if shown else [])


def test_location_non_member_never_sees(client, where, reg):
    from assist import location
    run(location.set_sharing("erin", "erin", ["family"], share_history=True))
    reg.add_token("sbmcp_ke", "carol+family", ["carol", "family", "erin"], name="app-carol-x")
    r = client.get("/v1/app/location/current?user_id=erin", headers=bearer("sbmcp_ke"))
    assert r.status_code == 403 and r.json()["error"]["code"] == "location.denied_audience"


def test_weather_never_reads_another_profiles_position(client, where, reg, monkeypatch):
    from assist import services_app

    async def wx(lat, lon, place):
        return {"lat": lat, "lon": lon}
    monkeypatch.setattr(services_app, "weather", wx)
    reg.add_token("sbmcp_er", "erin+family", ["erin", "family", "cleo"], name="app-erin-x")
    d = client.get("/v1/app/weather?user_id=cleo", headers=bearer("sbmcp_er")).json()
    assert d["source"] == "home" and where["current"] == []
    d = client.get("/v1/app/weather", headers=bearer("sbmcp_er")).json()
    assert d["source"] == "location" and len(where["current"]) == 1


# ── finding 14: shared conversations ────────────────────────────────────────

def test_shared_conversation_runs_with_the_shared_scope_only(client, reg):
    from assist.history import service as svc
    reg.llm_reply("Ok.")
    cid = client.post("/v1/assist", json={"text": "lista della spesa: uova"}, headers=FAM).json()["conversation_id"]
    asked = _record(reg, "POST mem0/v1/ask", {"results": []})
    journal = _record(reg, "POST mem0/v1/journal/", {"id": "j"})
    reg.llm_reply("", [("ask_brain", {"query": "cosa sai di me?"}),
                       ("journal_note", {"text": "serve il latte"})])
    reg.llm_reply("Ok.")
    n = len(reg.llm_requests)
    r = client.post("/v1/assist", json={"text": "cosa sai di me? annota il latte",
                                        "conversation_id": cid}, headers=E)
    assert r.status_code == 200, r.text
    req = reg.llm_requests[n]
    system = req["messages"][0]["content"]
    assert "SHARED conversation" in system and "Erin is writing" in system
    assert "Stai parlando con Erin" not in system
    # the Brain is read and written as the shared account, never as erin
    assert asked and {json.loads(x.content)["user_id"] for x in asked} == {"family"}
    assert [json.loads(x.content)["user_id"] for x in journal] == ["family"]
    # owner-only tools (mail) are not offered to the shared conversation
    names = {t["function"]["name"] for t in req.get("tools") or []}
    assert not any(n.startswith("mail_") for n in names)
    assert svc.store().execute("SELECT COUNT(*) AS n FROM memory_episodes")[0]["n"] == 0
    # the same person in a private conversation keeps their own scope
    reg.llm_reply("", [("ask_brain", {"query": "cosa sai di me?"})])
    reg.llm_reply("Ok.")
    client.post("/v1/assist", json={"text": "cosa sai di me?"}, headers=E)
    assert json.loads(asked[-1].content)["user_id"] == "erin"


def test_shared_principal_writes_only_the_group():
    from assist.auth import shared_principal
    p = Principal("erin", ("erin", "family"), "app-erin", "erin+family", writable=("erin", "family"))
    s = shared_principal(p, "family", {"users": {u["user_id"]: u for u in USERS}})
    assert (s.user_id, s.scopes, s.writable, s.speaker) == ("family", ("family",), ("family",), "erin")
    assert s.display_name == "Famiglia" and not s.unrestricted
    with pytest.raises(ApiError):
        s.ensure("erin")


# ── finding 18: ERI Code clients ────────────────────────────────────────────

@pytest.fixture
def code_cfg(monkeypatch, tmp_path):
    for k, v in {"CODE_RUNNER_URL": "http://runner", "CODE_RUNNER_TOKEN": "rt", "CODE_OWNERS": "erin",
                 "CODE_STORE": str(tmp_path / "code.sqlite"), "CODE_WATCH": "0"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("CODE_TOKEN_NAMES", raising=False)


@pytest.mark.parametrize("name,ok", [
    ("app-erin-pixel9", True), ("app-erin", True), ("eri-chat-erin", True),
    ("web:erin", True), ("tarot-mcp", False), ("hermes-cron", False), ("claude-apps", False),
    ("litellm-eri", False), ("app-erinx", False), ("web:cleo", False),
])
def test_code_client_allowlist_defaults(code_cfg, name, ok):
    from assist.code import service as svc
    p = Principal("erin", ("erin", "family"), name, "erin+family")
    if ok:
        svc.require_owner(p)
    else:
        with pytest.raises(ApiError) as e:
            svc.require_owner(p)
        assert e.value.code == "code.client_forbidden"


def test_code_client_allowlist_env(code_cfg, monkeypatch):
    from assist.code import service as svc
    monkeypatch.setenv("CODE_TOKEN_NAMES", "brain-assist-test, web:erin")
    svc.require_owner(Principal("erin", ("erin",), "brain-assist-test", "erin"))
    svc.require_owner(Principal("erin", ("erin",), "web:erin", "erin"))
    with pytest.raises(ApiError):
        svc.require_owner(Principal("erin", ("erin",), "app-erin-pixel9", "erin"))
    # never another user, never an unrestricted token, whatever the name
    with pytest.raises(ApiError):
        svc.require_owner(Principal("cleo", ("cleo",), "web:erin", "cleo"))
    with pytest.raises(ApiError):
        svc.require_owner(Principal("erin", ("erin",), "web:erin", "all", unrestricted=True))


def test_code_routes_refuse_an_owner_token_of_another_client(client, reg, code_cfg):
    reg.add_token("sbmcp_tarot", "erin", ["erin"], name="tarot-mcp")
    r = client.get("/v1/code/sessions", headers=bearer("sbmcp_tarot"))
    assert r.status_code == 403 and r.json()["error"]["code"] == "code.client_forbidden"


# ── finding 24: push endpoint takeover ──────────────────────────────────────

def test_push_endpoint_of_another_user_is_409(client, reg, tmp_path, monkeypatch):
    from assist import push
    monkeypatch.setenv("PUSH_STORE", str(tmp_path / "push.json"))
    monkeypatch.setenv("NTFY_PUSH_TOKEN", "tk")
    monkeypatch.delenv("PUSH_ALLOWED_PREFIXES", raising=False)
    push.reset()
    ep = "https://ntfy.example.com/upErinXyz?up=1"
    assert client.post("/v1/app/push/register", headers=E,
                       json={"endpoint": ep, "device_id": "pixel9"}).status_code == 200
    r = client.post("/v1/app/push/register", headers=C, json={"endpoint": ep, "device_id": "s24"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "push.endpoint_taken"
    saved = json.loads((tmp_path / "push.json").read_text())["registrations"]
    assert [(x["user_id"], x["endpoint"]) for x in saved] == [("erin", ep)]
    # the owner re-registering the same endpoint is fine
    assert client.post("/v1/app/push/register", headers=E,
                       json={"endpoint": ep, "device_id": "pixel9"}).status_code == 200
    # a dead registration (revoked token) can be replaced
    saved[0]["stale"] = True
    (tmp_path / "push.json").write_text(json.dumps({"registrations": saved}))
    push.reset()
    assert client.post("/v1/app/push/register", headers=C,
                       json={"endpoint": ep, "device_id": "s24"}).status_code == 200
    push.reset()


# ── finding 25: partner home perimeter ──────────────────────────────────────

def _S(eid, state, name, dc=None, **a):
    attrs = {"friendly_name": name, **a}
    if dc:
        attrs["device_class"] = dc
    return {"entity_id": eid, "state": state, "attributes": attrs}


HA = [
    _S("light.cucina", "on", "Cucina"),
    _S("light.studio", "on", "Studio Erin"),
    _S("light.balcone", "off", "Balcone"),
    _S("switch.stampante", "on", "Stampante"),
    _S("climate.living_room", "heat", "Living Room"),
    _S("sensor.pixel9_battery_level", "64", "Pixel9 Battery level", "battery", unit_of_measurement="%"),
    _S("sensor.cucina_temperature", "21", "Cucina Temperatura", "temperature", unit_of_measurement="°C"),
]
HA_AREAS = ("light.cucina\tCucina\nlight.studio\tStudio\nswitch.stampante\tStudio\n"
            "climate.living_room\tSoggiorno\nsensor.cucina_temperature\tCucina\n")


@pytest.fixture
def ha(fake, monkeypatch):
    from assist.tools import home
    fake.routes["GET ha/api/states"] = lambda r: httpx.Response(200, json=HA)
    fake.routes["POST ha/api/template"] = lambda r: httpx.Response(200, text=HA_AREAS)
    # nobody has linked their own Home Assistant (SPEC §31.3)
    fake.routes["GET mem0/v1/internal/connections/home_assistant"] = \
        lambda r: httpx.Response(200, json={"users": {}})
    from assist.mcp_client import userconn
    userconn.reset()
    calls = []

    def svc(req):
        calls.append(req.url.path)
        return httpx.Response(200, json=[])
    for dom in ("light", "switch", "climate"):
        for act in ("turn_on", "turn_off", "set_temperature"):
            fake.routes[f"POST ha/api/services/{dom}/{act}"] = svc
    home.reset_cache()
    for k in ("HOME_OWNERS", "HOME_PARTNER_AREAS", "HOME_PARTNER_ENTITIES", "HOME_PARTNER_DOMAINS",
              "HOME_PRIVATE_AREAS", "HOME_PERSONAL_PATTERN"):
        monkeypatch.delenv(k, raising=False)
    return calls


def _tool(p, name, args):
    from assist.tools import REGISTRY, ToolContext
    return run(REGISTRY[name].handler(ToolContext(principal=p), args))


ENR = Principal("erin", ("erin", "family"), "app-erin", "erin+family")
CHI = Principal("cleo", ("cleo", "family"), "app-cleo", "cleo+family")
GROUP = Principal("family", ("family",), "wa-famiglia", "family")


# Since SPEC §31.3 every person uses their OWN Home Assistant connector and the
# global HA_TOKEN is a fallback for the primary user only: the partner perimeter
# below applies when a non-owner profile runs on the global token, i.e. the
# couple's WhatsApp group when the primary user writes. Without a connector a
# person gets "collega il tuo account" (tests/test_home_connectors.py).
COUPLE_ERIN = {"channel": "whatsapp", "role": "couple_group", "sender_user": "erin"}


def _tool_ch(p, name, args, channel):
    from assist.tools import REGISTRY, ToolContext
    return run(REGISTRY[name].handler(ToolContext(principal=p, channel=channel), args))


def test_partner_never_sees_phone_sensors(ha, reg):
    assert "Pixel9" in _tool(ENR, "home_state", {"query": "pixel9"})
    for q in ("pixel9", "batteria", ""):
        assert "Pixel9" not in _tool_ch(GROUP, "home_state", {"query": q}, COUPLE_ERIN)
    # without her own connector Cleo gets nothing from the global token
    out = _tool(CHI, "home_state", {"query": "pixel9"})
    assert "Pixel9" not in out and "Moduli collegati" in out


@pytest.mark.parametrize("eid,action,partner_ok", [
    ("light.cucina", "turn_off", True),
    ("climate.living_room", "set_temperature", True),
    ("light.studio", "turn_off", False),        # private room
    ("light.balcone", "turn_on", False),        # no room in HA
    ("switch.stampante", "turn_off", False),    # domain not allowed
])
def test_partner_home_control_allowlist(ha, reg, eid, action, partner_ok):
    args = {"entity_id": eid, "action": action, "value": "20"}
    out = _tool_ch(GROUP, "home_control", args, COUPLE_ERIN)
    assert out.startswith("Done") == partner_ok, out
    out = _tool(ENR, "home_control", args)
    assert out.startswith("Done"), out


def test_partner_allowlist_env(ha, reg, monkeypatch):
    monkeypatch.setenv("HOME_PARTNER_ENTITIES", "switch.stampante")
    monkeypatch.setenv("HOME_PARTNER_AREAS", "studio")
    g = lambda eid: _tool_ch(GROUP, "home_control", {"entity_id": eid, "action": "turn_off"},  # noqa: E731
                             COUPLE_ERIN)
    assert g("switch.stampante").startswith("Done")
    assert g("light.studio").startswith("Done")
    assert not g("light.cucina").startswith("Done")


def test_camera_look_visibility(reg, ha):
    from assist.auth import shared_principal
    from assist.tools import visible
    run(brain.registry())
    # offered to every profile: the person's own HA account decides (SPEC §31.3)
    for p in (ENR, CHI, GROUP, shared_principal(CHI, "family", brain._REG),
              shared_principal(ENR, "family", brain._REG)):
        assert "camera_look" in visible(["camera_look"], p)
    out = _tool(CHI, "camera_look", {"question": "dove sono i cani?"})
    assert "Moduli collegati" in out
    # global token used for a non-owner profile: #119's rule still applies
    # (the couple's group yes, a shared conversation started by Cleo no)
    from assist.tools import camera
    assert camera._visible(GROUP)
    assert not camera._visible(shared_principal(CHI, "family", brain._REG))


def test_partner_judged_by_speaker_in_shared_conversation(ha, reg):
    from assist.auth import shared_principal
    run(brain.registry())
    chi = shared_principal(CHI, "family", brain._REG)
    out = _tool(chi, "home_control", {"entity_id": "light.studio", "action": "turn_off"})
    assert not out.startswith("Done") and "Moduli collegati" in out
    enr = shared_principal(ENR, "family", brain._REG)
    assert _tool(enr, "home_control", {"entity_id": "light.studio", "action": "turn_off"}).startswith("Done")


# ── finding 26: /v1/app/system errors, stored principals ────────────────────

def _system(fake):
    fake.routes["GET mem0/v1/health/services"] = lambda r: httpx.Response(200, json={"services": []})
    fake.routes["GET mem0/v1/ingest/overview"] = lambda r: httpx.Response(200, json={
        "sources": [{"key": "nextcloud", "label": "Nextcloud", "kind": "doc", "status": "error",
                     "configured": True, "last_error": "401 for /remote.php/dav/files/cleo/Privato",
                     "by_user": {"cleo": {"docs": 1, "chunks": 1}}}]})


def test_system_errors_only_for_admin(client, reg):
    from assist import brain_app
    brain_app.reset_cache()
    _system(reg)
    src = client.get("/v1/app/system", headers=C).json()["ingest"]["sources"][0]
    assert src["last_error"] == "" and src["status"] == "error"
    brain_app.reset_cache()
    src = client.get("/v1/app/system", headers=E).json()["ingest"]["sources"][0]
    assert "401" in src["last_error"]


def test_stored_principal_is_rechecked(reg):
    stored = Principal("cleo", ("cleo", "family", "assistant"), "schedule:x", "cleo+family")
    p = run(current_scope(stored))
    assert p.scopes == ("cleo", "family") and p.writable == ("cleo", "family")
    # membership revoked after the task was created
    reg.users = [dict(u, memberships=[]) if u["user_id"] == "cleo" else u for u in USERS]
    brain.reset_cache()
    assert run(current_scope(stored)).scopes == ("cleo",)
    # user removed
    reg.users = [u for u in USERS if u["user_id"] != "cleo"]
    brain.reset_cache()
    with pytest.raises(ApiError) as e:
        run(current_scope(stored))
    assert e.value.code == "scope.user_gone"
    # an `all` principal is a service: unchanged
    svc = Principal("erin", ("erin", "cleo"), "x", "all", unrestricted=True)
    assert run(current_scope(svc)) is svc
