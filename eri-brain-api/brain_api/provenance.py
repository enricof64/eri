# SPDX-License-Identifier: MPL-2.0
"""Where a memory comes from, and how much to trust it (SPEC §166).

A memory is a sentence; on its own it does not say whether the person said it,
a document holds it, or the assistant wrote it in an answer and the
end-of-conversation extraction kept it. That difference matters: on
2026-11-05 three wrong figures distilled from a chat where the assistant was
wrong were injected into later turns and trusted over the contract they came
from. So every memory read through this API carries a `provenance` object.

Two sources, in this order:

1. `metadata.provenance`, written by clients that know (brain-assist's
   `remember` and end-of-conversation memory, the app, the review actions);
2. otherwise INFERRED from what older writers left: `distilled` +
   `source_doc_id` (a document), the `fine-conversazione` tag (a chat),
   `l2-scenario`/`l3-persona` (a synthesis), `source_ui`. Nothing is invented:
   what cannot be told is `unknown`, and `inferred: true` says the object was
   rebuilt, not recorded.

Review state lives next to it in the payload: `confirmed_at` /
`confirmations` (the person said «right»), `conflicts` (numbers that disagree
with a document, see conflicts.py) and `conflicts_dismissed` (documents the
person already ruled on).
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

KINDS = ("stated", "document", "conversation", "imported", "derived", "scenario", "unknown")

# source_ui values of clients through which the PERSON types the fact
_STATED_UI = {"app", "dashboard", "manual", "android", "web"}
# AI clients writing on their own during a conversation (MCP, Hermes)
_CHAT_UI = {"hermes", "claude-code", "claude-code-remote", "claude", "codex", "pi", "mcp"}
_CHAT_TAGS = {"fine-conversazione", "assist-chat", "hermes-chat"}
_SCENARIO_TAGS = {"l2-scenario", "l3-persona"}
_DERIVED_UI = {"consolidation", "health-insights", "hierarchy-cron", "insights"}


# Review state and the recorded provenance object: written by first-party code (brain-assist, the dashboard acting for a
# signed-in person, the review routes), never by a client that merely holds a token.
RESERVED_META = ("provenance", "confirmed_at", "confirmations", "conflicts", "conflicts_dismissed")
# source_ui prefixes the SERVER writes for clients it could not vouch for (`mcp:<token name>`, `api:<token name>`)
UNTRUSTED_UI_PREFIXES = ("mcp:", "api:")


def client_label(prefix: str, name: str) -> str:
    """`mcp:<name>` / `api:<name>`: a bounded, plain label for the token that wrote."""
    clean = re.sub(r"[^a-z0-9._-]+", "-", (name or "").strip().lower()).strip("-")[:40]
    return f"{prefix}:{clean or 'unknown'}"


def strip_reserved(meta: Dict[str, Any], token_name: str = "") -> Dict[str, Any]:
    """Metadata of a write made by a client that is NOT first-party: the labels that make a memory read as «the person
    said / confirmed this» are removed, and `source_ui` is replaced by the token's own name. A client cannot choose how
    much it is believed; it is recorded as what it is, a client of that token."""
    out = dict(meta or {})
    for k in RESERVED_META:
        out.pop(k, None)
    if str(out.get("source") or "").strip().lower() == "manual":
        out.pop("source")
    if isinstance(out.get("tags"), list):
        out["tags"] = [t for t in out["tags"] if str(t).strip().lower() != "brain-assist"]
    out["source_ui"] = client_label("api", token_name)
    return out


def _int(v: Any) -> Optional[int]:
    return v if isinstance(v, int) and not isinstance(v, bool) and v > 0 else None


def infer(meta: Dict[str, Any]) -> Dict[str, Any]:
    """The provenance an older memory's metadata supports (no review state)."""
    meta = meta if isinstance(meta, dict) else {}
    tags = {str(t).lower() for t in (meta.get("tags") or []) if isinstance(t, str)}
    ui = str(meta.get("source_ui") or "").strip().lower()
    src = str(meta.get("source") or "").strip().lower()
    ref = meta.get("source_ref") if isinstance(meta.get("source_ref"), dict) else {}
    if tags & _SCENARIO_TAGS:
        return {"kind": "scenario"}
    doc_id = meta.get("source_doc_id") or meta.get("doc_id")
    if (doc_id and (meta.get("distilled") or src)) or (meta.get("distilled") and meta.get("title")):
        # an early distillation pass kept the title and not the id: the
        # document is known by name, it just cannot be opened from here
        out = {"kind": "document", "doc_id": str(doc_id) if doc_id else None, "source": src or None,
               "title": meta.get("title") or None}
        page = _int(meta.get("page")) or _int(meta.get("page_start"))
        if page:
            out["page"] = page
        if meta.get("evidence"):
            out["quote"] = str(meta["evidence"])[:300]
        return out
    if ui.startswith("mcp:"):
        return {"kind": "conversation", "channel": ui, "said_by": None}
    if tags & _CHAT_TAGS or ui in _CHAT_UI:
        return {"kind": "conversation", "channel": ui or None, "said_by": None}
    if ui == "hermes-sync" or ref.get("type") == "hermes-file" or "hermes-native" in tags:
        return {"kind": "imported", "channel": "hermes", "file": ref.get("file")}
    if ui in _DERIVED_UI or ref.get("type") == "consolidation" or "health-insight" in tags:
        return {"kind": "derived", "channel": ui or None}
    if ui in _STATED_UI or src == "manual":
        return {"kind": "stated", "channel": ui or src}
    if "brain-assist" in tags and not tags & _CHAT_TAGS:
        # the `remember` tool: written while the person asked to save it
        return {"kind": "stated", "channel": "brain-assist"}
    return {"kind": "unknown"}


