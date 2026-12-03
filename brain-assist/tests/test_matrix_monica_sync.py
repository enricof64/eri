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

pytestmark = pytest.mark.lang("it")      # these tests pin the Italian wording of the server default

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


def _f(text, **kw):
    return {"text": text, "category": "ok", "about": "self", "topic": "other", "confidence": "high", **kw}


def test_decide_writes_a_neutral_fact_untagged():
    d = ms.decide(_f("vive a Lione e lavora come grafica"), "42")
    assert d.action == "write" and d.tags == [] and len(d.fid) == 12


def test_decide_tags_instead_of_blocking_sensitive_facts():
    """The 2026-12-02 policy change: what the contact told the owner is KEPT, tagged."""
    for text, cat, sub in [("e' stata in ospedale la settimana scorsa", "health", "salute"),
                           ("ha una causa legale con il padrone di casa", "legal", "legale"),
                           ("ha un figlio di nome Test nato il 2020-01-02", "family", "famiglia"),
                           ("la sua compagna e' incinta", "family", "famiglia")]:
        d = ms.decide(_f(text, category=cat, about="partner" if "compagna" in text else "self"), "42")
        assert d.action == "write", text
        assert d.tags[0] == "sensibile" and sub in d.tags, (text, d.tags)


def test_decide_keyword_net_can_only_add_a_tag():
    d = ms.decide(_f("e' stata in ospedale", category="ok"), "42")
    assert d.action == "write" and d.tags == ["sensibile", "salute"]


def test_decide_blocks_secrets_even_when_the_model_says_ok():
    for text in ["la sua password e' abc123", "il suo IBAN e' GB82 WEST 1234 5698 7654 32",
                 "carta 4111 1111 1111 1111", "codice fiscale RSSMRA80A01H501U",
                 "il codice di verifica e' 482913", "passaporto numero AB1234567"]:
        d = ms.decide(_f(text), "42")
        assert (d.action, d.reason) == ("block", "secret"), text
    assert ms.decide(_f("x", category="secret"), "42").action == "block"


def test_decide_blocks_other_people_but_attributes_close_relatives():
    assert ms.decide(_f("il suo collega ha una causa", about="other"), "42").reason == "third_party"
    assert ms.decide(_f("e' stato lui a parlarne", category="owner"), "42").reason == "owner_fact"
    d = ms.decide(_f("suo figlio ha la febbre", category="health", about="child"), "42")
    assert d.action == "write" and "salute" in d.tags


def test_decide_queues_ambiguous_attribution_low_confidence_and_contradictions():
    assert ms.decide(_f("c'e' una gravidanza in famiglia", category="family", about="unclear"), "42").reason == "attribution"
    assert ms.decide(_f("e' incinta", category="family", about="child"), "42").reason == "attribution"   # whose?
    assert ms.decide(_f("lavora a Parigi", confidence="medium"), "42").reason == "low_confidence"
    detail = {"contact": {"information": {"career": {"job": "falegname"}}}}
    d = ms.decide(_f("ora fa il cuoco", topic="job"), "42", detail)
    assert (d.action, d.reason) == ("queue", "contradiction")
    assert ms.decide(_f("fa il falegname", topic="job"), "42", detail).action == "write"


def test_fact_id_is_stable_and_ignores_date_and_tags():
    a = ms.decide(_f("ha una figlia", category="family"), "42").fid
    assert a == ms.decide(_f("Ha una figlia.", category="family"), "42").fid != ms.decide(_f("ha una figlia"), "43").fid


def test_attributed_wording_and_source_label():
    assert ms.attributed("ha una figlia.", "2026-11-04") == "Mi ha detto il 2026-11-04 che ha una figlia."
    assert ms.source_label(bridge_event()) == "whatsapp-1:1"


def test_attributed_wording_is_localized_with_a_safe_fallback():
    assert ms.attributed("has a daughter.", "2026-11-04", "en") == "Told me on 2026-11-04 that has a daughter."
    assert ms.attributed("a une fille", "2026-11-04", "fr") == "M'a dit le 2026-11-04 que a une fille."
    assert ms.attributed("x", "2026-11-04", "xx") == "Told me on 2026-11-04 that x."     # unknown -> English
    assert set(ms.ATTRIBUTION) == {"it", "en", "fr"}
    assert all("{date}" in v and "{text}" in v for v in ms.ATTRIBUTION.values())


