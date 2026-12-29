# SPDX-License-Identifier: MPL-2.0
"""Undo log, PHASE 0: record and measure, never undo (SPEC §235, docs/design/2026-11-15-action-undo-log.md).

For every effectful tool call that goes through the dispatcher (`orchestrator._exec_tool`) one
row is written: tool, person, space, the idempotency key HASH, timestamp, the declared
reversibility class, the result STATUS, and (only when it is known without any content) the
NAME of the inverse action with ids as arguments. There is no executor, no UI, no tool the
model can see: the only reader is `stats()` (counts), so the design doc's decision rule can be
applied after a week of data.

Flag. `UNDO_LOG=1` (default OFF). Off: `record()` returns at once and no file is created.

Classes (the doc's E / A / N / READ, plus the honest «unknown»):

    reversible    an exact inverse exists (delete what was created, cancel what was started)
    compensable   a before-image would be needed (the old values of an edit, the old state of a light)
    irreversible  a message left, a page was acted on, a host changed: nothing recalls it
    unknown       not classified (an MCP/OpenAPI tool that is not read-only, a tool missing here)
    none          read-only or ERI-internal (versioned artifact): no row

Privacy: no argument, result, error text, subject, body, name or note is ever stored. The
inverse carries ONLY arguments named in the tool's declaration, and only a value that matches that
field's strict shape (a task ref with a digit, `domain.object`, `ABC-12`); anything else is dropped. The
status is an enum; an error is not stored at all. The key is the idempotency HMAC hash, which
cannot be matched against guessed arguments.

Retention: `UNDO_LOG_RETENTION_D` days (default 30), purged at start and by a daily worker.
Store: `/data/undo_log.sqlite` (`UNDO_LOG_STORE`), WAL, `secure_delete`, 0600.
Reads are scoped: a person sees their own counts, the owner sees everyone's.

Known gaps, on purpose: approved UI-card actions (`card_actions`) do not go through the
dispatcher yet; phone actions are classified (`DEVICE`) but not recorded.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import sqlite3
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple
from brain_core import sqlite_migrate as _sqlite_migrate

from . import workers
from . import instance as _inst

log = logging.getLogger("brain-assist.undo_log")

REVERSIBLE, COMPENSABLE, IRREVERSIBLE, UNKNOWN, NONE = (
    "reversible", "compensable", "irreversible", "unknown", "none")
CLASSES = (REVERSIBLE, COMPENSABLE, IRREVERSIBLE, UNKNOWN)       # the ones that get a row
ALL_CLASSES = CLASSES + (NONE,)

# Result statuses: the dispatcher's own outcome, never a text.
DONE, FAILED, UNKNOWN_ST, REFUSED = "done", "failed", "unknown", "refused"
STATUSES = (DONE, FAILED, UNKNOWN_ST, REFUSED)

# One strict shape per id field: a bare word («Latte») or a name must not pass as an id.
TASK_REF = re.compile(r"^(?=.*\d)[A-Za-z0-9_-]{4,64}$")      # opaque ref, always has a digit
ENTITY_ID = re.compile(r"^[a-z_]+\.[a-z0-9_]+$")             # may carry a room name: it is an id
TICKET_KEY = re.compile(r"^[A-Z][A-Z0-9]*-\d+$")
ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")                  # the values of an enum flip


def enabled() -> bool:
    return os.getenv("UNDO_LOG", "0").strip().lower() in ("1", "on", "true", "yes")


def retention_days() -> int:
    try:
        return min(3650, max(1, int(_inst.getenv("UNDO_LOG_RETENTION_D", "30"))))
    except ValueError:
        return 30


# ── declarations ────────────────────────────────────────────────────────────

def _flip(arg: str, pairs: Dict[str, str]) -> Callable[[Dict[str, Any]], Dict[str, Any]]:
    def f(args: Dict[str, Any]) -> Dict[str, Any]:
        v = str(args.get(arg) or "").strip().lower()
        return {arg: pairs[v]} if v in pairs else {}
    return f


@dataclass(frozen=True)
class Rev:
    cls: str
    inverse: str = ""                          # the NAME of the inverse action ("" = none known)
    ids: Tuple[Tuple[str, Any], ...] = ()      # (argument, its strict shape): copied into the inverse only if it matches
    flip: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None   # inverse of an enum argument
    when: Optional[Callable[[Dict[str, Any]], bool]] = None             # only these calls are effects


def _act(*names: str) -> Callable[[Dict[str, Any]], bool]:
    return lambda a: str(a.get("action") or "").strip().lower() in names


def _not_act(*names: str) -> Callable[[Dict[str, Any]], bool]:
    return lambda a: str(a.get("action") or "").strip().lower() not in names


_ON_OFF = {"turn_on": "turn_off", "turn_off": "turn_on", "toggle": "toggle"}

# Every registered tool MUST be here (tests/test_undo_log.py): a new effectful tool without a
# reversibility declaration fails CI. Keep it next to `tests/test_idempotency_declarations.py`.
REVERSIBILITY: Dict[str, Rev] = {
    # reversible: an exact inverse exists
    "task_add": Rev(REVERSIBLE, "task_delete"),
    "calendar_add": Rev(REVERSIBLE, "calendar_delete"),
    "ticket_create": Rev(REVERSIBLE, "ticket_trash"),
    "ticket_comment": Rev(REVERSIBLE, "ticket_trash"),
    "ticket_report": Rev(REVERSIBLE, "ticket_trash"),
    "ticket_open": Rev(REVERSIBLE, "ticket_trash"),           # SPEC §880: the inbox tool; closing the ticket undoes it
    "timer": Rev(REVERSIBLE, "timer_cancel", when=_not_act("list")),
    "follow_up": Rev(REVERSIBLE, "follow_up_cancel", when=_not_act("list")),
    "whatsapp_trust": Rev(REVERSIBLE, "whatsapp_trust", flip=_flip("action", {"add": "remove", "remove": "add"}),
                          when=_act("add", "remove")),
    "delegate_task": Rev(REVERSIBLE, "job_cancel"),
    "piano_lavoro": Rev(REVERSIBLE, "job_cancel"),
    "board_plan": Rev(REVERSIBLE, "job_cancel"),
    "deep_research": Rev(REVERSIBLE, "job_cancel"),
    "terapia_pianifica": Rev(REVERSIBLE, "terapia_annulla"),
    # compensable: a before-image would be needed
    "task_update": Rev(COMPENSABLE, "task_update", ids=(("id", TASK_REF),)),
    "calendar_move": Rev(COMPENSABLE, "calendar_update"),
    "remember": Rev(COMPENSABLE, "memory_delete"),
    "wiki_create": Rev(REVERSIBLE, "wiki_trash"),             # SPEC §806.10: pages go to the wiki trash, 30 days
    "wiki_update": Rev(COMPENSABLE, "wiki_restore_version"),   # every edit is a new version: one click restores
    "journal_note": Rev(COMPENSABLE, "journal_delete"),
    "home_control": Rev(COMPENSABLE, "home_control", ids=(("entity_id", ENTITY_ID),), flip=_flip("action", _ON_OFF)),
    "camera_privacy": Rev(COMPENSABLE, "camera_privacy", flip=_flip("state", {"on": "off", "off": "on"})),
    "save_skill": Rev(COMPENSABLE, "skill_restore"),
    "ticket_update": Rev(COMPENSABLE, "ticket_update", ids=(("key", TICKET_KEY),)),
    "terapia_annulla": Rev(COMPENSABLE, "terapia_pianifica"),
    "aderenza_terapia": Rev(COMPENSABLE, "", when=lambda a: bool(a.get("segna"))),
    "paperless_upload": Rev(COMPENSABLE, "paperless_delete"),
    "nextcloud_upload": Rev(COMPENSABLE, "nextcloud_delete"),
    # SPEC §859: a new folder or file can be deleted; a move goes back with another move; a delete is IN the Nextcloud
    # trash bin but nothing here restores it
    "mail_save_attachments": Rev(COMPENSABLE, "nextcloud_delete"),
    "nextcloud_mkdir": Rev(COMPENSABLE, "nextcloud_delete"),
    "nextcloud_write_text": Rev(COMPENSABLE, "nextcloud_delete"),
    "nextcloud_move": Rev(COMPENSABLE, "nextcloud_move"),
    "nextcloud_delete": Rev(IRREVERSIBLE),
    # SPEC §861: a created link is revoked with share_revoke; a revoked link cannot be brought back
    "share_create": Rev(COMPENSABLE, "share_revoke"),
    "share_revoke": Rev(IRREVERSIBLE),
    # irreversible: nothing recalls it
    "mail_send": Rev(IRREVERSIBLE),
    "send_whatsapp_to_contact": Rev(IRREVERSIBLE),   # a delivered WhatsApp text cannot be recalled
    "urgent_call": Rev(IRREVERSIBLE),            # a ring that happened cannot be recalled (a cancel only stops it)
    "leave_message": Rev(IRREVERSIBLE),
    "azione_server": Rev(IRREVERSIBLE),
    "code_task": Rev(IRREVERSIBLE),
    # ERI Architect (SPEC §811): each only opens an approval card; the executor's own audit line records the effect
    "agent_create": Rev(IRREVERSIBLE),
    "agent_update": Rev(IRREVERSIBLE),
    "agent_copy": Rev(IRREVERSIBLE),
    "mcp_register": Rev(IRREVERSIBLE),
    "mcp_from_openapi": Rev(IRREVERSIBLE),
    "generate_image": Rev(IRREVERSIBLE),     # GPU time or money spent (the artifact itself can be deleted)
    "browser_click": Rev(IRREVERSIBLE),
    "browser_type": Rev(IRREVERSIBLE),
    "browser_select": Rev(IRREVERSIBLE),
    "browser_login": Rev(IRREVERSIBLE),
    "browser_point": Rev(IRREVERSIBLE),
    # SPEC 952: each is a draft + the owner's yes; undoing is done on the Booking page (types, invites and holds can be removed there)
    "booking_types": Rev(IRREVERSIBLE),
    "booking_link": Rev(IRREVERSIBLE),
    "booking_open": Rev(IRREVERSIBLE),
    "booking_decide": Rev(IRREVERSIBLE),
    "booking_block": Rev(IRREVERSIBLE),
    # SPEC 1008: no tool deletes a project, un-applies a face, unlinks or moves a chat back; the person does it in the app
    "project_create": Rev(IRREVERSIBLE),
    "project_set_faces": Rev(IRREVERSIBLE),
    "project_move_chat": Rev(IRREVERSIBLE),
    "project_link": Rev(IRREVERSIBLE),
    "project_link_folder": Rev(IRREVERSIBLE),
}

# Read-only, or ERI-internal and already versioned (`artifact`, `mostra_ui`, `convert_file`), or a
# wrapper whose inner call is dispatched (and logged) under its own name (`use_tool`, `consult_agent`).
# `credentials_for_page` changes nothing by itself (the form steps that follow are browser_type/click).
# `browser_open/back/download...` navigate and read: the doc counts them irreversible, but that would
# bury the signal under every page view, so they are not logged (decision recorded in the doc, P0 status).
NO_EFFECT = (
    "agenda_brief", "booking_list", "artifact", "ask_brain", "ask_user", "background_task_status", "browser_back",
    "browser_close", "browser_download", "browser_look", "browser_open", "browser_read", "browser_scroll",
    "browser_wait", "credentials_for_page", "calendar_free", "calendar_list", "camera_look", "cerca_wiki", "check_availability",
    "ask_caller", "code_architecture", "consult_agent", "conta_documenti", "contact_info", "convert_file", "create_office_file",
    "elenca_documenti", "estrai_da_documenti", "github_issue", "github_issues", "github_repo",
    "github_repos", "home_state", "isocrona", "leggi_documento", "leggi_wiki", "load_skill", "load_tools", "search_history", "expand_history",
    "agent_notes_rewrite", "agent_blueprint", "agent_draft", "agent_test", "location", "project_list", "wiki_search", "wiki_read", "wiki_list", "wiki_link_suggest", "mail_accounts", "mail_read", "mail_read_attachment", "mail_show", "mail_search", "mail_triage", "nextcloud_list", "nextcloud_read", "share_stage", "share_list", "send_file", "drive_search", "drive_read", "attachment_view", "mostra_ui", "nearby_places",
    "hub_search", "hub_describe", "hub_propose_install", "percorso", "confirm_action", "project_diagram", "project_diagrams", "project_files", "server_files", "python", "run_code", "read_url",
    "public_web_search", "research_status", "stato_server", "task_list", "ticket_get", "ticket_list", "use_tool", "weather",
    "web_search", "request_connector_setup", "setup_status", "setup_discovery", "propose_host_change",
    # SPEC §936: each only shows a `finance_write` card; the effect is the approved card's, recorded when it runs
    "finance_link_start", "finance_link_complete", "finance_adopt_session", "finance_add_account", "finance_import_statement",
    "finance_sync_now", "finance_split_write",
    "setup_finance_status", "setup_finance_guide",
    # SPEC §999.9b: the Files custodian only reads, or puts a decision card in front of the person (nothing is moved until their yes)
    "files_tree", "files_where", "files_cards", "files_propose",
    "finance_activity_create", "finance_activity_supersede", "finance_quote_set", "finance_instrument_map", "finance_cost_basis_set",
    "finance_transfer_write", "finance_plan_write", "finance_rule_write", "finance_asset_write", "finance_entity_write", "finance_cashflow_write",
    "cashflow_spendable", "cashflow_forecast", "cashflow_upcoming", "cashflow_reserves", "cashflow_year", "cashflow_regularity", "cashflow_allocation",
    "cashflow_alerts",
)
for _n in NO_EFFECT:
    REVERSIBILITY[_n] = Rev(NONE)

# Phone actions (run on the phone, `idempotency.DEVICE`): classified for P1, not recorded in P0.
DEVICE: Dict[str, str] = {
    "calendar_events": NONE, "contacts_search": NONE, "read_notifications": NONE, "clipboard_read": NONE,
    "current_location": NONE, "take_photo": NONE, "share_screen": NONE, "open_app": NONE, "navigate": NONE,
    "set_timer": REVERSIBLE, "set_alarm": REVERSIBLE, "calendar_create": REVERSIBLE,
    "set_volume": COMPENSABLE, "flashlight": COMPENSABLE, "dnd": COMPENSABLE, "media_control": COMPENSABLE,
    "call": IRREVERSIBLE, "send_sms": IRREVERSIBLE, "reply_notification": IRREVERSIBLE,
    "tasker_run": IRREVERSIBLE,
}


def classify(name: str, args: Dict[str, Any], tool: Any = None, extra: bool = False) -> Tuple[str, Optional[Rev]]:
    """The class of this call (`none` = no row). An MCP/OpenAPI tool (`extra`) is `unknown`
    unless its server says read-only; a built-in tool missing from the table is `unknown`."""
    rev = REVERSIBILITY.get(name)
    if rev is None or extra:
        if extra and getattr(tool, "read_only", False):
            return NONE, None
        return UNKNOWN, None
    if rev.cls == NONE:
        return NONE, rev
    if rev.when is not None:
        try:
            if not rev.when(args or {}):
                return NONE, rev
        except Exception:  # noqa: BLE001
            return UNKNOWN, rev
    return rev.cls, rev


def inverse_of(rev: Optional[Rev], args: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:
    """Name and structural arguments of the inverse: ids and enum flips only, never a free text."""
    if rev is None or not rev.inverse:
        return "", {}
    out: Dict[str, Any] = {}
    for k, shape in rev.ids:
        v = (args or {}).get(k)
        if isinstance(v, (str, int)) and not isinstance(v, bool) and shape.match(str(v)):
            out[k] = str(v)
    if rev.flip is not None:
        try:
            out.update({k: v for k, v in rev.flip(args or {}).items() if isinstance(v, str) and ID_RE.match(v)})
        except Exception:  # noqa: BLE001
            pass
    return rev.inverse, out


# ── store ───────────────────────────────────────────────────────────────────

_MIGRATIONS = [_sqlite_migrate.Migration(1, "base", sql="""
CREATE TABLE IF NOT EXISTS undo_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts REAL NOT NULL,
  expires REAL NOT NULL,
  person TEXT NOT NULL,
  space TEXT NOT NULL DEFAULT '',
  tool TEXT NOT NULL,
  cls TEXT NOT NULL,
  status TEXT NOT NULL,
  idem_key TEXT NOT NULL DEFAULT '',
  inverse TEXT NOT NULL DEFAULT '',
  inverse_args TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_undo_ts ON undo_log(ts);
