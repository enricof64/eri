# SPDX-License-Identifier: MPL-2.0
"""Unit tests for brain_core.auth — no network, no database, no containers.

    python3 -m pytest packages/brain_core/auth/test_auth.py -q

Il registro utenti e la verifica dei token MCP sono callable iniettate: i test
passano dizionari letterali, quindi nulla qui tocca Postgres o l'ambiente.
"""
import os
import sys

import pytest

# Rende importabile brain_core.* senza installare il pacchetto: l'albero non è
# ancora montato in nessun container, quindi non esiste un site-packages dove
# cercarlo.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

from brain_core.auth.actor import (  # noqa: E402
    SCOPE_ALL,
    VIA_ADMIN_TOKEN,
    VIA_MCP_TOKEN,
    VIA_OIDC,
    VIA_SERVICE_TOKEN,
    Actor,
    ActorResolver,
    AuthConfig,
    HTTPException,
    Registry,
)
from brain_core.auth.headers import strip_forwarded, bearer, lower_headers  # noqa: E402

ADMIN_TOKEN = "admin-secret-token"
REST_TOKEN = "rest-service-token"

# Registro finto: stessa forma di eri-brain-api.registry().
REGISTRY = {
    "primary": "alice",
    "users": {
        "alice": {"user_id": "alice", "kind": "human", "active": True,
                   "is_admin": True, "emails": ["owner@example.com"]},
        "bob": {"user_id": "bob", "kind": "human", "active": True,
                   "is_admin": False, "emails": ["Bob@example.com"]},
        "family": {"user_id": "family", "kind": "shared", "active": True,
                   "is_admin": False, "emails": []},
        "helper": {"user_id": "helper", "kind": "agent", "active": True,
                   "is_admin": False, "emails": []},
        "vecchio": {"user_id": "vecchio", "kind": "human", "active": False,
                    "is_admin": True, "emails": ["vecchio@example.com"]},
    },
    "groups": {"alice": ["family"], "bob": ["family"], "helper": ["family"]},
}


def reader():
    return REGISTRY


def make_resolver(*, trust=False, admin=ADMIN_TOKEN, rest=REST_TOKEN,
                  verifier=None, anonymous=False):
    cfg = AuthConfig(admin_token=admin, rest_token=rest,
                     trust_identity_header=trust, allow_anonymous=anonymous)
    return ActorResolver(reader, config=cfg, mcp_verifier=verifier)


def mcp_ok(scope="alice+family", primary="alice", allowed=None):
    def _verify(token):
        return {"valid": True, "name": "test-client", "user_scope": scope,
                "allowed_scopes": allowed if allowed is not None
                else [p for p in scope.split("+") if p],
                "primary": primary}
    return _verify


# ── 1. l'identità non attendibile viene ignorata ─────────────────────────────

def test_identity_ignored_when_not_trusted():
    """Senza BRAIN_TRUST_IDENTITY_HEADER l'email non vale nulla: chi non ha
    altre credenziali resta non autenticato."""
    r = make_resolver(trust=False)
    with pytest.raises(HTTPException) as e:
        r.resolve_headers({"X-Forwarded-Email": "owner@example.com"})
    assert e.value.status_code == 403


def test_untrusted_identity_cannot_downgrade_admin_token():
    """Email spoofata + token admin valido: l'email va ignorata e l'attore
    resta l'amministratore, non 'bob'."""
    r = make_resolver(trust=False)
    act = r.resolve_headers({"X-Forwarded-Email": "Bob@example.com",
                             "X-Admin-Token": ADMIN_TOKEN})
    assert (act.user_id, act.is_admin, act.via) == ("alice", True, VIA_ADMIN_TOKEN)


def test_untrusted_identity_cannot_impersonate_over_service_token():
    """Con il solo token di servizio, un'email iniettata non cambia l'attore."""
    r = make_resolver(trust=False)
    act = r.resolve_headers({"X-Forwarded-Email": "Bob@example.com",
                             "Authorization": f"Bearer {REST_TOKEN}"})
    assert act.via == VIA_SERVICE_TOKEN and act.user_id == "alice"


# ── 2. token di amministrazione ──────────────────────────────────────────────

