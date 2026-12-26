# SPDX-License-Identifier: MPL-2.0
"""ERI Mail M0 (SPEC §941, roadmap M0): the whole archive is searchable, a backfill covers the whole history and survives a
restart, a resume does not burn the provider's quota, and nothing here logs mail. Invented mail only (example.test)."""
import asyncio
import base64
import logging
import os
import secrets
from datetime import datetime, timedelta, timezone

import pytest

from assist.mailclient import backend as B, backfill, jobs, resume, service as V, store as S, worker
from _mailbackend import FakeBackend

MARK = "QUASARMARK"


def keyfile(tmp_path):
    p = tmp_path / "key"
    p.write_text(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode() + "\n")
    os.chmod(p, 0o600)
    return str(p)


@pytest.fixture
def st(tmp_path, monkeypatch):
    monkeypatch.setenv("MAIL_STORE_ALLOW_ROOTFS", "1")
    monkeypatch.setenv("MAIL_STORE_MIN_FREE_GB", "0")
    monkeypatch.setenv("MAIL_STORE_KEY_FILE", keyfile(tmp_path))
    monkeypatch.setenv("MAIL_STORE_DIR", str(tmp_path / "store"))
    s = S.MailStore("erin", "box", own=["owner@example.test"])
    yield s
    s.close()


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


async def nosleep(_s):
    return None


def verdict(_e):
    return ("unknown", 0.0, "no_signal", 1)


def seed(st, n, word="invoice", every=1, year0=2016):
    t0 = datetime(year0, 1, 1, tzinfo=timezone.utc)
    with st.bulk():
        for i in range(n):
            w = f"{word} " if i % every == 0 else ""
            st.upsert(B.Envelope(id=f"g:{i:06d}", thread_id=f"t{i}", from_name="Anna", from_addr=f"u{i % 50}@example.test",
                                 subject=f"{w}note {i}", snippet="invented text", date=(t0 + timedelta(hours=7 * i)).isoformat(),
                                 containers=["INBOX"], message_id=f"<m{i}@example.test>", size=1000, has_attachment=(i % 7 == 0)))


# ── whole-archive search ────────────────────────────────────────────────────

def test_a_common_word_is_found_in_every_message_not_the_first_two_thousand(st):
    seed(st, 2600)                                            # every message holds the word: more than the old 2000 cap
    seen, cur, pages = [], None, 0
    while True:
        items, cur = st.search_page(["invoice"], limit=100, cursor=cur)
        seen += [i["id"] for i in items]
        pages += 1
        if not cur:
            break
    assert len(seen) == 2600 and len(set(seen)) == 2600 and pages == 26
    dates = [st.get(m)["date"] for m in seen]
    assert dates == sorted(dates, reverse=True), "newest first across the WHOLE archive, not just inside a slice"
    assert seen[0] == "g:002599" and seen[-1] == "g:000000"   # the oldest message is reachable


def test_the_old_two_step_search_is_capped_which_is_why_it_is_not_used_any_more(st):
    seed(st, 2300)
    assert len(st.search_rows(["invoice"])) == 2000           # documents the limit search_page removes


def test_a_rare_word_deep_in_history_is_found_in_a_large_mailbox(st):
    seed(st, 3000, word="invoice")
    with st.bulk():
        st.upsert(B.Envelope(id="g:rare", thread_id="trare", from_name="Bo", from_addr="bo@example.test", subject="zeppelin quote",
                             snippet="x", date="2016-02-02T10:00:00+00:00", containers=["INBOX"], message_id="<r@example.test>"))
    items, nxt = st.search_page(["zeppelin"])
    assert [i["id"] for i in items] == ["g:rare"] and nxt is None


def test_filters_apply_inside_the_same_statement(st):
    seed(st, 400)
    allm, _ = st.search_page(["invoice"], limit=100)
    att, _ = st.search_page(["invoice"], has_att=True, limit=100)
    assert att and all(i["has_att"] for i in att) and len(att) < len(allm)
    old, _ = st.search_page(["invoice"], before="2016-03-01", limit=100)
    assert old and all(i["date"] < "2016-03-01" for i in old)
    from_one, _ = st.search_page([], sender=["u3@example.test"], limit=100)
    assert from_one and all(i["from"]["addr"] == "u3@example.test" for i in from_one)


