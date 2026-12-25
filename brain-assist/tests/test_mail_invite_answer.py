# SPDX-License-Identifier: MPL-2.0
"""ERI Mail M9 slice 1b: answering a calendar invitation. The answer is a DRAFT card the person sends; nothing leaves from here.
Invented data only (example.* addresses)."""
import email
from datetime import datetime, timezone
from email import policy
from email.message import EmailMessage
from email.utils import format_datetime

import pytest

from assist import mail_card
from assist.mailclient import invite as I
from test_mail_client_routes import env, get, IM, GM, ms  # noqa: F401
from test_mail_client_slices import post

ME = "erin@work.example.org"


def ics(method="REQUEST", me=ME, extra="", org="mailto:Ada@example.org", seq=2):
    return (f"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nMETHOD:{method}\r\n"
            f"BEGIN:VEVENT\r\nUID:evt-1@example.org\r\nSEQUENCE:{seq}\r\nSUMMARY:Planning\\, Q1\r\n"
            "DTSTART;TZID=Europe/Paris:20261230T100000\r\nDTEND;TZID=Europe/Paris:20261230T110000\r\n"
            "DESCRIPTION:SECRETDESCRIPTION do not send https://example.org/private\r\n"
            f"ORGANIZER;CN=Ada Example:{org}\r\n"
            f"ATTENDEE;CN=Erin;PARTSTAT=NEEDS-ACTION:mailto:{me}\r\nATTENDEE;CN=Bob;PARTSTAT=ACCEPTED:mailto:bob@example.org\r\n"
            f"{extra}END:VEVENT\r\nEND:VCALENDAR\r\n")


# ── the answer, pure ────────────────────────────────────────────────────────

def test_the_answer_carries_only_what_itip_asks_for():
    r = I.reply(ics().encode(), "accept", [ME], now=datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc))
    assert r["to"] == "ada@example.org" and r["subject"] == "Accepted: Planning, Q1" and r["partstat"] == "ACCEPTED"
    t = r["ical"]
    assert t.startswith("BEGIN:VCALENDAR\r\n") and "METHOD:REPLY" in t and "UID:evt-1@example.org" in t and "SEQUENCE:2" in t
    assert "DTSTAMP:20261224T120000Z" in t and "DTSTART;TZID=Europe/Paris:20261230T100000" in t
    assert f"ATTENDEE;CN=Erin;PARTSTAT=ACCEPTED:mailto:{ME}" in t and "ORGANIZER;CN=Ada Example:mailto:ada@example.org" in t
    assert "SECRETDESCRIPTION" not in t and "bob@example.org" not in t and "https://" not in t
    assert t.count("ATTENDEE") == 1 and all(len(x.encode()) <= 75 for x in t.split("\r\n"))
    back = I.parse(t.encode(), mine=[ME])
    assert back["method"] == "REPLY" and back["me"] == "ACCEPTED" and back["title"] == "Planning, Q1"


@pytest.mark.parametrize("resp,part,word", [("accept", "ACCEPTED", "Accepted"), ("decline", "DECLINED", "Declined"), ("tentative", "TENTATIVE", "Tentative")])
def test_three_answers(resp, part, word):
    r = I.reply(ics().encode(), resp, [ME])
    assert f"PARTSTAT={part}" in r["ical"] and r["subject"].startswith(word + ":")


@pytest.mark.parametrize("data,mine,code", [
    (ics("CANCEL").encode(), [ME], "mail.invite_not_request"),
    (ics("PUBLISH").encode(), [ME], "mail.invite_not_request"),
    (ics("REPLY").encode(), [ME], "mail.invite_not_request"),
    (ics(extra="STATUS:CANCELLED\r\n").encode(), [ME], "mail.invite_cancelled"),
    (ics(me="someone@example.org").encode(), [ME], "mail.invite_not_invited"),          # forwarded or Bcc: not on the list
    (ics(extra="RECURRENCE-ID:20261230T100000Z\r\n").encode(), [ME], "mail.invite_occurrence"),
    (ics(org="https://example.org/org").encode(), [ME], "mail.invite_no_organizer"),
    (b"nothing", [ME], "mail.invite_none"),
])
def test_what_cannot_be_answered_is_refused_with_a_reason(data, mine, code):
    with pytest.raises(I.ReplyRefused) as e:
        I.reply(data, "accept", mine)
    assert e.value.code == code


