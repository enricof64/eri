# SPDX-License-Identifier: MPL-2.0
"""ERI Mail M5, «write and send for real» on the Python side (docs/dev/eri-mail-send-contract.md, SPEC §941.7).

Gmail API sending through the composer card (the person's click), the dedicated `ERI_MAIL_SEND` kill switch, send later with a
durable scheduler, drafts synced to Gmail, identities and signatures, bulk organise. Fakes only: a stateful fake Gmail over
`httpx.MockTransport`, a fake clock, invented people and addresses; nothing is read from or sent to a real mailbox.
The numbers in the test names are the golden fixtures of §6 of the contract."""
import asyncio
import base64
import json
import logging
import re
import time
from email import message_from_bytes

import httpx
import pytest

from assist import gmail_api, gmail_errors, gmail_token, himalaya, mail_card, mail_outbox, mailboxes
from assist.mailclient import settings as cfg
from assist.mailclient.send import factory as senders
from assist.mailclient.send import gmail as send_gmail
from assist.mailclient.write import actions as W
from conftest import bearer
from test_mail_card import _card, _fields, _sess, _wait, env, ERIN_BOX  # noqa: F401  (fixtures + helpers)
from test_mail_store import keyfile

REAL_CFG_GET, REAL_CFG_PUT = cfg.get, cfg.put          # the `gm` fixture replaces `cfg.get`; one test needs the real module

GBOX = himalaya.Account(name="gmail-g1", email="erin.test@example.com", source="google", ref="g1", owner="erin")
CANARY_ADDR = "canary.person@example.net"
CANARY_SUBJECT = "Canary subject 7731"


def run(c):
    return asyncio.run(c)


