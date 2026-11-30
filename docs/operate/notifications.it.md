# Notifiche: quale app, cosa mostra il blocco schermo

SPEC §769. Tutto ciò che il server manda a una persona passa da un'unica funzione
(`notify()`); questa pagina dice dove arriva, cosa mostra a telefono bloccato e
come tornare indietro su ogni cambio.

## Quale app mostra cosa

| Evento | App | Perché |
|---|---|---|
| **Approvazioni** (azioni sul server, strumenti MCP, ERI Code, qualunque) e il loro esito | **ERI Chat** | Un solo posto dove approvare. Se nessun telefono di Chat è registrato con un token *approvatore*, la richiesta va a Second Brain, perché «Approva» di Chat verrebbe rifiutato (403) |
| Risposte di ERI, lavori in background finiti, follow-up, timer, sessioni ERI Code | ERI Chat | Sono conversazioni |
| **Briefing del mattino** e **newsletter** | ERI Chat | Sono scritti in una chat («ERI Agenda», «ERI News») e la notifica la apre. Se la chat non si è potuta scrivere, il testo lo mostra Second Brain |
| Promemoria delle note / modifiche alle liste condivise | ERI Note / ERI Task | |
| **Check-in** (pulsanti Sì / Rimanda sulla notifica) | **ERI Task** (SPEC §775); Second Brain, senza pulsanti, finché Task non ha una registrazione per il profilo | I pulsanti rispondono dalla notifica, senza aprire l'app |
| Compleanni, chiamate, «serve te», avvisi proattivi e d'infrastruttura, posta | ERI Second Brain | |

Se l'app proprietaria non ha telefoni registrati, la notifica va a Second Brain
(l'esito dice `app_fallback`). Non si perde niente.

I refresh silenziosi del widget e dell'elenco note non sono notifiche: usano
`send_data()` e non vanno nell'archivio.

## Cosa mostra il blocco schermo (Android)

Di default le app mostrano **una riga generica** («Nuova notifica», «Serve la tua
approvazione») a telefono bloccato, e titolo e testo veri dopo lo sblocco. Un timer
si vede sempre per intero. Quale versione mostrare lo decide l'impostazione dell'utente
(*Impostazioni → Notifiche → Notifiche nella schermata di blocco*):

- «Mostra tutto il contenuto» → il testo intero si vede comunque, qualunque cosa chieda l'app;
- «Nascondi contenuti sensibili» (o l'equivalente del profilo di lavoro) → la riga generica.

Quindi un telefono che mostra tutto continua a mostrare tutto: si cambia
l'impostazione sul telefono, non sul server. Su iPhone fa lo stesso lavoro
*Anteprime* di iOS; il server non nasconde il testo da sé (lo nasconderebbe anche da sbloccato).

## I tre interruttori

In `brain-assist.env`, poi riavviare `brain-assist`. Nessuno richiede un aggiornamento delle app.

| Variabile | Default | Per tornare indietro |
|---|---|---|
| `NOTIFY_APPROVALS_APP` | `chat` | `brain`: le approvazioni tornano a Second Brain |
| `NOTIFY_OWNERSHIP` | `table` | `legacy`: la vecchia deduzione dal deep link, approvazioni comprese |
| `NOTIFY_LOCKSCREEN` | `generic` | `full`: le app mostrano di nuovo il testo intero sul blocco schermo |

## Prima di fidarsene

1. **Le approvazioni in Chat richiedono che il token di Chat sia approvatore** (`OPS_APPROVER_TOKENS`
   in `brain-assist.env` elenca i token). Finché non lo è, le approvazioni MCP e delle azioni
   sul server continuano ad arrivare in Second Brain: è il ripiego che funziona, non un errore.
   Si controlla con `GET /v1/app/notify/prefs` (`push_apps`) e chiedendo a ERI qualcosa che richieda approvazione.
2. Il testo sul blocco schermo dipende dall'impostazione di ogni telefono (sopra): guardare un telefono vero, bloccato.
3. iPhone: niente di tutto questo è stato provato su un dispositivo; APNs richiede la chiave `.p8`
   ([apns-setup.it.md](apns-setup.it.md)).

## Per guardare cosa succede

L'archivio («Notifiche» nelle app) elenca ogni notifica con la sua origine; ora ci sono anche i
check-in e le liste condivise. `GET /v1/internal/status` (stesso token interno delle altre chiamate
`/v1/internal`) ha `notify.owner`: come ogni notifica dall'ultimo riavvio ha trovato la sua app.
`source` e `category` sono la tabella; `link` e `default` sono il ripiego documentato, e un
`default` che cresce vuol dire un mittente senza riga.

## Riepilogo, silenzio, lettura sincronizzata, misura (SPEC §775)

- **Riepilogo.** Le note proattive d'infrastruttura e le push di script/diun/n8n non urgenti si trattengono e partono come **una sola push «Riepilogo» alle 09:30 e alle 18:30 (Europe/Paris)**. Quelle urgenti (priorità warning/critical, categoria alert), approvazioni, risposte, timer, promemoria, check-in, briefing e newsletter partono subito, a qualsiasi ora. La newsletter è una push a sé, mai nel riepilogo.
- **Silenzio 22:00–07:00**: ritarda solo il riepilogo, non trattiene altro.
- **Letta su un dispositivo = sparisce dagli altri.** Leggere nell'archivio, «leggi tutto» o decidere un'approvazione manda un `dismiss` silenzioso agli altri telefoni della persona (Android Brain/Chat/Note/Task). iPhone e desktop non lo ricevono ancora.
- **Doppioni.** Lo stesso evento con lo stesso `dedupe_key` parte una volta (6 h); anche una notifica automatica identica entro 2 minuti.
- **Misura.** `GET /v1/internal/status` → `delivery`: per app, push inviate, quante l'app ha confermato, secondi mediano e p90. Serve a decidere su un secondo canale (FCM). Conta «l'app l'ha ricevuta», non «la persona l'ha vista».

| Variabile | Default | Cosa fa |
|---|---|---|
| `NOTIFY_DIGEST` | `1` | `0`: niente si trattiene, tutto parte subito |
| `NOTIFY_TZ` | `Europe/Paris` | Il fuso di orari e silenzio |
| `NOTIFY_DEDUPE_S` / `NOTIFY_DEDUPE_KEY_S` | `120` / `21600` | Finestre di dedup (contenuto / chiave esplicita); `NOTIFY_DEDUPE_S=0` spegne quella per contenuto |

Per persona (ancora senza schermata): il blocco `digest` delle preferenze notifiche, `{"enabled": true, "times": ["09:30","18:30"], "quiet": ["22:00","07:00"]}`. Senza blocco valgono i default; a nessuno se ne scrive uno.

Lanciare il riepilogo a mano: `POST /v1/internal/jobs/notify-digest` (il worker proattivo lo fa ogni minuto; con `PROACTIVE_ENABLED=0` usare il job dal cron dell'host ogni 15 minuti).

**Da controllare su un telefono** (niente è stato provato su uno): (1) un check-in in ERI Task mostra «Sì» e «Rimanda»; premendone uno la notifica sparisce e il check-in risulta risposto; (2) leggere una notifica in ERI Brain su un telefono e vederla sparire da ERI Chat/Task sull'altro; (3) alle 09:30 compare un solo «Riepilogo»; (4) mettere ntfy sotto restrizioni di batteria e vedere se `delivery.shown_rate` scende.
