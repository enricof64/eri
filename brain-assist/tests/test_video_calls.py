# SPDX-License-Identifier: MPL-2.0
"""Video-call links (assist/video_calls): contract, tokens, password, lobby, rotation, limits, kill switch, key hygiene."""
import asyncio
import base64
import hashlib
import hmac
import json
import logging
import sqlite3
import time

import pytest

from conftest import bearer
from assist.video_calls import livekit, recorder, service, settings, store, tokens

H = bearer("sbmcp_nova")
KEYS = {"api": "devkey", "secret": "s3cret-example-value-0123456789abcdef"}
BASE = "https://calls.example.org"
CALL_HOST = {"host": "calls.example.org"}


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch, fake):
    kf = tmp_path / "keys"
    kf.write_text(f"{KEYS['api']}: {KEYS['secret']}\n")
    kf.chmod(0o600)
    monkeypatch.setenv("VIDEO_CALLS_ENABLED", "1")
    monkeypatch.setenv("VIDEO_CALL_STORE", str(tmp_path / "vc.sqlite"))
    monkeypatch.setenv("LIVEKIT_KEYS_FILE", str(kf))
    monkeypatch.setenv("LIVEKIT_URL", "wss://rtc.example.org")
    monkeypatch.setenv("LIVEKIT_API_URL", "http://livekit:7880")
    monkeypatch.setenv("VIDEO_CALL_BASE_URL", BASE)
    monkeypatch.setenv("VIDEO_CALLS_E2EE_OFF", "1")
    for n in ("VIDEO_CALLS_RECORDING_ENABLED", "VIDEO_CALL_ALLOW_ANY_HOST", "VIDEO_CALL_MAX_ACTIVE", "VIDEO_CALL_CREATE_PER_HOUR"):
        monkeypatch.delenv(n, raising=False)
    fake.add_token("sbmcp_nova", "nova", ["nova"])
    fake.add_token("sbmcp_luna", "luna", ["luna"])
    fake.add_token("sbmcp_svc", "all", ["all"], name="svc")
    service.LIMITS.reset()
    calls = []

    async def post(method, body, room=""):
        calls.append((method, body))
        return {}
    monkeypatch.setattr(livekit, "_post", post)
    monkeypatch.setattr(recorder, "BACKEND", None)
    env.calls = calls
    yield


def create(client, **body):
    r = client.post("/v1/calls/video", headers=H, json=body)
    assert r.status_code == 200, r.text
    return r.json()


def parts(url):
    path, _, frag = url.partition("#")
    base, _, q = path.partition("?t=")
    return base, q, frag


def join(client, token, **kw):
    return client.post("/c/api/join", headers=CALL_HOST, json={"t": token, **kw})


