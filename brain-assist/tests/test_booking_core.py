# SPDX-License-Identifier: MPL-2.0
"""ERI Booking, the core (SPEC 952.4): slots, the state machine, double booking, calendar fail-closed, retention."""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from assist import brain
from assist.booking import antibot, busy, jobs, manage, service, store
from assist.errors import ApiError
from booking_fixtures import FakeCalendar, next_monday, paris, setup_owner

UTC = timezone.utc


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setenv("BOOKING_STORE", str(tmp_path / "booking.sqlite"))
    monkeypatch.setenv("BOOKING_PUBLIC_BASE_URL", "https://book.example.org")
    monkeypatch.setenv("PUSH_STORE", str(tmp_path / "push.json"))
    monkeypatch.setenv("NOTIFY_PREFS_STORE", str(tmp_path / "prefs.json"))
    busy.reset()
    service.reset()
    antibot.reset()
    yield
    busy.reset()
    service.reset()


def run(c):
    return asyncio.run(c)


def row(owner="erin", slug="intro"):
    p = service.profile_of(owner)
    return service.type_by_slug(owner, slug)


def book(et, start, name="Visitor One", email="visitor@example.org", **kw):
    return service.book(et, start, name=name, email=email, **kw)


def test_slots_follow_the_hours_and_the_calendar(fake):
    cal = FakeCalendar(fake)
    mon = next_monday()
    cal.busy(paris(mon, 10), paris(mon, 11))
    cal.busy(paris(mon, 9), paris(mon, 12), calendar="Holidays")             # a subscribed feed never blocks
    cal.busy(paris(mon, 11), paris(mon, 12), transparent=True)               # «Free» never blocks
    cal.busy(paris(mon, 11, 30), paris(mon, 12), calendar="Family", owner="family")    # a shared agenda: not by default

    async def go():
        await setup_owner()
        return await service.slots(row(), mon, mon)
    got = run(go())
    assert paris(mon, 10) not in got and paris(mon, 10, 30) not in got and paris(mon, 9) in got and paris(mon, 11, 30) in got


def test_a_shared_agenda_blocks_only_when_the_type_opts_in(fake):
    cal = FakeCalendar(fake)
    mon = next_monday()
    cal.busy(paris(mon, 9), paris(mon, 10), calendar="Family", owner="family")

    async def go():
        await setup_owner()
        a = await service.slots(row(), mon, mon)
        await manage.update_type("erin", row()["id"], {"include_shared": True})
        busy.reset()
        return a, await service.slots(row(), mon, mon)
    a, b = run(go())
    assert paris(mon, 9) in a and paris(mon, 9) not in b


def test_an_opaque_all_day_event_blocks_the_whole_day(fake):
    cal = FakeCalendar(fake)
    mon = next_monday()
    cal.all_day(mon)

    async def go():
        await setup_owner()
        return await service.slots(row(), mon, mon), await service.slots(row(), mon + timedelta(days=1), mon + timedelta(days=1))
    day0, day1 = run(go())
    assert day0 == [] and day1 != []


@pytest.mark.parametrize("failure", ["calendar_errors", "http_500"])
def test_an_unreadable_calendar_offers_nothing_and_books_nothing(fake, failure):
    cal = FakeCalendar(fake)
    mon = next_monday()

    async def go():
        await setup_owner()
        if failure == "calendar_errors":
            cal.calendar_errors = True
        else:
            cal.read_status = 500
        busy.reset()
        with pytest.raises(ApiError) as e:
            await service.slots(row(), mon, mon)
        assert e.value.status_code == 503 and e.value.code == "booking.unavailable"
        with pytest.raises(ApiError) as e2:
            await book(row(), paris(mon, 9))
        assert e2.value.status_code == 503
    run(go())
    assert cal.writes == []


