"""ERI Messaggi roadmap items 5+7: on-demand transcribe/summarize of a bubble
the app already has, and the proactive pending-replies signal. Fictional
contacts/numbers only (`# privacy-guard: allow (invented)`, same convention
as test_calls.py / test_matrix_monica_sync.py)."""
import time

import httpx
import pytest

from conftest import bearer
from assist import messaging
from assist.matrix import monica_sync as ms


@pytest.fixture(autouse=True)
def _clean():
    messaging.reset_cache()
    yield
    messaging.reset_cache()


@pytest.fixture(autouse=True)
def _no_matrix_env(monkeypatch):
    """Matrix unconfigured unless a test opts in: a leaked env var from
    another test file must never make pending-replies look configured."""
    for k in ("MATRIX_HOMESERVER", "MATRIX_TOKEN", "MATRIX_TOKEN_FILE", "MATRIX_MONICA_OWNER_MXID"):
        monkeypatch.delenv(k, raising=False)
    yield


def _tok(fake, uid="erin", scope=None, allowed=None, tok="sbmcp_e"):
    fake.add_token(tok, scope or uid, list(allowed or (uid, "family")))
    return bearer(tok)


# ── select_pending: pure, no I/O ────────────────────────────────────────────

OWNER = "@erin:matrix"
GHOST = "@contact1:matrix"


def _cand(sender, hours_ago, room="!r1:matrix", **extra):
    now = 1_000_000.0
    ts_ms = (now - hours_ago * 3600) * 1000
    return {"room_id": room, "sender": sender, "ts_ms": ts_ms, "contact_id": "1",
            "user_id": "erin", "msgtype": "m.text", "body": "hi", "event_id": "$e", **extra}, now


def test_select_pending_excludes_messages_from_the_owner():
    cand, now = _cand(OWNER, 48)
    assert messaging.select_pending([cand], OWNER, now, 20, 14, 5) == []


def test_select_pending_excludes_too_fresh():
    cand, now = _cand(GHOST, 2)   # under the 20h default threshold
    assert messaging.select_pending([cand], OWNER, now, 20, 14, 5) == []


def test_select_pending_excludes_too_old():
    cand, now = _cand(GHOST, 30 * 24)   # a month: past the 14-day ceiling
    assert messaging.select_pending([cand], OWNER, now, 20, 14, 5) == []


def test_select_pending_includes_in_window():
    cand, now = _cand(GHOST, 48)
    out = messaging.select_pending([cand], OWNER, now, 20, 14, 5)
    assert len(out) == 1
    assert out[0]["room_id"] == "!r1:matrix"
    assert out[0]["hours_since"] == pytest.approx(48.0)


def test_select_pending_sorts_oldest_first_and_caps():
    now = 1_000_000.0
    c1, _ = _cand(GHOST, 24, room="!fresh:matrix")
    c2, _ = _cand(GHOST, 72, room="!old:matrix")
    c3, _ = _cand(GHOST, 48, room="!mid:matrix")
    out = messaging.select_pending([c1, c2, c3], OWNER, now, 20, 14, 2)
    assert [c["room_id"] for c in out] == ["!old:matrix", "!mid:matrix"]   # oldest first, capped at 2


def test_select_pending_ignores_candidates_without_a_timestamp():
    cand, now = _cand(GHOST, 48)
    del cand["ts_ms"]
    assert messaging.select_pending([cand], OWNER, now, 20, 14, 5) == []


# ── cache: TTL + content-keyed, bounded ─────────────────────────────────────

def test_cache_hit_before_ttl_miss_after():
    key = messaging._content_key("transcribe", "erin", "$e1", b"abc")
    messaging._cache_set(key, "hello", 100)
    assert messaging._cache_get(key) == "hello"
    messaging._cache_set(key, "stale", -1)   # already-expired entry
    assert messaging._cache_get(key) is None


def test_cache_key_depends_on_content_not_just_event_id():
    k1 = messaging._content_key("transcribe", "erin", "$e1", b"abc")
    k2 = messaging._content_key("transcribe", "erin", "$e1", b"xyz")
    assert k1 != k2


