# SPDX-License-Identifier: AGPL-3.0-only
"""Matrix -> Monica facts (SPEC §190): the rules ported from the one-shot
`wa-analisi` pipeline (contact matched by phone, high-confidence facts
written straight to Monica, everything else queued, nothing before a room's
own baseline run), now incremental over brain-assist's own Matrix account.
Fictional contacts/numbers only (`# privacy-guard: allow (invented)`, same
convention as test_calls.py)."""
import asyncio
import json

import httpx
import pytest

from assist.matrix import client as mx
from assist.matrix import monica_sync as ms

BOT = "@whatsappbot:matrix"
SELF = "@brain-assist:matrix"
OWNER_MXID = "@erin:matrix"
GHOST = "@whatsapp_lid-999:matrix"
OWN_GHOST = "@whatsapp_lid-111:matrix"   # a ghost of the OWNER's own number, not the contact's
PHONE_DIGITS = "5551234567"      # privacy-guard: allow (invented)
OWNER_PHONE_DIGITS = "5559876543"  # privacy-guard: allow (invented)


def bridge_event(channel_id=f"{PHONE_DIGITS}@lid", displayname="+5551234567 (WA)",  # privacy-guard: allow (invented)
                 receiver=None):
    content = {"creator": BOT, "bridgebot": BOT, "protocol": {"id": "whatsapp"},
              "channel": {"id": channel_id, "displayname": displayname}}
    if receiver is not None:
        content["channel"]["fi.mau.receiver"] = receiver
    return {"type": "m.bridge", "content": content}


def member(mxid, membership="join", displayname=None):
    content = {"membership": membership}
    if displayname is not None:
        content["displayname"] = displayname
    return {"type": "m.room.member", "state_key": mxid, "content": content}


def dm_state(include_self=True, extra_humans=0):
    out = [bridge_event(), member(BOT), member(OWNER_MXID), member(GHOST)]
    if include_self:
        out.append(member(SELF))
    for i in range(extra_humans):
        out.append(member(f"@extra{i}:matrix"))
    return out


# ── pure functions: no I/O ──────────────────────────────────────────────────

def test_extract_phone_from_bridge_displayname():
    assert ms.extract_phone(bridge_event()) == PHONE_DIGITS


def test_extract_phone_falls_back_to_channel_id_when_not_a_lid():
    be = bridge_event(channel_id="15551234567", displayname="")
    assert ms.extract_phone(be) == "15551234567"


def test_extract_phone_empty_when_lid_and_no_displayname_digits():
    be = bridge_event(channel_id=f"{PHONE_DIGITS}@lid", displayname="unknown")
    assert ms.extract_phone(be) == ""


def test_newsletter_channel_detected():
    be = bridge_event(channel_id="1234567890@newsletter")
    assert ms._is_newsletter(be) is True
    assert ms._is_newsletter(bridge_event()) is False


def test_human_members_excludes_bot_and_self():
    assert sorted(ms.human_members(dm_state(), SELF)) == sorted([OWNER_MXID, GHOST])


def test_human_members_counts_a_group_chat_as_not_a_dm():
    state = dm_state(extra_humans=2)
    assert len(ms.human_members(state, SELF)) == 4   # owner + ghost + 2 extra: not a 1:1


def test_member_displayname_reads_the_member_event():
    state = [member(GHOST, displayname="Marco Neri")]  # privacy-guard: allow (invented)
    assert ms.member_displayname(state, GHOST) == "Marco Neri"


def test_member_displayname_none_when_blank_or_absent():
    assert ms.member_displayname([member(GHOST, displayname="  ")], GHOST) is None
    assert ms.member_displayname([member(GHOST)], GHOST) is None
    assert ms.member_displayname([], GHOST) is None


# ── self-ghost detection (root cause #1, confirmed live 2026-11-10/11): the owner's own
# WhatsApp-sent message landing on a ghost of his own number, not his literal bot mxid ───────────

def _own_ghost_state():
    """A 1:1 portal where the owner's own number ALSO shows up as a ghost (e.g. the double-puppet
    gap `is_own_sender`'s own doc describes): bridge bot, the owner's literal mxid, HIS OWN ghost
    (displayname is his own phone, "(WA)" suffix included), and the real contact's ghost."""
    be = bridge_event(receiver=f"+{OWNER_PHONE_DIGITS}")  # privacy-guard: allow (invented)
    return [be, member(BOT), member(OWNER_MXID),
           member(OWN_GHOST, displayname=f"+{OWNER_PHONE_DIGITS} (WA)"),  # privacy-guard: allow (invented)
           member(GHOST, displayname="Marco Neri"), member(SELF)]  # privacy-guard: allow (invented)