def b64d(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def test_flag_off_every_route_is_404(client, monkeypatch):
    monkeypatch.setenv("VIDEO_CALLS_ENABLED", "0")
    assert client.post("/v1/calls/video", headers=H, json={}).status_code == 404
    assert client.get("/v1/calls/video", headers=H).status_code == 404
    assert client.get("/c/vc_" + "ab" * 10, headers=CALL_HOST).status_code == 404
    assert client.post("/c/api/join", headers=CALL_HOST, json={"t": "x"}).status_code == 404
    assert client.get("/c/static/guest.js", headers=CALL_HOST).status_code == 404


def test_contract_keys_are_exactly_the_agreed_ones(client):
    out = create(client, title="Standup", contact_ref="ref-1")
    assert set(out) == {"call_id", "host_url", "guest_url", "expires_at", "features"}
    assert isinstance(out["expires_at"], int) and out["expires_at"] > time.time()
    assert set(out["features"]) >= {"e2ee", "password", "lobby", "recording", "max_participants"}
    assert out["features"]["e2ee"] is True and out["features"]["recording"] == "off"
    base, tok, frag = parts(out["guest_url"])
    assert base == f"{BASE}/c/{out['call_id']}" and tok and tokens.E2EE_KEY.match(frag)
    assert parts(out["host_url"])[2] == frag


def test_every_body_field_of_the_contract_is_accepted(client):
    create(client, title="x", ttl_s=600, e2ee=False, password="hunter22", lobby=True, recording="host", contact_ref="c")
    assert client.post("/v1/calls/video", headers=H, json={"recording": "everyone"}).status_code == 422


def test_without_e2ee_there_is_no_fragment(client):
    out = create(client, e2ee=False)
    assert "#" not in out["guest_url"] and out["features"]["e2ee"] is False


def test_auth_person_only(client):
    assert client.post("/v1/calls/video", json={}).status_code == 401
    r = client.post("/v1/calls/video", headers=bearer("sbmcp_svc"), json={})
    assert r.status_code == 403 and r.json()["error"]["code"] == "video.not_a_person"


def test_another_person_cannot_see_or_end_my_call(client):
    cid = create(client)["call_id"]
    other = bearer("sbmcp_luna")
    assert client.get(f"/v1/calls/video/{cid}", headers=other).status_code == 404
    assert client.delete(f"/v1/calls/video/{cid}", headers=other).status_code == 404
    assert client.get(f"/v1/calls/video/{cid}", headers=H).status_code == 200


def test_guest_joins_with_a_valid_livekit_token(client):
    out = create(client, title="Standup")
    _, tok, frag = parts(out["guest_url"])
    r = join(client, tok, name="  Iris  ")
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["url"] == "wss://rtc.example.org" and j["role"] == "guest" and j["e2ee"] is True and j["recording"] is False
    head, pay, sig = j["token"].split(".")
    want = hmac.new(KEYS["secret"].encode(), f"{head}.{pay}".encode(), hashlib.sha256).digest()
    assert hmac.compare_digest(b64d(sig), want)
    c = json.loads(b64d(pay))
    assert c["iss"] == KEYS["api"] and c["name"] == "Iris" and c["sub"] == j["identity"] and c["sub"].startswith("g_")
    assert c["video"]["room"] == out["call_id"] and c["video"]["roomJoin"] and not c["video"].get("roomAdmin")
    assert 0 < c["exp"] - time.time() <= 3600
    assert frag not in json.dumps(j)                       # the key is not in anything the server answers
    assert ("CreateRoom", ) == tuple(m for m, _ in env.calls[:1])


def test_tampered_or_foreign_tokens_are_the_same_404(client):
    out = create(client)
    _, tok, _ = parts(out["guest_url"])
    for bad in (tok[:-2] + "xx", "garbage", tok.replace(".g.", ".h."), ""):
        r = join(client, bad)
        assert r.status_code == 404 and r.json()["error"]["code"] == "call.link_invalid"


def test_expired_link_and_ended_call_are_410(client, monkeypatch):
    out = create(client, ttl_s=60)
    _, tok, _ = parts(out["guest_url"])
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 61)
    assert join(client, tok).status_code == 410
    monkeypatch.setattr(time, "time", real)
    out2 = create(client)
    _, tok2, _ = parts(out2["guest_url"])
    assert client.delete(f"/v1/calls/video/{out2['call_id']}", headers=H).status_code == 200
    r = join(client, tok2)
    assert r.status_code == 410 and r.json()["error"]["code"] == "call.ended"
    assert ("DeleteRoom", {"room": out2["call_id"]}) in env.calls


def test_password_required_wrong_right_and_lockout(client):
    out = create(client, password="open-sesame")
    _, tok, _ = parts(out["guest_url"])
    assert join(client, tok).json()["error"]["code"] == "call.password_required"
    for _ in range(5):
        r = join(client, tok, password="nope")
        assert r.status_code == 401 and r.json()["error"]["code"] == "call.password_wrong"
    assert join(client, tok, password="open-sesame").status_code == 429       # locked out, even with the right one
    row = store.get(out["call_id"])
    assert "open-sesame" not in row["pw_hash"] and ":" in row["pw_hash"]


