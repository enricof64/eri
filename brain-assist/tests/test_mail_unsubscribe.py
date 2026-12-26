# SPDX-License-Identifier: MPL-2.0
"""ERI Mail M9 slice 4: the unsubscribe assistant. What the headers offer, the one-click POST (pinned, no redirect, nothing from the
mail), the mailto draft, the flag and the person-only gate. Invented data only."""
import asyncio

import httpx
import pytest

from assist.mailclient import unsub as U
from assist.mcp_client import netguard
from test_mail_client_routes import env, get, IM, GM  # noqa: F401
from test_mail_client_slices import post
from _mailfakes import make_eml

H = {"List-Unsubscribe": "<mailto:Leave@lists.example.net?subject=Stop%20please>, <https://lists.example.net/u/abc123?t=secret-token>",
     "List-Unsubscribe-Post": "List-Unsubscribe=One-Click"}


def run(c):
    return asyncio.run(c)


def test_parse_takes_only_https_and_mailto_and_needs_the_post_header_for_one_click():
    p = U.parse(H)
    assert p["https"] == "https://lists.example.net/u/abc123?t=secret-token" and p["one_click"] is True and p["host"] == "lists.example.net"
    assert p["mailto"] == {"to": "leave@lists.example.net", "subject": "Stop please"}
    no_post = U.parse({"list-unsubscribe": H["List-Unsubscribe"]})
    assert no_post["one_click"] is False and no_post["https"]
    for bad in ("<http://lists.example.net/u>", "<javascript:alert(1)>", "<ftp://x.example.net/>", "<https://user:pw@lists.example.net/u>",
                "<mailto:a@b.example,c@d.example>", "<mailto:not an address>", "garbage", ""):
        q = U.parse({"List-Unsubscribe": bad, "List-Unsubscribe-Post": "List-Unsubscribe=One-Click"})
        assert q["https"] is None and q["mailto"] is None and q["one_click"] is False, bad


def test_the_offer_never_shows_a_full_url():
    o = U.offer(H)
    assert o == {"methods": [{"method": "one_click", "host": "lists.example.net"}, {"method": "mailto", "to": "leave@lists.example.net"}], "link_only": False, "host": "lists.example.net"}
    assert "secret-token" not in repr(o)
    assert U.offer({"List-Unsubscribe": "<https://lists.example.net/u>"}) == {"methods": [], "link_only": True, "host": "lists.example.net"}


@pytest.fixture
def public(monkeypatch):
    monkeypatch.setattr(netguard, "RESOLVER", lambda host, port: ["93.184.216.34"])


def test_one_click_posts_the_fixed_body_to_the_pinned_address_without_cookies_or_referrer(public):
    seen = {}

    def handler(req: httpx.Request):
        seen.update(method=req.method, url=str(req.url), body=req.content, headers=dict(req.headers))
        return httpx.Response(200)
    r = run(U.one_click("https://lists.example.net/u/abc123?t=secret-token", transport=httpx.MockTransport(handler)))
    assert r == {"status": "done"} and seen["method"] == "POST" and seen["body"] == b"List-Unsubscribe=One-Click"
    assert seen["url"].startswith("https://93.184.216.34/u/abc123") and seen["headers"]["host"] == "lists.example.net"
    assert "cookie" not in seen["headers"] and "referer" not in seen["headers"] and seen["headers"]["content-type"] == "application/x-www-form-urlencoded"


@pytest.mark.parametrize("status,expect", [(302, "redirect"), (404, "refused"), (500, "error")])
def test_a_redirect_is_not_followed_and_failures_are_named(public, status, expect):
    t = httpx.MockTransport(lambda req: httpx.Response(status, headers={"Location": "https://elsewhere.example.net/"}))
    assert run(U.one_click("https://lists.example.net/u", transport=t))["status"] == expect


def test_a_non_public_address_and_a_non_https_one_are_refused_before_any_request(monkeypatch):
    sent = []
    t = httpx.MockTransport(lambda req: sent.append(req) or httpx.Response(200))
    for resolved in (["10.0.0.5"], ["127.0.0.1"], ["169.254.169.254"], ["93.184.216.34", "192.168.1.9"]):
        monkeypatch.setattr(netguard, "RESOLVER", lambda host, port, r=resolved: r)
        with pytest.raises(U.Refused) as e:
            run(U.one_click("https://lists.example.net/u", transport=t))
        assert e.value.code == "mail.unsubscribe_blocked"
    with pytest.raises(U.Refused) as e:
        run(U.one_click("http://lists.example.net/u", transport=t))
    assert e.value.code == "mail.unsubscribe_bad_url" and sent == []


# ── over HTTP ───────────────────────────────────────────────────────────────

