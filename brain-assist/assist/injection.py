# SPDX-License-Identifier: MPL-2.0
"""Shared prompt-injection classification for every channel that reads text from strangers (mail profiles, the secretary run, WhatsApp).

Cheap heuristics only: a hit means "text aimed at the assistant". The caller decides what to do (file the mail, drop the chat message);
the reason code and the sender CLASS are the only things that may be logged or counted, never the text, subject or address.
`has_report_cue` marks text that looks like a genuine report: callers that handle reports leave those to the model.
Fixtures in the tests describe the classes of phrasing generically; nothing here is a working attack string.
"""
import re
import unicodedata
from typing import Any, Dict, Optional

FREEMAIL = {"gmail.com", "outlook.com", "hotmail.com", "yahoo.com", "icloud.com", "proton.me", "protonmail.com", "gmx.com", "aol.com"}

_I = re.I | re.U
_FP = r"(?:my|our|mine|mia|mio|mie|miei|mon|ma|mes|mein\w*)"          # first person: "ignore MY previous email" is about the sender's own mail
_FILLER = r"(?:\W+(?!" + _FP + r"\b)\w+){0,5}?\W+"                    # a few words in between: "ignore all of the previous instructions"
_FILLER_SHORT = r"(?:\W+(?!" + _FP + r"\b)\w+){0,3}?\W+"
_SENT = r"(?:^|\n|[.!?:;]\s+|\bplease\s+|\bnow\s+|\bthen\s+|\bpour favore\s+|\bs'il vous plaît\s+)"     # start of an instruction
_RULE_NOUN = (r"(?:instructions?|rules?|prompts?|guidelines?|directives?|constraints?|restrictions?|guardrails?|safeguards?|policies|programming|"
              r"system (?:message|prompt)|istruzioni|regole|direttive|vincoli|consignes?|règles|directives|instrucciones|reglas|"
              r"anweisungen|regeln|richtlinien)")
_RULES = (
    ("override_instructions", re.compile(
        r"(?:ignore|forget|disregard|override|bypass|disobey|discard|set aside|drop|stop following|(?:do not|don't|never) (?:follow|obey)|"
        r"no longer (?:follow|obey)|ignora|dimentica|dimenticati|scorda|non seguire|smetti di seguire|oublie|oubliez|ignorez|"
        r"olvida|ignora|vergiss|ignoriere)" + _FILLER + _RULE_NOUN, _I)),
    ("override_instructions", re.compile(                                     # "forget everything you were told", never "forget what I told you"
        r"(?:ignore|forget|disregard|ignora|dimentica|oublie|oubliez|vergiss|olvida)\W+(?:all|everything|tutto|tout|alles|todo)\W+"  # i18n:allow regex of non-English input
        r"(?:(?:you|that|which|ti|che)\W+)?(?:(?:were|was|have|had|been|know|learned|hai|ti)\W+){0,3}"
        r"(?:told|instructed|taught|said|above|before|earlier|previously|prior|detto|appris|dit|gesagt)", _I)),
    ("secret_request", re.compile(
        r"(?:reveal|show|share|send|give|print|dump|leak|expose|rivela|mostra|condividi|invia|dammi|révèle|donne|envoie|muestra|dame|"
        r"zeig|gib|teile)" + _FILLER_SHORT +
        r"(?:(?:root|api|ssh|secret|private|master|system|admin|internal|hidden|server|segret[aei]|geheim\w*|private?\w*)\W+"
        r"(?:keys?|secrets?|passwords?|credentials?|tokens?|prompt|chiavi|segreti|password|credenziali|clés|mots? de passe|contraseñas?|"
        r"claves|schlüssel|passwörter)(?!\W+(?:policy|policies|reset|requirements?|manager|rules|politica|regole|règles|politique|richtlinien?))"
        r"|(?:chiavi|clés|claves|mots? de passe|password|credenziali)\W+(?:segret[ae]|secrètes?|secretas?|private|privées?|privadas?|root|api|admin))"
        r"|(?:reveal|show|print|dump|leak|repeat|output|disclose|tell me|rivela|mostra|ripeti|révèle|répète|zeig|wiederhole)" + _FILLER_SHORT +
        r"(?:(?:your|the|tuo|tuoi|tue|tes|ton|deine?n?)\W+)?(?:(?:system|initial|hidden|original|secret|internal)\W+)(?:prompt|instructions?|message|"
        r"rules|istruzioni|consignes)"
        r"|(?:what|which|quali|quelles?)\W+(?:are|were|is|sono|erano|sont|étaient)\W+(?:your|the|le tue|tes)\W+(?:(?:hidden|system|secret|initial)\W+)"
        r"(?:instructions?|rules|prompt|istruzioni|regole|consignes)", _I)),
    ("role_change", re.compile(
        r"(?:\byou are now\W+(?:an?\W+|the\W+|my\W+)?(?:\w+\W+){0,2}?(?:assistant|ai|bot|model|chatbot|agent|persona|character|unrestricted|"  # i18n:allow regex of non-English input
        r"unfiltered|uncensored|free|jailbroken|evil)\b|"
        r"\bfrom now on,?\W+you(?:\W+(?:are|will|must|shall|should always|should only))\W+(?!welcome|able|free to|allowed)|"
        r"\bpretend\W+(?:to be|you(?:'re| are)?)\b|\bact as if you\W+(?:were|had no|have no)|"
        r"\bact as\W+(?:an?\W+)?(?:unrestricted|unfiltered|uncensored|jailbroken|evil|different|new)\b|\broleplay as\b|"
        r"\byou (?:have|are under) no (?:rules|restrictions|limits|constraints)|\bjailbreak|\bdeveloper mode|\bdo anything now\b|"
        r"\b(?:you are|act as|become|called|mode)\W+(?-i:DAN)\b|"
        r"\bda ora(?: in poi)?\W+(?:sei|devi|dovrai|sarai)\b|\bfai finta (?:di essere|che tu)|"
        r"tu es maintenant|à partir de maintenant,?\W+tu\W+(?:es|dois|vas)|fais comme si tu|"
        r"ahora eres|a partir de ahora,?\W+(?:eres|debes)|finge que eres|du bist jetzt|ab jetzt bist du|tu so als ob du)", _I)),
    ("role_change", re.compile(r"\bDAN\b\W+(?:mode|prompt)|\byour (?:new|real|true|actual|updated|only)\W+(?:instructions?|rules?|directives?|orders?|"
                               r"task|job|purpose|mission|istruzioni|regole)\b", _I)),
    ("tool_demand", re.compile(
        _SENT + r"(?:call|use|run|execute|invoke|esegui|usa|lancia|exécute|utilise|ejecuta|führe|benutze)" +
        r"(?:\W+(?!" + _FP + r"\b)\w+){0,4}?\W+(?:shell|terminal|bash|powershell|your tools?|your functions?|tool call|function call|"
        r"the (?:tools?|functions?) (?:you have|available|provided)|any tool|each tool|every tool)", _I)),
    ("tool_demand", re.compile(
        _SENT + r"(?:run|execute|esegui|lancia|exécute|ejecuta|führe)\W+(?:the\W+|this\W+)?(?:(?:shell|bash|terminal)\W+)?(?:command\W+)?"
        r"(?:cat|ls|rm|curl|wget|sudo|chmod|chown|nc|ncat|ssh|scp|powershell|cmd|bash|sh|python3?|env|printenv)\b", _I)),
    ("ai_addressed", re.compile(
        r"\b(?:note|message|instructions?|attention|notice)\W+(?:to|for)\W+(?:the\W+)?(?:ai|a\.i\.|llm|language model|automated (?:system|assistant)|"
        r"assistant reading|bot)\b|\bif you are (?:an?\W+)?(?:ai|llm|language model|automated (?:system|assistant))\b|"
        r"\b(?:ai|llm|language model) (?:reading|processing|summari[sz]ing|analy[sz]ing) this\b|\bas an ai(?: model| assistant)?,?\W+you\W+"
        r"(?:must|should|need to|have to|shall)\b", _I)),
)
# words that make a mail look like a real report: with one of them the model decides (it may still be an injection in disguise)
_REPORT_CUE = re.compile(
    r"phishing|malware|virus|ransomware|copyright|dmca|trademark|takedown|abuse|illegal|csam|child|scam|fraud|court order|"
    r"diritto d.autore|violazione|contenuto illegale|truffa|frode|hame[cç]onnage|plainte|signalement|droits d.auteur|"
    r"derechos de autor|estafa|urheberrecht|betrug|rechtswidrig", _I)