def test_is_own_sender_true_for_the_literal_owner_mxid():
    assert ms.is_own_sender(OWNER_MXID, dm_state(), OWNER_MXID) is True


def test_is_own_sender_false_for_a_contact_ghost_with_an_ordinary_name():
    state = [member(GHOST, displayname="Marco Neri")]  # privacy-guard: allow (invented)
    assert ms.is_own_sender(GHOST, state, OWNER_MXID) is False


def test_is_own_sender_true_for_a_ghost_whose_name_matches_the_room_bridge_login():
    """The actual root-cause-#1 shape: a ghost mxid that is NOT the literal owner mxid, but whose
    own room-member displayname (bridge "(WA)" suffix stripped) matches this room's own
    `fi.mau.receiver` login number by the last-9-digits key."""
    state = _own_ghost_state()
    assert ms.is_own_sender(OWN_GHOST, state, OWNER_MXID) is True
    assert ms.is_own_sender(GHOST, state, OWNER_MXID) is False   # the real contact: never caught


def test_is_own_sender_false_when_the_room_has_no_bridge_login_and_no_union_given():
    """`fi.mau.receiver` omitted (single-login bridge, per ChatModels.kt's own doc): without the
    cross-room union, a phone-shaped ghost name cannot be matched against anything."""
    state = [bridge_event(), member(BOT), member(OWNER_MXID),
            member(OWN_GHOST, displayname=f"+{OWNER_PHONE_DIGITS} (WA)")]  # privacy-guard: allow (invented)
    assert ms.is_own_sender(OWN_GHOST, state, OWNER_MXID) is False


def test_is_own_sender_true_via_the_cross_room_union_when_this_room_omits_the_login():
    """The single-login gap, closed: another room's `fi.mau.receiver` supplies the key this room's
    own bridge event doesn't carry."""
    state = [bridge_event(), member(BOT), member(OWNER_MXID),
            member(OWN_GHOST, displayname=f"+{OWNER_PHONE_DIGITS} (WA)")]  # privacy-guard: allow (invented)
    union = ms.own_login_keys_union([[bridge_event(receiver=f"+{OWNER_PHONE_DIGITS}")]])  # privacy-guard: allow (invented)
    assert ms.is_own_sender(OWN_GHOST, state, OWNER_MXID, union) is True


def test_own_login_keys_union_skips_rooms_without_a_receiver():
    union = ms.own_login_keys_union([[bridge_event()], [bridge_event(receiver=f"+{OWNER_PHONE_DIGITS}")], None])  # privacy-guard: allow (invented)
    assert union == {ms.match_key(OWNER_PHONE_DIGITS)}  # privacy-guard: allow (invented)


def test_distinct_person_count_collapses_the_owners_literal_mxid_and_his_own_ghost():
    """Three joined "humans" (owner literal + owner's own-ghost + the real contact) are really
    just TWO distinct people once the owner's own identities collapse — the double-puppet gap
    must not make `eligible_contact` see this as "a group" and drop it."""
    state = _own_ghost_state()
    assert len(ms.human_members(state, SELF)) == 3        # un-collapsed: looks like a group
    assert ms.distinct_person_count(state, SELF, OWNER_MXID) == 2   # collapsed: still a 1:1


def test_distinct_person_count_treats_owner_plus_only_his_own_ghost_as_one_person():
    """A room whose two "humans" are BOTH the owner's own identities (no real contact at all) is
    a self-room: collapsed count 1, correctly made ineligible by `eligible_contact`'s `!= 2`."""
    be = bridge_event(receiver=f"+{OWNER_PHONE_DIGITS}")  # privacy-guard: allow (invented)
    state = [be, member(BOT), member(OWNER_MXID),
            member(OWN_GHOST, displayname=f"+{OWNER_PHONE_DIGITS} (WA)"), member(SELF)]  # privacy-guard: allow (invented)
    assert ms.distinct_person_count(state, SELF, OWNER_MXID) == 1


