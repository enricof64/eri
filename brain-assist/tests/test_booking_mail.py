# SPDX-License-Identifier: MPL-2.0
"""The «booking confirmation» send source (SPEC 952.8, ADR 0012): it must not be usable as a spam relay.

Each test pins one way the feature could be abused, or one promise the owner relies on."""
import asyncio
import dataclasses
import email
import email.policy
from datetime import timedelta
from email.message import EmailMessage

import pytest

from assist import himalaya, mailboxes
from assist.booking import antibot, busy, jobs, mailer, manage, service, settings, store
from assist.errors import ApiError
from booking_fixtures import FakeCalendar, next_monday, paris, setup_owner

BOX = himalaya.Account(name="box", email="erin@example.com", default=True, source="connector", owner="erin")
CLEO_BOX = himalaya.Account(name="cleobox", email="cleo@example.com", source="connector", owner="cleo")
GMAIL = himalaya.Account(name="gmail-abc123", email="erin@gmail.example", source="google", owner="erin")
ERI_OWN = himalaya.Account(name="eri", email="assistant@example.com", source="legacy", owner="erin")


class Rec:
    def __init__(self):
        self.sent = []

    async def run(self, args, *, stdin=None, json_out=True, timeout=0, acc=None):
        if args[:2] == ["message", "send"]:
            self.sent.append((acc.name if acc else "", email.message_from_bytes(stdin, policy=email.policy.default), stdin))
        return ""


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setenv("BOOKING_STORE", str(tmp_path / "booking.sqlite"))
    monkeypatch.setenv("BOOKING_PUBLIC_BASE_URL", "https://book.example.org")
    monkeypatch.setenv("PUSH_STORE", str(tmp_path / "push.json"))
    monkeypatch.setenv("NOTIFY_PREFS_STORE", str(tmp_path / "prefs.json"))
    monkeypatch.setenv("MAIL_AUTOREPLY_ACCOUNT", "eri")
    busy.reset()
    service.reset()
    antibot.reset()
    yield
    busy.reset()
    service.reset()


@pytest.fixture
def rec(monkeypatch):
    r = Rec()
    monkeypatch.setattr(himalaya, "run", r.run)

    async def for_user(u, **_kw):
        return {"erin": [BOX, GMAIL, ERI_OWN], "cleo": [CLEO_BOX]}.get(u, [])
    monkeypatch.setattr(mailboxes, "for_user", for_user)
    return r


def run(c):
    return asyncio.run(c)


def et():
    return service.type_by_slug("erin", "intro")


def book(start, email_="visitor@example.org", **kw):
    kw.setdefault("name", "Visitor One")
    return service.book(et(), start, email=email_, **kw)


# ── opt-in and fixed content ────────────────────────────────────────────────

def test_a_type_without_a_sender_never_mails(fake, rec):
    FakeCalendar(fake)
    mon = next_monday()

    async def go():
        await setup_owner()
        await book(paris(mon, 9))
    run(go())
    assert rec.sent == []


def test_auto_confirmation_goes_to_the_visitor_from_the_chosen_mailbox_with_fixed_text(fake, rec):
    FakeCalendar(fake)
    mon = next_monday()
    nasty = "Dear <b>friend</b>; WIN $$$ at http://spam.example/x"

    async def go():
        await setup_owner(sender="box", location_text="Room 4")
        return await book(paris(mon, 9), name=nasty[:80], note="BUY NOW " + nasty, answers={}, lang="it")
    r = run(go())
    assert len(rec.sent) == 1
    box, msg, raw = rec.sent[0]
    assert box == "box" and msg["From"] == "erin@example.com" and msg["To"] == "visitor@example.org"
    assert not msg["Cc"] and not msg["Bcc"] and msg["Auto-Submitted"] == "auto-replied"
    assert msg["Subject"] == "Prenotazione confermata: Intro call"                        # the visitor's language, the owner's title
    body = msg.get_body(preferencelist=("plain",)).get_content()
    assert f"https://book.example.org/b/m/{r['manage_token']}" in body and "Room 4" in body and "Erin Example" in body
    # nothing the visitor typed is in the mail: check the decoded text parts, never the raw MIME
    # (base64/boundary bytes can contain any short word by chance)
    texts = [p.get_content() for p in msg.walk() if p.get_content_type() in ("text/plain", "text/html")]
    assert texts and body in texts
    for text in ("friend", "WIN", "spam.example", "BUY NOW", "Visitor One"):
        assert all(text not in t for t in texts) and text not in (msg["Subject"] or "")
    ics_part = [p for p in msg.iter_attachments()][0]
    assert ics_part.get_filename() == "booking.ics" and b"BEGIN:VEVENT" in ics_part.get_payload(decode=True)
    assert b"visitor@example.org" not in ics_part.get_payload(decode=True)