def test_no_term_or_no_index_means_none_and_a_broken_query_is_an_empty_page_not_an_error(st, tmp_path):
    seed(st, 50)
    assert st.search_page([]) is None
    assert st.search_page(['"""']) is None                     # nothing left of the term after cleaning: not a search
    assert st.search_page(["AND OR NEAR("], limit=5) is not None   # an odd term is a phrase, never an error
    s2 = S.MailStore("erin", "noindex", search_index=False)
    try:
        assert s2.search_page(["invoice"]) is None
    finally:
        s2.close()


def test_the_archive_status_has_counts_and_dates_only_and_reindex_repairs_a_missing_index(st):
    seed(st, 300)
    a = st.archive_status()
    assert a["messages"] == 300 and a["fts_rows"] == 300 and a["fts_missing"] == 0 and a["oldest"] < a["newest"]
    assert "subject" not in str(a) and "example.test" not in str(a)
    st.fts.execute("DELETE FROM fts WHERE rowid <= 40")
    st.fts.commit()
    assert st.archive_status()["fts_missing"] == 40
    assert st.reindex() == 40 and st.archive_status()["fts_missing"] == 0
    assert len(st.search_page(["invoice"], limit=100)[0]) == 100


def test_bulk_commits_once_and_rolls_everything_back_on_an_error(st):
    with pytest.raises(RuntimeError):
        with st.bulk():
            seed(st, 10)
            raise RuntimeError("boom")
    assert st.archive_status()["messages"] == 0 and st.archive_status()["fts_rows"] == 0
    seed(st, 10)
    assert st.archive_status()["messages"] == 10


@pytest.mark.timeout(300)
def test_search_over_twenty_thousand_messages_stays_fast(st):
    seed(st, 20000)
    import time
    t = time.perf_counter()
    for _ in range(5):
        items, _ = st.search_page(["invoice"], limit=50)
    per = (time.perf_counter() - t) / 5
    assert len(items) == 50 and per < 1.0, f"{per:.2f}s per common-word first page"       # the bench script prints the real numbers
    t = time.perf_counter()
    assert st.search_page(["note"], sender=["u3@example.test"], limit=50)[0]
    assert time.perf_counter() - t < 1.0


# ── backfill covers the whole history ───────────────────────────────────────

def fake_years(n_per_year=40, years=range(2016, 2027)):
    be = FakeBackend(0)
    for y in years:
        for k in range(n_per_year):
            be.add(f"f:{y}-{k}", subject=f"{MARK} note {y} {k}", when=datetime(y, 1 + k % 12, 1 + k % 27, 9, tzinfo=timezone.utc))
    return be


def test_an_index_backfill_with_default_settings_reaches_ten_years_back_and_says_complete(st):
    be = fake_years()
    jid = jobs.create(st, mode="index", limits={"rate_per_s": 1000}, estimate={"messages": len(be.envs)}, start=True)
    jobs.progress(st, jid, window=365)                         # what `create_job` records for the default one-year window
    assert run(backfill.Runner(st, be, jid, verdict=verdict, sleep=nosleep).run()) == "done"
    assert st.archive_status()["messages"] == 440 and st.archive_status()["oldest"].startswith("2016")
    cov = V.coverage_of(st)
    assert cov["complete"] is True and cov["stored"] == 440 and cov["oldest"].startswith("2016")
    assert len(st.search_page([MARK], limit=100)[0]) == 100 and len(st.search_page(["2016"], limit=100)[0]) > 0


def test_a_limited_backfill_never_claims_the_whole_mailbox(st):
    be = fake_years(10)
    jid = jobs.create(st, mode="index", limits={"rate_per_s": 1000, "since": "2024-01-01"}, estimate={"messages": 110}, start=True)
    assert run(backfill.Runner(st, be, jid, verdict=verdict, sleep=nosleep).run()) == "done"
    assert V.coverage_of(st)["complete"] is False and st.archive_status()["oldest"] >= "2024"


class QuotaBackend(FakeBackend):
    kind = "gmail_api"


