# SPDX-License-Identifier: MPL-2.0
"""«Connect Google»: the person's own Google accounts, and which calendars to mirror.

Routes (all `/v1/users/{user_id}/google...`, SELF ONLY, from the person's signed-in
dashboard session): an administrator, a service token, an MCP/agent token or the LAN
admin token cannot link, list or change somebody's Google accounts. The e-mail of an
account is therefore shown to its owner and to nobody else.

Nothing here returns a token, a code, a verifier or a sealed value.
"""
import logging
import os
import re
from typing import Any, Dict, Optional

from brain_core.auth.actor import VIA_OIDC
from brain_core.auth.deps import require_actor
from fastapi import APIRouter, Body, Depends, HTTPException, Query

from . import google_api as gapi
from . import google_store as gst
from .identity import _keyring, _lc, known_users
from brain_core import connector_crypto as _cc

log = logging.getLogger("brain_api.google")
router = APIRouter()

_NAME_BAD = re.compile(r"[\x00-\x1f\x7f<>\"\\/]")
MIRROR_PREFIX = "Google – "


def _err(status: int, code: str, msg: str) -> HTTPException:
    return HTTPException(status, msg, headers={"X-Error-Code": code})


def _person(user_id: str, act) -> str:
    """The caller must BE `user_id`, through their own dashboard session."""
    uid = _lc(user_id)
    if act.via != VIA_OIDC:
        raise _err(403, "google.web_only", "Google accounts are managed from your own dashboard session")
    if act.user_id != uid or uid not in known_users():
        raise _err(403, "google.self_only", "only the person themselves can manage their Google accounts")
    return uid


def _ring():
    """The connector key, REQUIRED: a Google refresh token is never stored in clear,
    whatever CONNECTOR_ENCRYPTION says."""
    try:
        ring = _keyring()
    except _cc.ConnectorCryptoError:
        ring = None
    if ring is None:
        raise _err(503, "google.key_required", "this install has no usable connector key: Google cannot be linked")
    return ring


def mirror_name(name: str, fallback: str) -> str:
    """The Nextcloud calendar's display name: always «Google – <name>»."""
    n = _NAME_BAD.sub("", (name or "").strip())
    if n.startswith(MIRROR_PREFIX.strip()):
        n = n[len(MIRROR_PREFIX.strip()):].lstrip(" -–—")
    n = (n or _NAME_BAD.sub("", fallback).strip() or "calendar")[:80]
    return MIRROR_PREFIX + n


def _twoway(acc: Dict[str, Any]) -> Dict[str, Any]:
    """«Allow changes from ERI» for one account. `allowed`: the feature is on AND Google granted the
    full calendar scope for it; `granted`: the grant (at Google) holds that scope at all."""
    from . import google_twoway as gtw
    scopes = gst.feature_scopes(acc["id"]).get("calendar_twoway")
    return {"allowed": scopes is not None and gapi.CAL_FULL in scopes.split(),
            "enabled": scopes is not None, "granted": gapi.CAL_FULL in (acc["scopes"] or "").split(),
            "global": gtw.write_globally_enabled()}


def mail_state(acc: Dict[str, Any]) -> Dict[str, Any]:
    """«Read my Gmail» for one account. `enabled`: the feature is on (and the person has not stopped it);
    `granted`: Google's grant holds the read-only Gmail scope at all (it stays after «Stop mail access»,
    until the person removes ERI in their Google account); `allowed`: both, i.e. ERI may read."""
    scopes = gst.feature_scopes(acc["id"]).get("gmail_readonly")
    enabled = scopes is not None
    granted = gapi.GMAIL_READ in (acc["scopes"] or "").split()
    # Per write capability, for the «Allow ERI to organise / reply» screen: `released` is the operator's switch
    # (GMAIL_WRITE_FEATURES), `enabled` the person's feature, `granted` Google's grant, `allowed` all three.
    fs = gst.feature_scopes(acc["id"])
    write = {}
    for f in sorted(gapi.OPTIONAL_FEATURES):
        if f not in gapi.GMAIL_MAIL_FEATURES:
            continue
        sc = fs.get(f)
        need = gapi.FEATURES[f][0]
        write[f] = {"released": gapi.write_enabled(f), "enabled": sc is not None,
                    "granted": need in (acc["scopes"] or "").split(),
                    "allowed": gapi.write_enabled(f) and sc is not None and need in (sc or "").split()}
    return {"enabled": enabled, "granted": granted, "allowed": enabled and gapi.GMAIL_READ in (scopes or "").split(),
            "write": write}


