# SPDX-License-Identifier: AGPL-3.0-only
"""camera_privacy (SPEC §187, owner decision of 2026-11-08): the cameras'
privacy switches on/off, one camera or all, always draft + explicit «sì»,
states read back; sirens, locks, the alarm and `*_privacy_zones` never."""
import asyncio
import json

import httpx
import pytest

from assist.auth import Principal
from assist.tools import REGISTRY, ToolContext, home, visible

P = Principal("erin", ("erin", "family"), "t", "erin+family")
OTHER = Principal("cleo", ("cleo", "family"), "app-cleo", "cleo+family")


def S(eid, state, name):
    return {"entity_id": eid, "state": state, "attributes": {"friendly_name": name},
            "last_changed": "2026-11-08T07:00:00+00:00"}


def world():
    return [
        S("camera.cam_kitchen_hd_stream", "idle", "Cam_Kitchen HD Stream"),
        S("switch.cam_kitchen_privacy", "on", "Cam_Kitchen Privacy"),
        S("switch.cam_kitchen_privacy_zones", "off", "Cam_Kitchen Privacy Zones"),
        S("siren.cam_kitchen_siren", "off", "Cam_Kitchen Siren"),
        S("camera.cam_garden_hd_stream", "idle", "Cam_Garden HD Stream"),
        S("switch.cam_garden_privacy_mode", "on", "Cam_Garden Privacy mode"),
        S("camera.cam_attic_hd_stream", "unavailable", "Cam_Attic HD Stream"),
        S("switch.cam_attic_privacy", "unavailable", "Cam_Attic Privacy"),
        S("switch.doorbell_privacy_mode", "off", "Doorbell Privacy mode"),
        S("alarm_control_panel.home", "disarmed", "Home Alarm"),
        S("lock.front", "locked", "Front"),
    ]


AREAS = "camera.cam_kitchen_hd_stream\tKitchen\ncamera.cam_garden_hd_stream\tGarden\n"


@pytest.fixture
def ha(fake):
    st = {e["entity_id"]: e for e in world()}
    posted = []

    def states(req):
        return httpx.Response(200, json=list(st.values()))

    def service(on):
        def run(req):
            eid = json.loads(req.content)["entity_id"]
            posted.append((eid, on))
            if eid == "switch.cam_attic_privacy":
                return httpx.Response(500, json={"message": "device asleep"})
            st[eid] = dict(st[eid], state="on" if on else "off")
            return httpx.Response(200, json=[st[eid]])
        return run

    fake.routes["GET ha/api/states"] = states
    fake.routes["POST ha/api/template"] = lambda req: httpx.Response(200, text=AREAS)
    fake.routes["POST ha/api/services/switch/turn_on"] = service(True)
    fake.routes["POST ha/api/services/switch/turn_off"] = service(False)
    home.PRIV_DRAFTS.clear()
    yield st, posted
    home.PRIV_DRAFTS.clear()


def run(args, text="", turn="t1", p=P, channel=None):
    ctx = ToolContext(principal=p, user_text=text, turn_id=turn, channel=channel or {})
    out = asyncio.run(REGISTRY["camera_privacy"].handler(ctx, args))
    return out, ctx


def _cid(ctx):
    assert ctx.confirm and ctx.confirm["tool"] == "camera_privacy"
    return ctx.confirm["id"]


def test_all_cameras_off_privacy_then_confirmed_and_verified(ha):
    st, posted = ha
    out, ctx = run({"state": "off", "cameras": "all"}, "attivami tutte le telecamere")
    assert out.startswith("DRAFT, NOTHING CHANGED YET")
    assert "Disattivo la privacy (telecamere attive)" in ctx.confirm["text"]
    assert "Kitchen (Cam_Kitchen)" in out and "Garden (Cam_Garden)" in out
    assert "Cam_Attic: non raggiungibile ora" in out
    assert "Doorbell" not in out and "Zones" not in out and "Siren" not in out
    assert posted == []                                     # the draft changes nothing
    out, _ = run({"confirm_id": _cid(ctx)}, "sì", turn="t2")
    assert sorted(e for e, _ in posted) == ["switch.cam_attic_privacy", "switch.cam_garden_privacy_mode",
                                            "switch.cam_kitchen_privacy"]
    assert all(on is False for _, on in posted)
    assert "Done, 2 of 3 cameras verified" in out
    assert "Kitchen (Cam_Kitchen): privacy DISATTIVATA (attiva: registra e notifica) (verificato)" in out
    assert "Cam_Attic: non raggiungibile (HTTP 500), NON cambiata" in out
    assert st["switch.cam_kitchen_privacy_zones"]["state"] == "off"


