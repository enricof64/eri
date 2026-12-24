# SPDX-License-Identifier: MPL-2.0
"""ERI Mail M9 slice 1a: a calendar invitation shown in the reader. Parser (pure) and the read-only route, flag off by default.
Everything is invented (example.* addresses); nothing is answered, saved or sent."""
from email.message import EmailMessage
from email.utils import format_datetime
from datetime import datetime, timezone

import pytest

from assist.mailclient import invite as I
from assist.mailclient.adapters import mime as M
from test_mail_client_routes import env, get, ms, GM, IM  # noqa: F401  (the fixture and helpers of the read-route suite)
from _mailfakes import make_eml

ICS = (
    "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nMETHOD:REQUEST\r\n"
    "BEGIN:VTIMEZONE\r\nTZID:Europe/Paris\r\nBEGIN:STANDARD\r\nDTSTART:19701025T030000\r\nTZOFFSETFROM:+0200\r\nTZOFFSETTO:+0100\r\nEND:STANDARD\r\nEND:VTIMEZONE\r\n"
    "BEGIN:VEVENT\r\nUID:evt-1@example.org\r\nSEQUENCE:2\r\nSUMMARY:Planning\\, Q1\r\n"
    "DTSTART;TZID=Europe/Paris:20261230T100000\r\nDTEND;TZID=Europe/Paris:20261230T110000\r\n"
    "LOCATION:Room 4\\; second floor\r\nDESCRIPTION:SECRETDESCRIPTION do not keep\r\n"
    "ORGANIZER;CN=Ada Example:mailto:Ada@example.org\r\n"
    "ATTENDEE;CN=Erin;PARTSTAT=TENTATIVE;ROLE=REQ-PARTICIPANT:mailto:erin@example.com\r\n"
    "ATTENDEE;CN=\"Bob: B\";PARTSTAT=ACCEPTED:mailto:bob@example.org\r\n"
    "END:VEVENT\r\nEND:VCALENDAR\r\n")


def test_parse_reads_the_event_for_display_and_drops_the_free_text():
    d = I.parse(ICS.encode(), mine=["erin@example.com"])
    assert d["method"] == "REQUEST" and d["title"] == "Planning, Q1" and d["place"] == "Room 4; second floor"
    assert d["start"] == "2026-12-30T10:00:00+01:00" and d["end"] == "2026-12-30T11:00:00+01:00" and d["tz"] == "Europe/Paris"
    assert d["organizer"] == {"name": "Ada Example", "addr": "ada@example.org"} and d["sequence"] == 2
    assert [a["addr"] for a in d["attendees"]] == ["erin@example.com", "bob@example.org"] and d["attendees"][1]["name"] == "Bob: B"
    assert d["me"] == "TENTATIVE" and d["cancelled"] is False and d["recurring"] is False
    assert "SECRETDESCRIPTION" not in repr(d)


def test_parse_utc_all_day_floating_unknown_zone_cancel_and_recurrence():
    def ev(extra, method="REQUEST"):
        return f"BEGIN:VCALENDAR\r\nMETHOD:{method}\r\nBEGIN:VEVENT\r\nUID:u\r\n{extra}\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n".encode()
    assert I.parse(ev("DTSTART:20261230T100000Z"))["start"] == "2026-12-30T10:00:00Z"
    d = I.parse(ev("DTSTART;VALUE=DATE:20261231"))
    assert d["all_day"] is True and d["start"] == "2026-12-31"
    assert I.parse(ev("DTSTART:20261230T100000"))["start"] == "2026-12-30T10:00:00"                       # floating: no zone invented
    d = I.parse(ev("DTSTART;TZID=Romance Standard Time:20261230T100000"))
    assert d["tz_unknown"] is True and d["start"] == "2026-12-30T10:00:00" and d["tz"] == "Romance Standard Time"
    assert I.parse(ev("DTSTART:20261230T100000Z", "CANCEL"))["cancelled"] is True
    assert I.parse(ev("DTSTART:20261230T100000Z\r\nSTATUS:CANCELLED"))["cancelled"] is True
    assert I.parse(ev("DTSTART:20261230T100000Z\r\nRRULE:FREQ=WEEKLY"))["recurring"] is True
    assert I.parse(ev("DTSTART:20261230T100000Z"), mine=["x@example.com"])["me"] is None