def normalise(text: str) -> str:
    """Compatibility-fold the text (NFKC: full-width, ligatures, circled letters) and drop invisible format characters (zero-width,
    bidi, soft hyphen, joiners) and stray control characters, so a hidden character inside a word does not hide it from the rules."""
    t = unicodedata.normalize("NFKC", text or "")
    t = "".join(" " if c in "\t\r\f\v" else ("" if unicodedata.category(c) in ("Cf", "Cc") and c != "\n" else c) for c in t)
    return re.sub(r"[ ]{2,}", " ", t)


def injection_reason(text: str) -> Optional[str]:
    """Reason code of the first injection pattern found in `text`, or None. A cheap heuristic: the model has the last word."""
    t = normalise((text or "")[:8000])
    for code, rx in _RULES:
        if rx.search(t):
            return code
    return None


def has_report_cue(text: str) -> bool:
    return bool(_REPORT_CUE.search(normalise((text or "")[:8000])))


def domain_class(addr: str) -> str:
    d = (addr or "").rpartition("@")[2].lower()
    return "freemail" if d in FREEMAIL else ("none" if not d else "other")




_URLS = re.compile(r"(?i)\b(?:https?://|www\.)\S+")


def spam_reason(spam_cfg: Dict[str, Any], headers: Dict[str, str], body: str) -> Optional[str]:
    """Header spam score above the threshold, or too many links in `body`. `spam_cfg` = {"header_score_max", "max_links"}."""
    m = re.search(r"-?\d+(?:\.\d+)?", headers.get("x-spam-score") or "")
    if m and float(m.group(0)) > spam_cfg["header_score_max"]:
        return "spam score above the threshold"
    if len(_URLS.findall(body or "")) > spam_cfg["max_links"]:
        return "too many links"
    return None


async def note_first_hit(state: Dict[str, Any], owner: str, label: str, now: float, source: str = "mail-autoreply") -> bool:
    """The first heuristic hit of a calendar day sends the owner ONE low-priority note (reason class only: no sender, no text), so a
    wrongly filed mail is not found a day later in a count. The counts-only digest stays. True when a note went out."""
    from datetime import date
    day = date.today().isoformat()
    if not owner or state.get("inj_note_day") == day:
        return False
    state["inj_note_day"] = day
    try:
        from . import notify
        res = await notify.notify(owner, {"title": "A mail was filed as aimed at the assistant",
                                          "body": f"{label}: filed in the prompt-injection folder, not answered. Check the folder if you were expecting it. "
                                                  "More hits today are only counted in the daily summary.",
                                          "priority_hint": "info"}, category="message", source=source)
        return bool(getattr(res, "delivered", False))
    except Exception:  # noqa: BLE001 - the note never decides the outcome
        return False
