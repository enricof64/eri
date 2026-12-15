# SPDX-License-Identifier: MPL-2.0
"""Chat board (SPEC §915): a message with several independent questions is split into cards,
the cards run one at a time or in parallel up to N, and the answers are woven into one reply.

It is the chat-side sibling of the long job (`longjob.py`) and reuses its machinery: the plan is
queued as a background task (`bgtasks`, origin `chat_board`, the whole board in its `meta`), the
worker runs `run()`, «Ferma» and `POST /v1/app/tasks-bg/{id}/cancel` stop it, a restart resumes it
from the cards that were not finished. What differs:

- a card is a CLEAN sub-turn (a fresh session that sees only its own prompt, the person's original
  message and the results of its dependencies), not a turn of the conversation: so cards can run
  side by side and add nothing to the history. A card with `agent` is a consult sub-turn of that
  specialist (`agents.consult._sub_turn`), same resolution, allowlist and approvals as `consult_agent`;
- every running card holds ONE place of the process-wide LLM gate shared with the consults
  (`consult.global_place`), capped by `CHAT_BOARD_PARALLEL` for the board and by `LLM_MAX_PARALLEL`
  for the backend; the others wait, never refused;
- the cards' state lives in the task's `meta` and is announced to the clients on every change
  (`conversation_updated`, reason `board_update`, with a compact snapshot); the conversation holds one
  entry of kind `board` that points at the task;
- when the cards end, ONE synthesis turn (no tools) answers the person's whole message; a failed card
  does not stop the others and the synthesis says what is missing.

Everything is behind the master flag `CHAT_BOARD_ENABLED` (off by default) AND the person's own
switch (`chat_prefs` `board`, off by default). This module only imports the standard library and
`errors`/`server_texts`/`user_texts` at the top; everything else is imported when used, so it stays a
leaf of the import graph.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import time
import uuid
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from .errors import ApiError
from .user_texts import t as ut

log = logging.getLogger("brain-assist.chatboard")

TOOL = "board_plan"
ORIGIN = "chat_board"
NOTE_KIND = "board"
ANSWER_KIND = "board_answer"
REPORT_KIND = "board_report"
MIN_CARDS = 2
HARD_MAX_CARDS = 10
TITLE_CHARS = 120
PROMPT_CHARS = 2048
SHORT_CHARS = 200
ERROR_CHARS = 300
DEP_CHARS = 600
MESSAGE_CHARS = 4000
SYNTH_RESERVE_S = 240.0
CONFIRM_WAIT_S = 900.0           # `CHAT_BOARD_CONFIRM=always`: how long the plan waits for «Start now»
BEAT_S = 30.0
POLL_S = 0.5
# clients that have a chat to show the board in; the tool needs a stored conversation anyway
CLOSED_CHANNELS = ("voice", "whatsapp", "api", "telegram", "matrix", "mail")

ASKED = re.compile(r"^\s*/schede\b[:\s]*", re.IGNORECASE)

STATES = ("todo", "doing", "done", "blocked")
ERROR_CODES = ("failed", "timeout", "cancelled", "refused", "budget", "dependency")
MARKS = {"todo": "⬜", "doing": "▶️", "done": "✅", "blocked": "⚠️"}

_CANCELLED: set = set()
_STARTED: set = set()                # boards the person told to start now
_CARD_STOP: Dict[str, set] = {}      # board id -> card ids to stop
_RUNNING: Dict[str, Dict[str, "asyncio.Task[Any]"]] = {}   # board id -> card id -> its task


# ── settings ────────────────────────────────────────────────────────────────

def _env_num(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, "") or default)
    except ValueError:
        return float(default)


def _flag(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name, "").strip().lower()
    if not raw:
        return default
    return raw not in ("0", "false", "off", "no")


def enabled() -> bool:
    """The operator's master switch (`CHAT_BOARD_ENABLED`, off by default) and a parallelism above 0."""
    return _flag("CHAT_BOARD_ENABLED", False) and limits()["parallel"] > 0


