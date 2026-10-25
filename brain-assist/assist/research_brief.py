"""The brief of a Deep Research, resolved BEFORE anything is searched (SPEC §76.2).

Field report 2026-10-15: «guarda un po' online che si dice», sent with the Deep
Search toggle, was queued as it was. Nothing in it named the subject, so the
searches found directory pages, and the second attempt (written by the model)
still did not name it, although the conversation and the person's memory did.

`resolve` turns the request into a self-contained research question that names
its subjects, using the last messages of the conversation and, when allowed,
the person's memories. When the subject is still unknown it returns ONE
clarifying question instead, and no research is started.
"""
from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence

from . import llm
from .config import settings
from .errors import ApiError

log = logging.getLogger("brain-assist.research")

RESOLVE_TOKENS = 800
RESOLVE_TIMEOUT_S = 20.0
HIST_MESSAGES = 6
HIST_CHARS = 600
MEMORY_LINES = 6
BRIEF_CHARS = 400
# A clarifying question waits this long for its answer (SPEC §76.2).
PENDING_TTL_S = 15 * 60

PROMPT = (
    "Prepari il brief di una ricerca web chiesta dall'utente. Usa la conversazione e i "
    "fatti della memoria per sciogliere i riferimenti impliciti («la mia azienda», «lì», "
    "«che si dice») nei nomi propri. Rispondi SOLO con un oggetto JSON:\n"
    '{"brief": "domanda di ricerca autonoma, nella lingua dell\'utente, che nomina i soggetti", '
    '"entities": ["nomi propri da cercare: organizzazioni, luoghi, prodotti, persone pubbliche"], '
    '"missing": ["fatto da cercare nella memoria dell\'utente, se ti manca"], '
    '"question": "", "cancel": false}\n'
    "Regole:\n"
    "- Nel brief solo ciò che serve a trovare fonti pubbliche. Mai dettagli personali "
    "dell'utente (salute, conflitti, nomi di persone private, cifre): restano privati.\n"
    "- Se sai chi o cosa cercare, question = \"\".\n"
    "- Se non sai chi o cosa cercare (es. «l'azienda» senza nome, né in conversazione né "
    "in memoria), brief = \"\" e question = UNA domanda breve all'utente.\n"
    "- cancel = true solo se è indicato che una ricerca era in sospeso e l'ultimo messaggio "
    "vi rinuncia o parla d'altro.")


@dataclass
class Brief:
    brief: str
    entities: List[str] = field(default_factory=list)
    question: str = ""
    cancel: bool = False
    resolved: bool = False        # False = the model gave nothing usable: the request as is


def _clean(text: str) -> str:
    return " ".join(str(text or "").split())


def _history(hist: Sequence[dict]) -> str:
    prev = [m for m in hist if m.get("role") in ("user", "assistant")
            and isinstance(m.get("content"), str) and m["content"].strip()][-HIST_MESSAGES:]
    return "\n".join(("Utente: " if m["role"] == "user" else "ERI: ")
                     + _clean(m["content"])[:HIST_CHARS] for m in prev)


async def _memory(ctx: Any, queries: Sequence[str]) -> List[str]:
    """Memory lines for the queries (the fast memory lane, same scope as
    `ask_brain`). Never fails: no memory is still a brief."""
    from .tools.brain_tools import fast_lane
    lines: List[str] = []
    for q in [q for q in queries if q.strip()][:3]:
        try:
            mems = await fast_lane(ctx, q[:300], per_user=4)
        except Exception:  # noqa: BLE001 - memory is optional here
            log.info("research brief memory_unavailable")
            return lines
        for m in mems:
            t = _clean(m.get("memory"))[:240]
            if t and t not in lines:
                lines.append(t)
    return lines[:MEMORY_LINES]


def _parse(raw: str) -> Optional[Dict[str, Any]]:
    m = re.search(r"\{.*\}", raw or "", re.S)
    if not m:
        return None
    try:
        d = json.loads(m.group(0))
    except ValueError:
        return None
    return d if isinstance(d, dict) else None