def test_parse_refuses_what_is_not_a_usable_event_and_is_bounded():
    assert I.parse(b"") is None and I.parse(b"not a calendar") is None
    assert I.parse(b"BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nSUMMARY:x\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n") is None        # no start
    assert I.parse(b"BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nDTSTART:20261301T100000Z\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n") is None
    assert I.parse(b"BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nDTSTART:20261230T100000Z\r\n") is None                       # never closed
    assert I.parse(b"x" * (I.MAX_BYTES + 1)) is None
    many = "".join(f"ATTENDEE:mailto:p{i}@example.org\r\n" for i in range(200))
    d = I.parse(f"BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nDTSTART:20261230T100000Z\r\n{many}END:VEVENT\r\nEND:VCALENDAR\r\n".encode())
    assert len(d["attendees"]) == I.MAX_ATTENDEES
    d = I.parse(b"BEGIN:VCALENDAR\r\nMETHOD:EVIL\r\nBEGIN:VEVENT\r\nDTSTART:20261230T100000Z\r\nSUMMARY:a\x00b\xe2\x80\xaec\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")
    assert d["method"] == "" and d["title"] == "abc"                                                              # unknown method dropped, controls and bidi stripped
    d = I.parse(b"BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nDTSTART:20261230T100000Z\r\nSUMMARY:first\r\nEND:VEVENT\r\nBEGIN:VEVENT\r\nDTSTART:20270101T100000Z\r\nSUMMARY:second\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")
    assert d["title"] == "first"


def _inline_invite(subject="Invitation: Planning"):
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = "Ada Example <ada@example.org>", "Erin <erin@example.com>", subject
    m["Date"] = format_datetime(datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc))
    m["Message-ID"] = "<inv1@example.org>"
    m.set_content("You are invited.")
    m.add_alternative(ICS, subtype="calendar")
    return m.as_bytes()


def _mixed(with_pdf=True):
    """The shape real invitations have: multipart/mixed { multipart/alternative { text, html, calendar }, invite.ics, report.pdf }."""
    m = EmailMessage()
    m["From"], m["To"], m["Subject"], m["Message-ID"] = "Ada <ada@example.org>", "Erin <erin@example.com>", "Invitation: Planning", "<inv3@example.org>"
    m.set_content("You are invited.")
    m.add_alternative("<p>You are invited.</p>", subtype="html")
    m.add_alternative(ICS, subtype="calendar")
    m.get_payload()[-1]                                           # the alternative part
    m.make_mixed()
    m.add_attachment(ICS.encode(), maintype="text", subtype="calendar", filename="invite.ics")
    if with_pdf:
        m.add_attachment(b"%PDF-1.4 x", maintype="application", subtype="pdf", filename="report.pdf")
    return m.as_bytes()


def test_an_inline_calendar_part_never_moves_an_attachment_id(monkeypatch):
    raw = _mixed()
    monkeypatch.delenv("MAIL_INVITES_ENABLED", raising=False)
    off = [(a.id, a.name, a.mime) for a in M.body_parts(raw)[2]]
    monkeypatch.setenv("MAIL_INVITES_ENABLED", "1")
    on = [(a.id, a.name, a.mime) for a in M.body_parts(raw)[2]]
    assert off == on == [("p0", "invite.ics", "text/calendar"), ("p1", "report.pdf", "application/pdf")]     # same ids, no duplicate row
    # a plain mail is not changed either
    _t, _h, atts, *_ = M.body_parts(make_eml(atts=[("a.pdf", b"%PDF", "application/pdf")]))
    assert [a.id for a in atts] == ["p0"]


def test_an_inline_only_calendar_part_is_added_last_and_only_with_the_flag(monkeypatch):
    raw = _inline_invite()
    monkeypatch.delenv("MAIL_INVITES_ENABLED", raising=False)
    assert M.body_parts(raw)[2] == []                                                                         # off: byte for byte as before
    monkeypatch.setenv("MAIL_INVITES_ENABLED", "1")
    _t, _h, atts, _i, _hd, parts = M.body_parts(raw)
    assert [(a.id, a.name, a.mime) for a in atts] == [("p0", "invite.ics", "text/calendar")] and len(parts) == 1
    both = _inline_invite_and_pdf()
    _t, _h, atts, *_ = M.body_parts(both)
    assert [(a.id, a.name) for a in atts] == [("p0", "report.pdf"), ("p1", "invite.ics")]                      # appended after the real attachments