def test_a_bad_response_word_is_refused_and_hostile_text_cannot_inject_a_field():
    with pytest.raises(I.ReplyRefused):
        I.reply(ics().encode(), "reject-all", [ME])
    evil = ics().replace("Planning\\, Q1", "x\\nATTENDEE:mailto:evil@example.com").replace("CN=Erin", 'CN="Erin;X-EVIL=1:x"')
    r = I.reply(evil.encode(), "accept", [ME])
    lines = r["ical"].split("\r\n")
    assert sum(1 for x in lines if x.startswith("ATTENDEE")) == 1 and ";X-EVIL" not in r["ical"] and not any(x.startswith("X-EVIL") for x in lines)
    assert "evil@example.com" not in "\n".join(x for x in lines if x.startswith("ATTENDEE"))


# ── over HTTP: a draft card, the flags, the person's own session ────────────

def _invite_mail(subject="Invitation: Planning", body=None):
    m = EmailMessage()
    m["From"], m["To"], m["Subject"], m["Message-ID"] = "Ada Example <ada@example.org>", f"Erin <{ME}>", subject, "<inv1@example.org>"
    m["Date"] = format_datetime(datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc))
    m.set_content("You are invited.")
    m.add_alternative(body or ics(), subtype="calendar")
    return m.as_bytes()


@pytest.fixture
def invited(env, monkeypatch):  # noqa: F811
    env.imap.add("INBOX", 60, _invite_mail(), flags=())
    monkeypatch.setenv("MAIL_INVITES_ENABLED", "1")
    return env


def _mid(client):
    return next(i["id"] for i in get(client, f"/mailboxes/{IM.name}/messages").json()["items"] if i["subject"] == "Invitation: Planning")


def test_answering_is_off_without_its_own_flag(client, invited):
    r = post(client, f"/mailboxes/{IM.name}/messages/{_mid(client)}/invite/answer", {"response": "accept"})
    assert r.status_code == 404 and r.json()["error"]["code"] == "mail.invites_disabled"
    assert get(client, "/features").json()["invite_answers"] is False


def test_an_answer_is_a_draft_card_with_a_calendar_part_and_nothing_is_sent(client, invited, monkeypatch):
    monkeypatch.setenv("MAIL_INVITE_ANSWERS_ENABLED", "1")
    assert get(client, "/features").json()["invite_answers"] is True
    r = post(client, f"/mailboxes/{IM.name}/messages/{_mid(client)}/invite/answer", {"response": "decline"})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["card"]["state"] == "draft" and d["card"]["to"] == ["ada@example.org"] and d["card"]["subject"] == "Declined: Planning, Q1"
    assert d["card"]["answer"] is True and d["card"]["reply"] is True and "nonce" not in d["card"] and d["nonce"]
    assert d["answer"] == {"response": "decline", "to": "ada@example.org", "title": "Planning, Q1"}
    row = mail_card._get_row(d["card_id"], "erin")
    acc = IM
    msg = mail_card._build(acc, row)
    parsed = email.message_from_bytes(msg.as_bytes(), policy=policy.default)
    cal = [p for p in parsed.walk() if p.get_content_type() == "text/calendar"]
    assert len(cal) == 1 and cal[0].get_param("method") == "REPLY" and "PARTSTAT=DECLINED" in cal[0].get_content()
    assert parsed["To"] == "ada@example.org" and parsed["In-Reply-To"] == "<inv1@example.org>"
    assert parsed.get_body(("plain",)).get_content().strip().startswith("declined")


