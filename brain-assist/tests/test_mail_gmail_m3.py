# SPDX-License-Identifier: MPL-2.0
"""ERI Mail M3, Gmail: a stale history id is reconciled by ids (only what the store lacks is read) and every read is charged to a
per-account unit budget. A fake Gmail over an httpx MockTransport; invented mail only."""
import base64
import os
import secrets

import httpx
import pytest

from assist import gmail_api, gmail_errors
from assist.mailclient import backend as B, service as V, store as S
from assist.mailclient.adapters.gmail import GmailAdapter
from test_gmail_api import gmsg
from test_mail_gmail_403 import PerMsg, _adapter, _box, _fill, run  # their helpers


class Unread(PerMsg):
    """PerMsg plus `is:unread` in `q` and a switch for «Google dropped the history» (404)."""
    gone = False

    def answer(self, req, q):
        p = req.url.path.removeprefix("/gmail/v1/users/me")
        if p == "/history" and self.gone:
            return httpx.Response(404, json={"error": {"code": 404, "errors": [{"reason": "notFound"}]}})
        if p == "/messages" and "is:unread" in (q.get("q") or [""])[0]:
            ids = [i for i in self.order if "UNREAD" in self.msgs[i]["labelIds"]]
            if "INBOX" in q.get("labelIds", []):
                ids = [i for i in ids if "INBOX" in self.msgs[i]["labelIds"]]
            return httpx.Response(200, json={"messages": [{"id": i, "threadId": self.msgs[i]["threadId"]} for i in ids]})
        return super().answer(req, q)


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


@pytest.fixture
def gm(monkeypatch):
    from assist import gmail_token
    g = Unread()
    monkeypatch.setattr(gmail_api, "http_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(g.handler)))

    async def tok(user, account_id, *, fresh=False):
        return "ya29.access"
    monkeypatch.setattr(gmail_token, "fetch_token", tok)
    return g


def sync(be, st):
    be.gaps.take()
    run(V._sync_inbox(_box(), be, st, retried=[]))


def gets(gm):
    return [p for _m, p, _q in gm.log if p.rsplit("/", 1)[-1].startswith("m") and "/messages/" in p]


def test_a_dropped_history_is_reconciled_by_ids_and_reads_only_what_is_new(gm, st):
    _fill(gm, 6)
    be = _adapter()
    sync(be, st)                                                    # first fill: 6 messages
    assert len(st.all_ids()) == 6
    version = int(st.get_state("version", "0"))
    gm.add(gmsg("m6", subject="Invented 6"))
    gm.add(gmsg("m7", subject="Invented 7"))
    gm.order.remove("m0")                                            # m0 left the Inbox elsewhere
    del gm.msgs["m0"]
    gm.msgs["m1"]["labelIds"] = ["INBOX"]                            # m1 was read on the phone
    gm.msgs["m2"]["labelIds"] = ["INBOX", "STARRED"]                 # m2 got a star there
    gm.gone = True
    gm.log.clear()
    sync(be, st)
    assert sorted(gets(gm)) == ["/gmail/v1/users/me/messages/m6", "/gmail/v1/users/me/messages/m7"]   # nothing already held was read again
    assert set(st.all_ids()) == {f"g:m{i}" for i in range(1, 8)}
    assert int(st.get_state("version", "0")) > version
    items = {i["id"]: i for i in st.list(container="INBOX", limit=50)[0]}
    assert "seen" in items["g:m1"]["flags"] and "seen" not in items["g:m3"]["flags"]
    assert "flagged" in items["g:m2"]["flags"]


def test_a_partial_listing_never_wipes_what_it_did_not_reach(gm, st, monkeypatch):
    _fill(gm, 6)
    be = _adapter()
    sync(be, st)
    monkeypatch.setattr(V, "first_fill", lambda: 3)                  # the window listed is smaller than the store
    gm.gone = True
    sync(be, st)
    assert len(st.all_ids()) == 6


def test_list_ids_costs_pages_not_messages(gm):
    _fill(gm, 5)
    ids, whole = run(_adapter().list_ids(B.Scope(container="INBOX"), 3))
    assert ids == ["g:m0", "g:m1", "g:m2"] and whole is False
    ids, whole = run(_adapter().list_ids(B.Scope(container="INBOX"), 50))
    assert len(ids) == 5 and whole is True
    assert not [p for _m, p, _q in gm.log if "/messages/m" in p]


# ── the unit budget ─────────────────────────────────────────────────────────

class Clock:
    t = 100.0

    def __call__(self):
        return self.t


def test_the_budget_refills_with_time_and_waits_for_a_debt():
    clk = Clock()
    b = gmail_api.UnitBudget(600, clock=clk)                          # 10 units a second, a burst of 300
    assert b.wait_for(300) == 0
    b.charge(300)
    assert b.wait_for(20) == pytest.approx(2.0)                       # 20 units at 10/s
    clk.t += 5
    assert b.wait_for(20) == 0 and b.state()["available"] == 50
    b.charge(1000)                                                    # a debt: the next caller waits for it
    assert b.wait_for(1) > 90


def test_every_read_is_charged_by_its_operation_and_the_budget_is_per_account(gm, monkeypatch):
    monkeypatch.setattr(gmail_api, "_BUDGETS", {})
    monkeypatch.setattr(gmail_api, "UNITS_PER_MIN", 6000)
    gm.add(gmsg("m0"))
    c = gmail_api.GmailReadClient("erin", "acc-a")
    other = gmail_api.GmailReadClient("erin", "acc-b")
    assert c.budget is not other.budget and c.budget is gmail_api.GmailReadClient("erin", "acc-a").budget
    run(c.profile())
    run(c.messages_list(label_ids=["INBOX"]))
    run(c.message_metadata("m0"))
    run(c.message_full("m0"))
    assert c.budget.spent == 1 + 5 + 20 + 60 and other.budget.spent == 0
    run(c.history_list("400"))
    assert c.budget.spent == 86 + 2


def test_an_empty_budget_pauses_before_sending_anything(gm, monkeypatch):
    monkeypatch.setattr(gmail_api, "_BUDGETS", {})
    monkeypatch.setattr(gmail_api, "UNITS_PER_MIN", 60)               # 1 unit a second
    gm.add(gmsg("m0"))
    sleeps = []

    async def rec(s):
        sleeps.append(s)
    monkeypatch.setattr(gmail_api, "_sleep", rec)
    c = gmail_api.GmailReadClient("erin", "acc-a")
    run(c.message_metadata("m0"))                                     # 20 of the 60 burst units
    run(c.message_metadata("m0"))
    run(c.message_metadata("m0"))                                     # exactly the burst: no wait yet
    assert sleeps == []
    n = len(gm.log)
    run(c.message_metadata("m0"))                                     # 20 more units, 20 s of refill: a short wait, then it goes
    assert len(gm.log) == n + 1 and sleeps and 15 < sleeps[-1] < 21
    monkeypatch.setattr(gmail_api, "UNIT_WAIT_S", 5)
    n = len(gm.log)
    with pytest.raises(gmail_errors.RateLimited):                     # the debt is longer than we are willing to wait
        run(c.message_metadata("m0"))
    assert len(gm.log) == n                                           # and nothing was sent
    assert any(op == "budget" for (op, _s, _r) in c.stats)


def test_the_adapter_reports_a_spent_budget_as_a_stable_quota_code(gm, monkeypatch):
    monkeypatch.setattr(gmail_api, "_BUDGETS", {})
    monkeypatch.setattr(gmail_api, "UNITS_PER_MIN", 60)
    monkeypatch.setattr(gmail_api, "UNIT_WAIT_S", 1)
    gm.add(gmsg("m0"))
    ad = GmailAdapter("erin", "acc-q", email="owner@example.test")
    for _ in range(3):
        run(ad.message("g:m0", fetch="metadata"))
    with pytest.raises(B.MailError) as ei:
        run(ad.message("g:m0", fetch="metadata"))
    assert ei.value.code == "mail.rate_limited"


def test_no_budget_when_it_is_set_to_zero(monkeypatch):
    b = gmail_api.UnitBudget(0)
    b.charge(10 ** 6)
    assert b.wait_for(10 ** 6) == 0 and b.spent == 10 ** 6
