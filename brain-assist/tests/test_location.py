"""Strumento `location` e consenso alla condivisione della posizione.

Dawarich (host `daw`), Photon (host `photon`) e il registro dei connettori di
mem0-api sono finti: nessuna posizione vera passa di qui.
"""
import asyncio
import json
import time

import httpx
import pytest

from conftest import bearer
from test_channels import CLEO, COUPLE, ERIN, STRANGER, msg, wa  # noqa: F401  (fixture `wa`)

NOW = time.time()


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def loc(fake, monkeypatch, tmp_path):
    """Registro con Dawarich di Erin (e di Cleo se `fake.cleo_daw`),
    Dawarich finto con un punto per utente, notifiche registrate."""
    from assist import location, notify
    monkeypatch.setenv("LOCATION_SHARING_STORE", str(tmp_path / "sharing.json"))
    monkeypatch.setenv("LOCATION_LOOKUP_LOG", str(tmp_path / "lookups.jsonl"))
    monkeypatch.setenv("PHOTON_URL", "http://photon")
    monkeypatch.delenv("LOCATION_SHARE_DEFAULT_USERS", raising=False)
    location.reset_state()
    # relative to NOW of this test, not of the module import: a long suite
    # would otherwise turn «3 minuti fa» into «4 minuti fa»
    NOW = time.time()
    st = {"connectors": {"erin": {"url": "http://daw", "token": "tok-erin", "host": "d.example"}},
          "points": {}, "daw_calls": [], "photon_calls": 0, "notified": []}
    st["points"]["tok-erin"] = [
        {"timestamp": int(NOW - 3 * 60), "latitude": "45.06", "longitude": "7.68", "accuracy": 12,
         "battery": 64, "battery_status": "charging", "velocity": "8.5",
         "geodata": {"properties": {"name": "Stazione Porta Nuova", "city": "Torino", "country": "Italia"}}},
        {"timestamp": int(NOW - 4 * 60), "latitude": "45.07", "longitude": "7.67"}]
    st["points"]["tok-cleo"] = [
        {"timestamp": int(NOW - 2 * 3600), "latitude": "45.05", "longitude": "7.69", "accuracy": 30,
         "battery": 20, "battery_status": "unplugged", "velocity": "0"}]

    def conns(req):
        return httpx.Response(200, json={"service": "dawarich", "scope": "per_user",
                                         "users": st["connectors"]})

    def points(req):
        st["daw_calls"].append(req)
        assert req.headers.get("host") == "d.example"
        pts = sorted(st["points"].get(req.url.params.get("api_key"), []),
                     key=lambda p: p["timestamp"], reverse=req.url.params.get("order") == "desc")
        if req.url.params.get("api_key") not in st["points"]:
            return httpx.Response(401)
        return httpx.Response(200, json=pts[: int(req.url.params.get("per_page", 1000))])

    def photon(req):
        st["photon_calls"] += 1
        return httpx.Response(200, json={"features": [{"properties": {
            "name": "Parco del Valentino", "city": "Torino", "country": "Italia"}}]})
    fake.routes["GET mem0/v1/internal/connections/dawarich"] = conns
    fake.routes["GET daw/api/v1/points"] = points
    fake.routes["GET photon/reverse"] = photon

    async def fake_notify(user_id, payload, channel=None, *, category=None, source=None, app=None):
        st["notified"].append((user_id, payload["body"], category))
        return notify.DeliveryResult(user_id, category or "job", "push", delivered=True,
                                     channels={"push": {"ok": True}})
    monkeypatch.setattr(notify, "notify", fake_notify)
    return st


def _p(user, scopes=None):
    from assist.auth import Principal
    return Principal(user_id=user, scopes=tuple(scopes or (user, "family")), token_name="t",
                     declared_scope=f"{user}+family")


def call(principal, args=None, channel=None):
    from assist.tools import REGISTRY, ToolContext

    async def go():
        ctx = ToolContext(principal=principal, channel=channel or {})
        out = await REGISTRY["location"].handler(ctx, args or {})
        for t in ctx.background:
            await t
        return out
    return run(go())


def _lookups(tmp_log):
    try:
        return [json.loads(x) for x in open(tmp_log, encoding="utf-8")]
    except FileNotFoundError:
        return []


# ── se stessi ───────────────────────────────────────────────────────────────

