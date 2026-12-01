# SPDX-License-Identifier: AGPL-3.0-only
"""The event funnel's classification layer (SPEC §226): pure functions, no I/O,
no model, no clock. Stage 0 stays in `rules.py` (header evidence, owner lists);
this module adds on top of it the SENDER CLASS (a coarse label, never the
address) and, from phase 2, the promotion path.

Everything a decision produces is a class id or a number, never text taken
from a message: that is what lets the audit trail, the shadow counters and the
golden set exist without keeping any mail content.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .. import mail_rules
from . import rules

# stage-0 verdicts (rules.py) -> funnel verdicts (design §3.2); `vip` is an
# urgent mail whose reason is the owner's list
VERDICT = {"drop": "drop", "digest": "digest", "triage": "batch", "vip": "urgent"}

SENSITIVE = ("automated-security", "automated-financial", "automated-health", "automated-travel",
             "automated-delivery")
_TOKEN = re.compile(r"[^a-z0-9]+")

# Prefixes of the words of an address (local part and domain). Generic words only:
# a class is a hint for the audit and the score, never an identity.
_CLASS_WORDS = (
    ("automated-security", ("security", "sicurezza", "securite", "fraud", "antifrod", "verify", "2fa")),
    ("automated-financial", ("banc", "bank", "banque", "card", "carta", "credit", "pay", "assicur", "insur",
                             "assuran", "financ", "invest", "broker", "mutuo", "loan", "fisc", "impot", "pension")),
    ("automated-health", ("clinic", "medic", "health", "salut", "sanit", "ospedal", "hospital", "hopital",
                          "pharma", "farmac", "dent", "doctor", "dottor")),
    ("automated-travel", ("airline", "airway", "aere", "volo", "flight", "travel", "viagg", "voyage", "train",
                          "trenit", "sncf", "rail", "hotel", "booking")),
    ("automated-delivery", ("corrier", "courier", "colis", "parcel", "deliver", "spedizion", "shipping", "poste")),
)


def _tokens(addr: str) -> list:
    return [t for t in _TOKEN.split((addr or "").lower()) if t]


def sender_class(headers: Dict[str, str], prefs: Dict[str, Any], own: Sequence[str] = (),
                 known: bool = False) -> str:
    """vip | person | list | automated-security | -financial | -health | -travel |
    -delivery | -other | unknown. Header and list reads only (no body)."""
    frm = mail_rules.addr_of(headers.get("from") or "")
    if not frm or "@" not in frm:
        return "unknown"
    if rules._matches(frm, prefs.get("vip_senders") or []):
        return "vip"
    if known:
        return "person"
    if mail_rules.is_list(headers):
        return "list"
    auto = bool(mail_rules.automated_reason(headers, tuple(own))) or \
        (headers.get("auto-submitted") or "").strip().lower() not in ("", "no")
    if not auto:
        return "unknown"
    toks = _tokens(frm)
    for cls, words in _CLASS_WORDS:
        if any(t.startswith(w) for t in toks for w in words):
            return cls
    return "automated-other"


# ── stage 0b: the promotion lexicon (SPEC §226.8) ───────────────────────────
# Time-critical phrases, Italian / English / French. A class is a weight in
# [1, 4]; a match yields the CLASS ID only, never the matched text. No class is
# the bare word «urgent»/«urgente»/«urgence»: that word is the one an attacker
# types, and the dataset's phishing look-alikes are made of it.
_W = r"(?<![a-z0-9])"
_E = r"(?![a-z0-9])"
LEXICON: Dict[str, Tuple[int, "re.Pattern[str]"]] = {k: (w, re.compile(rx, re.I)) for k, (w, rx) in {
    "emergency": (4, _W + r"(?:ospedale|pronto soccorso|ambulanza|febbre alta|infarto|ricoverat\w+|hospital|"
                  r"emergency room|ambulance|heart attack|urgences|h[oô]pital|gas leak|fuga di gas|perdita di gas|"
                  r"fuite de gaz|incendio|fire alarm|chius[oa] fuori|front door (?:is )?wide open|(?:at|to) the er|"
                  r"portato in ospedale|acqua che esce|water leak)" + _E),
    "fraud": (3, _W + r"(?:operazione sospetta|pagamento sospetto|accesso non riconosciuto|accesso anomalo|"
              r"suspicious (?:activity|transaction|payment)|unusual sign-?in|unrecogni[sz]ed (?:sign-?in|device|login)|"
              r"unauthori[sz]ed|activit[eé] suspecte|connexion inhabituelle|transaction suspecte)" + _E),
    "blocked": (3, _W + r"(?:bloccat[oaie]|sospes[oa]|sospeso|congelat[oaie]|blocked|suspended|frozen|"
                r"bloqu[eé]e?s?|suspendu\w*|gel[eé]e?s?)" + _E),
    "cancelled": (3, _W + r"(?:cancellat[oaie]|annullat[oaie]|annullare|cancell(?:ed|ation)|canceled|annul[eé]e?s?|"
                  r"supprim[eé]e?s?|annulation)" + _E),
    "deadline": (3, _W + r"(?:entro (?:oggi|stasera|le \d|\d+ (?:minut\w*|or[ae]))|in giornata|oggi stesso|"
                 r"(?:within|in) (?:the (?:next )?)?(?:\d+ )?(?:minutes?|hours?)|within the hour|"
                 r"(?:by|before) \d{1,2}(?::\d\d)? ?(?:am|pm)|before (?:noon|midnight)|by (?:noon|tonight)|"
                 r"avant \d{1,2} ?h|avant ce soir|dans l'heure|aujourd'hui avant|prima delle \d{1,2}(?:[:.]\d\d)?(?! ?(?:giorni|settimane|mesi|anni))|"
                 r"before \d{1,2}(?::\d\d| ?h)|entro mezzogiorno)" + _E),
    "expires_today": (3, _W + r"(?:scade oggi|scadenza oggi|scade domani|scade stasera|expires? (?:today|tomorrow|tonight)|"
                      r"expire aujourd|expire demain|ends tonight|termina oggi|due today|scade alle? \d)" + _E),
    "call_now": (2, _W + r"(?:chiamami|richiamami|ci richiami|richiamare in giornata|call me|please call|call us|"
                 r"call when you see|rappelle-?moi|rappelez-?nous|appelle-?moi)" + _E),
    "needed_now": (2, _W + r"(?:subito|appena puoi|appena vedi|asap|right away|immediately|as soon as possible|"
                   r"tout de suite|imm[eé]diatement|d[eè]s que possible|i need you now|prima possibile)" + _E),
}.items()}
LEXICON_CLASSES = tuple(LEXICON)
_ZERO = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2060\ufeff\u00ad"), None)
SCAN_CHARS = 600


def normalise(text: str) -> str:
    """NFKC, zero-width and soft-hyphen characters out, HTML tags out, lower
    case, one space: what the lexicon reads (a hidden character cannot split a
    phrase, and the text itself is never stored)."""
    t = unicodedata.normalize("NFKC", text or "").translate(_ZERO)
    t = re.sub(r"<[^>]{0,200}>", " ", t)
    return " ".join(t.lower().split())


def lexicon_hits(subject: str, body: str) -> List[str]:
    """The lexicon classes found in the subject and the first characters of the body."""
    t = normalise(f"{subject}\n{(body or '')[:SCAN_CHARS * 2]}")[:SCAN_CHARS + 200]
    return [k for k, (_, rx) in LEXICON.items() if rx.search(t)]


def auth_pass(headers: Dict[str, str]) -> bool:
    """The receiving server saw DKIM or DMARC pass (Authentication-Results)."""
    ar = (headers.get("authentication-results") or "").lower()
    return bool(re.search(r"\b(?:dkim|dmarc)=pass\b", ar))


def domain_class(addr: str) -> Optional[str]:
    """security|financial|health|travel|delivery from the words of the address, or None."""
    toks = _tokens(addr)
    for cls, words in _CLASS_WORDS:
        if any(t.startswith(w) for t in toks for w in words):
            return cls.split("-", 1)[1]
    return None


STRONG = 3                       # lexicon weight needed BY ITSELF for urgent (one strong class, or two weak)
DEFAULT_T_PROMOTE = 0.75
DEFAULT_T_BATCH = 0.5
RANK = {"drop": 0, "digest": 1, "batch": 2, "urgent": 3}


def score_of(hits: Sequence[str], bonus: int) -> float:
    """Explainable and additive: the weights of the classes found plus 1 for a
    trusted sender, over 4, capped at 1."""
    if not hits:
        return 0.0
    return round(min(1.0, (sum(LEXICON[h][0] for h in hits) + bonus) / 4.0), 2)


def promote(cur: str, hits: Sequence[str], trusted: bool, derived: bool, t_promote: float,
            t_batch: float) -> Tuple[str, float, bool]:
    """The whole promotion decision, pure: `(verdict, score, fast)` from the
    current verdict, the lexicon classes found and two facts about the sender.
    Shared by the live path and the offline threshold evaluation (§226.14), so
    the two can never disagree."""
    score = score_of(hits, 1 if trusted else 0)
    strong = sum(LEXICON[h][0] for h in hits) >= STRONG        # the trust bonus never makes a weak hit urgent
    new = cur
    if hits and cur in ("digest", "batch"):
        if trusted and strong and score >= t_promote:
            new = "urgent"
        elif cur == "digest" and score >= t_batch:
            new = "batch"
    fast = bool(new == "batch" and hits and derived and not trusted and strong and score >= t_promote)
    return new, score, fast


def classify_mail(headers: Dict[str, str], prefs: Dict[str, Any], own: Sequence[str] = (),
                  folder: str = "INBOX", known: bool = False, body: str = "",
                  promotion: bool = False) -> Dict[str, Any]:
    """Stage 0 plus the sender class and, with `promotion`, stage 0b. `known`
    = the sender is one of the person's contacts. Returns class ids and numbers
    only (see the module doc). Promotion only RAISES (digest -> batch -> urgent),
    never touches a drop, and a promotion to urgent needs a TRUSTED sender: a
    VIP, a contact, or a sender the owner listed in `sensitive_senders`. A
    sender class derived from the words of an address (a «bank» domain) is
    attacker-controlled, and a look-alike domain passes its OWN DKIM: so class
    plus an authentication pass only earns a FAST batch (`fast`: the model reads
    it in minutes, not hours, and may still call it unimportant), never urgent."""
    v0, rule, sev = rules.mail(headers, prefs, own, folder, known_sender=known)
    frm = mail_rules.addr_of(headers.get("from") or "")
    sc = sender_class(headers, prefs, own, known)
    out = {"verdict": VERDICT[v0], "stage0": v0, "rule": rule, "severity": sev, "sender_class": sc,
           "lex": [], "score": 0.0, "promoted_from": "",
           "why": {"s0": v0, "rule": rule[:80], "sc": sc, "known": bool(known)}}
    hits = lexicon_hits(headers.get("subject") or "", body) if v0 != "drop" else []
    dom = domain_class(frm)
    listed = bool(frm) and rules._matches(frm, prefs.get("sensitive_senders") or [])
    trusted = sc in ("vip", "person") or listed
    derived = dom is not None and auth_pass(headers)       # words in the address + a DKIM/DMARC pass
    tp = float(prefs.get("t_promote", DEFAULT_T_PROMOTE))
    tb = float(prefs.get("t_batch", DEFAULT_T_BATCH))
    cur = out["verdict"]
    # the features are always computed (an owner's label on any event then makes a usable golden record);
    # the verdict changes only with `promotion`
    new, score, fast = promote(cur, hits, trusted, derived, tp, tb) if promotion and v0 != "drop" else (cur, score_of(hits, 1 if trusted else 0), False)
    out["fast"] = fast
    if RANK[new] > RANK[cur]:
        out["promoted_from"] = cur
        out["verdict"] = new
        out["rule"] = {"urgent": "promossa a urgente", "batch": "promossa all'analisi"}[new] + \
            f" ({', '.join(hits)}; punteggio {score})"
    out["lex"], out["score"] = hits, score
    out["why"].update({"lex": hits, "score": score, "dom": dom, "trusted": trusted,
                       "derived": bool(derived), "fast": out["fast"], "up": out["promoted_from"],
                       "t": [tp, tb]})
    return out


def verdict_of_document(doc: Dict[str, Any]) -> Dict[str, Any]:
    v, rule, sev = rules.document(doc)
    return {"verdict": "drop" if v == "drop" else "batch", "stage0": v, "rule": rule, "severity": sev,
            "sender_class": "document", "why": {"s0": v, "rule": rule[:80], "sc": "document"}}


# ── the audit line (SPEC §226.12) ───────────────────────────────────────────

_SC_IT = {"vip": "mittente importante (VIP)", "person": "contatto in rubrica", "list": "lista o newsletter",
          "automated-security": "mittente automatico (sicurezza)", "automated-financial": "mittente automatico (banca o pagamenti)",
          "automated-health": "mittente automatico (salute)", "automated-travel": "mittente automatico (viaggi)",
          "automated-delivery": "mittente automatico (consegne)", "automated-other": "mittente automatico",
          "unknown": "mittente sconosciuto", "document": "documento"}
_LEX_IT = {"emergency": "emergenza", "fraud": "operazione sospetta", "blocked": "bloccato o sospeso",
           "cancelled": "annullato", "deadline": "scadenza ravvicinata", "expires_today": "scade a breve",
           "call_now": "richiesta di richiamare", "needed_now": "richiesta immediata"}
_V_IT = {"drop": "scartata", "digest": "nel riepilogo", "batch": "da analizzare", "urgent": "urgente"}
WHY_KEYS = ("s0", "sc", "known", "lex", "score", "dom", "trusted", "derived", "fast", "up", "t", "storm")


def public_why(why: Any) -> Dict[str, Any]:
    """Only the audit keys, only class ids and numbers (the row never holds more)."""
    if not isinstance(why, dict):
        return {}
    out: Dict[str, Any] = {}
    for k in WHY_KEYS:
        v = why.get(k)
        if isinstance(v, (str, int, float, bool)) or (isinstance(v, list) and all(isinstance(x, (str, int, float)) for x in v)):
            out[k] = v
    return out


def why_text(ev: Dict[str, Any]) -> str:
    """«Perché?» in one Italian line from the stored audit fields, e.g.
    «mittente automatico (viaggi); frasi: annullato; promossa da riepilogo a urgente (punteggio 1.0, soglia 0.75)»."""
    w = public_why(ev.get("why"))
    if not w:
        return str(ev.get("rule") or "")
    parts = [_SC_IT.get(w.get("sc") or ev.get("sender_class") or "", "")]
    if w.get("lex"):
        parts.append("frasi: " + ", ".join(_LEX_IT.get(x, str(x)) for x in w["lex"]))
    if w.get("up"):
        t = w.get("t") or [None, None]
        thr = t[0] if ev.get("verdict") == "urgent" else t[1]
        parts.append(f"promossa da «{_V_IT.get(w['up'], w['up'])}» a «{_V_IT.get(ev.get('verdict') or '', '')}»"
                     f" (punteggio {w.get('score')}" + (f", soglia {thr}" if thr is not None else "") + ")"
                     + (", analisi rapida" if w.get("fast") else ""))
    else:
        parts.append(str(ev.get("rule") or ""))
    if w.get("storm"):
        parts.append("troppi urgenti in un'ora: raccolta nel riepilogo")
    return "; ".join(x for x in parts if x)


def features(why: Any) -> Dict[str, Any]:
    """What a golden-set record keeps of an event: class ids and flags, never text."""
    w = public_why(why)
    return {"s0": w.get("s0") or "triage", "lex": list(w.get("lex") or []), "trusted": bool(w.get("trusted")),
            "derived": bool(w.get("derived"))}