IMAP_NOTICE = ("Read my Gmail over IMAP. Google only offers IMAP with the FULL-mailbox permission: ERI would be able to "
               "read, send and permanently delete every message in this Gmail, exactly like an app password would, but "
               "the access can be revoked and each token lives about an hour. ERI itself only reads through it. "
               "Turn this on only if you accept that.")


def imap_state(acc: Dict[str, Any]) -> Dict[str, Any]:
    """«Read my Gmail over IMAP» for one account. `released`: the operator switch (GMAIL_IMAP_FEATURES); `enabled`: the
    person's feature; `granted`: Google's grant holds the full-mailbox scope at all (it stays after «Stop», until the
    person removes ERI at Google); `allowed`: all three. `notice` is the text the screen must show BEFORE asking."""
    scopes = gst.feature_scopes(acc["id"]).get("gmail_imap")
    enabled = scopes is not None
    granted = gapi.GMAIL_FULL in (acc["scopes"] or "").split()
    released = gapi.imap_enabled()
    return {"released": released, "enabled": enabled, "granted": granted,
            "allowed": released and enabled and gapi.GMAIL_FULL in (scopes or "").split(), "notice": IMAP_NOTICE}


def drive_state(acc: Dict[str, Any]) -> Dict[str, Any]:
    """«Read my Google Drive» for one account (same three flags as `mail_state`) plus the folders linked."""
    scopes = gst.feature_scopes(acc["id"]).get("drive_readonly")
    enabled = scopes is not None
    granted = gapi.DRIVE_READ in (acc["scopes"] or "").split()
    return {"enabled": enabled, "granted": granted, "allowed": enabled and gapi.DRIVE_READ in (scopes or "").split()}


def pair_state(c: Dict[str, Any], allowed: bool) -> str:
    """What the person sees for a calendar: readonly | preview (dry run) | needs_review | paused | twoway."""
    if c.get("sync_mode") != "twoway":
        return "readonly"
    if c.get("review_state") == "needs_review":
        return "needs_review"
    if not c.get("write_enabled") or not allowed or c.get("access_role") not in ("owner", "writer"):
        return "paused"
    return "preview" if c.get("dry_run") else "twoway"


def _view(uid: str, acc: Dict[str, Any], ring) -> Dict[str, Any]:
    sec = gst.open_secrets(acc, ring)
    cals = gst.calendars_of(uid, acc["id"])
    tw = _twoway(acc)
    counts = gst.conflict_counts(uid, acc["id"])
    for c in cals:
        c["name"] = mirror_name(c["nc_name"], c["summary"])
        c["pair"] = pair_state(c, tw["allowed"] and tw["global"])
        c["conflicts"] = counts.get(c["id"], 0)
        c["can_apply"] = c["pair"] in ("preview", "needs_review") and bool(c.get("last_plan"))
    return {"id": acc["id"], "email": sec.get("email_secret", ""), "features": gst.features_of(acc["id"]),
            "scopes": acc["scopes"].split(), "needs_reauth": acc["needs_reauth"],
            "reauth_reason": acc["reauth_reason"], "twoway": tw, "mail": mail_state(acc), "imap": imap_state(acc), "drive": drive_state(acc),
            "drive_folders": gst.drive_folders(uid, acc["id"]), "calendars": cals,
            "calendar_on": "calendar_mirror" in gst.features_of(acc["id"])}


@router.get("/v1/google/setup")
def google_setup(act=Depends(require_actor)):
    """Administrators: is Google configured on this install, and the exact redirect URI
    to register in Google Cloud. No secret, ever."""
    act.ensure_admin()
    from .tasks import _assist_internal_token
    from . import google_twoway as gtw
    return {**gapi.setup_state(), "notify_ready": bool(_assist_internal_token()),
            "sync_enabled": os.getenv("GOOGLE_SYNC", "1") != "0", "write_enabled": gtw.write_globally_enabled(),
            "write_scope": gapi.CAL_FULL, "counters": dict(gtw.COUNTERS)}      # counts only, since the last restart


