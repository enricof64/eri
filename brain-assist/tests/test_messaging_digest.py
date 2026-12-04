# SPDX-License-Identifier: AGPL-3.0-only
"""`messaging_digest.py`: the content-aware per-room digest behind roadmap item 7's
pending-replies card. Pure/store-level units here; the end-to-end wiring through
`pending_replies()` (digest success/failure/cache/filter) is covered in test_messaging.py.
Fictional contacts/numbers only, same convention as the rest of this test suite."""
import asyncio
import datetime
import time

import pytest

from assist import messaging_digest as digest


@pytest.fixture(autouse=True)
def _digest_db(monkeypatch, tmp_path):
    monkeypatch.setenv("MESSAGING_DIGEST_DB", str(tmp_path / "messaging_digest.db"))
    yield


# ── schema / parse ───────────────────────────────────────────────────────────

def test_schema_requires_every_field_strict():
    s = digest.schema()
    assert s["json_schema"]["strict"] is True
    props = s["json_schema"]["schema"]["properties"]
    assert set(s["json_schema"]["schema"]["required"]) == set(props)
    assert "summary" in props and "awaiting_reply" in props and "expires_on" in props


def test_parse_tolerant_of_fences():
    raw = '```json\n{"summary": "x", "awaiting_reply": true, "asking": "", "invitation": "", ' \
         '"request": "", "owner_committed": false, "expires_on": null}\n```'
    out = digest.parse(raw)
    assert out["summary"] == "x" and out["awaiting_reply"] is True and out["expires_on"] is None


def test_parse_none_for_garbage():
    assert digest.parse("not json at all") is None
    assert digest.parse("") is None


def test_parse_none_when_nothing_usable_came_back():
    """Every text field empty AND not awaiting a reply: more likely an empty/unhelpful model
    answer than a genuine verdict — the caller must fall back, not cache this as "truth"."""
    empty = ('{"summary": "", "awaiting_reply": false, "asking": "", "invitation": "", '
            '"request": "", "owner_committed": false, "expires_on": null}')
    assert digest.parse(empty) is None


def test_parse_keeps_a_genuine_not_awaiting_verdict_with_some_text():
    verdict = ('{"summary": "Ha solo risposto grazie.", "awaiting_reply": false, "asking": "", '
              '"invitation": "", "request": "", "owner_committed": false, "expires_on": null}')
    out = digest.parse(verdict)
    assert out is not None and out["awaiting_reply"] is False


def test_parse_rejects_a_malformed_date_but_keeps_the_rest():
    raw = ('{"summary": "x", "awaiting_reply": true, "asking": "", "invitation": "", '
          '"request": "", "owner_committed": false, "expires_on": "not-a-date"}')
    out = digest.parse(raw)
    assert out["summary"] == "x" and out["expires_on"] is None


def test_parse_clips_overlong_fields():
    long_text = "a" * 1000
    raw = ('{"summary": "%s", "awaiting_reply": true, "asking": "", "invitation": "", '
          '"request": "", "owner_committed": false, "expires_on": null}') % long_text
    out = digest.parse(raw)
    assert len(out["summary"]) <= digest.FIELD_CHARS


# ── is_expired: evaluated at READ time, never baked into the cached row ─────

def test_is_expired_false_when_no_expiry_date():
    assert digest.is_expired({"expires_on": None}) is False
    assert digest.is_expired({}) is False


def test_is_expired_true_once_past_the_date():
    import datetime
    today = datetime.date(2026, 11, 11)
    assert digest.is_expired({"expires_on": "2026-11-10"}, today=today) is True
    assert digest.is_expired({"expires_on": "2026-11-11"}, today=today) is False
    assert digest.is_expired({"expires_on": "2026-11-12"}, today=today) is False


def test_is_expired_false_for_a_malformed_date():
    assert digest.is_expired({"expires_on": "not-a-date"}) is False


# ── store: get/set/retention ─────────────────────────────────────────────────