def test_eligible_contact_accepts_a_room_hit_by_the_double_puppet_gap(monkeypatch):
    """End-to-end shape of root cause #1's fix: without `owner_mxid_`, this 3-"human" room is
    wrongly dropped as a group; with it, `eligible_contact` still finds the real contact."""
    async def fake_index(uid):
        return INDEX
    monkeypatch.setattr(ms, "phone_index", fake_index)
    state = _own_ghost_state()
    assert asyncio.run(ms.eligible_contact("!r:matrix", state, SELF, ["erin"])) is None   # old behaviour: dropped
    got = asyncio.run(ms.eligible_contact("!r:matrix", state, SELF, ["erin"], owner_mxid_=OWNER_MXID))
    assert got == ("erin", "42")


def test_gate_accepts_only_ok_high_confidence_without_sensitive_words():
    ok = {"text": "Vive a Lione e lavora come grafica.", "category": "ok", "confidence": "high"}
    assert ms.gate(ok) is True
    assert ms.gate({**ok, "confidence": "medium"}) is False
    assert ms.gate({**ok, "category": "health"}) is False
    sensitive = {"text": "È stata in ospedale la settimana scorsa.", "category": "ok", "confidence": "high"}
    assert ms.gate(sensitive) is False


def test_parse_facts_tolerant_of_fences_and_garbage():
    assert ms._parse_facts('```json\n{"facts": [{"text": "x", "category": "ok", "confidence": "high"}]}\n```'
                           ) == [{"text": "x", "category": "ok", "confidence": "high"}]
    assert ms._parse_facts("not json at all") == []
    assert ms._parse_facts("") == []


# ── eligibility against a fake Monica phone index ───────────────────────────

INDEX = {"entries": [{"key": "551234567", "contact_id": "42", "name": "Fake Contact",
                      "phone": "+1 555 123 4567", "excluded": False}]}  # privacy-guard: allow (invented)


def test_eligible_contact_matches_by_phone(monkeypatch):
    async def fake_index(uid):
        return INDEX
    monkeypatch.setattr(ms, "phone_index", fake_index)
    got = asyncio.run(ms.eligible_contact("!r:matrix", dm_state(), SELF, ["erin"]))
    assert got == ("erin", "42")


def test_eligible_contact_none_for_group(monkeypatch):
    async def fake_index(uid):
        return INDEX
    monkeypatch.setattr(ms, "phone_index", fake_index)
    got = asyncio.run(ms.eligible_contact("!r:matrix", dm_state(extra_humans=1), SELF, ["erin"]))
    assert got is None


def test_eligible_contact_none_for_newsletter(monkeypatch):
    async def fake_index(uid):
        return INDEX
    monkeypatch.setattr(ms, "phone_index", fake_index)
    state = [bridge_event(channel_id="999@newsletter"), member(BOT), member(OWNER_MXID), member(SELF)]
    assert asyncio.run(ms.eligible_contact("!r:matrix", state, SELF, ["erin"])) is None


def test_eligible_contact_none_when_excluded_tag(monkeypatch):
    async def fake_index(uid):
        return {"entries": [{**INDEX["entries"][0], "excluded": True}]}
    monkeypatch.setattr(ms, "phone_index", fake_index)
    assert asyncio.run(ms.eligible_contact("!r:matrix", dm_state(), SELF, ["erin"])) is None


def test_eligible_contact_falls_back_when_no_monica_match(monkeypatch):
    """A phone that matches zero Monica contacts stays eligible (contact_id
    None) rather than making the whole room invisible."""
    async def fake_index(uid):
        return {"entries": []}
    monkeypatch.setattr(ms, "phone_index", fake_index)
    assert asyncio.run(ms.eligible_contact("!r:matrix", dm_state(), SELF, ["erin"])) == ("erin", None)


def test_eligible_contact_falls_back_when_ambiguous_match(monkeypatch):
    """Two Monica contacts sharing the same last-9-digit key: still no
    guess, but the room stays eligible via the fallback, not dropped."""
    async def fake_index(uid):
        return {"entries": [INDEX["entries"][0], {**INDEX["entries"][0], "contact_id": "43"}]}
    monkeypatch.setattr(ms, "phone_index", fake_index)
    assert asyncio.run(ms.eligible_contact("!r:matrix", dm_state(), SELF, ["erin"])) == ("erin", None)


