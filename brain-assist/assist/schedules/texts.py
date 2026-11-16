"""User-facing strings of the scheduled tasks (project name, notifications).
Language as for the MCP texts: `ASSIST_LANG`, then `CHAT_HISTORY_LANG`, default `it`."""
from __future__ import annotations

import os

TEXTS = {
    "project": {"it": "Attività pianificate", "en": "Scheduled tasks", "fr": "Tâches planifiées"},
    "project_desc": {"it": "Risultati delle attività pianificate.",
                     "en": "Results of the scheduled tasks.",
                     "fr": "Résultats des tâches planifiées."},
    "failed": {"it": "Non riuscito: {name}", "en": "Failed: {name}", "fr": "Échec : {name}"},
    "failed_body": {"it": "L'attività pianificata non è andata a buon fine ({error}).",
                    "en": "The scheduled task did not complete ({error}).",
                    "fr": "La tâche planifiée n'a pas abouti ({error})."},
    "interrupted": {"it": "interrotta da un riavvio del server", "en": "interrupted by a server restart",
                    "fr": "interrompue par un redémarrage du serveur"},
    "timeout": {"it": "tempo scaduto ({s} s)", "en": "time limit reached ({s} s)",
                "fr": "délai dépassé ({s} s)"},
    "empty": {"it": "il modello non ha prodotto un resoconto", "en": "the model produced no report",
              "fr": "le modèle n'a produit aucun compte rendu"},
    "stopped": {"it": "Fermata, non è partita: {reason}.", "en": "Stopped, it did not start: {reason}.",
                "fr": "Arrêtée, elle n'a pas démarré : {reason}."},
}


def lang() -> str:
    v = (os.getenv("ASSIST_LANG") or os.getenv("CHAT_HISTORY_LANG") or "it").strip().lower()[:2]
    return v if v in ("it", "en", "fr") else "en"


def t(key: str, **kw) -> str:
    d = TEXTS[key]
    return d.get(lang(), d["en"]).format(**kw)
