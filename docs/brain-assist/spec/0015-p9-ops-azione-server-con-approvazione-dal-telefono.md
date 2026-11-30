## 15. P9 «Ops» — `azione_server` con approvazione dal telefono (2026-10-07, ramo `feat/ops-approvazione`)

> **Historical document in Italian.** This section was written in Italian before the project went public and is kept as it was; it is not translated. Newer sections are in English. Do not edit its meaning without a new section that supersedes it.

Aggiunte **retro-compatibili** a §12. Richiesta del proprietario: ERI può fare azioni di
scrittura sul server (riavviare un container…) **solo dopo che lui approva sul
telefono**, con una notifica «Approva» / «Nega» come i permessi di Claude.

### 15.1 Flusso
1. Il modello chiama `azione_server(verbo, argomento)`. **Non esegue nulla**: crea una
   *richiesta di approvazione* in `/data/ops_approvals.sqlite` (`id` uuid hex, `nonce`
   casuale da 128 bit, verbo, argomento, chi la chiede e da quale canale, scadenza
   `OPS_APPROVAL_TTL_S` = 120 s, stato `pending`) e manda una notifica
   categoria `approval` (sempre push): titolo «ERI chiede: riavviare llama-swap?», deep
   link `brain://approvals/<id>`, campo `approval {id, nonce, verb, arg, text, requester,
   expires}` per i tasti. Al modello torna «in attesa, NON è stato eseguito nulla» —
   **senza id né nonce**. Notifica non consegnata → richiesta annullata (fail-closed).
   Richiesta identica già in attesa → nessuna notifica nuova; al massimo 3 in attesa e
   6 richieste nuove ogni 10 minuti per proprietario (anche se negate: niente ciclo
   «chiedi → Nega → richiedi»).
2. L'app mostra la notifica sul canale **Approvazioni** (importanza alta, heads-up,
   sparisce alla scadenza). «Approva» apre il dettaglio e chiede lo **sblocco**
   (`BiometricPrompt` di sistema, `BIOMETRIC_STRONG | DEVICE_CREDENTIAL`; senza blocco
   schermo l'app rifiuta di approvare); «Nega» non chiede nulla. Il corpo apre il
   dettaglio (verbo, bersaglio, chi chiede, conto alla rovescia). La sezione «Notifiche»
   elenca in cima le richieste in attesa.
3. `POST /v1/app/approvals/{id}` `{decision: approve|deny, nonce}` →
   `{id, verb, arg, text, requester, channel, status, expires, expires_in, …}`.
4. Su `approve` il server conia la firma per il broker e chiama via SSH
   `approvato <id> <scadenza> <firma> <verbo> <argomento>`; l'esito (`executed` /
   `failed` con il motivo) arriva come notifica `approval_result` che **sostituisce** la
   domanda, ed entra nella conversazione d'origine se è ancora aperta (riga
   `(Aggiornamento: …)` dell'assistente).

| verbo | argomento | |
|---|---|---|
| `restart` | `llama-swap` `litellm` `mem0-api` `mem0-ingest` `eri-rag-api` `paperless-ngx` | lista `RESTART_OK` del broker |
| `model-load` / `model-unload` | modelli di `MODELLO_SWAP` del broker | freno globale di 300 s nel broker |
| `compose-up` | progetto (`^[A-Za-z0-9_][A-Za-z0-9._-]{0,63}$`) | il broker lo rivalida sull'elenco reale |

Esclusi di proposito: `pi-session` (root per delega), `llama-test`, `prune-images` e
`compose-down` (livello 2), `confirm`.

### 15.2 Endpoint
| | |
|---|---|
| `GET /v1/app/approvals?status=pending&limit=20` | richieste del proprietario, più recenti prima; `nonce` solo per quelle `pending` |
| `GET /v1/app/approvals/{id}` | una richiesta (404 se di un altro proprietario) |
| `POST /v1/app/approvals/{id}` | `{decision, nonce}`; 200 → `approved` (esecuzione in background) o `denied` |

Errori: 401 senza token · 403 `approvals.forbidden` (token non in
`OPS_APPROVER_TOKENS`, token `all`, utente non in `OPS_OWNERS`) · 403 `approvals.nonce`
(al terzo errore la richiesta passa a `cancelled`) · 404 `approvals.not_found` ·
409 `approvals.decided` (uso singolo: transizione atomica `pending → approved|denied`) ·
410 `approvals.expired` · 422 decisione/stato non validi · 503 `approvals.not_configured`.

Stati: `pending` → `approved` → `executed` | `failed`; `pending` → `denied` | `expired` | `cancelled`.

### 15.3 Proprietà di sicurezza
- **Nessuna autoapprovazione dal modello.** L'unico punto che passa una richiesta ad
  `approved` è l'endpoint HTTP, che il modello non può chiamare; il nonce viaggia solo
  nel push cifrato (RFC 8291) e nelle risposte all'app, mai nel testo per il modello,
  nel prompt, nell'archivio delle notifiche (che registra titolo/corpo/link), nei log o
  su WhatsApp. Un «sì» in chat **non** approva: lo strumento non usa il campo `confirm`.
