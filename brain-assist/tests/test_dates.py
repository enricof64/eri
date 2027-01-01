# SPDX-License-Identifier: MPL-2.0
"""Date per il modello: il giorno della settimana lo scrive il codice, in ogni
strumento che passa una data al modello (calendario, posizione, posta)."""
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from assist import config, dates, location
from assist.himalaya import Envelope
from assist.tools import brain_tools, mail

PARIS = ZoneInfo("Europe/Paris")


@pytest.fixture(autouse=True)
def _tz(monkeypatch, frozen_dates):
    monkeypatch.setenv("ASSIST_TZ", "Europe/Paris")
    config.reset()
    yield
    config.reset()


def test_giorno_adds_year_only_when_different():
    now = datetime(2026, 10, 7, 12, 0, tzinfo=PARIS)
    assert dates.giorno(datetime(2026, 10, 4).date(), now) == "domenica 4 ottobre"
    assert dates.giorno(datetime(2027, 1, 1).date(), now) == "venerdì 1 gennaio 2027"
    assert dates.giorno(datetime(2026, 10, 4).date(), now, year=True) == "domenica 4 ottobre 2026"


def test_calendar_event_has_weekday_and_iso():
    ev = {"start": "2026-10-04T15:59:00Z"}
    assert brain_tools._fmt_when(ev, PARIS) == "domenica 4 ottobre alle 17:59 (2026-10-04)"
    assert brain_tools._fmt_when({"start": "2026-10-04", "all_day": True}, PARIS).startswith(
        "domenica 4 ottobre")


def test_location_when_uses_weekday_for_older_days():
    now = datetime(2026, 10, 7, 12, 0, tzinfo=PARIS).timestamp()
    ts = int(datetime(2026, 10, 4, 17, 59, tzinfo=PARIS).timestamp())
    assert location._when(ts, PARIS, now) == "domenica 4 ottobre alle 17:59"
    ieri = int(datetime(2026, 10, 6, 9, 0, tzinfo=PARIS).timestamp())
    assert location._when(ieri, PARIS, now) == "ieri alle 09:00"


def test_mail_line_has_weekday():
    e = Envelope(id="1", subject="Ciao", from_addr="a@b.c", date="2026-10-04 17:59+02:00")
    assert "domenica 4 ottobre alle 17:59" in mail._env_line("pers", e)
    raw = Envelope(id="2", subject="x", from_addr="a@b.c", date="Sun, 4 Oct")
    assert "Sun, 4 Oct" in mail._env_line("pers", raw)       # non ISO: resta grezza


def test_multi_day_event_says_its_whole_span():
    # SPEC §167: an all-day event that began yesterday, listed under «tomorrow»,
    # said only its start day; the model then reasoned 30 s on the contradiction
    ev = {"start": "2026-11-06", "end": "2026-11-09", "all_day": True}
    out = brain_tools._fmt_when(ev, PARIS)
    assert out.startswith("from venerdì 6 novembre") and " to domenica 8 novembre" in out
    assert "2026-11-06 → 2026-11-08, all day, 3 days" in out
    # a one-day all-day event (end = next day, exclusive) is unchanged
    one = brain_tools._fmt_when({"start": "2026-11-11", "end": "2026-11-12", "all_day": True}, PARIS)
    assert one == brain_tools._fmt_when({"start": "2026-11-11", "all_day": True}, PARIS)
    assert "from" not in one
    # a timed event over midnight says where it ends
    night = brain_tools._fmt_when({"start": "2026-11-06T21:00:00+01:00", "end": "2026-11-07T02:00:00+01:00"},
                                  PARIS)
    assert night.startswith("from ") and "2026-11-06 → 2026-11-07" in night