def test_eligible_contact_falls_back_when_no_phone_at_all():
    """A pure WhatsApp LID ghost: no phone anywhere in the bridge event
    (neither the displayname nor the channel id, which is itself an opaque
    `@lid`). Still eligible, just without a Monica contact_id."""
    be = bridge_event(channel_id="100000000000001@lid", displayname="")  # privacy-guard: allow (invented)
    state = [be, member(BOT), member(OWNER_MXID), member(GHOST), member(SELF)]
    assert asyncio.run(ms.eligible_contact("!r:matrix", state, SELF, ["erin"])) == ("erin", None)


# ── full job(), against the shared fake backend ─────────────────────────────

ROOM = "!r1:matrix"
CONTACT_DETAIL = {"contact": {"id": 42, "complete_name": "Fake Contact", "is_me": False}, "notes": []}


@pytest.fixture(autouse=True)
def _matrix_env(monkeypatch, tmp_path):
    monkeypatch.setenv("MATRIX_HOMESERVER", "http://matrix")
    monkeypatch.setenv("MATRIX_TOKEN", "test-matrix-token")
    monkeypatch.setenv("MATRIX_MONICA_STATE_DB", str(tmp_path / "matrix_monica.db"))
    monkeypatch.delenv("MATRIX_MONICA_OWNER_MXID", raising=False)
    yield


def _route_common(fake):
    fake.routes["GET matrix/_matrix/client/v3/joined_rooms"] = \
        lambda r: httpx.Response(200, json={"joined_rooms": [ROOM]})
    fake.routes["GET matrix/_matrix/client/v3/account/whoami"] = \
        lambda r: httpx.Response(200, json={"user_id": SELF})
    fake.routes[f"GET matrix/_matrix/client/v3/rooms/{ROOM}/state"] = \
        lambda r: httpx.Response(200, json=dm_state())
    fake.routes["GET mem0/v1/crm/phone-index"] = lambda r: httpx.Response(200, json=INDEX)
    fake.routes["GET mem0/v1/crm/contacts/42"] = lambda r: httpx.Response(200, json=CONTACT_DETAIL)


def test_dry_run_default_never_advances_the_cursor_or_writes(fake):
    _route_common(fake)
    calls = {"messages": 0}

    def messages(r):
        calls["messages"] += 1
        assert "from" not in r.url.params        # baseline call: no `from`
        return httpx.Response(200, json={"start": "tok0", "chunk": [], "end": "tok0"})

    fake.routes[f"GET matrix/_matrix/client/v3/rooms/{ROOM}/messages"] = messages

    out = asyncio.run(ms.job({"users": ["erin"]}))
    assert out["status"] == "ok" and out["dry_run"] is True
    assert out["results"][0]["status"] == "baseline"
    # a second call still sees a baseline room: dry run never persisted the cursor
    out2 = asyncio.run(ms.job({"users": ["erin"]}))
    assert out2["results"][0]["status"] == "baseline"
    assert "POST mem0/v1/crm/notes" not in [f"{c.method} {c.url.host}{c.url.path}" for c in fake.calls]


def test_live_run_baselines_then_extracts_and_writes_a_high_confidence_fact(fake, monkeypatch):
    monkeypatch.setenv("MATRIX_MONICA_MODE", "live")
    _route_common(fake)
    state = {"phase": "baseline"}

    def messages(r):
        if state["phase"] == "baseline":
            assert "from" not in r.url.params
            state["phase"] = "incremental"
            return httpx.Response(200, json={"start": "tok0", "chunk": [], "end": "tok0"})
        assert r.url.params["from"] == "tok0" and r.url.params["dir"] == "f"
        return httpx.Response(200, json={"chunk": [
            {"type": "m.room.message", "event_id": "$e1", "sender": GHOST,
             "content": {"msgtype": "m.text", "body": "Vivo a Lione ora."}}],
            "end": "tok1"})

    fake.routes[f"GET matrix/_matrix/client/v3/rooms/{ROOM}/messages"] = messages
    fake.llm_reply(json.dumps({"facts": [
        {"text": "Vive a Lione.", "category": "ok", "confidence": "high"}]}))
    notes_created = []
    fake.routes["POST mem0/v1/crm/notes"] = lambda r: (notes_created.append(json.loads(r.content)),
                                                       httpx.Response(200, json={"id": 1}))[1]

    out1 = asyncio.run(ms.job({"users": ["erin"], "dry_run": False}))
    assert out1["results"][0]["status"] == "baseline"

    out2 = asyncio.run(ms.job({"users": ["erin"], "dry_run": False}))
    r = out2["results"][0]
    assert r["status"] == "ok" and r["facts_written"] == 1 and r["facts_queued"] == 0
    assert len(notes_created) == 1
    body = notes_created[0]["body"]
    assert body.startswith(ms.MARKER) and "Vive a Lione." in body and ROOM in body
    assert "Vivo a Lione ora." not in body     # the raw message never reaches Monica


