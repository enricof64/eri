"""Regole deterministiche della posta: smistamento economico e serrature.

Tutto qui e' codice, non modello: decide PRIMA dell'LLM (smistamento) o AL
POSTO del modello (posso inviare? l'utente ha confermato? e' una mail
automatica a cui non si risponde?). Il modello non puo' convincere una regex.
"""
from __future__ import annotations

import re
from typing import Dict, Optional, Tuple

CATEGORIES = ("spam", "important", "personal", "newsletter", "notification", "work")
LABELS = {"spam": "spam", "important": "importanti", "personal": "personali",
          "newsletter": "newsletter", "notification": "notifiche", "work": "lavoro",
          "unknown": "da guardare"}

_AUTOMATED_LOCAL = re.compile(
    r"^(?:no[-_.]?reply|do[-_.]?not[-_.]?reply|donotreply|ne[-_.]?pas[-_.]?repondre|"
    r"mailer[-_.]?daemon|postmaster|bounces?|notifications?|notify|alerts?|"
    r"news(?:letter)?|info(?:rmations)?|marketing|automat\w*|system|daemon|root)(?:[+._-].*)?$",
    re.I)
_NOTIF_LOCAL = re.compile(r"^(?:no[-_.]?reply|do[-_.]?not[-_.]?reply|donotreply|notifications?|"
                          r"notify|alerts?|ne[-_.]?pas[-_.]?repondre|mailer[-_.]?daemon|postmaster)",
                          re.I)


def _h(headers: Dict[str, str], name: str) -> str:
    return (headers.get(name.lower()) or "").strip()


def addr_of(v: str) -> str:
    m = re.search(r"<([^>]+)>", v or "")
    a = (m.group(1) if m else (v or "")).strip().strip('"').lower()
    return a.split()[0] if a else ""


def auth_fail(headers: Dict[str, str]) -> bool:
    """SPF e DKIM entrambi falliti, oppure DMARC fallito, secondo il server che
    ha ricevuto la mail (Authentication-Results)."""
    ar = _h(headers, "Authentication-Results").lower()
    if not ar:
        return False
    if re.search(r"\bdmarc=fail\b", ar):
        return True
    return bool(re.search(r"\bspf=(?:fail|softfail)\b", ar) and re.search(r"\bdkim=(?:fail|none)\b", ar))


def spam_flag(headers: Dict[str, str]) -> bool:
    return (_h(headers, "X-Spam-Flag").upper().startswith("YES")
            or _h(headers, "X-Spam-Status").lower().startswith("yes"))


def is_list(headers: Dict[str, str]) -> bool:
    prec = _h(headers, "Precedence").lower()
    return bool(_h(headers, "List-Unsubscribe") or _h(headers, "List-Id")
                or prec in ("bulk", "list", "junk"))


def automated_reason(headers: Dict[str, str], own: Tuple[str, ...] = ()) -> Optional[str]:
    """Motivo per NON rispondere automaticamente, o None. Ordine: anti-loop
    prima di tutto (noi stessi, risposte automatiche), poi liste e spam."""
    frm = addr_of(_h(headers, "From"))
    rto = addr_of(_h(headers, "Reply-To"))
    if not frm or "@" not in frm:
        return "mittente mancante"
    if frm in own or (rto and rto in own):
        return "mandata da una nostra casella"
    auto = _h(headers, "Auto-Submitted").lower()
    if auto and auto != "no":
        return "risposta automatica (Auto-Submitted)"
    if _h(headers, "X-Auto-Response-Suppress"):
        return "chiede di non rispondere (X-Auto-Response-Suppress)"
    if _h(headers, "Return-Path") == "<>":
        # Return-Path vuoto = rimbalzo/notifica di consegna (RFC 5321). Assente
        # del tutto non e' un indizio.
        return "rimbalzo (Return-Path vuoto)"
    ct = _h(headers, "Content-Type").lower()
    if "multipart/report" in ct or "delivery-status" in ct:
        return "rapporto di consegna"
    if is_list(headers):
        return "lista o newsletter"
    local = frm.split("@")[0]
    if _AUTOMATED_LOCAL.match(local):
        return "indirizzo automatico"
    if spam_flag(headers) or auth_fail(headers):
        return "probabile spam"
    return None


def heuristic_category(headers: Dict[str, str], *, known_sender: bool = False,
                       folder: str = "INBOX") -> Tuple[Optional[str], str]:
    """(categoria, motivo) dalle sole intestazioni; categoria None = decide l'LLM."""
    if "junk" in folder.lower() or "spam" in folder.lower():
        return "spam", "cartella spam"
    if spam_flag(headers):
        return "spam", "segnato dal filtro antispam"
    if auth_fail(headers) and not known_sender:
        return "spam", "SPF/DKIM/DMARC falliti"
    frm = addr_of(_h(headers, "From"))
    local = frm.split("@")[0] if "@" in frm else frm
    auto = _h(headers, "Auto-Submitted").lower()
    if auto and auto != "no":
        return "notification", "generata automaticamente"
    if is_list(headers) and not known_sender:
        return "newsletter", "lista/disiscrizione"
    if _NOTIF_LOCAL.match(local):
        return "notification", "mittente automatico"
    if known_sender:
        return "personal", "mittente in rubrica"
    return None, ""


# ── serrature dell'invio ────────────────────────────────────────────────────

# Ordine ESPLICITO di inviare nel messaggio dell'utente di QUESTO turno.
SEND_ORDER = re.compile(
    r"(?<![a-zà-ù])(?:invia|inviala|invialo|inviagli|inviale|manda|mandala|mandalo|mandagli|"
    r"mandale|spedisci|spediscila|rispondi|rispondigli|rispondile|scrivi|scrivigli|scrivile|"
    r"inoltra|inoltrala|send|reply|envoie|envoyer|réponds|repond|répondre|écris)", re.I)

# Conferma nel turno SUCCESSIVO alla bozza: deve cominciare con un si'.
CONFIRM = re.compile(
    r"^\s*(?:s[iì]+|ok(?:ay)?|va bene|conferm\w*|invia\w*|manda\w*|procedi|vai|certo|esatto|"
    r"yes|oui|d'accord|go)\b", re.I)
NEGATION = re.compile(r"(?<![a-zà-ù])(?:no|non|annulla|aspetta|ferma|stop|cambia|modifica|"
                      r"correggi|lascia perdere|non inviare|pas|attends|annule)(?![a-zà-ù])", re.I)


def explicit_send_order(user_text: str) -> bool:
    return bool(SEND_ORDER.search(user_text or ""))


def is_confirmation(user_text: str) -> bool:
    t = (user_text or "").strip()
    return bool(t) and len(t) <= 120 and bool(CONFIRM.match(t)) and not NEGATION.search(t)
