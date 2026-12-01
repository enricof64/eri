# SPDX-License-Identifier: AGPL-3.0-only
"""The mailbox connection test against in-process fake IMAP/SMTP servers."""
import json
import os
import sys
from pathlib import Path

import pytest

_PACKAGES = Path(__file__).resolve().parents[1]
if str(_PACKAGES) not in sys.path:
    sys.path.insert(0, str(_PACKAGES))

from brain_core import _mailfake as mf, mail_check  # noqa: E402

OPEN = lambda ip: True                                   # noqa: E731  (test servers are on loopback)
RES = lambda host, port: ["127.0.0.1"]                   # noqa: E731


def cfg(imap, smtp, tls=True, **kw):
    sec = "tls" if tls else "starttls"
    r = {"address": mf.USER, "login": mf.USER, "password": mf.PASSWORD, "auth": "app_password",
         "imap_host": mf.HOST, "imap_port": imap.port, "imap_security": sec,
         "smtp_host": mf.HOST, "smtp_port": smtp.port, "smtp_security": sec}
    r.update(kw)
    return r


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    global _MP
    _MP = monkeypatch


def run(r, i, s, **kw):
    _MP.setenv("MAIL_EXTRA_IMAP_PORTS", str(i.port))
    _MP.setenv("MAIL_EXTRA_SMTP_PORTS", str(s.port))
    kw.setdefault("resolver", RES)
    kw.setdefault("policy", OPEN)
    kw.setdefault("ssl_context", i.client_ctx())
    kw.setdefault("timeout", 3)
    return mail_check.run(r, **kw)


def test_success_implicit_tls_reads_nothing():
    i = mf.FakeIMAP("ok", True)
    s = mf.FakeSMTP("ok", True, cert=i.cert)
    with i, s:
        out = run(cfg(i, s), i, s)
    assert out["ok"] and out["imap"] == "ok" and out["smtp"] == "ok"
    assert set(i.commands) <= {"CAPABILITY", "LOGIN", "LOGOUT"}
    assert "LOGIN" in i.commands and "LOGOUT" in i.commands
    assert set(s.commands) <= {"EHLO", "AUTH", "QUIT"}


def test_success_starttls_and_never_clear_login():
    i = mf.FakeIMAP("ok", False)
    s = mf.FakeSMTP("ok", False, cert=i.cert)
    with i, s:
        out = run(cfg(i, s, tls=False), i, s)
    assert out["ok"], out
    assert "LOGIN-IN-CLEAR" not in i.commands and "AUTH-IN-CLEAR" not in s.commands
    assert not ({"SELECT", "EXAMINE", "LIST", "FETCH", "SEARCH"} & set(i.commands))
    assert not ({"MAIL", "RCPT", "DATA"} & set(s.commands))


def test_wrong_password_and_app_password_hint():
    i = mf.FakeIMAP("bad_password", True)
    s = mf.FakeSMTP("bad_password", True, cert=i.cert)
    with i, s:
        out = run(cfg(i, s), i, s)
    assert (out["ok"], out["reason"], out["hint"]) == (False, "rejected", "rejected")
    i = mf.FakeIMAP("app_password", True)
    s = mf.FakeSMTP("app_password", True, cert=i.cert)
    with i, s:
        out = run(cfg(i, s), i, s)
    assert out["reason"] == "rejected" and out["hint"] == "app_password_required"
    assert out["imap"] == out["smtp"] == "app_password_required"


def test_untrusted_certificate_is_tls_failure():
    i = mf.FakeIMAP("ok", True)
    s = mf.FakeSMTP("ok", True, cert=i.cert)
    with i, s:
        import ssl
        out = run(cfg(i, s), i, s, ssl_context=ssl.create_default_context())
    assert out["reason"] == "tls" and out["imap"] == "tls" and out["smtp"] == "tls"
    assert "LOGIN" not in i.commands


def test_hostname_mismatch_is_refused():
    i = mf.FakeIMAP("ok", True)
    s = mf.FakeSMTP("ok", True, cert=i.cert)
    with i, s:
        out = run(cfg(i, s, imap_host="other.test", smtp_host="other.test"), i, s)
    assert out["reason"] == "tls" and "LOGIN" not in i.commands


def test_no_starttls_means_refuse_not_clear_login():
    i = mf.FakeIMAP("no_starttls", False)
    s = mf.FakeSMTP("no_starttls", False, cert=i.cert)
    with i, s:
        out = run(cfg(i, s, tls=False), i, s)
    assert not out["ok"] and out["reason"] == "tls"
    assert "LOGIN" not in i.commands and "AUTH" not in s.commands