def test_auto_booking_writes_a_minimal_event_and_blocks_the_slot(fake, monkeypatch):
    cal = FakeCalendar(fake)
    mon = next_monday()

    async def go():
        await setup_owner()
        r = await book(row(), paris(mon, 9), name="Visitor One", email="visitor@example.org", note="private note about my knee",
                       answers={}, visitor_tz="Asia/Tokyo", lang="it")
        with pytest.raises(ApiError) as e:
            await book(row(), paris(mon, 9), email="other@example.org")
        assert e.value.status_code == 409 and e.value.code == "booking.slot_taken"
        return r
    r = run(go())
    assert r["status"] == "confirmed" and len(r["manage_token"]) == 32
    w = cal.writes[0]
    assert w["calendar"] == "Bookings" and w["calendar_owner"] == "erin" and w["uid"].startswith("bk-")
    assert w["summary"] == "Booking: Intro call - Visitor One" and w["location"] == "Video call"
    flat = str(w)
    assert "visitor@example.org" not in flat and "knee" not in flat and "private note" not in flat       # PII stays in SQLite only
    assert w["start"] == paris(mon, 9).strftime("%Y-%m-%dT%H:%M:%SZ")


def test_generic_title_mode_keeps_the_name_out_of_the_calendar(fake):
    cal = FakeCalendar(fake)
    mon = next_monday()

    async def go():
        await setup_owner(title_mode="generic")
        await book(row(), paris(mon, 9), name="Visitor One")
    run(go())
    assert cal.writes[0]["summary"] == "Booking: Intro call"


def test_manual_booking_waits_then_the_owner_approves_or_declines(fake):
    cal = FakeCalendar(fake)
    mon = next_monday()

    async def go():
        await setup_owner(mode="manual")
        a = await book(row(), paris(mon, 9))
        assert a["status"] == "pending" and cal.writes == []
        # the pending request already holds the slot
        with pytest.raises(ApiError):
            await book(row(), paris(mon, 9), email="other@example.org")
        b = await book(row(), paris(mon, 10), email="b@example.org")
        ap = await service.approve("erin", store.one("SELECT id FROM booking WHERE public_id=?", (a["public_id"],))["id"])
        dc = await service.decline("erin", store.one("SELECT id FROM booking WHERE public_id=?", (b["public_id"],))["id"], "no")
        return ap, dc
    ap, dc = run(go())
    assert ap["status"] == "confirmed" and dc["status"] == "declined" and len(cal.writes) == 1
    # a declined request frees its slot
    async def again():
        return await book(row(), paris(mon, 10), email="c@example.org")
    assert run(again())["status"] == "pending"


def test_approving_refuses_when_the_calendar_got_something_in_between(fake):
    cal = FakeCalendar(fake)
    mon = next_monday()

    async def go():
        await setup_owner(mode="manual")
        a = await book(row(), paris(mon, 9))
        cal.busy(paris(mon, 9), paris(mon, 9, 45))
        busy.reset()
        with pytest.raises(ApiError) as e:
            await service.approve("erin", store.one("SELECT id FROM booking WHERE public_id=?", (a["public_id"],))["id"])
        assert e.value.code == "booking.conflict"
    run(go())
    assert cal.writes == []


def test_fifty_concurrent_visitors_for_one_slot_book_exactly_once(fake):
    cal = FakeCalendar(fake)
    mon = next_monday()

    async def go():
        await setup_owner()
        et = row()
        res = await asyncio.gather(*[book(et, paris(mon, 9), email=f"v{i}@example.org") for i in range(50)], return_exceptions=True)
        return res
    res = run(go())
    ok = [r for r in res if isinstance(r, dict)]
    no = [r for r in res if isinstance(r, ApiError)]
    assert len(ok) == 1 and len(no) == 49 and all(e.status_code == 409 for e in no)
    assert len(cal.writes) == 1


