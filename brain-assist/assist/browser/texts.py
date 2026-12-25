# SPDX-License-Identifier: MPL-2.0
"""Strings a PERSON reads (approval cards, notifications, outcomes) for the
browser (SPEC §157). Language as `user_texts`: `ASSIST_LANG`, then
`CHAT_HISTORY_LANG`, default `en` (set `ASSIST_LANG=it` for Italian). What the MODEL reads is English, in tools.py."""
from __future__ import annotations

from ..user_texts import lang

TEXTS = {
    # «ERI Browser vuole: pagare su shop.example» — the label of the request
    "cat_payment": {"it": "pagare o ordinare su {host}", "en": "pay or place an order on {host}",
                    "fr": "payer ou commander sur {host}"},
    "cat_delete": {"it": "eliminare qualcosa su {host}", "en": "delete something on {host}",
                   "fr": "supprimer quelque chose sur {host}"},
    "cat_send": {"it": "inviare o confermare su {host}", "en": "send or confirm on {host}",
                 "fr": "envoyer ou confirmer sur {host}"},
    "cat_submit": {"it": "inviare un modulo su {host}", "en": "submit a form on {host}",
                   "fr": "envoyer un formulaire sur {host}"},
    "cat_legal": {"it": "accettare termini o condizioni su {host}", "en": "accept terms on {host}",
                  "fr": "accepter des conditions sur {host}"},
    "cat_settings": {"it": "cambiare impostazioni dell'account su {host}",
                     "en": "change account settings on {host}",
                     "fr": "modifier les réglages du compte sur {host}"},
    "cat_credentials": {"it": "usare il tuo accesso salvato su {host}",
                        "en": "use your saved login on {host}",
                        "fr": "utiliser votre connexion enregistrée sur {host}"},
    "cat_exfil": {"it": "mandare dati a {host} dopo aver letto dati privati",
                  "en": "send data to {host} after reading private data",
                  "fr": "envoyer des données à {host} après avoir lu des données privées"},
    "cat_visual": {"it": "agire su {host} su qualcosa che {who} non riesce a identificare con certezza",
                   "en": "act on {host} on something {who} cannot identify with certainty",
                   "fr": "agir sur {host} sur quelque chose que {who} ne peut pas identifier avec certitude"},
    "title": {"it": "{agent} chiede conferma", "en": "{agent} asks to confirm",
              "fr": "{agent} demande confirmation"},
    "body": {"it": "{what}\n{action}\nApri la richiesta per vedere la pagina. Scade fra {mins} min; se non "
                   "l'hai chiesto tu, nega.",
             "en": "{what}\n{action}\nOpen the request to see the page. Expires in {mins} min; if you did not "
                   "ask for it, deny.",
             "fr": "{what}\n{action}\nOuvrez la demande pour voir la page. Expire dans {mins} min ; si ce "
                   "n'est pas vous, refusez."},
    "act_click": {"it": "Clic su «{name}»", "en": "Click «{name}»", "fr": "Clic sur « {name} »"},
    "act_type": {"it": "Scrivere in «{name}»: «{text}»", "en": "Type into «{name}»: «{text}»",
                 "fr": "Écrire dans « {name} » : « {text} »"},
    "act_submit": {"it": "Scrivere in «{name}» e premere Invio", "en": "Type into «{name}» and press Enter",
                   "fr": "Écrire dans « {name} » et valider"},
    "act_visual": {"it": "Clic «a vista» su un elemento non ispezionabile o senza nome",
                   "en": "Click by sight on an element that cannot be inspected or has no name",
                   "fr": "Clic « à vue » sur un élément non inspectable ou sans nom"},
    "act_visual_none": {"it": "Passare il browser a te: {who} non capisce cosa c'è nel punto che ha indicato",
                        "en": "Hand the browser to you: {who} cannot tell what is at the spot it pointed at",
                        "fr": "Vous passer le navigateur : {who} ne comprend pas ce qu'il y a à l'endroit visé"},
    "shot_title": {"it": "Schermata di {host}", "en": "Screenshot of {host}", "fr": "Capture de {host}"},
    "shot_cap": {"it": "Schermata del browser di {who}, non verificata: mostra ciò che la pagina mostrava in quel momento.",
                 "en": "Screenshot of {who}'s browser: it shows what the page displayed at that moment.",
                 "fr": "Capture du navigateur de {who} : elle montre ce que la page affichait à ce moment."},
    "act_open": {"it": "Aprire {url}", "en": "Open {url}", "fr": "Ouvrir {url}"},
    "remember": {"it": "Consenti su {host} per questa sessione", "en": "Allow on {host} for this session",
                 "fr": "Autoriser sur {host} pour cette session"},
    "remember_all": {"it": "Consenti per questa sessione", "en": "Allow for this session",
                     "fr": "Autoriser pour cette session"},
    "done": {"it": "Fatto: {label}", "en": "Done: {label}", "fr": "Fait : {label}"},
    "failed": {"it": "Non riuscito: {label}", "en": "Failed: {label}", "fr": "Échec : {label}"},
    # credential hand-off (SPEC §232): fixed strings, never an item, a user name or a value
    "cred_title": {"it": "{agent} chiede di sbloccare un accesso", "en": "{agent} asks to unlock a login",
                   "fr": "{agent} demande de déverrouiller une connexion"},
    "cred_body": {"it": "Sito: {origin}\nApri la richiesta sul telefono e sblocca con la tua impronta o il PIN: "
                        "la scelta dell'accesso e la password restano sul telefono. Scade fra {mins} min; "
                        "se non l'hai chiesto tu, nega.",
                  "en": "Site: {origin}\nOpen the request on your phone and unlock with your fingerprint or PIN: "
                        "the choice of login and the password stay on the phone. Expires in {mins} min; "
                        "if you did not ask for it, deny.",
                  "fr": "Site : {origin}\nOuvrez la demande sur le téléphone et déverrouillez : le choix de la "
                        "connexion et le mot de passe restent sur le téléphone. Expire dans {mins} min ; "
                        "si ce n'est pas vous, refusez."},
    "cred_label": {"it": "usare un accesso su {origin}", "en": "use a login on {origin}",
                   "fr": "utiliser une connexion sur {origin}"},
    "cred_logged_in": {"it": "Accesso riuscito su {origin}", "en": "Signed in on {origin}",
                       "fr": "Connecté sur {origin}"},
    "cred_needs_2fa": {"it": "Il sito chiede un altro passaggio ({origin})",
                       "en": "The site asks for a further step ({origin})",
                       "fr": "Le site demande une étape de plus ({origin})"},
    "cred_failed": {"it": "Accesso non riuscito su {origin}", "en": "Could not sign in on {origin}",
                    "fr": "Connexion impossible sur {origin}"},
    "cred_blocked_origin": {"it": "Bloccato: la pagina non è il sito atteso ({origin})",
                            "en": "Blocked: the page is not the expected site ({origin})",
                            "fr": "Bloqué : la page n'est pas le site attendu ({origin})"},
    "gone": {"it": "la sessione del browser è stata chiusa: non è stato eseguito nulla",
             "en": "the browser session was closed: nothing was done",
             "fr": "la session du navigateur a été fermée : rien n'a été fait"},
}


def t(key: str, **kw) -> str:
    d = TEXTS[key]
    return d.get(lang(), d["en"]).format(**kw)