def test_single_camera_privacy_on_by_room(ha):
    st, posted = ha
    st["switch.cam_kitchen_privacy"]["state"] = "off"
    st["switch.cam_garden_privacy_mode"]["state"] = "off"
    out, ctx = run({"state": "on", "cameras": "cucina"})
    assert "Attivo la privacy (telecamere spente): Kitchen (Cam_Kitchen)" == ctx.confirm["text"]
    assert "Garden" not in out
    out, _ = run({"confirm_id": _cid(ctx)}, "sì, conferma", turn="t2")
    assert posted == [("switch.cam_kitchen_privacy", True)]
    assert "privacy ATTIVATA (spenta: non registra, non notifica) (verificato)" in out
    assert st["switch.cam_garden_privacy_mode"]["state"] == "off"


def test_already_in_state_needs_no_draft(ha):
    out, ctx = run({"state": "on", "cameras": "giardino"})
    assert out.startswith("Nothing to change") and ctx.confirm is None


def test_unknown_camera_lists_the_available_ones(ha):
    out, ctx = run({"state": "off", "cameras": "garage"})
    assert "No camera matches «garage»" in out and "Kitchen (Cam_Kitchen)" in out
    assert ctx.confirm is None


def test_needs_an_explicit_yes_in_a_later_turn(ha):
    _, posted = ha
    _, ctx = run({"state": "off"})
    cid = _cid(ctx)
    out, _ = run({"confirm_id": cid}, "sì", turn="t1")              # same turn: the model alone
    assert "Do not confirm on your own" in out
    out, _ = run({"confirm_id": cid}, "no aspetta", turn="t2")
    assert "not an explicit confirmation" in out
    out, _ = run({"confirm_id": cid}, "sì", turn="t2", p=OTHER)
    assert not out.startswith("Done")                                 # someone else: never
    assert posted == []
    out, _ = run({"confirm_id": cid}, "sì", turn="t3")
    assert out.startswith("Done")
    out, _ = run({"confirm_id": cid}, "sì", turn="t4")              # one draft, one change
    assert "expired or unknown" in out


def test_state_required_and_secretary_refused(ha):
    out, _ = run({"cameras": "all"})
    assert "state is required" in out
    out, _ = run({"state": "off"}, channel={"role": "secretary"})
    assert "not available" in out


def test_opt_out_env_and_unsafe_names(ha, monkeypatch):
    monkeypatch.setenv("HA_PRIVACY_DENY", "garden")
    out, ctx = run({"state": "off"})
    assert "Garden" not in out and "Kitchen" in out
    monkeypatch.setenv("HA_PRIVACY_DENY", "([")                       # invalid: fail closed
    out, _ = run({"state": "off"})
    assert out.startswith("No camera with a controllable privacy mode")
    for eid in ("switch.siren_privacy", "switch.front_lock_privacy", "switch.alarm_privacy",
                "switch.doorbell_privacy_mode", "switch.cam_kitchen_privacy_zones"):
        assert not home.privacy_controllable(S(eid, "off", eid)), eid


def test_home_control_still_refuses_privacy_sirens_locks_alarm(ha):
    _, posted = ha
    ctx = ToolContext(principal=P)
    for eid, action in (("switch.cam_kitchen_privacy", "turn_off"), ("siren.cam_kitchen_siren", "turn_on"),
                        ("lock.front", "unlock"), ("alarm_control_panel.home", "alarm_arm_away")):
        out = asyncio.run(REGISTRY["home_control"].handler(ctx, {"entity_id": eid, "action": action}))
        assert "not allowed" in out or "outside allowed scope" in out, eid
    assert posted == []


def test_offered_to_owners_only():
    assert visible(["camera_privacy"], P) == ["camera_privacy"]
    assert visible(["camera_privacy"], OTHER) == []


def test_alarm_status_has_a_short_answer(fake):
    fake.routes["GET ha/api/states"] = lambda req: httpx.Response(200, json=world())
    ctx = ToolContext(principal=P)
    out = asyncio.run(REGISTRY["home_state"].handler(ctx, {"query": "l'allarme è inserito?"}))
    assert out.startswith("In short: the alarm is NOT armed (disinserito).")
    panels = [S("alarm_control_panel.a", "armed_away", "A"), S("alarm_control_panel.b", "disarmed", "B")]
    assert home.alarm_summary(panels) == "In short: the alarm IS armed — A: INSERITO (totale, fuori casa)."
    assert "GONE OFF" in home.alarm_summary([S("alarm_control_panel.a", "triggered", "A")])


def test_router_preloads_home_and_prefetches_the_alarm():
    from assist.router import route
    from assist.tools import packs
    r = route("l'allarme è inserito?")
    assert ("home_state", {"domain": "alarm_control_panel"}) in r.prefetch and "home" in r.packs
    assert "home" in route("attivami tutte le telecamere").packs
    assert "home" in route("metti le telecamere in modalità privacy").packs
    assert not [a for n, a in route("metti la sveglia alle 7").prefetch if n == "home_state"]
    assert "camera_privacy" in packs.PACKS["home"].tools and "camera_privacy" in packs.PILL_CORE
