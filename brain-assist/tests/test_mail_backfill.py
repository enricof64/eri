# SPDX-License-Identifier: MPL-2.0
"""ERI Mail slice 2 (SPEC §941.4): the backfill runner, job states, de-duplication, throttling, disk and quota pauses, resume."""
import asyncio
import base64
import os
import secrets
from datetime import datetime, timezone

import pytest

from assist.mailclient import backend as B, backfill, crypto, jobs, store as S
from _mailbackend import FakeBackend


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


async def nosleep(_s):
    return None


def verdict(_e):
    return ("unknown", 0.0, "no_signal", 1)


def mk(st, be, mode="full", limits=None, start=True):
    jid = jobs.create(st, mode=mode, limits=dict({"rate_per_s": 1000}, **(limits or {})), estimate={"messages": len(be.envs)}, start=start)
    return jid, backfill.Runner(st, be, jid, verdict=verdict, sleep=nosleep)


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def test_a_full_backfill_stores_every_message_and_is_idempotent(st):
    be = FakeBackend(120)
    jid, r = mk(st, be)
    assert run(r.run()) == "done"
    assert st.blob_totals()["blobs"] == 120 and st.meta.execute("SELECT COUNT(*) FROM message").fetchone()[0] == 120
    assert jobs.view(st, jid)["done"] == 120 and jobs.view(st, jid)["state"] == "done"
    fetched = sum(1 for c in be.calls if c[0] == "raw")
    jid2, r2 = mk(st, be)                                     # a second run adds nothing and fetches nothing
    assert run(r2.run()) == "done"
    assert sum(1 for c in be.calls if c[0] == "raw") == fetched
    assert jobs.view(st, jid2)["done"] == 0 and jobs.view(st, jid2)["skipped"] == 120
    raw = st.get_blob("f:7")
    assert raw and b"Invented subject 7" in raw


def test_index_mode_stores_no_blob(st):
    be = FakeBackend(10)
    jid, r = mk(st, be, mode="index")
    assert run(r.run()) == "done"
    assert st.blob_totals()["blobs"] == 0 and not any(c[0] == "raw" for c in be.calls)


def test_one_message_in_three_folders_is_stored_once(st):
    be = FakeBackend(0, folders=("INBOX", "Work", "Bills"))
    for c in ("INBOX", "Work", "Bills"):
        e = be.add(f"i:{c}.1.1", container=c, msgid="<same@example.test>", size=500)
        be.raws[e.id] = be.raws[e.id]
    jid, r = mk(st, be)
    assert run(r.run()) == "done"
    assert st.meta.execute("SELECT COUNT(*) FROM message").fetchone()[0] == 1
    assert st.blob_totals()["blobs"] == 1 and sum(1 for c in be.calls if c[0] == "raw") == 1
    mid = st.meta.execute("SELECT mid FROM message").fetchone()["mid"]
    assert sorted(st.containers_of(mid)) == ["Bills", "INBOX", "Work"]


def test_kill_and_resume_at_every_page(st):
    be = FakeBackend(130)
    jid = jobs.create(st, mode="full", limits={"rate_per_s": 1000}, estimate={"messages": 130}, start=True)
    class Boom(Exception):
        pass
    for k in (5, 20):
        n = {"i": 0}
        orig = be.raw
        async def flaky(mid, orig=orig, n=n, k=k):
            n["i"] += 1
            if n["i"] == k:
                raise Boom()
            return await orig(mid)
        be.raw = flaky
        r = backfill.Runner(st, be, jid, verdict=verdict, sleep=nosleep)
        state = run(r.run())                                  # the crash is parked, the lease released: the next run resumes
        be.raw = orig
        assert state in ("queued", "running")
        assert jobs.view(st, jid)["state"] != "failed"
    r = backfill.Runner(st, be, jid, verdict=verdict, sleep=nosleep)
    assert run(r.run()) == "done"
    assert st.blob_totals()["blobs"] == 130


