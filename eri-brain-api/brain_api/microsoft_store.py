# SPDX-License-Identifier: MPL-2.0
"""SQL for the Microsoft accounts of ERI Mail (roadmap M7). Tables: migration 0039.

One place for every statement, so the secrets rule is auditable: `secrets` holds the SEALED refresh token and e-mail
(brain_core.connector_crypto, AAD = person + `microsoft:<id>` + field), `sealed` of a pending device flow holds the SEALED
device code. Nothing here returns a sealed value to a route: `open_secrets` / `open_flow` are the only decryption points.
"""
import hashlib
import json
import secrets as _secrets
from typing import Any, Dict, List, Optional

from brain_core import connector_crypto as _cc

from . import microsoft_api as mapi

STATE_TTL_S = 900
MAX_PENDING_STATES = 5

CONNECT = None          # tests / checks may inject a connection factory


def get_pg_conn():
    if CONNECT is not None:
        return CONNECT()
    from .store import get_pg_conn as real      # imported late: pulls the whole mem0 stack
    return real()


def state_hash(state: str) -> str:
    return hashlib.sha256(state.encode()).hexdigest()


def new_account_id() -> str:
    return "m" + _secrets.token_hex(6)


def new_flow_id() -> str:
    return "mf1." + _secrets.token_urlsafe(32)


def _run(fn):
    conn = get_pg_conn()
    try:
        with conn:
            with conn.cursor() as cur:
                return fn(cur)
    finally:
        conn.close()


# ── pending sign-ins ─────────────────────────────────────────────────────────

def put_state(user_id: str, state: str, kind: str, verifier: str, features: str, account_id: str,
              sealed: Optional[Dict[str, str]] = None, interval_s: int = 5, ttl_s: int = STATE_TTL_S) -> bool:
    """False when the person already has too many pending sign-ins."""
    def go(cur):
        cur.execute("DELETE FROM brain_microsoft_oauth_states WHERE expires < now()")
        cur.execute("SELECT count(*) FROM brain_microsoft_oauth_states WHERE user_id=%s", (user_id,))
        if int(cur.fetchone()[0]) >= MAX_PENDING_STATES:
            return False
        cur.execute("INSERT INTO brain_microsoft_oauth_states(state_hash,user_id,kind,verifier,sealed,features,account_id,"
                    "interval_s,next_poll,expires) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,now() + make_interval(secs => %s),"
                    "now() + make_interval(secs => %s))",
                    (state_hash(state), user_id, kind, verifier, json.dumps(sealed or {}), features, account_id,
                     interval_s, interval_s, ttl_s))
        return True
    return _run(go)


def take_state(user_id: str, state: str) -> Optional[Dict[str, Any]]:
    """Authorization-code state: single use, atomic, and only for the person it was issued to."""
    def go(cur):
        cur.execute("DELETE FROM brain_microsoft_oauth_states WHERE state_hash=%s AND user_id=%s AND kind='code' "
                    "AND expires > now() RETURNING verifier, features, account_id", (state_hash(state), user_id))
        row = cur.fetchone()
        return {"verifier": row[0], "features": row[1], "account_id": row[2]} if row else None
    return _run(go)


def get_flow(user_id: str, flow: str) -> Optional[Dict[str, Any]]:
    """A pending device flow of THIS person (not consumed): sealed device code, features, account, interval, whether it may
    be polled now (`wait_s` > 0 = too early)."""
    def go(cur):
        cur.execute("SELECT sealed, features, account_id, interval_s, "
                    "GREATEST(0, EXTRACT(EPOCH FROM (next_poll - now()))) FROM brain_microsoft_oauth_states "
                    "WHERE state_hash=%s AND user_id=%s AND kind='device' AND expires > now()", (state_hash(flow), user_id))
        r = cur.fetchone()
        if not r:
            return None
        sealed = r[0] if isinstance(r[0], dict) else json.loads(r[0] or "{}")
        return {"sealed": sealed, "features": r[1], "account_id": r[2], "interval_s": int(r[3]), "wait_s": float(r[4])}
    return _run(go)


def schedule_poll(user_id: str, flow: str, interval_s: int) -> None:
    _run(lambda cur: cur.execute("UPDATE brain_microsoft_oauth_states SET interval_s=%s, "
                                 "next_poll=now() + make_interval(secs => %s) WHERE state_hash=%s AND user_id=%s",
                                 (interval_s, interval_s, state_hash(flow), user_id)))


def end_flow(user_id: str, flow: str) -> None:
    _run(lambda cur: cur.execute("DELETE FROM brain_microsoft_oauth_states WHERE state_hash=%s AND user_id=%s",
                                 (state_hash(flow), user_id)))


# ── accounts ─────────────────────────────────────────────────────────────────

_ACC_COLS = "id, user_id, sub, secrets, scopes, needs_reauth, reauth_reason"