def test_self_latest_point(loc, fake):
    out = call(_p("erin"), {"person": "io"})
    assert out.startswith("Erin: ultima posizione 3 minuti fa")
    assert "Stazione Porta Nuova" in out and "precisione ~12 m" in out.lower()
    assert "batteria 64% (in carica)" in out.lower()
    assert "in movimento, ~31 km/h" in out
    assert "ATTENZIONE" not in out
    # niente consenso, niente registro, niente notifica per se stessi
    assert loc["notified"] == []
    req = loc["daw_calls"][0]
    assert req.url.params["order"] == "desc" and req.url.params["per_page"] == "2"


def test_empty_person_means_caller(loc, fake):
    assert call(_p("erin")).startswith("Erin:")


def test_self_without_connector_says_how_to_connect(loc, fake):
    out = call(_p("cleo"), {"person": "me"})
    assert "Non hai ancora collegato Dawarich" in out and "Impostazioni" in out


# ── un'altra persona: consenso ──────────────────────────────────────────────

def test_other_without_consent_is_refused_before_touching_dawarich(loc, fake, tmp_path):
    loc["connectors"]["cleo"] = {"url": "http://daw", "token": "tok-cleo", "host": "d.example"}
    out = call(_p("erin"), {"person": "Cleo"})
    assert out.startswith("Cleo non condivide la posizione")
    assert loc["daw_calls"] == [] and loc["notified"] == []
    rec = _lookups(tmp_path / "lookups.jsonl")
    assert [(r["requester"], r["target"], r["outcome"]) for r in rec] == [("erin", "cleo", "denied_consent")]


def test_other_with_consent_but_no_connector(loc, fake, client, tmp_path):
    fake.add_token("sbmcp_cleo", "cleo+family", ["cleo", "family"])
    r = client.put("/v1/app/location/sharing", json={"share_with": ["family"]}, headers=bearer("sbmcp_cleo"))
    assert r.status_code == 200 and r.json()["share_with"] == ["family"]
    assert call(_p("erin"), {"person": "cleo"}) == "Cleo non ha ancora collegato Dawarich."
    assert _lookups(tmp_path / "lookups.jsonl")[-1]["outcome"] == "no_connector"


def test_other_with_consent_is_shown_logged_and_notified(loc, fake, tmp_path):
    from assist import location
    loc["connectors"]["cleo"] = {"url": "http://daw", "token": "tok-cleo", "host": "d.example"}
    run(location.set_sharing("cleo", "cleo", ["family"]))
    out = call(_p("erin"), {"person": "cleo"})
    assert out.startswith("Cleo: ultima posizione 2 ore fa")
    # punto senza nome in Dawarich -> Photon
    assert "Parco del Valentino" in out and loc["photon_calls"] == 1
    assert "ATTENZIONE" in out                       # 2 ore: non dire "e' li' adesso"
    assert "in movimento" not in out and "fermo" not in out   # velocita' di un punto vecchio: taciuta
    assert "batteria 20%" in out.lower()
    rec = _lookups(tmp_path / "lookups.jsonl")[-1]
    assert (rec["requester"], rec["target"], rec["outcome"]) == ("erin", "cleo", "shown")
    # without `ts`: a float timestamp can contain "45.05" by chance (flaky in CI)
    logged = json.dumps({k: v for k, v in rec.items() if k != "ts"})
    assert "latitude" not in logged and "45.05" not in logged
    assert loc["notified"] == [("cleo", "ERI ha mostrato la tua posizione a Erin.", "message")]
    # seconda domanda subito dopo: registrata, ma niente seconda notifica
    call(_p("erin"), {"person": "cleo"})
    assert len(_lookups(tmp_path / "lookups.jsonl")) == 2 and len(loc["notified"]) == 1


def test_notification_can_be_turned_off(loc, fake):
    from assist import location
    loc["connectors"]["cleo"] = {"url": "http://daw", "token": "tok-cleo", "host": "d.example"}
    run(location.set_sharing("cleo", "cleo", ["family"], notify_on_lookup=False))
    assert call(_p("erin"), {"person": "cleo"}).startswith("Cleo:")
    assert loc["notified"] == []