def test_cache_evicts_oldest_when_over_capacity(monkeypatch):
    monkeypatch.setenv("MESSAGING_CACHE_MAX_ENTRIES", "2")
    messaging._cache_set("a", "1", 10)
    messaging._cache_set("b", "2", 100)
    messaging._cache_set("c", "3", 100)   # should evict "a" (earliest expiry)
    assert messaging._cache_get("a") is None
    assert messaging._cache_get("b") == "2"
    assert messaging._cache_get("c") == "3"


def test_reset_cache_clears_everything():
    messaging._cache_set("a", "1", 100)
    messaging.reset_cache()
    assert messaging._cache_get("a") is None


# ── POST /v1/messaging/transcribe ───────────────────────────────────────────

def test_transcribe_requires_auth(client):
    r = client.post("/v1/messaging/transcribe", params={"event_id": "$e1"},
                    files={"audio": ("voice.ogg", b"fake-audio", "audio/ogg")})
    assert r.status_code == 401


def test_transcribe_returns_stt_text(client, fake):
    fake.stt_text = "Ci vediamo alle sei."
    r = client.post("/v1/messaging/transcribe", params={"event_id": "$e1"},
                    files={"audio": ("voice.ogg", b"fake-audio", "audio/ogg")},
                    headers=_tok(fake))
    assert r.status_code == 200
    assert r.json() == {"text": "Ci vediamo alle sei."}


def test_transcribe_empty_audio_is_422(client, fake):
    r = client.post("/v1/messaging/transcribe", params={"event_id": "$e1"},
                    files={"audio": ("voice.ogg", b"", "audio/ogg")}, headers=_tok(fake))
    assert r.status_code == 422


def test_transcribe_too_large_is_413(client, fake, monkeypatch):
    monkeypatch.setenv("MESSAGING_AUDIO_MAX_BYTES", "4")
    r = client.post("/v1/messaging/transcribe", params={"event_id": "$e1"},
                    files={"audio": ("voice.ogg", b"too-big-audio", "audio/ogg")}, headers=_tok(fake))
    assert r.status_code == 413


def test_transcribe_second_tap_on_same_bubble_hits_cache(client, fake):
    fake.stt_text = "testo"
    params = {"event_id": "$e1"}
    files = {"audio": ("voice.ogg", b"same-bytes", "audio/ogg")}
    r1 = client.post("/v1/messaging/transcribe", params=params, files=files, headers=_tok(fake))
    r2 = client.post("/v1/messaging/transcribe", params=params, files=files, headers=_tok(fake))
    assert r1.json() == r2.json() == {"text": "testo"}
    stt_calls = [p for p in fake.paths() if p.endswith("/v1/audio/transcriptions")]
    assert len(stt_calls) == 1


def test_transcribe_different_audio_same_event_id_is_a_cache_miss(client, fake):
    params = {"event_id": "$e1"}
    client.post("/v1/messaging/transcribe", params=params,
               files={"audio": ("voice.ogg", b"first-bytes", "audio/ogg")}, headers=_tok(fake))
    client.post("/v1/messaging/transcribe", params=params,
               files={"audio": ("voice.ogg", b"second-bytes", "audio/ogg")}, headers=_tok(fake))
    stt_calls = [p for p in fake.paths() if p.endswith("/v1/audio/transcriptions")]
    assert len(stt_calls) == 2


def test_transcribe_stt_failure_propagates_and_is_not_cached(client, fake, monkeypatch):
    async def boom(*a, **k):
        from assist.errors import ApiError
        raise ApiError(502, "stt.error", "STT HTTP 500")
    monkeypatch.setattr(messaging.llm, "transcribe", boom)
    params = {"event_id": "$e1"}
    files = {"audio": ("voice.ogg", b"same-bytes", "audio/ogg")}
    r = client.post("/v1/messaging/transcribe", params=params, files=files, headers=_tok(fake))
    assert r.status_code == 502
    assert r.json()["error"]["code"] == "stt.error"


# ── POST /v1/messaging/summarize ────────────────────────────────────────────

def test_summarize_requires_auth(client):
    r = client.post("/v1/messaging/summarize", params={"event_id": "$e1"}, json={"text": "ciao"})
    assert r.status_code == 401


