# SPDX-License-Identifier: MPL-2.0
"""Header names used by the Second Brain auth chain, and forwarded-header hygiene.

Everything that decides an identity or a privilege must read its header name
from here: a hard-coded string in a single endpoint is exactly how a rename
turns into a silent authentication bypass.
"""
from __future__ import annotations

from typing import Iterable, Mapping, Union

# ── Nomi degli header ────────────────────────────────────────────────────────
# Sono già in minuscolo perché HTTP/2 li trasmette così e Starlette li
# normalizza allo stesso modo: confrontare sempre in minuscolo evita che un
# client scriva "X-Admin-TOKEN" e scivoli fuori da un controllo case-sensitive.

#: Identità verificata da oauth2-proxy (o equivalente). Credibile SOLO dietro
#: quel proxy: vedi AuthConfig.trust_identity_header.
H_FORWARDED_EMAIL = "x-forwarded-email"
#: Segreto condiviso che il proxy autenticante aggiunge accanto a
#: X-Forwarded-Email: senza, l'email non è credibile (chiunque raggiunga la
#: porta interna potrebbe scriversela). Stesso schema di brain-assist.
H_PROXY_SECRET = "x-brain-proxy-secret"
H_FORWARDED_USER = "x-forwarded-user"
H_FORWARDED_PREFERRED_USERNAME = "x-forwarded-preferred-username"
H_FORWARDED_GROUPS = "x-forwarded-groups"
H_FORWARDED_ACCESS_TOKEN = "x-forwarded-access-token"

#: Token di amministrazione iniettato dal proxy o usato a mano su LAN fidata.
H_ADMIN_TOKEN = "x-admin-token"

#: Bearer: token di servizio fra container (BRAIN_REST_TOKEN) oppure token MCP.
H_AUTHORIZATION = "authorization"

#: Spazio attivo della richiesta (SPEC §50): `personal:<uid>` o `ws_<ulid>`.
#: È un SELETTORE, mai un'autorità: il resolver lo interseca con le
#: appartenenze del chiamante, e un token legato a uno spazio può solo
#: ripeterlo. Con SPACES_ENABLED spento viene ignorato.
H_BRAIN_SPACE = "x-brain-space"

#: Sessione «configura come» (cookie HttpOnly mappato da nginx, solo sulla porta
#: autenticata). È un SELETTORE: vale solo insieme all'identità OIDC
#: dell'amministratore che l'ha aperta.
H_IMPERSONATION = "x-brain-impersonation"

#: Origine della richiesta, scritta da nginx: "lan" sulla porta 8769 non
#: autenticata. Può solo RESTRINGERE (vedi ActorResolver.apply_origin).
H_ORIGIN = "x-brain-origin"

#: Prefisso dei token MCP show-once emessi da /v1/mcp-tokens/.
MCP_TOKEN_PREFIX = "sbmcp_"

#: Longest bearer credential any layer will look at (a real token is ~54 characters). Same value as
#: shared/rest_auth.MAX_TOKEN_LEN: the front door and the resolver agree.
MAX_TOKEN_LEN = 512

#: Prefisso di tutti gli header di inoltro che un proxy deve *sovrascrivere*.
FORWARDED_PREFIX = "x-forwarded-"

#: Header di identità che non hanno il prefisso standard ma valgono lo stesso
#: come asserzione d'identità: vanno ripuliti insieme agli altri.
EXTRA_IDENTITY_HEADERS = frozenset({
    "x-auth-request-email",
    "x-auth-request-user",
    "x-auth-request-preferred-username",
    "x-auth-request-groups",
    "x-auth-request-access-token",
    "x-real-ip",
})

HeadersLike = Union[Mapping[str, str], Iterable[tuple]]


def _pairs(headers: HeadersLike) -> Iterable[tuple]:
    """Normalize a Mapping or an iterable of (name, value) pairs to pairs."""
    items = getattr(headers, "items", None)
    return items() if callable(items) else headers


def is_forwarded(name: str) -> bool:
    """True if `name` is an identity/inoltro header a proxy must not propagate."""
    n = (name or "").strip().lower()
    return n.startswith(FORWARDED_PREFIX) or n in EXTRA_IDENTITY_HEADERS


def strip_forwarded(headers: HeadersLike) -> dict:
    """Return `headers` without any inbound X-Forwarded-* / X-Auth-Request-*.

    Perché serve. `X-Forwarded-Email` vale come identità solo se *nessuno* può
    scriverselo da sé. Un proxy davanti al Second Brain deve quindi
    SOVRASCRIVERE quegli header, mai propagarli: se li lascia passare, il primo
    client che invia `X-Forwarded-Email: alice@…` diventa Alice. È lo schema
    dell'advisory GHSA-7x63-xv5r-3p2x su oauth2-proxy (header smuggling), dove
    header di identità presenti nella richiesta in ingresso arrivavano
    all'upstream senza essere ripuliti.

    Si usa in due punti: in un proxy/gateway scritto in casa, prima di
    aggiungere gli header autentici; e in un client interno che rigira una
    richiesta a un altro servizio, per non trasportare un'identità presa
    dall'esterno. Le chiavi tornano in minuscolo perché è la forma su cui
    lavora tutto il resto del modulo.
    """
    return {str(k).strip().lower(): v
            for k, v in _pairs(headers)
            if not is_forwarded(str(k))}


def lower_headers(headers: HeadersLike) -> dict:
    """Lowercase-keyed copy of any headers mapping (Starlette Headers, dict…)."""
    return {str(k).strip().lower(): v for k, v in _pairs(headers)}


def bearer(headers: Mapping[str, str]) -> str:
    """Extract the bearer credential from an already lowercased headers dict."""
    raw = (headers.get(H_AUTHORIZATION) or "").strip()
    if raw[:7].lower() == "bearer ":
        return raw[7:].strip()
    return ""


def well_formed(token: str) -> bool:
    """A credential either layer is willing to hash or compare: at most MAX_TOKEN_LEN characters and pure ASCII.

    Every token this stack mints (`sbmcp_` + urlsafe base64, hex secrets) is ASCII. Starlette hands header bytes
    over decoded as latin-1, so a non-ASCII token sent as UTF-8 reaches us as different text and can never match
    the hash of the text it was minted from: refusing it outright is simpler and stricter than re-decoding it,
    and it does not make a new class of strings verifiable."""
    return len(token) <= MAX_TOKEN_LEN and token.isascii()