def limits() -> Dict[str, Any]:
    """The board's limits. `parallel` is clamped under the backend's capacity (`LLM_MAX_PARALLEL`)."""
    from . import llm
    confirm = os.environ.get("CHAT_BOARD_CONFIRM", "countdown").strip().lower()
    return {"max_cards": int(max(MIN_CARDS, min(HARD_MAX_CARDS, _env_num("CHAT_BOARD_MAX_CARDS", 6)))),
            "parallel": int(max(0, min(_env_num("CHAT_BOARD_PARALLEL", 3), llm.max_parallel()))),
            "card_timeout": max(30.0, _env_num("CHAT_BOARD_CARD_TIMEOUT_S", 600)),
            "budget": max(120.0, _env_num("CHAT_BOARD_BUDGET_S", 1800)),
            "result_chars": int(max(200, _env_num("CHAT_BOARD_RESULT_CHARS", 1500))),
            "confirm": confirm if confirm in ("never", "countdown", "always") else "countdown",
            "countdown_s": max(0.0, _env_num("CHAT_BOARD_COUNTDOWN_S", 5)),
            "steps": int(max(2, _env_num("CHAT_BOARD_CARD_STEPS", 12)))}


def person_enabled(p: Any) -> bool:
    """The person's own switch (`chat_prefs` `board`, off by default)."""
    try:
        from . import chat_prefs
        return bool(chat_prefs.get(p.user_id).get("board"))
    except Exception:  # noqa: BLE001 - an unreadable preference is «off»
        return False


def offered_to(p: Any) -> bool:
    return enabled() and getattr(p, "space", None) is None and person_enabled(p)


def offer(names: List[str], p: Any, where: str, agent: Any = None,
          channel: Optional[Dict[str, Any]] = None) -> List[str]:
    """The tool list with `board_plan` LAST when it may be offered: master flag and the person's switch,
    a plain ERI turn of an open profile (never an agent's, never inside a card), a chat client."""
    names = [n for n in names if n != TOOL]
    if (agent is None and not (channel or {}).get("board_card") and where not in CLOSED_CHANNELS
            and offered_to(p)):
        names.append(TOOL)
    return names


def asked_by_person(text: str) -> Tuple[str, bool]:
    """``/schede domanda uno, domanda due`` -> (``domanda uno, domanda due``, True): the person asked for the
    board, so it starts at once (no countdown). The prefix is not stripped from the chat, only here."""
    m = ASKED.match(text or "")
    if not m:
        return (text or "").strip(), False
    return (text[m.end():].strip() or text.strip()), True


# ── the plan ────────────────────────────────────────────────────────────────

def _clip(s: Any, n: int) -> str:
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[:n - 1] + "…"


def clean_plan(raw: Any, max_n: int, resolve: Optional[Callable[[str], Optional[Dict[str, Any]]]] = None
               ) -> List[Dict[str, Any]]:
    """The model's cards, validated: 2..`max_n`, each with a prompt, `depends_on` as 1-based numbers of EARLIER
    cards, `agent` resolved by `resolve` (name or id). ValueError, in words, for the model."""
    cards: List[Dict[str, Any]] = []
    items = raw if isinstance(raw, list) else []
    for i, it in enumerate(items):
        if isinstance(it, str):
            it = {"title": it}
        if not isinstance(it, dict):
            continue
        title = _clip(it.get("title"), TITLE_CHARS)
        prompt = " ".join(str(it.get("prompt") or "").split())[:PROMPT_CHARS] or title
        if not title:
            title = _clip(prompt, TITLE_CHARS)
        if not title:
            continue
        deps: List[int] = []
        for d in it.get("depends_on") or []:
            try:
                n = int(d)
            except (TypeError, ValueError):
                raise ValueError(f"card {len(cards) + 1}: depends_on must hold card numbers")
            if not 1 <= n <= len(cards):
                raise ValueError(f"card {len(cards) + 1}: depends_on may only name EARLIER cards (1..{len(cards)})")
            if n not in deps:
                deps.append(n)
        agent = str(it.get("agent") or "").strip()
        executor: Dict[str, Any] = {"kind": "model"}
        if agent:
            row = resolve(agent) if resolve is not None else None
            if row is None:
                raise ValueError(f"card {len(cards) + 1}: the agent «{_clip(agent, 60)}» is not one you may consult "
                                 "(use a name from the consult roster, or leave agent empty)")
            executor = {"kind": "agent", "agent": str(row.get("id") or ""), "name": _clip(row.get("name"), 60)}
        par = it.get("parallel_ok")
        cards.append({"title": title, "prompt": prompt, "deps": deps, "executor": executor,
                      "parallel_ok": (not deps) if par is None else bool(par) and not deps})
    if len(cards) < MIN_CARDS:
        raise ValueError(f"a board needs at least {MIN_CARDS} cards (for one question just answer it)")
    if len(cards) > max_n:
        raise ValueError(f"at most {max_n} cards: merge related questions and call board_plan again")
    return cards


