# SPDX-License-Identifier: MPL-2.0
"""`POST /v1/files/session` (assist/files_session.py): the ERI app token for a short-lived ERI Files token. Invented names."""
import base64
import hashlib
import json

import pytest

from assist import files_session
from assist.mcp_client import broker
from brain_core import files_session as spec

TOK = "sbmcp_" + "a" * 40


@pytest.fixture(autouse=True)
def _key(tmp_path, monkeypatch):
    monkeypatch.setenv("MCP_BROKER_KEY_FILE", str(tmp_path / "k.pem"))
    broker.reset()
    files_session.reset()
    yield
    broker.reset()
    files_session.reset()


def _tok(fake, token=TOK, scope="ada+family", allowed=("ada", "family"), **extra):
    h = hashlib.sha256(token.encode()).hexdigest()
    fake.tokens[h] = {"valid": True, "name": "app-ada", "user_scope": scope, "allowed_scopes": list(allowed),
                      "primary": "ada", **extra}
    return {"Authorization": f"Bearer {token}"}


def _keys():
    jw = broker.jwks()["keys"][0]
    return {jw["kid"]: base64.urlsafe_b64decode(jw["x"] + "=" * (-len(jw["x"]) % 4))}


def _claims(t):
    return json.loads(base64.urlsafe_b64decode(t.split(".")[1] + "=="))


def test_the_session_is_a_short_signed_assertion_for_the_person(client, fake):
    r = client.post("/v1/files/session", headers=_tok(fake))
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    out = r.json()
    import time
    c = spec.verify(out["token"], keys=_keys(), now=time.time())     # the reference verifier the Files server is held to
    assert c["sub"] == "ada" and c["aud"] == "eri-files" and c["rd"] == ["ada", "family"] and "ada" in c["wr"]
    assert 120 <= c["exp"] - c["iat"] <= 900 and out["expires_in"] == c["exp"] - c["iat"]
    assert TOK not in out["token"] and TOK not in json.dumps(c)
    assert c["dev"] == files_session.device_id(TOK) and len(c["dev"]) == 24
    # two sessions are two assertions
    t2 = client.post("/v1/files/session", headers=_tok(fake)).json()["token"]
    assert _claims(t2)["jti"] != c["jti"]


def test_a_reader_grant_never_becomes_write(client, fake, monkeypatch):
    # the person reads "bob" through a grant: it is in rd, and only what the registry lets them write is in wr
    h = _tok(fake, scope="ada", allowed=("ada", "bob"))
    out = client.post("/v1/files/session", headers=h).json()
    c = _claims(out["token"])
    assert "bob" in c["rd"] and "bob" not in c["wr"]


def test_the_service_credential_has_no_person(client, fake):
    r = client.post("/v1/files/session", headers=_tok(fake, token="sbmcp_" + "s" * 40, scope="all", allowed=("all",)))
    assert r.status_code == 403 and r.json()["error"]["code"] == "files_session.no_person"


def test_a_token_narrowed_to_some_capabilities_cannot_mint(client, fake):
    for i, extra in enumerate(({"capabilities": ["chat"]}, {"capabilities": ["files"]}, {"project_id": "p1"})):
        r = client.post("/v1/files/session", headers=_tok(fake, token="sbmcp_" + str(i) * 40, **extra))
        assert r.status_code == 403 and r.json()["error"]["code"] == "auth.narrowed_token", extra


def test_without_a_valid_token_nothing_is_signed(client, fake):
    assert client.post("/v1/files/session").status_code == 401
    assert client.post("/v1/files/session", headers={"Authorization": "Bearer sbmcp_" + "z" * 40}).status_code == 401
    assert client.post("/v1/files/session", headers={"Authorization": "Bearer erif_abc"}).status_code == 401


def test_it_is_rate_limited_per_person(client, fake, monkeypatch):
    monkeypatch.setenv("FILES_SESSION_PER_MIN", "3")
    h = _tok(fake)
    codes = [client.post("/v1/files/session", headers=h).status_code for _ in range(5)]
    assert codes == [200, 200, 200, 429, 429]


def test_the_lifetime_is_clamped_and_the_audience_is_configurable(client, fake, monkeypatch):
    monkeypatch.setenv("FILES_SESSION_TTL_S", "99999")
    monkeypatch.setenv("FILES_SESSION_AUDIENCE", "eri-files-test")
    c = _claims(client.post("/v1/files/session", headers=_tok(fake)).json()["token"])
    assert c["exp"] - c["iat"] == 900 and c["aud"] == "eri-files-test"