def _row(room_id="!r:matrix", user_id="erin", last_event_id="$e1", **extra):
    base = {"room_id": room_id, "user_id": user_id, "last_event_id": last_event_id,
           "contact_name": "Marco Neri", "summary": "x", "awaiting_reply": True,
           "asking": "", "invitation": "", "request": "", "owner_committed": False,
           "expires_on": None}
    base.update(extra)
    return base


def test_set_then_get_roundtrips():
    digest.set(_row(summary="Ti chiede di confermare."))
    got = digest.get("!r:matrix", "erin")
    assert got["summary"] == "Ti chiede di confermare."
    assert got["awaiting_reply"] is True and isinstance(got["awaiting_reply"], bool)


def test_get_none_when_absent():
    assert digest.get("!nope:matrix", "erin") is None


def test_set_overwrites_the_same_room_and_user_not_piles_up():
    digest.set(_row(last_event_id="$e1", summary="prima"))
    digest.set(_row(last_event_id="$e2", summary="seconda"))
    got = digest.get("!r:matrix", "erin")
    assert got["summary"] == "seconda" and got["last_event_id"] == "$e2"


def test_set_keeps_rows_separate_per_room_and_per_user():
    digest.set(_row(room_id="!a:matrix", user_id="erin", summary="a-erin"))
    digest.set(_row(room_id="!a:matrix", user_id="cleo", summary="a-cleo"))
    digest.set(_row(room_id="!b:matrix", user_id="erin", summary="b-erin"))
    assert digest.get("!a:matrix", "erin")["summary"] == "a-erin"
    assert digest.get("!a:matrix", "cleo")["summary"] == "a-cleo"
    assert digest.get("!b:matrix", "erin")["summary"] == "b-erin"


def test_set_drops_rows_older_than_retention_for_that_same_user_only():
    # A SEPARATE `pytest.MonkeyPatch()` instance (not the `monkeypatch` fixture itself): calling
    # `.undo()` on the fixture's own object would also undo the autouse `_digest_db` fixture's
    # env var patch applied earlier in the same test, silently pointing every later `digest.*`
    # call at the real default db path instead of this test's own tmp_path one.
    old_time = time.time() - (digest.RETENTION_DAYS + 1) * 86400
    mp = pytest.MonkeyPatch()
    mp.setattr(digest.time, "time", lambda: old_time)
    digest.set(_row(room_id="!old:matrix", user_id="erin", summary="vecchio"))
    mp.undo()
    # a fresh write for a DIFFERENT room, same user: triggers the cleanup pass
    digest.set(_row(room_id="!new:matrix", user_id="erin", summary="nuovo"))
    assert digest.get("!old:matrix", "erin") is None
    assert digest.get("!new:matrix", "erin")["summary"] == "nuovo"


def test_set_retention_cleanup_never_touches_another_users_rows():
    old_time = time.time() - (digest.RETENTION_DAYS + 1) * 86400
    mp = pytest.MonkeyPatch()
    mp.setattr(digest.time, "time", lambda: old_time)
    digest.set(_row(room_id="!old:matrix", user_id="cleo", summary="vecchio di cleo"))
    mp.undo()
    digest.set(_row(room_id="!new:matrix", user_id="erin", summary="nuovo di erin"))
    assert digest.get("!old:matrix", "cleo")["summary"] == "vecchio di cleo"


# ── digest_for: cache hit/miss shape (no I/O beyond the store + a stubbed LLM) ───

def test_digest_for_returns_none_and_does_not_cache_on_extraction_failure(monkeypatch):
    async def boom(*a, **k):
        return None
    monkeypatch.setattr(digest, "_extract", boom)
    import asyncio
    out = asyncio.run(digest.digest_for("!r:matrix", "erin", "$e1", "Marco Neri", "Marco: ciao", "model"))
    assert out is None
    assert digest.get("!r:matrix", "erin") is None


def test_digest_for_caches_on_success_and_skips_extraction_on_the_same_event(monkeypatch):
    import asyncio
    calls = {"n": 0}

    async def fake_extract(contact_name, transcript, model, last_message_ts_ms, today=None, lang=None):
        calls["n"] += 1
        return {"summary": "x", "awaiting_reply": True, "asking": "", "invitation": "",
               "request": "", "owner_committed": False, "expires_on": None}
    monkeypatch.setattr(digest, "_extract", fake_extract)
    out1 = asyncio.run(digest.digest_for("!r:matrix", "erin", "$e1", "Marco Neri", "Marco: ciao", "model"))
    out2 = asyncio.run(digest.digest_for("!r:matrix", "erin", "$e1", "Marco Neri", "Marco: ciao", "model"))
    assert out1["summary"] == out2["summary"] == "x"
    assert calls["n"] == 1   # the second call hit the cache, never re-extracted


# ── _extract: the LAST MESSAGE's own date anchors relative-date resolution, not today's ─────────
# The bug this closes: a stale invitation ("cena venerdì") read by the model against TODAY's date
# instead of the date the message was actually SENT would resolve to a Friday in the FUTURE for an
# overdue conversation, so `expires_on` would never land in the past and the moot item would never
# be recognised as expired (see `_extract`'s own doc).

def test_weekday_it_matches_known_dates():
    # 2026-11-11 is a Wednesday (today's date per this session) — also check Sat/Sun.
    assert digest._weekday_it(datetime.date(2026, 11, 11)) == "mercoledì"
    assert digest._weekday_it(datetime.date(2026, 11, 14)) == "sabato"
    assert digest._weekday_it(datetime.date(2026, 11, 15)) == "domenica"


def test_extract_anchors_the_prompt_on_the_last_messages_own_date_not_today(monkeypatch):
    """The system prompt sent to the LLM must carry the LAST MESSAGE's own date (derived from
    `last_message_ts_ms`), not just today's — the whole point of the fix. Both timestamps are
    FIXED (not relative to "now"), so this cannot flip flaky years from now, and both are read
    in the owner's own timezone (`messaging_digest._date_of`'s own doc) — UTC by default here
    (no `TIMEZONE` override in this test environment), matching `_today`'s own reading."""
    captured = {}

    async def fake_chat(messages, tools, model, max_tokens, response_format=None, **kw):
        captured["system"] = messages[0]["content"]
        return {"message": {"content": '{"summary": "x", "awaiting_reply": true, "asking": "", '
                            '"invitation": "", "request": "", "owner_committed": false, "expires_on": null}'}}
    monkeypatch.setattr(digest.llm, "chat", fake_chat)
    import zoneinfo
    last_message_dt = datetime.datetime(2026, 11, 1, 12, 0, 0, tzinfo=zoneinfo.ZoneInfo("UTC"))
    last_message_ms = last_message_dt.timestamp() * 1000
    today = datetime.date(2026, 11, 11)
    asyncio.run(digest._extract("Marco Neri", "Marco: cena venerdì?", "model",  # privacy-guard: allow (invented)
                                last_message_ms, today=today))
    assert last_message_dt.date().isoformat() in captured["system"]
    assert today.isoformat() in captured["system"]
    assert last_message_dt.date() != today   # the two anchors are genuinely different in this scenario


def test_extract_falls_back_to_today_when_no_last_message_timestamp_is_given(monkeypatch):
    captured = {}

    async def fake_chat(messages, tools, model, max_tokens, response_format=None, **kw):
        captured["system"] = messages[0]["content"]
        return {"message": {"content": '{"summary": "x", "awaiting_reply": true, "asking": "", '
                            '"invitation": "", "request": "", "owner_committed": false, "expires_on": null}'}}
    monkeypatch.setattr(digest.llm, "chat", fake_chat)
    today = datetime.date(2026, 11, 11)
    asyncio.run(digest._extract("Marco Neri", "Marco: ciao", "model", None, today=today))  # privacy-guard: allow (invented)
    assert today.isoformat() in captured["system"]   # no crash with no timestamp: last_date falls back to today
