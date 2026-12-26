# SPDX-License-Identifier: MPL-2.0
"""Gmail 403/429 on single messages: classification, isolation, gaps, diagnostics and self-recovery of the sync (ERI Mail).
A fake Gmail (httpx MockTransport) with deterministic per-message answers; invented mail only, no network."""
import asyncio
import base64
import logging
import os
import secrets
import time
from types import SimpleNamespace

import httpx
import pytest

from assist import gmail_api, gmail_errors, gmail_token
from assist.mailclient import backend as B, service as V, store as S, worker
from assist.mailclient.adapters.gmail import GmailAdapter
from test_gmail_api import FakeGmail, gmsg

RATE = {"error": {"code": 403, "errors": [{"reason": "rateLimitExceeded"}]}}
FORBIDDEN = {"error": {"code": 403, "errors": [{"reason": "forbidden"}]}}
SCOPE = {"error": {"code": 403, "errors": [{"reason": "insufficientPermissions"}]}}


def run(c):
    return asyncio.new_event_loop().run_until_complete(c)


class PerMsg(FakeGmail):
    """`bad[id] = (status, body)` answers that message's metadata read with that, every time."""

    def __init__(self):
        super().__init__()
        self.bad = {}
        self.list_error = None

    async def handler(self, req):
        p = req.url.path.removeprefix("/gmail/v1/users/me")
        if p == "/messages" and self.list_error:
            return httpx.Response(self.list_error[0], json=self.list_error[1])
        mid = p.removeprefix("/messages/")
        if mid in self.bad:
            self.log.append((req.method, req.url.path, {}))
            await asyncio.sleep(0)                      # a real suspension point, like a socket
            return httpx.Response(self.bad[mid][0], json=self.bad[mid][1])
        return await super().handler(req)


@pytest.fixture
def gm(monkeypatch):
    g = PerMsg()
    monkeypatch.setattr(gmail_api, "http_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(g.handler)))

    async def tok(user, account_id, *, fresh=False):
        return "ya29.access"
    monkeypatch.setattr(gmail_token, "fetch_token", tok)

    async def nosleep(_s):
        return None
    monkeypatch.setattr(gmail_api, "_sleep", nosleep)
    monkeypatch.setattr(gmail_api, "_jitter", lambda x: x)
    gmail_api._LOGGED.clear()
    return g


@pytest.fixture
def st(tmp_path, monkeypatch):
    kf = tmp_path / "key"
    kf.write_text(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode() + "\n")
    os.chmod(kf, 0o600)
    monkeypatch.setenv("MAIL_STORE_ALLOW_ROOTFS", "1")
    monkeypatch.setenv("MAIL_STORE_MIN_FREE_GB", "0")
    monkeypatch.setenv("MAIL_STORE_KEY_FILE", str(kf))
    monkeypatch.setenv("MAIL_STORE_DIR", str(tmp_path / "store"))
    s = S.MailStore("erin", "box", own=["owner@example.test"])
    yield s
    s.close()


def _box():
    return SimpleNamespace(user="erin", id="box", address="owner@example.test", window_days=None, acc=SimpleNamespace(twin=None))


def _fill(gm, n=6):
    for i in range(n):
        gm.add(gmsg(f"m{i}", subject=f"Invented {i}"))


def _adapter():
    return GmailAdapter("erin", "gacc1", email="owner@example.test")


def _sync(be, st, box=None):
    """What `V.sync` does around one pass, without the lock/mode plumbing."""
    old = V._gap_rows(st)
    retried = []
    be.gaps.take()
    run(V._sync_inbox(box or _box(), be, st, retried=retried))
    V._finish_gaps(st, be, old, retried)


# ── classification ──────────────────────────────────────────────────────────

def test_a_403_with_a_non_rate_reason_is_a_message_error_not_a_throttle_and_is_not_retried(gm):
    _fill(gm, 1)
    gm.bad["m0"] = (403, FORBIDDEN)
    c = gmail_api.GmailReadClient("erin", "gacc1")
    with pytest.raises(gmail_errors.MessageForbidden):
        run(c.message_metadata("m0"))
    assert len(gm.log) == 1
    assert isinstance(gmail_errors.MessageForbidden("x"), gmail_errors.GmailError)
    assert not isinstance(gmail_errors.MessageForbidden("x"), gmail_errors.RateLimited)


def test_rate_reasons_and_429_retry_then_raise_rate_limited(gm):
    _fill(gm, 1)
    c = gmail_api.GmailReadClient("erin", "gacc1")
    for status, body in ((429, {}), (403, RATE), (403, {"error": {"code": 403, "status": "RESOURCE_EXHAUSTED"}})):
        gm.log.clear()
        gm.bad["m0"] = (status, body)
        with pytest.raises(gmail_errors.RateLimited):
            run(c.message_metadata("m0"))
        assert len(gm.log) == gmail_api.MAX_ATTEMPTS


def test_scope_and_disabled_api_stay_mailbox_wide_not_message_gaps(gm):
    _fill(gm, 3)
    gm.bad["m1"] = (403, SCOPE)
    be = _adapter()
    with pytest.raises(B.MailError) as e:
        run(be.list(B.Scope(container="INBOX"), None, 50))
    assert e.value.code == "mail.not_enabled"


def test_the_adapter_maps_codes_and_never_rate_limited_for_a_forbidden_message(gm):
    from assist.mailclient.adapters.gmail import _wrap
    assert _wrap(gmail_errors.MessageForbidden("x")).code == "mail.forbidden_message"
    assert _wrap(gmail_errors.RateLimited("x")).code == "mail.rate_limited"
    from assist.mailclient.routes_common import _STATUS, _MSG
    assert "mail.forbidden_message" in _STATUS and "mail.forbidden_message" in _MSG


# ── isolation ───────────────────────────────────────────────────────────────

def test_one_forbidden_message_is_skipped_and_the_page_has_the_rest(gm):
    _fill(gm)
    gm.bad["m2"] = (403, FORBIDDEN)
    page = run(_adapter().list(B.Scope(container="INBOX"), None, 50))
    assert len(page.items) == 5 and page.failed == [("g:m2", "mail.forbidden_message")]


def test_a_message_that_stays_throttled_is_skipped_after_the_retries(gm):
    _fill(gm)
    gm.bad["m3"] = (403, RATE)
    page = run(_adapter().list(B.Scope(container="INBOX"), None, 50))
    assert len(page.items) == 5 and page.failed == [("g:m3", "mail.rate_limited")]


def test_mixed_transient_429s_recover_inside_the_retries(gm):
    _fill(gm)
    gm.errors += [(429, {}, {})] * 3                       # the first reads are throttled once, then answered
    page = run(_adapter().list(B.Scope(container="INBOX"), None, 50))
    assert len(page.items) == 6 and page.failed == []


def test_a_long_run_of_failures_is_the_mailbox_and_queued_reads_stop_firing(gm):
    n = 100
    _fill(gm, n)
    for i in range(n):
        gm.bad[f"m{i}"] = (429, {})
    with pytest.raises(B.MailError) as e:
        run(_adapter().list(B.Scope(container="INBOX"), None, 100))
    assert e.value.code == "mail.rate_limited"
    reads = len([x for x in gm.log if x[1].startswith("/gmail/v1/users/me/messages/")])
    assert reads <= (gmail_api.FAIL_STREAK + gmail_api.CONCURRENCY) * gmail_api.MAX_ATTEMPTS < n * gmail_api.MAX_ATTEMPTS


def test_a_run_of_forbidden_messages_is_gaps_not_an_outage(gm):
    _fill(gm, 30)
    for i in range(30):
        gm.bad[f"m{i}"] = (403, FORBIDDEN)
    page = run(_adapter().list(B.Scope(container="INBOX"), None, 50))
    assert page.items == [] and len(page.failed) == 30


def test_forbidden_messages_do_not_hide_a_throttle_streak_nor_count_toward_it(gm):
    _fill(gm, 40)
    for i in range(0, 40, 2):
        gm.bad[f"m{i}"] = (403, FORBIDDEN)
        gm.bad[f"m{i + 1}"] = (429, {})
    with pytest.raises(B.MailError) as e:
        run(_adapter().list(B.Scope(container="INBOX"), None, 50))
    assert e.value.code == "mail.rate_limited"


def test_a_throttled_listing_fails_the_mailbox_with_rate_limited(gm):
    _fill(gm)
    gm.list_error = (429, {})
    with pytest.raises(B.MailError) as e:
        run(_adapter().list(B.Scope(container="INBOX"), None, 50))
    assert e.value.code == "mail.rate_limited"


# ── the sync: partial, gaps, recovery ───────────────────────────────────────

def test_first_fill_with_bad_messages_ends_idle_partial_with_counted_gaps_then_recovers(gm, st):
    _fill(gm, 8)
    gm.bad["m1"], gm.bad["m4"] = (403, FORBIDDEN), (403, RATE)
    be = _adapter()
    _sync(be, st)
    s = V.status_of(st)
    assert st.get_state("cursor") and s["partial"] is True and s["gaps"] == 2
    assert s["gap_reasons"] == {"mail.forbidden_message": 1, "mail.rate_limited": 1}
    assert st.get("g:m0") is not None and st.get("g:m1") is None and st.get("g:m2") is not None
    assert {"op": "get", "status": 403, "reason": "forbidden", "count": 1} in s["last_errors"]
    assert V.coverage_of(st)["sync_gaps"] == 2
    gm.bad.pop("m4")                                          # the throttle passes: the next sync reads it again
    _sync(be, st)
    s = V.status_of(st)
    assert st.get("g:m4") is not None and s["gaps"] == 1 and s["partial"] is True
    gm.bad.pop("m1")
    _sync(be, st)
    s = V.status_of(st)
    assert st.get("g:m1") is not None and s["gaps"] == 0 and s["partial"] is False


def test_the_reset_path_does_not_forget_a_message_it_could_not_read(gm, st):
    _fill(gm, 5)
    be = _adapter()
    _sync(be, st)
    assert st.get("g:m2") is not None
    gm.bad["m2"] = (403, FORBIDDEN)
    gm.history = {"history": [], "historyId": "600"}
    st.set_state(cursor="1")
    gm.history_pages = None
    orig = be.be.changes

    async def gone(since):
        raise gmail_errors.HistoryGone("old")
    be.be.changes = gone
    _sync(be, st)
    be.be.changes = orig
    assert st.get("g:m2") is not None, "an unreadable message is not a vanished one"


def test_a_throttled_mailbox_is_error_rate_limited_and_the_sweep_retries_it(gm, st, monkeypatch):
    _fill(gm, 30)
    for i in range(30):
        gm.bad[f"m{i}"] = (429, {})
    be = _adapter()
    box = _box()
    st.set_state(state="syncing")
    with pytest.raises(B.MailError):
        _sync(be, st, box)
    st.set_state(state="error", error="mail.rate_limited", error_at=str(int(time.time())))
    assert V.sync_retry_due(st) is False                      # just failed: not yet
    assert V.sync_retry_due(st, now=time.time() + V.SYNC_RETRY_S + 1) is True
    st.set_state(error="mail.needs_reauth")
    assert V.sync_retry_due(st, now=time.time() + 99999) is False, "a dead key is for the person, not the sweep"
    st.set_state(state="error", error="mail.rate_limited", error_at=str(int(time.time() - 2000)))
    called = []

    async def boxes_of(_u):
        return [SimpleNamespace(user="erin", id="box", supported=True)]

    async def fake_sync(b, force=False):
        called.append((b.id, force))
        return {}
    monkeypatch.setattr(V, "boxes_of", boxes_of)
    monkeypatch.setattr(V, "mode_of", lambda _b: ("index", None))
    monkeypatch.setattr(V, "store_for", lambda _b: st)
    monkeypatch.setattr(V, "sync", fake_sync)
    monkeypatch.setattr(S, "exists", lambda *_a: True)
    assert run(worker.run_pass(["erin"])) == []
    assert called == [("box", True)]
    st.set_state(state="idle", error="")
    called.clear()
    run(worker.run_pass(["erin"]))
    assert called == []


def test_a_sync_that_died_midway_is_taken_again_after_a_while(st):
    st.set_state(state="syncing", sync_at=str(int(time.time() - V.SYNCING_STALE_S - 5)))
    assert V.sync_retry_due(st) is True
    st.set_state(sync_at=str(int(time.time())))
    assert V.sync_retry_due(st) is False


def test_the_full_sync_recovers_the_error_state_on_its_own(gm, st, monkeypatch):
    _fill(gm, 4)
    gm.list_error = (429, {})
    box = _box()
    monkeypatch.setattr(V, "mode_of", lambda _b: ("index", None))
    monkeypatch.setattr(V, "store_for", lambda _b: st)
    monkeypatch.setattr(V, "backend_for", lambda _b, _be=_adapter(): _be)
    s = run(V.sync(box, force=True))
    assert s["state"] == "error" and s["error"] == "mail.rate_limited"
    assert s["last_errors"] == [{"op": "list", "status": 429, "reason": "-", "count": gmail_api.MAX_ATTEMPTS}]
    gm.list_error = None
    s = run(V.sync(box, force=True))
    assert s["state"] == "idle" and s["error"] is None and s["partial"] is False
    assert s["last_errors"] == [], "the counters of a clean sync do not carry the old failures"


# ── diagnostics ─────────────────────────────────────────────────────────────

def test_counters_and_logs_have_status_reason_and_operation_but_no_id_address_or_subject(gm, caplog):
    _fill(gm)
    gm.bad["m2"] = (403, FORBIDDEN)
    be = _adapter()
    with caplog.at_level(logging.INFO, logger="brain-assist.gmail"):
        run(be.list(B.Scope(container="INBOX"), None, 50))
        run(be.list(B.Scope(container="INBOX"), None, 50))
    assert be.error_counters() == [{"op": "get", "status": 403, "reason": "forbidden", "count": 2}]
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "403" in text and "forbidden" in text and "get" in text
    for leak in ("m2", "g:m2", "owner@example.test", "Invented", "ya29"):
        assert leak not in text
    assert len([r for r in caplog.records if "forbidden" in r.getMessage()]) == 1, "once per distinct triple per minute"


def test_the_operation_is_named_by_the_endpoint_never_by_the_path():
    assert [gmail_api.op_of(p) for p in ("/messages", "/messages/abc", "/messages/abc/attachments/zz", "/threads/t1",
                                          "/history", "/labels", "/profile")] == \
        ["list", "get", "attachment", "thread", "history", "labels", "profile"]