def test_a_manual_request_sends_nothing_until_the_owner_decides(fake, rec):
    FakeCalendar(fake)
    mon = next_monday()

    async def go():
        await setup_owner(mode="manual", sender="box")
        a = await book(paris(mon, 9), "a@example.org")
        b = await book(paris(mon, 10), "b@example.org")
        assert rec.sent == []                                                             # an unverified address gets nothing on receipt
        ids = {r["public_id"]: r["id"] for r in store.rows("SELECT id, public_id FROM booking")}
        await service.approve("erin", ids[a["public_id"]])
        await service.decline("erin", ids[b["public_id"]], "sorry")
    run(go())
    subjects = sorted(m["Subject"] for _, m, _ in rec.sent)
    assert subjects == ["Booking confirmed: Intro call", "Booking not accepted: Intro call"]
    assert {m["To"] for _, m, _ in rec.sent} == {"a@example.org", "b@example.org"}


def test_a_visitor_cancel_mails_the_cancellation_once(fake, rec):
    FakeCalendar(fake)
    mon = next_monday()

    async def go():
        await setup_owner(sender="box")
        r = await book(paris(mon, 9))
        await service.visitor_cancel(r["manage_token"])
        return r
    run(go())
    assert [m["Subject"] for _, m, _ in rec.sent] == ["Booking confirmed: Intro call", "Booking cancelled: Intro call"]


def test_one_mail_per_booking_and_kind(fake, rec):
    FakeCalendar(fake)
    mon = next_monday()

    async def go():
        await setup_owner(sender="box")
        await book(paris(mon, 9))
        b = store.one("SELECT * FROM booking")
        for _ in range(3):
            assert (await mailer.send(b, et(), service.profile_of("erin"), "confirmed")) == "skipped:already"
    run(go())
    assert len(rec.sent) == 1


# ── who may be the sender ───────────────────────────────────────────────────

@pytest.mark.parametrize("account", ["cleobox", "gmail-abc123", "nope", "eri-not-mine"])
def test_the_sender_must_be_one_of_the_owners_own_sending_mailboxes(fake, rec, account):
    FakeCalendar(fake)

    async def go():
        await setup_owner()
        with pytest.raises(ApiError) as e:
            await manage.update_type("erin", et()["id"], {"sender_account": account})
        assert e.value.status_code == 422
    run(go())


def test_the_assistants_own_mailbox_can_be_chosen_and_sends_only_this_way(fake, rec):
    FakeCalendar(fake)
    mon = next_monday()

    async def go():
        await setup_owner(sender="eri")
        await book(paris(mon, 9))
        # without the booking proof the assistant's mailbox still refuses an unattended send
        with pytest.raises(himalaya.MailError):
            await himalaya.send_raw(ERI_OWN, _msg("assistant@example.com", "someone@example.org"))
    run(go())
    assert [(n, m["To"]) for n, m, _ in rec.sent] == [("eri", "visitor@example.org")]


def test_a_sender_that_vanished_skips_the_mail_and_not_the_booking(fake, monkeypatch):
    FakeCalendar(fake)
    mon = next_monday()
    r = Rec()
    monkeypatch.setattr(himalaya, "run", r.run)

    async def gone(u, **_kw):
        return []
    monkeypatch.setattr(mailboxes, "for_user", gone)

    async def go():
        await setup_owner()
        store.run("UPDATE event_type SET sender_account='box'")
        return await book(paris(mon, 9))
    assert run(go())["status"] == "confirmed" and r.sent == []
    assert store.one("SELECT COUNT(*) AS n FROM audit WHERE event='mail_skipped_sender_missing'")["n"] == 1


# ── the caps ────────────────────────────────────────────────────────────────