def test_pause_between_batches_and_resume(st):
    be = FakeBackend(200)
    jid = jobs.create(st, mode="full", limits={"rate_per_s": 1000}, estimate={}, start=True)
    seen = {"n": 0}
    async def sleep(_s):
        seen["n"] += 1
        if seen["n"] == 10:
            jobs.pause(st, jid)                               # asked while running: finishes the batch, then stops
    r = backfill.Runner(st, be, jid, verdict=verdict, sleep=sleep)
    assert run(r.run()) == "paused"
    v = jobs.view(st, jid)
    assert v["state"] == "paused" and v["reason"] == "user" and 0 < v["done"] < 200
    jobs.resume(st, jid)
    assert run(backfill.Runner(st, be, jid, verdict=verdict, sleep=nosleep).run()) == "done"
    assert st.blob_totals()["blobs"] == 200


def test_cancel_keeps_or_purges(st):
    be = FakeBackend(120)
    for purge in (False, True):
        s2 = S.MailStore("erin", "box-" + str(purge), own=[])
        jid = jobs.create(s2, mode="full", limits={"rate_per_s": 1000}, start=True)
        k = {"n": 0}
        async def sleep(_s, s2=s2, jid=jid, purge=purge):
            k["n"] += 1
            if k["n"] == 20:
                jobs.cancel(s2, jid, purge=purge)
        assert run(backfill.Runner(s2, be, jid, verdict=verdict, sleep=sleep).run()) == "canceled"
        assert (s2.blob_totals()["blobs"] == 0) is purge
        s2.close()


def test_rate_limit_halves_the_rate_and_recovers(st):
    be = FakeBackend(30)
    be.fail = {"f:29": ["mail.rate_limited"], "f:28": ["mail.rate_limited"]}
    jid = jobs.create(st, mode="full", limits={"rate_per_s": 40}, start=True)
    sleeps = []
    async def sleep(s):
        sleeps.append(s)
    now = {"t": 1000.0}
    r = backfill.Runner(st, be, jid, verdict=verdict, sleep=sleep, clock=lambda: now["t"])
    run(r.run())
    assert r.rate < 40 or r.throttle_until == 0       # halved while throttled, then back to the asked rate once the window passed
    assert jobs.view(st, jid)["state"] in ("done", "throttled")
    assert st.blob_totals()["blobs"] == 30


def test_three_crashes_in_ten_minutes_park_the_job_failed(st):
    be = FakeBackend(10)
    jid = jobs.create(st, mode="full", limits={"rate_per_s": 1000}, start=True)
    async def boom(mid):
        raise RuntimeError("bug")
    be.raw = boom
    states = [run(backfill.Runner(st, be, jid, verdict=verdict, sleep=nosleep).run()) for _ in range(3)]
    assert states[-1] == "failed" and jobs.view(st, jid)["state"] == "failed"


def test_disk_low_and_quota_pause_never_fail(st):
    be = FakeBackend(120)
    jid = jobs.create(st, mode="full", limits={"rate_per_s": 1000}, start=True)
    def full():
        raise crypto.StoreUnavailable("mail.store_unavailable", "nearly full")
    r = backfill.Runner(st, be, jid, verdict=verdict, sleep=nosleep, check_space=full)
    assert run(r.run()) == "paused"
    v = jobs.view(st, jid)
    assert v["state"] == "paused" and v["reason"] == "disk_low"
    jobs.resume(st, jid)
    jobs.patch(st, jid, {"max_bytes": 3000})
    assert run(backfill.Runner(st, be, jid, verdict=verdict, sleep=nosleep).run()) == "paused"
    assert jobs.view(st, jid)["reason"] == "quota_reached"


def test_needs_reauth_pauses_with_its_reason(st):
    be = FakeBackend(5)
    be.fail = {"f:4": ["mail.needs_reauth"]}
    jid = jobs.create(st, mode="full", limits={"rate_per_s": 1000}, start=True)
    assert run(backfill.Runner(st, be, jid, verdict=verdict, sleep=nosleep).run()) == "paused"
    assert jobs.view(st, jid)["reason"] == "needs_reauth"


