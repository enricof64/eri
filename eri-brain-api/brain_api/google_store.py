# SPDX-License-Identifier: MPL-2.0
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
                   features: List[str], feature_scopes: Optional[Dict[str, str]] = None) -> None:
    def go(cur):
        # reconnecting: the account's calendars were parked after `needs_reauth`; run them now
        cur.execute("UPDATE brain_google_calendars SET next_sync=now(), fail_count=0, last_error='' "
                    "WHERE account_id=%s AND user_id=%s AND last_error='google.needs_reauth'", (account_id, user_id))
        cur.execute("INSERT INTO brain_google_accounts(id,user_id,sub,secrets,scopes) VALUES (%s,%s,%s,%s,%s) "
                    "ON CONFLICT (id) DO UPDATE SET secrets=EXCLUDED.secrets, scopes=EXCLUDED.scopes, "
                    "needs_reauth=false, reauth_reason='', reauth_notified=false, updated=now() "
                    "WHERE brain_google_accounts.user_id=EXCLUDED.user_id",
                    (account_id, user_id, sub, json.dumps(sealed), scopes))
        for f in features:
            cur.execute("INSERT INTO brain_google_features(account_id,feature,enabled,scopes) VALUES (%s,%s,true,%s) "
                        "ON CONFLICT (account_id,feature) DO UPDATE SET enabled=true, scopes=EXCLUDED.scopes",
                        (account_id, f, (feature_scopes or {}).get(f, "")))
    _run(go)


def features_of(account_id: str) -> List[str]:
    def go(cur):
        cur.execute("SELECT feature FROM brain_google_features WHERE account_id=%s AND enabled ORDER BY feature",
                    (account_id,))
        return [r[0] for r in cur.fetchall()]
    return _run(go)


def feature_scopes(account_id: str) -> Dict[str, str]:
    """{feature: the scope set Google granted for it}, enabled features only."""
    def go(cur):
        cur.execute("SELECT feature, scopes FROM brain_google_features WHERE account_id=%s AND enabled", (account_id,))
        return {r[0]: r[1] for r in cur.fetchall()}
    return _run(go)


def set_feature_scopes(account_id: str, granted: str, only: Optional[List[str]] = None) -> None:
    """After EVERY consent: each enabled feature records what Google says is granted now (a plain
    reconnect after the person removed the app in their Google account must not keep a stale «full»).
    With two OAuth clients a consent speaks only for ITS features: `only` limits the update to them, so a mail consent
    never rewrites the calendar's scopes (and the other way round). None = every enabled feature (one client)."""
    if only is None:
        _run(lambda cur: cur.execute("UPDATE brain_google_features SET scopes=%s WHERE account_id=%s AND enabled",
                                     (granted, account_id)))
    else:
        _run(lambda cur: cur.execute("UPDATE brain_google_features SET scopes=%s WHERE account_id=%s AND enabled "
                                     "AND feature = ANY(%s)", (granted, account_id, list(only))))


def conflict_counts(user_id: str, account_id: str) -> Dict[str, int]:
    def go(cur):
        cur.execute("SELECT k.gcal_id, count(*) FROM brain_google_conflicts k "
                    "JOIN brain_google_calendars c ON c.account_id=k.account_id AND c.gcal_id=k.gcal_id "
                    "WHERE k.account_id=%s AND c.user_id=%s GROUP BY k.gcal_id", (account_id, user_id))
        return {r[0]: int(r[1]) for r in cur.fetchall()}
    return _run(go)


def disable_feature(user_id: str, account_id: str, feature: str) -> bool:
    """Switch a feature off for ONE account (the per-account kill switch). The row stays, so the
    state is visible; every pair of the account stops writing (the engine re-checks each run)."""
    def go(cur):
        cur.execute("UPDATE brain_google_features f SET enabled=false FROM brain_google_accounts a "
                    "WHERE f.account_id=a.id AND a.id=%s AND a.user_id=%s AND f.feature=%s RETURNING 1",
                    (account_id, user_id, feature))
        return cur.fetchone() is not None
    return _run(go)