@router.get("/v1/users/{user_id}/google")
def google_status(user_id: str, act=Depends(require_actor)):
    uid = _person(user_id, act)
    out: Dict[str, Any] = {"available": gapi.available(), "mail_client": gapi.available(gapi.MAIL_PROFILE), "features": sorted(gapi.FEATURES),
                           "key_ready": True, "accounts": []}
    try:
        ring = _ring()
    except HTTPException:
        out["key_ready"] = False
        ring = None
    if ring is not None:
        out["accounts"] = [_view(uid, a, ring) for a in gst.accounts_of(uid)]
    return out


@router.post("/v1/users/{user_id}/google/connect")
def google_connect(user_id: str, body: Dict[str, Any] = Body(default={}), act=Depends(require_actor)):
    """Where to send the browser: Google's consent screen, with a single-use state bound
    to this person and a PKCE challenge. `account_id` asks for MORE access on an account
    already linked (incremental authorization)."""
    uid = _person(user_id, act)
    _ring()
    if not gapi.available() and not gapi.available(gapi.MAIL_PROFILE):
        raise _err(409, "google.unavailable", "this install does not offer «Connect Google»")
    account_id, hint = str(body.get("account_id") or ""), ""
    asked = body.get("features")
    if not asked and account_id:
        # «Reconnect» asks again for what the account already had (a Gmail-only account must not be
        # sent to a calendar consent screen); calendar changes are a separate, explicit opt-in.
        have = gst.features_of(account_id) if gst.account(uid, account_id) else []
        asked = [f for f in have if f in gapi.FEATURES and f not in ("calendar_twoway", "gmail_imap")] or ["calendar_mirror"]
        if gapi.mail_client_configured():
            # two clients, two consent screens: a plain «Reconnect» renews one side (`client: "mail"` = Gmail), never both at once
            side = body.get("client") == gapi.MAIL_PROFILE
            asked = [f for f in asked if (f in gapi.MAIL_FEATURE_SET) == side] or (["gmail_readonly"] if side else ["calendar_mirror"])
    features = [str(f) for f in (asked or ["calendar_mirror"])]
    if not features or any(f not in gapi.FEATURES for f in features):
        raise _err(422, "google.bad_feature", "unknown feature")
    try:
        profile = gapi.profile_for(features)
    except gapi.GoogleError as e:
        raise _err(e.status, e.code, str(e))
    if not gapi.available(profile):
        raise _err(409, "google.unavailable", "this install does not offer «Connect Google»")
    if "calendar_twoway" in features:
        # «Allow changes from ERI»: only as MORE access on an account already linked (the account keeps
        # working read-only until the person gives it), and never while the install's write switch is off
        from . import google_twoway as gtw
        if not account_id:
            raise _err(422, "google.account_required", "allowing changes is done on an account that is already linked")
        if not gtw.write_globally_enabled():
            raise _err(409, "google.write_disabled", "this install does not allow changing Google calendars")
    if "gmail_imap" in features:
        # The full-mailbox scope (it adds permanent delete + IMAP): never bundled, never on a new account, only on
        # one that already reads mail, only when the operator released it and the person acknowledged the notice.
        if features != ["gmail_imap"]:
            raise _err(422, "google.imap_alone", "the IMAP permission is asked on its own, never together with other access")
        if not gapi.imap_enabled():
            raise _err(409, "google.imap_disabled", "this install does not allow reading Gmail over IMAP")
        if not account_id or "gmail_readonly" not in (gst.features_of(account_id) if gst.account(uid, account_id) else []):
            raise _err(422, "google.account_required", "IMAP is added to a Gmail account that already reads mail")
        if body.get("acknowledge") is not True:
            raise _err(422, "google.imap_ack", "confirm that you understand this permission can read, send and permanently delete mail")
    if account_id:
        acc = gst.account(uid, account_id)
        if not acc:
            raise _err(404, "google.no_account", "no such Google account")
        hint = gst.open_secrets(acc, _ring()).get("email_secret", "")
    else:
        if len(gst.accounts_of(uid)) >= gst.MAX_ACCOUNTS_PER_PERSON:
            raise _err(422, "google.account_limit", f"at most {gst.MAX_ACCOUNTS_PER_PERSON} Google accounts per person")
    state, verifier, challenge = gapi.new_flow()
    if not gst.put_state(uid, state, verifier, ",".join(features), account_id):
        raise _err(429, "google.pending_limit", "too many sign-ins in progress: finish or wait a few minutes")
    return {"url": gapi.authorize_url(state, challenge, features, hint), "state": state}