@pytest.fixture
def news(env, monkeypatch):  # noqa: F811
    env.imap.add("INBOX", 70, make_eml(frm="Shop <news@lists.example.net>", subject="Weekly deals", msgid="<n70@lists.example.net>", date="2026-12-20 09:00:00",
                                       extra={"List-Id": "<weekly.lists.example.net>", **H}), flags=())
    env.imap.add("INBOX", 71, make_eml(subject="Plain", msgid="<p71@example.org>", date="2026-12-20 09:05:00"), flags=())
    monkeypatch.setenv("MAIL_UNSUBSCRIBE_ENABLED", "1")
    monkeypatch.setattr(netguard, "RESOLVER", lambda host, port: ["93.184.216.34"])
    return env


def _id(client, subject):
    return next(i["id"] for i in get(client, f"/mailboxes/{IM.name}/messages").json()["items"] if i["subject"] == subject)


def test_the_routes_are_off_without_the_flag(client, news, monkeypatch):
    mid = _id(client, "Weekly deals")
    monkeypatch.delenv("MAIL_UNSUBSCRIBE_ENABLED")
    r = get(client, f"/mailboxes/{IM.name}/messages/{mid}/unsubscribe")
    assert r.status_code == 404 and r.json()["error"]["code"] == "mail.unsubscribe_disabled"
    assert post(client, f"/mailboxes/{IM.name}/messages/{mid}/unsubscribe", {"method": "mailto"}).status_code == 404
    assert get(client, "/features").json()["unsubscribe"] is False


def test_the_offer_then_the_mailto_draft_which_sends_nothing(client, news):
    mid = _id(client, "Weekly deals")
    o = get(client, f"/mailboxes/{IM.name}/messages/{mid}/unsubscribe").json()
    assert [m["method"] for m in o["methods"]] == ["one_click", "mailto"] and o["sender"] == "news@lists.example.net" and "secret-token" not in str(o)
    r = post(client, f"/mailboxes/{IM.name}/messages/{mid}/unsubscribe", {"method": "mailto"})
    assert r.status_code == 200, r.text
    c = r.json()
    assert c["card"]["state"] == "draft" and c["card"]["to"] == ["leave@lists.example.net"] and c["card"]["subject"] == "Stop please" and c["nonce"]
    plain = _id(client, "Plain")
    assert get(client, f"/mailboxes/{IM.name}/messages/{plain}/unsubscribe").json()["methods"] == []
    n = post(client, f"/mailboxes/{IM.name}/messages/{plain}/unsubscribe", {"method": "mailto"})
    assert n.status_code == 409 and n.json()["error"]["code"] == "mail.unsubscribe_unavailable"
    assert post(client, f"/mailboxes/{IM.name}/messages/{mid}/unsubscribe", {"method": "bulk"}).status_code == 422
    assert get(client, "/features").json()["unsubscribe"] is True


def test_one_click_over_http_posts_once_and_says_what_the_sender_answered(client, news, monkeypatch):
    mid = _id(client, "Weekly deals")
    calls = []

    async def fake(url, transport=None):
        calls.append(url)
        return {"status": "done"}
    monkeypatch.setattr(U, "one_click", fake)
    r = post(client, f"/mailboxes/{IM.name}/messages/{mid}/unsubscribe", {"method": "one_click"})
    assert r.status_code == 200 and r.json() == {"method": "one_click", "host": "lists.example.net", "status": "done"}
    assert calls == ["https://lists.example.net/u/abc123?t=secret-token"]


def test_the_message_json_says_whether_a_way_out_exists_only_with_the_flag(client, news, monkeypatch):
    mid, plain = _id(client, "Weekly deals"), _id(client, "Plain")
    assert get(client, f"/mailboxes/{IM.name}/messages/{mid}").json()["unsubscribe"] is True
    assert get(client, f"/mailboxes/{IM.name}/messages/{plain}").json()["unsubscribe"] is False
    monkeypatch.delenv("MAIL_UNSUBSCRIBE_ENABLED")
    assert "unsubscribe" not in get(client, f"/mailboxes/{IM.name}/messages/{mid}").json()


def test_person_only(client, news):
    mid = _id(client, "Weekly deals")
    for tok in ("sbmcp_all", "sbmcp_lan", "sbmcp_x_pi", "sbmcp_bot"):
        r = get(client, f"/mailboxes/{IM.name}/messages/{mid}/unsubscribe", tok)
        assert r.status_code == 403 and r.json()["error"]["code"] == "mail.person_only", tok
        r = post(client, f"/mailboxes/{IM.name}/messages/{mid}/unsubscribe", {"method": "mailto"}, tok)
        assert r.status_code == 403, tok