def test_timeout():
    i = mf.FakeIMAP("hang", True)
    s = mf.FakeSMTP("hang", True, cert=i.cert)
    with i, s:
        out = run(cfg(i, s), i, s, timeout=0.5)
    assert out["reason"] == "timeout" and out["imap"] == "timeout"


def test_drip_feed_server_cannot_outlive_the_deadline():
    import time
    i = mf.FakeIMAP("drip", True)
    s = mf.FakeSMTP("drip", True, cert=i.cert)
    with i, s:
        t0 = time.monotonic()
        out = run(cfg(i, s), i, s, timeout=5, deadline=1.0)
        took = time.monotonic() - t0
    assert took < 3.0, took
    assert out["ok"] is False and out["reason"] == "timeout"


def test_no_secret_in_result():
    i = mf.FakeIMAP("bad_password", True)
    s = mf.FakeSMTP("bad_password", True, cert=i.cert)
    with i, s:
        out = run(cfg(i, s), i, s)
    assert mf.PASSWORD not in json.dumps(out)
    assert set(out) <= {"ok", "reason", "imap", "smtp", "hint"}


@pytest.mark.parametrize("ip", ["127.0.0.1", "::1", "10.1.2.3", "172.18.0.5", "192.168.0.10",
                                "100.64.0.9", "169.254.169.254", "0.0.0.0", "::ffff:10.0.0.1",
                                "::ffff:127.0.0.1", "fe80::1", "224.0.0.1"])
def test_ssrf_refused_and_no_connection_made(ip):
    i = mf.FakeIMAP("ok", True)
    s = mf.FakeSMTP("ok", True, cert=i.cert)
    with i, s:
        out = run(cfg(i, s), i, s, resolver=lambda h, p: [ip], policy=mail_check.default_policy)
    assert out["reason"] == "blocked" and out["imap"] == out["smtp"] == "blocked"
    assert i.commands == [] and s.commands == []


def test_mixed_answers_are_refused_dns_rebinding_shape():
    r = lambda h, p: ["93.184.216.34", "10.0.0.1"]       # noqa: E731
    with pytest.raises(mail_check._Code) as e:
        mail_check.pin("x.example", 993, r, mail_check.default_policy)
    assert e.value.code == "blocked"


def test_public_address_passes_and_unresolvable_is_unreachable():
    assert mail_check.pin("x.example", 993, lambda h, p: ["93.184.216.34"], mail_check.default_policy) == "93.184.216.34"
    def boom(h, p):
        raise OSError("nope")
    with pytest.raises(mail_check._Code) as e:
        mail_check.pin("x.example", 993, boom, mail_check.default_policy)
    assert e.value.code == "unreachable"


def test_operator_may_allow_private_but_never_loopback_or_metadata(monkeypatch):
    monkeypatch.setenv("MAIL_ALLOW_PRIVATE_CIDRS", "10.0.0.0/8, 127.0.0.0/8, 169.254.0.0/16")
    import ipaddress
    ok = lambda a: mail_check.default_policy(ipaddress.ip_address(a))      # noqa: E731
    assert ok("10.2.3.4")
    assert not ok("127.0.0.1") and not ok("169.254.169.254") and not ok("192.168.0.1")


def test_ports_outside_the_list_are_refused():
    r = {"address": "a@b.example", "login": "a@b.example", "password": "p", "auth": "app_password",
         "imap_host": "imap.example.org", "imap_port": 22, "smtp_host": "smtp.example.org", "smtp_port": 25}
    out = mail_check.run(r, resolver=RES, policy=OPEN)
    assert out["reason"] == "bad_config"


def test_oauth2_declared_but_unavailable_and_incomplete():
    r = {"address": "a@b.example", "login": "a@b.example", "password": "", "auth": "oauth2",
         "imap_host": "h", "imap_port": 993, "smtp_host": "h", "smtp_port": 465}
    assert mail_check.run(r)["reason"] == "bad_config"
    r["auth"] = "app_password"
    assert mail_check.run(r)["reason"] == "incomplete"


def test_classify_auth():
    c = mail_check.classify_auth
    assert c(b"[ALERT] Application-specific password required") == "app_password_required"
    assert c("5.7.9 Application-specific password required") == "app_password_required"
    assert c("[ALERT] IMAP access is disabled for your domain") == "imap_disabled"
    assert c(b"[AUTHENTICATIONFAILED] Invalid credentials") == "rejected"
