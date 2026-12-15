# SPDX-License-Identifier: MPL-2.0
"""Temporary chat: a turn that leaves nothing behind (SPEC §713).

A client opens a connection with `hello.ephemeral = true` (or sends `ephemeral: true` to `POST /v1/assist`).
Everything the connection says lives in the server's memory, in ONE session that dies with the socket:

- no conversation: the turn has no binding (the mechanism of an eval turn, SPEC §162.3), so nothing is written to
  the history, the attachments folder, the memory episodes, the artifacts, the traces, the push inbox;
- read-only tools only (`READ_ONLY`, `allowed`), refused BEFORE their handler like in an eval turn;
- no branch;
- the turn stops when the socket closes and never notifies.

The flag travels in the turn's `channel` (`channel["ephemeral"]`), so a sub-turn inherits it, and in the session
(`Session.ephemeral`), which is where the connection knows it.

No imports from the rest of the package except `errors` and the eval policy: the orchestrator imports this.
"""
from __future__ import annotations

import asyncio
import contextvars
import logging
import os
import uuid
from typing import Any, Dict, Optional

from .errors import ApiError
from .eval import policy as eval_policy

KEY = "ephemeral"

# What a temporary chat may call: the eval's read-only set, minus what talks to other parts of ERI that keep
# state or run jobs. `python` makes chart artifacts; `ask_user` leaves a question card the client does not draw
# here; `consult_agent` hands the turn to an agent with tools and notes of its own; `estrai_da_documenti` queues
# a background job (a row, an artifact, a notification) unless it runs under the eval flag; the two status tools
# read the person's jobs, which have nothing to do with this chat.
READ_ONLY = frozenset(eval_policy.READ_ONLY - {
    "consult_agent", "estrai_da_documenti", "research_status", "background_task_status",
}) | {
    # SPEC §713.5: these make artifacts, which live in an in-memory store (`artifacts.store._MemoryStore`) for a temporary chat
    "python", "artifact", "generate_image", "create_office_file", "convert_file",
    # SPEC §713.14: Deep Search runs INSIDE the turn (`tools/web.py::_research_inline`), no background job
    "deep_research",
    # the secure setup card (SPEC §838): its row lives in memory for a temporary chat, and the Settings chat's read of the catalogue
    "request_connector_setup", "setup_status", "setup_discovery", "propose_host_change",
    "setup_finance_status", "setup_finance_guide",          # SPEC §937: read-only ERI Finance checklist and guide
}

DENIED = ("{name}: not executed - this is a TEMPORARY chat: nothing in it is saved and it cannot change anything "
          "(no notes, tasks, memories, messages, files, images or background work). Do not call it again; answer "
          "the user and say plainly that it needs a normal chat if they want it done.")

# In the user message of every ephemeral turn (the system prompt stays constant).
BLOCK = ("[This is a TEMPORARY chat. Nothing of it is saved: not the conversation, not what you answer, not "
         "memories. You have read-only tools and may make charts, pictures and files that disappear with the chat; "
         "a calendar event can be created only after the person's explicit yes to a draft. You cannot create notes, tasks, "
         "reminders, send anything, or remember anything for later. Never promise to remember or to do it later: "
         "if the user asks for something that must be saved or done, say it needs a normal chat.]")

# `toollog` reads this: a log line of an ephemeral turn never carries the arguments of a call (a search query is text)
QUIET: "contextvars.ContextVar[bool]" = contextvars.ContextVar("eri_ephemeral_quiet", default=False)


# SPEC §713.7: writes that have their own two-step confirmation (a draft in the process's memory, executed only when the person's NEXT
# message is an explicit yes). The explicit action towards the outside system (an event in the person's calendar) is the person's own and
# stays; nothing of the chat is saved with it (no approval row: these tools never create one).
CONFIRMED_WRITES = frozenset({"calendar_add", "calendar_move", "paperless_upload", "nextcloud_upload",
                              "nextcloud_mkdir", "nextcloud_write_text", "nextcloud_move", "nextcloud_delete",
                              "mail_save_attachments", "share_create", "share_revoke"})

# SPEC §713.7 (S1b): writes WITHOUT a confirmation of their own. The first call is held as a draft in memory (`tools/ephemeral_confirm.py`),
# and runs only after the person's explicit yes, through `confirm_action`.
DRAFTED = frozenset({"task_add", "task_update", "home_control"})
CONFIRM = "confirm_action"