CREATE INDEX IF NOT EXISTS ix_undo_person ON undo_log(person, ts);
""")]
_EXPECT = {"undo_log": ("id", "ts", "expires", "person", "space", "tool", "cls", "status", "idem_key", "inverse",
                        "inverse_args")}


def _store() -> str:
    from . import datadir
    return os.getenv("UNDO_LOG_STORE") or os.path.join(datadir.data_dir(), "undo_log.sqlite")


def _db() -> sqlite3.Connection:
    path = _store()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    new = not os.path.exists(path)
    c = sqlite3.connect(path, timeout=5, isolation_level=None)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA secure_delete=ON")
    c.execute("PRAGMA journal_mode=WAL")
    _sqlite_migrate.migrate(c, _MIGRATIONS, expect=_EXPECT)
    if new:
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    return c


def insert(person: str, space: str, tool: str, cls: str, status: str, idem_key: str = "",
           inverse: str = "", inverse_args: Optional[Dict[str, Any]] = None,
           now: Optional[float] = None) -> None:
    now = now if now is not None else time.time()
    if cls not in CLASSES or status not in STATUSES:
        raise ValueError((cls, status))
    c = _db()
    try:
        c.execute("INSERT INTO undo_log(ts, expires, person, space, tool, cls, status, idem_key, inverse, inverse_args)"
                  " VALUES(?,?,?,?,?,?,?,?,?,?)",
                  (now, now + retention_days() * 86400.0, person or "", space or "", tool, cls, status,
                   idem_key or "", inverse, json.dumps(inverse_args or {}, sort_keys=True) if inverse_args else ""))
    finally:
        c.close()


def record(ctx: Any, name: str, args: Dict[str, Any], status: str, tool: Any = None,
           idem_key: str = "") -> None:
    """The dispatcher's hook. Never raises into the turn; a no-op when the flag is off."""
    if not enabled():
        return
    try:
        extra = name in (getattr(ctx, "extra_tools", None) or {})
        cls, rev = classify(name, args if isinstance(args, dict) else {}, tool, extra)
        if cls == NONE:
            return
        if not idem_key:
            from . import idempotency
            try:
                idem_key = idempotency.key_for(ctx, name, args if isinstance(args, dict) else {},
                                               getattr(tool, "idem_fields", ()) or ())
            except Exception:  # noqa: BLE001
                idem_key = ""
        inv, inv_args = inverse_of(rev, args if isinstance(args, dict) else {})
        p = ctx.principal
        insert(p.user_id, getattr(getattr(p, "space", None), "id", "") or "", name, cls, status,
               idem_key, inv, inv_args)
    except Exception:  # noqa: BLE001 — the log must never make a tool fail
        log.exception("undo_log: not recorded")