def test_overlapping_bookings_of_different_starts_are_refused(fake):
    FakeCalendar(fake)
    mon = next_monday()

    async def go():
        await setup_owner(duration_min=60, step_min=30)
        et = row()
        await book(et, paris(mon, 9), email="a@example.org")
        with pytest.raises(ApiError) as e:
            await book(et, paris(mon, 9, 30), email="b@example.org")            # 09:30-10:30 overlaps 09:00-10:00
        assert e.value.code == "booking.slot_taken"
        await book(et, paris(mon, 10), email="c@example.org")
    run(go())


def test_buffers_widen_the_hold(fake):
    FakeCalendar(fake)
    mon = next_monday()

    async def go():
        await setup_owner(buffer_before=30, buffer_after=30)
        et = row()
        await book(et, paris(mon, 9), email="a@example.org")
        got = await service.slots(et, mon, mon)
        return got
    got = run(go())
    assert paris(mon, 9, 30) not in got and paris(mon, 10) not in got and paris(mon, 10, 30) in got and paris(mon, 11) in got


def test_a_failed_calendar_write_releases_the_slot_and_tells_the_visitor(fake):
    cal = FakeCalendar(fake)
    cal.fail_create = 502
    mon = next_monday()

    async def go():
        await setup_owner()
        with pytest.raises(ApiError) as e:
            await book(row(), paris(mon, 9))
        assert e.value.code == "booking.slot_taken"
        cal.fail_create = None
        return await book(row(), paris(mon, 9), email="b@example.org")
    assert run(go())["status"] == "confirmed"
    assert store.one("SELECT COUNT(*) AS n FROM booking WHERE status='failed'")["n"] == 1


def test_a_retry_with_the_same_idempotency_key_returns_the_same_booking(fake):
    cal = FakeCalendar(fake)
    mon = next_monday()

    async def go():
        await setup_owner()
        a = await book(row(), paris(mon, 9), idem_key="same-key-1")
        b = await book(row(), paris(mon, 9), idem_key="same-key-1")
        return a, b
    a, b = run(go())
    assert a["public_id"] == b["public_id"] and len(cal.writes) == 1


def test_input_is_validated(fake):
    FakeCalendar(fake)
    mon = next_monday()

    async def go():
        await setup_owner(questions=[{"id": "q1", "label": "What about?", "required": True}])
        et = row()
        for bad in ({"email": "a@b.org, c@d.org"}, {"email": "a@b.org\r\nBcc: x@y.org"}, {"email": "Name <a@b.org>"},
                    {"email": "nope"}, {"name": ""}, {"name": "x" * 81}):
            with pytest.raises(ApiError) as e:
                await book(et, paris(mon, 9), answers={"q1": "x"}, **bad)
            assert e.value.status_code == 422
        with pytest.raises(ApiError):
            await book(et, paris(mon, 9))                                        # a required question unanswered
        with pytest.raises(ApiError) as e:
            await book(et, paris(mon, 9, 7), answers={"q1": "x"})                 # not on the grid
        assert e.value.code == "booking.slot_taken"
        with pytest.raises(ApiError):
            await book(et, datetime(2030, 1, 1, 9, 0), answers={"q1": "x"})      # no zone
    run(go())


def test_pending_and_daily_ceilings(fake, monkeypatch):
    FakeCalendar(fake)
    mon = next_monday()
    monkeypatch.setenv("BOOKING_MAX_PENDING", "2")

    async def go():
        await setup_owner(mode="manual")
        et = row()
        await book(et, paris(mon, 9), email="a@example.org")
        await book(et, paris(mon, 9, 30), email="b@example.org")
        with pytest.raises(ApiError) as e:
            await book(et, paris(mon, 10), email="c@example.org")
        assert e.value.status_code == 429 and e.value.code == "booking.too_many_pending"
    run(go())
    monkeypatch.setenv("BOOKING_MAX_PENDING", "50")
    monkeypatch.setenv("BOOKING_MAX_NEW_PER_DAY", "2")

    async def go2():
        with pytest.raises(ApiError) as e:
            await book(row(), paris(mon, 11), email="d@example.org")
        assert e.value.code == "booking.daily_limit"
    run(go2())