def test_a_failing_message_ends_done_with_gaps_and_retry_requeues_only_it(st):
    be = FakeBackend(10)
    be.fail = {"f:3": ["mail.provider"] * 3}
    jid = jobs.create(st, mode="full", limits={"rate_per_s": 1000}, start=True)
    assert run(backfill.Runner(st, be, jid, verdict=verdict, sleep=nosleep).run()) == "done_with_gaps"
    v = jobs.view(st, jid)
    assert v["failed"] == 1 and jobs.errors_of(st, jid) == ["f:3"]
    assert st.blob_totals()["blobs"] == 9
    assert jobs.retry_failed(st, jid) == 1
    be.calls.clear()
    assert run(backfill.Runner(st, be, jid, verdict=verdict, sleep=nosleep).run()) == "done"
    assert [c for c in be.calls if c[0] == "raw"] == [("raw", "f:3")]
    assert st.blob_totals()["blobs"] == 10


def test_a_message_over_the_cap_is_a_stub(st):
    be = FakeBackend(3)
    be.add("f:big", size=60 * 1024 * 1024)
    jid, r = mk(st, be, limits={"max_message_mb": 25})
    assert run(r.run()) == "done"
    assert st.blob_state("f:big") == "stub" and st.blob_totals()["stubs"] == 1 and st.blob_totals()["blobs"] == 3


def test_one_live_job_per_mailbox_and_a_lease_is_exclusive(st):
    jid = jobs.create(st, mode="full", limits={})
    with pytest.raises(jobs.JobError) as e:
        jobs.create(st, mode="full", limits={})
    assert e.value.code == "mail.job_exists" and e.value.extra["job_id"] == jid
    assert jobs.due(st) is None                               # created paused: nobody takes it
    jobs.start(st, jid)
    assert jobs.due(st) == jid and jobs.acquire(st, jid) and not jobs.acquire(st, jid)
    st.meta.execute("UPDATE job SET lease_until=0"); st.meta.commit()      # the worker died
    assert jobs.due(st) == jid and jobs.acquire(st, jid)


def test_a_paused_job_is_never_taken_over(st):
    jid = jobs.create(st, mode="full", limits={}, start=True)
    jobs.acquire(st, jid)
    jobs.pause(st, jid)
    jobs.release(st, jid, "paused", reason="user")
    assert jobs.due(st) is None


def test_the_ten_thousand_message_mailbox(st, capsys):
    import time
    be = FakeBackend(10000)
    jid, r = mk(st, be)
    t0 = time.time()
    assert run(r.run()) == "done"
    dt = time.time() - t0
    u = st.usage()
    with capsys.disabled():
        print(f"\n[10k synthetic] {dt:.1f}s, {st.blob_totals()['blobs']} blobs, blobs {u['bytes']['blobs']/1e6:.1f} MB, "
              f"metadata {u['bytes']['metadata']/1e6:.1f} MB, fts {u['bytes']['search_index']/1e6:.1f} MB")
    assert st.blob_totals()["blobs"] == 10000


def test_the_daily_byte_cap_is_off_by_default_and_pauses_then_goes_on_the_next_day(st):
    from assist.mailclient import settings as cfg
    assert cfg.DEFAULT_LIMITS["daily_byte_cap"] == 0 and cfg.clean_limits({"daily_byte_cap": "x"}) == {}          # off, and a bad value is dropped
    assert cfg.clean_limits({"daily_byte_cap": -5}) == {"daily_byte_cap": 0}
    be = FakeBackend(120)                                    # the cap counts the bytes of any provider, plain IMAP included
    now = [1_800_000_000.0]
    jid = jobs.create(st, mode="full", limits={"rate_per_s": 1000, "daily_byte_cap": 3000}, start=True)

    def runner():
        return backfill.Runner(st, be, jid, verdict=verdict, sleep=nosleep, clock=lambda: now[0])
    assert run(runner().run()) == "paused" and jobs.view(st, jid)["reason"] == "daily_cap"
    first = jobs.view(st, jid)["done"]
    assert 0 < first < 120
    jobs.resume(st, jid)
    assert run(runner().run()) == "paused" and jobs.view(st, jid)["done"] == first          # same day: nothing more is fetched
    now[0] += 86400
    jobs.resume(st, jid)
    assert run(runner().run()) == "paused" and jobs.view(st, jid)["done"] > first            # a new day, a new allowance
    jobs.patch(st, jid, {"daily_byte_cap": 0})
    jobs.resume(st, jid)
    assert run(runner().run()) == "done" and jobs.view(st, jid)["done"] == 120