def test_password_right_first_time(client):
    out = create(client, password="open-sesame")
    _, tok, _ = parts(out["guest_url"])
    assert join(client, tok, password="open-sesame").status_code == 200


def test_host_link_skips_password_and_gets_host_role(client):
    out = create(client, password="open-sesame", lobby=True)
    _, tok, _ = parts(out["host_url"])
    j = join(client, tok).json()
    assert j["role"] == "host" and j["identity"].startswith("host_")


def test_rotate_invalidates_old_guest_link_not_host_link(client):
    out = create(client)
    _, old, key = parts(out["guest_url"])
    _, host_tok, _ = parts(out["host_url"])
    r = client.post(f"/v1/calls/video/{out['call_id']}/rotate", headers=H, json={"e2ee_key": key})
    assert r.status_code == 200
    new = r.json()
    assert parts(new["guest_url"])[2] == key and parts(new["guest_url"])[1] != old
    assert join(client, old).json()["error"]["code"] == "call.replaced"
    assert join(client, parts(new["guest_url"])[1]).status_code == 200
    assert join(client, host_tok).status_code == 200


def test_rotate_without_the_key_returns_a_link_without_a_fragment(client):
    out = create(client)
    new = client.post(f"/v1/calls/video/{out['call_id']}/rotate", headers=H).json()
    assert "#" not in new["guest_url"] and new["e2ee_key_required"] is True
    assert client.post(f"/v1/calls/video/{out['call_id']}/rotate", headers=H, json={"e2ee_key": "short"}).status_code == 422


def test_the_e2ee_key_is_never_stored_logged_or_audited(client, caplog, tmp_path):
    caplog.set_level(logging.DEBUG)
    out = create(client, title="Standup", password="open-sesame")
    key = parts(out["guest_url"])[2]
    _, tok, _ = parts(out["guest_url"])
    join(client, tok, password="open-sesame", name="Iris")
    client.post(f"/v1/calls/video/{out['call_id']}/rotate", headers=H, json={"e2ee_key": key})
    client.get(f"/v1/calls/video/{out['call_id']}", headers=H)
    client.delete(f"/v1/calls/video/{out['call_id']}", headers=H)
    assert key not in caplog.text
    raw = open(settings.store_path(), "rb").read()
    assert key.encode() not in raw
    dump = "\n".join(sqlite3.connect(settings.store_path()).iterdump())
    assert key not in dump and "Iris" not in dump                       # nor the name (audit counts only)
    assert all(key not in json.dumps(b) for _, b in env.calls)         # nor sent to LiveKit


def test_audit_rows_have_codes_and_counts_only(client):
    out = create(client)
    join(client, parts(out["guest_url"])[1], name="Iris")
    counts = store.audit_counts("nova")
    assert counts["created"] == 1 and counts["joined_guest"] == 1
    cols = [r[1] for r in sqlite3.connect(settings.store_path()).execute("PRAGMA table_info(video_audit)")]
    assert cols == ["id", "ts", "owner", "call_id", "event"]


def test_rate_limit_and_active_cap(client, monkeypatch):
    monkeypatch.setenv("VIDEO_CALL_MAX_ACTIVE", "2")
    create(client)
    create(client)
    r = client.post("/v1/calls/video", headers=H, json={})
    assert r.status_code == 429 and r.json()["error"]["code"] == "video.too_many_active"
    monkeypatch.setenv("VIDEO_CALL_MAX_ACTIVE", "50")
    monkeypatch.setenv("VIDEO_CALL_CREATE_PER_HOUR", "3")
    r = client.post("/v1/calls/video", headers=H, json={})
    assert r.status_code == 429 and r.json()["error"]["code"] == "video.rate_limited"


def test_join_rate_limit_per_address(client, monkeypatch):
    monkeypatch.setenv("VIDEO_CALL_JOIN_PER_MIN", "3")
    for _ in range(3):
        assert join(client, "garbage").status_code == 404
    assert join(client, "garbage").status_code == 429


