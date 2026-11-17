"""SQL for the Google accounts (SPEC: Google calendar mirror). Tables: migration 0015.

One place for every statement, so the secrets rule is auditable: `secrets` holds the
SEALED refresh token and e-mail (brain_core.connector_crypto, AAD = person +
`google:<id>` + field). Nothing here returns a sealed value to a route: `open_secrets`
is the only decryption point and its callers (google_api) never hand the result out.
"""
import hashlib
import json
import secrets as _secrets
from typing import Any, Dict, List, Optional

from brain_core import connector_crypto as _cc


STATE_TTL_S = 600
MAX_PENDING_STATES = 5
MAX_ACCOUNTS_PER_PERSON = 10


CONNECT = None          # tests / checks may inject a connection factory


def get_pg_conn():
    if CONNECT is not None:
        return CONNECT()
    from .store import get_pg_conn as real      # imported late: pulls the whole mem0 stack
    return real()


def state_hash(state: str) -> str:
    return hashlib.sha256(state.encode()).hexdigest()


def new_account_id() -> str:
    return "g" + _secrets.token_hex(6)


def _run(fn):
    conn = get_pg_conn()
    try:
        with conn:
            with conn.cursor() as cur:
                return fn(cur)
    finally:
        conn.close()


# ── OAuth state ──────────────────────────────────────────────────────────────

def put_state(user_id: str, state: str, verifier: str, features: str, account_id: str) -> bool:
    """False when the person already has too many pending sign-ins."""
    def go(cur):
        cur.execute("DELETE FROM brain_google_oauth_states WHERE created < now() - make_interval(secs => %s)",
                    (STATE_TTL_S,))
        cur.execute("SELECT count(*) FROM brain_google_oauth_states WHERE user_id=%s", (user_id,))
        if int(cur.fetchone()[0]) >= MAX_PENDING_STATES:
            return False
        cur.execute("INSERT INTO brain_google_oauth_states(state_hash,user_id,verifier,features,account_id) "
                    "VALUES (%s,%s,%s,%s,%s)", (state_hash(state), user_id, verifier, features, account_id))
        return True
    return _run(go)


def take_state(user_id: str, state: str) -> Optional[Dict[str, str]]:
    """Single use, atomic, and only for the person it was issued to: someone else's
    attempt neither succeeds nor burns it."""
    def go(cur):
        cur.execute("DELETE FROM brain_google_oauth_states WHERE state_hash=%s AND user_id=%s "
                    "AND created > now() - make_interval(secs => %s) "
                    "RETURNING verifier, features, account_id", (state_hash(state), user_id, STATE_TTL_S))
        row = cur.fetchone()
        return {"verifier": row[0], "features": row[1], "account_id": row[2]} if row else None
    return _run(go)


def drop_state(state: str) -> None:
    """The provider answered with an error for a state that is nobody's to take."""
    _run(lambda cur: cur.execute("DELETE FROM brain_google_oauth_states WHERE state_hash=%s",
                                 (state_hash(state),)))


# ── accounts ─────────────────────────────────────────────────────────────────

_ACC_COLS = "id, user_id, sub, secrets, scopes, needs_reauth, reauth_reason, reauth_notified"


def _acc(row) -> Dict[str, Any]:
    secrets = row[3]
    if isinstance(secrets, str):
        secrets = json.loads(secrets or "{}")
    return {"id": row[0], "user_id": row[1], "sub": row[2], "secrets": dict(secrets or {}),
            "scopes": row[4], "needs_reauth": bool(row[5]), "reauth_reason": row[6],
            "reauth_notified": bool(row[7])}


def accounts_of(user_id: str) -> List[Dict[str, Any]]:
    def go(cur):
        cur.execute(f"SELECT {_ACC_COLS} FROM brain_google_accounts WHERE user_id=%s ORDER BY created, id",
                    (user_id,))
        return [_acc(r) for r in cur.fetchall()]
    return _run(go)