class FakeGmail:
    """A tiny Gmail: send, find-in-sent, drafts. Scripted answers are consumed first; every request is recorded."""

    def __init__(self):
        self.log, self.script, self.index, self.drafts, self.n = [], [], set(), {}, 0
        self.leaves_on_500 = True                 # a 5xx after the body went out may or may not have delivered

    def posts(self):
        return [x for x in self.log if x[0] == "POST" and x[1] == "/messages/send"]

    def raws(self):
        return [message_from_bytes(base64.urlsafe_b64decode(x[2]["raw"])) for x in self.posts()]

    def __call__(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path.split("/users/me", 1)[1]
        body = json.loads(req.content) if req.content else None
        self.log.append((req.method, path, body, dict(req.url.params)))
        if self.script and path != "/messages" :
            status, payload, headers = self.script.pop(0)
            if path == "/messages/send" and status >= 500 and self.leaves_on_500:
                self._index(body)
            return httpx.Response(status, json=payload, headers=headers)
        if req.method == "POST" and path == "/messages/send":
            self._index(body)
            self.n += 1
            return httpx.Response(200, json={"id": f"m{self.n}", "threadId": body.get("threadId") or f"t{self.n}"})
        if req.method == "GET" and path == "/messages":
            q = req.url.params.get("q", "")
            mid = re.search(r"rfc822msgid:(\S+)", q).group(1)
            return httpx.Response(200, json={"messages": [{"id": "x"}]} if mid in self.index else {})
        if path == "/drafts" and req.method == "POST":
            self.n += 1
            self.drafts[f"d{self.n}"] = body
            return httpx.Response(200, json={"id": f"d{self.n}"})
        m = re.match(r"^/drafts/([A-Za-z0-9_-]+)$", path)
        if m and req.method == "PUT":
            if m.group(1) not in self.drafts:
                return httpx.Response(404, json={})
            self.drafts[m.group(1)] = body
            return httpx.Response(200, json={"id": m.group(1)})
        if m and req.method == "DELETE":
            self.drafts.pop(m.group(1), None)
            return httpx.Response(204)
        raise AssertionError(f"unexpected request {req.method} {path}")

    def _index(self, body):
        msg = message_from_bytes(base64.urlsafe_b64decode(body["raw"]))
        self.index.add(msg["Message-ID"])


@pytest.fixture
def gm(env, monkeypatch):  # noqa: F811
    """The person has a Gmail mailbox that may send: operator released, her own switch on, the kill switch live."""
    fake = FakeGmail()
    uses, T = [], {"now": 1_900_000_000.0}
    tokfail = {"exc": None}
    SET = {"mode": None, "write_enabled": False, "send_enabled": True, "signature": "", "aliases": ["alias.erin@example.com"],
           "undo_s": 10, "limits": dict(cfg.DEFAULT_LIMITS)}

    async def tok(user, account, fresh=False, use="read"):
        uses.append((use, fresh))
        if tokfail["exc"] is not None:
            raise tokfail["exc"]
        return f"tok-{use}-{len(uses)}"

    async def boxes(u, **_kw):
        return [GBOX] if u == "erin" else []
    monkeypatch.setattr(gmail_token, "fetch_token", tok)
    monkeypatch.setattr(gmail_api, "http_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(fake)))
    monkeypatch.setattr(mailboxes, "for_user", boxes)
    monkeypatch.setattr(cfg, "get", lambda user, mailbox: dict(SET))
    monkeypatch.setattr(mail_outbox, "start_scheduler", lambda: None)             # the tests drive `tick` themselves
    monkeypatch.setenv("MAIL_CLIENT_WRITES", "1")
    monkeypatch.setenv("ERI_MAIL_SEND", "live")
    monkeypatch.setenv("MAIL_CARD_WINDOW_S", "0.05")
    fake.uses, fake.T, fake.set, fake.tokfail = uses, T, SET, tokfail
    return fake


def _gcard(**kw):
    kw.setdefault("to", ("mario@example.com",))
    c = mail_card.create("erin", "c1", GBOX, list(kw["to"]), kw.get("subject", "Cena"), kw.get("body", "Ci vediamo sabato."),
                         in_reply_to=kw.get("irt", ""), refs=kw.get("refs", ""), thread_id=kw.get("thread", ""))
    return c


def _send(client, card, mode="now", tok="sbmcp_erin", nonce=None, when=None, **kw):
    body = {"nonce": nonce or card["nonce"], "mode": mode, "account": "", "fields": _fields(card, **kw)}
    if when:
        body["when"] = when
    return client.post(f"/v1/mail/cards/{card['id']}/send", headers=bearer(tok), json=body)


def _view(client, card):
    return client.get(f"/v1/mail/cards/{card['id']}", headers=bearer("sbmcp_erin")).json()["card"]


def _tick(gm, secs=0.0):
    gm.T["now"] += secs
    return run(mail_outbox.tick(gm.T["now"]))


@pytest.fixture
def clock(gm, monkeypatch):
    monkeypatch.setattr(mail_card, "_clock", lambda: gm.T["now"])
    return gm


# ── fixture 1: the happy path ───────────────────────────────────────────────

def test_1_gmail_send_builds_the_message_keeps_the_thread_and_uses_a_send_token(client, gm):
    card = _gcard(irt="<orig.1@example.org>", refs="<orig.0@example.org>", thread="t-77")
    assert _send(client, card).status_code == 200
    v = _wait(client, card, "sent")
    assert "erin.test@example.com" in v["result"]
    (post,) = gm.posts()
    assert post[2]["threadId"] == "t-77"
    raw = gm.raws()[0]
    assert re.fullmatch(r"<eri\.[0-9a-f]{28}@example\.com>", raw["Message-ID"])
    assert raw["In-Reply-To"] == "<orig.1@example.org>" and "<orig.0@example.org>" in raw["References"]
    assert raw["To"] == "mario@example.com" and raw["From"] == "erin.test@example.com"
    assert ("send", False) in gm.uses and all(u in ("send", "read") for u, _ in gm.uses)


def test_the_message_id_is_stable_per_attempt_new_for_the_next_one_and_opaque():
    from assist.mailclient.send import message_id_for
    x, y, z = message_id_for(GBOX, "mc_1", 1), message_id_for(GBOX, "mc_1", 1), message_id_for(GBOX, "mc_1", 2)
    assert x == y and x != z and "erin" not in x and "mc_1" not in x
    assert re.fullmatch(r"<eri\.[0-9a-f]{28}@example\.com>", x)


# ── fixture 2: 401 once, then ok; 401 twice = needs reauth ──────────────────

def test_2_a_401_refreshes_the_token_once_and_a_second_401_is_needs_reauth(client, gm):
    gm.script = [(401, {"error": {"status": "UNAUTHENTICATED"}}, {})]
    card = _gcard()
    _send(client, card)
    _wait(client, card, "sent")
    assert [f for _u, f in gm.uses if _u == "send"] == [False, True] and len(gm.posts()) == 2
    gm.script = [(401, {}, {}), (401, {}, {})]
    gm.log.clear()
    card2 = _gcard(subject="Altro")
    _send(client, card2)
    v = _wait(client, card2, "failed")
    assert "reconnect" in v["result"] and len(gm.posts()) == 2 and "retry_at" not in v        # nothing else was called


# ── fixture 3: 429 with Retry-After, then the automatic retry ───────────────

def test_3_a_429_is_retried_by_the_scheduler_after_the_wait_not_before(client, gm, clock):
    gm.script = [(429, {"error": {"status": "RESOURCE_EXHAUSTED"}}, {"Retry-After": "120"})]
    card = _gcard()
    _send(client, card)
    v = _wait(client, card, "failed")
    assert v["retry_at"] == int(gm.T["now"]) + 120                 # Retry-After wins over the 60 s first back-off
    assert "tried again" in v["result"]
    _tick(gm, 10)                                              # too early: nothing goes out
    assert len(gm.posts()) == 1
    out = _tick(gm, 400)
    assert out["retried"] == 1 and len(gm.posts()) == 2
    assert _view(client, card)["state"] == "sent"
    assert gm.raws()[0]["Message-ID"] != gm.raws()[1]["Message-ID"]          # a refused send is a new attempt


def test_a_busy_provider_stops_being_retried_after_five_tries(client, gm, clock):
    gm.script = [(429, {}, {})] * 6
    card = _gcard()
    _send(client, card)
    _wait(client, card, "failed")
    for _ in range(8):
        _tick(gm, 4000)
    v = _view(client, card)
    assert v["state"] == "failed" and "retry_at" not in v and len(gm.posts()) == 5


# ── fixture 4: 5xx after the body = unknown, resolved by the sent index ─────

def test_4a_unknown_is_not_looked_up_before_the_settle_time_then_the_same_attempt_is_retried_once(client, gm, clock):
    gm.leaves_on_500 = False                                   # it did NOT leave
    gm.script = [(503, {}, {})]
    card = _gcard()
    _send(client, card)
    v = _wait(client, card, "unknown")
    assert "Sent folder" in v["result"]
    t0 = gm.T["now"]
    _tick(gm, 5)
    assert [x for x in gm.log if x[0] == "GET"] == []          # too early: an early «not found» would prove nothing
    out = _tick(gm, 120)
    assert out["resolved"] == 1 and len(gm.posts()) == 2 and _view(client, card)["state"] == "sent"
    assert gm.raws()[0]["Message-ID"] == gm.raws()[1]["Message-ID"]          # the SAME attempt: same id
    assert gm.T["now"] > t0


def test_4b_unknown_that_did_leave_becomes_sent_without_a_second_post(client, gm, clock):
    gm.leaves_on_500 = True
    gm.script = [(500, {}, {})]
    card = _gcard()
    _send(client, card)
    _wait(client, card, "unknown")
    _tick(gm, 120)
    assert _view(client, card)["state"] == "sent" and len(gm.posts()) == 1


def test_unknown_that_cannot_be_resolved_stays_unknown_and_is_looked_at_every_ten_minutes(client, gm, clock, monkeypatch):
    gm.script = [(503, {}, {})]
    card = _gcard()
    _send(client, card)
    _wait(client, card, "unknown")

    async def cannot(self, acc, mid):
        return None
    monkeypatch.setattr(send_gmail.GmailSender, "find_sent", cannot)
    _tick(gm, 120)
    v = _view(client, card)
    assert v["state"] == "unknown" and v["retry_at"] >= gm.T["now"] + 599 and len(gm.posts()) == 1
    assert _tick(gm, 30)["resolved"] == 0                      # not again before the ten minutes


def test_a_lease_that_ran_out_makes_the_dispatch_unknown(client, gm, clock):
    card = _gcard()
    c = mail_card._db()
    try:
        c.execute("UPDATE mail_cards SET state='dispatching', attempt=1, lease_until=? WHERE id=?", (gm.T["now"] - 1, card["id"]))
    finally:
        c.close()
    assert _tick(gm)["expired"] == 1 and _view(client, card)["state"] == "unknown"


# ── fixture 5: the token is revoked between the click and the send ──────────

def test_5_a_token_that_cannot_be_had_fails_the_card_with_no_post(client, gm):
    gm.tokfail["exc"] = gmail_errors.NeedsReauth("revoked")
    card = _gcard()
    _send(client, card)
    v = _wait(client, card, "failed")
    assert gm.posts() == [] and "reconnect" in v["result"]


# ── fixture 6: a double click is one send ───────────────────────────────────

def test_6_two_clicks_are_one_post(client, gm):
    card = _gcard()
    a, b = _send(client, card), _send(client, card)
    assert a.json()["card"]["attempt"] == b.json()["card"]["attempt"] == 1
    _wait(client, card, "sent")
    assert _send(client, card).json()["card"]["state"] == "sent"
    time.sleep(0.3)
    assert len(gm.posts()) == 1


# ── fixture 7: a crash between the claim and the provider call ──────────────

def test_7_a_dispatch_interrupted_by_a_restart_is_unknown_then_resolved_by_find_sent(client, gm, clock):
    card = _gcard()
    c = mail_card._db()
    try:
        c.execute("UPDATE mail_cards SET state='dispatching', attempt=1, lease_until=? WHERE id=?", (gm.T["now"] + 600, card["id"]))
    finally:
        c.close()
    assert mail_card.recover() >= 1 and _view(client, card)["state"] == "unknown"
    _tick(gm, 120)                                              # not in the sent index: the same attempt goes out once
    assert len(gm.posts()) == 1 and _view(client, card)["state"] == "sent"


# ── fixture 8: undo ─────────────────────────────────────────────────────────

def test_8_undo_inside_the_window_sends_nothing_and_after_it_is_refused(client, gm, monkeypatch):
    monkeypatch.setenv("MAIL_CARD_WINDOW_S", "1.0")
    card = _gcard()
    _send(client, card)
    r = client.post(f"/v1/mail/cards/{card['id']}/undo", headers=bearer("sbmcp_erin"), json={"nonce": card["nonce"]}).json()["card"]
    assert r["state"] == "undone" and "undo_refused" not in r
    time.sleep(1.3)
    assert gm.posts() == []
    monkeypatch.setenv("MAIL_CARD_WINDOW_S", "0.05")
    _send(client, card)
    _wait(client, card, "sent")
    late = client.post(f"/v1/mail/cards/{card['id']}/undo", headers=bearer("sbmcp_erin"), json={"nonce": card["nonce"]}).json()["card"]
    assert "cannot be recalled" in late["undo_refused"] and len(gm.posts()) == 1


def test_the_undo_window_is_the_mailboxs_own_setting_clamped(client, gm, monkeypatch):
    monkeypatch.delenv("MAIL_CARD_WINDOW_S")
    card = _gcard()
    assert mail_card.window_s("erin", "gmail-g1") == 10.0
    gm.set["undo_s"] = 22
    assert mail_card.window_s("erin", "gmail-g1") == 22.0
    assert cfg.clean_undo(1) == 5 and cfg.clean_undo(99) == 30 and cfg.clean_undo("x") == 10
    assert _send(client, card).json()["card"]["window_s"] == 22.0


# ── fixture 9: send later, durable ──────────────────────────────────────────

def test_9_a_scheduled_send_waits_for_its_time_is_sent_once_by_two_workers_and_survives_a_restart(client, gm, clock):
    card = _gcard()
    due = gm.T["now"] + 3600
    r = _send(client, card, mode="later", when={"at": due, "tz": "Europe/Paris"})
    v = r.json()["card"]
    assert r.status_code == 200 and v["state"] == "scheduled" and v["due_utc"] == int(due) and v["tz"] == "Europe/Paris"
    assert _send(client, card, mode="later", when={"at": due + 5}).json()["card"]["due_utc"] == int(due)      # the same schedule, once
    assert mail_card.recover() == 0 and _view(client, card)["state"] == "scheduled"                          # a restart keeps it
    assert _tick(gm, 600)["sent_due"] == 0 and gm.posts() == []
    gm.T["now"] = due + 1

    async def two():
        return await asyncio.gather(mail_outbox.tick(gm.T["now"]), mail_outbox.tick(gm.T["now"]))
    a, b = run(two())
    assert a["sent_due"] + b["sent_due"] == 1 and len(gm.posts()) == 1
    assert _view(client, card)["state"] == "sent"


def test_9_cancel_before_the_time_sends_nothing_and_the_card_is_editable(client, gm, clock):
    card = _gcard()
    _send(client, card, mode="later", when={"at": gm.T["now"] + 600})
    r = client.post(f"/v1/mail/cards/{card['id']}/cancel", headers=bearer("sbmcp_erin"), json={"nonce": card["nonce"]}).json()["card"]
    assert r["state"] == "draft" and "due_utc" not in r
    _tick(gm, 1200)
    assert gm.posts() == []
    late = client.post(f"/v1/mail/cards/{card['id']}/cancel", headers=bearer("sbmcp_erin"), json={"nonce": card["nonce"]}).json()["card"]
    assert "cancel_refused" in late


def test_9_presets_are_resolved_in_the_persons_zone_across_the_clock_change(gm):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    paris = ZoneInfo("Europe/Paris")
    sat = datetime(2027, 3, 27, 12, 0, tzinfo=paris).timestamp()                 # the night after, 02:00 -> 03:00
    due, tz = mail_outbox.resolve_when({"preset": "tomorrow", "tz": "Europe/Paris"}, sat)
    assert datetime.fromtimestamp(due, paris).strftime("%Y-%m-%d %H:%M %z") == "2027-03-28 08:00 +0200"
    assert datetime.fromtimestamp(due, ZoneInfo("UTC")).hour == 6
    # a wall time that does not exist shifts forward; an ambiguous one takes the first occurrence
    gap = mail_outbox._local(paris, datetime(2027, 3, 28, 2, 30))
    assert datetime.fromtimestamp(gap, paris).strftime("%H:%M %z") == "03:30 +0200"
    amb = mail_outbox._local(paris, datetime(2027, 10, 31, 2, 30))
    assert datetime.fromtimestamp(amb, ZoneInfo("UTC")).strftime("%H:%M") == "00:30"      # +02:00, the first 02:30
    weekend, _ = mail_outbox.resolve_when({"preset": "weekend", "tz": "UTC"}, 1_900_000_000.0)
    assert datetime.fromtimestamp(weekend, ZoneInfo("UTC")).weekday() == 5


def test_send_later_bounds(client, gm, clock):
    card = _gcard()
    assert _send(client, card, mode="later", when={"at": gm.T["now"] - 5}).status_code == 422
    assert _send(client, card, mode="later", when={"at": gm.T["now"] + 400 * 86400}).status_code == 422
    assert _send(client, card, mode="later", when={"preset": "someday"}).status_code == 422
    assert _send(client, card, mode="later", when={"at": gm.T["now"] + 60, "tz": "Mars/Base"}).status_code == 422
    assert _send(client, card, mode="later").status_code == 422
    assert gm.posts() == []


def test_at_most_fifty_messages_wait_per_person(client, gm, clock, monkeypatch):
    monkeypatch.setenv("MAIL_CARD_SENDS_PER_MIN", "500")
    monkeypatch.setenv("MAIL_CARD_SENDS_PER_DAY", "500")
    codes = []
    for i in range(52):
        card = _gcard(subject=f"S{i}")
        codes.append(_send(client, card, mode="later", when={"at": gm.T["now"] + 600}).status_code)
    assert codes.count(200) == 50 and codes[-1] == 429


# ── fixture 10: identities and the person's own switches ────────────────────

def test_10_an_alias_the_person_did_not_list_is_refused_and_a_listed_one_is_the_from(client, gm):
    card = _gcard()
    r = _send(client, card, **{"from": "boss@example.com"})
    assert r.status_code == 422 and "send-as" in r.text
    assert gm.posts() == []
    assert _send(client, card, **{"from": "alias.erin@example.com"}).status_code == 200
    _wait(client, card, "sent")
    assert gm.raws()[0]["From"] == "alias.erin@example.com"


def test_10_the_identity_the_compose_prefilled_survives_a_send_that_does_not_name_one(client, gm):
    c = mail_card.create("erin", "c1", GBOX, ["mario@example.com"], "Cena", "Ci vediamo sabato.", from_addr="alias.erin@example.com")
    assert _view(client, c)["from"] == "alias.erin@example.com"
    assert _send(client, c).status_code == 200                                  # the web card never sends `from`
    _wait(client, c, "sent")
    assert gm.raws()[0]["From"] == "alias.erin@example.com"
    c2 = mail_card.create("erin", "c2", GBOX, ["mario@example.com"], "Cena", "Ci vediamo sabato.", from_addr="gone@example.com")
    assert _send(client, c2).status_code == 200                                 # an identity the mailbox no longer lists falls back, no error
    _wait(client, c2, "sent")
    assert gm.raws()[-1]["From"] != "gone@example.com"
    c3 = mail_card.create("erin", "c3", GBOX, ["mario@example.com"], "Cena", "Ci vediamo sabato.", from_addr="alias.erin@example.com")
    assert _send(client, c3, **{"from": ""}).status_code == 200                 # naming the mailbox's own address on purpose wins
    _wait(client, c3, "sent")
    assert gm.raws()[-1]["From"] != "alias.erin@example.com"


def test_10_write_enabled_never_grants_sending(client, gm):
    gm.set.update(send_enabled=False, write_enabled=True)
    card = _gcard()
    r = _send(client, card)
    assert r.status_code == 403 and gm.posts() == [] and gm.uses == []        # not even a token was asked for
    gm.set.update(send_enabled=True, write_enabled=False)
    assert _send(client, card).status_code == 200                              # and «send» does not need «organise»


def test_10_the_operator_release_is_needed_too(client, gm, monkeypatch):
    monkeypatch.delenv("MAIL_CLIENT_WRITES")
    card = _gcard()
    assert _send(client, card).status_code == 403 and gm.posts() == []


def test_the_gmail_mailbox_hides_its_imap_twin_of_the_same_address(client, gm, monkeypatch):
    twin = himalaya.Account(name="erin-imap", email="Erin.Test@Example.com", source="connector", owner="erin")

    async def both(u, **_kw):
        return [GBOX, twin, ERIN_BOX]
    monkeypatch.setattr(mailboxes, "for_user", both)
    names = [a.name for a in run(mail_card.person_boxes("erin"))]
    assert "gmail-g1" in names and "erin-imap" not in names and "box" in names


def test_the_signature_is_in_the_text_the_person_sees_and_compose_needs_the_send_switch(gm):
    from types import SimpleNamespace
    from assist.mailclient import compose as C
    box = SimpleNamespace(acc=GBOX, supported=True, is_agent=False, id="gmail-g1")
    gm.set["signature"] = "Erin\nEsempio SRL"
    out = run(C.build("erin", box, "new", None, prefill_body="Ciao Mario,"))
    assert out["card"]["body"] == "Ciao Mario,\n\n-- \nErin\nEsempio SRL"        # above any quote, never added at send time
    assert cfg.clean_signature("Erin\x00\r\nEsempio SRL") == "Erin\nEsempio SRL"
    gm.set["send_enabled"] = False
    with pytest.raises(C.ComposeError) as e:
        run(C.build("erin", box, "new", None))
    assert e.value.code == "mail.reply_not_enabled"


# ── the kill switch ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("mode", ["off", "OFF", "nope", ""])
def test_kill_switch_off_unknown_or_unset_stops_every_gmail_entry_point(client, gm, monkeypatch, mode):
    monkeypatch.setenv("ERI_MAIL_SEND", mode)
    card = _gcard()
    for m, when in (("now", None), ("later", {"at": gm.T["now"] + 600}), ("draft", None)):
        r = _send(client, card, mode=m, when=when)
        assert r.status_code == 403 and "ERI_MAIL_SEND" in json.dumps(r.json()), (m, r.text)
    assert gm.log == [] and gm.uses == []


def test_kill_switch_flipped_inside_the_undo_window_holds_the_send(client, gm, monkeypatch):
    monkeypatch.setenv("MAIL_CARD_WINDOW_S", "0.5")
    card = _gcard()
    _send(client, card)
    monkeypatch.setenv("ERI_MAIL_SEND", "off")
    v = _wait(client, card, "draft")
    assert "switched off" in v["result"] and gm.posts() == [] and gm.uses == []


def test_kill_switch_holds_a_due_scheduled_send_until_it_is_switched_on(client, gm, clock, monkeypatch):
    card = _gcard()
    _send(client, card, mode="later", when={"at": gm.T["now"] + 60})
    monkeypatch.setenv("ERI_MAIL_SEND", "off")
    assert _tick(gm, 3600)["sent_due"] == 0 and gm.posts() == [] and _view(client, card)["state"] == "scheduled"
    monkeypatch.setenv("ERI_MAIL_SEND", "live")
    assert _tick(gm, 1)["sent_due"] == 1 and len(gm.posts()) == 1


def test_kill_switch_holds_a_scheduled_send_that_was_already_claimed(client, gm, clock, monkeypatch):
    card = _gcard()
    _send(client, card, mode="later", when={"at": gm.T["now"] + 60})
    gm.T["now"] += 120
    attempt = mail_outbox._claim(card["id"], "scheduled", gm.T["now"])
    monkeypatch.setenv("ERI_MAIL_SEND", "off")
    assert run(mail_card.dispatch(card["id"], attempt)) == "scheduled" and gm.posts() == []


def test_kill_switch_stops_the_sender_itself_and_the_drafts(gm, monkeypatch):
    monkeypatch.setenv("ERI_MAIL_SEND", "off")
    auth = himalaya.mint_authority("erin", GBOX.name, "card")
    msg = himalaya.build_message(GBOX, ["mario@example.com"], "x", "y")
    with pytest.raises(send_gmail.SendError) as e:
        run(send_gmail.GmailSender("erin", "g1").send(GBOX, msg, authority=auth))
    assert e.value.code == "mail.send_off" and e.value.outcome == "not_sent"
    with pytest.raises(send_gmail.SendError):
        run(senders.drafts_for("erin", GBOX).upsert(GBOX, msg, authority=auth))
    assert gm.log == [] and gm.uses == []


def test_kill_switch_stops_the_himalaya_path_for_a_person_mailbox_and_dry_run_sends_nothing(client, env, monkeypatch):  # noqa: F811
    monkeypatch.setenv("ERI_MAIL_SEND", "off")
    card = _card()
    r = _send(client, card)
    assert r.status_code == 403 and env.sends() == []
    acc = ERIN_BOX
    msg = himalaya.build_message(acc, ["mario@example.com"], "x", "y")
    with pytest.raises(himalaya.MailError):
        run(himalaya.send_raw(acc, msg, authority=himalaya.mint_authority("erin", acc.name, "card")))
    monkeypatch.setenv("ERI_MAIL_SEND", "dry_run")
    run(himalaya.send_raw(acc, msg, authority=himalaya.mint_authority("erin", acc.name, "card")))
    assert env.sends() == []


def test_dry_run_runs_everything_but_the_provider_call(client, gm, monkeypatch):
    monkeypatch.setenv("ERI_MAIL_SEND", "dry_run")
    card = _gcard()
    _send(client, card)
    v = _wait(client, card, "sent")
    assert v["result"] == "dry_run" and gm.posts() == [] and gm.uses == []


def test_unset_keeps_the_imap_cards_working_as_before(client, env, monkeypatch):  # noqa: F811
    monkeypatch.delenv("ERI_MAIL_SEND", raising=False)
    card = _card()
    _send(client, card)
    _wait(client, card, "sent")
    assert len(env.sends()) == 1


def test_the_send_status_route_reports_the_switch(client, gm, monkeypatch):
    monkeypatch.delenv("ERI_MAIL_SEND")
    r = client.get("/v1/mail/send-status", headers=bearer("sbmcp_erin")).json()
    assert r == {"mode": "live", "gmail_mode": "off"}


# ── agents only propose; a person approves ──────────────────────────────────

@pytest.mark.parametrize("tok", ["sbmcp_x_pi", "sbmcp_x_hermes", "sbmcp_x_mcp-erin", "sbmcp_all", "sbmcp_lan", "sbmcp_x_app-erin-eri-cli-terminal"])
def test_a_token_an_agent_holds_cannot_send_schedule_cancel_or_discard(client, gm, tok):
    card = _gcard()
    for path, body in ((f"/v1/mail/cards/{card['id']}/send", {"nonce": card["nonce"], "mode": "later", "when": {"at": time.time() + 600},
                                                             "fields": _fields(card)}),
                       (f"/v1/mail/cards/{card['id']}/send", {"nonce": card["nonce"], "mode": "now", "fields": _fields(card)}),
                       (f"/v1/mail/cards/{card['id']}/cancel", {"nonce": card["nonce"]}),
                       (f"/v1/mail/cards/{card['id']}/discard", {"nonce": card["nonce"]})):
        assert client.post(path, headers=bearer(tok), json=body).status_code == 403
    assert gm.log == [] and _view(client, card)["state"] == "draft"


def test_the_agent_tool_can_only_leave_a_draft_card(gm):
    import inspect
    from assist.tools import mail as tool
    src = inspect.getsource(tool)
    for forbidden in ("mail_card.send(", "mail_card.dispatch(", "mail_card._schedule", "mail_outbox", "mint_authority"):
        assert forbidden not in src
    assert _gcard()["state"] == "draft"


def test_the_nonce_is_needed_for_every_state_change(client, gm):
    card = _gcard()
    for path in ("send", "cancel", "discard", "undo"):
        body = {"nonce": "x" * 16}
        if path == "send":
            body.update(mode="later", when={"at": time.time() + 600}, fields=_fields(card))
        assert client.post(f"/v1/mail/cards/{card['id']}/{path}", headers=bearer("sbmcp_erin"), json=body).status_code == 403
    assert gm.log == []


# ── the sender's own allow-list ─────────────────────────────────────────────

def test_the_sender_refuses_a_missing_or_foreign_proof_and_other_mailbox_kinds(gm):
    msg = himalaya.build_message(GBOX, ["mario@example.com"], "x", "y")
    s = send_gmail.GmailSender("erin", "g1")
    for bad in (None, himalaya.mint_authority("erin", "other-box", "card"), himalaya.mint_authority("frank", GBOX.name, "card")):
        with pytest.raises(send_gmail.SendError) as e:
            run(s.send(GBOX, msg, authority=bad))
        assert e.value.code == "mail.person_only"
    with pytest.raises(send_gmail.SendError):
        run(s.send(ERIN_BOX, msg, authority=himalaya.mint_authority("erin", ERIN_BOX.name, "card")))
    assert gm.log == []


def test_the_sender_only_ever_calls_two_endpoints(client, gm):
    card = _gcard()
    _send(client, card)
    _wait(client, card, "sent")
    run(send_gmail.GmailSender("erin", "g1").find_sent(GBOX, gm.raws()[0]["Message-ID"]))
    assert {(m, p) for m, p, _b, _q in gm.log} <= {("POST", "/messages/send"), ("GET", "/messages")}


def test_a_message_over_25_mib_is_not_sent(gm):
    msg = himalaya.build_message(GBOX, ["mario@example.com"], "x", "y", files=[("a.bin", b"\x00" * (26 * 1024 * 1024))])
    with pytest.raises(send_gmail.SendError) as e:
        run(send_gmail.GmailSender("erin", "g1").send(GBOX, msg, authority=himalaya.mint_authority("erin", GBOX.name, "card")))
    assert e.value.code == "mail.too_large" and gm.log == []


# ── drafts ──────────────────────────────────────────────────────────────────

def test_drafts_are_created_replaced_recreated_and_removed_after_the_send(client, gm):
    card = _gcard()
    v = _send(client, card, mode="draft").json()["card"]
    assert v["draft_synced"] and v["draft_rev"] == 1 and len(gm.drafts) == 1 and ("compose", False) in gm.uses
    v = _send(client, card, mode="draft", body="Una versione nuova").json()["card"]
    assert v["draft_rev"] == 2 and [m for m, p, *_ in gm.log if p.startswith("/drafts/") and m == "PUT"] == ["PUT"]
    did = next(iter(gm.drafts))
    gm.drafts.clear()                                          # deleted elsewhere: the next save makes a new copy
    v = _send(client, card, mode="draft", body="Ancora un'altra").json()["card"]
    assert v["draft_rev"] == 3 and len(gm.drafts) == 1 and did not in gm.drafts
    _send(client, card, body="Ancora un'altra")
    _wait(client, card, "sent")
    assert gm.drafts == {}                                     # the provider copy goes AFTER the provider confirmed the send


def test_a_stale_revision_is_a_conflict_and_a_failed_sync_keeps_the_local_text(client, gm):
    card = _gcard()
    _send(client, card, mode="draft")
    r = _send(client, card, mode="draft", rev=0, body="vecchio")
    assert r.status_code == 409
    gm.script = [(503, {}, {})]
    r = _send(client, card, mode="draft", body="Testo che non si perde")
    assert r.status_code == 502
    assert _view(client, card)["body"] == card["body"]                # a failed provider sync wrote nothing local
    assert _send(client, card, mode="draft", body="Testo che non si perde").status_code == 200
    assert _view(client, card)["body"] == "Testo che non si perde"


def test_discarding_removes_the_provider_copy_first(client, gm):
    card = _gcard()
    _send(client, card, mode="draft")
    assert len(gm.drafts) == 1
    r = client.post(f"/v1/mail/cards/{card['id']}/discard", headers=bearer("sbmcp_erin"), json={"nonce": card["nonce"]})
    assert r.status_code == 200 and gm.drafts == {}
    assert client.get(f"/v1/mail/cards/{card['id']}", headers=bearer("sbmcp_erin")).status_code == 404


def test_the_drafts_client_has_its_own_allow_list(gm):
    from assist.mailclient.send import gmail_drafts as D
    d = D.GmailDrafts("erin", "g1")
    for method, path in (("POST", "/messages/send"), ("GET", "/drafts"), ("POST", "/drafts/../messages/send"), ("PATCH", "/drafts/x")):
        with pytest.raises(send_gmail.SendError):
            run(d._call(method, path))
    assert gm.log == [] and gm.uses == []


# ── bulk organise ───────────────────────────────────────────────────────────

class _Writer:
    caps = {"write"}

    def __init__(self):
        self.calls, self.fail_after = [], None

    async def apply(self, ops):
        self.calls.append(ops)
        if self.fail_after is not None and len(self.calls) > self.fail_after:
            from assist.mailclient import backend as B
            raise B.MailError("mail.scope_needed", "no")
        ids = [m for o in ops for m in o["ids"]]
        return {"applied": ids, "failed": [], "moved": {}}


class _Be:
    async def folders(self):
        return []


def _bulk_ids(n):
    return [f"g:id{i:04d}" for i in range(n)]


def test_bulk_is_behind_the_same_gate_previews_then_runs_in_chunks_of_200(monkeypatch):
    monkeypatch.setenv("MAIL_CLIENT_WRITES", "1")
    on = {"write_enabled": False}
    monkeypatch.setattr(cfg, "get", lambda u, m: dict(on))
    w = _Writer()
    with pytest.raises(W.WriteError) as e:
        run(W.bulk("erin", "m", w, _Be(), None, "archive", _bulk_ids(10), confirm=True))
    assert e.value.code == "mail.write_off" and w.calls == []                  # the opt-in off refuses before anything is counted
    on["write_enabled"] = True
    p = run(W.bulk("erin", "m", w, _Be(), None, "archive", _bulk_ids(450)))
    assert p == {"preview": True, "op": "archive", "count": 450, "chunks": 3} and w.calls == []
    out = run(W.bulk("erin", "m", w, _Be(), None, "archive", _bulk_ids(450) + _bulk_ids(5), confirm=True))
    assert len(w.calls) == 3 and [len(c[0]["ids"]) for c in w.calls] == [200, 200, 50] and len(out["applied"]) == 450
    with pytest.raises(W.WriteError) as e:
        run(W.bulk("erin", "m", w, _Be(), None, "archive", _bulk_ids(W.BULK_MAX + 1), confirm=True))
    assert e.value.code == "mail.too_many"
    with pytest.raises(W.WriteError):
        run(W.bulk("erin", "m", w, _Be(), None, "move", _bulk_ids(3), None, confirm=True))       # a move needs its target


def test_bulk_stops_on_a_provider_wide_refusal_and_reports_what_was_done(monkeypatch):
    monkeypatch.setenv("MAIL_CLIENT_WRITES", "1")
    monkeypatch.setattr(cfg, "get", lambda u, m: {"write_enabled": True})
    w = _Writer()
    w.fail_after = 1
    out = run(W.bulk("erin", "m", w, _Be(), None, "read", _bulk_ids(450), confirm=True))
    assert out["stopped"] == "mail.scope_needed" and len(out["applied"]) == 200


# ── settings ────────────────────────────────────────────────────────────────

def test_settings_default_clean_and_only_the_persons_session_writes_them(client, gm, monkeypatch, tmp_path):
    monkeypatch.undo()                                          # the real settings module, in a temp store
    assert cfg.clean_aliases(["A@Example.com", "a@example.com", "bad", "x@y"]) == ["a@example.com"]
    assert len(cfg.clean_aliases([f"u{i}@example.com" for i in range(30)])) == cfg.ALIASES_MAX
    assert len(cfg.clean_signature("x" * 5000)) == cfg.SIGNATURE_MAX
    d = cfg.get("erin", "none")
    assert d["send_enabled"] is False and d["undo_s"] == 10 and d["aliases"] == [] and d["signature"] == ""


# ── privacy ─────────────────────────────────────────────────────────────────

def test_privacy_canary_no_address_or_subject_in_logs_or_errors(client, gm, caplog, monkeypatch):
    caplog.set_level(logging.DEBUG)
    texts = []
    gm.script = [(500, {}, {})]
    card = _gcard(to=(CANARY_ADDR,), subject=CANARY_SUBJECT)
    texts.append(_send(client, card).text)
    texts.append(json.dumps(_wait(client, card, "unknown")))
    monkeypatch.setenv("ERI_MAIL_SEND", "off")
    c2 = _gcard(to=(CANARY_ADDR,), subject=CANARY_SUBJECT)
    texts.append(_send(client, c2, mode="draft").text)
    texts.append(_send(client, c2, mode="later", when={"at": time.time() + 600}).text)
    blob = "\n".join(texts + [r.getMessage() for r in caplog.records])
    # the card view itself shows the person's own text to the person; errors and logs must not repeat it
    for r in caplog.records:
        assert CANARY_ADDR not in r.getMessage() and CANARY_SUBJECT not in r.getMessage()
    errs = [t for t in texts[2:]]
    assert all(CANARY_ADDR not in t and CANARY_SUBJECT not in t for t in errs)
    assert blob


# ── the tool/route surface: the AST rule stays true ─────────────────────────

def test_only_mail_card_mints_authority_and_calls_the_gmail_sender():
    import ast
    import os
    root = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assist")
    hits = {"mint_authority": set(), "GmailSender": set(), "drafts_for": set(), "dispatch": set()}
    for dp, _d, fs in os.walk(root):
        for f in fs:
            if not f.endswith(".py"):
                continue
            rel = os.path.relpath(os.path.join(dp, f), root)
            for n in ast.walk(ast.parse(open(os.path.join(dp, f), encoding="utf-8").read())):
                if isinstance(n, ast.Call):
                    nm = n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", "")
                    if nm == "dispatch" and not (isinstance(n.func, ast.Attribute) and getattr(n.func.value, "id", "") == "mail_card"):
                        continue
                    if nm in hits:
                        hits[nm].add(rel)
    assert hits["mint_authority"] <= {"himalaya.py", "mail_card.py", "proactive/routes.py"}
    assert hits["GmailSender"] <= {"mailclient/send/factory.py"}
    assert hits["drafts_for"] <= {"mail_card.py"}
    assert hits["dispatch"] <= {"mail_card.py", "mail_outbox.py"}


def test_the_send_package_names_no_endpoint_beyond_its_allow_list():
    """The sender may reach `messages/send` and the sent lookup; the drafts client `drafts`; nothing else (no modify, delete,
    import, settings): every path-looking string of `mailclient/send/` is one of those."""
    import ast
    import os
    root = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assist", "mailclient", "send")
    allowed = {"/messages/send", "/messages", "/drafts", "/drafts/", "/drafts/{draft_id}"}      # `/drafts/` + an id
    seen = set()
    for f in os.listdir(root):
        if not f.endswith(".py"):
            continue
        for n in ast.walk(ast.parse(open(os.path.join(root, f), encoding="utf-8").read())):
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value.startswith("/") and len(n.value) > 1 and " " not in n.value:
                seen.add(n.value)
            if isinstance(n, ast.JoinedStr):
                txt = "".join(v.value if isinstance(v, ast.Constant) else "{" + (getattr(v.value, "id", "x")) + "}" for v in n.values)
                if txt.startswith("/"):
                    seen.add(txt)
    seen = {x for x in seen if not x.startswith(("/^", "/(")) and "$" not in x and x != "/"}
    assert seen <= allowed, seen - allowed


def test_the_send_switch_written_through_the_route_is_the_one_the_send_reads(client, gm, tmp_path, monkeypatch):
    """The fake settings of `gm` ignore the mailbox key; this one uses the REAL settings module end to end: PATCH the mailbox
    settings (key = the mailbox id the route sees), then send. A mismatch between that key and the card's account name would
    leave the person's switch without effect."""
    monkeypatch.setenv("MAIL_STORE_ALLOW_ROOTFS", "1")
    monkeypatch.setenv("MAIL_STORE_MIN_FREE_GB", "0")
    monkeypatch.setenv("MAIL_STORE_KEY_FILE", keyfile(tmp_path))
    monkeypatch.setenv("MAIL_STORE_DIR", str(tmp_path / "store"))
    monkeypatch.setenv("MAIL_CLIENT_ENABLED", "1")
    monkeypatch.setattr(cfg, "get", REAL_CFG_GET)

    async def no_rows(user):
        return {}
    monkeypatch.setattr(mailboxes, "_connector_rows", no_rows)
    card = _gcard()
    assert _send(client, card).status_code == 403 and gm.posts() == []          # real default: sending is off for the mailbox
    assert client.patch("/v1/mail/mailboxes/gmail-g1", headers=bearer("sbmcp_erin"), json={"undo_s": 1}).status_code == 422
    r = client.patch("/v1/mail/mailboxes/gmail-g1", headers=bearer("sbmcp_erin"),
                     json={"send_enabled": True, "signature": "Erin", "aliases": ["Alias.Erin@example.com"], "undo_s": 7})
    assert r.status_code == 200, r.text
    assert r.json()["settings"]["send_enabled"] is True and r.json()["settings"]["undo_s"] == 7
    assert r.json()["settings"]["aliases"] == ["alias.erin@example.com"]
    monkeypatch.delenv("MAIL_CARD_WINDOW_S")
    assert mail_card.window_s("erin", "gmail-g1") == 7.0
    monkeypatch.setenv("MAIL_CARD_WINDOW_S", "0.05")
    assert _send(client, card, **{"from": "alias.erin@example.com"}).status_code == 200
    _wait(client, card, "sent")
    assert len(gm.posts()) == 1 and gm.raws()[0]["From"] == "alias.erin@example.com"
    # the agents' tokens cannot write the same settings
    assert client.patch("/v1/mail/mailboxes/gmail-g1", headers=bearer("sbmcp_x_pi"), json={"send_enabled": False}).status_code == 403


def test_a_message_that_cannot_be_built_is_a_definite_not_sent(client, gm, monkeypatch):
    card = _gcard()
    monkeypatch.setattr(mail_card, "_build", lambda *a, **k: (_ for _ in ()).throw(himalaya.MailError("bad address")))
    _send(client, card)
    v = _wait(client, card, "failed")
    assert "Not sent" in v["result"] and gm.log == []


# ── ledger of own writes and the mass brake (hardening A7/B10) ───────────────

def _led_store(tmp_path):
    class _St:
        dir = str(tmp_path)

        def audit_actions(self, rows):
            pass

        def set_containers(self, *a):
            pass

        def set_flags(self, *a, **k):
            pass

        def get(self, m):
            return None

        def containers_of(self, m):
            return []

        def get_state(self, k, d=""):
            return d

        def set_state(self, **kw):
            pass

        def audit(self, e, n=0):
            pass

        def remove(self, ids):
            return 0

        def tag(self, *a):
            pass

        class meta:
            @staticmethod
            def execute(*a):
                class _R:
                    def fetchone(self):
                        return None
                return _R()

            @staticmethod
            def commit():
                pass
    return _St()


def test_the_pending_row_exists_before_the_provider_is_asked_and_is_settled_after(monkeypatch, tmp_path):
    from assist.mailclient.write import ledger as L
    monkeypatch.setenv("MAIL_CLIENT_WRITES", "1")
    monkeypatch.setattr(cfg, "get", lambda u, m: {"write_enabled": True})
    st = _led_store(tmp_path)
    seen = {}

    class _W(_Writer):
        async def apply(self, ops):
            seen["during"] = [r["state"] for r in L.of(st).tail()]
            if seen.get("boom"):
                from assist.mailclient import backend as B
                raise B.MailError("mail.rate_limited", "slow")
            self.calls.append(ops)
            return {"applied": ["g:a"], "failed": [{"id": "g:b", "code": "mail.provider"}], "moved": {}}
    w = _W()
    run(W.apply("erin", "m", w, _Be(), st, [{"op": "archive", "message_ids": ["g:a", "g:b"]}]))
    assert seen["during"] == ["pending", "pending"]
    tail = {r["mid"]: (r["state"], r["code"]) for r in L.of(st).tail()}
    assert tail == {"g:a": ("done", ""), "g:b": ("failed", "mail.provider")}
    assert L.of(st).echo(["g:a", "g:z"]) == {"g:a"}                      # our own change is recognised, a stranger is not
    seen["boom"] = True                                                   # the provider refuses the whole call: the batch is `failed`
    with pytest.raises(W.WriteError):
        run(W.apply("erin", "m", w, _Be(), st, [{"op": "star", "message_ids": ["g:c"]}]))
    assert {r["mid"]: r["state"] for r in L.of(st).tail()}["g:c"] == "failed"


def test_a_crash_between_the_request_and_its_answer_leaves_unknown_not_a_second_call(tmp_path):
    from assist.mailclient.write import ledger as L
    led = L.Ledger(str(tmp_path))
    led.begin([("archive", "g:x", "", "person")])
    assert led.recover(older_than_s=-1) == 1
    assert led.tail()[0]["state"] == "unknown" and led.echo(["g:x"]) == {"g:x"}
    assert led.conn.execute("PRAGMA synchronous").fetchone()[0] == 2     # FULL


def test_the_sync_tells_the_echo_of_our_own_writes_from_removals_elsewhere(tmp_path):
    from assist.mailclient import service as V
    from assist.mailclient.write import ledger as L
    st = _led_store(tmp_path)
    audits = []
    st.audit = lambda e, n=0: audits.append((e, n))
    L.of(st).begin([("trash", "g:own", "", "person")])
    V._note_removed(st, ["g:own", "g:theirs", "g:theirs2"])
    assert audits == [("removed.own_write", 1), ("removed.elsewhere", 2)]


def test_the_mass_brake_stops_a_big_bulk_until_it_is_confirmed_twice(monkeypatch):
    monkeypatch.setenv("MAIL_CLIENT_WRITES", "1")
    monkeypatch.setenv("MAIL_CLIENT_MASS_THRESHOLD", "300")
    monkeypatch.setattr(cfg, "get", lambda u, m: {"write_enabled": True})
    w = _Writer()
    p = run(W.bulk("erin", "m", w, _Be(), None, "trash", _bulk_ids(450)))
    assert p["needs_mass_confirm"] is True and p["threshold"] == 300
    with pytest.raises(W.WriteError) as e:
        run(W.bulk("erin", "m", w, _Be(), None, "trash", _bulk_ids(450), confirm=True))
    assert e.value.code == "mail.mass_confirm" and e.value.extra["count"] == 450 and w.calls == []
    out = run(W.bulk("erin", "m", w, _Be(), None, "trash", _bulk_ids(450), confirm=True, confirm_mass=True))
    assert len(out["applied"]) == 450
    monkeypatch.setenv("MAIL_CLIENT_MASS_THRESHOLD", "0")                # 0 = off
    assert W.brake(2000, False) is None


def test_a_rule_over_more_messages_than_the_threshold_is_held_until_confirmed(monkeypatch, tmp_path):
    from types import SimpleNamespace as NS
    from assist.mailclient import rules as R, rules_run, service as V
    monkeypatch.setenv("MAIL_CLIENT_WRITES", "1")
    monkeypatch.setenv("MAIL_CLIENT_MASS_THRESHOLD", "300")
    monkeypatch.setattr(cfg, "get", lambda u, m: {"write_enabled": True})
    w = _Writer()
    monkeypatch.setattr(V, "writer_for", lambda box: w)
    monkeypatch.setattr(V, "backend_for", lambda box: _Be())
    monkeypatch.setattr(R, "bump", lambda st, rid, n: None)
    audits = []
    st = _led_store(tmp_path)
    st.audit = lambda e, n=0: audits.append((e, n))
    box = NS(user="erin", id="m")
    plans = {m: [("r1", {"action": "archive", "target": None}), ("r2", {"action": "mark_read", "target": None})] for m in _bulk_ids(250)}
    out = run(rules_run.execute(box, st, plans))
    assert "needs_mass_confirm" not in out and out["provider_written"] == 500        # 250 messages are under the threshold, whatever the actions
    big = {m: [("r1", {"action": "archive", "target": None})] for m in _bulk_ids(350)}
    w.calls.clear()
    held = run(rules_run.execute(box, st, big))
    assert held["needs_mass_confirm"] is True and held["provider_written"] == 0 and held["needs_organise"] == 350 and w.calls == []
    assert audits[-1] == ("rules.held", 350)
    go = run(rules_run.execute(box, st, big, confirm_mass=True))
    assert go["provider_written"] == 350 and "needs_mass_confirm" not in go
