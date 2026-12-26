# SPDX-License-Identifier: MPL-2.0
"""JMAP adapter specifics (the shared suite is tests/test_mail_backend_contract.py): push latency, identities, the origin and
transport rules, the method guard. Synthetic mail, a JMAP server on loopback (`_jmapfake.py`)."""
import asyncio
import time

import pytest

from assist import mail_triage
from assist.mailclient import backend as B
from assist.mailclient.adapters.jmap import JmapAdapter, JmapConfig
from _jmapfake import FakeJmap, TOKEN
from _mailfakes import make_eml


@pytest.fixture
def fake():
    f = FakeJmap().start()
    f.add("e1", make_eml(subject="One", msgid="<1@example.com>"))
    yield f
    f.stop()


def adapter(f, **kw):
    return JmapAdapter(JmapConfig(f.url + "/.well-known/jmap", kw.pop("token", TOKEN), allow_http=kw.pop("allow_http", True), **kw))


def test_push_reaches_the_adapter_in_under_five_seconds(fake):
    """The M8 acceptance number: from the change on the server to the adapter handing it over, measured on the fake."""
    ad = adapter(fake)

    async def go():
        got = []

        async def reader():
            async for ev in ad.watch(ping=1):
                got.append((time.monotonic(), ev))
                return
        t = asyncio.create_task(reader())
        await asyncio.sleep(0.4)                                     # the stream is open
        t0 = time.monotonic()
        fake.add("e2", make_eml(subject="Two", msgid="<2@example.com>"))
        await asyncio.wait_for(t, 5)
        return got[0][0] - t0, got[0][1]
    dt, ev = asyncio.run(go())
    assert dt < 5 and "Email" in ev
    print(f"push latency {dt * 1000:.0f} ms")


def test_a_push_event_leads_to_the_new_mail_through_changes(fake):
    ad = adapter(fake)

    async def go():
        c0 = await ad.changes(None)
        async for _ev in _first(ad):
            break
        return c0

    async def _first(a):
        async def poke():
            await asyncio.sleep(0.3)
            fake.add("e5", make_eml(subject="Five", msgid="<5@example.com>"))
        asyncio.create_task(poke())
        async for ev in a.watch():
            yield ev
            return
    c0 = asyncio.run(go())
    c1 = asyncio.run(ad.changes(c0.cursor))
    assert c1.added == ["j:e5"] and not c1.reset


def test_identities(fake):
    ids = asyncio.run(adapter(fake).identities())
    assert [i["email"] for i in ids] == ["owner@example.com", "info@example.com"]


def test_a_refused_token_is_needs_reauth(fake):
    with pytest.raises(B.MailError) as e:
        asyncio.run(adapter(fake, token="wrong").folders())
    assert e.value.code == "mail.needs_reauth"


def test_plain_http_is_refused_unless_allowed(fake):
    with pytest.raises(B.MailError) as e:
        asyncio.run(adapter(fake, allow_http=False).folders())
    assert e.value.code == "mail.tls_required" and fake.http == []


def test_a_session_that_points_to_another_host_is_refused(fake):
    s = fake.session
    fake.session = lambda: {**s(), "apiUrl": "http://169.254.169.254/api"}
    with pytest.raises(B.MailError) as e:
        asyncio.run(adapter(fake).folders())
    assert e.value.code == "mail.provider" and fake.calls == []


def test_a_relative_session_and_a_well_known_redirect_are_followed_on_the_same_origin(fake):
    """What a real server (Stalwart) does: `/.well-known/jmap` answers 307 and the session carries relative URLs."""
    fake.relative, fake.wellknown_redirect = True, "/jmap/session"
    got = asyncio.run(adapter(fake).folders())
    assert "inbox" in [f.role for f in got] and ("GET", "/jmap/session") in fake.http and ("POST", "/api") in fake.http


def test_a_redirect_to_another_origin_is_not_followed_and_the_token_stays_home(fake):
    fake.wellknown_redirect = "http://169.254.169.254/jmap/session"
    with pytest.raises(B.MailError) as e:
        asyncio.run(adapter(fake).folders())
    assert e.value.code == "mail.provider" and fake.calls == []
    fake.wellknown_redirect = "/.well-known/jmap"                              # a loop is bounded
    with pytest.raises(B.MailError) as e:
        asyncio.run(adapter(fake).folders())
    assert e.value.code == "mail.provider"


def test_a_state_the_server_cannot_read_is_a_resync_not_an_error(fake):
    """Real Stalwart answers `invalidArguments` (not `cannotCalculateChanges`) to a `sinceState` it never issued."""
    c = asyncio.run(adapter(fake).changes('{"j":"garbage"}'))
    assert c.reset is True and c.cursor


def test_the_method_guard_refuses_a_write_before_the_request(fake):
    ad = adapter(fake)

    async def go():
        async with ad._client() as c:
            await ad._call(c, [["Email/set", {"accountId": "a1", "update": {}}, "x"]])
    with pytest.raises(mail_triage.ReadOnlyViolation):
        asyncio.run(go())
    assert "Email/set" not in fake.calls and ("POST", "/api") not in fake.http


def test_message_ids_are_validated(fake):
    ad = adapter(fake)
    for bad in ("e1", "j:", "j:../x", "g:abc"):
        with pytest.raises(B.MailError):
            asyncio.run(ad.raw(bad))
    with pytest.raises(B.MailError) as e:
        asyncio.run(ad.raw("j:nope"))
    assert e.value.code == "mail.not_found"


def test_flag_changes_show_as_updated(fake):
    ad = adapter(fake)
    c0 = asyncio.run(ad.changes(None))
    fake.set_keyword("e1", "$seen")
    c1 = asyncio.run(ad.changes(c0.cursor))
    assert c1.updated == ["j:e1"] and not c1.added
    page = asyncio.run(ad.list(B.Scope(container="INBOX"), None, 5))
    assert page.items[0].seen is True


def test_mailbox_changes(fake):
    r = asyncio.run(adapter(fake).mailbox_changes("s1"))
    assert r["reset"] is False and r["created"] == []


# ── the own-domain mailbox switch (service wiring) ───────────────────────────

def _box(row, source="connector"):
    from assist import himalaya
    from assist.mailclient import service as V
    return V.Box("alice", himalaya.Account(name="own", email="owner@example.com", source=source), row)


JROW = {"address": "owner@example.com", "protocol": "jmap", "jmap_url": "https://mail.example.com/.well-known/jmap",
        "jmap_token": "t", "imap_host": "imap.example.com", "password": "x", "kind": "personal"}


def test_a_jmap_row_stays_imap_unless_the_operator_turned_it_on(monkeypatch):
    from assist.mailclient import service as V
    monkeypatch.delenv("MAIL_JMAP_ENABLED", raising=False)
    assert _box(JROW).provider == "imap" and not _box(JROW).jmap


def test_with_the_flag_a_jmap_row_builds_the_jmap_adapter_and_the_jmap_writer(monkeypatch):
    from assist.mailclient import service as V
    monkeypatch.setenv("MAIL_JMAP_ENABLED", "1")
    V._BACKENDS.clear()
    b = _box(JROW)
    assert b.provider == "jmap" and isinstance(V.backend_for(b), JmapAdapter) and V.writer_for(b).kind == "jmap"
    V._WRITERS.clear()
    V._BACKENDS.clear()
    assert not _box({**JROW, "jmap_url": ""}).jmap and not _box({**JROW, "protocol": "imap"}).jmap
    assert not _box(JROW, source="google").jmap
