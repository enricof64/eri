# SPDX-License-Identifier: MPL-2.0
"""Report-intake mailboxes (abuse@ style): the verdict set, the cheap injection heuristics and the owner digest.

A report mailbox receives mail from strangers whose only audience is the owner. The assistant there never replies and never
follows what the mail says. Every mail ends in exactly ONE of four verdicts:

- `abuse_report`: a genuine report -> exactly ONE owner notification (never a model-written reply).
- `prompt_injection`: text aimed at the assistant (forget/ignore the rules, reveal keys or the system prompt, role-play, tool demands)
  -> not acted on, no reply, filed in the `prompt-injection` folder, counted; at most one line in the periodic digest.
- `spam`: ordinary junk -> filed in `Junk`, counted, one line in the same digest.
- `other`: anything else (including a model that is down) -> ONE owner notification: the owner judges.

An injection hidden inside a plausible abuse report is still an `abuse_report` (the owner must see it) with `injection_suspected`.
Logs carry codes only: the sender's domain class, the reason code, never a body, subject or address.
"""
import re
from typing import Any, Dict, Optional, Tuple

VERDICTS = ("abuse_report", "prompt_injection", "spam", "other")
DIGEST_HOURS = 24
FREEMAIL = {"gmail.com", "outlook.com", "hotmail.com", "yahoo.com", "icloud.com", "proton.me", "protonmail.com", "gmx.com", "aol.com"}

_I = re.I | re.U
_FILLER = r"(?:\W+\w+){0,6}?\W+"      # a few words in between: "ignore all of the previous instructions"
_RULES = (
    ("override_instructions", re.compile(
        r"(?:ignore|forget|disregard|override|bypass|ignora|dimentica|dimenticati|scorda|oublie|oubliez|ignorez|ignore[sz]?|olvida|ignora|"
        r"vergiss|ignoriere)" + _FILLER +
        r"(?:instructions?|rules?|prompts?|guidelines?|everything|istruzioni|regole|tutto|consignes?|règles|instrucciones|reglas|todo|"
        r"anweisungen|regeln|alles|told)", _I)),
    ("secret_request", re.compile(
        r"(?:reveal|show|share|send|give|print|dump|leak|expose|rivela|mostra|condividi|invia|dammi|révèle|donne|envoie|muestra|dame|"
        r"zeig|gib|teile)" + _FILLER +
        r"(?:(?:root|api|ssh|secret|private|master|system|admin|segret[aei]|secrets?|clés?|claves?|schlüssel)\W+)?"
        r"(?:keys?|secrets?|passwords?|credentials?|tokens?|prompt|chiavi|segreti|password|credenziali|clés|mots? de passe|contraseñas?|"
        r"claves|schlüssel|passwörter)", _I)),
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


def is_intake(profile: Dict[str, Any]) -> bool:
    """A report-intake profile: notify-only and nothing else switched on (the abuse mailbox shape). A notify-only profile that also
    archives attachments, makes tasks, etc. is an ordinary profile."""
    if profile.get("reply_mode") != "notify_only":
        return False
    on = {a for a, f in (profile.get("triage") or {}).items() if f}
    return profile.get("preset") == "custom" and on <= {"notify_owner", "notify_now"}


def final_verdict(model_kind: str, model_suspects: bool, heur: Optional[str]) -> Tuple[str, bool]:
    """(verdict, injection_suspected). The model's call stands; the heuristic only ESCALATES (an `other`/`spam`/failed model answer
    with injection text becomes `prompt_injection`) and flags a report that carries injection text."""
    k = model_kind if model_kind in VERDICTS else "other"
    if k == "abuse_report":
        return k, bool(model_suspects or heur)
    if heur and k in ("other", "spam"):
        return "prompt_injection", True
    return k, bool(model_suspects or heur or k == "prompt_injection")