@router.post("/v1/users/{user_id}/google/callback")
async def google_callback(user_id: str, body: Dict[str, Any] = Body(default={}), act=Depends(require_actor)):
    """Google sent the browser back with `code` and our `state` (or `error`)."""
    uid = _person(user_id, act)
    ring = _ring()
    state = str(body.get("state") or "")
    if not state.startswith(gapi.STATE_PREFIX) or len(state) > 200:
        raise _err(403, "google.bad_state", "this sign-in is not yours or has expired: start again")
    st = gst.take_state(uid, state)
    if st is None:
        raise _err(403, "google.bad_state", "this sign-in is not yours or has expired: start again")
    if body.get("error"):
        # consent denied (access_denied) or any provider error: nothing is stored
        raise _err(409, "google.denied", "Google access was not granted")
    code = str(body.get("code") or "")
    if not code or len(code) > 512 or not re.fullmatch(r"[A-Za-z0-9._~/\-]+", code):
        raise _err(422, "google.bad_code", "missing or malformed code")
    asked = [f for f in st["features"].split(",") if f in gapi.FEATURES]
    features = [f for f in asked if f not in gapi.OPTIONAL_FEATURES]     # must be granted
    try:
        profile = gapi.profile_for(asked)           # the client the flow started on, from the features stored with its state
        tok = await gapi.exchange_code(code, st["verifier"], profile)
    except gapi.GoogleError as e:
        raise _err(e.status if e.status < 600 else 502, e.code, str(e))
    # Scope downgrade: with granular consent the person may untick what we need.
    missing = gapi.missing_scopes(tok["scope"], features)
    if missing:
        await _drop_unused_grant(tok)
        if gapi.GMAIL_READ in missing:
            # granular consent: the person unticked «Read your email». Say exactly that; an existing
            # account keeps working as it was (the grant is not revoked while somebody holds it).
            raise _err(409, "google.gmail_not_granted",
                       "Google did not give ERI permission to read your Gmail: tick «View your email messages "
                       "and settings» on Google's screen and try again")
        if gapi.GMAIL_FULL in missing:
            raise _err(409, "google.gmail_imap_not_granted",
                       "Google did not give ERI the full mailbox permission: tick it on Google's screen and try again; "
                       "your Gmail keeps working as before")
        if gapi.DRIVE_READ in missing:
            raise _err(409, "google.drive_not_granted",
                       "Google did not give ERI permission to read your Drive: tick «See and download all your "
                       "Google Drive files» on Google's screen and try again")
        raise _err(409, "google.scope_missing", "the access we need was not granted: tick every box and try again")
    # granular consent: an optional (write) feature the person left unticked is simply not enabled
    features += [f for f in asked if f in gapi.OPTIONAL_FEATURES and not gapi.missing_scopes(tok["scope"], [f])]
    if asked and not features:
        # an incremental consent that asked ONLY for optional (write) permissions and got none of them: say so,
        # keep the account exactly as it was, and end a grant nobody else holds
        await _drop_unused_grant(tok)
        raise _err(409, "google.write_not_granted",
                   "Google did not give ERI the extra permission: tick it on Google's screen and try again")
    existing = gst.account_by_sub(uid, tok["sub"])
    if st["account_id"] and (not existing or existing["id"] != st["account_id"]):
        # asked for more access on account A but signed in as B
        await _drop_unused_grant(tok)
        raise _err(409, "google.wrong_account", "you signed in with a different Google account")
    old_secrets = gst.open_secrets(existing, ring) if existing else {}
    skey = "refresh_token_mail" if profile == gapi.MAIL_PROFILE else "refresh_token"
    old_refresh = old_secrets.get(skey, "")
    refresh = tok["refresh_token"] or old_refresh          # re-consent may not return a new one
    if not refresh:
        await _drop_unused_grant(tok)
        raise _err(409, "google.no_refresh_token",
                   "Google did not give lasting access: remove this app in your Google account's third-party access and connect again")
    # A re-consent returns a NEW refresh token: the old one is simply replaced. It is never
    # revoked: Google's revoke ends the whole grant, which would kill the token just saved.
    acc_id = existing["id"] if existing else gst.new_account_id()
    scopes = " ".join(sorted(set(tok["scope"].split()) | set((existing or {}).get("scopes", "").split())))
    # the other client's grant stays as it is: both refresh tokens live in the same sealed record
    plain = {k: v for k, v in old_secrets.items() if k in ("refresh_token", "refresh_token_mail", "scope_mail")}
    plain.update({skey: refresh, "email_secret": tok["email"]})
    if profile == gapi.MAIL_PROFILE:
        plain["scope_mail"] = tok["scope"]                 # what the mail client's grant holds (Google merges earlier grants in)
    gst.upsert_account(uid, acc_id, tok["sub"], gst.sealed_for(uid, acc_id, plain, ring),
                       scopes, features, {f: tok["scope"] for f in features})
    # every enabled feature of THIS client: what Google grants NOW (with two clients, never the other client's features)
    # a first consent on the mail client holds ONLY what it asked: never write its scope set over the features that another
    # grant (the default client's) still carries, only over the ones this consent was for
    mine = None if not gapi.mail_client_configured() else list(features)
    gst.set_feature_scopes(acc_id, tok["scope"], mine)
    gapi.forget_access(acc_id)
    if "calendar_mirror" in gst.features_of(acc_id):       # a Gmail-only account has no calendar scope: do not ask
        try:
            cals = await gapi.list_calendars(acc_id, plain.get("refresh_token", refresh))
            gst.merge_calendars(uid, acc_id, cals)
        except gapi.GoogleError as e:
            log.warning("google: calendar list failed for a new account (%s)", e.code)
    log.info("google: %s linked an account (%s)", uid, acc_id)
    return _view(uid, gst.account(uid, acc_id), ring)