def test_a_resume_over_stored_mail_is_paced_for_a_quota_charging_provider(st):
    be = QuotaBackend(0)
    for i in range(60):
        be.add(f"f:{i}", subject=f"{MARK} {i}", when=datetime(2020, 1, 1, tzinfo=timezone.utc) + timedelta(hours=i))
    for e in be.envs.values():
        st.upsert(e, verdict(e))                               # everything is already stored
    slept = []

    async def rec(s):
        slept.append(s)
    jid = jobs.create(st, mode="index", limits={"rate_per_s": 4}, estimate={"messages": 60}, start=True)
    assert run(backfill.Runner(st, be, jid, verdict=verdict, sleep=rec).run()) == "done"
    assert 14.0 <= sum(slept) <= 16.0, f"60 skipped messages at 4/s should take about 15 s of pacing, got {sum(slept)}"
    plain = FakeBackend(0)
    for e in be.envs.values():
        plain.envs[e.id], plain.raws[e.id] = e, b"x"
    slept.clear()
    st2 = S.MailStore("erin", "other")
    try:
        for e in plain.envs.values():
            st2.upsert(e, verdict(e))
        jid2 = jobs.create(st2, mode="index", limits={"rate_per_s": 4}, estimate={"messages": 60}, start=True)
        run(backfill.Runner(st2, plain, jid2, verdict=verdict, sleep=rec).run())
        assert sum(slept) == 0, "a provider that does not charge per read is not slowed down"
    finally:
        st2.close()


# ── a restart does not lose a running backfill ──────────────────────────────

def test_a_running_job_whose_lease_expired_is_due_and_a_paused_one_is_not(st):
    jid = jobs.create(st, mode="index", limits={"rate_per_s": 1000}, estimate={"messages": 10}, start=True)
    assert jobs.acquire(st, jid) and jobs.due(st) is None      # being run by a live process
    st.meta.execute("UPDATE job SET lease_until=0")            # the process was killed
    st.meta.commit()
    assert jobs.due(st) == jid
    jobs.pause(st, jid)                                        # asked to pause, then the process died: the next run stops at once
    be = fake_years(5, range(2024, 2026))
    assert run(backfill.Runner(st, be, jid, verdict=verdict, sleep=nosleep).run()) == "paused"
    assert jobs.state_of(st, jid) == "paused" and jobs.due(st) is None and st.archive_status()["messages"] == 0


def test_the_resume_loop_starts_only_when_enabled_and_inline_and_runs_a_due_job(monkeypatch, st):
    monkeypatch.setenv("MAIL_CLIENT_ENABLED", "0")
    assert resume.start() is False
    monkeypatch.setenv("MAIL_CLIENT_ENABLED", "1")
    monkeypatch.setenv("MAIL_WORKER", "external")
    assert resume.start() is False                             # the separate worker does it
    monkeypatch.setenv("MAIL_WORKER", "inline")

    class Box:
        user, id, supported = "erin", "box", True
    ran = []

    async def boxes_of(_u):
        return [Box()]

    async def run_job(box, jid, **kw):
        ran.append(jid)
        return "done"
    monkeypatch.setattr(V, "boxes_of", boxes_of)
    monkeypatch.setattr(V, "mode_of", lambda _b: ("index", None))
    monkeypatch.setattr(V, "store_for", lambda _b: st)
    monkeypatch.setattr(worker.manage, "run_job", run_job)
    jid = jobs.create(st, mode="index", limits={"rate_per_s": 5}, estimate={"messages": 1}, start=True)
    st.meta.execute("UPDATE job SET state='running', lease_until=0")
    st.meta.commit()
    assert run(worker.run_pass(["erin"])) == [jid] and ran == [jid]

    async def go():
        monkeypatch.setattr(worker.mailboxes, "known_users", lambda: ["erin"])
        assert resume.start() is True and resume.start() is True        # idempotent
        await asyncio.sleep(0.05)
        await resume.stop()
    run(go())
    assert resume._TASK is None


# ── no content in logs ──────────────────────────────────────────────────────

def test_a_backfill_and_a_search_log_no_subject_no_address_no_snippet(st, caplog):
    caplog.set_level(logging.DEBUG)
    be = fake_years(8, range(2024, 2026))
    jid = jobs.create(st, mode="index", limits={"rate_per_s": 1000}, estimate={"messages": 16}, start=True)
    run(backfill.Runner(st, be, jid, verdict=verdict, sleep=nosleep).run())
    st.search_page([MARK.lower()])
    st.archive_status()
    V.coverage_of(st)
    blob = "\n".join(r.getMessage() for r in caplog.records)
    for secret in (MARK, "example.test", "Anna", "Invented"):
        assert secret not in blob


# ── a throttle never stalls an unattended backfill ──────────────────────────

class ThrottledList(QuotaBackend):
    """The provider answers «slow down» to the listing (where an index backfill spends Gmail quota) `n` times."""
    def __init__(self, n_msgs, throttles):
        super().__init__(0)
        for i in range(n_msgs):
            self.add(f"f:{i}", subject=f"{MARK} {i}", when=datetime(2018, 1, 1, tzinfo=timezone.utc) + timedelta(days=i))
        self.fail_list = ["mail.rate_limited"] * throttles