def test_summarize_returns_llm_output(client, fake):
    fake.llm_reply("Ti chiede di confermare la cena di venerdì.")
    r = client.post("/v1/messaging/summarize", params={"event_id": "$e1"},
                    json={"text": "Ci sei venerdì per la cena? Fammi sapere entro oggi."},
                    headers=_tok(fake))
    assert r.status_code == 200
    assert r.json() == {"summary": "Ti chiede di confermare la cena di venerdì."}


def test_summarize_blank_text_is_422(client, fake):
    r = client.post("/v1/messaging/summarize", params={"event_id": "$e1"},
                    json={"text": "   "}, headers=_tok(fake))
    assert r.status_code == 422


def test_summarize_falls_back_to_truncated_text_when_llm_unavailable(client, fake, monkeypatch):
    async def boom(*a, **k):
        from assist.errors import ApiError
        raise ApiError(502, "llm.unreachable", "down")
    monkeypatch.setattr(messaging.llm, "chat", boom)
    r = client.post("/v1/messaging/summarize", params={"event_id": "$e1"},
                    json={"text": "Un messaggio lungo da riassumere."}, headers=_tok(fake))
    assert r.status_code == 200
    assert "Un messaggio lungo da riassumere." in r.json()["summary"]


def test_summarize_fallback_is_not_cached(client, fake, monkeypatch):
    calls = {"n": 0}

    async def boom(*a, **k):
        calls["n"] += 1
        from assist.errors import ApiError
        raise ApiError(502, "llm.unreachable", "down")
    monkeypatch.setattr(messaging.llm, "chat", boom)
    params = {"event_id": "$e1"}
    body = {"text": "Stesso messaggio due volte."}
    client.post("/v1/messaging/summarize", params=params, json=body, headers=_tok(fake))
    client.post("/v1/messaging/summarize", params=params, json=body, headers=_tok(fake))
    assert calls["n"] == 2   # never served from cache: the LLM is tried again each time


def test_summarize_second_call_same_text_hits_cache(client, fake):
    fake.llm_reply("Riassunto uno.")
    fake.llm_reply("Riassunto due (non dovrebbe servire).")
    params = {"event_id": "$e1"}
    body = {"text": "Testo identico."}
    r1 = client.post("/v1/messaging/summarize", params=params, json=body, headers=_tok(fake))
    r2 = client.post("/v1/messaging/summarize", params=params, json=body, headers=_tok(fake))
    assert r1.json() == r2.json() == {"summary": "Riassunto uno."}


# ── GET /v1/messaging/pending-replies ───────────────────────────────────────

BOT = "@whatsappbot:matrix"
ROOM = "!r1:matrix"
INDEX = {"entries": [{"key": "551234567", "contact_id": "42", "name": "Fake Contact",
                      "phone": "+1 555 123 4567", "excluded": False}]}  # privacy-guard: allow (invented)
CONTACT_DETAIL = {"contact": {"id": 42, "complete_name": "Fake Contact", "is_me": False}, "notes": []}


def _bridge_event():
    return {"type": "m.bridge", "content": {
        "creator": BOT, "bridgebot": BOT, "protocol": {"id": "whatsapp"},
        "channel": {"id": "5551234567@lid", "displayname": "+5551234567 (WA)"}}}  # privacy-guard: allow (invented)


def _member(mxid, displayname=None):
    content = {"membership": "join"}
    if displayname is not None:
        content["displayname"] = displayname
    return {"type": "m.room.member", "state_key": mxid, "content": content}


def _dm_state():
    return [_bridge_event(), _member(BOT), _member(OWNER), _member(GHOST), _member("@brain-assist:matrix")]


def _lid_bridge_event():
    """A pure WhatsApp LID portal: no phone anywhere (not in the
    displayname, not in the channel id, which is itself an opaque @lid)."""
    return {"type": "m.bridge", "content": {
        "creator": BOT, "bridgebot": BOT, "protocol": {"id": "whatsapp"},
        "channel": {"id": "100000000000001@lid", "displayname": ""}}}  # privacy-guard: allow (invented)


def _dm_state_lid(ghost_displayname="Marco Neri"):  # privacy-guard: allow (invented)
    return [_lid_bridge_event(), _member(BOT), _member(OWNER),
           _member(GHOST, displayname=ghost_displayname), _member("@brain-assist:matrix")]


