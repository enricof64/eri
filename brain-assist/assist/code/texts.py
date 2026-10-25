"""User-facing strings of ERI Code (notifications, approval cards).

Language as the rest of brain-assist: `ASSIST_LANG`, then `CHAT_HISTORY_LANG`,
default `it`. Strings for the MODEL stay English (in code-runner).
"""
from __future__ import annotations

from ..mcp_client.texts import lang

TEXTS = {
    "approval_tool_title": {"it": "{assistant} Code chiede: {reason}?",
                            "en": "{assistant} Code asks: {reason}?",
                            "fr": "{assistant} Code demande : {reason} ?"},
    "approval_tool_body": {"it": "Sessione «{title}» vuole eseguire: {args}. Scade fra {mins} min. "
                                 "Se non l'hai chiesto tu, nega.",
                           "en": "Session «{title}» wants to run: {args}. Expires in {mins} min. "
                                 "If you did not ask for it, deny.",
                           "fr": "La session «{title}» veut exécuter : {args}. Expire dans {mins} min. "
                                 "Si ce n'est pas vous, refusez."},
    "approval_direct_title": {"it": "{assistant} Code: modificare «{path}» direttamente?",
                              "en": "{assistant} Code: edit «{path}» in place?",
                              "fr": "{assistant} Code : modifier «{path}» directement ?"},
    "approval_direct_body": {"it": "La cartella non è un repository git: le modifiche avverranno sul posto "
                                   "(con un'istantanea per annullarle). Compito: {title}",
                             "en": "The folder is not a git repository: changes happen in place "
                                   "(with a snapshot to revert them). Task: {title}",
                             "fr": "Le dossier n'est pas un dépôt git : les changements se font sur place "
                                   "(avec un instantané pour les annuler). Tâche : {title}"},
    "approval_pr_title": {"it": "{assistant} Code: pubblicare il ramo e aprire una PR bozza?",
                          "en": "{assistant} Code: push the branch and open a draft PR?",
                          "fr": "{assistant} Code : publier la branche et ouvrir une PR brouillon ?"},
    "approval_pr_body": {"it": "Ramo {branch} di {repo}. Sessione «{title}».",
                         "en": "Branch {branch} of {repo}. Session «{title}».",
                         "fr": "Branche {branch} de {repo}. Session «{title}»."},
    "approval_publish_title": {"it": "{assistant} Code: creare il repository su {provider} e pubblicare?",
                               "en": "{assistant} Code: create the repository on {provider} and push?",
                               "fr": "{assistant} Code : créer le dépôt sur {provider} et publier ?"},
    "approval_publish_body": {"it": "Nuovo repository {repo} ({visibility}), ramo main. Sessione «{title}».",
                              "en": "New repository {repo} ({visibility}), branch main. Session «{title}».",
                              "fr": "Nouveau dépôt {repo} ({visibility}), branche main. Session «{title}»."},
    "label_publish": {"it": "Code: nuovo repository {repo}", "en": "Code: new repository {repo}",
                      "fr": "Code : nouveau dépôt {repo}"},
    "publish_done": {"it": "Repository {repo} creato e pubblicato", "en": "Repository {repo} created and pushed",
                     "fr": "Dépôt {repo} créé et publié"},
    "private": {"it": "privato", "en": "private", "fr": "privé"},
    "public": {"it": "pubblico", "en": "public", "fr": "public"},
    "label_tool": {"it": "Code: {reason}", "en": "Code: {reason}", "fr": "Code : {reason}"},
    "label_direct": {"it": "Code: modifica diretta di {path}", "en": "Code: direct edit of {path}",
                     "fr": "Code : modification directe de {path}"},
    "label_pr": {"it": "Code: PR bozza da {branch}", "en": "Code: draft PR from {branch}",
                 "fr": "Code : PR brouillon depuis {branch}"},
    "done_ok": {"it": "{assistant} Code ha finito", "en": "{assistant} Code is done",
                "fr": "{assistant} Code a terminé"},
    "done_fail": {"it": "{assistant} Code si è fermato ({status})", "en": "{assistant} Code stopped ({status})",
                  "fr": "{assistant} Code s'est arrêté ({status})"},
    "approved": {"it": "Approvato: {label}", "en": "Approved: {label}", "fr": "Approuvé : {label}"},
    "failed": {"it": "Non riuscito: {label}", "en": "Failed: {label}", "fr": "Échec : {label}"},
    "pr_done": {"it": "PR bozza aperta", "en": "Draft PR opened", "fr": "PR brouillon ouverte"},
    # P3: richer end-of-run notifications, maintenance
    "done_interrupted": {"it": "{assistant} Code interrotto da un riavvio", "en": "{assistant} Code interrupted by a restart",
                         "fr": "{assistant} Code interrompu par un redémarrage"},
    "outcome_error": {"it": "errore", "en": "error", "fr": "erreur"},
    "outcome_aborted": {"it": "fermato", "en": "stopped", "fr": "arrêté"},
    "outcome_timeout": {"it": "tempo esaurito", "en": "time budget used up", "fr": "temps épuisé"},
    "outcome_stall": {"it": "bloccato", "en": "stalled", "fr": "bloqué"},
    "outcome_loop": {"it": "ciclo ripetuto", "en": "loop detected", "fr": "boucle détectée"},
    "outcome_budget": {"it": "limite di chiamate", "en": "call budget used up", "fr": "limite d'appels"},
    "n_files": {"it": "{n} file", "en": "{n} files", "fr": "{n} fichiers"},
    "n_calls": {"it": "{n} chiamate LLM", "en": "{n} LLM calls", "fr": "{n} appels LLM"},
    "check_ok": {"it": "verifica ok", "en": "check passed", "fr": "vérification ok"},
    "check_fail": {"it": "verifica fallita", "en": "check failed", "fr": "vérification échouée"},
    "hint_resume": {"it": "Apri la sessione per riprendere.", "en": "Open the session to resume.",
                    "fr": "Ouvrez la session pour reprendre."},
    "label_gc": {"it": "Code: elimina {n} rami non pubblicati", "en": "Code: delete {n} unpushed branches",
                 "fr": "Code : supprimer {n} branches non publiées"},
    "approval_gc_title": {"it": "{assistant} Code: eliminare {n} rami con commit non pubblicati?",
                          "en": "{assistant} Code: delete {n} branches with unpushed commits?",
                          "fr": "{assistant} Code : supprimer {n} branches avec des commits non publiés ?"},
    "approval_gc_body": {"it": "Rami: {branches}. I commit che contengono andranno persi.",
                         "en": "Branches: {branches}. The commits they hold will be lost.",
                         "fr": "Branches : {branches}. Leurs commits seront perdus."},
    "gc_done": {"it": "Pulizia fatta: {n} sessioni eliminate", "en": "Cleanup done: {n} sessions deleted",
                "fr": "Nettoyage fait : {n} sessions supprimées"},
    # host access (server access for this session)
    "label_host_access": {"it": "Code: accesso al server · {title}", "en": "Code: server access · {title}",
                          "fr": "Code : accès au serveur · {title}"},
    "approval_host_access_title": {"it": "{assistant} Code chiede l'accesso al server",
                                   "en": "{assistant} Code asks for server access",
                                   "fr": "{assistant} Code demande l'accès au serveur"},
    "approval_host_access_body": {"it": "Sessione «{title}»: {reason}\nPer questa sessione, revocabile dall'app. "
                                        "Le letture sono libere; ogni scrittura e ogni comando che non sia di "
                                        "sola lettura chiede ancora la tua approvazione.",
                                  "en": "Session «{title}»: {reason}\nFor this session, revocable from the app. "
                                        "Reads are allowed; any write and any non-read-only command still need "
                                        "your approval.",
                                  "fr": "Session «{title}» : {reason}\nPour cette session, révocable depuis "
                                        "l'application. Les lectures sont libres ; toute écriture et tout "
                                        "commande non en lecture seule nécessitent toujours votre approbation."},
    "host_access_default_reason": {"it": "richiesto dall'app", "en": "requested from the app",
                                   "fr": "demandé par l'application"},
    "host_access_on": {"it": "Accesso al server attivo per questa sessione.",
                       "en": "Server access is on for this session.",
                       "fr": "L'accès au serveur est activé pour cette session."},
    # session modes (SPEC §25.16)
    "plan_revised_title": {"it": "{assistant} Code: piano rivisto ({n}) da rivedere",
                           "en": "{assistant} Code: revised plan ({n}) ready for review",
                           "fr": "{assistant} Code : plan révisé ({n}) à relire"},
    "plan_ready_body": {"it": "Modifica OpenSpec «{change}»: {n} compiti. Apri il Piano per approvarlo.",
                        "en": "OpenSpec change «{change}»: {n} tasks. Open the Plan to approve it.",
                        "fr": "Changement OpenSpec «{change}» : {n} tâches. Ouvrez le Plan pour l'approuver."},
    "plan_proposed_title": {"it": "{assistant} Code: piano pronto da rivedere", "en": "{assistant} Code: plan ready for review",
                            "fr": "{assistant} Code : plan prêt à relire"},
    "plan_blocked_title": {"it": "{assistant} Code si è fermato al compito {task}",
                           "en": "{assistant} Code stopped at task {task}",
                           "fr": "{assistant} Code s'est arrêté à la tâche {task}"},
    "plan_failed_title": {"it": "{assistant} Code: verifica del piano fallita", "en": "{assistant} Code: plan verification failed",
                          "fr": "{assistant} Code : vérification du plan échouée"},
    "plan_archived_title": {"it": "{assistant} Code ha completato il piano", "en": "{assistant} Code completed the plan",
                            "fr": "{assistant} Code a terminé le plan"},
    "plan_progress": {"it": "Compiti: {done}/{total}", "en": "Tasks: {done}/{total}", "fr": "Tâches : {done}/{total}"},
    "done_cap": {"it": "{assistant} Code (Auto) fermato da un limite", "en": "{assistant} Code (Auto) stopped by a cap",
                 "fr": "{assistant} Code (Auto) arrêté par une limite"},
    "outcome_cap": {"it": "limite Auto", "en": "Auto cap", "fr": "limite Auto"},
    # permission modes (SPEC §25.17): the chat timeline line «Modalità: Auto»
    "permission_switched": {"it": "Modalità: {mode}", "en": "Mode: {mode}", "fr": "Mode : {mode}"},
    "permission_ask": {"it": "Chiedi", "en": "Ask", "fr": "Demander"},
    "permission_auto": {"it": "Auto", "en": "Auto", "fr": "Auto"},
    "permission_plan": {"it": "Plan", "en": "Plan", "fr": "Plan"},
    "permission_bypass": {"it": "Bypass", "en": "Bypass", "fr": "Bypass"},
    "review_approve": {"it": "Piano approvato", "en": "Plan approved", "fr": "Plan approuvé"},
    "review_reject": {"it": "Piano rifiutato", "en": "Plan rejected", "fr": "Plan refusé"},
    "review_revise": {"it": "Modifiche al piano", "en": "Plan changes", "fr": "Modifications du plan"},
    # SPEC §55: a work space's session whose person left (or lost ERI Code there)
    "member_gone": {"it": "Esecuzione fermata: {who} non fa più parte dello spazio o non può più usare "
                          "{assistant} Code in questo progetto. Un altro membro del progetto può riprenderla.",
                    "en": "Run stopped: {who} is no longer a member of the space or can no longer use "
                          "{assistant} Code in this project. Another project member can resume it.",
                    "fr": "Exécution arrêtée : {who} ne fait plus partie de l'espace ou ne peut plus utiliser "
                          "{assistant} Code dans ce projet. Un autre membre du projet peut la reprendre."},
    # SPEC §85: ERI working on a ticket — the session's task and ERI's replies in the ticket
    "task_intro": {"it": "Lavora su questo ticket del progetto «{project}» ({kind}{priority}).",
                   "en": "Work on this ticket of the project «{project}» ({kind}{priority}).",
                   "fr": "Travaille sur ce ticket du projet «{project}» ({kind}{priority})."},
    "task_rules": {"it": "Quando hai finito, riassumi in poche righe cosa hai fatto e cosa resta. "
                         "Se ti serve una decisione, chiedimela.",
                   "en": "When you are done, sum up in a few lines what you did and what is left. "
                         "If you need a decision, ask me.",
                   "fr": "Quand tu as fini, résume en quelques lignes ce que tu as fait et ce qui reste. "
                         "Si tu as besoin d'une décision, demande-la-moi."},
    "task_body": {"it": "Descrizione:", "en": "Description:", "fr": "Description :"},
    "task_comments": {"it": "Commenti:", "en": "Comments:", "fr": "Commentaires :"},
    "task_files": {"it": "Allegati del ticket (in .uploads/): {names}",
                   "en": "The ticket's files (in .uploads/): {names}",
                   "fr": "Fichiers du ticket (dans .uploads/) : {names}"},
    "task_files_left": {"it": "Altri allegati non copiati: {names}", "en": "Other files not copied: {names}",
                        "fr": "Autres fichiers non copiés : {names}"},
    "eri_started": {"it": "Ho iniziato a lavorarci nella sessione {assistant} Code «{title}».",
                    "en": "I started working on it in the {assistant} Code session «{title}».",
                    "fr": "J'ai commencé à y travailler dans la session {assistant} Code «{title}»."},
    "eri_planning": {"it": "Sto preparando un piano nella sessione {assistant} Code «{title}»: "
                             "lo trovi qui appena è pronto.",
                     "en": "I am preparing a plan in the {assistant} Code session «{title}»: "
                           "you will find it here as soon as it is ready.",
                     "fr": "Je prépare un plan dans la session {assistant} Code «{title}» : "
                           "tu le trouveras ici dès qu'il sera prêt."},
    "eri_plan_ready": {"it": "Ecco il piano ({n} passi).", "en": "Here is the plan ({n} steps).",
                       "fr": "Voici le plan ({n} étapes)."},
    "eri_plan_tasks": {"it": "Passi:", "en": "Steps:", "fr": "Étapes :"},
    "eri_plan_next": {"it": "Per eseguirlo: «Esegui il piano» qui, oppure apri la sessione per rivederlo o "
                            "chiedere modifiche.",
                      "en": "To run it: «Esegui il piano» here, or open the session to review it or ask "
                            "for changes.",
                      "fr": "Pour l'exécuter : «Esegui il piano» ici, ou ouvre la session pour le revoir ou "
                            "demander des modifications."},
    "eri_plan_revised": {"it": "Piano aggiornato (revisione {n}, {tasks} passi).",
                         "en": "Plan updated (revision {n}, {tasks} steps).",
                         "fr": "Plan mis à jour (révision {n}, {tasks} étapes)."},
    "eri_done": {"it": "Ho finito questo giro di lavoro.", "en": "I finished this round of work.",
                 "fr": "J'ai terminé ce tour de travail."},
    "eri_question": {"it": "Mi serve una tua risposta per andare avanti (rispondi nella sessione):",
                     "en": "I need your answer to go on (reply in the session):",
                     "fr": "J'ai besoin de ta réponse pour continuer (réponds dans la session) :"},
    "eri_plan": {"it": "Ho preparato un piano da approvare ({n} passi): aprilo nella sessione.",
                 "en": "I prepared a plan to approve ({n} steps): open it in the session.",
                 "fr": "J'ai préparé un plan à approuver ({n} étapes) : ouvre-le dans la session."},
    "eri_stopped": {"it": "Mi sono fermato ({status}). Puoi riprendere dalla sessione.",
                    "en": "I stopped ({status}). You can resume from the session.",
                    "fr": "Je me suis arrêté ({status}). Tu peux reprendre depuis la session."},
    "eri_files": {"it": "File modificati: {n} ({names})", "en": "Files changed: {n} ({names})",
                  "fr": "Fichiers modifiés : {n} ({names})"},
    "eri_pr": {"it": "PR: {url}", "en": "PR: {url}", "fr": "PR : {url}"},
    "eri_pr_opened": {"it": "Ho aperto la PR: {url}", "en": "I opened the PR: {url}",
                      "fr": "J'ai ouvert la PR : {url}"},
}


def t(key: str, **kw) -> str:
    d = TEXTS[key]
    return d.get(lang(), d["en"]).format(**kw)