def account(user_id: str, account_id: str) -> Optional[Dict[str, Any]]:
    """Always scoped by person: an id of somebody else's account is simply not found."""
    def go(cur):
        cur.execute(f"SELECT {_ACC_COLS} FROM brain_google_accounts WHERE id=%s AND user_id=%s",
                    (account_id, user_id))
        r = cur.fetchone()
        return _acc(r) if r else None
    return _run(go)


def account_by_sub(user_id: str, sub: str) -> Optional[Dict[str, Any]]:
    def go(cur):
        cur.execute(f"SELECT {_ACC_COLS} FROM brain_google_accounts WHERE user_id=%s AND sub=%s", (user_id, sub))
        r = cur.fetchone()
        return _acc(r) if r else None
    return _run(go)


def sub_in_use(sub: str, except_account_id: str = "") -> bool:
    """Does ANY person's account (other than `except_account_id`) hold this Google account?
    Revoking at Google ends the whole grant of the (Google account, our client) pair, so it
    is only safe when nobody else relies on it."""
    def go(cur):
        cur.execute("SELECT 1 FROM brain_google_accounts WHERE sub=%s AND id<>%s LIMIT 1", (sub, except_account_id))
        return cur.fetchone() is not None
    return _run(go)


def upsert_account(user_id: str, account_id: str, sub: str, sealed: Dict[str, str], scopes: str,
                   features: List[str]) -> None:
    def go(cur):
        cur.execute("INSERT INTO brain_google_accounts(id,user_id,sub,secrets,scopes) VALUES (%s,%s,%s,%s,%s) "
                    "ON CONFLICT (id) DO UPDATE SET secrets=EXCLUDED.secrets, scopes=EXCLUDED.scopes, "
                    "needs_reauth=false, reauth_reason='', reauth_notified=false, updated=now() "
                    "WHERE brain_google_accounts.user_id=EXCLUDED.user_id",
                    (account_id, user_id, sub, json.dumps(sealed), scopes))
        for f in features:
            cur.execute("INSERT INTO brain_google_features(account_id,feature,enabled) VALUES (%s,%s,true) "
                        "ON CONFLICT (account_id,feature) DO UPDATE SET enabled=true", (account_id, f))
    _run(go)


def features_of(account_id: str) -> List[str]:
    def go(cur):
        cur.execute("SELECT feature FROM brain_google_features WHERE account_id=%s AND enabled ORDER BY feature",
                    (account_id,))
        return [r[0] for r in cur.fetchall()]
    return _run(go)


def drop_feature(account_id: str, feature: str) -> None:
    _run(lambda cur: cur.execute("DELETE FROM brain_google_features WHERE account_id=%s AND feature=%s",
                                 (account_id, feature)))


def set_reauth(user_id: str, account_id: str, reason: str) -> bool:
    """Marks the account as needing the person's attention. True the FIRST time only
    (the caller sends one notification, not one per sync)."""
    def go(cur):
        cur.execute("UPDATE brain_google_accounts SET needs_reauth=true, reauth_reason=%s, updated=now() "
                    "WHERE id=%s AND user_id=%s AND (needs_reauth=false OR reauth_reason<>%s) "
                    "RETURNING reauth_notified", (reason, account_id, user_id, reason))
        r = cur.fetchone()
        return bool(r) and not r[0]
    return _run(go)


def mark_notified(account_id: str) -> None:
    _run(lambda cur: cur.execute("UPDATE brain_google_accounts SET reauth_notified=true WHERE id=%s", (account_id,)))


def delete_account(user_id: str, account_id: str, keep_mirrors: bool) -> None:
    """Tokens go now. Mirror calendars: kept (rows dropped, Nextcloud untouched) or
    flagged `removing` for the worker, which deletes them from Nextcloud (and its own
    rows) afterwards."""
    def go(cur):
        cur.execute("DELETE FROM brain_google_accounts WHERE id=%s AND user_id=%s", (account_id, user_id))
        if keep_mirrors:
            cur.execute("DELETE FROM brain_google_calendars WHERE account_id=%s AND user_id=%s",
                        (account_id, user_id))
        else:
            cur.execute("UPDATE brain_google_calendars SET removing=true, next_sync=now() "
                        "WHERE account_id=%s AND user_id=%s", (account_id, user_id))
    _run(go)