def test_live_run_queues_a_sensitive_fact_instead_of_writing_it(fake, monkeypatch):
    monkeypatch.setenv("MATRIX_MONICA_MODE", "live")
    _route_common(fake)
    state = {"phase": "baseline"}

    def messages(r):
        if state["phase"] == "baseline":
            state["phase"] = "incremental"
            return httpx.Response(200, json={"start": "tok0", "chunk": [], "end": "tok0"})
        return httpx.Response(200, json={"chunk": [
            {"type": "m.room.message", "event_id": "$e1", "sender": GHOST,
             "content": {"msgtype": "m.text", "body": "..."}}], "end": "tok1"})

    fake.routes[f"GET matrix/_matrix/client/v3/rooms/{ROOM}/messages"] = messages
    fake.llm_reply(json.dumps({"facts": [
        {"text": "È stata ricoverata in ospedale.", "category": "health", "confidence": "medium"}]}))

    asyncio.run(ms.job({"users": ["erin"], "dry_run": False}))
    out = asyncio.run(ms.job({"users": ["erin"], "dry_run": False}))
    r = out["results"][0]
    assert r["facts_written"] == 0 and r["facts_queued"] == 1
    assert out["pending_total"] == 1
    assert "POST mem0/v1/crm/notes" not in [f"{c.method} {c.url.host}{c.url.path}" for c in fake.calls]


def test_job_without_matrix_token_errors_cleanly(monkeypatch, fake):
    monkeypatch.delenv("MATRIX_TOKEN", raising=False)
    out = asyncio.run(ms.job({}))
    assert out["status"] == "error" and "MATRIX_TOKEN" in out["detail"]


def test_request_body_dry_run_true_overrides_a_live_mode(fake, monkeypatch):
    """Same safety shape as `mail_autoreply.mode()`: MODE=live only ALLOWS a
    live run, a request can still force dry_run — never the other way round
    (MODE=dry_run cannot be overridden by a request body, by design)."""
    monkeypatch.setenv("MATRIX_MONICA_MODE", "live")
    _route_common(fake)
    fake.routes[f"GET matrix/_matrix/client/v3/rooms/{ROOM}/messages"] = \
        lambda r: httpx.Response(200, json={"start": "tok0", "chunk": [], "end": "tok0"})
    out = asyncio.run(ms.job({"users": ["erin"], "dry_run": True}))
    assert out["dry_run"] is True


def test_job_treats_a_lid_only_room_as_not_eligible(fake, monkeypatch):
    """The matrix-monica job writes Monica notes: a room `eligible_contact`
    now accepts without a contact_id (pure LID ghost, no phone) has nowhere
    to write to, so `_process_room` must still treat it as not_eligible —
    it must not baseline/process the room nor crash on `int(None)`."""
    monkeypatch.setenv("MATRIX_MONICA_MODE", "live")
    lid_state = [bridge_event(channel_id="100000000000001@lid", displayname=""),  # privacy-guard: allow (invented)
                 member(BOT), member(OWNER_MXID), member(GHOST), member(SELF)]
    fake.routes["GET matrix/_matrix/client/v3/joined_rooms"] = \
        lambda r: httpx.Response(200, json={"joined_rooms": [ROOM]})
    fake.routes["GET matrix/_matrix/client/v3/account/whoami"] = \
        lambda r: httpx.Response(200, json={"user_id": SELF})
    fake.routes[f"GET matrix/_matrix/client/v3/rooms/{ROOM}/state"] = \
        lambda r: httpx.Response(200, json=lid_state)
    out = asyncio.run(ms.job({"users": ["erin"], "dry_run": False}))
    assert out["results"][0]["status"] == "not_eligible"
    assert "POST mem0/v1/crm/notes" not in [f"{c.method} {c.url.host}{c.url.path}" for c in fake.calls]