def test_max_per_day(fake):
    FakeCalendar(fake)
    mon = next_monday()

    async def go():
        await setup_owner(max_per_day=1)
        await book(row(), paris(mon, 9))
        assert await service.slots(row(), mon, mon) == []
        with pytest.raises(ApiError):
            await book(row(), paris(mon, 10), email="b@example.org")
    run(go())


def test_the_visitor_cancels_reschedules_once_and_forgets(fake):
    cal = FakeCalendar(fake)
    mon = next_monday()

    async def go():
        await setup_owner()
        a = await book(row(), paris(mon, 9), name="Visitor One")
        tok = a["manage_token"]
        moved = await service.reschedule(tok, paris(mon, 10))
        assert moved["status"] == "confirmed" and cal.patches[-1]["start"] == paris(mon, 10).strftime("%Y-%m-%dT%H:%M:%SZ")
        with pytest.raises(ApiError) as e:
            await service.reschedule(tok, paris(mon, 11))
        assert e.value.code == "booking.already_moved"
        b = store.one("SELECT * FROM booking WHERE manage_hash=?", (store.hash_token(tok),))
        assert b["ics_sequence"] == 1
        await service.forget(tok)
        return tok
    tok = run(go())
    b = store.one("SELECT * FROM booking")
    assert b["status"] == "cancelled" and b["visitor_name"] is None and b["visitor_email"] is None and b["manage_token"] is None
    assert cal.deleted and not cal.events                                         # the event is gone
    with pytest.raises(ApiError):
        service.by_token(tok)                                                     # the token no longer opens anything


def test_a_manual_type_does_not_reschedule(fake):
    FakeCalendar(fake)
    mon = next_monday()

    async def go():
        await setup_owner(mode="manual")
        a = await book(row(), paris(mon, 9))
        with pytest.raises(ApiError) as e:
            await service.reschedule(a["manage_token"], paris(mon, 10))
        assert e.value.code == "booking.wrong_state"
    run(go())


def test_a_wrong_or_malformed_token_is_the_same_404(fake):
    FakeCalendar(fake)
    for t in ("", "short", "z" * 32, "0" * 32, "A" * 32, "0" * 200):
        with pytest.raises(ApiError) as e:
            service.by_token(t)
        assert e.value.status_code == 404 and e.value.message == "not found"


def test_housekeeping_expires_reconciles_and_purges(fake):
    cal = FakeCalendar(fake)
    mon = next_monday()

    async def go():
        await setup_owner(mode="manual")
        a = await book(row(), paris(mon, 9), email="a@example.org")
        # an old pending request expires
        store.run("UPDATE booking SET created=created-? WHERE public_id=?", (30 * 86400, a["public_id"]))
        out1 = await jobs.run_once()
        # a booking stuck in `confirming`: the event exists -> confirmed; it does not -> failed
        await manage.update_type("erin", row()["id"], {"confirm_mode": "auto"})
        b = await book(row(), paris(mon, 10), email="b@example.org")
        store.run("UPDATE booking SET status='confirming', created=created-300 WHERE public_id=?", (b["public_id"],))
        out2 = await jobs.run_once()
        c = await book(row(), paris(mon, 11), email="c@example.org")
        store.run("UPDATE booking SET status='confirming', created=created-300 WHERE public_id=?", (c["public_id"],))
        cal.events[:] = [e for e in cal.events if e["start"] != paris(mon, 11).strftime("%Y-%m-%dT%H:%M:%SZ")]
        out3 = await jobs.run_once()
        return out1, out2, out3, b, c
    out1, out2, out3, b, c = run(go())
    assert out1["expired"] == 1 and out2["reconciled"] == 1 and out3["failed"] == 1
    assert store.one("SELECT status FROM booking WHERE public_id=?", (b["public_id"],))["status"] == "confirmed"
    assert store.one("SELECT status FROM booking WHERE public_id=?", (c["public_id"],))["status"] == "failed"


