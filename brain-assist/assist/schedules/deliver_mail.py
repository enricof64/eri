# SPDX-License-Identifier: MPL-2.0
"""Mail delivery of a scheduled run (SPEC §899, design 2026-12-11 unified schedules, phase 6, decision D2).

The threat is a model-written body sent to an address the model (or an injected document) chose. So:

- **Sender** is the assistant's own mailbox (`MAIL_AUTOREPLY_ACCOUNT`, operator-set). Never a person's mailbox:
  `himalaya.send_raw(..., autoreply_job=True)` only opens for `himalaya.is_autoreply`, and a person's mailbox still needs
  a `SendAuthority` that no job holds.
- **Recipients** are typed by the person, checked for syntax here, **fixed at creation** and stored on the job. A model, a
  prompt, a tool result or a document never reads or changes them. Saving a list needs the confirmation token that
  `check()` returns for exactly that list and that person: the form shows the list back (with the «external address»
  flags), the person confirms, the token travels with the save. Editing the list asks again.
- **Body** is the stored run text, rendered by code into a fixed template (subject = job name; a fixed footer). The model
  writes no header, recipient or link beyond the text. The report also goes as a **PDF** rendered by the converter
  (`CONVERT_URL`) with the artifact viewer's own markdown renderer; without a converter the mail carries the body only and
  the run outcome says so.
- **Limits**: per job and per person daily send caps, one retry with a back-off, and one message per recipient, so a
  rejected address never blocks the others and is switched off (`mail_off`) with a notice in the chat.
- **Work spaces never mail** (same rule as WhatsApp).
- Logs carry channel and outcome only, never a body or an address.

Everything is behind `AUTOMATIONS_MAIL_ENABLED` (off by default) and needs the assistant mailbox to be configured.
"""
from __future__ import annotations

import asyncio
import hmac
import logging
import os
import re
import secrets
import time
from typing import Any, Dict, List, Optional, Tuple

log = logging.getLogger("brain-assist.schedules")

MAX_RECIPIENTS = 5
BODY_CHARS = 20000
SUBJECT_CHARS = 120
_SEAL = secrets.token_bytes(32)          # a restart invalidates a token: the form asks for the confirmation again
_REJECTED = re.compile(r"(?i)\b55\d\b|user unknown|no such user|mailbox (?:unavailable|not found|does not exist)|"
                       r"recipient (?:rejected|address rejected)|unknown recipient|invalid recipient")


def enabled() -> bool:
    return os.getenv("AUTOMATIONS_MAIL_ENABLED", "").strip().lower() in ("1", "true", "yes", "on")


def _int(name: str, default: int) -> int:
    try:
        return max(1, int(float(os.getenv(name, str(default)))))
    except ValueError:
        return default


def per_job_day() -> int:
    return _int("AUTOMATIONS_MAIL_PER_JOB_DAY", 3)


def per_person_day() -> int:
    return _int("AUTOMATIONS_MAIL_PER_PERSON_DAY", 10)


def retry_delay_s() -> float:
    try:
        return max(0.0, float(os.getenv("AUTOMATIONS_MAIL_RETRY_S", "20")))
    except ValueError:
        return 20.0


def mailbox():
    """The assistant's own mailbox, or None (not configured: the mail sink is hidden and refused)."""
    from .. import himalaya
    for name in himalaya.autoreply_accounts():
        acc = himalaya.account(name)
        if acc is not None and himalaya.is_autoreply(acc):
            return acc
    return None


def available() -> bool:
    return enabled() and mailbox() is not None


# ── recipients ──────────────────────────────────────────────────────────────

def normalize(raw: Any) -> Tuple[List[str], Optional[str]]:
    """`(addresses, error)`: lower-case, deduplicated, in the order given. Plain addresses only: no display name, no
    list in one string, no control character."""
    from .. import himalaya
    if raw is None:
        return [], None
    if not isinstance(raw, (list, tuple)):
        return [], "mail_to must be a list of addresses"
    out: List[str] = []
    for x in raw:
        a = str(x or "").strip().lower()
        if not a:
            continue
        if re.search(r"[\s,;<>\"'\x00-\x1f\x7f]", a) or not himalaya.valid_address(a):
            return [], "an address is not valid"
        if a not in out:
            out.append(a)
    if len(out) > MAX_RECIPIENTS:
        return [], f"at most {MAX_RECIPIENTS} recipients"
    return out, None


def token(person: str, addrs: List[str]) -> str:
    body = "\x1f".join([(person or "").strip().lower(), *addrs])
    return hmac.new(_SEAL, body.encode(), "sha256").hexdigest()[:32]


def verify(person: str, addrs: List[str], tok: Optional[str]) -> bool:
    return bool(tok) and hmac.compare_digest(token(person, addrs).encode(), str(tok).encode())


async def own_addresses(person: str) -> List[str]:
    from .. import mailboxes
    try:
        boxes = await mailboxes.for_user(person, twins=True)
    except Exception:  # noqa: BLE001 - the flag is advisory: unknown = external
        return []
    return sorted({(a.email or "").strip().lower() for a in boxes if a.email})


async def check(person: str, raw: Any) -> Dict[str, Any]:
    """What the form shows back before the person confirms: the normalised list, which addresses are not one of the
    person's own («external address») and the confirmation token that the save must carry."""
    addrs, err = normalize(raw)
    if err:
        return {"error": err}
    own = set(await own_addresses(person))
    return {"addresses": addrs, "external": [a for a in addrs if a not in own], "confirm": token(person, addrs)}


