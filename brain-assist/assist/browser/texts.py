"""Strings a PERSON reads (approval cards, notifications, outcomes) for the
browser (SPEC §157). Language as `user_texts`: `ASSIST_LANG`, then
`CHAT_HISTORY_LANG`, default `it`. What the MODEL reads is English, in tools.py."""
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
    "cat_visual": {"it": "agire su {host} su qualcosa che ERI non riesce a identificare con certezza",
                   "en": "act on {host} on something ERI cannot identify with certainty",
                   "fr": "agir sur {host} sur quelque chose qu'ERI ne peut pas identifier avec certitude"},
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
    "act_visual_none": {"it": "Passare il browser a te: ERI non capisce cosa c'è nel punto che ha indicato",
                        "en": "Hand the browser to you: ERI cannot tell what is at the spot it pointed at",
                        "fr": "Vous passer le navigateur : ERI ne comprend pas ce qu'il y a à l'endroit visé"},
    "act_open": {"it": "Aprire {url}", "en": "Open {url}", "fr": "Ouvrir {url}"},
    "remember": {"it": "Consenti su {host} per questa sessione", "en": "Allow on {host} for this session",
                 "fr": "Autoriser sur {host} pour cette session"},
    "remember_all": {"it": "Consenti per questa sessione", "en": "Allow for this session",
                     "fr": "Autoriser pour cette session"},
    "done": {"it": "Fatto: {label}", "en": "Done: {label}", "fr": "Fait : {label}"},
    "failed": {"it": "Non riuscito: {label}", "en": "Failed: {label}", "fr": "Échec : {label}"},
    "gone": {"it": "la sessione del browser è stata chiusa: non è stato eseguito nulla",
             "en": "the browser session was closed: nothing was done",
             "fr": "la session du navigateur a été fermée : rien n'a été fait"},
}


def t(key: str, **kw) -> str:
    d = TEXTS[key]
    return d.get(lang(), d["en"]).format(**kw)