def test_retention_purge_nulls_the_visitor_and_genericises_the_event(fake):
    cal = FakeCalendar(fake)
    mon = next_monday()

    async def go():
        await setup_owner()
        a = await book(row(), paris(mon, 9), name="Visitor One", note="a note")
        store.run("UPDATE booking SET purge_after_utc=? WHERE public_id=?", (store.now() - 5, a["public_id"]))
        return a, await jobs.run_once()
    a, out = run(go())
    assert out["purged"] == 1
    b = store.one("SELECT * FROM booking WHERE public_id=?", (a["public_id"],))
    assert (b["visitor_name"], b["visitor_email"], b["visitor_note"], b["answers"], b["manage_token"]) == (None,) * 5
    assert b["start_utc"] and b["status"] == "confirmed"                          # the row stays for statistics
    assert cal.patches[-1]["summary"] == "Booking: Intro call"


def test_owner_forgets_a_visitor_by_email(fake):
    cal = FakeCalendar(fake)
    mon = next_monday()

    async def go():
        await setup_owner()
        await book(row(), paris(mon, 9), email="gone@example.org")
        await book(row(), paris(mon, 10), email="stay@example.org")
        return await manage.forget_email("erin", "GONE@example.org")
    assert run(go()) == 1
    assert store.one("SELECT COUNT(*) AS n FROM booking WHERE visitor_email IS NOT NULL")["n"] == 1


def test_invites_are_single_use_and_expire(fake):
    FakeCalendar(fake)
    mon = next_monday()

    async def go():
        await setup_owner(visibility="secret")
        et = row()
        inv = manage.create_invite("erin", et["id"], "for a visitor", 7, 1)
        iid = store.one("SELECT id FROM invite")["id"]
        await book(et, paris(mon, 9), invite_id=iid)
        with pytest.raises(ApiError) as e:
            await book(et, paris(mon, 10), email="b@example.org", invite_id=iid)
        assert e.value.status_code == 404                                         # used up: the uniform «no»
        return inv
    inv = run(go())
    assert inv["url"].startswith("https://book.example.org/b/i/") and len(inv["token"]) == 32
    assert store.one("SELECT token_hash FROM invite")["token_hash"] != inv["token"]       # only the hash is stored


def test_profile_cannot_be_enabled_on_a_read_only_calendar(fake):
    FakeCalendar(fake)

    async def go():
        with pytest.raises(ApiError) as e:
            await manage.put_profile("erin", {"handle": "erin-demo", "enabled": True, "write_calendar": {"owner": "erin", "name": "Holidays"}})
        assert e.value.status_code == 422
        with pytest.raises(ApiError):
            await manage.put_profile("erin", {"handle": "erin-demo", "enabled": True})            # no write calendar at all
        with pytest.raises(ApiError):
            await manage.put_profile("erin", {"handle": "api"})                                    # reserved word
        await manage.put_profile("erin", {"handle": "erin-demo", "enabled": True, "write_calendar": {"owner": "erin", "name": "Bookings"}})
        with pytest.raises(ApiError) as e3:
            await manage.put_profile("cleo", {"handle": "erin-demo"})
        assert e3.value.status_code == 409
    run(go())


def test_two_people_never_see_each_other(fake):
    FakeCalendar(fake)

    async def go():
        await setup_owner("erin", handle="erin-demo")
        assert manage.list_types("cleo") == [] and manage.list_bookings("cleo") == []
        with pytest.raises(ApiError):
            manage.create_invite("cleo", row()["id"])
        with pytest.raises(ApiError):
            await manage.update_type("cleo", row()["id"], {"title": "stolen"})
        with pytest.raises(ApiError):
            await service.approve("cleo", "bk_nope")
    run(go())


def test_the_calendar_event_is_written_through_the_service_credential_for_the_owner(fake):
    cal = FakeCalendar(fake)
    mon = next_monday()
    seen = []
    orig = cal._create

    def spy(req):
        seen.append((req.headers.get("authorization"), req.headers.get("x-brain-space")))
        return orig(req)
    fake.routes["POST mem0/v1/calendar/events"] = spy

    async def go():
        await setup_owner()
        await book(row(), paris(mon, 9))
    run(go())
    assert seen == [("Bearer svc", None)]