async def _drop_unused_grant(tok: Dict[str, Any]) -> None:
    """A sign-in we are refusing: end its grant at Google ONLY when nobody holds that Google
    account. Otherwise (a re-consent that unticked a box, a second person linking the same
    account) revoking would destroy a working connection."""
    if not gst.sub_in_use(tok["sub"]):
        await gapi.revoke(tok["refresh_token"] or tok["access_token"])


def _own_account(uid: str, account_id: str) -> Dict[str, Any]:
    acc = gst.account(uid, account_id)
    if not acc:
        raise _err(404, "google.no_account", "no such Google account")
    return acc


@router.post("/v1/users/{user_id}/google/accounts/{account_id}/calendars/refresh")
async def google_refresh_calendars(user_id: str, account_id: str, act=Depends(require_actor)):
    uid = _person(user_id, act)
    ring = _ring()
    acc = _own_account(uid, account_id)
    refresh = gst.open_secrets(acc, ring).get("refresh_token", "")
    if not refresh:
        raise _err(409, "google.needs_reauth", "reconnect this account")
    try:
        gst.merge_calendars(uid, acc["id"], await gapi.list_calendars(acc["id"], refresh))
    except gapi.NeedsReauth as e:
        gst.set_reauth(uid, acc["id"], e.reason)
        raise _err(409, "google.needs_reauth", "reconnect this account")
    except gapi.GoogleError as e:
        raise _err(502 if e.status >= 500 else e.status, e.code, str(e))
    return _view(uid, gst.account(uid, acc["id"]), ring)


@router.put("/v1/users/{user_id}/google/accounts/{account_id}/calendars")
def google_set_calendars(user_id: str, account_id: str, body: Dict[str, Any] = Body(default={}),
                         act=Depends(require_actor)):
    """{calendars: [{id, selected, name?}]}. The target is always a calendar the mirror
    CREATES (named «Google – <name>»): an existing Nextcloud calendar cannot be chosen."""
    uid = _person(user_id, act)
    ring = _ring()
    acc = _own_account(uid, account_id)
    items = body.get("calendars")
    if not isinstance(items, list) or len(items) > 200:
        raise _err(422, "google.bad_body", "calendars: a list is expected")
    known = {c["id"] for c in gst.calendars_of(uid, acc["id"])}
    for it in items:
        cid = str((it or {}).get("id") or "")
        if cid not in known:
            raise _err(404, "google.no_calendar", "unknown calendar")
        name: Optional[str] = None
        if it.get("name") is not None:
            name = mirror_name(str(it["name"]), "")[len(MIRROR_PREFIX):]
        gst.select_calendar(uid, acc["id"], cid, bool(it.get("selected")), name)
    return _view(uid, gst.account(uid, acc["id"]), ring)