def test_admin_token_grants_admin():
    act = make_resolver().resolve_headers({"X-Admin-Token": ADMIN_TOKEN})
    assert act.is_admin and act.via == VIA_ADMIN_TOKEN and act.unrestricted


def test_wrong_admin_token_denied():
    with pytest.raises(HTTPException) as e:
        make_resolver().resolve_headers({"X-Admin-Token": "sbagliato"})
    assert e.value.status_code == 403


def test_non_ascii_admin_token_is_403_not_a_crash():
    """compare_digest on str raises TypeError for non-ASCII (latin-1 headers): refuse cleanly."""
    with pytest.raises(HTTPException) as e:
        make_resolver().resolve_headers({"X-Admin-Token": "caf\u00e9"})
    assert e.value.status_code == 403


def test_non_ascii_bearer_is_not_the_service_token():
    with pytest.raises(HTTPException) as e:
        make_resolver().resolve_headers({"Authorization": "Bearer caf\u00e9"})
    assert e.value.status_code in (401, 403)


def test_admin_token_disabled_when_unset():
    """Se BRAIN_ADMIN_TOKEN non è configurato il meccanismo è spento: un header
    qualsiasi non deve diventare una credenziale valida."""
    with pytest.raises(HTTPException):
        make_resolver(admin="").resolve_headers({"X-Admin-Token": "qualsiasi"})


def test_header_names_are_case_insensitive():
    act = make_resolver().resolve_headers({"x-ADMIN-token": ADMIN_TOKEN})
    assert act.is_admin


# ── 3. l'identità vince sul token ────────────────────────────────────────────

def test_identity_beats_admin_token():
    """Il caso che giustifica l'intero ordine di precedenza: dietro il proxy il
    token viene iniettato sempre, quindi se vincesse lui Bob — che non è
    amministratrice — risulterebbe amministratrice."""
    r = make_resolver(trust=True)
    act = r.resolve_headers({"X-Forwarded-Email": "bob@example.com",
                             "X-Admin-Token": ADMIN_TOKEN})
    assert act.user_id == "bob"
    assert act.is_admin is False
    assert act.via == VIA_OIDC


def test_identity_beats_mcp_and_service_token():
    r = make_resolver(trust=True, verifier=mcp_ok("bob"))
    act = r.resolve_headers({"X-Forwarded-Email": "owner@example.com",
                             "Authorization": "Bearer sbmcp_abc"})
    assert act.via == VIA_OIDC and act.user_id == "alice" and act.is_admin


def test_trusted_identity_keeps_real_admin_flag():
    act = make_resolver(trust=True).resolve_headers(
        {"X-Forwarded-Email": "owner@example.com"})
    assert act.user_id == "alice" and act.is_admin and act.email


def test_unknown_email_is_denied_not_downgraded():
    """Un'email autenticata dal proxy ma non nel registro deve dare 403, non
    ricadere sul token admin (sarebbe una promozione, non un fallback)."""
    r = make_resolver(trust=True)
    with pytest.raises(HTTPException) as e:
        r.resolve_headers({"X-Forwarded-Email": "estraneo@example.com",
                           "X-Admin-Token": ADMIN_TOKEN})
    assert e.value.status_code == 403


def test_deactivated_user_is_denied():
    """La disattivazione è l'unica revoca possibile sull'identità OIDC."""
    r = make_resolver(trust=True)
    with pytest.raises(HTTPException):
        r.resolve_headers({"X-Forwarded-Email": "vecchio@example.com"})


# ── 4. un non-amministratore non può agire su un altro utente ────────────────

def test_non_admin_cannot_touch_other_user():
    act = make_resolver(trust=True).resolve_headers(
        {"X-Forwarded-Email": "bob@example.com"})
    assert act.ensure_self_or_admin("bob") == "bob"
    with pytest.raises(HTTPException) as e:
        act.ensure_self_or_admin("alice")
    assert e.value.status_code == 403


def test_admin_can_touch_other_user():
    act = make_resolver(trust=True).resolve_headers(
        {"X-Forwarded-Email": "owner@example.com"})
    assert act.ensure_self_or_admin("bob") == "bob"


def test_non_admin_shared_scope_is_data_only():
    """Bob vede i dati di 'family' (scope) ma non ne gestisce i collegamenti
    (self-or-admin): sono due domande diverse e restano separate."""
    act = make_resolver(trust=True).resolve_headers(
        {"X-Forwarded-Email": "bob@example.com"})
    assert act.ensure_scope("family") == "family"
    with pytest.raises(HTTPException):
        act.ensure_self_or_admin("family")