def mail_accounts() -> List[Dict[str, Any]]:
    """Every account with «Read my Gmail» ON, any person (the internal route filters to known people).
    Rows carry the sealed secrets: the caller opens only what it must (the address) and never a token."""
    def go(cur):
        cur.execute(f"SELECT {', '.join('a.' + c.strip() for c in _ACC_COLS.split(','))} FROM brain_google_accounts a "
                    "JOIN brain_google_features f ON f.account_id=a.id WHERE f.feature='gmail_readonly' AND f.enabled "
                    "ORDER BY a.user_id, a.created, a.id")
        return [_acc(r) for r in cur.fetchall()]
    return _run(go)


def drive_accounts() -> List[Dict[str, Any]]:
    """Every account with «Read my Google Drive» ON, any person (the internal route filters to known people)."""
    def go(cur):
        cur.execute(f"SELECT {', '.join('a.' + c.strip() for c in _ACC_COLS.split(','))} FROM brain_google_accounts a "
                    "JOIN brain_google_features f ON f.account_id=a.id WHERE f.feature='drive_readonly' AND f.enabled "
                    "ORDER BY a.user_id, a.created, a.id")
        return [_acc(r) for r in cur.fetchall()]
    return _run(go)


# ── Drive folders a person linked (SPEC §862) ───────────────────────────────

MAX_DRIVE_FOLDERS = 20          # per person
_DF_COLS = "account_id, folder_id, user_id, name, project, created, last_sync, sync_state, last_error, file_count, indexed"


def _df(r) -> Dict[str, Any]:
    return {"account_id": r[0], "folder_id": r[1], "user_id": r[2], "name": r[3], "project": r[4],
            "created": r[5].isoformat() if r[5] else "", "last_sync": r[6].isoformat() if r[6] else "",
            "state": r[7], "error": r[8], "files": r[9], "indexed": r[10]}


def drive_folders(user_id: str, account_id: str = "") -> List[Dict[str, Any]]:
    def go(cur):
        q, a = f"SELECT {_DF_COLS} FROM brain_google_drive_folders WHERE user_id=%s", [user_id]
        if account_id:
            q, a = q + " AND account_id=%s", a + [account_id]
        cur.execute(q + " ORDER BY created, folder_id", a)
        return [_df(r) for r in cur.fetchall()]
    return _run(go)


def drive_all_folders() -> List[Dict[str, Any]]:
    """Every linked folder of every person (the ingest's work list, through the internal route)."""
    def go(cur):
        cur.execute(f"SELECT {_DF_COLS} FROM brain_google_drive_folders ORDER BY user_id, created, folder_id")
        return [_df(r) for r in cur.fetchall()]
    return _run(go)


def drive_add_folder(user_id: str, account_id: str, folder_id: str, name: str, project: str) -> Optional[Dict[str, Any]]:
    """None when the account is not the person's. Linking twice only updates the name and the project."""
    def go(cur):
        cur.execute("INSERT INTO brain_google_drive_folders(account_id, folder_id, user_id, name, project) "
                    "SELECT id, %s, user_id, %s, %s FROM brain_google_accounts WHERE id=%s AND user_id=%s "
                    "ON CONFLICT (account_id, folder_id) DO UPDATE SET name=EXCLUDED.name, project=EXCLUDED.project "
                    f"RETURNING {_DF_COLS}", (folder_id, name, project, account_id, user_id))
        r = cur.fetchone()
        return _df(r) if r else None
    return _run(go)


def drive_remove_folder(user_id: str, account_id: str, folder_id: str) -> bool:
    def go(cur):
        cur.execute("DELETE FROM brain_google_drive_folders WHERE account_id=%s AND folder_id=%s AND user_id=%s "
                    "RETURNING 1", (account_id, folder_id, user_id))
        return cur.fetchone() is not None
    return _run(go)


def drive_set_status(account_id: str, folder_id: str, state: str, error: str, files: int, indexed: int) -> bool:
    def go(cur):
        cur.execute("UPDATE brain_google_drive_folders SET last_sync=now(), sync_state=%s, last_error=%s, "
                    "file_count=%s, indexed=%s WHERE account_id=%s AND folder_id=%s RETURNING 1",
                    (state, error[:80], files, indexed, account_id, folder_id))
        return cur.fetchone() is not None
    return _run(go)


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
             "last_error, event_count, sync_requested, removing, sync_mode, write_enabled, dry_run, review_state, "
             "last_plan, last_stats")


