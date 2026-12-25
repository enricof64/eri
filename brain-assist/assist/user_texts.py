# SPDX-License-Identifier: MPL-2.0
"""User-facing strings of the turn loop and of the converted files (SPEC §81).

Language as for the other `texts` modules: `ASSIST_LANG`, then
`CHAT_HISTORY_LANG`, default `en` (set `ASSIST_LANG=it` for Italian). These strings reach a PERSON (the end of a
turn stopped by the loop guard, the summary of a converted file shown in the
artifact panel); what the MODEL reads stays in the tool results.
"""
from __future__ import annotations

import os

from .lang import default_lang

TEXTS = {
    # SPEC §73/§200: the model exists in the registry but LiteLLM refuses it (403/404). Never the provider's JSON.
    "model_unavailable": {
        "it": "Questo modello non è abilitato per ERI in questo momento. Riprova o scegline un altro; se "  # speaker-name:allow (ERI = the installation)
              "resta così, chi gestisce ERI può controllare Impostazioni → Modelli.",
        "en": "This model is not enabled for ERI right now. Try again or pick another one; if it stays "  # speaker-name:allow (ERI = the installation)
              "like this, whoever manages ERI can check Settings → Models.",
        "fr": "Ce modèle n'est pas activé pour ERI pour le moment. Réessayez ou choisissez-en un autre ; "  # speaker-name:allow (ERI = the installation)
              "si cela persiste, la personne qui gère ERI peut vérifier Réglages → Modèles.",
    },
    # SPEC §374: OpenRouter has no endpoint for this model that satisfies the key's data policy
    "no_private_endpoint": {
        "it": "Nessun provider di questo modello rispetta la politica di zero retention: scegli un altro "
              "modello o disattiva ZDR (Impostazioni → Modelli).",
        "en": "No provider of this model meets the zero-retention policy: pick another model or turn off "
              "ZDR (Settings → Models).",
        "fr": "Aucun fournisseur de ce modèle ne respecte la politique de zéro rétention : choisissez un autre "
              "modèle ou désactivez ZDR (Réglages → Modèles).",
    },
    "no_private_endpoint_deny": {
        "it": "Nessun provider di questo modello rifiuta di conservare o addestrare sui dati: scegli un altro "
              "modello o allenta la privacy della chiave (Impostazioni → Modelli).",
        "en": "No provider of this model declines to keep or train on data: pick another model or relax the "
              "key's privacy (Settings → Models).",
        "fr": "Aucun fournisseur de ce modèle ne refuse de conserver ou d'entraîner sur les données : choisissez "
              "un autre modèle ou assouplissez la confidentialité de la clé (Réglages → Modèles).",
    },
    # N3: the answer hit the model's length limit and could not be continued
    "answer_cut": {
        "it": "(La risposta è stata interrotta perché troppo lunga: scrivi «continua» e vado avanti.)",
        "en": "(The answer was cut off because it is too long: say «continue» and I will go on.)",
        "fr": "(La réponse a été coupée car trop longue : dites « continue » et je poursuis.)",
    },
    # N13: what ends a turn that could not finish; they reached the person in Italian whatever the language
    "stopped_before": {
        "it": "Mi sono fermato prima di usare {tools}: ho raggiunto il limite di passaggi di questo turno. Scrivimi «continua» e proseguo.",
        "en": "I stopped before using {tools}: I reached the step limit of this turn. Say «continue» and I will go on.",
        "fr": "Je me suis arrêté avant d'utiliser {tools} : j'ai atteint la limite d'étapes de ce tour. Dites « continue » et je poursuis.",
    },
    "no_answer_budget": {
        "it": "Non sono riuscito a formulare una risposta: il modello ha esaurito lo spazio a disposizione mentre ragionava.",
        "en": "I could not put an answer together: the model used up its room while reasoning.",
        "fr": "Je n'ai pas pu formuler de réponse : le modèle a épuisé sa marge pendant son raisonnement.",
    },
    "gathered": {
        "it": "Risultati raccolti:", "en": "Results gathered:", "fr": "Résultats recueillis :",
    },
    "tool_ok": {"it": "ok", "en": "ok", "fr": "ok"},
    "tool_err": {"it": "errore", "en": "error", "fr": "erreur"},
    "no_answer": {
        "it": "Scusa, non sono riuscito a formulare una risposta.",
        "en": "Sorry, I could not put an answer together.",
        "fr": "Désolé, je n'ai pas pu formuler de réponse.",
    },
    "model_error": {
        "it": "Il modello non ha potuto rispondere (errore {status}). Riprova tra poco.",
        "en": "The model could not answer (error {status}). Try again in a moment.",
        "fr": "Le modèle n'a pas pu répondre (erreur {status}). Réessayez dans un instant.",
    },
    # SPEC §23 + §81: the loop guard stopped a tool. Before: «… riformula la
    # richiesta», which told the person nothing about what had gone wrong.
    "loop_head": {
        "it": "Mi sono fermato: ho chiamato «{tool}» {n} volte di seguito senza fare progressi.",
        "en": "I stopped: I called «{tool}» {n} times in a row without making progress.",
        "fr": "Je me suis arrêté : j'ai appelé « {tool} » {n} fois de suite sans progresser.",
    },
    "loop_failed": {
        "it": "L'ultimo tentativo è fallito così: {reason}",
        "en": "The last attempt failed with: {reason}",
        "fr": "La dernière tentative a échoué : {reason}",
    },
    "loop_done": {
        "it": "L'ultima chiamata era già riuscita ({reason}): il risultato dovrebbe essere qui "
              "sopra o nel pannello accanto alla chat.",
        "en": "The last call had already worked ({reason}): the result should be above or in "
              "the panel next to the chat.",
        "fr": "Le dernier appel avait déjà réussi ({reason}) : le résultat devrait être "
              "ci-dessus ou dans le panneau à côté du chat.",
    },
    "loop_hint_artifact": {
        "it": "Se volevi un file che hai allegato (anteprima o PDF), posso usarlo direttamente "
              "senza ricopiarlo: chiedimi «crea l'artifact dal file allegato» oppure «convertilo "
              "in PDF». Se sono passati più di 10 minuti dal caricamento, allegalo di nuovo.",
        "en": "If you wanted a file you attached (a preview or a PDF), I can use it directly "
              "without retyping it: ask «make an artifact from the attached file» or «convert "
              "it to PDF». If more than 10 minutes have passed since the upload, attach it again.",
        "fr": "Si vous vouliez un fichier joint (aperçu ou PDF), je peux l'utiliser "
              "directement sans le recopier : demandez « crée l'artefact à partir du fichier "
              "joint » ou « convertis-le en PDF ». Si plus de 10 minutes se sont écoulées depuis "
              "l'envoi, joignez-le à nouveau.",
    },
    "loop_hint_convert": {
        "it": "La conversione non è andata a buon fine: riprova fra poco, oppure allega di "
              "nuovo il file se sono passati più di 10 minuti.",
        "en": "The conversion did not succeed: try again in a moment, or attach the file again "
              "if more than 10 minutes have passed.",
        "fr": "La conversion n'a pas abouti : réessayez dans un instant, ou joignez à nouveau "
              "le fichier si plus de 10 minutes se sont écoulées.",
    },
    "loop_hint": {
        "it": "Dimmi cosa vuoi che faccia in modo diverso, oppure dammi un dato che mi manca.",
        "en": "Tell me what to do differently, or give me the detail I am missing.",
        "fr": "Dites-moi quoi faire autrement, ou donnez-moi l'information qui me manque.",
    },
    # SPEC §81: `content` of a binary artifact (code view, `artifact read`)
    "file_summary": {
        "it": "{kind} «{name}» ({size}).",
        "en": "{kind} «{name}» ({size}).",
        "fr": "{kind} « {name} » ({size}).",
    },
    "converted_summary": {
        "it": "PDF ({size}{pages}) convertito da «{source}» con {engine}.",
        "en": "PDF ({size}{pages}) converted from «{source}» with {engine}.",
        "fr": "PDF ({size}{pages}) converti depuis « {source} » avec {engine}.",
    },
    # SPEC §435: `content` of a created Word/Excel/PowerPoint file
    "office_summary": {
        "it": "{kind} ({size}{detail}) creato da {who}.",
        "en": "{kind} ({size}{detail}) created by {who}.",
        "fr": "{kind} ({size}{detail}) créé par {who}.",
    },
    "one_sheet": {"it": "1 foglio", "en": "1 sheet", "fr": "1 feuille"},
    "one_slide": {"it": "1 diapositiva", "en": "1 slide", "fr": "1 diapositive"},
    "n_sheets": {"it": "{n} fogli", "en": "{n} sheets", "fr": "{n} feuilles"},
    "n_slides": {"it": "{n} diapositive", "en": "{n} slides", "fr": "{n} diapositives"},
    "loop_hint_office": {
        "it": "Non sono riuscito a creare il file: dimmi cosa deve contenere, magari più corto "
              "o diviso in più file, e riprovo.",
        "en": "I could not create the file: tell me what it should contain, maybe shorter or "
              "split into several files, and I will try again.",
        "fr": "Je n'ai pas réussi à créer le fichier : dites-moi ce qu'il doit contenir, "
              "peut-être plus court ou en plusieurs fichiers, et je réessaie.",
    },
    "pages": {"it": ", {n} pagine", "en": ", {n} pages", "fr": ", {n} pages"},
    "one_page": {"it": ", 1 pagina", "en": ", 1 page", "fr": ", 1 page"},
    # SPEC §423: proposals inbox push, «proposed done» push
    "proposal_push_title": {"it": "Proposta in attesa", "en": "Proposal waiting", "fr": "Proposition en attente"},
    "proposal_push_body": {"it": "{agent} ha una proposta che aspetta la tua decisione.",
                           "en": "{agent} has a proposal waiting for your decision.",
                           "fr": "{agent} a une proposition qui attend ta décision."},
    "proposed_done_title": {"it": "{ref}: proposta di chiusura", "en": "{ref}: proposed as done",
                            "fr": "{ref} : proposé comme terminé"},
    "proposed_done_body": {"it": "{agent} pensa che {ref} sia fatto. Lo chiudi tu.",
                           "en": "{agent} thinks {ref} is done. Closing it is up to you.",
                           "fr": "{agent} pense que {ref} est terminé. C'est à toi de le clore."},
    "an_agent": {"it": "Un agente", "en": "An agent", "fr": "Un agent"},
    # SPEC §427: a hand-off that is blocked or failed
    "handoff_blocked_title": {"it": "{ref}: un agente è bloccato", "en": "{ref}: an agent is blocked",
                              "fr": "{ref} : un agent est bloqué"},
    "handoff_blocked_body": {"it": "{agent} non può andare avanti su {ref} e aspetta te.",
                             "en": "{agent} cannot go on with {ref} and is waiting for you.",
                             "fr": "{agent} ne peut pas avancer sur {ref} et t'attend."},
    "handoff_failed_title": {"it": "{ref}: passaggio non riuscito", "en": "{ref}: hand-off failed",
                             "fr": "{ref} : transmission échouée"},
    "handoff_failed_body": {"it": "{agent} non è riuscito a finire il passaggio su {ref}: alcuni passi potrebbero essere già stati eseguiti.",
                            "en": "{agent} could not finish the hand-off on {ref}: some steps may already have taken effect.",
                            "fr": "{agent} n'a pas pu terminer la transmission sur {ref} : certaines étapes ont peut-être déjà été exécutées."},
    # SPEC §915: the chat board (cards of a multi-question message)
    "board_entry": {"it": "Lavagna: {n} schede", "en": "Board: {n} cards", "fr": "Tableau : {n} fiches"},
    "board_stopped": {"it": "Lavagna fermata su tua richiesta ({done}/{n} schede fatte).",
                      "en": "Board stopped at your request ({done}/{n} cards done).",
                      "fr": "Tableau arrêté à ta demande ({done}/{n} fiches terminées)."},
    "board_all_failed": {"it": "Nessuna delle {n} schede è arrivata in fondo:",
                         "en": "None of the {n} cards finished:",
                         "fr": "Aucune des {n} fiches n'a abouti :"},
    "board_synth_failed": {"it": "Non sono riuscito a scrivere la risposta unica: ecco i risultati delle schede.",
                           "en": "I could not write the single answer: here are the results of the cards.",
                           "fr": "Je n'ai pas pu rédiger la réponse unique : voici les résultats des fiches."},
    "board_err_failed": {"it": "La scheda non è riuscita.", "en": "The card failed.",
                         "fr": "La fiche a échoué."},
    "board_err_empty": {"it": "La scheda non ha dato risposta.", "en": "The card gave no answer.",
                        "fr": "La fiche n'a pas donné de réponse."},
    "board_err_timeout": {"it": "La scheda ha superato il tempo massimo.",
                          "en": "The card ran out of time.", "fr": "La fiche a dépassé le temps imparti."},
    "board_err_cancelled": {"it": "Scheda fermata.", "en": "Card stopped.", "fr": "Fiche arrêtée."},
    "board_err_refused": {"it": "La scheda non è autorizzata a proseguire.",
                          "en": "The card is not allowed to go on.", "fr": "La fiche n'est pas autorisée à continuer."},
    "board_err_budget": {"it": "Tempo o budget della lavagna esaurito prima di questa scheda.",
                         "en": "The board ran out of time or budget before this card.",
                         "fr": "Le tableau a épuisé son temps ou son budget avant cette fiche."},
    "board_err_dependency": {"it": "Non eseguita: una scheda da cui dipende non è riuscita.",
                             "en": "Not run: a card it depends on did not finish.",
                             "fr": "Non exécutée : une fiche dont elle dépend n'a pas abouti."},
}


def lang() -> str:
    v = default_lang()
    return v if v in ("it", "en", "fr") else "en"


def t(key: str, **kw) -> str:
    d = TEXTS[key]
    return d.get(lang(), d["en"]).format(**kw)