def test_group_expansion_includes_shared_and_agents():
    act = make_resolver(trust=True).resolve_headers(
        {"X-Forwarded-Email": "bob@example.com"})
    assert set(act.scopes) == {"bob", "family", "helper"}
    assert act.scopes[0] == "bob"  # il primo è sempre l'identità


def test_service_token_is_not_admin():
    """Il token di servizio ce l'hanno tutti i container: dà scope pieno sui
    dati, mai i privilegi di registro."""
    act = make_resolver().resolve_headers({"Authorization": f"Bearer {REST_TOKEN}"})
    assert act.via == VIA_SERVICE_TOKEN and act.unrestricted
    assert act.is_admin is False
    with pytest.raises(HTTPException):
        act.ensure_admin()


# ── 5. scope del token MCP ───────────────────────────────────────────────────

def test_mcp_scope_allows_only_its_users():
    r = make_resolver(verifier=mcp_ok("alice+family"))
    act = r.resolve_headers({"Authorization": "Bearer sbmcp_deadbeef"})
    assert act.via == VIA_MCP_TOKEN and act.user_id == "alice"
    assert act.ensure_scope("alice") == "alice"
    assert act.ensure_scope("family") == "family"
    with pytest.raises(HTTPException) as e:
        act.ensure_scope("bob")
    assert e.value.status_code == 403


def test_mcp_scope_all_is_unrestricted_but_not_admin():
    r = make_resolver(verifier=mcp_ok(SCOPE_ALL, allowed=[SCOPE_ALL]))
    act = r.resolve_headers({"Authorization": "Bearer sbmcp_x"})
    assert act.unrestricted and act.allows("bob")
    assert act.is_admin is False


def test_mcp_uses_registry_expanded_allowed_scopes():
    """Se il verificatore restituisce allowed_scopes (già espanso dal registro)
    è quello a vincere sulla stringa user_scope."""
    r = make_resolver(verifier=mcp_ok("bob", allowed=["bob", "family", "helper"]))
    act = r.resolve_headers({"Authorization": "Bearer sbmcp_x"})
    assert act.allows("helper") and not act.allows("alice")


def test_invalid_mcp_token_denied():
    r = make_resolver(verifier=lambda t: {"valid": False})
    with pytest.raises(HTTPException) as e:
        r.resolve_headers({"Authorization": "Bearer sbmcp_revocato"})
    assert e.value.status_code == 403


def test_mcp_verifier_failure_is_fail_closed():
    def boom(_):
        raise RuntimeError("postgres down")
    r = make_resolver(verifier=boom)
    with pytest.raises(HTTPException) as e:
        r.resolve_headers({"Authorization": "Bearer sbmcp_x"})
    assert e.value.status_code == 503


def test_mcp_token_without_verifier_is_denied_not_ignored():
    """Senza verificatore un sbmcp_ non deve ricadere sul ramo successivo e
    farsi trattare come richiesta priva di credenziali."""
    r = make_resolver(verifier=None)
    with pytest.raises(HTTPException) as e:
        r.resolve_headers({"Authorization": "Bearer sbmcp_x"})
    assert e.value.status_code == 403


def test_mcp_empty_scope_is_denied():
    r = make_resolver(verifier=lambda t: {"valid": True, "user_scope": "",
                                          "allowed_scopes": []})
    with pytest.raises(HTTPException):
        r.resolve_headers({"Authorization": "Bearer sbmcp_x"})


def test_mcp_token_of_a_deactivated_person_is_denied_not_reread_from_user_scope():
    """H1 (audit 2026-12): the verdict of a person deactivated after the token was issued has no allowed_scopes;
    the declared "bob+family" must not be turned back into a permission."""
    for verdict in ({"valid": True, "user_scope": "bob+family", "allowed_scopes": []},
                    {"valid": True, "user_scope": "bob+family"}):
        r = make_resolver(verifier=lambda t, v=verdict: v)
        with pytest.raises(HTTPException) as e:
            r.resolve_headers({"Authorization": "Bearer sbmcp_x"})
        assert e.value.status_code == 403
    # `all` keeps working for a verifier that does not spell out the expansion
    ok = make_resolver(verifier=lambda t: {"valid": True, "user_scope": "all"})
    assert ok.resolve_headers({"Authorization": "Bearer sbmcp_x"}).unrestricted


