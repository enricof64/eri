# SPDX-License-Identifier: AGPL-3.0-only
"""Home Assistant with the CALLER's own credentials (SPEC §31.3).

Each person links their own Home Assistant (URL + long-lived token) in
Impostazioni → Moduli collegati (connector `home_assistant`, mem0-api registry).
home_state / home_control / camera_look use the token of the person acting, so
Home Assistant decides what they see and control. The global HA_URL/HA_TOKEN is
a fallback for the primary user only; anybody else without a connector gets
"collega il tuo account" and Home Assistant is never called.
"""
import asyncio

import httpx
import pytest

from assist import brain
from assist.auth import Principal, shared_principal
from assist.mcp_client import userconn
from assist.tools import REGISTRY, ToolContext, home

USERS = [
    {"user_id": "erin", "display_name": "Erin", "kind": "human", "memberships": ["family"]},
    {"user_id": "cleo", "display_name": "Cleo", "kind": "human", "memberships": ["family"]},
    {"user_id": "family", "display_name": "Famiglia", "kind": "shared"},
]
ENR = Principal("erin", ("erin", "family"), "app-erin", "erin+family")
CHI = Principal("cleo", ("cleo", "family"), "app-cleo", "cleo+family")
GROUP = Principal("family", ("family",), "wa-famiglia", "family")


def _S(eid, state, name, dc=None, **a):
    attrs = {"friendly_name": name, **a}
    if dc:
        attrs["device_class"] = dc
    return {"entity_id": eid, "state": state, "attributes": attrs}


HA = [
    _S("light.cucina", "on", "Cucina"),
    _S("light.studio", "on", "Studio Erin"),
    _S("sensor.pixel9_battery_level", "64", "Pixel9 Battery level", "battery", unit_of_measurement="%"),
    _S("camera.cam_kitchen_hd_stream", "idle", "Kitchen HD Stream"),
]
AREAS = "light.cucina\tCucina\nlight.studio\tStudio\n"


def run(p, name, args, channel=None):
    return asyncio.run(REGISTRY[name].handler(ToolContext(principal=p, channel=channel or {}), args))


@pytest.fixture
def ha(fake, monkeypatch):
    """HA on http://ha (the server's HA_URL) and a second, other instance on
    http://ha2. Records the bearer every HA call was made with."""
    fake.users = USERS
    seen = []
    conns = {"users": {}}
    state = {"down": False}

    def states(req):
        seen.append(("states", req.url.host, req.headers.get("authorization")))
        tok = req.headers.get("authorization", "")
        if tok == "Bearer revoked":
            return httpx.Response(401, json={"message": "unauthorized"})
        # Cleo's HA user cannot see the study light (HA enforces, not us)
        if tok == "Bearer chi-tok":
            return httpx.Response(200, json=[e for e in HA if e["entity_id"] != "light.studio"])
        return httpx.Response(200, json=HA)

    def svc(req):
        seen.append(("svc", req.url.path, req.headers.get("authorization")))
        return httpx.Response(200, json=[])

    def registry(req):
        if state["down"]:
            return httpx.Response(503, json={"detail": "down"})
        return httpx.Response(200, json={"service": "home_assistant", "scope": "per_user", **conns})

    for host in ("ha", "ha2"):
        fake.routes[f"GET {host}/api/states"] = states
        fake.routes[f"POST {host}/api/template"] = lambda r: httpx.Response(200, text=AREAS)
        fake.routes[f"POST {host}/api/services/light/turn_off"] = svc
        fake.routes[f"GET {host}/api/camera_proxy/camera.cam_kitchen_hd_stream"] = \
            lambda r: (seen.append(("snap", r.url.host, r.headers.get("authorization")))
                       or httpx.Response(500))
    fake.routes["GET mem0/v1/internal/connections/home_assistant"] = registry
    for k in ("HOME_OWNERS", "HOME_PARTNER_AREAS", "HOME_PARTNER_ENTITIES", "HOME_PARTNER_DOMAINS",
              "HOME_PRIVATE_AREAS", "HOME_PERSONAL_PATTERN", "HA_ALLOWED_URLS"):
        monkeypatch.delenv(k, raising=False)
    home.reset_cache()
    userconn.reset()
    brain.reset_cache()
    yield {"seen": seen, "conns": conns, "state": state}
    userconn.reset()


def _ha_calls(seen):
    return [s for s in seen if s[0] in ("states", "svc", "snap")]


# ── caller with their own credentials ───────────────────────────────────────

def test_caller_with_own_connector_uses_her_token(ha):
    ha["conns"]["users"] = {"cleo": {"token": "chi-tok"}}          # url empty = server's HA
    out = run(CHI, "home_state", {"query": "luci"})
    assert {s[2] for s in _ha_calls(ha["seen"])} == {"Bearer chi-tok"}
    assert "Moduli collegati" not in out
    # no Second-Brain-side partner filter with her own token: HA decides
    out = run(CHI, "home_state", {"query": "pixel9"})
    assert "Pixel9" in out
    out = run(CHI, "home_control", {"entity_id": "light.cucina", "action": "turn_off"})
    assert out.startswith("Done"), out
    assert ha["seen"][-1] == ("svc", "/api/services/light/turn_off", "Bearer chi-tok")
    # what her HA account does not expose does not exist for her
    out = run(CHI, "home_control", {"entity_id": "light.studio", "action": "turn_off"})
    assert "not found" in out


