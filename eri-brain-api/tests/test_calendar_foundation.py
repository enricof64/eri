# SPDX-License-Identifier: MPL-2.0
"""Agenda foundation (SPEC 951): range bounds keep their offset, an event can be created with a caller-chosen UID
(never overwriting), calendars are addressed by (owner, name), and a service credential can write a person's agenda
on that person's behalf (and nobody else's)."""
from datetime import datetime, timedelta, timezone

import pytest

import conftest  # noqa: F401  (puts the service on sys.path)
from conftest import CALLERS, patch_server
from brain_api import calendar as srv
from brain_api.models import CalendarEventCreate


class Prop:
    def __init__(self, dt=None, text=None):
        self.dt, self.text = dt, text

    def __str__(self):
        return self.text if self.text is not None else str(self.dt)


class Comp(dict):
    pass


def comp(uid="u1", summary="x"):
    return Comp(UID=Prop(text=uid), SUMMARY=Prop(text=summary),
                DTSTART=Prop(dt=datetime(2026, 12, 21, 10, tzinfo=timezone.utc)),
                DTEND=Prop(dt=datetime(2026, 12, 21, 11, tzinfo=timezone.utc)))


class FakeEvent:
    def __init__(self, c):
        self.icalendar_component = c


class FakeCal:
    """A calendar that records what was searched and written."""
    def __init__(self, name, existing=()):
        self.name, self.url = name, f"https://dav.example.test/{name}/"
        self.searched, self.saved, self.existing = [], [], set(existing)

    def search(self, start=None, end=None, event=True, expand=True):
        self.searched.append((start, end))
        return []

    def save_event(self, **kw):
        if kw.get("no_overwrite") and kw.get("uid") in self.existing:
            class ConsistencyError(Exception):          # python-caldav's, by name (not importable here)
                pass
            raise ConsistencyError("no_overwrite flag was set, but object already exists")
        self.saved.append(kw)
        return FakeEvent(comp(kw.get("uid") or "gen-1", kw.get("summary", "")))


# ── range bounds ─────────────────────────────────────────────────────────────

def test_an_offset_in_the_range_is_kept_not_relabelled(monkeypatch):
    tz = timezone(timedelta(hours=-3))                       # the container's zone, deliberately not UTC
    monkeypatch.setattr(srv, "_cal_local_tz", lambda: tz)
    cal = FakeCal("Personal")
    monkeypatch.setattr(srv, "_caldav_calendars", lambda creds=None, only=None: [cal])
    srv._calendar_events(start="2026-12-21T10:00:00+05:00", end="2026-12-21T12:00:00Z")
    a, b = cal.searched[0]
    assert a.utcoffset() == timedelta(hours=5) and a.astimezone(timezone.utc).hour == 5
    assert b.utcoffset() == timedelta(0)


def test_a_naive_bound_is_still_read_in_the_container_zone(monkeypatch):
    tz = timezone(timedelta(hours=-3))
    monkeypatch.setattr(srv, "_cal_local_tz", lambda: tz)
    cal = FakeCal("Personal")
    monkeypatch.setattr(srv, "_caldav_calendars", lambda creds=None, only=None: [cal])
    srv._calendar_events(start="2026-12-21", end="2026-12-22T08:30:00")
    a, b = cal.searched[0]
    assert a.utcoffset() == timedelta(hours=-3) and (a.hour, a.minute) == (0, 0)
    assert b.utcoffset() == timedelta(hours=-3) and (b.hour, b.minute) == (8, 30)


# ── caller-chosen UID ────────────────────────────────────────────────────────

def _create(monkeypatch, cal, **kw):
    monkeypatch.setattr(srv, "_cal_pick_calendar", lambda u, n, owner=None: cal)
    monkeypatch.setattr(srv, "swr_invalidate", lambda *a, **k: None)
    monkeypatch.setattr(srv, "norm_user", lambda u: u)
    return srv.calendar_create_event(CalendarEventCreate(summary="a", start="2026-12-21T10:00:00Z", user_id="erin", **kw))


def test_uid_is_passed_and_never_overwrites(monkeypatch):
    cal = FakeCal("Personal")
    out = _create(monkeypatch, cal, uid="book-0123456789abcdef")
    assert cal.saved[0]["uid"] == "book-0123456789abcdef" and cal.saved[0]["no_overwrite"] is True
    assert out["uid"] == "book-0123456789abcdef"


def test_without_a_uid_nothing_changes(monkeypatch):
    cal = FakeCal("Personal")
    _create(monkeypatch, cal)
    assert "uid" not in cal.saved[0] and "no_overwrite" not in cal.saved[0]


def test_an_existing_uid_is_a_named_conflict_not_an_overwrite(monkeypatch):
    cal = FakeCal("Personal", existing=["book-0123456789abcdef"])
    with pytest.raises(srv.HTTPException) as e:
        _create(monkeypatch, cal, uid="book-0123456789abcdef")
    assert e.value.status_code == 409 and e.value.headers["X-Error-Code"] == "calendar.uid_exists"
    assert cal.saved == []


@pytest.mark.parametrize("bad", ["", "x", "a/b/c/d/e/f/g/h", "../../etc/passwd", "uid with space", "a" * 201, "uid\r\nX:1abcdef"])
def test_a_malformed_uid_is_rejected_by_the_model(bad):
    if bad == "":
        return                                               # empty = absent (falsy), handled as «no uid»
    with pytest.raises(Exception):
        CalendarEventCreate(summary="a", start="2026-12-21", user_id="erin", uid=bad)


