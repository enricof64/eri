# SPDX-License-Identifier: MPL-2.0
"""The interview's questions, slots and stop rules (SPEC §233). PURE data and small functions.

The questions are a FIXED bank (doc §3.2): the model never writes a question, so a hostile
answer cannot change what the person is asked next. «Adaptive» means what the doc's §2.1 says
it can mean without calibration data: slots with a usefulness weight, the next question chosen
by what is still empty, a stop by rule. Each question carries the reason it is asked (shown to
the person) and the scientific ground it comes from (kept here, not shown).
"""
from __future__ import annotations

import unicodedata
from typing import Any, Dict, List, Optional, Tuple

VERSION = 1

# Hard budget (doc §3.1): 8 core turns + at most 4 follow-ups + 1 closing turn, never more than 14.
MAX_TURNS = 14
MAX_FOLLOWUPS = 4
MAX_FOLLOWUPS_PER_BLOCK = 2
FATIGUE_WORDS = 4            # two answers in a row under this many words (Krosnick: satisficing)
FATIGUE_RUN = 2
HIGH_WEIGHT = 0.7            # «all slots of weight >= 0.7 filled or declined» stops the core

# fact keys the interview may set: the import's list plus the doc's `autonomy_preference`
INTERVIEW_KEYS = ("preferred_name", "primary_language", "home_city", "timezone", "employer", "job_title",
                  "partner_name", "wake_time", "communication_style", "autonomy_preference")

# slot -> (weight: how many assistant features use it)
SLOTS: Dict[str, float] = {
    "preferred_name": 0.8, "primary_language": 0.8, "wake_time": 0.7, "work_pattern": 0.5,
    "household": 0.7, "birthdays": 0.3, "work": 0.7, "plans": 0.5, "food_avoid": 0.4, "food_likes": 0.3,
    "communication_style": 0.7, "autonomy_preference": 0.6, "first_goals": 0.7, "red_lines": 0.4,
}

# which kinds of item a question may produce, and which keys (a closed list per question)
CORE = ("q1", "q2", "q3", "q4", "q5", "q6", "q7", "q8", "q9")
BLOCKS: List[List[str]] = [["q1", "q2"], ["q3"], ["q4", "q5"], ["q6", "q7", "q8"], ["q9"]]

_T = lambda en, it: {"en": en, "it": it}      # noqa: E731