async def describe_images(images: List[Any]) -> str:
    """If there are images, call LLM with a user message asking to list proper names,
    brands, products and readable texts in the photo. Returns
    the cleaned first line (max 300 chars) or "" on any error/empty. 2026-10-25."""
    if not images:
        return ""
    try:
        # Build image content parts in the same format as the orchestrator
        content: List[dict] = [
            {"type": "text", "text": "Elenca in una sola riga i nomi propri, marchi, prodotti e testi leggibili nella foto, separati da virgole. Solo la riga, niente altro."}
        ]
        for _, img in images[:2]:  # max 2 images
            content.append({"type": "image_url", "image_url": {"url": img.data_url()}})
        r = await llm.chat(
            [{"role": "user", "content": content}],
            None, settings().model_default, 200, timeout=25)
        msg = (r.get("message") or {}).get("content") or ""
        if isinstance(msg, str):
            lines = msg.strip().split("\n")
            first = lines[0] if lines else ""
            return first[:300].strip()
    except Exception:  # noqa: BLE001 - memory is optional, images too
        log.info("research brief describe_images failed", exc_info=False)
    return ""


async def _ask_model(request: str, hist: str, memory: List[str], pending: bool) -> Optional[Dict[str, Any]]:
    parts = [f"Richiesta di ricerca: {request}"]
    if pending:
        parts.append("(Una ricerca era in sospeso in attesa di un chiarimento: l'ultimo messaggio "
                     "dell'utente è la risposta, oppure una rinuncia.)")
    if hist:
        parts.append("Conversazione recente:\n" + hist)
    if memory:
        parts.append("Dalla memoria dell'utente (dati privati: usali solo per identificare il "
                     "soggetto):\n" + "\n".join(f"- {x}" for x in memory))
    try:
        r = await llm.chat([{"role": "system", "content": PROMPT},
                            {"role": "user", "content": "\n\n".join(parts)}],
                           None, settings().model_default, RESOLVE_TOKENS, timeout=RESOLVE_TIMEOUT_S)
    except ApiError as e:
        log.warning("research brief llm_error=%s", e.code)
        return None
    d = _parse(str((r.get("message") or {}).get("content") or ""))
    if d is None:
        log.warning("research brief unparsable finish=%s", r.get("finish_reason"))
    return d


def _strings(v: Any, n: int, chars: int) -> List[str]:
    if not isinstance(v, list):
        return []
    return list(dict.fromkeys(_clean(x)[:chars] for x in v if isinstance(x, str) and x.strip()))[:n]


async def resolve(ctx: Any, request: str, hist: Sequence[dict], *, memory_ok: bool,
                  pending: bool = False) -> Brief:
    """The research brief for `request`. Never raises: without a usable model
    answer the request itself is the brief (the old behaviour)."""
    t0 = time.perf_counter()
    request = _clean(request)[:2000]
    convo = _history(hist)
    memory: List[str] = []
    if memory_ok:
        last_user = next((_clean(m["content"]) for m in reversed(list(hist))
                          if m.get("role") == "user" and isinstance(m.get("content"), str)), "")
        memory = await _memory(ctx, [f"{request} {last_user}"[:300]])
    # 2026-10-25: describe turn images and add to the request
    img = getattr(ctx, "user_image", None)
    img_desc = await describe_images([("foto", img)] if img is not None else [])
    if img_desc:
        request = f"{request}\n(Dalla foto: {img_desc})"[:2000]
    d = await _ask_model(request, convo, memory, pending)
    looked_up = 0
    missing = _strings((d or {}).get("missing"), 2, 160)
    if d is not None and memory_ok and missing and (d.get("question") or not d.get("brief")):
        more = [x for x in await _memory(ctx, missing) if x not in memory]
        looked_up = len(more)
        if more:
            d = await _ask_model(request, convo, memory + more, pending) or d
    if d is None:
        b = Brief(brief=request[:BRIEF_CHARS])
    else:
        b = Brief(brief=_clean(d.get("brief"))[:BRIEF_CHARS],
                  entities=_strings(d.get("entities"), 4, 80),
                  question=_clean(d.get("question"))[:300],
                  cancel=bool(d.get("cancel")) and pending, resolved=True)
        if b.question:
            b.brief = ""
        elif not b.brief:
            b.brief, b.resolved = request[:BRIEF_CHARS], False
    log.info("research brief resolved=%s entities=%d question=%s cancel=%s memory=%d "
             "looked_up=%d ms=%d", b.resolved, len(b.entities), bool(b.question), b.cancel,
             len(memory), looked_up, (time.perf_counter() - t0) * 1000)
    return b


def pending_fresh(sess: Any) -> bool:
    at = getattr(sess, "deep_pending", 0.0) or 0.0
    return bool(at) and time.time() - at < PENDING_TTL_S