def test_a_broker_identity_is_not_a_files_session_and_the_other_way_round(client, fake):
    import time
    now = time.time()
    broker_tok = broker.sign({"iss": "second-brain", "sub": "ada", "aud": "https://tool.example.test", "iat": int(now),
                              "exp": int(now) + 120, "jti": "j"})
    with pytest.raises(spec.SessionError) as e:
        spec.verify(broker_tok, keys=_keys(), now=now)
    assert e.value.code == "typ"
    # the same claims a tool server could forge by reusing a broker token's: signed with the broker typ, refused
    forged = broker.sign({"iss": "second-brain", "aud": "eri-files", "sub": "ada", "dev": "d", "rd": ["ada"], "wr": ["ada"],
                          "iat": int(now), "nbf": int(now), "exp": int(now) + 300, "jti": "j"})
    with pytest.raises(spec.SessionError) as e:
        spec.verify(forged, keys=_keys(), now=now)
    assert e.value.code == "typ"


def test_the_audit_line_has_no_secret(client, fake, caplog):
    caplog.set_level("INFO", logger="brain-assist.files-session")
    client.post("/v1/files/session", headers=_tok(fake))
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "sub=ada" in text and TOK not in text and "eyJ" not in text


# ── the delegated session of the filing assistant (SPEC §999.7) ─────────────

def _delegated_world(fake, tmp_path, monkeypatch, enabled=True):
    from assist.filing import store as F
    monkeypatch.setenv("FILING_SETTINGS_STORE", str(tmp_path / "filing.json"))
    monkeypatch.setenv("FILING_MODE", "propose")
    fake.users = [{"user_id": "ada", "display_name": "Ada", "kind": "human", "memberships": ["family"]}]
    from assist import brain
    brain.reset_cache()
    if enabled:
        import asyncio
        asyncio.run(F.put("ada", {"enabled": True, "spaces": {"personal-ada": {"allow": True}, "family-space": {"allow": True}, "closed": {"allow": False}}}, "app"))


def test_a_delegated_session_is_the_persons_scopes_narrowed_and_only_with_consent(fake, tmp_path, monkeypatch):
    import time
    _delegated_world(fake, tmp_path, monkeypatch)
    out = files_session.mint_delegated("ada", ["family-space", "personal-ada"], time.time())
    c = _claims(out["token"])
    assert c["sub"] == "ada" and c["agt"] == "filing" and c["sp"] == ["family-space", "personal-ada"] and set(c["ops"]) == set(files_session.DELEGATED_OPS)
    assert c["exp"] - c["iat"] == 300 and "ada" in c["wr"] and c["dev"].startswith("filing-")
    spec.verify(out["token"], keys=_keys(), now=time.time())            # the reference verifier still accepts it as a session
    read_only = files_session.mint_delegated("ada", ["personal-ada"], time.time(), ops=["read"])
    assert _claims(read_only["token"])["ops"] == ["read"]


@pytest.mark.parametrize("spaces,ops,status,code", [
    (["closed"], None, 403, "filing.space_not_allowed"), (["unknown"], None, 403, "filing.space_not_allowed"), ([], None, 403, "filing.space_not_allowed"),
    (["Personal-Ada"], None, 403, "filing.space_not_allowed"), (["personal-ada"], ["delete_everything"], 422, "files_session.ops"), (["personal-ada"], [], 422, "files_session.ops"),
])
def test_a_delegated_session_never_covers_a_space_the_person_did_not_allow_or_an_operation_that_does_not_exist(fake, tmp_path, monkeypatch, spaces, ops, status, code):
    import time
    from assist.errors import ApiError
    _delegated_world(fake, tmp_path, monkeypatch)
    with pytest.raises(ApiError) as e:
        files_session.mint_delegated("ada", spaces, time.time(), **({} if ops is None else {"ops": ops}))
    assert e.value.status_code == status and e.value.code == code


def test_no_consent_no_session_and_off_means_off(fake, tmp_path, monkeypatch):
    import time
    from assist.errors import ApiError
    _delegated_world(fake, tmp_path, monkeypatch, enabled=False)
    with pytest.raises(ApiError) as e:
        files_session.mint_delegated("ada", ["personal-ada"], time.time())
    assert e.value.code == "filing.not_enabled"
    monkeypatch.setenv("FILING_MODE", "off")
    with pytest.raises(ApiError) as e:
        files_session.mint_delegated("ada", ["personal-ada"], time.time())
    assert e.value.code == "filing.off"
    with pytest.raises(ApiError) as e:
        files_session.mint_delegated("ada", ["personal-ada"], time.time(), purpose="other")
    assert e.value.code == "files_session.purpose"