# ── review fixes: what a real eri-brain-api, a real crowd and a real calendar can do ───────────────────────────────

def test_an_old_eri_brain_api_that_ignores_the_uid_fails_the_booking_and_removes_the_stray_event(fake):
    cal = FakeCalendar(fake)
    cal.ignore_uid = True
    mon = next_monday()

    async def go():
        await setup_owner()
        with pytest.raises(ApiError) as e:
            await book(row(), paris(mon, 9), idem_key="retry-me-1")
        assert e.value.code == "booking.slot_taken"
        cal.ignore_uid = False
        return await book(row(), paris(mon, 9), email="b@example.org", idem_key="retry-me-1")      # the failure released the key too
    assert run(go())["status"] == "confirmed"
    assert len(cal.deleted) == 1 and cal.deleted[0].startswith("gen-")                              # the event under the wrong UID is gone
    assert store.one("SELECT COUNT(*) AS n FROM booking WHERE status='failed'")["n"] == 1


def test_stepping_through_dates_never_costs_more_than_one_calendar_read(fake):
    cal = FakeCalendar(fake)
    mon = next_monday()

    async def go():
        await setup_owner(horizon_days=30)
        et = row()
        for i in range(25):
            await service.slots(et, mon + timedelta(days=i), mon + timedelta(days=i + 3))
        far = await service.slots(et, mon + timedelta(days=200), mon + timedelta(days=230))     # beyond the horizon: nothing, and no read
        assert far == []
        return et
    run(go())
    assert cal.event_reads == 1


def test_the_calendar_window_follows_the_longest_horizon_and_a_wider_ask_is_read_once_uncached(fake):
    cal = FakeCalendar(fake)
    mon = next_monday()

    async def go():
        # the first read must fall inside the horizon whatever weekday the suite runs on (next_monday() is 8-14 days away)
        await setup_owner(horizon_days=(mon - datetime.now(UTC).date()).days + 2)
        et = row()
        await service.slots(et, mon, mon)
        n = cal.event_reads
        await busy.external("erin", et, mon + timedelta(days=60), mon + timedelta(days=61), tz="Europe/Paris")      # an owner's approval
        await busy.external("erin", et, mon + timedelta(days=60), mon + timedelta(days=61), tz="Europe/Paris")
        return n
    n = run(go())
    assert n == 1 and cal.event_reads == 2


def test_a_writable_calendar_named_holidays_still_blocks_but_a_read_only_one_does_not():
    cals = [{"name": "Holidays", "owner": "erin", "writable": True, "read_only_reason": ""},
            {"name": "Birthdays", "owner": "erin", "writable": False, "read_only_reason": ""},
            {"name": "Jours fériés", "owner": "erin", "writable": None, "read_only_reason": "subscribed"},
            {"name": "Work", "owner": "erin", "writable": True, "read_only_reason": ""}]
    assert busy.default_set(cals, "erin", False) == {("erin", "Holidays"), ("erin", "Work")}


def test_the_raw_manage_token_lives_a_few_minutes_and_the_link_keeps_working(fake):
    FakeCalendar(fake)
    mon = next_monday()

    async def go():
        await setup_owner()
        a = await book(row(), paris(mon, 9), idem_key="k-replay-1")
        again = await book(row(), paris(mon, 9), idem_key="k-replay-1")                        # a retried submission: same link
        assert again["manage_token"] == a["manage_token"]
        store.run("UPDATE booking SET created=created-1000")
        await jobs.run_once()
        assert store.one("SELECT manage_token FROM booking")["manage_token"] is None
        assert service.by_token(a["manage_token"])["status"] == "confirmed"                      # the page still opens: it is looked up by hash
        return a
    run(go())