def new_board(tid: str, cards: List[Dict[str, Any]], message: str, source: str, lim: Dict[str, Any]) -> Dict[str, Any]:
    """The board stored in the task's `meta`. Card numbers become ids (`k_<hex>`), `deps` hold ids."""
    ids = ["k_" + uuid.uuid4().hex[:8] for _ in cards]
    out = []
    for i, c in enumerate(cards):
        out.append({"id": ids[i], "n": i + 1, "title": c["title"], "prompt": c["prompt"], "state": "todo",
                    "result": "", "result_short": "", "sources": [], "deps": [ids[d - 1] for d in c["deps"]],
                    "executor": c["executor"], "context": "clean", "parallel_ok": bool(c["parallel_ok"]),
                    "waiting": False, "error": None, "attempts": 0, "started_at": None, "elapsed_s": 0.0})
    model_source = source == "model"
    mode = lim["confirm"] if model_source else "never"
    return {"id": tid, "rev": 1, "state": "planning", "source": source, "cards": out,
            "message": _clip(message, MESSAGE_CHARS), "created": time.time(),
            "confirm": mode, "countdown_s": lim["countdown_s"] if mode == "countdown" else 0,
            "limits": {"cards": lim["max_cards"], "parallel": lim["parallel"]}}


def checklist(board: Dict[str, Any]) -> str:
    return "\n".join(f"{MARKS.get(c['state'], '⬜')} {c['n']}. {c['title']}" for c in board.get("cards") or [])


def _elapsed(c: Dict[str, Any]) -> float:
    """Seconds the card has worked, up to now while it runs (so a client ticks from the moment it got the snapshot,
    with no clock of the server's to compare against)."""
    base = float(c.get("elapsed_s") or 0)
    if c.get("state") == "doing" and not c.get("waiting") and c.get("started_at"):
        base += max(0.0, time.time() - float(c["started_at"]))
    return round(base, 1)