def _cal(r) -> Dict[str, Any]:
    return {"id": r[0], "summary": r[1], "access_role": r[2], "primary": bool(r[3]), "selected": bool(r[4]),
            "nc_name": r[5], "mirrored": bool(r[6]), "last_sync": r[7].isoformat() if r[7] else None,
            "next_sync": r[8].isoformat() if r[8] else None, "last_error": r[9], "event_count": int(r[10]),
            "sync_requested": bool(r[11]), "removing": bool(r[12]), "sync_mode": r[13], "write_enabled": bool(r[14]),
            "dry_run": bool(r[15]), "review_state": r[16], "last_plan": _j(r[17]), "last_stats": _j(r[18])}


def _j(v) -> Dict[str, Any]:
    if isinstance(v, str):
        v = json.loads(v or "{}")
    return dict(v or {})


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
                        "is_primary,selected,nc_name,cal_tz) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) "
                        "ON CONFLICT (account_id,gcal_id) DO UPDATE SET summary=EXCLUDED.summary, "
                        "cal_role=EXCLUDED.cal_role, is_primary=EXCLUDED.is_primary, cal_tz=EXCLUDED.cal_tz "
                        "WHERE brain_google_calendars.user_id=EXCLUDED.user_id",
                        (user_id, account_id, it["id"], it["summary"], it["access_role"], it["primary"],
                         bool(it["primary"]), it["summary"], it.get("tz", "")))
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


# ── sync worker ──────────────────────────────────────────────────────────────

_CLAIM_COLS = ("user_id, account_id, gcal_id, summary, nc_name, nc_href, sync_token, removing, "
               "last_reconcile, fail_count, nc_applied, sync_requested, cal_role, cal_tz, sync_mode, "
               "write_enabled, dry_run, review_state, approve_once, last_plan")
_CLAIM_KEYS = ("user_id account_id gcal_id summary nc_name nc_href sync_token removing last_reconcile "
               "fail_count nc_applied sync_requested cal_role cal_tz sync_mode write_enabled dry_run "
               "review_state approve_once last_plan").split()


def claim_next(lease_s: int) -> Optional[Dict[str, Any]]:
    """The next calendar due, leased so that no other process (or worker) takes it too.
    Calendars of an account that needs reconnecting are skipped; calendars flagged for
    removal are served even though their account is gone."""
    def go(cur):
        cur.execute(
            "UPDATE brain_google_calendars c SET lease_until = now() + make_interval(secs => %s) "
            "WHERE (c.account_id, c.gcal_id) = ("
            " SELECT c2.account_id, c2.gcal_id FROM brain_google_calendars c2"
            " LEFT JOIN brain_google_accounts a ON a.id = c2.account_id"
            " WHERE c2.next_sync <= now() AND (c2.lease_until IS NULL OR c2.lease_until < now())"
            "   AND (c2.removing OR (c2.selected AND a.id IS NOT NULL AND NOT a.needs_reauth))"
            " ORDER BY c2.next_sync LIMIT 1 FOR UPDATE OF c2 SKIP LOCKED) "
            f"RETURNING {_CLAIM_COLS}", (lease_s,))
        r = cur.fetchone()
        if not r:
            return None
        d = dict(zip(_CLAIM_KEYS, r))
        d["last_plan"] = _j(d["last_plan"])
        return d
    return _run(go)


def finish_calendar(row: Dict[str, Any], *, error: str, delay_s: int, sync_token: Optional[str] = None,
                    event_count: Optional[int] = None, ok: bool = False, reconcile: str = "keep",
                    applied_name: Optional[str] = None) -> None:
    """Release the lease and schedule the next run. `sync_token`: None keeps, '' clears.
    `reconcile`: keep | now | clear."""
    def go(cur):
        cur.execute(
            "UPDATE brain_google_calendars SET lease_until=NULL, next_sync=now()+make_interval(secs => %s), "
            "last_error=%s, fail_count=CASE WHEN %s THEN 0 ELSE fail_count+1 END, sync_requested=false, "
            "sync_token=COALESCE(%s, sync_token), last_sync=CASE WHEN %s THEN now() ELSE last_sync END, "
            "event_count=COALESCE(%s, event_count), "
            "last_reconcile=CASE %s WHEN 'now' THEN now() WHEN 'clear' THEN NULL ELSE last_reconcile END, "
            "nc_applied=COALESCE(%s, nc_applied) "
            "WHERE account_id=%s AND gcal_id=%s AND user_id=%s",
            (delay_s, error, ok, sync_token, ok, event_count, reconcile, applied_name,
             row["account_id"], row["gcal_id"], row["user_id"]))
    _run(go)


