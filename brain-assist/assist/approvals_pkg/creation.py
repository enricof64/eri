# SPDX-License-Identifier: MPL-2.0
"""Creating a request: rate and window limits, batch grouping, the `create`/`create_custom` entry points
and the automatic (policy-approved) record."""
from __future__ import annotations

import json
import re
import secrets
import time
import uuid
from typing import Any, Dict, Optional, Tuple

from ..lazy_facade import lazy_module

_ap = lazy_module("assist.approvals")  # facade, read at call time: tests patch seams there (see lazy_facade.py)
from ..auth import Principal
from .rules import log


async def create(p: Principal, channel: Dict[str, Any], session_id: Optional[str],
                 verb: str, arg: str, *, title: str = "", body: str = "") -> Dict[str, Any]:
    """Create the request and send the notification. Returns `{status, row?, error?}`:
    `created` | `duplicate` (an identical one is already pending: no new notification) |
    `too_many` | `undelivered` (the notification did not arrive: request cancelled)."""
    verb, arg = _ap.validate(verb, arg)
    text = _ap.describe(verb, arg)
    mins = max(1, round(_ap.ttl_s() / 60))
    who = str((channel or {}).get("agent") or "").strip() or _ap.assistant_name(p.user_id)
    tail = (f"Sul server: «{verb} {arg}». "
            f"Scade fra {mins} minut{'o' if mins == 1 else 'i'}. "
            + (f"Proposta da {who} dopo un avviso: approva solo se la diagnosi ti torna." if body.strip()
               else "Se non l'hai chiesto tu, nega."))
    # SPEC §164: proactive ERI's diagnosis is the card's text (one notification)
    return await _create(p, channel, session_id, verb, arg, "ops", None, None,
                         title or f"{who} vuole {text}",
                         (f"{body.strip()[:780]}\n\n{tail}" if body.strip() else tail),
                         "proactive" if body else "azione_server")


# an ERI Code card shows the WHOLE command the owner is asked to approve (the tail is where a payload sits); the push
# notification still carries only its first 1000 characters (notify._clean_payload)
CODE_BODY_MAX = 6000


_HIDDEN = re.compile("[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff\u00ad\u180e\u2028\u2029\U000e0000-\U000e007f]")
_CONTROL = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def clean_card_text(s: Any) -> str:
    """The text of an approval card without bidi controls, zero-width and other invisible or control characters (a newline and a tab
    stay). Text that is shown to a person who decides must read the way it is: no hidden part, no reordered part."""
    return _CONTROL.sub("", _HIDDEN.sub("", str(s if s is not None else "")))


async def create_custom(p: Principal, channel: Dict[str, Any], session_id: Optional[str], kind: str,
                        verb: str, arg: str, label: str, payload: Dict[str, Any], title: str,
                        body: str, source: str, open_link: Optional[str] = None,
                        params: Optional[Dict[str, Any]] = None,
                        expires_in: Optional[float] = None, image: Optional[bytes] = None,
                        remember: str = "", batch: Optional[Dict[str, Any]] = None,
                        hold_for: Optional[Principal] = None) -> Dict[str, Any]:
    """An approval of another kind (e.g. an MCP write tool): same store,
    nonce, phone flow, limits and endpoint as the server actions; on
    approval `EXECUTORS[kind](row)` runs instead of the broker. `payload` is
    what will be executed, frozen now: approving cannot change it.
    `expires_in` (s), when given, shortens the request's life below `ttl_s()`
    (a two-step confirm whose preview token expires sooner).
    SPEC §157.3: `image` (JPEG bytes, e.g. the browser page with the element
    to click outlined) is shown on the card (`image`, GET …/{id}/image);
    `remember` (a label such as «Consenti su example.org per questa
    sessione») offers a second «Approve» that also calls
    `REMEMBER_HANDLERS[kind](row)` — only for kinds that registered one.
    `hold_for` (ERI Code, 19/12): the client that is asking right now (e.g. the computer that started a
    Full-auto session). When it can approve, the request first waits for it (`delivery.hold_for_viewer`):
    no push for `code_hold_seconds()`, so the card shows on the screen that asked; nobody shows it → the
    push goes out then, once (the sweeper), as for a viewer who leaves."""
    if kind == "ops" or kind not in _ap.EXECUTORS:
        raise ValueError(f"unknown approval kind {kind!r}")
    if kind == "credential":
        remember = ""                                     # never rememberable (SPEC §232)
    if remember and kind not in _ap.REMEMBER_HANDLERS:
        remember = ""
    return await _create(p, channel, session_id, verb[:40], arg[:120], kind, label[:200],
                         json.dumps(payload, ensure_ascii=False, sort_keys=True), title, body, source,
                         open_link=open_link, params=params, expires_in=expires_in, image=image,
                         remember=remember[:120], batch=batch, hold_for=hold_for)


