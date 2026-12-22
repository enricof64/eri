# SPDX-License-Identifier: MPL-2.0
"""Powens (https://www.powens.com) as a `BankFeedProvider` (SPEC §910).

A second provider behind the same neutral interface as Enable Banking: the store, the sync job and the screens
cannot tell them apart. The calls and field names follow Powens' public API reference (domain API `/2.0`, the
Webview for the consent, `/auth/token/access`, `/users/me/connections|accounts|transactions`); they are exercised in
the tests against a fake transport and have NOT been run against the live service (no sandbox credentials yet).
Everything is off until the operator selects the provider.

How a link works here. Each link creates a fresh Powens *user* at start (`/auth/init`) and opens the webview with that user's
temporary code; the callback names the new `connection_id` (Powens documents nothing else, `state` may not come back, so the
request is tied to the user on our side). A callback that carries a `code` instead (an anonymous user) is still exchanged for
the user's permanent token. Tokens are kept in a small token vault
on the host (`FINANCE_POWENS_TOKEN_FILE`, mode 0600), never in the `finance` schema, never in a log or a response.
The connection id is `<powens user>:<powens connection>`.

Credentials, as host files (never in the repository): `FINANCE_POWENS_DOMAIN` (the sub-domain of the application),
`FINANCE_POWENS_CLIENT_ID(_FILE)`, `FINANCE_POWENS_CLIENT_SECRET(_FILE)`, `FINANCE_POWENS_TOKEN_FILE`.
"""
from __future__ import annotations

import json
import os
import tempfile
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Protocol, Tuple
from urllib.parse import urlencode, urlsplit

import httpx

from .model import Connection, ConsentStart, FeedAccount, FeedBalance, FeedTransaction, Institution
from .providers import BankFeedProvider, ConsentExpired, NotConfigured, ProviderError, RawFeedRow, register, secret

WEBVIEW_URL = "https://webview.powens.com/en/connect"
LINK_PREFIX = "link:"           # vault key of the user a link request is bound to (the value is a Powens user id, not a secret)
MAX_PAGES = 60
PAGE = 1000
# connection states in which the person must act at their bank (strong authentication again, new credentials)
ACTION_STATES = {"scarequired", "webauthrequired", "wrongpass", "actionneeded", "passwordexpired", "rate_limiting_expired"}
_KIND = {"checking": "bank", "card": "bank", "savings": "savings", "market": "investment", "pea": "investment",
         "lifeinsurance": "investment", "capitalisation": "investment", "per": "investment", "perco": "investment",
         "loan": "loan", "mortgage": "loan", "revolving_credit": "loan", "consumer_credit": "loan"}


class TokenVault(Protocol):
    def get(self, user: str) -> str: ...
    def put(self, user: str, token: str) -> None: ...


class MemoryVault:
    def __init__(self) -> None:
        self._d: Dict[str, str] = {}

    def get(self, user: str) -> str:
        return self._d.get(user, "")

    def put(self, user: str, token: str) -> None:
        self._d[user] = token


class FileVault:
    """`{user id: token}` in one JSON file, written atomically with mode 0600."""

    def __init__(self, path: str) -> None:
        self.path = path

    def _read(self) -> Dict[str, str]:
        try:
            with open(self.path, encoding="utf-8") as fh:
                d = json.load(fh)
            return {str(k): str(v) for k, v in d.items()} if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def get(self, user: str) -> str:
        return self._read().get(user, "")

    def put(self, user: str, token: str) -> None:
        d = self._read()
        d[user] = token
        folder = os.path.dirname(os.path.abspath(self.path))
        fd, tmp = tempfile.mkstemp(dir=folder, prefix=".powens-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(d, fh)
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)
        except OSError:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise ProviderError("the Powens token vault is not writable") from None


def _day(s: Any) -> Optional[date]:
    try:
        return date.fromisoformat(str(s)[:10]) if s else None
    except ValueError:
        return None


def _dt(s: Any) -> Optional[datetime]:
    if not s:
        return None
    try:
        d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _split_id(connection_id: str) -> Tuple[str, str]:
    user, _, conn = (connection_id or "").partition(":")
    return user, conn


class PowensProvider(BankFeedProvider):
    id = "powens"
    id_stability = "session"        # a re-link issues new ids: the fingerprint tiers carry the dedup (SPEC §925.2)
    raw_version = "pw-1"
    caps = {"institutions": True, "consent": True, "transactions": True, "balances": True, "logos": True}

    def __init__(self, domain: str, client_id: str, client_secret: str, vault: TokenVault,
                 base_url: str = "", client: Optional[httpx.AsyncClient] = None):
        if not (domain or base_url) or not client_id or not client_secret:
            raise NotConfigured("Powens needs FINANCE_POWENS_DOMAIN, FINANCE_POWENS_CLIENT_ID and FINANCE_POWENS_CLIENT_SECRET")
        self.domain = (domain or "").strip()
        self.client_id, self._secret, self.vault = client_id, client_secret, vault
        self.base = (base_url or f"https://{self.domain}.biapi.pro/2.0").rstrip("/")
        self._client = client or httpx.AsyncClient(timeout=30)
        self._own = client is None

    async def aclose(self) -> None:
        if self._own:
            await self._client.aclose()

    # ── transport ───────────────────────────────────────────────────────────
    async def _call(self, method: str, path_or_url: str, token: str = "", params: Optional[Dict[str, Any]] = None,
                    body: Optional[Dict[str, Any]] = None, auth_call: bool = False) -> Dict[str, Any]:
        if path_or_url.startswith("https://"):
            url = path_or_url
        elif path_or_url.startswith("/") and path_or_url.startswith(urlsplit(self.base).path + "/"):
            parts = urlsplit(self.base)                         # a page link that repeats the API prefix
            url = f"{parts.scheme}://{parts.netloc}{path_or_url}"
        else:
            url = self.base + path_or_url
        if not url.startswith(self.base):                       # a pagination link must stay on Powens' own domain
            raise ProviderError("Powens answered with an address outside its domain")
        headers = {"Authorization": "Bearer " + token} if token else {}
        try:
            r = await self._client.request(method, url, params=params, json=body, headers=headers)
        except httpx.HTTPError as e:
            raise ProviderError(f"Powens unreachable ({type(e).__name__})") from None
        if r.status_code >= 400:
            text = ""
            try:
                d = r.json()
                text = str(d.get("description") or d.get("message") or d.get("code") or "")[:120]
            except ValueError:
                pass
            if r.status_code in (401, 403) and not auth_call:
                raise ConsentExpired("the consent is over: link the bank again")
            if r.status_code == 429:
                raise ProviderError("Powens rate limit: try again later")
            raise ProviderError(f"Powens answered {r.status_code} {text}".strip())
        try:
            d = r.json()
        except ValueError:
            raise ProviderError("Powens answered something that is not JSON") from None
        return d if isinstance(d, dict) else {}

    def _token(self, connection: Connection) -> str:
        user, _ = _split_id(connection.id)
        tok = self.vault.get(user)
        if not tok:
            raise ConsentExpired("the Powens session of this connection is unknown: link the bank again")
        return tok

    # ── interface ───────────────────────────────────────────────────────────
    async def institutions(self, country: str) -> List[Institution]:
        c = (country or "").upper()
        d = await self._call("GET", "/connectors", params={"country_codes": c} if c else None)
        out = []
        for a in d.get("connectors") or []:
            name = str(a.get("name") or "").strip()
            uid = str(a.get("uuid") or a.get("id") or "").strip()
            if not name or not uid or a.get("hidden") or a.get("disabled"):
                continue
            codes = [str(x).upper() for x in (a.get("country_codes") or [])] or ([str(a["country"]).upper()] if a.get("country") else [])
            if c and codes and c not in codes:
                continue
            out.append(Institution(id=f"{c or (codes[0] if codes else '')}:{uid}", name=name,
                                   country=c or (codes[0] if codes else ""), provider=self.id,
                                   logo_url=str(a.get("logo") or a.get("logo_url") or "")))
        return out

    async def start_consent(self, institution_id: str, country: str, redirect_url: str, state: str,
                            valid_days: int) -> ConsentStart:
        """Creates the Powens user for this link NOW and hands the webview a temporary code of that user. The callback then
        only has to say which connection was made (`connection_id`): the user, and so the token, are already ours and are tied
        to `state` on our side, so nothing depends on Powens echoing `state` back (it documents `connection_id` only)."""
        d = await self._call("POST", "/auth/init", body={"client_id": self.client_id, "client_secret": self._secret},
                             auth_call=True)
        token = str(d.get("auth_token") or d.get("access_token") or "")
        user = str(d.get("id_user") or d.get("user_id") or "")
        if not token or not user:
            raise ProviderError("Powens did not create the user for this link")
        c = await self._call("GET", "/auth/token/code", token=token, auth_call=True)
        code = str(c.get("code") or "")
        if not code:
            raise ProviderError("Powens did not return a webview code")
        self.vault.put(user, token)
        self.vault.put(LINK_PREFIX + state, user)               # server-side binding: this link request = this Powens user
        _, _, uid = institution_id.partition(":")
        q = {"domain": f"{self.domain}.biapi.pro" if self.domain else "", "client_id": self.client_id,
             "redirect_uri": redirect_url, "code": code, "state": state}
        if uid:
            q["connector_uuids"] = uid
        q = {k: v for k, v in q.items() if v}
        # The bank sets how long the consent lasts, so the end date is learned when the link is completed.
        return ConsentStart(url=f"{WEBVIEW_URL}?{urlencode(q)}", state=state, valid_until=None)

    async def complete_consent(self, code: str, person: str) -> Tuple[Connection, List[FeedAccount]]:
        """The anonymous-user path: the callback carried a `code` for a user we did not create; it is exchanged for that user's token."""
        d = await self._call("POST", "/auth/token/access", body={"client_id": self.client_id, "client_secret": self._secret,
                                                                  "code": code}, auth_call=True)
        token = str(d.get("access_token") or "")
        if not token:
            raise ProviderError("Powens did not return a user token")
        user = str(d.get("id_user") or d.get("user_id") or "")
        if not user:
            me = await self._call("GET", "/users/me", token=token, auth_call=True)
            user = str(me.get("id") or "")
        if not user:
            raise ProviderError("Powens did not say which user this is")
        self.vault.put(user, token)
        return await self._finish(token, user, person, "")

    async def complete_callback(self, code: str, connection_id: str, state: str,
                                person: str) -> Tuple[Connection, List[FeedAccount]]:
        """Finishes a link from whatever the callback carried: `connection_id` (documented) with the user bound to `state` at
        start, or a `code` to exchange (anonymous user). `state` here is OURS (the pending request), not what the bank echoed."""
        user = self.vault.get(LINK_PREFIX + state) if state else ""
        token = self.vault.get(user) if user else ""
        if token:
            out = await self._finish(token, user, person, connection_id)
            self.vault.put(LINK_PREFIX + state, "")             # single use, spent only once the link worked
            return out
        if code:
            return await self.complete_consent(code, person)
        raise ProviderError("Powens did not send back a connection: link the bank again")

    async def _finish(self, token: str, user: str, person: str, want: str) -> Tuple[Connection, List[FeedAccount]]:
        cons = await self._call("GET", "/users/me/connections", token=token)
        rows = [c for c in cons.get("connections") or [] if str(c.get("id") or "")]
        if want:
            rows = [c for c in rows if str(c["id"]) == str(want)]      # only the connection the callback named
        if not rows:
            raise ProviderError("Powens returned no connection for this link")
        c = rows[0]
        cid = str(c["id"])
        accs = await self._accounts(token, cid)
        bank = c.get("connector") or {}
        name = str(bank.get("name") or c.get("name") or "")
        conn = Connection(id=f"{user}:{cid}", provider=self.id, institution_id=f"{bank.get('country', '')}:{bank.get('uuid') or bank.get('id') or ''}",
                          institution_name=name, person=person, consent_expires_at=self._expiry(c),
                          last_ok_at=datetime.now(timezone.utc))
        return conn, accs

    @staticmethod
    def _expiry(c: Dict[str, Any]) -> Optional[datetime]:
        return _dt(c.get("expire") or c.get("expires_at") or c.get("consent_expires_at"))

    async def _accounts(self, token: str, cid: str) -> List[FeedAccount]:
        d = await self._call("GET", f"/users/me/connections/{cid}/accounts", token=token)
        out = []
        for a in d.get("accounts") or []:
            uid = str(a.get("id") or "")
            if not uid or a.get("disabled") or a.get("deleted"):
                continue
            ident = str(a.get("iban") or a.get("number") or "")
            cur = a.get("currency")
            cur = cur.get("id") if isinstance(cur, dict) else cur
            out.append(FeedAccount(uid=uid, name=str(a.get("original_name") or a.get("name") or "Account")[:60],
                                   currency=str(cur or "EUR").upper(), mask=ident[-4:] if ident else "",
                                   kind=_KIND.get(str(a.get("type") or "").lower(), "bank")))
        return out

    async def _check_state(self, connection: Connection, token: str) -> None:
        _, cid = _split_id(connection.id)
        if not cid:
            return
        d = await self._call("GET", f"/users/me/connections/{cid}", token=token)
        st = str(d.get("state") or "").lower()
        exp = self._expiry(d)
        if st in ACTION_STATES or (exp is not None and exp <= datetime.now(timezone.utc)):
            raise ConsentExpired("the consent is over: link the bank again")

    async def balances(self, connection: Connection, account_uid: str) -> List[FeedBalance]:
        token = self._token(connection)
        await self._check_state(connection, token)
        d = await self._call("GET", f"/users/me/accounts/{account_uid}", token=token)
        a = d if "balance" in d else (d.get("accounts") or [{}])[0]
        try:
            v = float(a.get("balance"))
        except (TypeError, ValueError):
            return []
        cur = a.get("currency")
        cur = cur.get("id") if isinstance(cur, dict) else cur
        stamp = _dt(a.get("last_update"))
        return [FeedBalance(account_uid=account_uid, amount=v, currency=str(cur or "EUR").upper(),
                            as_of=stamp.date() if stamp else None)]

    async def _walk(self, connection: Connection, account_uid: str, since: date, until: date):
        """(FeedTransaction, the object as Powens sent it) of every booked movement, page by page."""
        token = self._token(connection)
        await self._check_state(connection, token)              # a connection that needs the person must not insert rows
        out: List[Tuple[FeedTransaction, Dict[str, Any]]] = []
        acc = await self._call("GET", f"/users/me/accounts/{account_uid}", token=token)
        cur = (acc.get("accounts") or [acc])[0].get("currency")
        currency = str((cur.get("id") if isinstance(cur, dict) else cur) or "EUR").upper()
        nxt: Optional[str] = f"/users/me/accounts/{account_uid}/transactions"
        params: Optional[Dict[str, Any]] = {"min_date": since.isoformat(), "max_date": until.isoformat(), "limit": PAGE}
        for _ in range(MAX_PAGES):
            d = await self._call("GET", nxt, token=token, params=params)
            for t in d.get("transactions") or []:
                x = self._tx(account_uid, t, currency)
                if x is not None:
                    out.append((x, t))
            href = ((d.get("_links") or {}).get("next") or {}).get("href")
            if not href:
                break
            nxt, params = str(href), None
        return out

    async def transactions(self, connection: Connection, account_uid: str, since: date,
                           until: date) -> List[FeedTransaction]:
        return [x for x, _t in await self._walk(connection, account_uid, since, until)]

    async def raw_transactions(self, connection: Connection, account_uid: str, since: date,
                               until: date) -> Optional[List[RawFeedRow]]:
        """Booked movements with the object as Powens sent it (pending ones are not listed by this provider's adapter)."""
        return [RawFeedRow(x, t, "booked") for x, t in await self._walk(connection, account_uid, since, until)]

    async def account_number(self, connection: Connection, account_uid: str) -> str:
        """The full number, only to compute the salted `account_ref` (never stored): the same number gives the same ledger account
        with any provider. Empty when Powens does not expose it (then the person confirms the mapping)."""
        try:
            acc = await self._call("GET", f"/users/me/accounts/{account_uid}", token=self._token(connection))
        except (ConsentExpired, ProviderError):
            return ""
        a = (acc.get("accounts") or [acc])[0]
        return str(a.get("iban") or a.get("number") or "")

    @staticmethod
    def _tx(account_uid: str, t: Dict[str, Any], currency: str = "EUR") -> Optional[FeedTransaction]:
        if t.get("coming") or t.get("deleted") or t.get("active") is False:
            return None                                         # pending or withdrawn: only booked movements
        try:
            v = float(t.get("value"))
        except (TypeError, ValueError):
            return None
        day = _day(t.get("date")) or _day(t.get("rdate"))
        if day is None:
            return None
        text = str(t.get("simplified_wording") or t.get("wording") or t.get("original_wording") or "").strip()
        return FeedTransaction(account_uid=account_uid, booked_at=day, amount=v,
                               currency=currency,
                               counterparty=str(t.get("counterparty") or "")[:120],
                               description=str(t.get("original_wording") or text)[:300], uid=str(t.get("id") or ""))


def _factory(env: Dict[str, str]) -> PowensProvider:
    path = (env.get("FINANCE_POWENS_TOKEN_FILE") or "").strip()
    if not path:
        raise NotConfigured("Powens needs FINANCE_POWENS_TOKEN_FILE (where the user tokens are kept)")
    return PowensProvider((env.get("FINANCE_POWENS_DOMAIN") or "").strip(), secret(env, "FINANCE_POWENS_CLIENT_ID"),
                          secret(env, "FINANCE_POWENS_CLIENT_SECRET"), FileVault(path),
                          (env.get("FINANCE_POWENS_BASE_URL") or "").strip())


register("powens", _factory)