def set_nc_slug(row: Dict[str, Any], slug: str) -> None:
    _run(lambda cur: cur.execute(
        "UPDATE brain_google_calendars SET nc_href=%s WHERE account_id=%s AND gcal_id=%s AND user_id=%s",
        (slug, row["account_id"], row["gcal_id"], row["user_id"])))


def delete_calendar_rows(row: Dict[str, Any]) -> None:
    _run(lambda cur: cur.execute(
        "DELETE FROM brain_google_calendars WHERE account_id=%s AND gcal_id=%s AND user_id=%s",
        (row["account_id"], row["gcal_id"], row["user_id"])))


def apply_events(account_id: str, gcal_id: str, items: List[Dict[str, Any]], full: bool,
                 series_of) -> set:
    """Store Google's events. `full`: `items` is the whole calendar (anything not in it
    goes). Otherwise a delta: a cancelled single event is deleted, a cancelled INSTANCE of
    a recurring one is kept (it becomes an EXDATE). Returns the series that changed."""
    def go(cur):
        dirty = set()
        if full:
            cur.execute("SELECT DISTINCT series_id FROM brain_google_events WHERE account_id=%s AND gcal_id=%s",
                        (account_id, gcal_id))
            dirty |= {r[0] for r in cur.fetchall()}
            cur.execute("DELETE FROM brain_google_events WHERE account_id=%s AND gcal_id=%s", (account_id, gcal_id))
        for it in items:
            sid = series_of(it)
            dirty.add(sid)
            if it.get("status") == "cancelled" and not it.get("recurringEventId"):
                cur.execute("DELETE FROM brain_google_events WHERE account_id=%s AND gcal_id=%s AND event_id=%s",
                            (account_id, gcal_id, it["id"]))
                continue
            cur.execute("INSERT INTO brain_google_events(account_id,gcal_id,event_id,series_id,data) "
                        "VALUES (%s,%s,%s,%s,%s) ON CONFLICT (account_id,gcal_id,event_id) "
                        "DO UPDATE SET series_id=EXCLUDED.series_id, data=EXCLUDED.data",
                        (account_id, gcal_id, it["id"], sid, json.dumps(it)))
        return dirty
    return _run(go)


def series_events(account_id: str, gcal_id: str, series_id: str) -> List[Dict[str, Any]]:
    def go(cur):
        cur.execute("SELECT data FROM brain_google_events WHERE account_id=%s AND gcal_id=%s AND series_id=%s",
                    (account_id, gcal_id, series_id))
        return [r[0] if isinstance(r[0], dict) else json.loads(r[0]) for r in cur.fetchall()]
    return _run(go)


def events_by_series(account_id: str, gcal_id: str) -> Dict[str, List[Dict[str, Any]]]:
    """Every cached Google event of the calendar, grouped by series."""
    def go(cur):
        cur.execute("SELECT series_id, data FROM brain_google_events WHERE account_id=%s AND gcal_id=%s",
                    (account_id, gcal_id))
        out: Dict[str, List[Dict[str, Any]]] = {}
        for sid, data in cur.fetchall():
            out.setdefault(sid, []).append(data if isinstance(data, dict) else json.loads(data))
        return out
    return _run(go)


def drop_series(account_id: str, gcal_id: str, series_id: str) -> None:
    """Forget the cached events of a series we just deleted in Google (the next pull reports it)."""
    _run(lambda cur: cur.execute("DELETE FROM brain_google_events WHERE account_id=%s AND gcal_id=%s AND series_id=%s",
                                 (account_id, gcal_id, series_id)))


def set_link_etags(account_id: str, gcal_id: str, etags: Dict[str, str]) -> None:
    """{filename: etag} as Nextcloud reports it after our writes (the map's `nc_etag`)."""
    def go(cur):
        for fn, et in etags.items():
            cur.execute("UPDATE brain_google_links SET nc_etag=%s WHERE account_id=%s AND gcal_id=%s AND nc_filename=%s",
                        (et, account_id, gcal_id, fn))
    _run(go)


