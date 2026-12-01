# SPDX-License-Identifier: AGPL-3.0-only
"""Estrazione dei fatti durevoli da una conversazione.

Due trappole gestite qui:
1. Con un reasoning model `content` puo' essere None con il testo in
   `reasoning_content`. Vedi pick_content(). E il ripiego NON basta: il modello puo'
   consumare tutto il budget nel ragionamento e lasciare vuoti ENTRAMBI i campi.
   Misurato in produzione su /v1/ask/answer: error: empty_answer circa 1 volta su 3.
   Percio' "nessun fatto estratto" e' un esito NORMALE, non un errore: si restituisce
   [] in silenzio (logger.info, non warning) e non si scrive nulla. Alzare
   SECOND_BRAIN_LLM_MAX_TOKENS riduce la frequenza ma non elimina il caso.

   MISURATO il 2026-07-30 su una conversazione di 2 turni, reasoning model locale:
     max_tokens=1024 -> 10.1s, content 0 char, reasoning 3796 char, 2 fatti
     max_tokens=3072 -> 19.6s, content  228 char, reasoning 7964 char, 2 fatti
   A 1024 il content e' DAVVERO vuoto e i fatti si sono salvati solo perche' il JSON
   era nella coda del reasoning: fortuna, non progetto. Con una conversazione piu'
   lunga il reasoning verrebbe troncato prima del JSON e i fatti sarebbero zero.
   Per questo il default e' 3072: paga 2x di latenza per non dipendere dalla
   fortuna, e gira fuori dal percorso caldo (fine sessione / pre-compressione).
2. Un fatto senza fact_key si accumulerebbe invece di soppiantare il precedente,
   ed e' cosi' che nascono 34 memorie in contraddizione sullo stipendio. Percio'
   i fatti senza fact_key vengono SCARTATI, non salvati alla cieca.
"""
import json
import logging
import re
from dataclasses import dataclass
from typing import Any, Callable, Dict, List

logger = logging.getLogger(__name__)

VALID_CATEGORIES = {"personal", "finance", "health", "homelab", "work", "travel", "coding"}

# Il prompt e' in inglese (testo per il modello, AGENTS.md); i fatti si
# scrivono nella lingua della conversazione, che il plugin non conosce.
PROMPT = """Extract the DURABLE facts from this conversation: decisions,
purchases, life changes, stable preferences, deadlines. Ignore small talk,
questions and ephemeral content.

Answer ONLY with a JSON array. Each element:
  {{"text": "<the fact, one sentence>", "fact_key": "<stable slug of the subject>",
    "category": "<one of: personal, finance, health, homelab, work, travel, coding>"}}

Write each fact in the same language as the conversation.
The fact_key identifies WHAT the fact is about, not the fact itself: two
statements about the salary share the same fact_key ("salary"), so the newer
one supersedes the older. If there are no durable facts, answer [].

Conversation:
{conversation}
"""

_FENCE = re.compile(r"```(?:json)?\s*(.+?)\s*```", re.S)


@dataclass(frozen=True)
class Fact:
    text: str
    fact_key: str
    category: str


def pick_content(message: Dict[str, Any]) -> str:
    """Legge il testo di una risposta LLM, con ripiego su reasoning_content."""
    for k in ("content", "reasoning_content"):
        v = message.get(k)
        if isinstance(v, str) and v.strip():
            return v
    return ""


def _render(messages: List[Dict[str, Any]], max_chars: int = 12000) -> str:
    righe = []
    for m in messages:
        role = m.get("role", "?")
        if role not in ("user", "assistant"):
            continue
        testo = m.get("content")
        if not isinstance(testo, str) or not testo.strip():
            continue
        righe.append("%s: %s" % (role, testo.strip()))
    blob = "\n".join(righe)
    return blob[-max_chars:]


def _parse(raw: str) -> List[Dict[str, Any]]:
    if not raw or not raw.strip():
        return []
    testo = raw.strip()
    m = _FENCE.search(testo)
    if m:
        testo = m.group(1)
    try:
        data = json.loads(testo)
    except ValueError:
        logger.info("second-brain: distillazione non deserializzabile, nessun fatto")
        return []
    return data if isinstance(data, list) else []


def extract_facts(messages: List[Dict[str, Any]],
                  complete: Callable[[str], str],
                  max_facts: int = 5) -> List[Fact]:
    """Distilla i fatti. `complete` riceve un prompt e restituisce il testo."""
    conversation = _render(messages)
    if not conversation.strip():
        return []
    try:
        raw = complete(PROMPT.format(conversation=conversation))
    except Exception:
        logger.warning("second-brain: distillazione fallita", exc_info=True)
        return []

    facts: List[Fact] = []
    for item in _parse(raw):
        if not isinstance(item, dict):
            continue
        text = (item.get("text") or "").strip()
        key = (item.get("fact_key") or "").strip()
        cat = (item.get("category") or "personal").strip()
        if not text or not key:
            continue
        if cat not in VALID_CATEGORIES:
            cat = "personal"
        facts.append(Fact(text=text, fact_key=key, category=cat))
        if len(facts) >= max_facts:
            break
    return facts