def test_per_recipient_owner_and_global_caps(fake, rec, monkeypatch):
    FakeCalendar(fake)
    mon = next_monday()
    monkeypatch.setenv("BOOKING_MAIL_PER_RECIPIENT_DAY", "2")

    async def go():
        await setup_owner(sender="box")
        for i in range(4):
            await book(paris(mon, 9 + (30 * i) // 60, (30 * i) % 60), "same@example.org")
    run(go())
    assert len(rec.sent) == 2                                                               # the third and fourth were skipped
    assert store.one("SELECT COUNT(*) AS n FROM audit WHERE event='mail_skipped_recipient_cap'")["n"] == 2

    rec.sent.clear()
    monkeypatch.setenv("BOOKING_MAIL_PER_RECIPIENT_DAY", "20")
    monkeypatch.setenv("BOOKING_MAIL_PER_OWNER_DAY", "3")                                   # 2 already used today

    async def go2():
        for i in range(3):
            await book(paris(mon + timedelta(days=1), 9 + (30 * i) // 60, (30 * i) % 60), f"v{i}@example.org")
    run(go2())
    assert len(rec.sent) == 1 and store.one("SELECT COUNT(*) AS n FROM audit WHERE event='mail_skipped_owner_cap'")["n"] == 2

    rec.sent.clear()
    monkeypatch.setenv("BOOKING_MAIL_PER_OWNER_DAY", "500")
    monkeypatch.setenv("BOOKING_MAIL_GLOBAL_DAY", "3")

    async def go3():
        await book(paris(mon + timedelta(days=2), 9), "w@example.org")
    run(go3())
    assert rec.sent == [] and store.one("SELECT COUNT(*) AS n FROM audit WHERE event='mail_skipped_global_cap'")["n"] == 1


def test_switches_and_missing_public_url_stop_the_mail(fake, rec, monkeypatch):
    FakeCalendar(fake)
    mon = next_monday()

    async def go():
        await setup_owner(sender="box")
        monkeypatch.setenv("BOOKING_MAIL", "0")
        await book(paris(mon, 9), "a@example.org")
        monkeypatch.setenv("BOOKING_MAIL", "1")
        monkeypatch.delenv("BOOKING_PUBLIC_BASE_URL")
        await book(paris(mon, 10), "b@example.org")
    run(go())
    assert rec.sent == []


def test_a_failing_mail_never_breaks_the_booking(fake, monkeypatch):
    FakeCalendar(fake)
    mon = next_monday()

    async def boom(args, **kw):
        raise himalaya.MailError("smtp down")
    monkeypatch.setattr(himalaya, "run", boom)

    async def for_user(u, **_kw):
        return [BOX]
    monkeypatch.setattr(mailboxes, "for_user", for_user)

    async def go():
        await setup_owner(sender="box")
        return await book(paris(mon, 9))
    assert run(go())["status"] == "confirmed"
    assert store.one("SELECT ok FROM mail_log")["ok"] == 0 and store.one("SELECT COUNT(*) AS n FROM audit WHERE event='mail_confirmed_failed'")["n"] == 1


def test_after_the_purge_there_is_nobody_to_mail(fake, rec):
    FakeCalendar(fake)
    mon = next_monday()

    async def go():
        await setup_owner(sender="box")
        r = await book(paris(mon, 9))
        b = store.one("SELECT * FROM booking")
        await service.purge_booking(b)
        b = store.one("SELECT * FROM booking")
        return await mailer.send(b, et(), service.profile_of("erin"), "cancelled")
    assert run(go()) == "skipped:purged" and len(rec.sent) == 1


def test_the_mail_log_keeps_no_address(fake, rec):
    FakeCalendar(fake)
    mon = next_monday()

    async def go():
        await setup_owner(sender="box")
        await book(paris(mon, 9), "visitor@example.org")
    run(go())
    dump = " ".join(str(tuple(r)) for r in store.rows("SELECT * FROM mail_log")) + " ".join(str(tuple(r)) for r in store.rows("SELECT * FROM audit"))
    assert "visitor" not in dump and "example.org" not in dump


# ── the transport lock: even a buggy caller cannot send anything else ───────

def _msg(frm, to, **extra):
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = frm, to, "x"
    for k, v in extra.items():
        m[k.replace("_", "-")] = v
    m.set_content("hi")
    return m


def _send(acc, msg, auth):
    return asyncio.run(himalaya.send_raw(acc, msg, authority=auth))


def test_a_booking_proof_sends_to_its_one_recipient_only(rec):
    auth = himalaya.mint_booking_authority("erin", "box", "visitor@example.org")
    _send(BOX, _msg("erin@example.com", "visitor@example.org"), auth)
    assert len(rec.sent) == 1


@pytest.mark.parametrize("name,msg", [
    ("another recipient", _msg("erin@example.com", "victim@example.net")),
    ("two recipients", _msg("erin@example.com", "visitor@example.org, victim@example.net")),
    ("a Cc", _msg("erin@example.com", "visitor@example.org", Cc="victim@example.net")),
    ("a Bcc", _msg("erin@example.com", "visitor@example.org", Bcc="victim@example.net")),
    ("a Reply-To", _msg("erin@example.com", "visitor@example.org", Reply_To="victim@example.net")),
    ("a Resent-To", _msg("erin@example.com", "visitor@example.org", Resent_To="victim@example.net")),
    ("a display-name trick", _msg("erin@example.com", '"visitor@example.org" <victim@example.net>')),
])
def test_the_transport_refuses_anything_but_the_sealed_recipient(rec, name, msg):
    auth = himalaya.mint_booking_authority("erin", "box", "visitor@example.org")
    with pytest.raises(himalaya.MailError):
        _send(BOX, msg, auth)
    assert rec.sent == [], name


def test_a_booking_proof_is_bound_to_its_mailbox_person_and_seal(rec):
    msg = _msg("erin@example.com", "visitor@example.org")
    good = himalaya.mint_booking_authority("erin", "box", "visitor@example.org")
    with pytest.raises(himalaya.MailError):
        _send(ERI_OWN, msg, good)                                                         # another mailbox
    with pytest.raises(himalaya.MailError):
        _send(CLEO_BOX, msg, himalaya.mint_booking_authority("erin", "cleobox", "visitor@example.org"))   # a mailbox of another person
    with pytest.raises(himalaya.MailError):
        _send(BOX, msg, dataclasses.replace(good, to="victim@example.net"))               # a forged recipient: the seal no longer matches
    with pytest.raises(himalaya.MailError):
        _send(BOX, msg, dataclasses.replace(good, person="cleo"))
    with pytest.raises(himalaya.MailError):
        _send(GMAIL, msg, himalaya.mint_booking_authority("erin", "gmail-abc123", "visitor@example.org"))   # read-only Gmail
    with pytest.raises(himalaya.MailError):
        himalaya.mint_booking_authority("erin", "box", "a@example.org, b@example.org")    # a list can not even be sealed
    with pytest.raises(himalaya.MailError):
        himalaya.mint_booking_authority("erin", "box", "not an address")
    assert rec.sent == []


def test_a_booking_proof_opens_no_other_door(rec):
    auth = himalaya.mint_booking_authority("erin", "box", "visitor@example.org")
    assert not himalaya._authorised(BOX, auth)                                            # cards and drafts refuse it
    with pytest.raises(himalaya.MailError):
        asyncio.run(himalaya.save_draft(BOX, _msg("erin@example.com", "visitor@example.org"), auth))
    # and a person's click proof is still not accepted as a booking one
    card = himalaya.mint_authority("erin", "box", "card")
    assert not himalaya._booking_authorised(BOX, card, _msg("erin@example.com", "visitor@example.org"))


def test_the_mailer_takes_no_address_from_its_caller():
    import inspect
    params = set(inspect.signature(mailer.send).parameters)
    assert params == {"b", "et", "profile", "kind"}                                       # the recipient is read from the stored booking


def test_senders_are_looked_up_with_their_imap_twins(fake, monkeypatch):
    """A Gmail address linked twice is listed once, as the read-only Google entry, unless the caller asks for the twins: the IMAP
    account of the same address is the one that can send."""
    FakeCalendar(fake)
    mon = next_monday()
    seen = []

    async def for_user(u, **kw):
        seen.append(kw)
        return [BOX]
    monkeypatch.setattr(mailboxes, "for_user", for_user)
    monkeypatch.setattr(himalaya, "run", Rec().run)

    async def go():
        await setup_owner()
        await manage.update_type("erin", et()["id"], {"sender_account": "box"})
        await manage.options("erin")
        await book(paris(mon, 9))
    run(go())
    assert len(seen) >= 3 and all(kw.get("twins") is True for kw in seen)