def all_series(account_id: str, gcal_id: str) -> set:
    def go(cur):
        cur.execute("SELECT DISTINCT series_id FROM brain_google_events WHERE account_id=%s AND gcal_id=%s",
                    (account_id, gcal_id))
        return {r[0] for r in cur.fetchall()}
    return _run(go)


def count_series_events(account_id: str, gcal_id: str) -> int:
    def go(cur):
        cur.execute("SELECT count(DISTINCT series_id) FROM brain_google_events WHERE account_id=%s AND gcal_id=%s",
                    (account_id, gcal_id))
        return int(cur.fetchone()[0])
    return _run(go)


def pushed_map(account_id: str, gcal_id: str) -> Dict[str, Dict[str, str]]:
    def go(cur):
        cur.execute("SELECT series_id, filename, etag, ics_hash FROM brain_google_pushed "
                    "WHERE account_id=%s AND gcal_id=%s", (account_id, gcal_id))
        return {r[0]: {"filename": r[1], "etag": r[2], "hash": r[3]} for r in cur.fetchall()}
    return _run(go)


def upsert_pushed(account_id: str, gcal_id: str, series_id: str, filename: str, etag: str, ics_hash: str) -> None:
    _run(lambda cur: cur.execute(
        "INSERT INTO brain_google_pushed(account_id,gcal_id,series_id,filename,etag,ics_hash) "
        "VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (account_id,gcal_id,series_id) "
        "DO UPDATE SET filename=EXCLUDED.filename, etag=EXCLUDED.etag, ics_hash=EXCLUDED.ics_hash",
        (account_id, gcal_id, series_id, filename, etag, ics_hash)))


def delete_pushed(account_id: str, gcal_id: str, series_id: str = "") -> None:
    """One series, or (empty `series_id`) every record of the calendar."""
    if series_id:
        _run(lambda cur: cur.execute("DELETE FROM brain_google_pushed WHERE account_id=%s AND gcal_id=%s "
                                     "AND series_id=%s", (account_id, gcal_id, series_id)))
    else:
        _run(lambda cur: cur.execute("DELETE FROM brain_google_pushed WHERE account_id=%s AND gcal_id=%s",
                                     (account_id, gcal_id)))


def set_etags(account_id: str, gcal_id: str, etags: Dict[str, str]) -> None:
    """{filename: etag} as Nextcloud reports it now."""
    def go(cur):
        for fn, et in etags.items():
            cur.execute("UPDATE brain_google_pushed SET etag=%s WHERE account_id=%s AND gcal_id=%s AND filename=%s",
                        (et, account_id, gcal_id, fn))
    _run(go)


# ── two-way: pair state, identity map, conflict log ──────────────────────────

LINK_COLS = ("series_id, nc_filename, nc_uid, origin, g_etag, g_updated, nc_etag, base_hash, base, last_dir, "
             "flip_count, fail_count, quarantined")
LINK_KEYS = ("series_id filename uid origin g_etag g_updated nc_etag base_hash base last_dir flip_count "
             "fail_count quarantined").split()


def links_of(account_id: str, gcal_id: str) -> Dict[str, Dict[str, Any]]:
    def go(cur):
        cur.execute(f"SELECT {LINK_COLS} FROM brain_google_links WHERE account_id=%s AND gcal_id=%s",
                    (account_id, gcal_id))
        out = {}
        for r in cur.fetchall():
            d = dict(zip(LINK_KEYS, r))
            d["base"] = _j(d["base"])
            out[d["series_id"]] = d
        return out
    return _run(go)


