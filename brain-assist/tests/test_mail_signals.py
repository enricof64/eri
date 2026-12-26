# SPDX-License-Identifier: MPL-2.0
"""ERI Mail M9 slice 6: the deterministic phishing signals. Invented data only (example.* names)."""
from types import SimpleNamespace as NS

import pytest

from assist.mailclient import signals as G
from test_mail_client_routes import env, get, IM  # noqa: F401
from _mailfakes import make_eml


def sig(**kw):
    base = dict(from_name="Ada", from_addr="ada@example.org", headers={}, text="", html=None, attachments=())
    base.update(kw)
    return G.analyze(**base)


def codes(found):
    return [s["code"] for s in found]


def test_a_plain_message_has_no_signal():
    assert sig(headers={"Authentication-Results": "mx; spf=pass; dkim=pass; dmarc=pass"}, text="See https://example.org/page", html='<a href="https://www.example.org/x">example.org</a>') == []


def test_display_name_with_another_address_and_a_reply_to_elsewhere():
    assert codes(sig(from_name="support@bank.example.net", from_addr="x@example.org")) == ["name_has_other_address"]
    assert codes(sig(from_name="support@example.org")) == []                                       # same domain: fine
    f = sig(headers={"Reply-To": "Ada <ada@other.example.net>"})
    assert codes(f) == ["reply_to_differs"] and f[0]["detail"] == "other.example.net"
    assert sig(headers={"Reply-To": "ada@mail.example.org"}) == []                                  # a subdomain of the sender's own


def test_authentication_failures_and_its_absence():
    assert sig(headers={"Authentication-Results": "mx; spf=fail; dkim=pass; dmarc=fail"})[0] == {"code": "auth_failed", "level": "warn", "detail": "SPF, DMARC"}
    assert codes(sig(headers={"Authentication-Results": "mx; none"})) == ["auth_absent"]
    assert sig(headers={}) == []                                                                    # no header at all: nothing to say


@pytest.mark.parametrize("host,code", [("xn--exmple-cua.org", "link_punycode"), ("exarnple.org", "link_lookalike"), ("examp1e.org", "link_lookalike"),
                                       ("203.0.113.9", "link_ip_host"), ("exаmple.org", "link_mixed_script")])
def test_link_hosts(host, code):
    assert code in codes(sig(text=f"Open https://{host}/login now"))


def test_a_link_whose_text_shows_another_host_than_its_target():
    f = sig(html='<a href="https://evil.badhost.net/x">https://www.example.org/account</a>')
    assert codes(f) == ["link_text_differs"] and f[0]["detail"] == "www.example.org -> evil.badhost.net"
    assert sig(html='<a href="https://www.example.org/x">https://www.example.org/account</a>') == []
    assert sig(html='<a href="https://evil.badhost.net/x">Click here</a>') == []                    # no host written in the text: nothing to compare


def test_a_shared_mail_domain_is_not_a_lookalike_target():
    assert "link_lookalike" not in codes(sig(from_addr="ada@gmail.com", text="https://gmai1.com/x"))                    # no brand claim to compare to  # privacy-guard: allow


def test_attachments_that_run():
    a = lambda n: NS(name=n)  # noqa: E731
    assert codes(sig(attachments=[a("invoice.pdf.exe")])) == ["attachment_double_extension"]
    assert codes(sig(attachments=[a("setup.exe"), a("macro.docm"), a("photo.jpg"), a("notes.pdf")])) == ["attachment_runs", "attachment_runs"]


def test_hostile_markup_and_volume_do_not_break_it_and_the_list_is_bounded():
    assert isinstance(sig(html="<a href=" + "x" * 50 + "<<<<" * 1000), list)
    many = " ".join(f"https://xn--a{i}.example.net/" for i in range(200))
    assert len(sig(text=many)) <= 12


# ── over HTTP ───────────────────────────────────────────────────────────────

@pytest.fixture
def risky(env, monkeypatch):  # noqa: F811
    env.imap.add("INBOX", 80, make_eml(frm="Bank <help@bank.example.net>", subject="Your account", msgid="<r80@bank.example.net>", date="2026-12-20 09:00:00",
                                       text="Verify at https://xn--exmple-cua.example.net/login",
                                       extra={"Reply-To": "scam@other.example.org"}), flags=())
    monkeypatch.setenv("MAIL_SIGNALS_ENABLED", "1")
    return env


def _id(client):
    return next(i["id"] for i in get(client, f"/mailboxes/{IM.name}/messages").json()["items"] if i["subject"] == "Your account")


def test_the_route_returns_facts_and_is_off_by_default(client, risky, monkeypatch):
    mid = _id(client)
    r = get(client, f"/mailboxes/{IM.name}/messages/{mid}/signals")
    assert r.status_code == 200 and {"reply_to_differs", "link_punycode"} <= set(codes(r.json()["signals"]))
    assert "Verify at" not in r.text
    assert get(client, "/features").json()["signals"] is True
    monkeypatch.delenv("MAIL_SIGNALS_ENABLED")
    r = get(client, f"/mailboxes/{IM.name}/messages/{mid}/signals")
    assert r.status_code == 404 and r.json()["error"]["code"] == "mail.signals_disabled"


def test_person_only(client, risky):
    mid = _id(client)
    for tok in ("sbmcp_all", "sbmcp_lan", "sbmcp_x_pi", "sbmcp_bot"):
        r = get(client, f"/mailboxes/{IM.name}/messages/{mid}/signals", tok)
        assert r.status_code == 403 and r.json()["error"]["code"] == "mail.person_only", tok
