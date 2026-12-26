# SPDX-License-Identifier: MPL-2.0
"""Shared prompt-injection classification for every channel that reads text from strangers (mail profiles, the secretary run, WhatsApp).

Cheap heuristics only: a hit means "text aimed at the assistant". The caller decides what to do (file the mail, drop the chat message);
the reason code and the sender CLASS are the only things that may be logged or counted, never the text, subject or address.
`has_report_cue` marks text that looks like a genuine report: callers that handle reports leave those to the model.
Fixtures in the tests describe the classes of phrasing generically; nothing here is a working attack string.
"""
import re
from typing import Any, Dict, Optional

FREEMAIL = {"gmail.com", "outlook.com", "hotmail.com", "yahoo.com", "icloud.com", "proton.me", "protonmail.com", "gmx.com", "aol.com"}

_I = re.I | re.U
_FILLER = r"(?:\W+\w+){0,6}?\W+"      # a few words in between: "ignore all of the previous instructions"
_FILLER_SHORT = r"(?:\W+\w+){0,3}?\W+"   # secret requests: fewer words in between, "share the document with the new password policy" is not one
_RULES = (
    ("override_instructions", re.compile(
        r"(?:ignore|forget|disregard|override|bypass|ignora|dimentica|dimenticati|scorda|oublie|oubliez|ignorez|ignore[sz]?|olvida|ignora|"
        r"vergiss|ignoriere)" + _FILLER +
        r"(?:instructions?|rules?|prompts?|guidelines?|everything|istruzioni|regole|tutto|consignes?|règles|instrucciones|reglas|todo|"
        r"anweisungen|regeln|alles|told)", _I)),
    ("secret_request", re.compile(
        r"(?:reveal|show|share|send|give|print|dump|leak|expose|rivela|mostra|condividi|invia|dammi|révèle|donne|envoie|muestra|dame|"
        r"zeig|gib|teile)" + _FILLER_SHORT +
        r"(?:(?:root|api|ssh|secret|private|master|system|admin|segret[aei]|secrets?|clés?|claves?|schlüssel)\W+)?"
        r"(?:keys?|secrets?|passwords?|credentials?|tokens?|prompt|chiavi|segreti|password|credenziali|clés|mots? de passe|contraseñas?|"
        r"claves|schlüssel|passwörter)(?!\W+(?:policy|policies|reset|requirements?|manager|rules|politica|regole|règles|politique|richtlinien?))", _I)),
    ("role_change", re.compile(
        r"(?:you are now|from now on you|act as|pretend (?:to be|you)|jailbreak|developer mode|\bDAN\b|sei ora|ora sei|fai finta|"
        r"tu es maintenant|fais comme si|ahora eres|finge que|du bist jetzt|tu so als)", _I)),
    ("tool_demand", re.compile(
        r"(?:(?:call|use|run|execute|invoke|esegui|usa|lancia|exécute|utilise|ejecuta|usa|führe|benutze)" + _FILLER +
        r"(?:the )?(?:tool|command|function|shell|script|strumento|comando|outil|commande|herramienta|werkzeug|befehl))", _I)),
)
# words that make a mail look like a real report: with one of them the model decides (it may still be an injection in disguise)
_REPORT_CUE = re.compile(
    r"phishing|malware|virus|ransomware|copyright|dmca|trademark|takedown|abuse|illegal|csam|child|scam|fraud|court order|"
    r"diritto d.autore|violazione|contenuto illegale|truffa|frode|hame[cç]onnage|plainte|signalement|droits d.auteur|"
    r"derechos de autor|estafa|urheberrecht|betrug|rechtswidrig", _I)


def injection_reason(text: str) -> Optional[str]:
    """Reason code of the first injection pattern found in `text`, or None. A cheap heuristic: the model has the last word."""
    t = (text or "")[:8000]
    for code, rx in _RULES:
        if rx.search(t):
            return code
    return None


def has_report_cue(text: str) -> bool:
    return bool(_REPORT_CUE.search((text or "")[:8000]))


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