def test_fact_id_and_header_do_not_depend_on_the_display_language():
    from brain_core import crm_facts as cf
    fid = ms.decide(_f("ha una figlia", category="family"), "42").fid
    heads = []
    for lg in ("it", "en", "fr"):
        body = cf.format_note(fid, ms.attributed("ha una figlia", "2026-11-04", lg), ["sensibile", "famiglia"],
                              "whatsapp-1:1", "2026-11-04")
        p = cf.parse_note(body)
        assert (p["fid"], p["tags"], p["source"], p["date"]) == (fid, ["sensibile", "famiglia"], "whatsapp-1:1", "2026-11-04")
        heads.append(body.split("\n")[0])
    assert len(set(heads)) == 1                      # the machine header is byte-identical in every language


def test_live_note_follows_the_persons_content_language(fake, monkeypatch, tmp_path):
    from brain_core import crm_facts as cf
    from assist import chat_prefs
    monkeypatch.setenv("CHAT_PREFS_STORE", str(tmp_path / "chat_prefs.json"))
    asyncio.run(chat_prefs.put("erin", content_language="fr"))
    monkeypatch.setenv("MATRIX_MONICA_MODE", "live")
    _route_common(fake)
    _msgs(fake, None)
    fake.llm_reply(_facts(("a un fils prénommé Test", "family", "self", "high")))
    created = _notes_sink(fake)
    asyncio.run(ms.job({"users": ["erin"], "dry_run": False, "notify": False}))
    asyncio.run(ms.job({"users": ["erin"], "dry_run": False, "notify": False}))
    p = cf.parse_note(created[0]["body"])
    assert p["text"] == "M'a dit le 2026-11-04 que a un fils prénommé Test." and p["tags"] == ["sensibile", "famiglia"]
    # the extraction prompt itself asked for French, and stayed English as a prompt
    sysmsgs = [m["content"] for rq in fake.llm_requests for m in rq["messages"] if m["role"] == "system"]
    ext = [x for x in sysmsgs if "You are the extraction step" in x]
    assert ext and all("FRENCH" in x for x in ext)


def test_legacy_plan_counts_without_writing():
    d = {"notes": [{"body": "[wa-analisi 2026-09]\n- a\n- b"}, {"body": "ordinaria"}]}
    assert ms.legacy_plan(d) == {"legacy_notes": 1, "bullet_lines": 2}


def test_parse_facts_tolerant_of_fences_and_garbage():
    assert ms._parse_facts('```json\n{"facts": [{"text": "x", "category": "ok", "confidence": "high"}]}\n```'
                           ) == [{"text": "x", "category": "ok", "about": "unclear", "topic": "other",
                                  "confidence": "high"}]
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
    monkeypatch.setenv("MATRIX_MONICA_OWNER_MXID", OWNER_MXID)
    from assist.history import service as history
    history.store().execute("DELETE FROM crm_fact_state")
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


def _msgs(fake, phases, sender=GHOST, body="..."):
    """Baseline call first, then ONE incremental page with `sender`'s message."""
    st = {"n": 0}

    def messages(r):
        st["n"] += 1
        if "from" not in r.url.params:
            return httpx.Response(200, json={"start": "tok0", "chunk": [], "end": "tok0"})
        return httpx.Response(200, json={"chunk": [
            {"type": "m.room.message", "event_id": "$e1", "sender": sender, "origin_server_ts": 1793793600000,
             "content": {"msgtype": "m.text", "body": body}}], "end": "tok1"})

    fake.routes[f"GET matrix/_matrix/client/v3/rooms/{ROOM}/messages"] = messages


def _notes_sink(fake):
    created = []
    fake.routes["POST mem0/v1/crm/notes"] = lambda r: (created.append(json.loads(r.content)),
                                                       httpx.Response(200, json={"id": 100 + len(created)}))[1]
    return created


def _facts(*items):
    return json.dumps({"facts": [{"text": t, "category": c, "about": a, "topic": "other", "confidence": conf}
                                 for t, c, a, conf in items]})


def _paths(fake):
    return [f"{c.method} {c.url.host}{c.url.path}" for c in fake.calls]


def test_dry_run_keeps_its_own_cursor_reviews_and_never_writes(fake):
    """A week of daily dry runs must show real counts: baseline once, then extract."""
    _route_common(fake)
    _msgs(fake, None)
    fake.llm_reply(_facts(("ha un figlio di nome Test", "family", "self", "high"),
                          ("lavora come grafica", "ok", "self", "high"),
                          ("la password del wifi e' abc123", "ok", "self", "high"),
                          ("e' incinta", "family", "unclear", "high")))
    created = _notes_sink(fake)
    out = asyncio.run(ms.job({"users": ["erin"], "notify": False}))
    assert out["dry_run"] is True and out["results"][0]["status"] == "baseline"
    out2 = asyncio.run(ms.job({"users": ["erin"], "notify": False}))
    assert (out2["facts_new"], out2["facts_tagged"], out2["facts_queued"], out2["facts_blocked"]) == (1, 1, 1, 1)
    assert created == [] and "POST mem0/v1/crm/notes" not in _paths(fake)
    rows = ms.review_rows()
    assert {r["status"] for r in rows} == {"dry", "open"} and len(rows) == 3
    assert all("password" not in r["text"] for r in rows)            # a blocked fact is stored nowhere
    assert any(r["text"] == "Mi ha detto il 2026-11-04 che lavora come grafica." for r in rows)
    import os
    assert oct(os.stat(out2["review_file"]).st_mode & 0o777) == "0o600"
    assert ms.pending_count() == 1
    # the live cursor was never touched: going live starts from its own baseline
    with ms._conn() as c:
        assert [r[0] for r in c.execute("SELECT room_id FROM room_cursor")] == ["dry:" + ROOM]


def test_live_writes_one_note_per_fact_with_header_tags_and_state(fake, monkeypatch):
    from brain_core import crm_facts as cf
    from assist import crm_fact_state as cs
    monkeypatch.setenv("MATRIX_MONICA_MODE", "live")
    _route_common(fake)
    _msgs(fake, None)
    fake.llm_reply(_facts(("ha un figlio di nome Test", "family", "self", "high"),
                          ("lavora come grafica", "ok", "self", "high")))
    created = _notes_sink(fake)
    asyncio.run(ms.job({"users": ["erin"], "dry_run": False, "notify": False}))
    out = asyncio.run(ms.job({"users": ["erin"], "dry_run": False, "notify": False}))
    assert out["facts_new"] == 1 and out["facts_tagged"] == 1 and len(created) == 2
    parsed = [cf.parse_note(n["body"]) for n in created]
    sens = next(p for p in parsed if "sensibile" in p["tags"])
    assert sens["tags"] == ["sensibile", "famiglia"] and sens["source"] == "whatsapp-1:1" and sens["date"] == "2026-11-04"
    assert sens["text"].startswith("Mi ha detto il 2026-11-04 che ha un figlio")
    assert ROOM not in created[0]["body"] and "$e1" not in created[0]["body"]   # pointers stay local
    assert cs.get("erin", "42", sens["fid"])["state"] == "active"


def _live_with_existing(fake, monkeypatch, notes, reply):
    monkeypatch.setenv("MATRIX_MONICA_MODE", "live")
    _route_common(fake)
    fake.routes["GET mem0/v1/crm/contacts/42"] = lambda r: httpx.Response(
        200, json={**CONTACT_DETAIL, "notes": notes, "notes_error": False})
    _msgs(fake, None)
    if reply:
        fake.llm_reply(reply)
    return _notes_sink(fake)


def test_tombstone_is_never_rewritten_even_after_a_note_disappears_in_monica(fake, monkeypatch):
    from brain_core import crm_facts as cf
    from assist import crm_fact_state as cs
    text = "ha un figlio di nome Test"
    fid = cf.fact_id("42", text)
    cs.record("erin", "42", fid, 77, "active", "h")              # we wrote it earlier ...
    created = _live_with_existing(fake, monkeypatch, [], _facts((text, "family", "self", "high")))
    asyncio.run(ms.job({"users": ["erin"], "dry_run": False, "notify": False}))   # baseline
    out = asyncio.run(ms.job({"users": ["erin"], "dry_run": False, "notify": False}))
    assert cs.get("erin", "42", fid)["state"] == "tombstone"     # ... the owner deleted it in Monica
    assert created == [] and out["facts_new"] + out["facts_tagged"] == 0


def test_notes_read_failure_does_not_tombstone(fake, monkeypatch):
    from assist import crm_fact_state as cs
    cs.record("erin", "42", "aaaaaaaaaaaa", 77, "active", "h")
    monkeypatch.setenv("MATRIX_MONICA_MODE", "live")
    _route_common(fake)
    fake.routes["GET mem0/v1/crm/contacts/42"] = lambda r: httpx.Response(
        200, json={**CONTACT_DETAIL, "notes": [], "notes_error": True})
    _msgs(fake, None)
    fake.llm_reply(_facts())
    asyncio.run(ms.job({"users": ["erin"], "dry_run": False, "notify": False}))
    asyncio.run(ms.job({"users": ["erin"], "dry_run": False, "notify": False}))
    assert cs.get("erin", "42", "aaaaaaaaaaaa")["state"] == "active"


def test_sync_reads_sensitive_notes_explicitly_so_it_never_mistakes_them_for_deleted(fake, monkeypatch):
    monkeypatch.setenv("MATRIX_MONICA_MODE", "live")
    _route_common(fake)
    seen = []
    fake.routes["GET mem0/v1/crm/contacts/42"] = lambda r: (seen.append(dict(r.url.params)),
                                                             httpx.Response(200, json=CONTACT_DETAIL))[1]
    _msgs(fake, None)
    fake.llm_reply(_facts())
    asyncio.run(ms.job({"users": ["erin"], "dry_run": False, "notify": False}))
    asyncio.run(ms.job({"users": ["erin"], "dry_run": False, "notify": False}))
    assert seen and all(p.get("include_sensitive") == "true" for p in seen)


def test_owner_edit_becomes_manual_and_is_never_overwritten(fake, monkeypatch):
    from brain_core import crm_facts as cf
    from assist import crm_fact_state as cs
    text = "lavora come grafica"
    fid = cf.fact_id("42", text)
    cs.record("erin", "42", fid, 77, "active", "stale-hash")
    note = {"id": 77, "body": cf.format_note(fid, "Mi ha detto che qualcos'altro", [], "w", "2026-11-04")}
    created = _live_with_existing(fake, monkeypatch, [note], _facts((text, "ok", "self", "high")))
    asyncio.run(ms.job({"users": ["erin"], "dry_run": False, "notify": False}))
    asyncio.run(ms.job({"users": ["erin"], "dry_run": False, "notify": False}))
    assert cs.get("erin", "42", fid)["state"] == "manual" and created == []


def test_the_owners_own_messages_are_never_extracted_as_the_contacts_facts(fake):
    """Every line used to be labelled B (the contact): an owner's remark about himself
    would land on the contact's card."""
    _route_common(fake)
    _msgs(fake, None, sender=OWNER_MXID, body="io ho una causa legale")
    fake.llm_reply(_facts(("ha una causa legale", "legal", "self", "high")))
    asyncio.run(ms.job({"users": ["erin"], "notify": False}))
    out = asyncio.run(ms.job({"users": ["erin"], "notify": False}))
    assert out["results"][0]["status"] == "no_new_messages"
    assert out["facts_new"] + out["facts_tagged"] + out["facts_queued"] == 0
    assert fake.llm_requests == []                      # not even sent to the model


def test_the_prompt_labels_the_owner_a_and_the_contact_b(fake):
    _route_common(fake)
    st = {"phase": 0}

    def messages(r):
        if "from" not in r.url.params:
            return httpx.Response(200, json={"start": "tok0", "chunk": [], "end": "tok0"})
        return httpx.Response(200, json={"chunk": [
            {"type": "m.room.message", "event_id": "$a", "sender": OWNER_MXID, "content": {"msgtype": "m.text", "body": "OWNERLINE"}},
            {"type": "m.room.message", "event_id": "$b", "sender": GHOST, "content": {"msgtype": "m.text", "body": "CONTACTLINE"}}],
            "end": "tok1"})
    fake.routes[f"GET matrix/_matrix/client/v3/rooms/{ROOM}/messages"] = messages
    fake.llm_reply(_facts())
    asyncio.run(ms.job({"users": ["erin"], "notify": False}))
    asyncio.run(ms.job({"users": ["erin"], "notify": False}))
    prompt = json.dumps(fake.llm_requests[-1])
    assert "A: OWNERLINE" in prompt and "B: CONTACTLINE" in prompt


def test_the_daily_report_carries_counts_only(fake, monkeypatch):
    sent = []

    async def fake_notify(uid, payload, **kw):
        sent.append((uid, payload, kw))
        return type("R", (), {"delivered": True})()
    from assist import notify as notify_mod
    monkeypatch.setattr(notify_mod, "notify", fake_notify)
    _route_common(fake)
    _msgs(fake, None)
    fake.llm_reply(_facts(("ha un figlio di nome Test", "family", "self", "high")))
    asyncio.run(ms.job({"users": ["erin"]}))
    out = asyncio.run(ms.job({"users": ["erin"]}))
    uid, payload, kw = sent[-1]
    assert out["report_sent"] is True and kw["source"] == "job:matrix-monica"
    assert payload["body"].startswith("Prova a vuoto: 0 fatti nuovi, 1 sensibili, 0 in coda, 0 bloccati")
    assert "Test" not in payload["body"] and "Fake Contact" not in payload["body"] and ROOM not in payload["body"]


def test_live_run_queues_ambiguous_fact_instead_of_writing_it(fake, monkeypatch):
    created = _live_with_existing(fake, monkeypatch, [], _facts(("e' incinta", "family", "unclear", "high")))
    asyncio.run(ms.job({"users": ["erin"], "dry_run": False, "notify": False}))
    out = asyncio.run(ms.job({"users": ["erin"], "dry_run": False, "notify": False}))
    assert out["facts_queued"] == 1 and out["pending_total"] == 1 and created == []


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