def _fast_approved(r: Dict[str, Any]) -> bool:
    return (r.get("status") in ("approved", "executed", "failed") and r.get("decided_at") is not None
            and float(r["decided_at"]) - float(r["created"]) <= _ap.FAST_APPROVAL_S)


def window_limit(who_w: str, who_a: tuple, now: float, cat: str = "", cap: Optional[int] = None,
                 hard_only: bool = False) -> Optional[Dict[str, Any]]:
    """None when one more request fits the window, else the `too_many` result
    with `limit: "window"`, `max`, `window_s` and `retry_after_s` (when the
    oldest request that counts leaves the window). SPEC §171."""
    # approved by the policy (SPEC §225) = not a question: never counts. A request of ERI Code names its category of action
    # (`payload.cat`): its cap counts only that category (the person's own step, `approval_policy_settings.rate_cap`), so a
    # loop of one kind of request does not block the others; the global window stays for requests without a category
    extra, args = "", ()
    if cat:
        extra, args = " AND payload LIKE ?", (f'%"cat": "{cat}"%',)
    rows = _ap._rows(f"SELECT created, status, decided_at, group_id FROM approvals WHERE {who_w} AND created>? "
                 f"AND COALESCE(decided_by,'') NOT LIKE 'policy:%'{extra} ORDER BY created", (*who_a, now - _ap.WINDOW_S, *args))
    limit = int(cap or _ap.MAX_PER_WINDOW)
    seen_groups: set = set()
    kept = []
    for r in rows:                         # a group is one question: its first row only
        g = r.get("group_id")
        if g:
            if g in seen_groups:
                continue
            seen_groups.add(g)
        kept.append(r)
    rows = kept
    counted = [r for r in rows if not _fast_approved(r)]
    hard = max(_ap.HARD_MAX_PER_WINDOW, limit)
    if len(counted) >= limit and not hard_only:
        oldest = float(counted[len(counted) - limit]["created"])
    elif len(rows) >= hard:
        oldest = float(rows[len(rows) - hard]["created"])
    else:
        return None
    return {"status": "too_many", "limit": "window", "max": limit, "window_s": _ap.WINDOW_S,
            "retry_after_s": max(1.0, oldest + _ap.WINDOW_S - now)}


def batchable_row(r: Dict[str, Any]) -> bool:
    """True when this request may be decided inside a batch (SPEC «batch approvals»)."""
    from .. import approval_batch
    pl = _ap._payload_dict(r.get("payload"))
    return not approval_batch.no_batch_reason(r.get("kind") or "ops", r["verb"], r["arg"],
                                              bool(_ap._meta(r).get("destructive")), pl)


def _grouping(p: Principal, channel: Dict[str, Any], session_id: Optional[str], kind: str, verb: str,
              arg: str, payload: Optional[str], label: Optional[str], params: Optional[Dict[str, Any]],
              batch: Optional[Dict[str, Any]], who_w: str, who_a: tuple, now: float) -> Optional[Dict[str, Any]]:
    """The group a new request belongs to: `{group_id, batch_key, risk, joined}`,
    None when it is never grouped (`no_batch` kinds/classes, no conversation or
    session to scope it), or a `too_many` result when the group is full."""
    from .. import approval_batch as ab, spaces
    batch = batch or {}
    pl = _ap._payload_dict(payload)
    if ab.no_batch_reason(kind, verb, arg, bool(batch.get("destructive")), pl):
        return None
    channel = channel or {}
    scope = (str(channel.get("conversation_id") or "")[:64] or str(session_id or "")
             or str(pl.get("session_id") or ""))
    if not scope:
        return None
    agent = str(channel.get("agent") or "").strip()[:60]
    bkey = str(batch.get("key") or arg)[:120]
    key = ab.group_key(p.user_id, spaces.space_id(p) or "", scope, agent, kind, bkey)
    open_rows = _ap._rows("SELECT id, group_id, arg FROM approvals WHERE batch_key=? AND status='pending' "
                      "AND expires>? AND created>? ORDER BY created",
                      (key, now, now - ab.GROUP_JOIN_WINDOW_S))
    if open_rows:
        if len(open_rows) >= ab.BATCH_MAX:
            return {"status": "too_many", "limit": "batch", "max": ab.BATCH_MAX}
        used = _ap._rows(f"SELECT COUNT(*) AS n FROM approvals WHERE {who_w} AND created>? AND group_id IS NOT NULL",
                     (*who_a, now - _ap.WINDOW_S))
        if used and used[0]["n"] >= ab.GROUP_ROWS_PER_WINDOW:
            return {"status": "too_many", "limit": "window", "max": ab.GROUP_ROWS_PER_WINDOW,
                    "window_s": _ap.WINDOW_S, "retry_after_s": _ap.WINDOW_S}
        return {"group_id": open_rows[0]["group_id"], "batch_key": key, "joined": True,
                "risk": ab.risk_of(params, arg, open_rows[0]["arg"])}
    return {"group_id": uuid.uuid4().hex, "batch_key": key, "joined": False,
            "risk": ab.risk_of(params, arg, None)}


async def _create(p: Principal, channel: Dict[str, Any], session_id: Optional[str], verb: str,
                  arg: str, kind: str, label: Optional[str], payload: Optional[str], title: str,
                  body: str, source: str, open_link: Optional[str] = None,
                  params: Optional[Dict[str, Any]] = None,
                  expires_in: Optional[float] = None, image: Optional[bytes] = None,
                  remember: str = "", batch: Optional[Dict[str, Any]] = None,
                  hold_for: Optional[Principal] = None) -> Dict[str, Any]:
    now = time.time()
    _ap.expire_old(now)
    # one place for every card: no direction-override, zero-width or control character in what the person reads and decides on
    title, body = clean_card_text(title), clean_card_text(body)
    label = clean_card_text(label) if label else label
    arg = clean_card_text(arg)
    from .. import spaces
    sid = spaces.space_id(p)
    who_w, who_a = _ap._mine_sql(p)
    # Fingerprint for duplicate and recently-refused checks (2026-10-25)
    fp = _ap._fingerprint(kind, verb, arg, payload)
    # «Same request» = same action, whatever its confirmation token (a new
    # preview of the same item gives a new token)
    same = [r for r in _ap._rows(f"SELECT * FROM approvals WHERE {who_w} AND verb=? AND arg=? "
                             "AND status='pending' AND kind=?", (*who_a, verb, arg, kind))
            if _ap._fingerprint(r["kind"], r["verb"], r["arg"], r.get("payload")) == fp]
    if not same and kind == "mcp" and (channel or {}).get("auto_resume"):
        # SPEC §225: an automatic turn asking for the same TOOL while one such
        # request is still waiting (other arguments): one question is enough
        same = _ap._rows(f"SELECT * FROM approvals WHERE {who_w} AND verb=? AND arg=? AND status='pending' "
                     "AND kind=?", (*who_a, verb, arg, kind))
    if same:
        return {"status": "duplicate", "row": same[0]}

    # Recently refused check (2026-10-25): auto_resume=True channel only
    if (channel or {}).get("auto_resume"):
        recent_refused = _ap._rows(f"SELECT * FROM approvals WHERE {who_w} AND verb=? AND arg=? "
                               "AND kind=? AND status IN ('expired', 'denied') AND created>?",
                               (*who_a, verb, arg, kind, now - _ap.RECENT_REFUSED_S))
        for row in recent_refused:
            # SPEC §225: an automatic turn does not re-ask the same TOOL after a
            # denial/expiry (22 of 26 MCP expiries in 30 days were such repeats
            # with other arguments); ops/code keep the exact-fingerprint match
            if kind == "mcp" or _ap._fingerprint(row["kind"], row["verb"], row["arg"], row.get("payload")) == fp:
                log.warning("APPROVAZIONI: richiesta simile negata/scaduta 30 min fa, rifiutata")
                return {"status": "recently_refused", "row": row}
    grp = _grouping(p, channel, session_id, kind, verb, arg, payload, label, params, batch, who_w, who_a, now)
    if grp and grp.get("status"):
        return grp                       # the group is full / the grouped-rows window is used up
    joined = bool(grp and grp.get("joined"))
    # a group is ONE question: it counts once toward the pending and window limits
    n = _ap._rows(f"SELECT COUNT(DISTINCT COALESCE(group_id, id)) AS n FROM approvals WHERE {who_w} "
              "AND status='pending'", who_a)
    if not joined and n and n[0]["n"] >= _ap.MAX_PENDING:
        return {"status": "too_many", "limit": "pending", "max": _ap.MAX_PENDING}
    cat = str(_ap._payload_dict(payload).get("cat") or "") if (kind == "code" and payload) else ""
    if cat:
        from .. import approval_policy_settings, spaces as _sp
        cap = approval_policy_settings.rate_cap(str(_sp.person(p) or p.user_id), cat)
    else:
        cap = None
    lim = None if joined else window_limit(who_w, who_a, now, cat, cap)
    if lim is None and cat and not joined:
        lim = window_limit(who_w, who_a, now, hard_only=True)     # one global brake across every category stays: the hard cap
    if lim is not None:
        log.warning("APPROVAZIONI: troppe richieste per %s in %d s", p.user_id, int(_ap.WINDOW_S))
        return lim
    aid = uuid.uuid4().hex
    nonce = secrets.token_hex(16)          # 128 bit
    requester, ch = _ap._requester(p, channel)
    life = _ap.ttl_s()
    if expires_in is not None:
        life = max(30.0, min(life, float(expires_in)))
    exp = now + life
    channel = channel or {}
    app = _ap.origin_app(kind, channel)
    conv = str(channel.get("conversation_id") or "")[:64] or None
    agent = str(channel.get("agent") or "").strip()[:60] or None
    meta: Dict[str, Any] = {"open_link": open_link} if open_link and open_link.startswith("brain://") else {}
    if not meta and conv and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", conv):
        # «Apri» on the phone: the conversation, where the card shows every
        # frozen parameter (2026-10-14; ERI Code passes its session instead)
        meta["open_link"] = f"brain://chat/{conv}"
    if channel.get("auto_resume"):
        # asked by a turn that continued by itself (§26.5): its expiry does not
        # start another automatic turn (no loop without a human in it)
        meta["auto"] = True
    if image:
        meta["image"] = True
    if remember:
        meta["remember"] = remember
    if grp and batch and batch.get("title"):
        meta["batch_title"] = str(batch["title"])[:120]
    _ap._write("INSERT INTO approvals (id, owner, token_name, requester, channel, session_id, verb, arg,"
           " nonce, created, expires, status, kind, label, payload, app, conversation_id, agent,"
           " params, title, body, settled, group_id, batch_key, risk, fp)"
           " VALUES (?,?,?,?,?,?,?,?,?,?,?, 'pending',?,?,?,?,?,?,?,?,?, 0,?,?,?,?)",
           (aid, p.user_id, p.token_name, requester, ch, session_id, verb, arg, nonce, now, exp,
            kind, label, payload, app, conv, agent,
            json.dumps({"params": _ap.redact_params(params or {}), **meta}, ensure_ascii=False),
            title[:200], body[:(CODE_BODY_MAX if source == "eri-code" else 1000)],
            (grp or {}).get("group_id"), (grp or {}).get("batch_key"), (grp or {}).get("risk"),
            _ap._fp(kind, verb, arg, payload, label)))
    if sid is not None:
        _ap._write("UPDATE approvals SET space_id=?, requested_by=? WHERE id=?",
               (sid, spaces.person(p), aid))
    if image:
        # written BEFORE the card goes out: a client fetches it at once
        _ap._save_image(aid, image)
    row = _ap.get(aid) or {}
    # In the chat the user is looking at: a card there, and no push if that
    # client can approve (SPEC §26.3).
    if await _ap.show_inline(row):
        _ap._write("UPDATE approvals SET inline=1 WHERE id=?", (aid,))
        log.info("APPROVAZIONE %s creata in linea: %s %s per %s", aid, verb, arg, p.user_id)
        return {"status": "created", "row": _ap.get(aid), "inline": True}
    if hold_for is not None and _ap.hold_for_viewer(row, hold_for):
        log.info("APPROVAZIONE %s creata in attesa del client che l'ha chiesta: %s %s per %s", aid, verb, arg, p.user_id)
        return {"status": "created", "row": _ap.get(aid), "inline": True, "held": True}
    if joined and _ap._rows("SELECT 1 FROM approvals WHERE group_id=? AND pushed=1 AND status='pending' LIMIT 1",
                        ((grp or {}).get("group_id"),)):
        # a member of a group whose push already went out: no push of its own (one per group)
        _ap._write("UPDATE approvals SET pushed=1 WHERE id=?", (aid,))
        log.info("APPROVAZIONE %s creata nel gruppo %s: %s %s per %s", aid, (grp or {}).get("group_id"), verb, arg, p.user_id)
        return {"status": "created", "row": _ap.get(aid), "inline": False, "grouped": True,
                "in_conversation": bool(conv)}
    res = await _ap._push_request(row, source)
    if not res.delivered:
        _ap._write("UPDATE approvals SET status='cancelled', result=? WHERE id=?",
               ("notifica non consegnata", aid))
        log.error("APPROVAZIONE %s annullata: notifica non consegnata (%s)", aid, res.error)
        return {"status": "undelivered", "error": res.error}
    log.info("APPROVAZIONE %s creata: %s %s per %s (app %s)", aid, verb, arg, p.user_id, res.app)
    # The tool text tells the model the truth (§26.3): pushed to which app, and
    # whether the card will also be in the conversation when it is opened.
    ch = (getattr(res, "channels", None) or {}).get("push") or {}
    return {"status": "created", "row": _ap.get(aid), "inline": False, "pushed": True,
            "app": ch.get("app") or res.app or "brain", "app_fallback": bool(ch.get("app_fallback")),
            "in_conversation": bool(conv)}


async def record_auto(p: Principal, channel: Dict[str, Any], session_id: Optional[str], kind: str,
                      verb: str, arg: str, label: str, payload: Dict[str, Any], rule: str,
                      params: Optional[Dict[str, Any]] = None) -> Tuple[bool, str, str]:
    """SPEC §225: an action the policy approved. Same table, so the audit trail,
    the digest and the card list show it: `decided_by = policy:<rule>`. Runs the
    kind's executor right away and returns (ok, title, body) to the caller (the
    tool result), with NO outcome push and no automatic turn: nothing was asked."""
    fn = _ap.EXECUTORS.get(kind)
    if kind in ("ops", "credential") or fn is None:      # a credential is NEVER automatic (SPEC §232)
        raise ValueError(f"no automatic approval for kind {kind!r}")
    now = time.time()
    aid = uuid.uuid4().hex
    requester, ch = _ap._requester(p, channel)
    channel = channel or {}
    _ap._write("INSERT INTO approvals (id, owner, token_name, requester, channel, session_id, verb, arg,"
           " nonce, created, expires, status, decided_at, decided_by, kind, label, payload, app,"
           " conversation_id, agent, params, title, body, settled)"
           " VALUES (?,?,?,?,?,?,?,?,?,?,?, 'approved', ?, ?, ?,?,?,?,?,?,?,?,?, 1)",
           (aid, p.user_id, p.token_name, requester, ch, session_id, verb[:40], arg[:120],
            secrets.token_hex(16), now, now + 60, now, f"policy:{rule}"[:200], kind, label[:200],
            json.dumps(payload, ensure_ascii=False, sort_keys=True), _ap.origin_app(kind, channel),
            str(channel.get("conversation_id") or "")[:64] or None,
            str(channel.get("agent") or "").strip()[:60] or None,
            json.dumps({"params": _ap.redact_params(params or {})}, ensure_ascii=False),
            f"auto: {label}"[:200], f"policy {rule}"[:1000]))
    ok, title, body = False, f"Non riuscito: {label}", "executor failed: nothing known"
    row = _ap.get(aid) or {}
    try:
        ok, title, body = await fn(row)
    except Exception as e:  # noqa: BLE001 - the audit row must record the failure
        log.exception("APPROVAZIONE %s: esecuzione automatica %s fallita", aid, kind)
        body = f"error ({type(e).__name__})"
    _ap._write("UPDATE approvals SET status=?, finished=?, rc=?, result=?, summary=? WHERE id=?",
           ("executed" if ok else "failed", time.time(), 0 if ok else 1, str(body)[:4000],
            _ap.summarize(body), aid))
    log.info("APPROVAZIONE %s automatica (%s): %s %s ok=%s", aid, rule, kind, arg, ok)
    return ok, title, str(body)