def test_nobody_shares_by_default(loc, fake, tmp_path):
    """Audit 2026-10-11 finding 12: off by default, the install's primary
    user included (it used to be on for him)."""
    from assist import location
    assert run(location.sharing("erin"))["share_with"] == []
    assert run(location.sharing("cleo"))["share_with"] == []
    assert "non condivide" in call(_p("cleo"), {"person": "erin"})
    assert loc["daw_calls"] == [] and loc["notified"] == []
    # Erin opts in: from then on Cleo sees the CURRENT position
    run(location.set_sharing("erin", "erin", ["family"]))
    out = call(_p("cleo"), {"person": "erin"})
    assert out.startswith("Erin: ultima posizione") and loc["notified"][0][0] == "erin"
    # ... and he turns it off again
    run(location.set_sharing("erin", "erin", []))
    assert "non condivide" in call(_p("cleo"), {"person": "erin"})


def test_default_users_env_shares_current_only(loc, fake, monkeypatch):
    from assist import location
    monkeypatch.setenv("LOCATION_SHARE_DEFAULT_USERS", "erin")
    s = run(location.sharing("erin"))
    assert s["share_with"] == ["family"] and s["share_history"] is False and s["explicit"] is False
    assert call(_p("cleo"), {"person": "erin"}).startswith("Erin: ultima posizione")
    assert "solo la posizione attuale" in call(_p("cleo"), {"person": "erin", "day": "ieri"})


def test_history_needs_its_own_consent(loc, fake, tmp_path):
    from assist import location
    run(location.set_sharing("erin", "erin", ["family"]))
    n = len(loc["daw_calls"])
    for args in ({"person": "erin", "day": "ieri"}, {"person": "erin", "at": "10:00"}):
        out = call(_p("cleo"), args)
        assert "solo la posizione attuale" in out, out
    assert len(loc["daw_calls"]) == n                     # Dawarich never touched
    assert _lookups(tmp_path / "lookups.jsonl")[-1]["outcome"] == "denied_history"
    run(location.set_sharing("erin", "erin", share_history=True))
    assert run(location.sharing("erin"))["share_history"] is True
    assert "Erin, ieri" in call(_p("cleo"), {"person": "erin", "day": "ieri"})
    # history without an audience is nothing
    run(location.set_sharing("erin", "erin", []))
    assert run(location.sharing("erin"))["share_history"] is False


def test_requester_must_be_a_member_of_the_audience(loc, fake, tmp_path):
    """A person outside `family` (registry memberships) sees nobody, even
    with a token that lists `family`."""
    from assist import brain, location
    run(location.set_sharing("erin", "erin", ["family"], share_history=True))
    fake.users = [
        {"user_id": "erin", "display_name": "Erin", "kind": "human", "memberships": ["family"]},
        {"user_id": "carol", "display_name": "Carol", "kind": "human", "memberships": []},
        {"user_id": "family", "display_name": "Famiglia", "kind": "shared"}]
    brain.reset_cache()
    out = call(_p("carol"), {"person": "erin"})
    assert out == "Non posso dire la posizione di Erin a chi sta scrivendo."
    assert _lookups(tmp_path / "lookups.jsonl")[-1]["outcome"] == "denied_audience"
    assert loc["daw_calls"] == []


def test_admin_token_still_needs_consent(loc, fake):
    from assist.auth import Principal
    loc["connectors"]["cleo"] = {"url": "http://daw", "token": "tok-cleo", "host": "d.example"}
    p = Principal(user_id="erin", scopes=("erin", "cleo", "family"), token_name="all",
                  declared_scope="all", unrestricted=True)
    assert "non condivide" in call(p, {"person": "cleo"})


def test_unknown_person(loc, fake):
    out = call(_p("erin"), {"person": "Mario"})
    assert out.startswith("Posso dire la posizione solo di:") and "Cleo" in out
    assert "Famiglia" not in out and "Assistant" not in out


# ── ruoli ───────────────────────────────────────────────────────────────────

def test_secretary_never(loc, fake):
    from assist.channels import identity
    from assist.channels.identity import ChannelsConf, secretary_principal
    for avail in (False, True):
        assert "location" not in identity.profile_for("secretary", avail).tools
    assert "location" in identity.profile_for("couple_group").tools
    # anche se arrivasse allo handler, rifiuta senza toccare nulla
    out = call(secretary_principal(ChannelsConf()), {"person": "erin"},
               channel={"channel": "whatsapp", "role": "secretary"})
    assert out == "Strumento non disponibile." and loc["daw_calls"] == []