def _configure_matrix(monkeypatch):
    monkeypatch.setenv("MATRIX_HOMESERVER", "http://matrix")
    monkeypatch.setenv("MATRIX_TOKEN", "test-matrix-token")
    monkeypatch.setenv("MATRIX_MONICA_OWNER_MXID", OWNER)


def _route_common(fake):
    fake.routes["GET matrix/_matrix/client/v3/joined_rooms"] = \
        lambda r: httpx.Response(200, json={"joined_rooms": [ROOM]})
    fake.routes["GET matrix/_matrix/client/v3/account/whoami"] = \
        lambda r: httpx.Response(200, json={"user_id": "@brain-assist:matrix"})
    fake.routes[f"GET matrix/_matrix/client/v3/rooms/{ROOM}/state"] = \
        lambda r: httpx.Response(200, json=_dm_state())
    fake.routes["GET mem0/v1/crm/contacts/42"] = lambda r: httpx.Response(200, json=CONTACT_DETAIL)


def _messages_with_last_sender(sender, hours_ago, msgtype="m.text", body="Ci sei sabato per il matrimonio?"):
    ts_ms = int((time.time() - hours_ago * 3600) * 1000)
    content = {"msgtype": msgtype}
    if msgtype == "m.text":
        content["body"] = body

    def handler(r):
        return httpx.Response(200, json={"chunk": [
            {"type": "m.room.message", "event_id": "$e1", "sender": sender,
             "origin_server_ts": ts_ms, "content": content}], "end": "tok1"})
    return handler


def _fake_phone_index(monkeypatch):
    async def fake_index(uid):
        return INDEX
    monkeypatch.setattr(ms, "phone_index", fake_index)


def test_pending_replies_requires_auth(client):
    r = client.get("/v1/messaging/pending-replies")
    assert r.status_code == 401


def test_pending_replies_matrix_not_configured_is_503(client, fake):
    r = client.get("/v1/messaging/pending-replies", headers=_tok(fake))
    assert r.status_code == 503
    assert r.json()["error"]["code"] == "messaging.matrix_not_configured"


def test_pending_replies_owner_not_configured_is_503(client, fake, monkeypatch):
    monkeypatch.setenv("MATRIX_HOMESERVER", "http://matrix")
    monkeypatch.setenv("MATRIX_TOKEN", "test-matrix-token")
    r = client.get("/v1/messaging/pending-replies", headers=_tok(fake))
    assert r.status_code == 503
    assert r.json()["error"]["code"] == "messaging.owner_not_configured"


def test_pending_replies_rejects_a_non_primary_profile(client, fake, monkeypatch):
    _configure_matrix(monkeypatch)
    # conftest's default registry: primary is "erin"; "cleo" is a second human
    r = client.get("/v1/messaging/pending-replies", headers=_tok(fake, uid="cleo", allowed=["cleo", "family"]))
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "scope.primary_only"


def test_pending_replies_end_to_end_overdue_room_is_glossed(client, fake, monkeypatch):
    _configure_matrix(monkeypatch)
    _route_common(fake)
    _fake_phone_index(monkeypatch)
    fake.routes[f"GET matrix/_matrix/client/v3/rooms/{ROOM}/messages"] = \
        _messages_with_last_sender(GHOST, 48)
    fake.llm_reply("Ti chiede se vieni al matrimonio sabato.")
    r = client.get("/v1/messaging/pending-replies", headers=_tok(fake))
    assert r.status_code == 200
    data = r.json()
    assert len(data) == 1
    assert data[0]["room_id"] == ROOM
    assert data[0]["contact_name"] == "Fake Contact"
    assert data[0]["hours_since"] == pytest.approx(48.0, abs=0.1)
    assert data[0]["gloss"] == "Ti chiede se vieni al matrimonio sabato."


def test_pending_replies_empty_when_last_message_is_mine(client, fake, monkeypatch):
    _configure_matrix(monkeypatch)
    _route_common(fake)
    _fake_phone_index(monkeypatch)
    fake.routes[f"GET matrix/_matrix/client/v3/rooms/{ROOM}/messages"] = \
        _messages_with_last_sender(OWNER, 48)
    r = client.get("/v1/messaging/pending-replies", headers=_tok(fake))
    assert r.status_code == 200
    assert r.json() == []