def test_the_answer_routes_refuse_what_is_not_answerable(client, invited, monkeypatch):
    monkeypatch.setenv("MAIL_INVITE_ANSWERS_ENABLED", "1")
    mid = _mid(client)
    assert post(client, f"/mailboxes/{IM.name}/messages/{mid}/invite/answer", {"response": "maybe"}).json()["error"]["code"] == "mail.invite_bad_response"
    g = post(client, f"/mailboxes/{GM.name}/messages/g:m1/invite/answer", {"response": "accept"})
    assert g.status_code == 409 and g.json()["error"]["code"] == "mail.reply_not_enabled"      # a Gmail-API mailbox that may not send
    plain = next(i["id"] for i in get(client, f"/mailboxes/{IM.name}/messages").json()["items"] if i["subject"] == "Work mail 1")
    n = post(client, f"/mailboxes/{IM.name}/messages/{plain}/invite/answer", {"response": "accept"})
    assert n.status_code == 404 and n.json()["error"]["code"] == "mail.invite_none"


def test_the_answer_route_is_the_persons_own_session(client, invited, monkeypatch):
    monkeypatch.setenv("MAIL_INVITE_ANSWERS_ENABLED", "1")
    mid = _mid(client)
    for tok in ("sbmcp_all", "sbmcp_lan", "sbmcp_x_pi", "sbmcp_bot"):
        r = post(client, f"/mailboxes/{IM.name}/messages/{mid}/invite/answer", {"response": "accept"}, tok)
        assert r.status_code == 403 and r.json()["error"]["code"] == "mail.person_only", tok


# ── the organiser must be who sent the message (or the person confirms) ─────

def test_an_organiser_who_is_not_the_sender_is_refused_until_confirmed():
    data = ics(org="mailto:victim@example.net").encode()
    with pytest.raises(I.ReplyRefused) as e:
        I.reply(data, "accept", [ME], senders=["ada@example.org"])
    assert e.value.code == "mail.invite_organizer_differs" and "victim@example.net" in str(e.value)
    assert I.reply(data, "accept", [ME], senders=["ada@example.org"], organizer_confirmed=True)["to"] == "victim@example.net"
    assert I.reply(data, "accept", [ME], senders=["VICTIM@example.net"])["to"] == "victim@example.net"      # same address, any case
    assert I.reply(data, "accept", [ME])["to"] == "victim@example.net"                                       # no sender given: the pure function as before


def test_over_http_the_other_organiser_asks_and_a_confirmation_goes_through(client, invited, monkeypatch):
    monkeypatch.setenv("MAIL_INVITE_ANSWERS_ENABLED", "1")
    invited.imap.add("INBOX", 61, _invite_mail(subject="Invitation: Other", body=ics(org="mailto:third@example.net")), flags=())
    mid = next(i["id"] for i in get(client, f"/mailboxes/{IM.name}/messages").json()["items"] if i["subject"] == "Invitation: Other")
    url = f"/mailboxes/{IM.name}/messages/{mid}/invite/answer"
    r = post(client, url, {"response": "accept"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "mail.invite_organizer_differs"
    r = post(client, url, {"response": "accept", "organizer_confirmed": True})
    assert r.status_code == 200 and r.json()["card"]["to"] == ["third@example.net"]


def test_a_forged_reply_to_does_not_make_a_stranger_the_organiser(client, invited, monkeypatch):
    monkeypatch.setenv("MAIL_INVITE_ANSWERS_ENABLED", "1")
    m = EmailMessage()
    m["From"], m["To"], m["Subject"], m["Message-ID"] = "Ada Example <ada@example.org>", f"Erin <{ME}>", "Invitation: Forged", "<inv9@example.org>"
    m["Reply-To"], m["Sender"] = "third@example.net", "third@example.net"
    m["Date"] = format_datetime(datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc))
    m.set_content("You are invited.")
    m.add_alternative(ics(org="mailto:third@example.net"), subtype="calendar")
    invited.imap.add("INBOX", 62, m.as_bytes(), flags=())
    mid = next(i["id"] for i in get(client, f"/mailboxes/{IM.name}/messages").json()["items"] if i["subject"] == "Invitation: Forged")
    r = post(client, f"/mailboxes/{IM.name}/messages/{mid}/invite/answer", {"response": "accept"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "mail.invite_organizer_differs"