def test_get_one_event_by_uid(monkeypatch):
    cal = FakeCal("Personal")
    monkeypatch.setattr(srv, "norm_user", lambda u: u)
    monkeypatch.setattr(srv, "_cal_find_event", lambda uid, u: (FakeEvent(comp(uid)), cal))
    assert srv.calendar_get_event("book-0123456789abcdef", user_id="erin")["uid"] == "book-0123456789abcdef"


# ── calendars are (owner, name) ──────────────────────────────────────────────

def _sources(monkeypatch, work_on="family"):
    own = {"bob": [FakeCal("Personal")], "family": [FakeCal("Family"), FakeCal("Work")]}
    monkeypatch.setattr(srv, "_caldav_sources", lambda u: [("bob", ("u", "bob", "p")), ("family", ("u", "family", "p"))])
    monkeypatch.setattr(srv, "_caldav_calendars",
                        lambda creds=None, only=None: own[creds[1]])
    return own


def test_a_name_that_only_another_agenda_has_lands_there_without_an_owner(monkeypatch):
    """The old behaviour, kept for callers that name no owner."""
    own = _sources(monkeypatch)
    assert srv._cal_pick_calendar("bob", "Work") is own["family"][1]


def test_with_an_owner_a_name_the_agenda_lacks_is_a_404_not_a_silent_landing_elsewhere(monkeypatch):
    own = _sources(monkeypatch)
    with pytest.raises(srv.HTTPException) as e:
        srv._cal_pick_calendar("bob", "Work", owner="bob")
    assert e.value.status_code == 404
    assert srv._cal_pick_calendar("bob", "Work", owner="family") is own["family"][1]
    assert srv._cal_pick_calendar("bob", None, owner="family") is own["family"][0]       # no name: that agenda's first


def test_the_event_list_can_be_narrowed_to_one_agenda(monkeypatch):
    monkeypatch.setattr(srv, "_caldav_sources", lambda u: [("bob", ("u", "bob", "p")), ("family", ("u", "family", "p"))])
    seen = []

    def fake_events(start=None, end=None, calendar=None, creds=None, only=None):
        seen.append(creds[1])
        return {"start": "a", "end": "b", "events": [{"uid": creds[1], "start": "2026-12-21T10:00:00Z"}]}

    monkeypatch.setattr(srv, "_calendar_events", fake_events)
    r = srv._calendar_events_scoped("bob", calendar_owner="family")
    assert seen == ["family"] and [e["owner"] for e in r["events"]] == ["family"]
    assert srv._calendar_events_scoped("bob")["count"] == 2


# ── Phase 0: a service credential writes a person's agenda for them ─────────

@pytest.fixture
def two_agendas(monkeypatch):
    cals = {"alice": FakeCal("Personal"), "bob": FakeCal("Personal"), "family": FakeCal("Family")}
    patch_server(monkeypatch, "_caldav_creds_for", lambda u: ("https://dav.example.test", u, "pw") if u in cals else ("", "", ""))
    monkeypatch.setattr(srv, "_caldav_calendars", lambda creds=None, only=None: [cals[creds[1]]])
    monkeypatch.setattr(srv, "_caldav_access", lambda creds, only=None: {})
    return cals


BODY = {"summary": "Booking: Intro call", "start": "2026-12-21T10:00:00Z", "end": "2026-12-21T10:30:00Z",
        "calendar": "Personal", "uid": "book-0123456789abcdef"}


def test_phase0_the_service_credential_writes_the_named_persons_agenda(client, two_agendas):
    """What brain-assist does from an unauthenticated booking request: the service bearer, `user_id` of the profile owner."""
    r = client.post("/v1/calendar/events", json={**BODY, "user_id": "bob"}, headers=CALLERS["service-all"])
    assert r.status_code == 200, r.text
    assert two_agendas["bob"].saved and not two_agendas["alice"].saved and not two_agendas["family"].saved
    assert two_agendas["bob"].saved[0]["uid"] == BODY["uid"]


def test_phase0_the_owner_is_pinned_by_calendar_owner(client, two_agendas):
    r = client.post("/v1/calendar/events", json={**BODY, "user_id": "bob", "calendar": "Family", "calendar_owner": "bob"},
                    headers=CALLERS["service-all"])
    assert r.status_code == 404                                      # bob has no calendar «Family»: no silent landing on family's
    assert not two_agendas["family"].saved


def test_phase0_a_person_token_cannot_write_someone_elses_agenda(client, two_agendas):
    r = client.post("/v1/calendar/events", json={**BODY, "user_id": "alice"}, headers=CALLERS["bob-token"])
    assert r.status_code == 403 and not two_agendas["alice"].saved
    r = client.post("/v1/calendar/events", json={**BODY, "user_id": "alice"}, headers=CALLERS["oidc-bob"])
    assert r.status_code == 403 and not two_agendas["alice"].saved   # the dashboard shape: service token + a signed-in member
    r = client.post("/v1/calendar/events", json={**BODY, "user_id": "bob"}, headers=CALLERS["bob-token"])
    assert r.status_code == 200 and two_agendas["bob"].saved


def test_phase0_a_duplicate_uid_over_http_is_a_409(client, two_agendas):
    two_agendas["bob"].existing.add(BODY["uid"])
    r = client.post("/v1/calendar/events", json={**BODY, "user_id": "bob"}, headers=CALLERS["service-all"])
    assert r.status_code == 409 and r.headers["X-Error-Code"] == "calendar.uid_exists"
