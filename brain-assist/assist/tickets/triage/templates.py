# SPDX-License-Identifier: MPL-2.0
"""The public replies (SPEC §1002.4). The model never writes one: it picks a template id and, at most, a summary that
passed ``sanitize``. English by default; Italian or French when the reporter's text is clearly in that language.

``render`` is deterministic, so the sender can rebuild the body from the stored template id and parameters and compare."""
from __future__ import annotations

import re
from typing import Any, Dict, List, Mapping, Optional

TEMPLATES = ("reproduced", "need_info", "precheck")
LANGS = ("en", "it", "fr")

_SIGN = {
    "en": "{name}, an AI assistant working for this project's maintainer (automated reply)",
    "it": "{name}, un assistente AI che lavora per il maintainer del progetto (risposta automatica)",
    "fr": "{name}, un assistant IA qui travaille pour le mainteneur du projet (réponse automatique)",
}
_HEAD = {
    "reproduced": {
        "en": "Thanks for the report. I was able to reproduce this, so a fix will be worked on.",
        "it": "Grazie per la segnalazione. Sono riuscito a riprodurre il problema, quindi si lavorerà a una correzione.",
        "fr": "Merci pour le signalement. J'ai pu reproduire le problème, une correction va donc être étudiée.",
    },
    # nothing was run: the report itself lacks the basics, so this is a request, never a claim about a reproduction
    "precheck": {
        "en": "Thanks for the report. Before anyone tries to reproduce this, some basic information is missing.",
        "it": "Grazie per la segnalazione. Prima di provare a riprodurre il problema mancano alcune informazioni di base.",
        "fr": "Merci pour le signalement. Avant de tenter de reproduire le problème, il manque quelques informations de base.",
    },
    "need_info": {
        "en": "Thanks for the report. I could not reproduce this yet.",
        "it": "Grazie per la segnalazione. Non sono ancora riuscito a riprodurre il problema.",
        "fr": "Merci pour le signalement. Je n'ai pas encore pu reproduire le problème.",
    },
}
_ASK = {"en": "To investigate further, could you add:", "it": "Per approfondire, puoi aggiungere:",
        "fr": "Pour approfondir, pouvez-vous ajouter :"}
_Q = {
    "version": {"en": "the version or commit you are using", "it": "la versione o il commit che usi",
                "fr": "la version ou le commit que vous utilisez"},
    "steps": {"en": "the exact steps to reproduce it", "it": "i passaggi esatti per riprodurlo",
              "fr": "les étapes exactes pour le reproduire"},
    "expected_actual": {"en": "what you expected to happen and what happened instead",
                        "it": "cosa ti aspettavi e cosa è successo invece",
                        "fr": "ce que vous attendiez et ce qui s'est passé à la place"},
    "logs": {"en": "relevant logs or output (please remove any secrets first)",
             "it": "i log o l'output rilevanti (togli prima eventuali segreti)",
             "fr": "les journaux ou la sortie pertinents (retirez d'abord les secrets)"},
    "environment": {"en": "your environment (operating system, runtime versions)",
                    "it": "il tuo ambiente (sistema operativo, versioni)",
                    "fr": "votre environnement (système, versions)"},
}
_NAME_OK = re.compile(r"[^\W_](?:[\w' ’-]{0,22}[^\W_])?", re.U)

_STOP = {
    "it": {"il", "che", "non", "per", "con", "una", "sono", "della", "quando", "anche", "come", "questo", "funziona", "errore",
           "dopo", "dove", "perché", "gli", "nel", "alla", "più"},
    "fr": {"le", "les", "des", "une", "est", "pas", "pour", "avec", "dans", "quand", "aussi", "comme", "cela", "erreur",
           "après", "mais", "sur", "qui", "fonctionne", "plus"},
    "en": {"the", "and", "not", "for", "with", "when", "this", "that", "was", "are", "error", "after", "but", "does",
           "should", "have", "from", "it"},
}


def detect_lang(text: str) -> str:
    """it / fr when clearly in that language, else en."""
    words = re.findall(r"[^\W\d_]+", (text or "").lower())[:600]
    score = {k: sum(1 for w in words if w in v) for k, v in _STOP.items()}
    best = max(("it", "fr"), key=lambda k: score[k])
    return best if score[best] >= 3 and score[best] > score["en"] else "en"


def clean_name(name: Any) -> str:
    """The assistant's name as it may appear in the signature: letters, digits, space, hyphen, apostrophe; 1-24 chars."""
    s = " ".join(str(name or "").split())
    return s if _NAME_OK.fullmatch(s) and len(s) <= 24 else "ERI"  # speaker-name:allow (fallback when the name is unusable)


def questions_for(template: str, ids: List[str]) -> List[str]:
    return [q for q in dict.fromkeys(ids) if q in _Q][:5] if template in ("need_info", "precheck") else []


def render(template: str, lang: str, params: Mapping[str, Any]) -> Optional[str]:
    """The body, or None for an unknown template / a need_info without questions. `params`: name, summary (optional,
    already filtered), questions (ids)."""
    if template not in TEMPLATES:
        return None
    lg = lang if lang in LANGS else "en"
    parts = [_HEAD[template][lg]]
    summary = str(params.get("summary") or "").strip()
    if summary:
        parts.append(summary)
    if template in ("need_info", "precheck"):
        qs = questions_for(template, list(params.get("questions") or []))
        if not qs:
            return None
        parts.append(_ASK[lg] + "\n" + "\n".join(f"- {_Q[q][lg]}" for q in qs))
    parts.append("— " + _SIGN[lg].format(name=clean_name(params.get("name"))))
    return "\n\n".join(parts)