def _inline_invite_and_pdf():
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = "Ada <ada@example.org>", "Erin <erin@example.com>", "x"
    m.set_content("hi")
    m.add_alternative(ICS, subtype="calendar")
    m.add_attachment(b"%PDF-1.4 x", maintype="application", subtype="pdf", filename="report.pdf")
    return m.as_bytes()


@pytest.fixture
def invites(env):  # noqa: F811
    env.gmail.add("i1", _inline_invite(), labels=("INBOX", "UNREAD"), thread="thi", ms=ms("2026-12-20 09:00:00"))
    env.gmail.add("i2", make_eml(subject="Invite file", text="see ics", msgid="<inv2@example.org>", date="2026-12-20 10:00:00",
                                 atts=[("meeting.ics", ICS.encode(), "text/calendar")]), labels=("INBOX",), thread="thj", ms=ms("2026-12-20 10:00:00"))
    return env


def test_the_invite_route_is_off_without_its_flag(client, invites):
    r = get(client, f"/mailboxes/{GM.name}/messages/g:i1/invite")
    assert r.status_code == 404 and r.json()["error"]["code"] == "mail.invites_disabled"


def test_the_invite_route_shows_the_event_of_an_ics_attachment_and_of_an_inline_part(client, invites, monkeypatch):
    monkeypatch.setenv("MAIL_INVITES_ENABLED", "1")
    invites.imap.add("INBOX", 50, _inline_invite(), flags=())                                   # an IMAP mailbox: the inline part is read
    imap_id = next(i["id"] for i in get(client, f"/mailboxes/{IM.name}/messages").json()["items"] if i["subject"] == "Invitation: Planning")
    for box, mid in ((GM.name, "g:i2"), (IM.name, imap_id)):
        r = get(client, f"/mailboxes/{box}/messages/{mid}/invite")
        assert r.status_code == 200, r.text
        inv = r.json()["invite"]
        assert inv["title"] == "Planning, Q1" and inv["start"] == "2026-12-30T10:00:00+01:00", box
        assert "SECRETDESCRIPTION" not in r.text
    assert get(client, f"/mailboxes/{IM.name}/messages/{imap_id}/invite").json()["invite"]["me"] is None   # erin@work.example.org is not an attendee
    assert get(client, f"/mailboxes/{GM.name}/messages/g:i2/invite").json()["invite"]["me"] == "TENTATIVE"
    # the Gmail API lists only parts that have a file name, so an inline-only part is not seen there (Gmail itself also sends invite.ics)
    assert get(client, f"/mailboxes/{GM.name}/messages/g:i1/invite").json() == {"invite": None}
    assert get(client, f"/mailboxes/{GM.name}/messages/g:m1/invite").json() == {"invite": None}              # a plain mail: no invite
    f = get(client, "/features").json()
    assert f["invites"] is True and f["invite_answers"] is False and f["contacts"] is False and f["unsubscribe"] is False and f["signals"] is False


def test_the_features_route_says_off_by_default_and_is_the_persons_own(client, env):  # noqa: F811
    f = get(client, "/features").json()
    assert f["invites"] is False and f["invite_answers"] is False and f["contacts"] is False and f["unsubscribe"] is False and f["signals"] is False
    assert get(client, "/features", "sbmcp_all").status_code == 403


def test_the_invite_route_is_the_persons_own_and_another_persons_mailbox_is_404(client, invites, monkeypatch):
    monkeypatch.setenv("MAIL_INVITES_ENABLED", "1")
    for tok in ("sbmcp_all", "sbmcp_lan", "sbmcp_x_pi", "sbmcp_bot"):
        r = get(client, f"/mailboxes/{GM.name}/messages/g:i1/invite", tok)
        assert r.status_code == 403 and r.json()["error"]["code"] == "mail.person_only", tok
    assert get(client, "/mailboxes/gmail-ffffff/messages/g:f1/invite").status_code == 404
    assert get(client, f"/mailboxes/{GM.name}/messages/g:..%2F..%2Fx/invite").status_code == 404