def ttl_s() -> float:
    """How long an idle ephemeral session may stay in memory if its socket was never closed cleanly (a safety net)."""
    try:
        return max(30.0, float(os.getenv("EPHEMERAL_TTL_S", "300")))
    except ValueError:
        return 300.0


def active(channel: Optional[Dict[str, Any]]) -> bool:
    return bool((channel or {}).get(KEY))


def allowed(name: str, tool: Any = None) -> bool:
    """`name` may run in an ephemeral turn: the list above, or an MCP/OpenAPI tool its server declares read-only."""
    if name in READ_ONLY or name in CONFIRMED_WRITES or name in DRAFTED or name == CONFIRM:
        return True
    return tool is not None and getattr(tool, "read_only", False) is True and "__" in name


def unsupported(what: str) -> ApiError:
    return ApiError(400, "ephemeral.unsupported", f"a temporary chat does not support {what}")


def check_turn(*, mode: Any = None, agent_id: Any = None, agent_draft: Any = None,
               regenerate_of: Any = None, conversation_id: Any = None, ask_answer: Any = None,
               reply_to: Any = None, share: Any = None) -> None:
    # `ask_answer` is accepted (SPEC §713.12): the card and its answer are in the turn's text, nothing is stored
    """The arguments a temporary chat does not take, refused with a plain 400 before anything runs."""
    if mode and mode not in ("image", "deep_research"):
        raise unsupported("this mode")
    for what, v in (("an agent draft", agent_draft),
                    ("regenerating by id", regenerate_of),
                    ("a stored conversation", conversation_id),
                    ("replies to a message", reply_to), ("shares", share)):
        if v:
            raise unsupported(what)


# ── SPEC §713.15: branches, regenerate and edit, as a tree in the session's memory ──────────────────────────────────────
ROOT = "root"


def begin(sess: Any, parent_id: Optional[str]) -> None:
    """Start of a turn: with a `parent_id` the model sees the path root..parent (an edit or a regenerate continues from an
    earlier answer); without one the turn continues the shown branch. An unknown id is a 400, nothing runs."""
    if parent_id and parent_id != sess.leaf:
        if parent_id != ROOT and parent_id not in sess.tree:
            raise ApiError(400, "ephemeral.unknown_parent", "that message is no longer part of this temporary chat")
        sess.history = path(sess, parent_id)
        sess.summary, sess.summary_cid = "", None
        sess.leaf = parent_id
    sess.eph_parent = sess.leaf


def path(sess: Any, node: str) -> list:
    """The messages from the root down to `node` (the turns of its ancestors, in order)."""
    chain, seen = [], set()
    while node != ROOT and node in sess.tree and node not in seen:
        seen.add(node)
        parent, turn = sess.tree[node]
        chain.append(turn)
        node = parent
    return [m for turn in reversed(chain) for m in turn]


def commit(sess: Any, turn_id: str, turn: list) -> str:
    """End of a turn: it becomes a node under the turn's parent. Its id is what the client calls the answer's `message_id`."""
    nid = "e-" + (str(turn_id) or uuid.uuid4().hex[:12])
    sess.tree[nid] = (sess.eph_parent, list(turn))
    sess.leaf = nid
    return nid


# SPEC §713.16: expiry is not only lazy. A light task sweeps expired temporary sessions and drafts every minute, so the text of a
# chat whose socket died at night does not wait in RAM for someone to open another session.
SWEEP_EVERY_S = 60.0
_sweeper: "Optional[asyncio.Task]" = None


def sweep() -> None:
    from .orchestration import state
    from .tools import ephemeral_confirm
    state._purge()
    ephemeral_confirm._purge()


async def _sweep_loop() -> None:
    while True:
        await asyncio.sleep(SWEEP_EVERY_S)
        try:
            sweep()
        except Exception:  # noqa: BLE001 - never let the sweeper die
            logging.getLogger("brain-assist").exception("ephemeral sweep")


def start_sweeper() -> None:
    global _sweeper
    if _sweeper is None or _sweeper.done():
        _sweeper = asyncio.get_running_loop().create_task(_sweep_loop())


async def stop_sweeper() -> None:
    global _sweeper
    t, _sweeper = _sweeper, None
    if t is not None:
        t.cancel()
        try:
            await t
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass
