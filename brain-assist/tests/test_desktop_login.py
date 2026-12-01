# SPDX-License-Identifier: AGPL-3.0-only
"""Sign in ERI Desktop through the system browser (SPEC §208): the handoff of
the web session and the claim of the app. Fictional users only."""
import httpx
import pytest

from assist import desktop_login
from conftest import bearer

SECRET = "s" * 40
EMAILS = {"alice@example.org": {"user_id": "alice", "scopes": ["alice", "home"]},
          "bob@example.org": {"user_id": "bob", "scopes": ["bob", "home"]}}
USERS = [{"user_id": "alice", "display_name": "Alice", "kind": "human"},
         {"user_id": "bob", "display_name": "Bob", "kind": "human"},
         {"user_id": "home", "display_name": "Home", "kind": "shared"}]
# RFC 7636 appendix B
RFC_VERIFIER = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
RFC_CHALLENGE = "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"
V2 = "v" * 43
SESSION = "_oauth2_proxy=AbC123xyz|def; theme=dark"


@pytest.fixture(autouse=True)
def clean():
    desktop_login.reset()
    yield
    desktop_login.reset()


@pytest.fixture
def web(fake, monkeypatch):
    monkeypatch.setenv("ASSIST_PROXY_SECRET", SECRET)
    monkeypatch.delenv("DESKTOP_COOKIE_PREFIXES", raising=False)
    monkeypatch.delenv("DESKTOP_COOKIE_MAX_AGE_HOURS", raising=False)
    fake.users = [dict(u) for u in USERS]

    def by_email(req):
        from urllib.parse import unquote
        return httpx.Response(200, json=EMAILS.get(unquote(req.url.path.rsplit("/", 1)[-1]),
                                                   {"user_id": None, "scopes": []}))
    for e in list(EMAILS) + ["eve@example.org"]:
        fake.routes[f"GET mem0/v1/users/by-email/{e}"] = by_email
    return fake


def hdr(email="alice@example.org", source="oidc", cookie=SESSION):
    h = {"X-Brain-Proxy-Secret": SECRET, "X-Forwarded-Email": email}
    if source is not None:
        h["X-Brain-Identity-Source"] = source
    if cookie is not None:
        h["Cookie"] = cookie
    return h


def handoff(client, challenge=RFC_CHALLENGE, **kw):
    return client.post("/v1/desktop/handoff", json={"challenge": challenge}, headers=hdr(**kw))


def claim(client, ticket, verifier=RFC_VERIFIER):
    return client.post("/v1/desktop/claim", json={"ticket": ticket, "verifier": verifier})


def test_s256_vector_of_rfc_7636():
    assert desktop_login.b64url_sha256(RFC_VERIFIER) == RFC_CHALLENGE


def test_happy_path(client, web):
    r = handoff(client)
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    ticket = r.json()["ticket"]
    assert desktop_login.TOKEN_RE.match(ticket)
    c = claim(client, ticket)
    assert c.status_code == 200, c.text
    assert c.headers["cache-control"] == "no-store"
    assert c.json() == {"cookies": [{"name": "_oauth2_proxy", "value": "AbC123xyz|def", "max_age": 720 * 3600}]}


def test_cookie_prefix_filter(client, web, monkeypatch):
    cookie = ("theme=dark; _oauth2_proxy_0=aaa; _oauth2_proxy_1=bbb; _oauth2_proxy_csrf=zzz; "
              "_oauth2_proxyX=no; other_oauth2_proxy=no; _oauth2_chat=ccc; sid=secret")
    t = handoff(client, cookie=cookie).json()["ticket"]
    names = [c["name"] for c in claim(client, t).json()["cookies"]]
    assert names == ["_oauth2_proxy_0", "_oauth2_proxy_1", "_oauth2_chat"]
    monkeypatch.setenv("DESKTOP_COOKIE_PREFIXES", "_oauth2_chat")
    t = handoff(client, cookie=cookie).json()["ticket"]
    assert [c["name"] for c in claim(client, t).json()["cookies"]] == ["_oauth2_chat"]