# ── nessuna credenziale ──────────────────────────────────────────────────────

def test_no_credentials_denied_by_default():
    with pytest.raises(HTTPException) as e:
        make_resolver().resolve_headers({})
    assert e.value.status_code == 403


def test_anonymous_mode_when_explicitly_enabled():
    act = make_resolver(anonymous=True).resolve_headers({})
    assert act.user_id == "alice" and act.is_admin is False
    assert "family" in act.scopes


# ── headers.strip_forwarded ──────────────────────────────────────────────────

def test_strip_forwarded_removes_identity_headers():
    cleaned = strip_forwarded({
        "X-Forwarded-Email": "attaccante@example.com",
        "X-Forwarded-User": "attaccante",
        "X-Auth-Request-Email": "attaccante@example.com",
        "Authorization": "Bearer x",
        "Content-Type": "application/json",
    })
    assert cleaned == {"authorization": "Bearer x",
                       "content-type": "application/json"}


def test_strip_forwarded_accepts_pairs():
    assert strip_forwarded([("X-Forwarded-For", "1.2.3.4"), ("Accept", "*/*")]) \
        == {"accept": "*/*"}


def test_stripped_headers_no_longer_authenticate():
    """Prova end-to-end della difesa: dopo la pulizia, la stessa richiesta non
    autentica più nessuno anche con l'header di identità considerato fidato."""
    r = make_resolver(trust=True)
    raw = {"X-Forwarded-Email": "owner@example.com"}
    assert r.resolve_headers(raw).user_id == "alice"
    with pytest.raises(HTTPException):
        r.resolve_headers(strip_forwarded(raw))


def test_bearer_parsing():
    assert bearer(lower_headers({"Authorization": "Bearer  abc "})) == "abc"
    assert bearer(lower_headers({"Authorization": "bEaReR abc"})) == "abc"
    assert bearer(lower_headers({"Authorization": "Basic abc"})) == ""
    assert bearer({}) == ""


# ── Registry / Actor ─────────────────────────────────────────────────────────

def test_registry_lookup_helpers():
    reg = Registry(reader)
    assert reg.by_email("owner@example.com") == "alice"
    assert reg.by_email("vecchio@example.com") == ""   # disattivato
    assert reg.by_email("") == ""
    assert reg.merge_scopes("alice") == ["alice", "family"]


def test_actor_is_immutable():
    act = Actor(user_id="alice", scopes=["alice"])
    with pytest.raises(Exception):
        act.user_id = "bob"


def test_actor_as_dict_matches_legacy_shape():
    act = make_resolver().resolve_headers({"X-Admin-Token": ADMIN_TOKEN})
    d = act.as_dict()
    assert set(d) == {"user_id", "is_admin", "via", "email", "scopes"}


def test_config_from_env_is_fail_closed_by_default():
    cfg = AuthConfig.from_env({})
    assert cfg.trust_identity_header is False
    assert cfg.allow_anonymous is False
    # trusting the header without a proxy secret: still "requested", but unsigned identity is not allowed (audit N1)
    c = AuthConfig.from_env({"BRAIN_TRUST_IDENTITY_HEADER": "yes"})
    assert c.trust_identity_header is True and c.allow_unsigned_identity is False and c.proxy_secret == ""
    assert AuthConfig.from_env({"BRAIN_TRUST_IDENTITY_HEADER": "yes",
                                "BRAIN_PROXY_SECRET": PROXY_SECRET}) \
        .trust_identity_header is True
    # ASSIST_PROXY_SECRET is the fallback, a short secret is not accepted
    assert AuthConfig.from_env({"BRAIN_TRUST_IDENTITY_HEADER": "1",
                                "ASSIST_PROXY_SECRET": PROXY_SECRET}).proxy_secret == PROXY_SECRET
    c = AuthConfig.from_env({"BRAIN_TRUST_IDENTITY_HEADER": "1", "BRAIN_PROXY_SECRET": "short"})
    assert c.proxy_secret == "" and c.allow_unsigned_identity is False
    # explicit break-glass for closed networks
    assert AuthConfig.from_env({"BRAIN_TRUST_IDENTITY_HEADER": "1",
                                "BRAIN_ALLOW_UNSIGNED_IDENTITY": "1"}).allow_unsigned_identity is True