QUESTIONS: Dict[str, Dict[str, Any]] = {
    "q1": {"kind": "open", "slots": ["preferred_name", "primary_language"], "items": ["facts"],
           "keys": ["preferred_name", "primary_language"], "followup": False,
           "text": _T("What should I call you, and which language do you prefer with me?",
                      "Come devo chiamarti, e in che lingua preferisci parlare con me?"),
           "text_lang": _T("Which language do you prefer with me?", "In che lingua preferisci parlare con me?"),
           "why": _T("So I address you properly.", "Per rivolgermi a te nel modo giusto.")},
    "q2": {"kind": "open", "slots": ["wake_time", "work_pattern"], "items": ["facts", "people"],
           "keys": ["wake_time", "home_city", "timezone"], "followup": False,
           "text": _T("Walk me through a normal weekday, from waking up to going to bed.",
                      "Raccontami una giornata feriale tipo, da quando ti svegli a quando vai a dormire."),
           "why": _T("So briefings and reminders arrive at the right time.",
                     "Per mandarti programma e promemoria all'ora giusta.")},
    "q3": {"kind": "open", "slots": ["household"], "items": ["people"], "keys": ["partner_name"], "followup": False,
           "text": _T("Who is in your day-to-day life: partner, children, parents, flatmates, pets? "
                      "Just first names and who they are.",
                      "Chi c'è nella tua vita di ogni giorno: partner, figli, genitori, coinquilini, animali? "
                      "Solo nomi di battesimo e chi sono."),
           "why": _T("For birthdays, shared lists and «send it to…».",
                     "Per compleanni, liste condivise e «mandalo a…».")},
    "q4": {"kind": "open", "slots": ["work"], "items": ["facts", "projects"], "keys": ["employer", "job_title"],
           "followup": False,
           "text": _T("What do you do for work or study? Tell me about the last thing you wished "
                      "someone had taken off your hands.",
                      "Che lavoro fai o cosa studi? Raccontami l'ultima cosa che avresti voluto "
                      "che qualcuno ti togliesse dalle mani."),
           "why": _T("To help with work and your agenda.", "Per aiutarti con il lavoro e l'agenda.")},
    "q5": {"kind": "open", "slots": ["plans"], "items": ["facts", "projects"], "keys": [], "followup": False,
           "text": _T("Is there something you are planning or worrying about in the next 3 months: "
                      "a move, a trip, an exam, a launch?",
                      "C'è qualcosa che stai pianificando o che ti preoccupa nei prossimi 3 mesi: "
                      "un trasloco, un viaggio, un esame, un lancio?"),
           "why": _T("So I can remind you before it matters.", "Per ricordartelo prima che serva.")},
    "q6": {"kind": "open", "slots": ["food_avoid", "food_likes"], "items": ["facts"], "keys": [], "followup": False,
           "text": _T("Is there anything I should never suggest when it comes to food? Favourite cuisines?",
                      "C'è qualcosa che non devo mai proporti a tavola? E le cucine che preferisci?"),
           "why": _T("For recipes and restaurant suggestions. You don't need to say why.",
                     "Per ricette e ristoranti. Non serve spiegare il perché.")},
    "q7": {"kind": "choice", "slots": ["communication_style", "autonomy_preference"], "items": [],
           "keys": ["communication_style", "autonomy_preference"], "followup": False,
           "text": _T("Three quick choices on how I should talk to you.",
                      "Tre scelte veloci su come devo parlarti."),
           "why": _T("To set how long, how direct and how independent my answers are.",
                     "Per regolare quanto sono lunghe, dirette e autonome le mie risposte."),
           "pairs": [
               {"id": "length", "options": {"short": _T("Short answers", "Risposte brevi"),
                                            "detailed": _T("Detailed answers", "Risposte dettagliate")}},
               {"id": "tone", "options": {"direct": _T("Direct", "Diretto"), "gentle": _T("Gentle", "Gentile")}},
               {"id": "autonomy", "options": {"ask": _T("Ask before acting", "Chiedi prima di agire"),
                                              "act": _T("Just do it", "Fallo e basta")}}]},
    "q8": {"kind": "open", "slots": ["first_goals"], "items": ["facts"], "keys": [], "followup": False,
           "text": _T("What would you most like me to take off your hands first?",
                      "Cosa vorresti che ti togliessi dalle mani per prima cosa?"),
           "why": _T("To start with what helps you most.", "Per cominciare da ciò che ti aiuta di più.")},
    "q9": {"kind": "open", "slots": ["red_lines"], "items": ["facts"], "keys": [], "followup": False,
           "text": _T("Anything I should never bring up or never store? And what did I not ask that I should have?",
                      "C'è qualcosa di cui non devo mai parlare o che non devo mai salvare? "
                      "E cosa non ti ho chiesto che avrei dovuto?"),
           "why": _T("To respect your limits and catch what I missed.",
                     "Per rispettare i tuoi limiti e recuperare ciò che mi è sfuggito.")},
    # follow-ups: asked only for a slot still empty, at most MAX_FOLLOWUPS in all
    "fu_wake": {"kind": "open", "slots": ["wake_time"], "items": ["facts"], "keys": ["wake_time"], "followup": True,
                "after": "q2", "text": _T("What time do you usually get up?", "A che ora ti alzi di solito?"),
                "why": _T("To time the morning briefing.", "Per scegliere l'ora del programma del mattino.")},
    "fu_work": {"kind": "open", "slots": ["work_pattern"], "items": ["facts"], "keys": [], "followup": True,
                "after": "q2", "text": _T("Do you work from home or elsewhere, and on which days?",
                                          "Lavori da casa o altrove, e in quali giorni?"),
                "why": _T("To know when you are reachable.", "Per sapere quando sei raggiungibile.")},
    "fu_birthdays": {"kind": "open", "slots": ["birthdays"], "items": ["people"], "keys": [], "followup": True,
                     "after": "q3", "needs": "household",
                     "text": _T("Do you want me to remember their birthdays? Tell me the day and month of the ones you like.",
                                "Vuoi che mi ricordi i loro compleanni? Dimmi giorno e mese di quelli che vuoi."),
                     "why": _T("To remind you in time. Day and month are enough.",
                               "Per avvisarti in tempo. Bastano giorno e mese.")},
}

# Choice question q7: answer ids -> the sentence kept (a memory about how to talk, never a skill)
CHOICE_TEXT = {
    "length": {"short": "Prefers short answers.", "detailed": "Prefers detailed answers."},
    "tone": {"direct": "Prefers a direct tone.", "gentle": "Prefers a gentle tone."},
    "autonomy": {"ask": "Wants to be asked before ERI acts.", "act": "Prefers ERI to act without asking."},
}