def test_secretary_on_whatsapp_cannot_run_location(loc, wa, fake):  # noqa: F811
    fake.llm_reply("", [("location", {"person": "erin"})])
    fake.llm_reply("Non posso.")
    run(wa.handle(msg(STRANGER, STRANGER, "dov'è Erin adesso?")))
    assert "location" not in [t["function"]["name"] for t in fake.llm_requests[0].get("tools") or []]
    assert loc["daw_calls"] == []


def test_couple_group_self_is_the_sender(loc, wa, fake):  # noqa: F811
    loc["connectors"]["cleo"] = {"url": "http://daw", "token": "tok-cleo", "host": "d.example"}
    fake.llm_reply("", [("location", {"person": "io"})])
    fake.llm_reply("Sei sulla Promenade.")
    run(wa.handle(msg(COUPLE, CLEO, "@eri dove sono?", mentions_me=True)))
    tool_out = [m["content"] for m in fake.llm_requests[1]["messages"] if m["role"] == "tool"]
    assert tool_out and tool_out[0].startswith("Cleo: ultima posizione"), tool_out
    assert loc["notified"] == []          # la propria: nessuna notifica


def test_couple_group_other_needs_consent(loc, wa, fake, tmp_path):  # noqa: F811
    loc["connectors"]["cleo"] = {"url": "http://daw", "token": "tok-cleo", "host": "d.example"}
    fake.llm_reply("", [("location", {"person": "cleo"})])
    fake.llm_reply("Non condivide.")
    run(wa.handle(msg(COUPLE, ERIN, "@eri dov'è Cleo?", mentions_me=True)))
    tool_out = [m["content"] for m in fake.llm_requests[1]["messages"] if m["role"] == "tool"]
    assert "non condivide" in tool_out[0]
    rec = _lookups(tmp_path / "lookups.jsonl")[-1]
    assert (rec["requester"], rec["role"], rec["channel"]) == ("erin", "couple_group", "whatsapp")


def test_couple_group_unknown_sender_cannot_say_io(loc, fake):
    from assist.auth import Principal
    fam = Principal(user_id="family", scopes=("family",), token_name="g", declared_scope="family")
    out = call(fam, {"person": "io"}, channel={"channel": "whatsapp", "role": "couple_group",
                                               "sender_user": "", "push_name": "?"})
    assert out.startswith("Non so chi sta scrivendo")
    # an unknown sender is outside any audience: even with Erin sharing,
    # nobody is shown to them (audit 2026-10-11, finding 12)
    from assist import location
    run(location.set_sharing("erin", "erin", ["family"]))
    out = call(fam, {"person": "erin"}, channel={"channel": "whatsapp", "role": "couple_group",
                                                   "sender_user": "", "push_name": "Zio"})
    assert out == "Non posso dire la posizione di Erin a chi sta scrivendo."
    assert loc["daw_calls"] == [] and loc["notified"] == []


# ── ora e giornata ──────────────────────────────────────────────────────────

def test_at_time_and_day_summary(loc, fake):
    from datetime import datetime, timedelta
    from assist import location
    tz = location.tz()
    base = datetime.now(tz).replace(hour=0, minute=0, second=0, microsecond=0)
    if datetime.now(tz) - base < timedelta(hours=11):
        base -= timedelta(days=1)          # serve una mattina gia' passata
    t = lambda h, m: int((base + timedelta(hours=h, minutes=m)).timestamp())  # noqa: E731
    g = lambda name, city="Bologna": {"properties": {"name": name, "city": city}}  # noqa: E731
    loc["points"]["tok-erin"] = [
        {"timestamp": t(8, 0), "latitude": "1", "longitude": "1", "geodata": g("Casa")},
        {"timestamp": t(8, 40), "latitude": "1", "longitude": "1", "geodata": g("Casa")},
        {"timestamp": t(9, 5), "latitude": "1", "longitude": "1"},
        {"timestamp": t(9, 30), "latitude": "1", "longitude": "1", "geodata": g("Ufficio", "Milano")},
        {"timestamp": t(10, 30), "latitude": "1", "longitude": "1", "geodata": g("Ufficio", "Milano")}]
    day = "oggi" if base.date() == datetime.now(tz).date() else base.date().isoformat()
    out = call(_p("erin"), {"day": day})
    assert "08:00–09:05 Casa, Bologna" in out and "09:30–10:30 Ufficio, Milano" in out
    out = call(_p("erin"), {"at": "10:00", "day": day})
    assert "alle 10:00" in out and "Ufficio, Milano" in out and "punto piu' vicino: 09:30" in out
    p = loc["daw_calls"][-1].url.params
    assert p["order"] == "asc" and p["start_at"].endswith("Z")