def test_cookie_parsing_is_robust():
    f = desktop_login.session_cookies
    allowed = ("_oauth2_proxy",)
    assert f("bad cookie; _oauth2_proxy=ok", allowed) == [("_oauth2_proxy", "ok")]
    assert f('_oauth2_proxy="quoted"', allowed) == []                 # a double quote is not a cookie-octet
    assert f("_oauth2_proxy=a b", allowed) == []
    assert f("_oauth2_proxy=" + "a" * 4097, allowed) == []
    assert f("_oauth2_proxy=", allowed) == []
    assert f("_oauth2_proxy=one; _oauth2_proxy=two", allowed) == [("_oauth2_proxy", "one")]
    assert f("", allowed) == [] and f(None, allowed) == []


def test_max_age_from_env(client, web, monkeypatch):
    monkeypatch.setenv("DESKTOP_COOKIE_MAX_AGE_HOURS", "24")
    t = handoff(client).json()["ticket"]
    assert claim(client, t).json()["cookies"][0]["max_age"] == 24 * 3600


def test_wrong_verifier_burns_the_ticket(client, web):
    t = handoff(client).json()["ticket"]
    bad = claim(client, t, verifier=V2)
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "desktop.claim_refused"
    again = claim(client, t)                       # the right verifier, too late
    assert again.status_code == 400 and again.json() == bad.json()
    assert again.headers["cache-control"] == "no-store"


def test_ticket_is_single_use(client, web):
    t = handoff(client).json()["ticket"]
    assert claim(client, t).status_code == 200
    assert claim(client, t).status_code == 400


def test_expired_ticket(client, web, monkeypatch):
    t = handoff(client).json()["ticket"]
    real = desktop_login.time.time
    monkeypatch.setattr(desktop_login.time, "time", lambda: real() + desktop_login.TICKET_TTL_S + 1)
    r = claim(client, t)
    assert r.status_code == 400 and r.json()["error"]["code"] == "desktop.claim_refused"


def test_all_refusals_look_the_same(client, web):
    t = handoff(client).json()["ticket"]
    answers = [claim(client, "u" * 43).json(),                   # unknown
               claim(client, t, verifier=V2).json(),             # wrong verifier
               claim(client, t).json(),                          # burnt
               claim(client, "short").json(),                    # malformed
               client.post("/v1/desktop/claim", content=b"not json").json(),
               client.post("/v1/desktop/claim", json=[1]).json(),
               client.post("/v1/desktop/claim", content=b"x" * 5000).json()]
    assert all(a == answers[0] for a in answers)


def test_claim_needs_no_credentials_and_echoes_nothing(client, web):
    r = client.post("/v1/desktop/claim", json={"ticket": "u" * 43, "verifier": "SECRETVERIFIERSECRETVERIFIERSECRETVERIFIER"})
    assert r.status_code == 400
    assert "SECRETVERIFIER" not in r.text


def test_handoff_refuses_what_is_not_a_web_session(client, web):
    # no identity at all
    r = client.post("/v1/desktop/handoff", json={"challenge": RFC_CHALLENGE}, headers={"Cookie": SESSION})
    assert r.status_code == 401
    # unknown e-mail
    assert handoff(client, email="eve@example.org").status_code == 401
    # the LAN identity (no login) and a source-less identity
    assert handoff(client, source="lan").status_code in (401, 403)
    r = handoff(client, source=None)
    assert r.status_code == 403 and r.json()["error"]["code"] == "desktop.web_only"
    # wrong proxy secret: the e-mail is not believed
    h = hdr()
    h["X-Brain-Proxy-Secret"] = "x" * 40
    assert client.post("/v1/desktop/handoff", json={"challenge": RFC_CHALLENGE}, headers=h).status_code == 401
    assert not desktop_login._tickets