def test_guest_cap(client, monkeypatch):
    monkeypatch.setenv("VIDEO_CALL_MAX_PARTICIPANTS", "2")
    out = create(client)
    tok = parts(out["guest_url"])[1]
    assert [join(client, tok).status_code for _ in range(6)] == [200] * 6
    assert join(client, tok).json()["error"]["code"] == "call.full"


def test_kill_switch(client):
    out = create(client)
    tok = parts(out["guest_url"])[1]
    assert client.put("/v1/calls/video/kill", headers=H, json={"killed": True}).status_code == 403   # not an admin
    service.set_killed("erin", True)
    assert client.post("/v1/calls/video", headers=H, json={}).json()["error"]["code"] == "video.killed"
    assert join(client, tok).json()["error"]["code"] == "call.killed"
    service.set_killed("erin", False)
    assert join(client, tok).status_code == 200


def test_unconfigured_is_503(client, monkeypatch):
    monkeypatch.delenv("LIVEKIT_URL")
    r = client.post("/v1/calls/video", headers=H, json={})
    assert r.status_code == 503 and r.json()["error"]["code"] == "video.not_configured"


def test_lobby_flow(client):
    out = create(client, lobby=True)
    cid, tok = out["call_id"], parts(out["guest_url"])[1]
    r = join(client, tok, name="Iris")
    assert r.status_code == 202 and r.json()["status"] == "waiting"
    wid = r.json()["wait_id"]
    assert join(client, tok, wait_id=wid).status_code == 202
    waiting = client.get(f"/v1/calls/video/{cid}/lobby", headers=H).json()["waiting"]
    assert [w["wait_id"] for w in waiting] == [wid] and waiting[0]["name"] == "Iris"
    assert client.get(f"/v1/calls/video/{cid}/lobby", headers=bearer("sbmcp_luna")).status_code == 404
    assert client.post(f"/v1/calls/video/{cid}/lobby/{wid}", headers=H, json={"admit": True}).status_code == 200
    assert join(client, tok, wait_id=wid).status_code == 200
    assert join(client, tok, wait_id=wid).status_code == 404                     # an admission is used once
    wid2 = join(client, tok, name="Max").json()["wait_id"]
    client.post(f"/v1/calls/video/{cid}/lobby/{wid2}", headers=H, json={"admit": False})
    r = join(client, tok, wait_id=wid2)
    assert r.status_code == 403 and r.json()["error"]["code"] == "call.denied"


def test_status_list_and_end(client):
    out = create(client, title="Standup", contact_ref="ref-1")
    cid = out["call_id"]
    s = client.get(f"/v1/calls/video/{cid}", headers=H).json()
    assert s["state"] == "active" and s["contact_ref"] == "ref-1" and s["guests_joined"] == 0
    assert [c["call_id"] for c in client.get("/v1/calls/video", headers=H).json()["calls"]] == [cid]
    client.delete(f"/v1/calls/video/{cid}", headers=H)
    assert client.get("/v1/calls/video", headers=H).json()["calls"] == []
    assert client.get(f"/v1/calls/video/{cid}", headers=H).json()["state"] == "ended"


def test_sweep_closes_expired_rooms_and_purges(client, monkeypatch):
    out = create(client, ttl_s=60)
    now = time.time()
    r = asyncio.run(service.sweep(now + 120))
    assert r["expired"] == 1 and ("DeleteRoom", {"room": out["call_id"]}) in env.calls
    r = asyncio.run(service.sweep(now + 120 + 8 * 86400))
    assert r["purged"] == 1 and store.get(out["call_id"]) is None


# ── the public page ──────────────────────────────────────────────────────────