def put_link(account_id: str, gcal_id: str, link: Dict[str, Any]) -> None:
    def go(cur):
        cur.execute(
            "INSERT INTO brain_google_links(account_id,gcal_id,series_id,nc_filename,nc_uid,origin,g_etag,g_updated,"
            "nc_etag,base_hash,base,last_dir,flip_count,fail_count,quarantined,synced) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,now()) "
            "ON CONFLICT (account_id,gcal_id,series_id) DO UPDATE SET nc_filename=EXCLUDED.nc_filename, "
            "nc_uid=EXCLUDED.nc_uid, origin=EXCLUDED.origin, g_etag=EXCLUDED.g_etag, g_updated=EXCLUDED.g_updated, "
            "nc_etag=EXCLUDED.nc_etag, base_hash=EXCLUDED.base_hash, base=EXCLUDED.base, last_dir=EXCLUDED.last_dir, "
            "flip_count=EXCLUDED.flip_count, fail_count=EXCLUDED.fail_count, quarantined=EXCLUDED.quarantined, "
            "synced=now()",
            (account_id, gcal_id, link["series_id"], link["filename"], link["uid"], link["origin"], link["g_etag"],
             link["g_updated"], link["nc_etag"], link["base_hash"], json.dumps(link["base"]), link["last_dir"],
             link["flip_count"], link["fail_count"], link["quarantined"]))
    _run(go)


def delete_link(account_id: str, gcal_id: str, series_id: str = "") -> None:
    """One link, or (empty `series_id`) the whole map of the pair."""
    if series_id:
        _run(lambda cur: cur.execute("DELETE FROM brain_google_links WHERE account_id=%s AND gcal_id=%s "
                                     "AND series_id=%s", (account_id, gcal_id, series_id)))
    else:
        _run(lambda cur: cur.execute("DELETE FROM brain_google_links WHERE account_id=%s AND gcal_id=%s",
                                     (account_id, gcal_id)))


CONFLICT_KEEP = 50


def add_conflicts(account_id: str, gcal_id: str, items: List[tuple]) -> None:
    """[(series_id, kind)]: ids and kinds only, never event text. Keeps the newest 50."""
    if not items:
        return
    def go(cur):
        for sid, kind in items:
            cur.execute("INSERT INTO brain_google_conflicts(account_id,gcal_id,series_id,kind) VALUES (%s,%s,%s,%s)",
                        (account_id, gcal_id, sid, kind))
        cur.execute("DELETE FROM brain_google_conflicts WHERE account_id=%s AND gcal_id=%s AND id NOT IN "
                    "(SELECT id FROM brain_google_conflicts WHERE account_id=%s AND gcal_id=%s ORDER BY at DESC, id DESC LIMIT %s)",
                    (account_id, gcal_id, account_id, gcal_id, CONFLICT_KEEP))
    _run(go)


def conflicts_of(user_id: str, account_id: str, gcal_id: str, limit: int = CONFLICT_KEEP) -> List[Dict[str, Any]]:
    def go(cur):
        cur.execute("SELECT k.series_id, k.kind, k.at FROM brain_google_conflicts k "
                    "JOIN brain_google_calendars c ON c.account_id=k.account_id AND c.gcal_id=k.gcal_id "
                    "WHERE k.account_id=%s AND k.gcal_id=%s AND c.user_id=%s ORDER BY k.at DESC, k.id DESC LIMIT %s",
                    (account_id, gcal_id, user_id, limit))
        return [{"id": r[0], "kind": r[1], "at": r[2].isoformat()} for r in cur.fetchall()]
    return _run(go)


_PAIR_SET = {"sync_mode", "write_enabled", "dry_run", "review_state", "approve_once", "last_plan", "last_stats"}


def set_pair(row: Dict[str, Any], **fields) -> None:
    """Worker-side update of the pair state (whitelisted columns; jsonb columns take a dict)."""
    bad = set(fields) - _PAIR_SET
    if bad:
        raise ValueError("not a pair column")
    sets = ", ".join(f"{k}=%s" for k in fields)
    vals = [json.dumps(v) if isinstance(v, dict) else v for v in fields.values()]
    _run(lambda cur: cur.execute(f"UPDATE brain_google_calendars SET {sets} WHERE account_id=%s AND gcal_id=%s "
                                 "AND user_id=%s", (*vals, row["account_id"], row["gcal_id"], row["user_id"])))


def disable_twoway(user_id: str, account_id: str) -> bool:
    """«Stop allowing changes» (or Google refused the scope): the feature goes off and every two-way pair of
    the account goes back behind a NEW preview. The old plan is dropped, so nobody can «Apply» a stale one."""
    def go(cur):
        cur.execute("UPDATE brain_google_features f SET enabled=false FROM brain_google_accounts a "
                    "WHERE f.account_id=a.id AND a.id=%s AND a.user_id=%s AND f.feature='calendar_twoway' RETURNING 1",
                    (account_id, user_id))
        done = cur.fetchone() is not None
        cur.execute("UPDATE brain_google_calendars SET dry_run=true, approve_once=false, last_plan='{}'::jsonb, "
                    "review_state='' WHERE account_id=%s AND user_id=%s AND sync_mode='twoway'", (account_id, user_id))
        return done
    return _run(go)