# tags the answer of a question adds (the end-of-conversation memory reads `red-line` as a block-list)
QUESTION_TAGS = {"q8": ["first-goal"], "q9": ["red-line"]}

OPENING = {
    "en": ("Hi, I am ERI, an AI assistant. A few short questions so I can be useful from day one: about 7 minutes, "
           "and you can say «skip» to any of them. Your answers stay on this server and are read by a model "
           "running here; nothing is saved before you have seen it and said «right». I never ask about health, "
           "money, religion, politics, sexuality, ID numbers or your home address. You can stop, come back "
           "later, or delete everything I learned from the settings."),
    "it": ("Ciao, sono ERI, un assistente AI. Qualche domanda breve per esserti utile fin dal primo giorno: circa 7 "
           "minuti, e a ogni domanda puoi dire «salta». Le risposte restano su questo server e le legge un modello "
           "che gira qui; non salvo nulla prima che tu l'abbia visto e detto «giusto». Non chiedo mai di salute, "
           "soldi, religione, politica, sessualità, documenti o del tuo indirizzo di casa. Puoi fermarti, "
           "riprendere più tardi, o cancellare tutto ciò che ho imparato dalle impostazioni."),
}

def _name_ok(nm: str) -> bool:
    """Letters, marks, digits, space, hyphen, apostrophe; 1-24 characters; at least one letter."""
    if not 1 <= len(nm) <= 24:
        return False
    cats = [unicodedata.category(c) for c in nm]
    return (any(k.startswith("L") for k in cats)
            and all(k[0] in "LMN" or c in " -'’" for c, k in zip(nm, cats)))


def opening(lang: str, name: str = "ERI") -> str:
    """The interview's opening line under the person's own assistant name. The default name gives
    the text above byte for byte. The name is untrusted: anything outside the allowed shape (letters,
    marks, digits, space, hyphen, apostrophe, 1-24 characters) falls back to ERI, and it is placed
    ONCE into a fixed sentence, never into a template formatted again."""
    text = OPENING[lang if lang in OPENING else "en"]
    nm = unicodedata.normalize("NFC", str(name or "")).strip()
    if nm in ("", "ERI") or not _name_ok(nm):
        return text
    return text.replace("ERI", nm, 1)


def weight(slot: str) -> float:
    return SLOTS.get(slot, 0.0)


def new_slots() -> Dict[str, str]:
    return {s: "empty" for s in SLOTS}


def words(text: str) -> int:
    return len((text or "").split())


def high_done(slots: Dict[str, str]) -> bool:
    """Every slot of weight >= HIGH_WEIGHT is filled or declined (doc §3.4)."""
    return all(slots.get(s) in ("filled", "declined") for s, w in SLOTS.items() if w >= HIGH_WEIGHT)


def fatigued(history: List[Dict[str, Any]]) -> bool:
    """The satisficing signature: the last FATIGUE_RUN turns are all skips or very short answers."""
    last = history[-FATIGUE_RUN:]
    return len(last) == FATIGUE_RUN and all(h.get("skipped") or h.get("words", 99) < FATIGUE_WORDS for h in last)


def block_of(qid: str) -> int:
    for i, b in enumerate(BLOCKS):
        if qid in b:
            return i
    return len(BLOCKS) - 1          # a follow-up joins the block it follows (see `followup_block`)


def followup_block(qid: str) -> int:
    after = QUESTIONS[qid].get("after")
    return block_of(after) if after else block_of(qid)


def pick_followup(state: Dict[str, Any], block: int) -> Optional[str]:
    """The follow-up to ask at the end of `block` (before its read-back), or None.

    A follow-up exists only for a slot still EMPTY (not declined: a skip is an answer),
    inside the budget, and after the question it follows. The heaviest slot wins."""
    if state["followups"] >= MAX_FOLLOWUPS or state["fu_in_block"] >= MAX_FOLLOWUPS_PER_BLOCK:
        return None
    best: Tuple[float, Optional[str]] = (0.0, None)
    for qid, q in QUESTIONS.items():
        if not q.get("followup") or qid in state["asked"] or followup_block(qid) != block:
            continue
        if q.get("after") not in state["asked"]:
            continue
        need = q.get("needs")
        if need and state["slots"].get(need) != "filled":
            continue
        if all(state["slots"].get(s) != "empty" for s in q["slots"]):
            continue
        w = max(weight(s) for s in q["slots"])
        if w > best[0]:
            best = (w, qid)
    return best[1]