# ── calendars ────────────────────────────────────────────────────────────────

_CAL_COLS = ("gcal_id, summary, cal_role, is_primary, selected, nc_name, nc_href, last_sync, next_sync, "
             "last_error, event_count, sync_requested, removing")


def _cal(r) -> Dict[str, Any]:
    return {"id": r[0], "summary": r[1], "access_role": r[2], "primary": bool(r[3]), "selected": bool(r[4]),
            "nc_name": r[5], "mirrored": bool(r[6]), "last_sync": r[7].isoformat() if r[7] else None,
            "next_sync": r[8].isoformat() if r[8] else None, "last_error": r[9], "event_count": int(r[10]),
            "sync_requested": bool(r[11]), "removing": bool(r[12])}


def calendars_of(user_id: str, account_id: str) -> List[Dict[str, Any]]:
    def go(cur):
        cur.execute(f"SELECT {_CAL_COLS} FROM brain_google_calendars WHERE user_id=%s AND account_id=%s "
                    "AND NOT removing ORDER BY is_primary DESC, summary, gcal_id", (user_id, account_id))
        return [_cal(r) for r in cur.fetchall()]
    return _run(go)


def merge_calendars(user_id: str, account_id: str, items: List[Dict[str, Any]]) -> None:
    """Upsert the list Google returned. A NEW row is selected only when it is the
    primary calendar; an existing row keeps the person's choice."""
    def go(cur):
        for it in items:
            cur.execute("INSERT INTO brain_google_calendars(user_id,account_id,gcal_id,summary,cal_role,"
                        "is_primary,selected,nc_name) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) "
                        "ON CONFLICT (account_id,gcal_id) DO UPDATE SET summary=EXCLUDED.summary, "
                        "cal_role=EXCLUDED.cal_role, is_primary=EXCLUDED.is_primary "
                        "WHERE brain_google_calendars.user_id=EXCLUDED.user_id",
                        (user_id, account_id, it["id"], it["summary"], it["access_role"], it["primary"],
                         bool(it["primary"]), it["summary"]))
    _run(go)


def select_calendar(user_id: str, account_id: str, gcal_id: str, selected: bool, nc_name: Optional[str]) -> bool:
    def go(cur):
        cur.execute("UPDATE brain_google_calendars SET selected=%s, nc_name=COALESCE(%s, nc_name), "
                    "next_sync=CASE WHEN %s THEN now() ELSE next_sync END, "
                    "removing=false WHERE user_id=%s AND account_id=%s AND gcal_id=%s RETURNING 1",
                    (selected, nc_name, selected, user_id, account_id, gcal_id))
        return cur.fetchone() is not None
    return _run(go)


def request_sync(user_id: str, account_id: str) -> int:
    def go(cur):
        cur.execute("UPDATE brain_google_calendars SET sync_requested=true, next_sync=now() "
                    "WHERE user_id=%s AND account_id=%s AND selected AND NOT removing RETURNING 1",
                    (user_id, account_id))
        return len(cur.fetchall())
    return _run(go)


def sealed_for(user_id: str, account_id: str, plain: Dict[str, str], ring) -> Dict[str, str]:
    return {k: _cc.seal(v, owner=user_id, row_key=f"google:{account_id}", field_name=k, ring=ring)
            for k, v in plain.items() if v}


def open_secrets(acc: Dict[str, Any], ring) -> Dict[str, str]:
    """{refresh_token, email_secret} in clear; a value that does not decrypt is absent."""
    out, _bad = _cc.open_config(acc["user_id"], f"google:{acc['id']}", acc["secrets"], ring)
    return out