def public_board(meta: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The board as the clients see it (`GET /v1/app/tasks-bg/{id}` and the `board` event): no prompts."""
    b = (meta or {}).get("board")
    if not isinstance(b, dict):
        return None
    cards = []
    for c in b.get("cards") or []:
        e = c.get("executor") or {}
        cards.append({"id": c["id"], "n": c["n"], "title": c["title"], "state": c["state"],
                      "waiting": bool(c.get("waiting")), "deps": list(c.get("deps") or []),
                      "executor": {"kind": e.get("kind", "model"), **({"agent": e.get("name")} if e.get("name") else {})},
                      "result_short": c.get("result_short") or "", "sources": list(c.get("sources") or []),
                      "error": c.get("error"), "elapsed_s": _elapsed(c),
                      "approvals": list(c.get("approvals") or []),
                      "attempts": int(c.get("attempts") or 0)})
    lim = b.get("limits") or {}
    return {"id": b.get("id"), "rev": int(b.get("rev") or 0), "state": b.get("state"), "source": b.get("source"),
            "cards": cards, "limits": lim, "confirm": b.get("confirm"),
            "starts_at": b.get("starts_at"), "done": sum(1 for c in cards if c["state"] == "done"),
            "total": len(cards)}


# ── prompts ─────────────────────────────────────────────────────────────────

def card_prompt(board: Dict[str, Any], card: Dict[str, Any]) -> str:
    """What a clean card reads: its own prompt, the person's original message and the results of its dependencies."""
    by_id = {c["id"]: c for c in board["cards"]}
    parts = ["[Board card %d of %d. Answer ONLY this card; the other cards are handled separately, do not "
             "answer them and do not call board_plan.]" % (card["n"], len(board["cards"])),
             "The person's whole message, for context only (do not answer parts that are not yours):",
             board.get("message") or "", "", "YOUR CARD: " + card["title"], card["prompt"]]
    deps = [by_id[d] for d in card.get("deps") or [] if d in by_id]
    if deps:
        parts.append("Results of the cards you depend on:")
        for d in deps:
            parts.append(f"- {d['title']}: {_clip(d.get('result'), DEP_CHARS) or 'no result'}")
    parts.append("Write the answer to your card complete but concise, in the person's language. If you cite "
                 "sources keep their [n] marks.")
    return "\n".join(parts)


def renumber(board: Dict[str, Any]) -> Tuple[Dict[str, str], List[Dict[str, Any]]]:
    """Each done card's result with its `[n]` renumbered into ONE list (dedup by url, else title)."""
    merged: List[Dict[str, Any]] = []
    index: Dict[str, int] = {}
    texts: Dict[str, str] = {}
    for c in board["cards"]:
        if c["state"] != "done":
            continue
        remap: Dict[int, int] = {}
        for s in c.get("sources") or []:
            try:
                n = int(s.get("n"))
            except (TypeError, ValueError):
                continue
            key = str(s.get("url") or s.get("title") or f"{c['id']}:{n}")
            if key not in index:
                merged.append({"n": len(merged) + 1, "title": _clip(s.get("title"), 120),
                               **({"url": s["url"]} if s.get("url") else {})})
                index[key] = len(merged)
            remap[n] = index[key]
        texts[c["id"]] = re.sub(r"\[(\d{1,3})\]",
                                lambda m: f"[{remap[int(m.group(1))]}]" if int(m.group(1)) in remap else "",
                                c.get("result") or "")
    return texts, merged


def synthesis_prompt(board: Dict[str, Any]) -> str:
    texts, merged = renumber(board)
    rows = []
    for c in board["cards"]:
        who = ""
        if (c.get("executor") or {}).get("name"):
            who = f" (answered by the agent «{c['executor']['name']}»)"
        if c["state"] == "done":
            rows.append(f"## {c['title']}{who}\n{texts.get(c['id']) or ''}")
        else:
            why = (c.get("error") or {}).get("code") or c["state"]
            rows.append(f"## {c['title']}{who}\nNOT ANSWERED ({why}): {(c.get('error') or {}).get('text') or ''}")
    out = ["[Chat board synthesis]",
           "The person's message:", board.get("message") or "", "",
           "The cards were answered separately; here are their results:", "\n\n".join(rows), ""]
    if merged:
        out.append("Sources (cite them with these [n]):")
        out += [f"[{s['n']}] {s['title']}" + (f" — {s['url']}" if s.get("url") else "") for s in merged]
        out.append("")
    out.append(
        "Now write ONE answer to the person's WHOLE message, in the person's language, in the order of their "
        "own questions. It is not a list of cards: never write «card 3». A short answer per question is fine "
        "when it reads better. If two results disagree, say so, name both sources and say which fits the "
        "person's case better and why; never invent a reconciliation. If a card is NOT ANSWERED, say plainly "
        "what is missing and why, and offer to retry it. Keep figures, quotes and [n] marks exactly. Do not "
        "call any tool.")
    return "\n".join(out)


# ── events and persistence ──────────────────────────────────────────────────

def _bump(board: Dict[str, Any]) -> None:
    board["rev"] = int(board.get("rev") or 0) + 1


def announce(p: Any, cid: str, board: Dict[str, Any]) -> None:
    """Tell the clients showing the conversation that the board changed. The event carries the compact
    snapshot (`public_board`), so a client redraws without a request; a reload rebuilds it from the task."""
    try:
        from . import turns
        snap = public_board({"board": board})
        for who in {p.user_id}:
            turns.announce(who, cid, "board_update", board_id=board["id"], rev=board["rev"], board=snap)
    except Exception:  # noqa: BLE001 - a notice never fails the board
        log.exception("board %s: announce failed", board.get("id"))


def start_now(tid: str) -> bool:
    _STARTED.add(tid)
    return True


def cancel(tid: str) -> bool:
    """Stop the board: the running cards and the rest. No synthesis, only a short report."""
    _CANCELLED.add(tid)
    for task in list((_RUNNING.get(tid) or {}).values()):
        task.cancel()
    log.info("board %s cancelled", tid)
    return True


def cancelled(tid: str) -> bool:
    return tid in _CANCELLED


def stop_card(tid: str, card_id: str) -> bool:
    """Stop one card: the others go on, the synthesis says it was stopped."""
    _CARD_STOP.setdefault(tid, set()).add(card_id)
    task = (_RUNNING.get(tid) or {}).get(card_id)
    if task is not None:
        task.cancel()
    return True


def cancel_from(conn: Any, turn_id: str) -> bool:  # noqa: ARG001 - the same hook shape as longjob's
    """Boards run no chat turn, so «Ferma» in the chat does not name one: stop through the task route."""
    return False


def reset() -> None:
    _CANCELLED.clear()
    _STARTED.clear()
    _CARD_STOP.clear()
    _RUNNING.clear()


# ── running one card ────────────────────────────────────────────────────────

async def _exec_card(tid: str, p: Any, cid: str, board: Dict[str, Any], card: Dict[str, Any],
                     lim: Dict[str, Any]) -> Tuple[str, List[Dict[str, Any]]]:
    """The card's answer and its sources. A clean sub-turn: a fresh session, nothing recorded in the chat."""
    from . import orchestrator
    from .agents import consult
    text = card_prompt(board, card)
    main = orchestrator.Session(id=f"board-{tid}-{card['id']}", user_id=p.user_id,
                                token_name=getattr(p, "token_name", "") or "")
    main.client = "chat"
    main.conversation_id = cid
    channel = {"conversation_id": cid, "board_card": tid, "max_steps": lim["steps"],
               "idem_scope": f"board:{tid}:{card['id']}"}
    turn_id = f"board-{tid}-{card['n']}"
    ex = card.get("executor") or {}
    if ex.get("kind") == "agent":
        a = consult.may_consult(str(ex.get("agent") or ""), p) or consult.resolve(p, str(ex.get("name") or ""))
        if a is None:
            raise ApiError(403, "board.agent_refused", "the agent is no longer available")
        res = await consult._sub_turn(p, a, text, main=main, channel=channel, turn_id=turn_id,
                                      max_steps=consult.cfg()["max_steps"], timeout=lim["card_timeout"])
    else:
        sess = consult.new_sub(p, main)
        sess.client = "chat"
        sess.conversation_id = cid       # an approval card goes to the person's chat (as `_sub_turn` does for an agent card)
        res = await asyncio.wait_for(orchestrator.start_turn(
            p, sess, text, turn_id=turn_id, t0=time.perf_counter(), channel=channel, client="chat"),
            timeout=lim["card_timeout"])
    return (res.text or "").strip(), list(getattr(res, "sources", None) or [])


def _card_approvals(p: Any, session_id: str) -> List[str]:
    """Ids of the approvals this card's turn asked (they show in the person's chat as Approve/Deny cards). The
    card itself is `done`: its turn ends as soon as the card is shown, so nothing waits and no timeout runs;
    the clients tell pending from settled by the approval cards they already hold."""
    try:
        from . import approvals
        if not approvals.available():
            return []
        rows = approvals._rows("SELECT id FROM approvals WHERE owner=? AND session_id=? ORDER BY created LIMIT 5",
                               (p.user_id, session_id))
        return [str(r["id"]) for r in rows]
    except Exception:  # noqa: BLE001 - a hint for the card, never an error
        return []


def _fail(card: Dict[str, Any], code: str, text: str = "") -> None:
    card["state"] = "blocked"
    card["error"] = {"code": code, "text": _clip(text or ut(f"board_err_{code}"), ERROR_CHARS)}


async def _run_card(tid: str, p: Any, cid: str, board: Dict[str, Any], card: Dict[str, Any], lim: Dict[str, Any],
                    sem: asyncio.Semaphore, save: Callable[[], None]) -> None:
    from .agents import consult
    card["state"], card["waiting"], card["error"] = "doing", True, None
    card["attempts"] = int(card.get("attempts") or 0) + 1
    _bump(board)
    save()
    announce(p, cid, board)
    started: Optional[float] = None
    try:
        async with sem:
            async with consult.global_place():
                started = time.monotonic()
                card["started_at"], card["waiting"] = time.time(), False
                _bump(board)
                announce(p, cid, board)
                token = consult.PLACE_HELD.set(True)     # a consult inside the card rides on this place
                try:
                    text, sources = await _exec_card(tid, p, cid, board, card, lim)
                finally:
                    consult.PLACE_HELD.reset(token)
        if not text:
            _fail(card, "failed", ut("board_err_empty"))
        else:
            card["state"], card["error"] = "done", None
            card["approvals"] = _card_approvals(p, f"board-{tid}-{card['id']}")
            card["result"] = text[:lim["result_chars"]]
            card["result_short"] = _clip(text, SHORT_CHARS)
            card["sources"] = [{k: s.get(k) for k in ("n", "title", "url") if s.get(k) is not None}
                               for s in sources[:12]]
    except asyncio.CancelledError:
        if card["id"] in _CARD_STOP.get(tid, ()) or cancelled(tid):
            _fail(card, "cancelled")
        elif asyncio.current_task() is not None and asyncio.current_task().cancelling() > 1:
            raise
        else:
            _fail(card, "cancelled")
    except asyncio.TimeoutError:
        _fail(card, "timeout")
    except ApiError as e:
        _fail(card, "refused" if e.status_code in (401, 403) else "failed")
        log.warning("board %s card %s: %s", tid, card["n"], e.code)
    except Exception as e:  # noqa: BLE001 - one card never kills the board
        log.exception("board %s card %s failed", tid, card["n"])
        _fail(card, "failed", ut("board_err_failed") + f" ({type(e).__name__})")
    finally:
        card["waiting"] = False
        if started is not None:
            card["elapsed_s"] = float(card.get("elapsed_s") or 0) + (time.monotonic() - started)
        _RUNNING.get(tid, {}).pop(card["id"], None)
        _bump(board)
        save()
        announce(p, cid, board)


# ── the board ───────────────────────────────────────────────────────────────

def _ready(board: Dict[str, Any]) -> List[Dict[str, Any]]:
    by_id = {c["id"]: c for c in board["cards"]}
    out = []
    for c in board["cards"]:
        if c["state"] != "todo":
            continue
        deps = [by_id[d] for d in c.get("deps") or [] if d in by_id]
        if all(d["state"] == "done" for d in deps):
            out.append(c)
    return out


def _block_dependents(board: Dict[str, Any]) -> bool:
    by_id = {c["id"]: c for c in board["cards"]}
    changed = False
    for c in board["cards"]:
        if c["state"] == "todo" and any((by_id.get(d) or {}).get("state") == "blocked" for d in c.get("deps") or []):
            _fail(c, "dependency")
            changed = True
    return changed


async def _gate_start(tid: str, board: Dict[str, Any], deadline: float) -> None:
    """A model-written plan waits a visible countdown (or the person's «Start now») before anything runs."""
    from . import workers
    mode = board.get("confirm") or "never"
    if mode == "never" or board.get("state") != "planning":
        return
    wait = float(board.get("countdown_s") or 0) if mode == "countdown" else min(CONFIRM_WAIT_S, deadline - time.time())
    end = time.monotonic() + max(0.0, wait)
    last = 0.0
    while time.monotonic() < end and tid not in _STARTED and not cancelled(tid):
        if time.monotonic() - last > BEAT_S:
            workers.beat("bgtasks")
            last = time.monotonic()
        await asyncio.sleep(POLL_S)
    if mode == "always" and tid not in _STARTED and not cancelled(tid):
        cancel(tid)                         # nobody confirmed: nothing runs


async def run(tid: str, row: Dict[str, Any], p: Any,
              save: Callable[[Dict[str, Any], int], None]) -> Tuple[str, int]:
    """Run (or resume) the board `tid`; returns (the final text, cards done)."""
    from . import bgtasks, workers
    from .history import service as history
    lim = limits()
    meta = bgtasks._meta(row)
    board = meta.get("board")
    cid = row.get("conversation_id") or ""
    host = p.user_id
    if not isinstance(board, dict) or not board.get("cards") or not history.can_note(cid, host):
        raise ApiError(409, "board.no_chat", "a board needs its plan and its chat")
    meta.setdefault("t0", time.time())
    board["id"] = tid
    deadline = float(meta["t0"]) + lim["budget"]
    n = len(board["cards"])

    def done_count() -> int:
        return sum(1 for c in board["cards"] if c["state"] == "done")

    def persist() -> None:
        save(meta, done_count())

    if not meta.get("entry"):
        meta["entry"] = history.append_note(cid, host, ut("board_entry", n=n) + "\n" + checklist(board), NOTE_KIND,
                                            {"event": {"type": "board", "board_id": tid, "rev": board["rev"]}})
        persist()
    for c in board["cards"]:                    # a restart left cards `doing`: they start again
        if c["state"] == "doing":
            c["state"], c["waiting"] = "todo", False
    await _gate_start(tid, board, deadline)
    board["state"] = "running"
    _bump(board)
    persist()
    announce(p, cid, board)

    sem = asyncio.Semaphore(max(1, lim["parallel"]))
    tasks: Dict[str, "asyncio.Task[Any]"] = {}
    _RUNNING[tid] = tasks
    try:
        while not cancelled(tid):
            if time.time() > deadline - SYNTH_RESERVE_S:
                for c in board["cards"]:
                    if c["state"] == "todo":
                        _fail(c, "budget")
                _bump(board)
                persist()
            if _block_dependents(board):
                _bump(board)
                persist()
            for c in board["cards"]:
                if c["state"] == "todo" and c["id"] in (_CARD_STOP.get(tid) or ()):
                    _fail(c, "cancelled")
            running = [c for c in board["cards"] if c["id"] in tasks and not tasks[c["id"]].done()]
            alone = any(not c["parallel_ok"] for c in running)
            for c in _ready(board):
                if c["id"] in tasks and not tasks[c["id"]].done():
                    continue
                if alone or len(running) >= max(1, lim["parallel"]):
                    break
                if not c["parallel_ok"] and running:
                    break                        # «run alone»: wait for the others, keep the order
                t = asyncio.create_task(_run_card(tid, p, cid, board, c, lim, sem, persist))
                tasks[c["id"]] = t
                running.append(c)
                if not c["parallel_ok"]:
                    break
            live = [t for t in tasks.values() if not t.done()]
            if not live and not _ready(board):
                break
            if live:
                await asyncio.wait(live, timeout=POLL_S, return_when=asyncio.FIRST_COMPLETED)
            else:
                await asyncio.sleep(0)
            workers.beat("bgtasks")
    except asyncio.CancelledError:
        for t in tasks.values():
            t.cancel()
        raise
    finally:
        for t in tasks.values():
            if not t.done():
                t.cancel()
        if tasks:
            await asyncio.wait(list(tasks.values()), timeout=5)
        _RUNNING.pop(tid, None)

    done = done_count()
    if cancelled(tid):
        for c in board["cards"]:
            if c["state"] in ("todo", "doing"):
                _fail(c, "cancelled")
        board["state"] = "stopped"
        _bump(board)
        persist()
        announce(p, cid, board)
        text = ut("board_stopped", done=done, n=n) + "\n\n" + checklist(board)
        history.append_note(cid, host, text, REPORT_KIND, {"task_id": tid, "status": "cancelled"})
        return text, done
    if done == 0:
        board["state"] = "done"
        _bump(board)
        persist()
        announce(p, cid, board)
        text = ut("board_all_failed", n=n) + "\n\n" + _failures(board)
        history.append_note(cid, host, text, REPORT_KIND, {"task_id": tid, "status": "failed"})
        return text, 0

    board["state"] = "synthesizing"
    _bump(board)
    persist()
    announce(p, cid, board)
    text = ""
    try:
        text = await _synthesize(tid, p, cid, board, max(60.0, min(SYNTH_RESERVE_S, deadline - time.time() + SYNTH_RESERVE_S)))
    except asyncio.CancelledError:
        if not cancelled(tid):
            raise
    except Exception:  # noqa: BLE001 - the cards' results are still reported
        log.exception("board %s: synthesis failed", tid)
    _texts, merged = renumber(board)
    if text:
        extra: Dict[str, Any] = {"task_id": tid, "status": "done"}
        if merged:
            extra["sources"] = merged
        history.append_note(cid, host, text, ANSWER_KIND, extra)
    else:
        # no synthesis: the cards' results, so nothing computed is lost
        text = ut("board_synth_failed") + "\n\n" + _report(board)
        history.append_note(cid, host, text, REPORT_KIND, {"task_id": tid, "status": "partial"})
    meta["synthesis"] = bool(text)
    board["state"] = "done"
    _bump(board)
    persist()
    announce(p, cid, board)
    return text, done


def _failures(board: Dict[str, Any]) -> str:
    return "\n".join(f"{c['n']}. {c['title']}: {(c.get('error') or {}).get('text') or c['state']}"
                     for c in board["cards"] if c["state"] != "done")


def _report(board: Dict[str, Any]) -> str:
    rows = []
    for c in board["cards"]:
        body = c.get("result") if c["state"] == "done" else (c.get("error") or {}).get("text") or c["state"]
        rows.append(f"{MARKS.get(c['state'], '⬜')} {c['n']}. {c['title']}\n{body}")
    return "\n\n".join(rows)


async def _synthesize(tid: str, p: Any, cid: str, board: Dict[str, Any], timeout: float) -> str:
    """ONE tool-less sub-turn that writes the final answer (a fresh session: it reads only the board)."""
    from . import orchestrator
    from .agents import consult
    main = orchestrator.Session(id=f"board-{tid}-synth", user_id=p.user_id,
                                token_name=getattr(p, "token_name", "") or "")
    main.client = "chat"
    main.conversation_id = cid
    sess = consult.new_sub(p, main)
    sess.client = "chat"
    channel = {"conversation_id": cid, "board_card": tid, "max_steps": 2, "idem_scope": f"board:{tid}:synth"}
    async with consult.global_place():
        res = await asyncio.wait_for(orchestrator.start_turn(
            p, sess, synthesis_prompt(board), turn_id=f"board-{tid}-synth", t0=time.perf_counter(),
            channel=channel, client="chat", allowed_tools=[]), timeout=timeout)
    return (res.text or "").strip()


def active_for(p: Any) -> List[Dict[str, Any]]:
    """The person's boards queued or running (one board per person at a time)."""
    from . import bgtasks
    w, a = bgtasks._mine_sql(p)
    return bgtasks._exec(f"SELECT id FROM bg_tasks WHERE {w} AND origin=? AND status IN ('queued','running')",
                         (*a, ORIGIN))
