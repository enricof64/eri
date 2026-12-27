# SPDX-License-Identifier: MPL-2.0
"""The mail filter over HTTP and inside the sync: person-only, ownership, the flag, the contract of the app, the hooks.
Invented mail at example.test only; the providers are fakes."""
import asyncio

import pytest

from assist.mailclient import service as V
from assist.mailclient.ai import triage as TR
from assist.mailclient.filtering import db, runtime as R
from conftest import bearer
from test_mail_client_routes import GM, IM, get  # noqa: F401
from test_mail_client_routes import env  # noqa: F401
from test_mail_filter import AR_FAIL, LURE, box, env_of

pytestmark = pytest.mark.usefixtures("env")


@pytest.fixture(autouse=True)
def filt(tmp_path, monkeypatch):
    monkeypatch.setenv("MAIL_FILTER_DB", str(tmp_path / "filter.sqlite"))
    monkeypatch.setenv("MAIL_FILTER_ENABLED", "1")
    monkeypatch.delenv("MAIL_FILTER_SORT", raising=False)
    db.reset()


def call(client, method, path, body=None, tok="sbmcp_erin"):
    kw = {"json": body} if body is not None else {}
    return client.request(method, "/v1/mail/filter" + path, headers=bearer(tok), **kw)


def test_the_feature_flag_is_in_the_features_list_and_follows_the_switch(client, monkeypatch):
    assert get(client, "/features").json()["mail_filter"] is True
    monkeypatch.setenv("MAIL_FILTER_ENABLED", "0")
    assert get(client, "/features").json()["mail_filter"] is False
    for m, p, b in (("GET", f"/status?account_id={IM.name}", None), ("GET", f"/policy?account_id={IM.name}", None), ("GET", "/report", None),
                    ("PUT", "/policy", {"account_id": IM.name, "notify": "none"}),
                    ("POST", "/feedback", {"account_id": IM.name, "message_id": "x", "action": "spam"})):
        r = call(client, m, p, b)
        assert r.status_code == 404 and r.json()["error"]["code"] == "mail.feature_off"


def test_revert_still_answers_when_the_operator_switched_the_filter_off(client, monkeypatch):
    monkeypatch.setenv("MAIL_FILTER_ENABLED", "0")
    assert call(client, "POST", "/revert", {"account_id": IM.name}).status_code == 200


def test_auth_and_ownership(client):
    assert client.get(f"/v1/mail/filter/status?account_id={IM.name}").status_code in (401, 403)
    assert call(client, "GET", f"/status?account_id={IM.name}", tok="sbmcp_bot").status_code in (403, 404)       # an agent token is not a person
    assert call(client, "GET", f"/status?account_id={IM.name}", tok="sbmcp_frank").status_code == 404           # another person's mailbox
    assert call(client, "PUT", "/policy", {"account_id": IM.name, "notify": "none"}, tok="sbmcp_frank").status_code == 404
    assert call(client, "POST", "/feedback", {"account_id": IM.name, "message_id": "x", "action": "spam"}, tok="sbmcp_frank").status_code == 404
    assert call(client, "POST", "/revert", {"account_id": IM.name}, tok="sbmcp_frank").status_code == 404
    assert call(client, "GET", "/status?account_id=nope").status_code == 404


def test_policy_round_trip_status_contract_and_the_sort_release(client):
    p = call(client, "GET", f"/policy?account_id={IM.name}").json()
    assert (p["mode"], p["notify"], p["live_notify"], p["live_sort"]) == ("tag_only", "all", False, False) and p["operator"] == {"sort_released": False}
    r = call(client, "PUT", "/policy", {"account_id": IM.name, "notify": "important_only", "always_notify": ["Mum@Example.test"], "shadow_days": 7})
    assert r.status_code == 200 and r.json()["always_notify"][0]["kind"] == "sender" and r.json()["always_notify"][0]["id"].startswith("h:")
    assert "example.test" not in r.text.lower()
    s = call(client, "GET", f"/status?account_id={IM.name}").json()
    assert s["mode"] == "tag_only" and s["notify"] == "important_only" and s["live"] is False
    assert set(s["shadow"]) >= {"since", "counts", "agreement", "label_share"} and s["model"] == "local_only"
    assert call(client, "PUT", "/policy", {"account_id": IM.name, "mode": "delete"}).status_code == 422
    assert call(client, "PUT", "/policy", {"account_id": IM.name, "surprise": 1}).status_code == 422
    sorty = call(client, "PUT", "/policy", {"account_id": IM.name, "mode": "sort", "live_sort": True})
    assert sorty.status_code == 409 and sorty.json()["error"]["code"] == "mail.filter_sort_off"           # the operator has not released it
    assert call(client, "GET", f"/policy?account_id={GM.name}").json()["notify"] == "all"                    # per mailbox
    assert call(client, "GET", "/report").json()["mailboxes"][0]["shadow"]["counts"]["seen"] == 0
    assert call(client, "GET", f"/sorted?account_id={IM.name}").json() == {"account_id": IM.name, "items": []}
    assert call(client, "GET", f"/sorted?account_id={IM.name}", tok="sbmcp_frank").status_code == 404


def test_feedback_validates_and_a_revert_with_nothing_sorted_is_a_no_op(client):
    r = call(client, "POST", "/feedback", {"account_id": IM.name, "message_id": "i:nothing", "action": "spam"})
    assert r.status_code == 404 and r.json()["error"]["code"] == "mail.filter_unknown_message"
    assert call(client, "POST", "/feedback", {"account_id": IM.name, "message_id": "i:x", "action": "delete_it"}).status_code in (404, 422)
    assert call(client, "POST", "/feedback", {"account_id": IM.name, "message_id": "bad id!", "action": "spam"}).status_code == 404
    rv = call(client, "POST", "/revert", {"account_id": IM.name})                  # works with the filter's own flag off too: never trap mail
    assert rv.status_code == 200 and rv.json() == {"reverted": 0, "failed": 0, "remaining": 0}


def test_the_sync_stores_the_facts_and_the_live_smart_inbox_now_sees_authentication(world_unused=None):
    # observe() runs where the headers are, through the sync's own store step
    b = box()
    e = env_of("m1", frm="Bank <help@bank.example.org>", subject="Account", snippet=LURE, headers={"Authentication-Results": AR_FAIL})
    asyncio.run(V._put(b, _NullStore(), [e]))
    f = db.fact_get("erin", "box", "m1")
    assert f["label"] == "phishing_suspected" and f["hf"]["auth"]["spf"] == "fail"
    stored = {"id": "m1", "from_name": "Bank", "from_addr": "help@bank.example.org", "subject": "Account", "text": LURE, "list_id": "", "list_unsubscribe": "",
              "auth": {}, "reply_to": "", "is_contact": False, "replied_before": False}
    assert TR.prefilter(TR.signals(stored)) is None                                   # what the M6 path saw before: nothing
    R.enrich("erin", b, [stored])
    assert TR.prefilter(TR.signals(stored))[0] == "phishing_suspected"                # now the code rule fires on live mail
    r = asyncio.run(TR.classify("erin", b, stored, annotate=False))
    assert r["label"] == "phishing_suspected" and r["layer"] == 1 and r["usage"] == {"prompt": 0, "completion": 0}


class _NullStore:
    """Just enough of a store for `_put`: it records the upserts."""
    class _Bulk:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def bulk(self):
        return self._Bulk()

    def upsert(self, e, v):
        return 1