# ── what goes out ───────────────────────────────────────────────────────────

def _one_line(s: str, n: int) -> str:
    return " ".join(re.sub(r"[\x00-\x1f\x7f]", " ", str(s or "")).split())[:n]


def render(name: str, text: str) -> Tuple[str, str]:
    """`(subject, body)` from fixed parts: the job name and the run text, nothing the model chose as a header."""
    subject = _one_line(name, SUBJECT_CHARS) or "Scheduled job"
    body = str(text or "").strip()[:BODY_CHARS]
    footer = f"\n\n--\nSent by your scheduled job «{subject}». Edit or stop it in Automazioni."
    return subject, body + footer


async def pdf_of(name: str, text: str) -> Optional[bytes]:
    """The run text as a PDF (the artifact viewer's markdown renderer through the converter); None without a converter or on
    any failure, so the mail still goes with its body."""
    try:
        from ..convert import engine, tool
        if not engine.enabled():
            return None
        doc = tool._rendered("markdown", _one_line(name, SUBJECT_CHARS) or "Report", str(text or "")[:BODY_CHARS])
        return await engine.html_to_pdf(doc, tool.WAIT_MS.get("markdown", 0))
    except Exception:  # noqa: BLE001
        log.warning("scheduled mail: PDF not made")
        return None


# ── caps ────────────────────────────────────────────────────────────────────

def _since() -> float:
    return time.time() - 86400.0


def _sent(where: str, arg: str) -> int:
    from . import store
    c = store._db()
    try:
        return int(c.execute(f"SELECT COUNT(*) FROM schedule_mail_log WHERE {where}=? AND sent_at>=?", (arg, _since())).fetchone()[0])
    finally:
        c.close()


def _count(person: str, sid: str, n: int) -> None:
    from . import store
    c = store._db()
    try:
        now = time.time()
        for _ in range(n):
            c.execute("INSERT INTO schedule_mail_log (person, schedule_id, sent_at) VALUES (?,?,?)", (person, sid, now))
        c.execute("DELETE FROM schedule_mail_log WHERE sent_at<?", (now - 7 * 86400.0,))
    finally:
        c.close()


def _chat_notice(sch: Dict[str, Any], text: str) -> None:
    cid = sch.get("conversation_id")
    if not cid:
        return
    try:
        from ..history import service as history
        st = history.store()
        conv = st.get_conversation(cid) or {}
        st.add_message(cid, "assistant", text, conv.get("current_leaf_id"), channel="schedule",
                       meta={"kind": "scheduled_notice", "schedule_id": sch.get("id")})
    except Exception:  # noqa: BLE001
        log.warning("scheduled mail: notice not posted")


# ── the send ────────────────────────────────────────────────────────────────

async def deliver(sch: Dict[str, Any], person: str, text: str) -> Dict[str, str]:
    """Send one run's text to the job's stored recipients. Returns the per-sink outcome for the run: `mail` is `ok`, `error` or
    `skipped` (nothing to send, a cap reached, no mailbox, work space); `mail_pdf` is added as `skipped` when no PDF could be
    made (no converter), so the run says the mail went without it."""
    from .. import himalaya
    from . import store
    if not available() or sch.get("space_id") or not person:
        return {"mail": "skipped"}
    raw = sch.get("mail_to")
    stored, _err = normalize(raw if isinstance(raw, list) else [])        # re-read and re-checked at send time
    off = {str(a).lower() for a in (sch.get("mail_off") or [])}
    to = [a for a in stored if a not in off]
    if not to:
        return {"mail": "skipped"}
    sid = str(sch.get("id") or "")
    room = min(per_job_day() - _sent("schedule_id", sid), per_person_day() - _sent("person", person))
    if room <= 0:
        return {"mail": "skipped"}
    to = to[:room]
    acc = mailbox()
    subject, body = render(str(sch.get("name") or ""), text)
    pdf = await pdf_of(str(sch.get("name") or ""), text)
    files = [("report.pdf", pdf)] if pdf else []
    delivered, bad = 0, []
    for addr in to:
        ok = False
        for attempt in (0, 1):
            try:
                m = himalaya.build_message(acc, [addr], subject, body, files=files)
                try:
                    await himalaya.send_raw(acc, m, autoreply_job=True)
                except himalaya.SentButNotSaved:
                    pass                                  # delivered; only the copy in «Sent» is missing
                ok = True
                break
            except himalaya.MailError as e:
                if _REJECTED.search(str(e)):
                    bad.append(addr)                      # a permanent refusal: no second try, switch it off
                    break
                if attempt == 0:
                    await asyncio.sleep(retry_delay_s())
        if ok:
            delivered += 1
    if delivered:
        _count(person, sid, delivered)
    if bad:
        store.update(sid, {"mail_off": sorted(off | set(bad))}, touch=False)
        _chat_notice(sch, f"A recipient of «{_one_line(sch.get('name') or '', 60)}» was refused by the mail server and is "
                          f"switched off for this job ({len(bad)}). Open the job in Automazioni to correct the list.")
    out = {"mail": "ok" if delivered else "error"}
    if not pdf:
        out["mail_pdf"] = "skipped"
    return out
