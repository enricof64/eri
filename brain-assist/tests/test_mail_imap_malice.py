# SPDX-License-Identifier: MPL-2.0
"""An IMAP server that answers NO/BAD for a message, or drops the connection, must cost only what it breaks: the other
messages of the batch are still listed and the unreadable ones are counted where the status shows them. Uses the `FakeImap`
knobs of `tests/_mailfakes.py`. Invented mail only (example.com)."""
import asyncio
import base64
import json
import os
import secrets

import pytest

from assist.mailclient import backend as B
from assist.mailclient.adapters import imap as I
from _mailfakes import FakeImap, make_eml


def build(n=12, **knobs):
    f = FakeImap()
    for u in range(1, n + 1):
        f.add("INBOX", u, make_eml(subject=f"Mail {u}", msgid=f"<m{u}@example.com>", date=f"2026-12-01 {8 + u // 6:02d}:{u % 6:02d}:00"), flags=())
    for k, v in knobs.items():
        setattr(f, k, v)
    ad = I.ImapAdapter(I.ImapConfig("imap.example.org", login="x", password="y"), connect=lambda cfg: f)
    return f, ad


def listed(ad, limit=50):
    return asyncio.run(ad.list(B.Scope(), None, limit))


def counts(ad):
    return {(c["op"], c["status"], c["reason"]): c["count"] for c in ad.error_counters()}


@pytest.mark.parametrize("how", ["NO", "BAD"])
def test_one_unreadable_message_costs_only_itself(how):
    f, ad = build(fail_uids={7: how})
    page = listed(ad)
    subjects = {e.subject for e in page.items}
    assert len(page.items) == 11 and "Mail 7" not in subjects and "Mail 6" in subjects and "Mail 8" in subjects
    assert counts(ad) == {("fetch", how, "unreadable_message"): 1}          # visible, not silent
    ids = [i for i, _c in ad.gaps.take()[1]]
    assert len(ids) == 1 and ids[0].endswith(".7")                          # the sync keeps the id and retries it later


def test_a_whole_batch_that_fails_is_bisected_not_dropped():
    f, ad = build(n=40, fail_uids={u: "NO" for u in (3, 31)})
    page = listed(ad)
    assert len(page.items) == 38
    assert counts(ad) == {("fetch", "NO", "unreadable_message"): 2}
    assert max(len(x) for x in f.fetches[1:]) < 40                          # it split instead of asking the same thing again


def test_a_server_that_fails_everything_is_not_hammered():
    f, ad = build(n=30, fail_uids={u: "NO" for u in range(1, 31)})
    assert listed(ad).items == []
    assert sum(counts(ad).values()) == 30                                   # every message is counted
    assert len(f.fetches) < 40                                              # but not one round trip per message and level


def test_a_dropped_connection_is_an_error_not_an_empty_page():
    f, ad = build(drop_on_fetch=1)
    with pytest.raises(B.MailError):
        listed(ad)
    f.drop_on_fetch = 0
    assert len(listed(ad).items) == 12                                      # and the next call reconnects and reads everything


def test_the_sync_status_shows_the_unreadable_ones(tmp_path, monkeypatch):
    """`_finish_gaps` is what writes `sync_gaps` and `last_errors` after a sync: the counter must reach them."""
    from assist.mailclient import service as V, store as S
    kf = tmp_path / "key"
    kf.write_text("# k\n" + base64.urlsafe_b64encode(secrets.token_bytes(32)).decode() + "\n")
    os.chmod(kf, 0o600)
    for k, v in (("MAIL_STORE_ALLOW_ROOTFS", "1"), ("MAIL_STORE_MIN_FREE_GB", "0"), ("MAIL_STORE_KEY_FILE", str(kf)),
                 ("MAIL_STORE_DIR", str(tmp_path / "store"))):
        monkeypatch.setenv(k, v)
    f, ad = build(fail_uids={5: "NO"})
    ad.errors_before = {}
    listed(ad)
    st = S.MailStore("erin", "box")
    V._finish_gaps(st, ad, [], [])
    assert st.get_state("sync_gaps") == "1" and st.get_state("partial") == "1"
    assert json.loads(st.get_state("gap_reasons")) == {"mail.unreadable": 1}
    assert json.loads(st.get_state("last_errors"))[0]["reason"] == "unreadable_message"


def test_a_protective_answer_is_a_pause_not_an_unreadable_message():
    """[ALERT]/[THROTTLED] on a FETCH must reach the back-off (`mail.rate_limited`) after ONE fetch, not be bisected."""
    import imaplib

    class Protective(FakeImap):
        def uid(self, cmd, *a):
            if cmd.upper() == "FETCH":
                self.log.append("UID FETCH")
                if getattr(self, "how", "raise") == "raise":
                    raise imaplib.IMAP4.error("[ALERT] Account temporarily locked")
                return "NO", [b"[THROTTLED] slow down"]
            return super().uid(cmd, *a)
    for how in ("raise", "no"):
        f = Protective()
        f.how = how
        for u in range(1, 11):
            f.add("INBOX", u, make_eml(msgid=f"<p{u}@example.com>"), flags=())
        ad = I.ImapAdapter(I.ImapConfig("imap.example.org", login="x", password="y"), connect=lambda cfg, f=f: f)
        with pytest.raises(B.MailError) as ei:
            listed(ad)
        assert ei.value.code == "mail.rate_limited"
        assert f.log.count("UID FETCH") == 1 and ad.error_counters() == []


def test_truncated_literals_do_not_break_a_list():
    f, ad = build(truncate_literals=True)
    page = listed(ad)
    assert all(isinstance(e.subject, str) for e in page.items)


def test_a_changed_uidvalidity_is_visible_in_the_ids():
    f, ad = build(uv_bump_after_status=1)
    first = {e.id for e in listed(ad).items}
    second = {e.id for e in listed(ad).items}
    assert first and second and not (first & second)                        # new validity, new ids: nothing is mistaken for the old ones


def test_slow_answers_still_complete():
    f, ad = build(n=3, slow_s=0.05)
    assert len(listed(ad).items) == 3


def test_the_same_message_id_twice_is_two_messages_here():
    f, ad = build(n=3)
    f.add_duplicate("INBOX", 4, 1)
    page = listed(ad)
    assert len(page.items) == 4 and len({e.message_id for e in page.items}) == 3      # the adapter does not merge; the store decides