def _acc(row) -> Dict[str, Any]:
    secrets = row[3]
    if isinstance(secrets, str):
        secrets = json.loads(secrets or "{}")
    return {"id": row[0], "user_id": row[1], "sub": row[2], "secrets": dict(secrets or {}), "scopes": row[4],
            "needs_reauth": bool(row[5]), "reauth_reason": row[6]}


def accounts_of(user_id: str) -> List[Dict[str, Any]]:
    def go(cur):
        cur.execute(f"SELECT {_ACC_COLS} FROM brain_microsoft_accounts WHERE user_id=%s ORDER BY created, id", (user_id,))
        return [_acc(r) for r in cur.fetchall()]
    return _run(go)


def account(user_id: str, account_id: str) -> Optional[Dict[str, Any]]:
    """Always scoped by person: an id of somebody else's account is simply not found."""
    def go(cur):
        cur.execute(f"SELECT {_ACC_COLS} FROM brain_microsoft_accounts WHERE id=%s AND user_id=%s", (account_id, user_id))
        r = cur.fetchone()
        return _acc(r) if r else None
    return _run(go)


def account_by_sub(user_id: str, sub: str) -> Optional[Dict[str, Any]]:
    def go(cur):
        cur.execute(f"SELECT {_ACC_COLS} FROM brain_microsoft_accounts WHERE user_id=%s AND sub=%s", (user_id, sub))
        r = cur.fetchone()
        return _acc(r) if r else None
    return _run(go)


def mail_accounts() -> List[Dict[str, Any]]:
    """Every account (all persons) holding the read scope; the caller filters by the people it knows."""
    def go(cur):
        cur.execute(f"SELECT {_ACC_COLS} FROM brain_microsoft_accounts ORDER BY created, id")
        return [_acc(r) for r in cur.fetchall()]
    return [a for a in _run(go) if "mail_imap" in mapi.features_in(a["scopes"])]


def upsert_account(user_id: str, account_id: str, sub: str, sealed: Dict[str, str], scopes: str) -> None:
    def go(cur):
        cur.execute("INSERT INTO brain_microsoft_accounts(id,user_id,sub,secrets,scopes) VALUES (%s,%s,%s,%s,%s) "
                    "ON CONFLICT (id) DO UPDATE SET secrets=EXCLUDED.secrets, scopes=EXCLUDED.scopes, "
                    "needs_reauth=false, reauth_reason='', updated=now() "
                    "WHERE brain_microsoft_accounts.user_id=EXCLUDED.user_id",
                    (account_id, user_id, sub, json.dumps(sealed), scopes))
    _run(go)


def update_secrets(user_id: str, account_id: str, sealed: Dict[str, str]) -> None:
    """A rotated refresh token: replaces the sealed record (the caller built it from the opened one)."""
    _run(lambda cur: cur.execute("UPDATE brain_microsoft_accounts SET secrets=%s, updated=now() WHERE id=%s AND user_id=%s",
                                 (json.dumps(sealed), account_id, user_id)))


def set_reauth(user_id: str, account_id: str, reason: str) -> bool:
    def go(cur):
        cur.execute("UPDATE brain_microsoft_accounts SET needs_reauth=true, reauth_reason=%s, updated=now() "
                    "WHERE id=%s AND user_id=%s AND (needs_reauth=false OR reauth_reason<>%s) RETURNING id",
                    (reason, account_id, user_id, reason))
        return cur.fetchone() is not None
    return _run(go)


def delete_account(user_id: str, account_id: str) -> None:
    _run(lambda cur: cur.execute("DELETE FROM brain_microsoft_accounts WHERE id=%s AND user_id=%s", (account_id, user_id)))


def sealed_for(user_id: str, account_id: str, plain: Dict[str, str], ring) -> Dict[str, str]:
    return {k: _cc.seal(v, owner=user_id, row_key=f"microsoft:{account_id}", field_name=k, ring=ring)
            for k, v in plain.items() if v}


def open_secrets(acc: Dict[str, Any], ring) -> Dict[str, str]:
    """{refresh_token, email_secret} in clear; a value that does not decrypt is absent."""
    out, _bad = _cc.open_config(acc["user_id"], f"microsoft:{acc['id']}", acc["secrets"], ring)
    return out


def seal_flow(user_id: str, flow: str, device_code: str, ring) -> Dict[str, str]:
    return {"device_code": _cc.seal(device_code, owner=user_id, row_key=f"microsoft-flow:{state_hash(flow)}",
                                    field_name="device_code", ring=ring)}


def open_flow(user_id: str, flow: str, sealed: Dict[str, str], ring) -> str:
    out, _bad = _cc.open_config(user_id, f"microsoft-flow:{state_hash(flow)}", sealed, ring)
    return out.get("device_code", "")