def test_page_is_one_shell_with_strict_headers(client):
    a = client.get("/c/vc_" + "ab" * 10, headers=CALL_HOST)
    b = client.get("/c/vc_" + "cd" * 10 + "?lang=fr", headers=CALL_HOST)
    assert a.status_code == b.status_code == 200
    csp = a.headers["content-security-policy"]
    assert "script-src 'self'" in csp and "worker-src 'self'" in csp and "wss://rtc.example.org" in csp and "frame-ancestors 'none'" in csp
    assert a.headers["referrer-policy"] == "no-referrer" and "noindex" in a.headers["x-robots-tag"]
    assert "Appel vidéo" in b.text and "<script>" not in a.text.replace("<script src", "")
    assert client.get("/c/not-a-call", headers=CALL_HOST).status_code == 404


def test_host_guard_both_directions(client):
    assert client.get("/c/vc_" + "ab" * 10, headers={"host": "other.example.org"}).status_code == 404   # /c/ only on the call host
    assert client.get("/health", headers=CALL_HOST).status_code == 404                                    # on the call host ONLY /c/
    assert client.get("/c/static/guest.js", headers=CALL_HOST).status_code == 200
    assert client.get("/c/static/vendor/livekit-client.umd.js", headers=CALL_HOST).status_code == 200
    assert client.get("/c/static/../main.py", headers=CALL_HOST).status_code == 404
    assert client.get("/c/static/guest.py", headers=CALL_HOST).status_code == 404


# ── recording (the host's button; backend is slice 2) ────────────────────────

class FakeRecorder:
    def __init__(self):
        self.started, self.stopped = [], []

    async def start(self, call, rid, key):
        self.started.append((call["id"], rid, key))

    async def stop(self, rid):
        self.stopped.append(rid)


def rec(client, cid, action, **kw):
    return client.post(f"/v1/calls/video/{cid}/recording", headers=H, json={"action": action, **kw})


def test_recording_is_off_by_default(client):
    cid = create(client, recording="host")["call_id"]
    r = rec(client, cid, "start")
    assert r.status_code == 404 and r.json()["error"]["code"] == "video.recording_off"


def test_recording_needs_a_call_created_for_it_and_a_backend(client, monkeypatch):
    monkeypatch.setenv("VIDEO_CALLS_RECORDING_ENABLED", "1")
    plain = create(client)["call_id"]
    assert rec(client, plain, "start").json()["error"]["code"] == "video.recording_not_allowed"
    cid = create(client, recording="host")["call_id"]
    r = rec(client, cid, "start")
    assert r.status_code == 503 and r.json()["error"]["code"] == "video.recorder_unavailable"
    assert client.get(f"/v1/calls/video/{cid}", headers=H).json()["recording_state"] == "idle"    # nothing is shown as recording


def test_recording_start_stop_indicator_and_key_handover(client, monkeypatch):
    monkeypatch.setenv("VIDEO_CALLS_RECORDING_ENABLED", "1")
    fr = FakeRecorder()
    monkeypatch.setattr(recorder, "BACKEND", fr)
    out = create(client, recording="host")
    cid = out["call_id"]
    key = parts(out["host_url"])[2]
    assert rec(client, cid, "start").json()["error"]["code"] == "video.key_required"     # E2EE call: the host's client supplies the key
    r = rec(client, cid, "start", e2ee_key=key)
    assert r.status_code == 200 and r.json()["recording_state"] == "recording"
    assert fr.started[0][0] == cid and fr.started[0][2] == key
    assert rec(client, cid, "start", e2ee_key=key).json()["recording_id"] == r.json()["recording_id"]    # idempotent
    j = join(client, parts(out["guest_url"])[1]).json()
    assert j["recording"] is True                                                          # the indicator, by default
    assert ("UpdateRoomMetadata", {"room": cid, "metadata": '{"rec":true}'}) in env.calls
    rec(client, cid, "stop", indicator=False)
    assert fr.stopped == [r.json()["recording_id"]]
    assert key.encode() not in open(settings.store_path(), "rb").read()


