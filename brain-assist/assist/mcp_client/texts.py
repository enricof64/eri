# SPDX-License-Identifier: AGPL-3.0-only
"""User-facing strings of the MCP client (notifications, approval texts).

Language: `ASSIST_LANG`, falling back to `CHAT_HISTORY_LANG`, default `en` (set `ASSIST_LANG=it` for Italian).
Strings for the MODEL are English (the model answers in the user's language
anyway); strings a PERSON reads are translated here.
"""
from __future__ import annotations

import os

from ..lang import default_lang

TEXTS = {
    "approval_label": {"it": "usare «{tool}» su {server}", "en": "use «{tool}» on {server}",
                       "fr": "utiliser «{tool}» sur {server}"},
    "approval_title": {"it": "{assistant} vuole {label}", "en": "{assistant} wants to {label}",
                       "fr": "{assistant} veut {label}"},
    # body without parameters (never a raw «{}»), and with one line per parameter
    "approval_body": {"it": "Strumento esterno che può modificare dati. Scade fra {mins} min. "
                            "Se non l'hai chiesto tu, nega.",
                      "en": "An external tool that can change data. Expires in {mins} min. "
                            "If you did not ask for it, deny.",
                      "fr": "Outil externe qui peut modifier des données. Expire dans {mins} min. "
                            "Si ce n'est pas vous, refusez."},
    "approval_body_params": {"it": "{params}\nScade fra {mins} min. Se non l'hai chiesto tu, nega.",
                             "en": "{params}\nExpires in {mins} min. If you did not ask for it, deny.",
                             "fr": "{params}\nExpire dans {mins} min. Si ce n'est pas vous, refusez."},
    # the notification of a request (action_text): who asks, what happens, where
    "approval_title_short": {"it": "{assistant} chiede conferma", "en": "{assistant} asks to confirm",
                             "fr": "{assistant} demande confirmation"},
    "approval_body_summary": {"it": "{summary}\n{server} · scade fra {mins} min. Se non l'hai chiesto tu, nega.",
                              "en": "{summary}\n{server} · expires in {mins} min. If you did not ask for it, deny.",
                              "fr": "{summary}\n{server} · expire dans {mins} min. Si ce n'est pas vous, refusez."},
    # §394: the preview did not name its target; shown before the generic tool label
    "approval_unnamed": {"it": "Bersaglio non indicato dall'anteprima, controlla i parametri: {label}",
                         "en": "The preview did not name the target, check the parameters: {label}",
                         "fr": "L'aperçu ne nomme pas la cible, vérifiez les paramètres : {label}"},
    "done": {"it": "Fatto: {label}", "en": "Done: {label}", "fr": "Fait : {label}"},
    "failed": {"it": "Non riuscito: {label}", "en": "Failed: {label}", "fr": "Échec : {label}"},
    # SPEC §420: the outcome check found that the server acted on something else than what was approved
    "outcome_mismatch": {"it": "Controlla: hai approvato «{expected}», il server ha agito su «{found}»",
                         "en": "Check this: you approved «{expected}», the server acted on «{found}»",
                         "fr": "À vérifier : vous avez approuvé «{expected}», le serveur a agi sur «{found}»"},
    "unavailable": {"it": "lo strumento non è più disponibile: nulla eseguito",
                    "en": "the tool is no longer available: nothing was executed",
                    "fr": "l'outil n'est plus disponible : rien n'a été exécuté"},
}


def lang() -> str:
    v = default_lang()
    return v if v in ("it", "en", "fr") else "en"


def t(key: str, **kw) -> str:
    d = TEXTS[key]
    return d.get(lang(), d["en"]).format(**kw)