def pair_mode(user_id: str, account_id: str, gcal_id: str, mode: str) -> bool:
    """The person's choice. `twoway`: a fresh pair (empty map, dry run first, a sync now).
    `readonly` on a pair that is two-way only switches writes OFF (the map, and anything created
    in Nextcloud and not yet sent, stay untouched); on a pair that never was two-way it is a no-op."""
    def go(cur):
        if mode == "twoway":
            cur.execute("UPDATE brain_google_calendars SET sync_mode='twoway', write_enabled=true, dry_run=true, "
                        "review_state='', approve_once=false, last_plan='{}'::jsonb, next_sync=now(), "
                        "sync_requested=true WHERE user_id=%s AND account_id=%s AND gcal_id=%s AND selected "
                        "AND (sync_mode<>'twoway') RETURNING 1", (user_id, account_id, gcal_id))
            done = cur.fetchone() is not None
            if not done:                       # already two-way: writes on again, behind a NEW preview
                cur.execute("UPDATE brain_google_calendars SET write_enabled=true, next_sync=now(), "
                            "dry_run=CASE WHEN write_enabled THEN dry_run ELSE true END, "
                            "last_plan=CASE WHEN write_enabled THEN last_plan ELSE '{}'::jsonb END, "
                            "approve_once=false WHERE user_id=%s "
                            "AND account_id=%s AND gcal_id=%s AND sync_mode='twoway' RETURNING 1",
                            (user_id, account_id, gcal_id))
                done = cur.fetchone() is not None
            return done
        cur.execute("UPDATE brain_google_calendars SET write_enabled=false WHERE user_id=%s AND account_id=%s "
                    "AND gcal_id=%s RETURNING 1", (user_id, account_id, gcal_id))
        return cur.fetchone() is not None
    return _run(go)


def apply_pair(user_id: str, account_id: str, gcal_id: str) -> bool:
    """«Apply» after a dry run or a needs-review pause: the next run executes, once. The approval is
    bound to what the person SAW: the number of deletions in the shown plan (`approved_deletes`). A run
    that finds more than that goes back to review instead of executing a plan nobody looked at."""
    def go(cur):
        cur.execute("UPDATE brain_google_calendars SET dry_run=false, approve_once=true, sync_requested=true, "
                    "next_sync=now(), last_plan = last_plan || jsonb_build_object('approved_deletes', "
                    "COALESCE((last_plan->>'delete_n')::int,0) + COALESCE((last_plan->>'delete_g')::int,0)) "
                    "WHERE user_id=%s AND account_id=%s AND gcal_id=%s AND sync_mode='twoway' "
                    "AND write_enabled RETURNING 1", (user_id, account_id, gcal_id))
        return cur.fetchone() is not None
    return _run(go)


def sync_overview(user_id: str) -> Dict[str, Any]:
    """For the metric/notification path: how many of the person's accounts need attention."""
    def go(cur):
        cur.execute("SELECT count(*) FILTER (WHERE needs_reauth), count(*) FROM brain_google_accounts WHERE user_id=%s",
                    (user_id,))
        r = cur.fetchone()
        cur.execute("SELECT count(*) FROM brain_google_calendars WHERE user_id=%s AND selected AND last_error<>'' "
                    "AND last_error NOT IN ('dav.partial','sync.partial','google.needs_reauth')", (user_id,))
        return {"needs_reauth": int(r[0]), "accounts": int(r[1]), "errors": int(cur.fetchone()[0])}
    return _run(go)


def unnotified_reauth() -> List[tuple]:
    """[(user_id, account_id)] that need reconnecting and were never told."""
    def go(cur):
        cur.execute("SELECT user_id, id FROM brain_google_accounts WHERE needs_reauth AND NOT reauth_notified")
        return [(r[0], r[1]) for r in cur.fetchall()]
    return _run(go)
