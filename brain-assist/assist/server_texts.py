# SPDX-License-Identifier: AGPL-3.0-only
"""User-facing strings of the server's channels and jobs (SPEC §421, i18n).

Same convention as `user_texts`, `needs_you` and `schedules/texts`: a dict per key with
`it`, `en` and `fr`, the language is the person's when the caller knows it (`lang=`), else
the server's (`ASSIST_LANG`, then `CHAT_HISTORY_LANG`, default `en`). The `it` strings are
the ones the code carried before, character for character (tests/test_server_texts.py).
What the MODEL reads stays English in the prompts (see `lang.localize`)."""
from __future__ import annotations

from .lang import default_lang

TEXTS = {
    # ── WhatsApp channel ────────────────────────────────────────────────────
    "wa_limit": {"it": "Per ora ho raggiunto il limite di messaggi: riprova più tardi.",
                 "en": "I have reached my message limit for now: try again later.",
                 "fr": "J'ai atteint ma limite de messages pour le moment : réessayez plus tard."},
    "wa_limit_title": {"it": "WhatsApp: limite raggiunto", "en": "WhatsApp: limit reached",
                       "fr": "WhatsApp : limite atteinte"},
    "wa_limit_trusted": {"it": "{who} ha superato il limite di messaggi dei contatti fidati: per ora non rispondo più.",
                         "en": "{who} went over the trusted contacts' message limit: I will not reply for now.",
                         "fr": "{who} a dépassé la limite de messages des contacts de confiance : je ne réponds plus pour le moment."},
    "wa_limit_other": {"it": "{who} ha superato il limite di messaggi: per ora non rispondo più. "
                             "Se lo conosci, chiedimi di aggiungerlo ai contatti fidati.",
                       "en": "{who} went over the message limit: I will not reply for now. "
                             "If you know them, ask me to add them to the trusted contacts.",
                       "fr": "{who} a dépassé la limite de messages : je ne réponds plus pour le moment. "
                             "Si vous le connaissez, demandez-moi de l'ajouter aux contacts de confiance."},
    "wa_voice_download": {"it": "Non sono riuscito a scaricare la nota vocale, me la rimandi?",
                          "en": "I could not download the voice note, can you send it again?",
                          "fr": "Je n'ai pas pu télécharger la note vocale, pouvez-vous la renvoyer ?"},
    "wa_voice_unclear": {"it": "Non ho capito la nota vocale, puoi ripetere o scrivere?",
                         "en": "I could not make out the voice note, can you repeat it or write it?",
                         "fr": "Je n'ai pas compris la note vocale, pouvez-vous répéter ou écrire ?"},
    "wa_turn_failed": {"it": "Scusa, ho avuto un problema. Riprova tra poco.",
                       "en": "Sorry, I had a problem. Try again in a moment.",
                       "fr": "Désolé, j'ai eu un problème. Réessayez dans un instant."},
    "wa_card_gone": {"it": "Quella scheda non c'è più: chiedimelo di nuovo.",
                     "en": "That card is gone: ask me again.",
                     "fr": "Cette fiche n'existe plus : redemandez-la moi."},
    "wa_card_action": {"it": "azione", "en": "action", "fr": "action"},
    "wa_card_created": {"it": "Ti ho chiesto conferma sul telefono per «{label}»: non faccio nulla finché non approvi.",
                        "en": "I asked you to confirm «{label}» on your phone: I will do nothing until you approve.",
                        "fr": "Je vous ai demandé de confirmer « {label} » sur le téléphone : je ne fais rien tant que vous n'approuvez pas."},
    "wa_card_duplicate": {"it": "«{label}» aspetta già la tua conferma sul telefono.",
                          "en": "«{label}» is already waiting for your confirmation on your phone.",
                          "fr": "« {label} » attend déjà votre confirmation sur le téléphone."},
    "wa_card_too_many": {"it": "Ci sono già troppe richieste in attesa: riprova fra poco.",
                         "en": "There are already too many requests waiting: try again shortly.",
                         "fr": "Il y a déjà trop de demandes en attente : réessayez dans un instant."},
    "wa_card_failed": {"it": "Non sono riuscito a chiederti conferma per «{label}»: non ho fatto nulla.",
                       "en": "I could not ask you to confirm «{label}»: I did nothing.",
                       "fr": "Je n'ai pas pu vous demander de confirmer « {label} » : je n'ai rien fait."},
    "wa_card_done": {"it": "«{label}» è già stato fatto.", "en": "«{label}» has already been done.",
                     "fr": "« {label} » a déjà été fait."},
    "wa_card_refused": {"it": "Non posso farlo da qui ({why}).", "en": "I cannot do that from here ({why}).",
                        "fr": "Je ne peux pas le faire d'ici ({why})."},
    "wa_loggedout_title": {"it": "WhatsApp di ERI scollegato", "en": "ERI's WhatsApp is disconnected",
                           "fr": "WhatsApp d'ERI déconnecté"},
    "wa_reconnected_title": {"it": "WhatsApp di ERI di nuovo collegato", "en": "ERI's WhatsApp is connected again",
                             "fr": "WhatsApp d'ERI de nouveau connecté"},
    "wa_reconnected_body": {"it": "Il bridge risulta collegato.", "en": "The bridge is connected.",
                            "fr": "Le bridge est connecté."},
    "wa_loggedout_body": {"it": "Stato del bridge: {state} ({detail}). Serve una nuova associazione: docs/brain-assist/whatsapp-pairing.md",
                          "en": "Bridge state: {state} ({detail}). A new pairing is needed: docs/brain-assist/whatsapp-pairing.md",
                          "fr": "État du bridge : {state} ({detail}). Un nouvel appairage est nécessaire : docs/brain-assist/whatsapp-pairing.md"},
    # ── check-ins (medicines and the like) ──────────────────────────────────
    "ci_not_person": {"it": "non è una persona", "en": "not a person", "fr": "n'est pas une personne"},
    "ci_registry_down": {"it": "registro utenti non disponibile: per sicurezza non invio",
                         "en": "user registry unavailable: not sending, to be safe",
                         "fr": "registre des utilisateurs indisponible : pas d'envoi par sécurité"},
    "ci_not_human": {"it": "l'utente {owner} non è una persona del registro (kind={kind})",
                     "en": "user {owner} is not a person in the registry (kind={kind})",
                     "fr": "l'utilisateur {owner} n'est pas une personne du registre (kind={kind})"},
    "ci_wa_off": {"it": "canale WhatsApp spento", "en": "WhatsApp channel is off", "fr": "canal WhatsApp désactivé"},
    "ci_no_identity": {"it": "nessuna identità WhatsApp unica per questa persona",
                       "en": "no single WhatsApp identity for this person",
                       "fr": "aucune identité WhatsApp unique pour cette personne"},
    "ci_many_identities": {"it": "più identità WhatsApp per la stessa persona: ambiguo",
                           "en": "several WhatsApp identities for the same person: ambiguous",
                           "fr": "plusieurs identités WhatsApp pour la même personne : ambigu"},
    "ci_role": {"it": "ruolo {role} non ammesso", "en": "role {role} not allowed", "fr": "rôle {role} non autorisé"},
    "ci_one_number": {"it": "serve esattamente un numero personale (@s.whatsapp.net) nell'identità",
                      "en": "the identity needs exactly one personal number (@s.whatsapp.net)",
                      "fr": "l'identité doit avoir exactement un numéro personnel (@s.whatsapp.net)"},
    "ci_shared_number": {"it": "lo stesso numero è anche di un'altra identità",
                         "en": "the same number belongs to another identity too",
                         "fr": "le même numéro appartient aussi à une autre identité"},
    "ci_blocked": {"it": "il numero è un gruppo o è bloccato", "en": "the number is a group or is blocked",
                   "fr": "le numéro est un groupe ou est bloqué"},
    "ci_tail": {"it": "\nRispondi «sì» quando l'hai fatto, «rimanda» per 15 minuti, «no» se la salti.",
                "en": "\nReply «yes» when you have done it, «snooze» for 15 minutes, «no» if you skip it.",
                "fr": "\nRépondez « oui » quand c'est fait, « report » pour 15 minutes, « non » si vous le sautez."},
    "ci_again": {"it": "🔔 Te lo richiedo: ", "en": "🔔 Asking you again: ", "fr": "🔔 Je vous le redemande : "},
    "ci_snooze_limit": {"it": "Non posso rimandare ancora: rispondi «sì» quando l'hai fatto o «no» se la salti.",
                        "en": "I cannot postpone again: reply «yes» when you have done it or «no» if you skip it.",
                        "fr": "Je ne peux plus reporter : répondez « oui » quand c'est fait ou « non » si vous le sautez."},
    "ci_yes": {"it": "✅ Segnato, grazie.", "en": "✅ Noted, thanks.", "fr": "✅ Noté, merci."},
    "ci_no": {"it": "Ok, segnata come non presa.", "en": "OK, marked as not taken.", "fr": "D'accord, marqué comme non pris."},
    "ci_snooze": {"it": "⏰ Va bene, te lo richiedo fra 15 minuti.", "en": "⏰ OK, I will ask you again in 15 minutes.",
                  "fr": "⏰ D'accord, je vous le redemande dans 15 minutes."},
    # ── morning briefing and birthdays ──────────────────────────────────────
    "bd_line": {"it": "Oggi compie gli anni {name}{age}.", "en": "{name} has a birthday today{age}.",
                "fr": "C'est l'anniversaire de {name} aujourd'hui{age}."},
    "bd_age": {"it": " ({age} anni)", "en": " ({age} years old)", "fr": " ({age} ans)"},
    "bd_title_one": {"it": "Compleanno di {name}", "en": "{name}'s birthday", "fr": "Anniversaire de {name}"},
    "bd_title_many": {"it": "{n} compleanni oggi", "en": "{n} birthdays today", "fr": "{n} anniversaires aujourd'hui"},
    "all_day": {"it": "tutto il giorno", "en": "all day", "fr": "toute la journée"},
    # ── delivery reasons (ntfy notice) ──────────────────────────────────────
    "why_revoked": {"it": "token del dispositivo revocato, riapri l'app per registrarla di nuovo",
                    "en": "device token revoked, reopen the app to register it again",
                    "fr": "jeton de l'appareil révoqué, rouvrez l'app pour l'enregistrer à nouveau"},
    "why_no_push": {"it": "nessun dispositivo registrato, apri l'app", "en": "no device registered, open the app",
                    "fr": "aucun appareil enregistré, ouvrez l'app"},
    "why_gone": {"it": "registrazione scaduta, riapri l'app", "en": "registration expired, reopen the app",
                 "fr": "enregistrement expiré, rouvrez l'app"},
    "why_ntfy": {"it": "ntfy rifiuta le credenziali del server (NTFY_PUSH_TOKEN)",
                 "en": "ntfy rejects the server's credentials (NTFY_PUSH_TOKEN)",
                 "fr": "ntfy refuse les identifiants du serveur (NTFY_PUSH_TOKEN)"},
    "why_wa_off": {"it": "non collegato (wa-bridge o numero dell'utente)",
                   "en": "not connected (wa-bridge or the user's number)",
                   "fr": "non connecté (wa-bridge ou numéro de l'utilisateur)"},
    "why_no_number": {"it": "nessun numero per questo utente", "en": "no number for this user",
                      "fr": "aucun numéro pour cet utilisateur"},
    "why_undelivered": {"it": "non consegnato", "en": "not delivered", "fr": "non remis"},
    "why_no_channel": {"it": "nessun canale", "en": "no channel", "fr": "aucun canal"},
    # ── busy local model ────────────────────────────────────────────────────
    "busy_question": {"it": "Il modello locale è occupato da più di 30 secondi. Passo a un modello API per questa domanda?",
                      "en": "The local model has been busy for more than 30 seconds. Switch to an API model for this question?",
                      "fr": "Le modèle local est occupé depuis plus de 30 secondes. Passer à un modèle API pour cette question ?"},
    "busy_api_desc": {"it": "Risposta subito; la conversazione e il contesto del turno escono dal server verso il provider.",
                      "en": "Immediate answer; the conversation and the turn's context leave the server for the provider.",
                      "fr": "Réponse immédiate ; la conversation et le contexte du tour quittent le serveur vers le fournisseur."},
    "busy_wait_desc": {"it": "Resto in coda, nulla lascia il server.", "en": "I stay in the queue, nothing leaves the server.",
                       "fr": "Je reste en file d'attente, rien ne quitte le serveur."},
    "busy_text": {"it": "Il modello locale è occupato: scegli se passare a un modello API o aspettare.",
                  "en": "The local model is busy: choose whether to switch to an API model or wait.",
                  "fr": "Le modèle local est occupé : choisissez de passer à un modèle API ou d'attendre."},
    # ── background jobs ─────────────────────────────────────────────────────
    "bg_empty": {"it": "il modello non ha prodotto un resoconto", "en": "the model produced no report",
                 "fr": "le modèle n'a produit aucun compte rendu"},
    "bg_timeout": {"it": "tempo scaduto ({s} s)", "en": "time limit reached ({s} s)", "fr": "délai dépassé ({s} s)"},
    "bg_timeout_friendly": {"it": "La ricerca ha superato il tempo massimo ({s} s) ed è stata interrotta. Riprova con una domanda più circoscritta.",
                            "en": "The search went over the time limit ({s} s) and was stopped. Try again with a narrower question.",
                            "fr": "La recherche a dépassé le temps maximum ({s} s) et a été interrompue. Réessayez avec une question plus précise."},
    "bg_stopped": {"it": "Ricerca fermata su tua richiesta.", "en": "Search stopped at your request.",
                   "fr": "Recherche arrêtée à votre demande."},
    "bg_insufficient": {"it": "Fonti insufficienti", "en": "Not enough sources", "fr": "Sources insuffisantes"},
    "bg_no_sources": {"it": "Nessuna fonte trovata", "en": "No sources found", "fr": "Aucune source trouvée"},
    "bg_done": {"it": "Fatto: {goal}", "en": "Done: {goal}", "fr": "Terminé : {goal}"},
    "bg_research_failed": {"it": "Ricerca non riuscita: {goal}", "en": "Search failed: {goal}", "fr": "Recherche échouée : {goal}"},
    "bg_failed": {"it": "Non riuscito: {goal}", "en": "Failed: {goal}", "fr": "Échec : {goal}"},
    "bg_failed_body": {"it": "Il lavoro in background non è andato a buon fine ({error}).",
                       "en": "The background job did not complete ({error}).",
                       "fr": "Le travail en arrière-plan n'a pas abouti ({error})."},
    "long_min_subtasks": {"it": "servono almeno {n} sotto-compiti (per meno rispondi nel turno)",
                          "en": "at least {n} subtasks are needed (for fewer, answer in the turn)",
                          "fr": "il faut au moins {n} sous-tâches (pour moins, répondez dans le tour)"},
    "long_max_subtasks": {"it": "al massimo {n} sotto-compiti: accorpa i passi",
                          "en": "at most {n} subtasks: merge the steps",
                          "fr": "au plus {n} sous-tâches : regroupez les étapes"},
    "long_not_done": {"it": ": NON FATTO ({why})", "en": ": NOT DONE ({why})", "fr": " : NON FAIT ({why})"},
    "long_synth_failed": {"it": "Sintesi finale non riuscita: ecco i risultati dei passi.",
                          "en": "The final summary failed: here are the results of the steps.",
                          "fr": "La synthèse finale a échoué : voici les résultats des étapes."},
    # ── calls ───────────────────────────────────────────────────────────────
    "call_failed": {"it": "Chiamata non elaborata", "en": "Call not processed", "fr": "Appel non traité"},
    "call_note_saved": {"it": "Nota sulla chiamata con {who} salvata", "en": "Note on the call with {who} saved",
                        "fr": "Note sur l'appel avec {who} enregistrée"},
    "call_note_saved_monica": {"it": "Nota sulla chiamata con {who} salvata in Monica",
                               "en": "Note on the call with {who} saved in Monica",
                               "fr": "Note sur l'appel avec {who} enregistrée dans Monica"},
    # ── live voice (SPEC §892) ──────────────────────────────────────────────
    "consult_doc_title": {"it": "{agent}: {topic}", "en": "{agent}: {topic}", "fr": "{agent} : {topic}"},
    "consult_doc_ready": {"it": "Documento pronto: «{title}» (tra i documenti di questa chat, id {id}).\n\n{head}",
                          "en": "Document ready: «{title}» (in this chat's documents, id {id}).\n\n{head}",
                          "fr": "Document prêt : « {title} » (dans les documents de cette conversation, id {id}).\n\n{head}"},
    # ── pill → Chat handoff (SPEC §893) ─────────────────────────────────────
    "pill_handoff_hint": {"it": "Se vuoi approfondire, possiamo continuare in Chat.",
                          "en": "If you want to go deeper, we can continue in Chat.",
                          "fr": "Si vous voulez approfondir, nous pouvons continuer dans Chat."},
    "voice_table_more": {"it": "Le altre {n} righe sono sullo schermo.", "en": "The other {n} rows are on the screen.",
                         "fr": "Les {n} autres lignes sont à l'écran."},
}


def lang() -> str:
    v = default_lang()
    return v if v in ("it", "en", "fr") else "en"


def t(key: str, lang_: str | None = None, **kw) -> str:
    """The text for `key` in the person's language (`lang_`) or the server's; `{...}` filled from `kw`."""
    d = TEXTS[key]
    code = (lang_ or lang())[:2]
    s = d.get(code if code in d else "en", d["en"])
    return s.format(**kw) if kw else s