def record_approved(row: Dict[str, Any], ok: bool) -> None:
    """An approved MCP write that just ran (single or batch decision): the same
    counts-only row as a dispatched call. Class `unknown` (an MCP write the server
    does not mark reversible); the tool is `mcp.<server>.<tool>`, no argument, no
    result. A no-op when the flag is off."""
    if not enabled():
        return
    insert(row.get("owner") or "", row.get("space_id") or "", f"mcp.{str(row.get('arg') or '')[:100]}",
           UNKNOWN, DONE if ok else FAILED)


def status_for(outcome: str, refused: bool) -> str:
    """Map the dispatcher's idempotency outcome ('done'/'failed'/'unknown'/'') to a status."""
    if refused:
        return REFUSED
    return {"done": DONE, "failed": FAILED, "unknown": UNKNOWN_ST}.get(outcome, "")


# ── retention ───────────────────────────────────────────────────────────────

def purge(now: Optional[float] = None) -> int:
    if not os.path.exists(_store()):
        return 0
    c = _db()
    try:
        return c.execute("DELETE FROM undo_log WHERE expires < ?", (now if now is not None else time.time(),)).rowcount
    finally:
        c.close()


_LOOP: Optional["asyncio.Task[None]"] = None
_EVERY_S = 86400.0


async def _loop() -> None:
    await asyncio.sleep(600.0)
    while True:
        workers.beat("undo_log_purge")
        try:
            purge()
        except Exception:  # noqa: BLE001
            log.exception("undo_log purge failed")
        await asyncio.sleep(_EVERY_S)