def test_only_the_host_link_can_press_record_on_the_page(client, monkeypatch):
    monkeypatch.setenv("VIDEO_CALLS_RECORDING_ENABLED", "1")
    monkeypatch.setattr(recorder, "BACKEND", FakeRecorder())
    out = create(client, recording="host", e2ee=False)
    g = client.post("/c/api/recording", headers=CALL_HOST, json={"t": parts(out["guest_url"])[1], "action": "start"})
    assert g.status_code == 403 and g.json()["error"]["code"] == "call.host_only"
    h = client.post("/c/api/recording", headers=CALL_HOST, json={"t": parts(out["host_url"])[1], "action": "start"})
    assert h.status_code == 200 and h.json()["recording_state"] == "recording"


def test_indicator_can_be_turned_off_only_by_the_host(client, monkeypatch):
    monkeypatch.setenv("VIDEO_CALLS_RECORDING_ENABLED", "1")
    monkeypatch.setattr(recorder, "BACKEND", FakeRecorder())
    out = create(client, recording="host", e2ee=False, recording_indicator=False)
    rec(client, out["call_id"], "start")
    assert join(client, parts(out["guest_url"])[1]).json()["recording"] is False


def test_blank_and_null_fields_of_an_app_form_mean_not_given(client):
    out = create(client, title="", password="", contact_ref=None, e2ee=None, lobby=None, recording=None, ttl_s=None, recording_indicator=None)
    assert out["features"]["e2ee"] is True and out["features"]["password"] is False and out["features"]["recording"] == "off"
    assert tokens.E2EE_KEY.match(parts(out["guest_url"])[2])


def test_a_waiting_guest_is_not_locked_out_by_the_address_limit(client, monkeypatch):
    monkeypatch.setenv("VIDEO_CALL_JOIN_PER_MIN", "3")
    out = create(client, lobby=True)
    tok = parts(out["guest_url"])[1]
    wid = join(client, tok, name="Iris").json()["wait_id"]
    assert [join(client, tok, wait_id=wid).status_code for _ in range(25)] == [202] * 25


def test_a_room_that_cannot_be_created_is_a_503_not_a_dead_token(client, monkeypatch):
    out = create(client)

    async def down(method, body, room=""):
        return None
    monkeypatch.setattr(livekit, "_post", down)
    r = join(client, parts(out["guest_url"])[1])
    assert r.status_code == 503 and r.json()["error"]["code"] == "call.unavailable"


def test_capability_flags_in_me_and_the_internal_report(client, monkeypatch):
    me = client.get("/v1/me", headers=H).json()
    assert me["video_calls"] is True and me["modules"]["video_calls"] is True and me["video_calls_e2ee_off"] is True
    monkeypatch.delenv("VIDEO_CALLS_E2EE_OFF")
    assert client.get("/v1/me", headers=H).json()["video_calls_e2ee_off"] is False
    monkeypatch.setenv("VIDEO_CALLS_ENABLED", "0")
    me = client.get("/v1/me", headers=H).json()
    assert me["video_calls"] is False and me["modules"]["video_calls"] is False and me["video_calls_e2ee_off"] is False
    monkeypatch.setenv("VIDEO_CALLS_ENABLED", "1")
    monkeypatch.delenv("LIVEKIT_URL")
    assert client.get("/v1/me", headers=H).json()["video_calls"] is False       # on but not usable: hidden
    from assist import modules
    assert set(modules.report()["video"]) == {"video_calls", "video_calls_e2ee_off"}


def test_e2ee_cannot_be_turned_off_unless_the_server_allows_it(client, monkeypatch):
    monkeypatch.delenv("VIDEO_CALLS_E2EE_OFF")
    r = client.post("/v1/calls/video", headers=H, json={"e2ee": False})
    assert r.status_code == 422 and r.json()["error"]["code"] == "video.e2ee_required"
    assert client.post("/v1/calls/video", headers=H, json={}).status_code == 200