def test_a_rate_limit_on_the_listing_halves_the_pace_and_retries_the_same_page(st):
    be = ThrottledList(120, throttles=2)
    slept = []

    async def rec(s):
        slept.append(s)
    jid = jobs.create(st, mode="index", limits={"rate_per_s": 8}, estimate={"messages": 120}, start=True)
    r = backfill.Runner(st, be, jid, verdict=verdict, sleep=rec)
    assert run(r.run()) == "done"
    assert st.archive_status()["messages"] == 120, "nothing was skipped: the throttled page was asked again"
    assert r.rate == 2.0 and r.base_rate == 8, "the pace was halved twice (8 -> 4 -> 2) and recovers only after ten minutes"
    assert any(s >= 15 for s in slept), "it waited before asking again"


def test_endless_throttling_pauses_the_job_and_the_sweep_takes_it_again_after_a_while(st):
    be = ThrottledList(30, throttles=99)

    async def rec(_s):
        return None
    jid = jobs.create(st, mode="index", limits={"rate_per_s": 8}, estimate={"messages": 30}, start=True)
    assert run(backfill.Runner(st, be, jid, verdict=verdict, sleep=rec).run()) == "paused"
    v = jobs.view(st, jid)
    assert v["state"] == "paused" and v["reason"] == "rate_limited"
    assert jobs.due(st) is None, "not at once: the provider asked for time"
    st.meta.execute("UPDATE job SET updated=updated-2000")
    st.meta.commit()
    assert jobs.due(st) == jid, "after a quarter of an hour an unattended job is taken again"
    be.fail_list = []
    assert run(backfill.Runner(st, be, jid, verdict=verdict, sleep=rec).run()) == "done"
    assert st.archive_status()["messages"] == 30


def test_a_pause_the_person_asked_for_or_a_dead_key_is_never_taken_again_by_the_sweep(st):
    for reason in ("user", "needs_reauth", "disk_low", "quota_reached", "daily_cap"):
        jid = jobs.create(st, mode="index", limits={}, estimate={}, start=True)
        jobs.release(st, jid, "paused", reason=reason)
        st.meta.execute("UPDATE job SET updated=updated-5000")
        st.meta.commit()
        assert jobs.due(st) is None, reason
        jobs.release(st, jid, "canceled")


# ── the sweep creates nothing ───────────────────────────────────────────────

def test_the_resume_sweep_does_not_create_the_store_of_a_mailbox_nobody_opened(monkeypatch, tmp_path):
    monkeypatch.setenv("MAIL_STORE_ALLOW_ROOTFS", "1")
    monkeypatch.setenv("MAIL_STORE_MIN_FREE_GB", "0")
    monkeypatch.setenv("MAIL_STORE_KEY_FILE", keyfile(tmp_path))
    monkeypatch.setenv("MAIL_STORE_DIR", str(tmp_path / "store"))

    class Box:
        user, id, supported = "bob-like", "never-opened", True
    opened = []

    async def boxes_of(_u):
        return [Box()]
    monkeypatch.setattr(V, "boxes_of", boxes_of)
    monkeypatch.setattr(V, "mode_of", lambda _b: ("index", None))
    monkeypatch.setattr(V, "store_for", lambda b: opened.append(b) or (_ for _ in ()).throw(AssertionError("opened a store")))
    assert run(worker.run_pass(["bob-like"])) == []
    assert opened == []
    assert not [p for p in (tmp_path / "store").rglob("*") if p.name in ("meta.db", "keys.json")]
    assert S.exists("bob-like", "never-opened") is False


# ── a stale provider cursor never wipes what the backfill brought ───────────

class Resetting(FakeBackend):
    reset_next = False

    async def changes(self, since):
        if since is not None and self.reset_next:
            return B.Changes(cursor=str(self.seq), reset=True)
        return await FakeBackend.changes(self, since)


def _box(name):
    from types import SimpleNamespace
    return SimpleNamespace(user="erin", id=name, address="owner@example.test", window_days=None, acc=SimpleNamespace(twin=None))


def _archive_be():
    be = Resetting(0, folders=("INBOX", "ARCHIVE"))
    for i in range(10):
        be.add(f"f:in{i}", subject=f"{MARK} inbox {i}", when=datetime(2026, 12, 1, tzinfo=timezone.utc) + timedelta(hours=i), container="INBOX")
    for i in range(60):
        be.add(f"f:old{i}", subject=f"{MARK} old {i}", when=datetime(2016, 1, 1, tzinfo=timezone.utc) + timedelta(days=60 * i), container="ARCHIVE")
    return be