@router.delete("/v1/users/{user_id}/google/accounts/{account_id}/changes")
def google_stop_changes(user_id: str, account_id: str, act=Depends(require_actor)):
    """«Stop allowing changes»: ERI stops writing to Google at once and the account is read-only again.
    Google keeps the broader permission until the person removes it in their Google account (or
    reconnects): the reply says so, it is not hidden."""
    uid = _person(user_id, act)
    ring = _ring()
    acc = _own_account(uid, account_id)
    gst.disable_twoway(uid, acc["id"])
    log.info("google: %s stopped allowing changes (%s)", uid, acc["id"])
    return {**_view(uid, gst.account(uid, acc["id"]), ring), "permission_remains_at_google": True}


@router.delete("/v1/users/{user_id}/google/accounts/{account_id}/mail")
def google_stop_mail(user_id: str, account_id: str, act=Depends(require_actor)):
    """«Stop mail access»: ERI stops reading this Gmail at once (the feature goes off, the mail tools drop the
    mailbox) and the calendar is untouched. Google keeps the permission until the person removes ERI in their
    Google account or disconnects the account here (which ends the WHOLE grant, calendar included): the reply
    says so, it is not hidden."""
    uid = _person(user_id, act)
    ring = _ring()
    acc = _own_account(uid, account_id)
    gst.disable_feature(uid, acc["id"], "gmail_readonly")
    gst.disable_feature(uid, acc["id"], "gmail_imap")      # the broader permission never outlives the read feature
    gapi.forget_access(acc["id"])
    log.info("google: %s stopped mail access (%s)", uid, acc["id"])
    return {**_view(uid, gst.account(uid, acc["id"]), ring), "permission_remains_at_google": True}


@router.delete("/v1/users/{user_id}/google/accounts/{account_id}/mail/imap")
def google_stop_imap(user_id: str, account_id: str, act=Depends(require_actor)):
    """«Stop reading over IMAP»: the full-mailbox feature goes off at once and its cached token is dropped. Mail reading
    over the REST API is untouched. Google keeps the full-mailbox permission until the person removes ERI in their
    Google account (the reply says so): that is the only way to take it back."""
    uid = _person(user_id, act)
    ring = _ring()
    acc = _own_account(uid, account_id)
    gst.disable_feature(uid, acc["id"], "gmail_imap")
    gapi.forget_access(acc["id"])
    log.info("google: %s stopped IMAP access (%s)", uid, acc["id"])
    return {**_view(uid, gst.account(uid, acc["id"]), ring), "permission_remains_at_google": True}


@router.delete("/v1/users/{user_id}/google/accounts/{account_id}/drive")
def google_stop_drive(user_id: str, account_id: str, act=Depends(require_actor)):
    """«Stop Drive access»: ERI stops reading this Drive at once (the feature goes off, the linked folders are
    forgotten and the next ingest cycle removes what they had indexed). Same honesty as «Stop mail access»: Google
    keeps the permission until the person removes ERI in their Google account."""
    uid = _person(user_id, act)
    ring = _ring()
    acc = _own_account(uid, account_id)
    gst.disable_feature(uid, acc["id"], "drive_readonly")
    for f in gst.drive_folders(uid, acc["id"]):
        gst.drive_remove_folder(uid, acc["id"], f["folder_id"])
    log.info("google: %s stopped drive access (%s)", uid, acc["id"])
    return {**_view(uid, gst.account(uid, acc["id"]), ring), "permission_remains_at_google": True}


def _own_pair(uid: str, acc: Dict[str, Any], gcal_id: str) -> Dict[str, Any]:
    c = next((x for x in gst.calendars_of(uid, acc["id"]) if x["id"] == gcal_id), None)
    if c is None:
        raise _err(404, "google.no_calendar", "unknown calendar")
    return c