PROXY_SECRET = "p" * 40


def _signed_resolver():
    cfg = AuthConfig(admin_token=ADMIN_TOKEN, rest_token=REST_TOKEN,
                     trust_identity_header=True, proxy_secret=PROXY_SECRET)
    return ActorResolver(reader, config=cfg)


def test_forged_email_with_token_is_refused_not_ignored():
    """N1: a service-token holder adding the administrator's e-mail must NOT become that administrator, and must
    not be silently treated as the token either (on the dashboard port that token is the injected service one)."""
    r = _signed_resolver()
    for extra in ({}, {"X-Brain-Proxy-Secret": "x" * 40}):
        with pytest.raises(HTTPException) as e:
            r.resolve_headers({"X-Forwarded-Email": "owner@example.com",
                               "Authorization": f"Bearer {REST_TOKEN}", **extra})
        assert e.value.status_code == 403


def test_trust_requested_without_a_secret_never_resolves_to_the_service_actor():
    """A deployment that turned the flag on but has not set the secret yet (upgrade): 403, not escalation."""
    r = ActorResolver(reader, config=AuthConfig.from_env({
        "BRAIN_TRUST_IDENTITY_HEADER": "1", "BRAIN_ADMIN_TOKEN": ADMIN_TOKEN, "BRAIN_REST_TOKEN": REST_TOKEN}))
    with pytest.raises(HTTPException) as e:
        r.resolve_headers({"X-Forwarded-Email": "bob@example.com", "Authorization": f"Bearer {REST_TOKEN}"})
    assert e.value.status_code == 403
    # without the email header (LAN port, scripts) nothing changes
    assert r.resolve_headers({"Authorization": f"Bearer {REST_TOKEN}"}).via != VIA_OIDC


def test_signed_email_is_accepted():
    r = _signed_resolver()
    act = r.resolve_headers({"X-Forwarded-Email": "owner@example.com",
                             "X-Brain-Proxy-Secret": PROXY_SECRET})
    assert (act.user_id, act.is_admin, act.via) == ("alice", True, VIA_OIDC)


# ── dipendenze FastAPI (saltate dove FastAPI non è installato) ───────────────

def test_fastapi_dependencies_end_to_end():
    pytest.importorskip("fastapi")
    from fastapi import Depends, FastAPI
    from fastapi.testclient import TestClient
    from brain_core.auth import deps

    deps.set_resolver(make_resolver(trust=True, verifier=mcp_ok("alice+family")))
    app = FastAPI()

    @app.get("/me")
    def me(act: Actor = Depends(deps.require_actor)):
        return act.as_dict()

    @app.get("/admin")
    def admin_only(act: Actor = Depends(deps.require_admin)):
        return {"ok": True}

    @app.get("/users/{user_id}/services")
    def services(user_id: str, act: Actor = Depends(deps.self_or_admin())):
        return {"user_id": user_id}

    @app.get("/data/{user_id}")
    def data(user_id: str, act: Actor = Depends(deps.require_scope())):
        return {"user_id": user_id}

    c = TestClient(app)
    alice = {"X-Forwarded-Email": "owner@example.com"}
    bob = {"X-Forwarded-Email": "bob@example.com"}

    assert c.get("/me", headers=alice).json()["via"] == VIA_OIDC
    assert c.get("/me").status_code == 403
    assert c.get("/admin", headers=alice).status_code == 200
    assert c.get("/admin", headers=bob).status_code == 403
    assert c.get("/users/bob/services", headers=bob).status_code == 200
    assert c.get("/users/alice/services", headers=bob).status_code == 403
    assert c.get("/users/bob/services", headers=alice).status_code == 200
    assert c.get("/data/family", headers=bob).status_code == 200
    assert c.get("/data/alice", headers=bob).status_code == 403
    deps.set_resolver(None)


def test_unconfigured_resolver_fails_closed():
    pytest.importorskip("fastapi")
    from brain_core.auth import deps
    deps.set_resolver(None)
    with pytest.raises(HTTPException) as e:
        deps.get_resolver()
    assert e.value.status_code == 500