def test_handoff_refuses_a_bearer_token(client, web):
    r = client.post("/v1/desktop/handoff", json={"challenge": RFC_CHALLENGE},
                    headers={**bearer("sbmcp_" + "a" * 20), "Cookie": SESSION})
    assert r.status_code in (401, 403)
    assert not desktop_login._tickets


def test_handoff_needs_the_session_cookie(client, web):
    for cookie in (None, "theme=dark", "_oauth2_proxy_csrf=abc"):
        r = handoff(client, cookie=cookie)
        assert r.status_code == 403 and r.json()["error"]["code"] == "desktop.no_session_cookie"
    assert not desktop_login._tickets


def test_challenge_is_validated(client, web):
    for bad in ("", "short", "!" * 43, "a" * 44):
        assert handoff(client, challenge=bad).status_code in (400, 422)
    assert client.post("/v1/desktop/handoff", json={}, headers=hdr()).status_code == 422


def test_cross_site_handoff_is_refused(client, web):
    h = {**hdr(), "Host": "brain.example.org", "Origin": "https://evil.example"}
    r = client.post("/v1/desktop/handoff", json={"challenge": RFC_CHALLENGE}, headers=h)
    assert r.status_code == 403 and not desktop_login._tickets


def test_per_person_cap(client, web):
    for _ in range(desktop_login.PER_PERSON):
        assert handoff(client).status_code == 200
    r = handoff(client)
    assert r.status_code == 429 and r.json()["error"]["code"] == "desktop.too_many"
    assert handoff(client, email="bob@example.org").status_code == 200      # somebody else is unaffected


def test_cap_frees_up_when_tickets_are_used_or_expire(client, web, monkeypatch):
    ts = [handoff(client).json()["ticket"] for _ in range(desktop_login.PER_PERSON)]
    assert claim(client, ts[0]).status_code == 200
    assert handoff(client).status_code == 200
    real = desktop_login.time.time
    monkeypatch.setattr(desktop_login.time, "time", lambda: real() + desktop_login.TICKET_TTL_S + 1)
    assert handoff(client).status_code == 200


def test_claim_rate_limit(client, web):
    codes = [claim(client, "u" * 43).status_code for _ in range(desktop_login.CLAIM_PER_IP + 3)]
    assert codes[:desktop_login.CLAIM_PER_IP] == [400] * desktop_login.CLAIM_PER_IP
    assert set(codes[desktop_login.CLAIM_PER_IP:]) == {429}
    t = None
    # even the right ticket is not looked at while limited
    desktop_login.reset()
    t = handoff(client).json()["ticket"]
    for _ in range(desktop_login.CLAIM_PER_IP):
        claim(client, "u" * 43)
    assert claim(client, t).status_code == 429


def test_nothing_secret_in_the_logs(client, web, caplog):
    import logging
    caplog.set_level(logging.DEBUG)
    t = handoff(client).json()["ticket"]
    claim(client, t, verifier=V2)
    t2 = handoff(client).json()["ticket"]
    claim(client, t2)
    text = caplog.text
    for secret in (t, t2, RFC_VERIFIER, V2, "AbC123xyz", RFC_CHALLENGE):
        assert secret not in text


def test_claim_mints_a_device_only_when_computer_use_is_on(client, web, tmp_path, monkeypatch):
    """SPEC (desktop computer use, phase 2): off by default; on, the claim answer carries a device token, once."""
    from assist import desktops
    monkeypatch.setenv("DESKTOP_DEVICES_STORE", str(tmp_path / "d.sqlite"))
    monkeypatch.delenv("DESKTOP_COMPUTER_ENABLED", raising=False)
    t = handoff(client).json()["ticket"]
    assert "device" not in claim(client, t).json()
    monkeypatch.setenv("DESKTOP_COMPUTER_ENABLED", "1")
    t = handoff(client).json()["ticket"]
    dev = claim(client, t).json()["device"]
    assert desktops.lookup(dev["token"])["user_id"] == "alice" and dev["id"].startswith("dsk_")