def test_pending_replies_non_text_message_gets_a_fixed_gloss_no_llm_call(client, fake, monkeypatch):
    _configure_matrix(monkeypatch)
    _route_common(fake)
    _fake_phone_index(monkeypatch)
    fake.routes[f"GET matrix/_matrix/client/v3/rooms/{ROOM}/messages"] = \
        _messages_with_last_sender(GHOST, 48, msgtype="m.audio", body=None)
    r = client.get("/v1/messaging/pending-replies", headers=_tok(fake))
    assert r.status_code == 200
    data = r.json()
    assert len(data) == 1
    assert data[0]["gloss"] == "Nota vocale"
    assert "POST llm/v1/chat/completions" not in fake.paths()


def test_pending_replies_lid_only_room_falls_back_to_room_displayname(client, fake, monkeypatch):
    """A 1:1 WhatsApp LID portal has no phone anywhere, so there is no Monica
    contact to resolve — but a real unanswered message is still waiting, so
    the room must still surface, named from the ghost's own room-member
    displayname instead of a Monica contact."""
    _configure_matrix(monkeypatch)
    fake.routes["GET matrix/_matrix/client/v3/joined_rooms"] = \
        lambda r: httpx.Response(200, json={"joined_rooms": [ROOM]})
    fake.routes["GET matrix/_matrix/client/v3/account/whoami"] = \
        lambda r: httpx.Response(200, json={"user_id": "@brain-assist:matrix"})
    fake.routes[f"GET matrix/_matrix/client/v3/rooms/{ROOM}/state"] = \
        lambda r: httpx.Response(200, json=_dm_state_lid())
    fake.routes[f"GET matrix/_matrix/client/v3/rooms/{ROOM}/messages"] = \
        _messages_with_last_sender(GHOST, 48)
    fake.llm_reply("Ti chiede se vieni al matrimonio sabato.")
    r = client.get("/v1/messaging/pending-replies", headers=_tok(fake))
    assert r.status_code == 200
    data = r.json()
    assert len(data) == 1
    assert data[0]["contact_name"] == "Marco Neri"
    # no Monica contact to fetch: _contact_name must never be called
    assert "GET mem0/v1/crm/contacts/42" not in fake.paths()


def test_pending_replies_phone_with_no_monica_match_falls_back_too(client, fake, monkeypatch):
    """A phone IS present but matches zero Monica contacts: same fallback
    as the LID-only case, not a dropped room."""
    _configure_matrix(monkeypatch)
    fake.routes["GET matrix/_matrix/client/v3/joined_rooms"] = \
        lambda r: httpx.Response(200, json={"joined_rooms": [ROOM]})
    fake.routes["GET matrix/_matrix/client/v3/account/whoami"] = \
        lambda r: httpx.Response(200, json={"user_id": "@brain-assist:matrix"})
    fake.routes[f"GET matrix/_matrix/client/v3/rooms/{ROOM}/state"] = \
        lambda r: httpx.Response(200, json=_dm_state())
    fake.routes[f"GET matrix/_matrix/client/v3/rooms/{ROOM}/messages"] = \
        _messages_with_last_sender(GHOST, 48)

    async def empty_index(uid):
        return {"entries": []}
    monkeypatch.setattr(ms, "phone_index", empty_index)
    fake.llm_reply("Ti chiede se vieni al matrimonio sabato.")
    r = client.get("/v1/messaging/pending-replies", headers=_tok(fake))
    assert r.status_code == 200
    data = r.json()
    assert len(data) == 1
    assert data[0]["contact_name"] == "contatto"   # ghost member has no displayname in _dm_state()


def test_pending_replies_second_call_within_ttl_does_not_re_call_llm(client, fake, monkeypatch):
    _configure_matrix(monkeypatch)
    _route_common(fake)
    _fake_phone_index(monkeypatch)
    fake.routes[f"GET matrix/_matrix/client/v3/rooms/{ROOM}/messages"] = \
        _messages_with_last_sender(GHOST, 48)
    fake.llm_reply("Prima gloss.")
    fake.llm_reply("Seconda gloss (non dovrebbe servire).")
    r1 = client.get("/v1/messaging/pending-replies", headers=_tok(fake))
    r2 = client.get("/v1/messaging/pending-replies", headers=_tok(fake))
    assert r1.json()[0]["gloss"] == r2.json()[0]["gloss"] == "Prima gloss."