def test_own_connector_on_another_allowed_instance(ha, monkeypatch):
    ha["conns"]["users"] = {"cleo": {"token": "chi-tok", "url": "http://ha2/"}}
    out = run(CHI, "home_state", {"query": "luci"})
    assert "not among those authorized" in out and _ha_calls(ha["seen"]) == []
    monkeypatch.setenv("HA_ALLOWED_URLS", "http://ha2")
    run(CHI, "home_state", {"query": "luci"})
    assert _ha_calls(ha["seen"])[-1][:2] == ("states", "ha2")


def test_revoked_own_token_is_reported(ha):
    ha["conns"]["users"] = {"cleo": {"token": "revoked"}}
    out = run(CHI, "home_state", {})
    assert "rifiutato il token" in out and "Moduli collegati" in out


def test_states_cache_is_per_account(ha):
    ha["conns"]["users"] = {"cleo": {"token": "chi-tok"}}
    assert "Studio Erin" in run(ENR, "home_state", {"query": "studio"})
    # Erin's states are cached for 2 s: they must never answer Cleo
    assert "Studio Erin" not in run(CHI, "home_state", {"query": "studio"})


# ── caller without credentials: clear message, no fallback ──────────────────

@pytest.mark.parametrize("tool,args", [
    ("home_state", {}),
    ("home_control", {"entity_id": "light.cucina", "action": "turn_off"}),
    ("camera_look", {"question": "dove sono i cani?"}),
])
def test_caller_without_connector_gets_link_message_and_no_fallback(ha, tool, args):
    out = run(CHI, tool, args)
    assert "link your Home Assistant account" in out and "Moduli collegati" in out
    assert _ha_calls(ha["seen"]) == []           # the global token was NOT used


def test_registry_down_is_not_a_fallback_for_others(ha):
    ha["state"]["down"] = True
    out = run(CHI, "home_state", {})
    assert "not responding" in out and _ha_calls(ha["seen"]) == []


# ── owner fallback ──────────────────────────────────────────────────────────

def test_owner_falls_back_to_env_credentials(ha):
    out = run(ENR, "home_state", {"query": "pixel9"})
    assert "Pixel9" in out
    assert {s[2] for s in _ha_calls(ha["seen"])} == {"Bearer hatok"}


def test_owner_fallback_survives_registry_outage(ha):
    ha["state"]["down"] = True
    assert run(ENR, "home_control", {"entity_id": "light.studio", "action": "turn_off"}).startswith("Done")
    assert ha["seen"][-1][2] == "Bearer hatok"


def test_owner_own_connector_wins_over_env(ha):
    ha["conns"]["users"] = {"erin": {"token": "enr-tok"}}
    run(ENR, "home_state", {})
    assert {s[2] for s in _ha_calls(ha["seen"])} == {"Bearer enr-tok"}


# ── shared conversations: the person writing ────────────────────────────────

def test_shared_conversation_uses_the_writer_credentials(ha):
    ha["conns"]["users"] = {"cleo": {"token": "chi-tok"}}
    asyncio.run(brain.registry())
    chi = shared_principal(CHI, "family", brain._REG)
    assert run(chi, "home_control", {"entity_id": "light.cucina", "action": "turn_off"}).startswith("Done")
    assert ha["seen"][-1][2] == "Bearer chi-tok"
    enr = shared_principal(ENR, "family", brain._REG)
    assert run(enr, "home_control", {"entity_id": "light.studio", "action": "turn_off"}).startswith("Done")
    assert ha["seen"][-1][2] == "Bearer hatok"


def test_couple_group_uses_the_sender_credentials(ha):
    ha["conns"]["users"] = {"cleo": {"token": "chi-tok"}}
    ch = {"channel": "whatsapp", "role": "couple_group", "sender_user": "cleo"}
    assert "Pixel9" in run(GROUP, "home_state", {"query": "pixel9"}, ch)     # her HA decides
    assert ha["seen"][-1][2] == "Bearer chi-tok"
    # the primary user writing in the group: global token + #119 perimeter
    ch = {"channel": "whatsapp", "role": "couple_group", "sender_user": "erin"}
    assert "Pixel9" not in run(GROUP, "home_state", {"query": "pixel9"}, ch)
    assert ha["seen"][-1][2] == "Bearer hatok"
    out = run(GROUP, "home_control", {"entity_id": "light.studio", "action": "turn_off"}, ch)
    assert "is not among devices" in out


def test_shared_account_without_a_writer_needs_its_own_connector(ha):
    out = run(GROUP, "home_state", {})
    assert "Moduli collegati" in out and _ha_calls(ha["seen"]) == []
    ha["conns"]["users"] = {"family": {"token": "fam-tok"}}
    userconn.reset()
    run(GROUP, "home_state", {})
    assert _ha_calls(ha["seen"])[-1][2] == "Bearer fam-tok"


def test_camera_look_with_own_token(ha):
    ha["conns"]["users"] = {"cleo": {"token": "chi-tok"}}
    out = run(CHI, "camera_look", {"question": "dove sono i cani?"})
    assert "Moduli collegati" not in out
    assert ("snap", "ha", "Bearer chi-tok") in ha["seen"]