def _conflicts(meta: Dict[str, Any], text: str) -> List[Dict[str, Any]]:
    """Open conflicts: not dismissed, and the memory still holds its value
    (an edit that changed the number settles it)."""
    dismissed = {str(x) for x in (meta.get("conflicts_dismissed") or [])}
    return [c for c in (meta.get("conflicts") or [])
            if isinstance(c, dict) and str(c.get("doc_id") or "") not in dismissed
            and (not text or not c.get("memory_raw") or str(c["memory_raw"]) in text)]


def of(mem: Dict[str, Any]) -> Dict[str, Any]:
    """`provenance` of a memory as mem0 returns it ({memory, metadata, created_at…})."""
    meta = mem.get("metadata") if isinstance(mem.get("metadata"), dict) else {}
    rec = meta.get("provenance")
    # a memory the server recorded as written by a client token carries no self-declared label, unless the person has
    # since confirmed or corrected it (confirmed_at is written by the review routes, and stripped from client writes)
    if str(meta.get("source_ui") or "").strip().lower().startswith(UNTRUSTED_UI_PREFIXES) and not meta.get("confirmed_at"):
        rec = None
    if isinstance(rec, dict) and rec.get("kind") in KINDS:
        p = {k: v for k, v in rec.items() if v not in (None, "", [])}
        p["inferred"] = False
    else:
        p = {k: v for k, v in infer(meta).items() if v not in (None, "", [])}
        p["inferred"] = True
    p["created_at"] = mem.get("created_at") or meta.get("created_at")
    p["updated_at"] = mem.get("updated_at") or meta.get("updated_at")
    if meta.get("confidence") is not None:
        try:
            p["confidence"] = round(float(meta["confidence"]), 2)
        except (TypeError, ValueError):
            pass
    p["confirmations"] = _int(meta.get("confirmations")) or 0
    if meta.get("confirmed_at"):
        p["confirmed_at"] = meta["confirmed_at"]
    p["conflicts"] = _conflicts(meta, str(mem.get("memory") or mem.get("text") or ""))
    if meta.get("conflicts_dismissed"):
        p["conflicts_dismissed"] = [str(x) for x in meta["conflicts_dismissed"]]
    p["status"] = ("conflict" if p["conflicts"] else
                   "confirmed" if p.get("confirmed_at") else "unconfirmed")
    p["needs_review"] = needs_review(p)
    p["label"] = label(p)
    return p


def needs_review(p: Dict[str, Any]) -> bool:
    """Into «Da rivedere»: a conflict with a document, or a fact the assistant
    (or an unknown speaker in a chat) produced that nobody confirmed."""
    if p.get("conflicts"):
        return True
    if not p.get("confirmed_at") and is_pasted_import(p):
        return True
    return (p.get("kind") == "conversation" and not p.get("confirmed_at")
            and p.get("said_by") != "person")


# `via` values of facts that wait for the person's «giusto» (SPEC §220, §233): the pasted export
# of another assistant, the interview (an inference, or an answer left to review) and the chat-export
# importers (ChatGPT / Claude / Takeout, reduced by the local model).
REVIEW_VIA = ("export-prompt", "onboarding-interview", "chat-export")


def is_pasted_import(p: Dict[str, Any]) -> bool:
    """A fact from an import or the interview that nobody confirmed yet (SPEC §220, §233): text
    ERI did not write verbatim from a trusted turn, so it waits for «giusto»."""
    return p.get("via") in REVIEW_VIA and p.get("kind") in ("imported", "stated", "derived")


def weight(p: Dict[str, Any]) -> float:
    """Multiplier on a memory's retrieval score: confirmed facts rise,
    unconfirmed assistant-derived ones and conflicting ones sink."""
    if p.get("conflicts"):
        return 0.75
    if p.get("confirmed_at"):
        return 1.12
    if p.get("kind") == "conversation":
        return 0.8 if p.get("said_by") == "assistant" else (1.0 if p.get("said_by") == "person" else 0.9)
    if is_pasted_import(p):
        return 0.9      # unconfirmed (a confirmed one returned above)
    if p.get("kind") == "stated":
        return 1.05
    if p.get("kind") == "document":
        return 0.85     # distilled from a document, nobody said or confirmed it (a quiz option is not a preference)
    return 1.0


def attach(mem: Dict[str, Any]) -> Dict[str, Any]:
    """The memory with its `provenance` (in place, and returned)."""
    if isinstance(mem, dict):
        mem["provenance"] = of(mem)
    return mem


def label(p: Dict[str, Any]) -> str:
    """Short model-facing tag for a memory injected in a turn (data, not a rule)."""
    k = p.get("kind")
    if k == "document":
        t = (p.get("title") or p.get("doc_id") or "a document")
        s = f'from document "{str(t)[:60]}"' + (f" p.{p['page']}" if p.get("page") else "")
    elif k == "conversation":
        who = {"assistant": "said by the assistant", "person": "said by the person"}.get(p.get("said_by"), "")
        s = "remembered from a chat" + (f", {who}" if who else "")
    elif k == "stated":
        s = "stated by the person"
    elif k in ("derived", "scenario"):
        s = "summary written by the Brain"
    elif k == "imported":
        s = "imported"
    else:
        s = "source unknown"
    if p.get("conflicts"):
        c = p["conflicts"][0]
        where = f'"{str(c.get("title") or c.get("doc_id") or "")[:60]}"' + (f" p.{c['page']}" if c.get("page") else "")
        s += f"; CONFLICTS with document {where}: it says {c.get('document_value')}"
    elif p.get("confirmed_at"):
        s += ", confirmed"
    elif k == "document":
        s += ", not confirmed"
    elif k in ("conversation", "imported", "derived", "unknown"):
        s += ", unconfirmed"
    return s