def start_worker() -> None:
    global _LOOP
    if not enabled() or (_LOOP is not None and not _LOOP.done()):
        return
    try:
        _LOOP = workers.supervise("undo_log_purge", _loop, stale_after=_EVERY_S + 3600, critical=False)
    except RuntimeError:
        return


async def stop_worker() -> None:
    global _LOOP
    if _LOOP is not None:
        _LOOP.cancel()
        try:
            await _LOOP
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass
        _LOOP = None


# ── measurement: counts only ────────────────────────────────────────────────

def stats(person: Optional[str] = None, days: int = 7, now: Optional[float] = None) -> Dict[str, Any]:
    """Counts of effectful calls per tool and class, and the share of each class. `person` None =
    everyone (the owner's view); a person sees only their own. Calls that ran count as
    `executed` (status done/unknown/failed); refusals are counted apart. Never returns a row."""
    out: Dict[str, Any] = {"enabled": enabled(), "days": days, "total": 0, "by_class": {}, "share": {},
                           "by_tool": {}, "by_status": {}}
    if not os.path.exists(_store()):
        return out
    since = (now if now is not None else time.time()) - max(1, days) * 86400.0
    q = "SELECT tool, cls, status, COUNT(*) n FROM undo_log WHERE ts>=?"
    prm: List[Any] = [since]
    if person is not None:
        q += " AND person=?"
        prm.append(person)
    c = _db()
    try:
        rows = c.execute(q + " GROUP BY tool, cls, status", prm).fetchall()
    finally:
        c.close()
    by_class: Dict[str, int] = {k: 0 for k in CLASSES}
    for r in rows:
        out["by_status"][r["status"]] = out["by_status"].get(r["status"], 0) + r["n"]
        if r["status"] == REFUSED:
            continue                      # it did nothing: not an effect
        by_class[r["cls"]] += r["n"]
        t = out["by_tool"].setdefault(r["tool"], {"class": r["cls"], "calls": 0})
        t["calls"] += r["n"]
    total = sum(by_class.values())
    out["total"] = total
    out["by_class"] = by_class
    out["share"] = {k: round(v / total, 3) if total else 0.0 for k, v in by_class.items()}
    return out


def render(s: Dict[str, Any]) -> str:
    lines = [f"undo log, last {s['days']} days: {s['total']} effectful calls (enabled={s['enabled']})"]
    for k in CLASSES:
        lines.append(f"  {k:13s} {s['by_class'].get(k, 0):6d}  {s['share'].get(k, 0) * 100:5.1f}%")
    for t, v in sorted(s["by_tool"].items(), key=lambda kv: -kv[1]["calls"]):
        lines.append(f"  {t:22s} {v['class']:13s} {v['calls']:6d}")
    return "\n".join(lines)


if __name__ == "__main__":      # python -m assist.undo_log [days]
    import sys
    print(render(stats(None, int(sys.argv[1]) if len(sys.argv) > 1 else 7)))