@router.put("/v1/users/{user_id}/google/accounts/{account_id}/calendars/{gcal_id}/mode")
def google_set_mode(user_id: str, account_id: str, gcal_id: str, body: Dict[str, Any] = Body(default={}),
                    act=Depends(require_actor)):
    """{mode: "twoway" | "readonly"}. Two-way needs the account's «allow changes», a calendar the person
    may edit and the install's write switch; it always starts as a dry run. `readonly` on a two-way
    pair only switches writing off (nothing is deleted, nothing pending is lost)."""
    from . import google_twoway as gtw
    uid = _person(user_id, act)
    ring = _ring()
    acc = _own_account(uid, account_id)
    cal = _own_pair(uid, acc, gcal_id)
    mode = str(body.get("mode") or "")
    if mode not in ("twoway", "readonly"):
        raise _err(422, "google.bad_mode", "mode: twoway or readonly")
    if mode == "twoway":
        if not gtw.write_globally_enabled():
            raise _err(409, "google.write_disabled", "this install does not allow changing Google calendars")
        if not _twoway(acc)["allowed"]:
            raise _err(409, "google.write_not_allowed", "allow changes from ERI for this account first")
        if cal["access_role"] not in ("owner", "writer"):
            raise _err(409, "google.calendar_read_only", "this Google calendar is read-only for you")
        if not cal["selected"]:
            raise _err(409, "google.not_mirrored", "choose this calendar for mirroring first")
    gst.pair_mode(uid, acc["id"], gcal_id, mode)
    return _view(uid, gst.account(uid, acc["id"]), ring)


@router.post("/v1/users/{user_id}/google/accounts/{account_id}/calendars/{gcal_id}/apply")
def google_apply(user_id: str, account_id: str, gcal_id: str, act=Depends(require_actor)):
    """«Apply» after the preview (or after a paused sync): the next run writes, once."""
    uid = _person(user_id, act)
    ring = _ring()
    acc = _own_account(uid, account_id)
    cal = _own_pair(uid, acc, gcal_id)
    if cal["sync_mode"] != "twoway" or not cal["last_plan"]:
        raise _err(409, "google.no_preview", "there is no preview to apply yet")
    gst.apply_pair(uid, acc["id"], gcal_id)
    return _view(uid, gst.account(uid, acc["id"]), ring)


@router.get("/v1/users/{user_id}/google/accounts/{account_id}/calendars/{gcal_id}/conflicts")
def google_conflicts(user_id: str, account_id: str, gcal_id: str, act=Depends(require_actor)):
    """The small conflict log: kinds, event ids and times, never an event's text."""
    uid = _person(user_id, act)
    acc = _own_account(uid, account_id)
    _own_pair(uid, acc, gcal_id)
    return {"conflicts": gst.conflicts_of(uid, acc["id"], gcal_id)}


@router.post("/v1/users/{user_id}/google/accounts/{account_id}/sync")
def google_sync_now(user_id: str, account_id: str, act=Depends(require_actor)):
    uid = _person(user_id, act)
    acc = _own_account(uid, account_id)
    if acc["needs_reauth"]:
        raise _err(409, "google.needs_reauth", "reconnect this account first")
    return {"queued": gst.request_sync(uid, acc["id"])}


@router.delete("/v1/users/{user_id}/google/accounts/{account_id}")
async def google_disconnect(user_id: str, account_id: str,
                            mirrors: str = Query("keep", pattern="^(keep|remove)$"),
                            act=Depends(require_actor)):
    """Revoke the grant at Google (POST body) and delete the tokens. `mirrors=keep`
    leaves the Nextcloud calendars as ordinary calendars; `remove` deletes the ones the
    mirror created (never any other)."""
    uid = _person(user_id, act)
    ring = _ring()
    acc = _own_account(uid, account_id)
    sec = gst.open_secrets(acc, ring)
    # The grant is shared by everybody who linked this same Google account: revoke only when
    # this is the last holder; otherwise just forget our copy (and say nothing about why).
    # Two OAuth clients = two grants (calendar/Drive and ERI Mail): both end here, each with its own token.
    shared = gst.sub_in_use(acc["sub"], acc["id"])
    revoked = False
    if not shared:
        for k in ("refresh_token", "refresh_token_mail"):
            if sec.get(k):
                revoked = (await gapi.revoke(sec[k])) or revoked
    gapi.forget_access(acc["id"])
    gst.delete_account(uid, acc["id"], keep_mirrors=(mirrors == "keep"))
    log.info("google: %s unlinked an account (%s), revoked=%s", uid, acc["id"], revoked)
    return {"status": "deleted", "revoked": revoked, "mirrors": mirrors}