def test_a_stale_cursor_resync_keeps_the_archive_the_backfill_brought(st):
    be, box = _archive_be(), _box("reset1")
    jid = jobs.create(st, mode="index", limits={"rate_per_s": 1000}, estimate={"messages": 70}, start=True)
    assert run(backfill.Runner(st, be, jid, verdict=verdict, sleep=nosleep).run()) == "done"
    assert st.archive_status()["messages"] == 70
    st.set_state(cursor="1")
    be.reset_next = True
    run(V._sync_inbox(box, be, st))
    assert st.archive_status()["messages"] == 70, "the whole mailbox is still there"
    assert st.get_state("cursor") == str(be.seq)


def test_a_message_archived_elsewhere_stays_in_a_store_that_keeps_the_whole_mailbox_but_leaves_a_plain_index(st, tmp_path, monkeypatch):
    be, box = _archive_be(), _box("arch1")
    jid = jobs.create(st, mode="index", limits={"rate_per_s": 1000}, estimate={"messages": 70}, start=True)
    run(backfill.Runner(st, be, jid, verdict=verdict, sleep=nosleep).run())
    be.envs["f:in3"].containers = ["ARCHIVE"]                  # archived in another client
    n = run(V._refresh(box, be, st, ["f:in3"], {"INBOX"}))
    assert n == 1 and st.get("f:in3") is not None and st.containers_of("f:in3") == ["ARCHIVE"]
    be.envs["f:in4"].containers = ["TRASH"]                    # trashed: that one does go
    run(V._refresh(box, be, st, ["f:in4"], {"INBOX"}))
    assert st.get("f:in4") is None
    # a plain index store (no backfill ever created) keeps its old behaviour: leaving the Inbox leaves the store
    s2 = S.MailStore("erin", "plain")
    try:
        for e in be.envs.values():
            if "INBOX" in e.containers:
                s2.upsert(e, verdict(e))
        be.envs["f:in5"].containers = ["ARCHIVE"]
        run(V._refresh(box, be, s2, ["f:in5"], {"INBOX"}))
        assert s2.get("f:in5") is None
    finally:
        s2.close()


def test_reindex_after_the_index_was_dropped_is_batched_bounded_and_flips_the_state_only_when_done(st):
    seed(st, 300)
    st.fts.execute("DELETE FROM fts")                              # what a schema change does: every row gone, `fts_rcpt` 0
    st.fts.commit()
    st.set_state(fts_rcpt="0")
    assert st.archive_status()["fts_missing"] == 300 and st.index_state()["state"] == "rebuilding"
    assert st.reindex(batch=50, limit=120) == 120                  # a bounded step: still rebuilding
    assert st.archive_status()["fts_missing"] == 180 and st.index_state()["state"] == "rebuilding"
    assert st.reindex(batch=50) == 180                             # the rest
    assert st.archive_status()["fts_missing"] == 0 and st.index_state() == {"state": "ready", "schema": S.FTS_SCHEMA}
    assert st.to_indexed() and st.reindex() == 0
    assert len(st.search_page(["invoice"], limit=100)[0]) == 100


def test_a_sync_refills_a_dropped_index_a_step_at_a_time(st, monkeypatch):
    from assist.mailclient import service
    seed(st, 30)
    st.fts.execute("DELETE FROM fts")
    st.fts.commit()
    st.set_state(fts_rcpt="0")
    monkeypatch.setattr(service, "REINDEX_PER_SYNC", 10)
    assert [service._reindex_step(st) for _ in range(4)] == [10, 10, 10, 0]
    assert st.index_state()["state"] == "ready"


def test_reindex_never_doubles_a_row_indexed_meanwhile(st):
    seed(st, 20)
    st.fts.execute("DELETE FROM fts WHERE rowid <= 10")
    st.fts.commit()
    orig = st._open
    calls = {"n": 0}

    def racing(mid, blob):                                       # a sync indexes row 1 while the refill is mid-batch
        if calls["n"] == 0:
            calls["n"] = 1
            st.fts.execute("INSERT INTO fts(rowid, subject, sender, snippet, atts, rcpt) VALUES (1,'x','x','x','','')")
        return orig(mid, blob)
    st._open = racing
    assert st.reindex(batch=5) == 10
    assert st.archive_status()["fts_missing"] == 0 and st.archive_status()["fts_rows"] == 20