- **Solo il token dell'app.** `OPS_APPROVER_TOKENS` (nomi di token, obbligatoria: vuota =
  funzione spenta) esclude gli altri token di Alice usati da altri agenti (Hermes,
  Open WebUI) che potrebbero essere pilotati da un prompt.
- **Firma per il broker**: `HMAC-SHA256(chiave, "v1|brain-assist|<id>|<verbo>|<argomento>|<scadenza>")`,
  scadenza 60 s (il broker ne accetta al massimo 300), chiave da 32 byte esadecimali in
  un file 600 (`OPS_APPROVAL_KEY_FILE`; collegamento simbolico o permessi larghi → spento).
  Il comando con la firma non va nei log di brain-assist.
- **Broker** (`brain-assist/ops/hermes-ops-approvazione.patch`): verbo `approvato` solo
  per `caller=brain-assist`; `restart` & co. diretti restano rifiutati a brain-assist;
  firma verificata con python (la chiave non passa mai in argv), legata a tutti i campi;
  scadenza passata o oltre 5 min → rifiuto; **uso singolo** con `mkdir` atomico
  dell'id (consumato appena la firma è valida, come `confirm`); riga `APPROVATO` con l'id
  nell'audit, **mai la firma** (anche nei rifiuti delle barriere generali: `logs
  hermes-ops` è leggibile da brain-assist); il verbo interno ripassa da tutte le sue
  liste bianche e dai freni anti-raffica. Chiave assente, 644 o collegamento → rifiuto.
- **Limite dichiarato**: chi esegue codice *dentro* il container di brain-assist ha la
  chiave e può firmare. Il modello di minaccia coperto è il prompt/modello ostile, non il
  container compromesso. Lo sblocco biometrico è garantito dall'app, non verificabile dal
  server. Rafforzamento possibile: firma della decisione con una chiave del Keystore
  legata alla biometria, verificata dal broker con la chiave pubblica del telefono.

### 15.4 Configurazione
| Variabile | Default | |
|---|---|---|
| `OPS_APPROVAL_KEY_FILE` | `/config/ops/approval.key` | stessa chiave del broker; senza, strumento non registrato e endpoint 503 |
| `OPS_APPROVER_TOKENS` | (vuoto) | nomi dei token dell'app che possono approvare, es. `app-alice`; si sommano ai telefoni scelti dalla dashboard (§15.5). Entrambi vuoti = spento |
| `OPS_APPROVAL_TTL_S` | `120` | 30…600 |
| `OPS_APPROVALS_STORE` | `/data/ops_approvals.sqlite` | |
| `OPS_DEVICES_STORE` | `/data/ops_devices.sqlite` | telefoni scelti dalla dashboard (§15.5) |

### 15.5 Telefoni gestiti dalla persona (2026-10-08)
Dashboard → Impostazioni → «Collega l'app» → «Telefoni collegati»: per ogni token due interruttori, «Può chiedere azioni sul server» (solo per `OPS_OWNERS`) e «Può approvare (Conferma/Nega)»; alla creazione di un token, «Usa questo telefono per le approvazioni» (acceso per il primo telefono).

| | |
|---|---|
| `GET /v1/ops-devices[?user_id=]` | `{user_id, can_request_ops, request_open, devices:[{name, id, request, request_source, approve, approve_source}]}`; `*_source` = `env` \| `ui` \| null |
| `PUT /v1/ops-devices/{name}[?user_id=]` | `{request?, approve?}`; tutto spento = riga cancellata |
| `DELETE /v1/ops-devices/{name}` | dopo la revoca del token (la dashboard la chiama subito) |

Regole: lista effettiva = ambiente ∪ archivio; le voci d'ambiente sono di sola lettura (409 `ops_devices.from_env`). **Solo identità OIDC della dashboard** (principal `web:<utente>`), mai un token bearer (403 `ops_devices.web_only`): un agente con un token della persona non può nominarsi approvatore. Ognuno gestisce solo i propri token (mem0-api `GET /v1/mcp-tokens/owned/{user}`, token di servizio: emessi da lui o `app-<utente>-…` col suo scope; altrimenti 404), l'amministratore del registro anche quelli degli altri. Token con scope `all` rifiutati (422). Ogni riga registra proprietario e id del token: un token omonimo di un'altra persona non eredita il ruolo, un token revocato o ricreato esce dalla lista alla lettura successiva. Lista effettiva di chi chiede vuota = tutti i token non-`all` del proprietario possono chiedere (comportamento storico di `OPS_TOKENS`).

Il gruppo `ops` del router riconosce anche le azioni (riavvia, restart, carica/scarica
il modello); `azione_server` è in coda a `CANONICAL`, visibile solo al proprietario (stessi filtri di
§12.2) e solo se configurato. Le rotte push esterne (`/v1/internal/push`) non possono
usare la categoria `approval`.

---

