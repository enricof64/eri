# SPDX-License-Identifier: AGPL-3.0-only
"""User-facing strings of the scheduled tasks (project name, notifications).
Language as for the MCP texts: `ASSIST_LANG`, then `CHAT_HISTORY_LANG`, default `en` (set `ASSIST_LANG=it` for Italian)."""
from __future__ import annotations

import os

from ..lang import default_lang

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
    # SPEC §424
    "check_failed": {"it": "non ho potuto controllare ({what}): lettura fallita",
                     "en": "could not check ({what}): the read failed",
                     "fr": "contrôle impossible ({what}) : la lecture a échoué"},
    "answer_unreadable": {"it": "risposta del modello non leggibile: non pubblicata",
                          "en": "the model's answer was not readable: not posted",
                          "fr": "réponse du modèle illisible : non publiée"},
    "cap_title": {"it": "Molte attività automatiche oggi", "en": "Many unattended runs today",
                  "fr": "Beaucoup d'exécutions automatiques aujourd'hui"},
    "cap_body": {"it": "Oggi sono partite {n} esecuzioni automatiche (soglia {cap}). Non le fermo: controlla le attività pianificate.",
                 "en": "{n} unattended runs started today (threshold {cap}). Nothing is stopped: review your scheduled tasks.",
                 "fr": "{n} exécutions automatiques aujourd'hui (seuil {cap}). Rien n'est arrêté : vérifiez vos tâches planifiées."},
}


def lang() -> str:
    v = default_lang()
    return v if v in ("it", "en", "fr") else "en"


def t(key: str, **kw) -> str:
    d = TEXTS[key]
    return d.get(lang(), d["en"]).format(**kw)