# ── formattazione dell'eta' ─────────────────────────────────────────────────

@pytest.mark.parametrize("secs,txt", [
    (30, "adesso"), (100, "2 minuti fa"), (59 * 60 + 50, "1 ora fa"), (5 * 60, "5 minuti fa"),
    (3600 + 20 * 60, "1 ora e 20 minuti fa"), (2 * 3600 + 58 * 60, "3 ore fa"),
    (7 * 3600 + 40 * 60, "8 ore fa"), (30 * 3600, "1 giorno fa"), (3 * 86400, "3 giorni fa"),
    (None, "in un momento sconosciuto")])
def test_ago(secs, txt):
    from assist.location import ago
    assert ago(secs) == txt


# ── API dell'app ────────────────────────────────────────────────────────────

def test_sharing_api_self_only_and_admin(loc, fake, client):
    from assist import brain
    fake.add_token("sbmcp_cleo", "cleo+family", ["cleo", "family"])
    fake.add_token("sbmcp_erin", "erin+family", ["erin", "family"])
    fake.add_token("sbmcp_fam", "family", ["family"])
    r = client.get("/v1/app/location/sharing", headers=bearer("sbmcp_cleo"))
    assert r.status_code == 200
    j = r.json()
    assert j["share_with"] == [] and j["notify_on_lookup"] is True and j["explicit"] is False
    assert j["dawarich_connected"] is False and j["recent_lookups"] == []
    # Cleo non puo' toccare l'impostazione di Erin
    r = client.put("/v1/app/location/sharing", json={"user_id": "erin", "share_with": []},
                   headers=bearer("sbmcp_cleo"))
    assert r.status_code == 403
    # un profilo di gruppo non ha una posizione da condividere
    assert client.get("/v1/app/location/sharing", headers=bearer("sbmcp_fam")).status_code == 403
    # valori sconosciuti rifiutati
    r = client.put("/v1/app/location/sharing", json={"share_with": ["tutti"]}, headers=bearer("sbmcp_cleo"))
    assert r.status_code == 422
    # Erin non e' amministratore in questo registro -> 403 anche per lui
    r = client.put("/v1/app/location/sharing", json={"user_id": "cleo", "share_with": ["family"]},
                   headers=bearer("sbmcp_erin"))
    assert r.status_code == 403
    # ... con is_admin si', e Cleo viene avvisata
    run(brain.registry())
    brain._REG["users"]["erin"]["is_admin"] = True
    r = client.put("/v1/app/location/sharing", json={"user_id": "cleo", "share_with": ["family"]},
                   headers=bearer("sbmcp_erin"))
    assert r.status_code == 200 and r.json()["share_with"] == ["family"] and r.json()["updated_by"] == "erin"
    assert loc["notified"][-1][0] == "cleo" and "Erin ha attivato" in loc["notified"][-1][1]


def test_recent_lookups_visible_to_the_located_person(loc, fake, client):
    from assist import location
    fake.add_token("sbmcp_erin", "erin+family", ["erin", "family"])
    run(location.set_sharing("erin", "erin", ["family"]))
    call(_p("cleo"), {"person": "erin"})
    j = client.get("/v1/app/location/sharing", headers=bearer("sbmcp_erin")).json()
    assert j["share_with"] == ["family"] and j["dawarich_connected"] is True
    assert [(x["requester"], x["outcome"]) for x in j["recent_lookups"]] == [("cleo", "shown")]


def test_dawarich_error_does_not_leak_token(loc, fake):
    def boom(req):
        raise httpx.ConnectError("conn refused for api_key=tok-erin")
    fake.routes["GET daw/api/v1/points"] = boom
    out = call(_p("erin"))
    assert "tok-erin" not in out and "Non riesco a leggere la posizione di Erin" in out
