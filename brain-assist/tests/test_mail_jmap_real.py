# SPDX-License-Identifier: MPL-2.0
"""JMAP adapter against a REAL server (a throwaway Stalwart, `jmap_real/stalwart.sh`): what the shared suite does not cover
(threads, identities, bodies, attachments, push) and the push latency number. Skipped unless ERI_JMAP_REAL_URL and
ERI_JMAP_REAL_KEY are set. Synthetic mail only."""
import asyncio
import time

import pytest

import _jmapreal
from assist.mailclient import backend as B
from _mailfakes import make_eml
from test_mail_backend_contract import EMLS, PDF, ROOT

pytestmark = pytest.mark.skipif(not _jmapreal.configured(), reason="no real JMAP server (ERI_JMAP_REAL_URL)")


@pytest.fixture
def real():
    r = _jmapreal.RealJmap()
    r.wipe()
    r.ids = {n: r.add(f"e{n}", raw, keywords=("$seen",) if n == 2 else ()) for n, raw in EMLS.items()}
    yield r
    r.stop()


@pytest.fixture
def ad(real):
    return _jmapreal.adapter_for(real)


def run(c):
    return asyncio.run(c)


def test_a_thread_is_the_servers_own_and_sorted_by_date(real, ad):
    items = run(ad.list(B.Scope(container=real.inbox), None, 10)).items
    kick = [e for e in items if e.subject.endswith("Project kickoff")]
    assert len({e.thread_id for e in kick}) == 1 and len(kick) == 3
    th = run(ad.thread(kick[0].thread_id))
    assert [e.message_id for e in th] == [ROOT, "<r2@example.com>", "<r3@example.com>"]
    assert [e.date for e in th] == sorted(e.date for e in th)
    news = [e for e in items if e.subject == "Weekly newsletter"][0]
    assert news.thread_id != kick[0].thread_id and len(run(ad.thread(news.thread_id))) == 1
    with pytest.raises(B.MailError):
        run(ad.thread("../x"))


def test_the_accounts_identities(real, ad):
    ids = run(ad.identities())
    assert ids and all(i["id"] and "@" in i["email"] for i in ids)
    assert "owner@example.test" in [i["email"] for i in ids]


def test_a_message_body_the_raw_bytes_and_an_attachment(real, ad):
    mid = "j:" + real.ids[3]
    m = run(ad.message(mid))
    assert "See the attached invoice." in m.text and m.attachments and m.attachments[0].name == "invoice.pdf"
    raw = run(ad.raw(mid))
    assert b"Subject: Re: Project kickoff" in raw and b"invoice.pdf" in raw

    async def grab():
        return b"".join([c async for c in ad.attachment(mid, m.attachments[0].id)])
    assert run(grab()) == PDF
    with pytest.raises(B.MailError) as e:
        run(ad.raw("j:zzzzzzzz"))
    assert e.value.code == "mail.not_found"


def test_the_refused_token_is_needs_reauth(real):
    ad = _jmapreal.adapter_for(real)
    ad.cfg = type(ad.cfg)(ad.cfg.session_url, "API_not-a-key", own=ad.cfg.own)
    with pytest.raises(B.MailError) as e:
        run(ad.folders())
    assert e.value.code == "mail.needs_reauth"


def test_a_flag_change_and_a_deletion_show_in_changes(real, ad):
    c0 = run(ad.changes(None))
    real.api([["Email/set", {"accountId": real.account, "update": {real.ids[1]: {"keywords/$seen": True}}, "destroy": [real.ids[4]]}, "s"]])
    c1 = run(ad.changes(c0.cursor))
    assert c1.updated == ["j:" + real.ids[1]] and c1.removed == ["j:" + real.ids[4]] and not c1.added and not c1.reset


def test_push_reaches_the_adapter_in_under_five_seconds(real, ad):
    """The M8 acceptance number, on a real server: from the moment the import request leaves to the adapter handing the state
    change over (the upload is done before the clock starts). Also checks the event is THE change, not a replay on connect."""
    import json
    raw = make_eml(subject="Pushed", msgid="<p9@example.com>")
    blob = json.loads(real._req(f"/jmap/upload/{real.account}/", raw, "message/rfc822"))["blobId"]

    async def go():
        got = []

        async def reader():
            async for ev in ad.watch(ping=5):
                got.append((time.monotonic(), ev))
                return
        t = asyncio.create_task(reader())
        await asyncio.sleep(1.5)                                      # the stream is open
        assert not got, "an event arrived before any change: the stream must not replay the state on connect"
        c0 = await ad.changes(None)
        t0 = time.monotonic()
        r = await asyncio.to_thread(real.api, [["Email/import", {"accountId": real.account, "emails": {"x": {
            "blobId": blob, "mailboxIds": {real.inbox: True}, "receivedAt": "2026-12-03T09:00:00Z"}}}, "i"]])
        ack = time.monotonic()
        await asyncio.wait_for(t, 5)
        return got[0][0] - t0, got[0][0] - ack, got[0][1], r[0][1], c0
    dt, after_ack, ev, imp, c0 = run(go())
    assert dt < 5 and ev["Email"] == imp["newState"]
    assert run(ad.changes(c0.cursor)).added == ["j:" + imp["created"]["x"]["id"]]
    print(f"push latency (real Stalwart): {dt * 1000:.0f} ms from the request, {after_ack * 1000:+.0f} ms from its answer")
