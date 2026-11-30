[English](configuration.md) · [Indice](README.md)

# Riferimento della configurazione

> **Aggiornare un'installazione italiana: imposta PRIMA `ASSIST_LANG=it`.** La
> lingua predefinita del server ora è l'inglese. Senza `ASSIST_LANG=it` in
> `brain-assist.env` (vedi `ASSIST_LANG` più sotto), dopo l'aggiornamento
> notifiche, riepiloghi, suggerimento al riconoscimento vocale e lingua di
> risposta predefinita passano all'inglese.

**Fonte di verità: [`.env.example`](../../.env.example).** Ogni variabile di quel
file è elencata qui sotto, raggruppata per le intestazioni di sezione di
`.env.example`. Se questa pagina e il file non coincidono, vale il file: correggi
questa pagina.

- `docker-compose.yml` legge `.env`. Le sei variabili marcate
  *sì* (nella sezione Nucleo) sono obbligatorie: il compose non parte senza.
- `brain-assist` **non** legge tutto da `.env`. Nel `docker-compose.yml` il suo
  `env_file` è `brain-assist.env` (percorso in `BRAIN_ASSIST_ENV`, predefinito
  `./brain-assist.env`, facoltativo). Le sezioni intitolate `brain-assist: ...` in
  `.env.example` dicono che le loro variabili vanno in quel file.
- Le impostazioni di istanza si cambiano anche dalla dashboard (Sistema, Istanza).
  Precedenza: una variabile impostata nell'ambiente vince sul valore salvato nella
  dashboard, che vince sul predefinito.
- Le righe commentate (`# VAR=`) sono esempi o predefiniti che puoi attivare. Una
  variabile marcata *no* è facoltativa: un valore vuoto significa che la funzione
  è saltata o spenta.

Versione inglese: [configuration.md](configuration.md). La colonna *Predefinito / esempio*
mostra il valore in `.env.example`; `(vuoto)` significa che il file lo lascia in bianco.
Ogni descrizione è su una riga; i commenti in `.env.example` hanno il dettaglio.

Variabili totali: **300** (103 righe attive, 197 esempi commentati).


## Nucleo (obbligatorio)

| Variabile | Obbligatoria? | Predefinito / esempio | Cosa fa |
|---|---|---|---|
| `POSTGRES_USER` | no | `mem0` | Utente del PostgreSQL incluso |
| `POSTGRES_PASSWORD` | sì | `(placeholder, change it)` | Password del database; docker compose non parte senza |
| `POSTGRES_DB` | no | `mem0` | Nome del database |
| `BRAIN_ADMIN_TOKEN` | sì | (vuoto) | Token amministratore delle API (generarlo con openssl rand -hex 32) |
| `BRAIN_REST_TOKEN` | sì | (vuoto) | Token di servizio con cui i container si parlano |
| `BRAIN_SERVICE_TOKEN_NAMES` | no | `internal-services` | Nomi di token ammessi su /v1/internal/* di mem0-api oltre a BRAIN_REST_TOKEN |
| `REST_AUTH_MODE` | no | `log` (compose); `./install.sh` imposta `enforce` su un'installazione nuova | off, log (avvisa e lascia passare) o enforce (risponde 401). Non impostare `enforce` a mano prima di registrare il token di servizio: `./install.sh --harden` lo fa nell'ordine giusto e torna indietro se qualcosa fallisce |
| `BRAIN_TRUST_IDENTITY_HEADER` | no | `0` | Fidarsi di X-Forwarded-Email; tenerlo a 0 finché davanti all'API non c'è un proxy che autentica |
| `CORS_ORIGINS` | no | `http://localhost:8769` | Origini del browser ammesse a chiamare le API |

## Modello linguistico (compatibile OpenAI)

| Variabile | Obbligatoria? | Predefinito / esempio | Cosa fa |
|---|---|---|---|
| `LLM_BASE_URL` | sì | `http://litellm:4000/v1` | Endpoint compatibile OpenAI, raggiungibile dai container |
| `LLM_MODEL` | sì | `il-tuo-modello` | Nome del modello su quell'endpoint |
| `LLM_API_KEY` | no | (vuoto) | Chiave dell'endpoint; vuota per i server locali |
| `EMBED_MODEL` | sì | `bge-m3` | Modello di embedding; deve dare 1024 dimensioni e non si cambia dopo |
| `COMPOSE_PROFILES` | no | `rerank` | Profilo compose da attivare (qui il reranker) |
| `RERANK_URL` | no | `http://reranker:7997` | Endpoint del reranker; vuoto = nessun rerank |

## Autenticazione (opzionale ma consigliata se esposto)

| Variabile | Obbligatoria? | Predefinito / esempio | Cosa fa |
|---|---|---|---|
| `OIDC_CLIENT_ID` | no | (vuoto) | Client id OIDC del proxy di login brain-auth |
| `OIDC_CLIENT_SECRET` | no | (vuoto) | Client secret OIDC del proxy di login |
| `BRAIN_COOKIE_SECRET` | no | (vuoto) | Segreto dei cookie del proxy di login |

## Connettori per utente

| Variabile | Obbligatoria? | Predefinito / esempio | Cosa fa |
|---|---|---|---|
| `NEXTCLOUD_URL` | no | (vuoto) | URL di Nextcloud (file e cartelle) |
| `INGEST_TLS_VERIFY` | no | `1` | Verifica del certificato TLS dell'ingest verso Paperless, Nextcloud e HiNotes. `0` la spegne (certificato autofirmato su una LAN fidata); un percorso di file usa quel bundle di CA |
| `NEXTCLOUD_USER` | no | (vuoto) | Utente Nextcloud |
| `NEXTCLOUD_PASSWORD` | no | (vuoto) | Password applicazione Nextcloud (non quella di accesso) |
| `NEXTCLOUD_INGEST_PATH` | no | `/` | Cartella Nextcloud da importare |
| `MONICA_URL` | no | (vuoto) | URL di Monica CRM (contatti e ricorrenze) |
| `MONICA_TOKEN` | no | (vuoto) | Token API di Monica |
| `IMMICH_URL` | no | (vuoto) | URL di Immich (metadati delle foto) |
| `IMMICH_API_KEY` | no | (vuoto) | Chiave API di Immich (Account, API Keys) |
| `DAWARICH_URL` | no | (vuoto) | URL di Dawarich (cronologia degli spostamenti) |
| `DAWARICH_TOKEN` | no | (vuoto) | Token API di Dawarich |
| `DAWARICH_HOST` | no | (vuoto) | Header Host, solo se Dawarich sta dietro un reverse proxy |
| `WEARABLES_URL` | no | (vuoto) | URL di Open Wearables (sonno e attività) |
| `WEARABLES_TOKEN` | no | (vuoto) | Token di Open Wearables |
| `WEARABLES_USER_ID` | no | (vuoto) | Id utente di Open Wearables |
| `HINOTES_URL` | no | (vuoto) | URL di HiNotes (trascrizioni vocali) |
| `HINOTES_EMAIL` | no | (vuoto) | E-mail dell'account HiNotes |
| `HINOTES_PASSWORD` | no | (vuoto) | Password dell'account HiNotes |
| `ERI_PUSH_URL` | no | (vuoto) | URL del webhook per le notifiche proattive (brain-assist `/v1/internal/push/<rotta>`; si legge ancora il vecchio nome `HERMES_PUSH_URL`) |
| `ERI_PUSH_SECRET` | no | (vuoto) | Segreto HMAC del webhook delle notifiche proattive (si legge ancora il vecchio nome `HERMES_PUSH_SECRET`) |

## Connettori condivisi (una istanza per tutto il deployment)

| Variabile | Obbligatoria? | Predefinito / esempio | Cosa fa |
|---|---|---|---|
| `PAPERLESS_URL` | no | (vuoto) | URL di Paperless-ngx (documenti scansionati) |
| `PAPERLESS_TOKEN` | no | (vuoto) | Token API di Paperless-ngx |
| `SIYUAN_URL` | no | (vuoto) | URL di SiYuan (wiki) |
| `SIYUAN_TOKEN` | no | (vuoto) | Token API di SiYuan |
| `AFFINE_URL` | no | (vuoto) | URL di AFFiNE (note e lavagne) |
| `AFFINE_TOKEN` | no | (vuoto) | Token API di AFFiNE |
| `AFFINE_WORKSPACE_ID` | no | (vuoto) | Id del workspace AFFiNE |

## Identità (chi è «tu», quando nessuno lo dice)

| Variabile | Obbligatoria? | Predefinito / esempio | Cosa fa |
|---|---|---|---|
| `BRAIN_DEFAULT_USER` | no | `nomeutente` | Utente a cui vanno le richieste senza user_id; deve esistere nel registro |
| `BRAIN_OWNER_NAME` | no | (vuoto) | Nome del proprietario nei testi (vuoto = nome nel registro) |

## brain-assist: valori dell installazione (vanno in brain-assist.env)

| Variabile | Obbligatoria? | Predefinito / esempio | Cosa fa |
|---|---|---|---|
| `OPS_SSH_TARGET` | no | `root@192.0.2.10` | Host SSH del broker ops; vuoto = strumenti ops spenti |
| `WEATHER_HOME_NAME` | no | `(example in file)` | Città di casa per il meteo senza coordinate |
| `WEATHER_HOME_LAT` | no | `(example in file)` | Latitudine di casa |
| `WEATHER_HOME_LON` | no | `(example in file)` | Longitudine di casa |
| `WEATHER_DEFAULT_LOCATION` | no | (vuoto) | Località del meteo di ERI se diversa da WEATHER_HOME_NAME |
| `OVERPASS_URL` | no | `https://overpass-api.de/api/interpreter` | Endpoint Overpass per i luoghi vicini |
| `NOMINATIM_URL` | no | `https://nominatim.openstreetmap.org` | Endpoint Nominatim per gli indirizzi; vuoto = nessun indirizzo |
| `OSRM_URL` | no | (vuoto) | Endpoint OSRM; vuoto = tempi di percorrenza stimati |
| `OSM_USER_AGENT` | no | `second-brain-eri/1.0` | User-Agent per i servizi OSM (come chiede la loro policy) |
| `NOMINATIM_EMAIL` | no | (vuoto) | Contatto facoltativo per il Nominatim pubblico |
| `HERE_DAWARICH_MAX_AGE_H` | no | `12` | I punti Dawarich più vecchi di questo sono ignorati (ripiego: casa) |
| `HERE_PHONE_LOCATION` | no | `1` | 0 = non chiedere mai la posizione ai telefoni |
| `HA_NOISE_EXTRA` | no | (vuoto) | Regex delle entità Home Assistant da nascondere |
| `HA_DENY_EXTRA` | no | (vuoto) | Regex di entità di sicurezza in più (marche di centrale/telecamere), mai visibili né comandabili |
| `TURN_DRAIN_S` | no | `30` | Allo spegnimento attende questi secondi le risposte in corso |
| `BRAIN_HOUSEHOLD_NAMES` | no | (vuoto) | Nomi extra che attivano il Brain, oltre al registro |
| `STT_PARTIALS_MS` | no | `1000` | Testo provvisorio del parlato ogni N ms; 0 = solo il testo finale |
| `MODEL_BYOK` | no | `all` | Chi può aggiungere una propria chiave di modelli cloud: all, owners o off |
| `PAID_GEMINI_API` | no | (vuoto) | URL base Gemini alternativo, per i test o un proxy |
| `PAID_MISTRAL_API` | no | (vuoto) | URL base Mistral alternativo, per i test o un proxy |
| `PAID_PROMPT_CACHE` | no | `on` | Cache del prompt dei modelli a pagamento (Anthropic diretto, modelli `anthropic/` di OpenRouter); `off` la spegne per ogni chiave (ogni chiave ha anche un interruttore in Modelli) |
| `PAID_OPENROUTER_DATA_COLLECTION` | no | `deny` | Chiavi OpenRouter: `deny` invia `provider.data_collection=deny` (solo provider che non conservano né addestrano sui prompt); `allow` non invia nulla. Ogni chiave ha il suo interruttore in Modelli. Non sceglie il paese dell'host |
| `PAID_OPENROUTER_ZDR` | no | `off` | Chiavi OpenRouter: `on` invia `provider.zdr=true` (solo endpoint a zero retention; alcuni modelli smettono di funzionare, es. quelli serviti solo da Alibaba). Interruttore per chiave in Modelli |
| `PAID_PRICES_AUTO` | no | `on` | Aggiorna i prezzi dei modelli a pagamento dalle fonti (catalogo OpenRouter, file prezzi di LiteLLM); `off` = solo i prezzi scritti a mano |
| `PAID_PRICES_REFRESH_S` | no | `21600` | Secondi tra due aggiornamenti dei prezzi (minimo 600) |
| `PAID_PRICES_SANITY_X` | no | `10` | Una variazione di prezzo oltre N volte (su o giù) resta in attesa finché il proprietario non la conferma |
| `PAID_PRICES_OPENROUTER_URL` | no | (vuoto) | URL alternativo del catalogo OpenRouter, per i test o un proxy |
| `PAID_PRICES_LITELLM_URL` | no | (vuoto) | URL alternativo del file prezzi LiteLLM, per i test o un proxy |
| `BRAIN_SHARED_SCOPE` | no | `family` | Cassetto dei dati condivisi da più persone (es. il mutuo); va scelto al primo avvio |
| `BRAIN_PRIMARY_USER` | no | (vuoto) | Solo al primo avvio: id dell'amministratore inserito nel registro vuoto |
| `BRAIN_PRIMARY_NAME` | no | (vuoto) | Solo al primo avvio: nome dell'amministratore |
| `BRAIN_PRIMARY_EMAIL` | no | (vuoto) | Solo al primo avvio: e-mail dell'amministratore |
| `BRAIN_AGENT_USER` | no | (vuoto) | Solo al primo avvio: id dell'utente agente AI |
| `BRAIN_AGENT_NAME` | no | (vuoto) | Solo al primo avvio: nome dell'agente AI |
| `BRAIN_INSIGHTS_ENABLED` | no | `0` | Insight notturni in home (spenti di default) |
| `SPACES_ENABLED` | no | `0` | Spazi di lavoro; spento = ogni richiesta resta nello spazio personale; cambiarlo su mem0-api, eri-rag-api e brain-assist insieme |
| `TRASH_RETENTION_DAYS` | no | `30` | Giorni in cui ticket e chat eliminati restano nel cestino (da 1 a 3650) |
| `PROJECT_MOVES_STORE` | no | (vuoto) | File del registro degli spostamenti di progetto; vuoto = accanto a CHAT_HISTORY_STORE |

## Instradamento (quale documento appartiene a chi)

| Variabile | Obbligatoria? | Predefinito / esempio | Cosa fa |
|---|---|---|---|
| `INGEST_USER` | no | `nomeutente` | Proprietario predefinito dei documenti importati |
| `NC_USER_RULES` | no | (vuoto) | Regole cartella Nextcloud di primo livello → utente (solo per gli account condivisi) |
| `NC_SHARED_ACCOUNTS` | no | (vuoto) | Account Nextcloud condivisi, a cui si applicano le regole di cartella |
| `PAPERLESS_USER_MAP` | no | (vuoto) | Mappa dei proprietari Paperless, utente_brain=utente_paperless |
| `PAPERLESS_TAG_USERS` | no | (vuoto) | Override esplicito: instrada i documenti Paperless per tag |
| `PAPERLESS_UNOWNED_USER` | no | (vuoto) | Proprietario dei documenti Paperless senza proprietario; vuoto = INGEST_USER |
| `PAPERLESS_UNMATCHED` | no | `quarantine` | Proprietario non in mappa: quarantine (non indicizzato) o un utente |
| `AFFINE_WS_OWNERS` | no | (vuoto) | Id dei workspace AFFiNE agli utenti, utente=ws-id |
| `CALDAV_OWNER` | no | (vuoto) | Proprietario della credenziale predefinita dei connettori a utente singolo; vuoto = BRAIN_DEFAULT_USER |
| `CALDAV_FAMILY_CALENDARS` | no | (vuoto) | Agende di CALDAV_OWNER condivise con BRAIN_SHARED_SCOPE |
| `SIYUAN_OWNER` | no | (vuoto) | Proprietario dei taccuini SiYuan non mappati dalla dashboard |
| `MONICA_OWNER` | no | (vuoto) | Proprietario dei dati di Monica |
| `IMMICH_OWNER` | no | (vuoto) | Proprietario dei dati di Immich |
| `DAWARICH_OWNER` | no | (vuoto) | Proprietario dei dati di Dawarich |
| `WEARABLES_OWNER` | no | (vuoto) | Proprietario dei dati di Open Wearables |
| `WEALTHFOLIO_OWNER` | no | (vuoto) | Proprietario dei dati del connettore Wealthfolio |
| `HINOTES_OWNER` | no | (vuoto) | Proprietario dei dati di HiNotes |

## Servizi inclusi nel compose

| Variabile | Obbligatoria? | Predefinito / esempio | Cosa fa |
|---|---|---|---|
| `MONICA_APP_KEY` | no | (vuoto) | Chiave applicativa di Monica (php artisan key:generate) |
| `MONICA_DB_PASSWORD` | no | (vuoto) | Password del database di Monica |
| `MONICA_DB_ROOT_PASSWORD` | no | (vuoto) | Password root del database di Monica |
| `MONICA_DAV_EMAIL` | no | (vuoto) | Account CalDAV per sincronizzare i contatti di Monica |
| `LITELLM_MASTER_KEY` | no | (vuoto) | Chiave master di LiteLLM, se usi LiteLLM |
| `OLLAMA_BASE_URL` | no | (vuoto) | URL di Ollama, se ne tieni uno affiancato |

## Integrazioni facoltative

| Variabile | Obbligatoria? | Predefinito / esempio | Cosa fa |
|---|---|---|---|
| `ASSIST_INTERNAL_TOKEN` | no | (vuoto) | Token con cui mem0-api legge i task tramite brain-assist; stesso valore di INTERNAL_TOKEN di brain-assist |
| `HC_PING_URL_INGEST` | no | (vuoto) | URL di heartbeat richiamato a ogni ciclo di ingest (healthchecks.io o simili) |
| `GRAPHIFY_LLM_KEY` | no | (vuoto) | Chiave dell'LLM usato dal grafo del codice |
| `SIYUAN_PROJECTS_NOTEBOOK_ID` | no | (vuoto) | Taccuino SiYuan che ospita le schede progetto |
| `PDF_TEXT_ENGINE` | no | `pymupdf` | Estrattore testo PDF; vuoto o auto = default permissivo; pymupdf richiede un'immagine costruita in proprio |
| `MSG_ENGINE` | no | `extract-msg` | Estrattore dei .msg di Outlook; vuoto o auto = default permissivo; extract-msg richiede un'immagine costruita in proprio |
| `OCR_MAX_SIDE` | no | `3000` | Lato più lungo (px) delle immagini mandate all'OCR; 0 o vuoto = spento |

## Web chat in the dashboard (SPEC §16, "Web chat")

| Variabile | Obbligatoria? | Predefinito / esempio | Cosa fa |
|---|---|---|---|
| `ASSIST_PROXY_SECRET` | no | (vuoto) | Segreto condiviso da dashboard e brain-assist per la web chat; vuoto = la chat non può autenticare |
| `ASSIST_PROXY_IDENTITIES` | no | (vuoto) | Mappa e-mail → scope, usata solo se il registro rifiuta la ricerca |
| `ERI_APP_OIDC_CLIENT_ID` | no | (vuoto) | Client OIDC pubblico per «Accedi con Pocket ID» nelle app e nella CLI |
| `ERI_APP_OIDC_NAME` | no | `Pocket ID` | Etichetta del pulsante di accesso |
| `ERI_AUTH_PROVIDERS` | no | `(JSON example in file)` | Provider OIDC aggiuntivi, come lista JSON |
| `OIDC_SUB_MAP` | no | (vuoto) | Subject id del provider all'utente; controllata per prima |
| `OIDC_SCOPE_MAP` | no | (vuoto) | E-mail → scope; controllata dopo il registro |
| `OIDC_REQUIRE_SUB` | no | `0` | 1 = conta solo OIDC_SUB_MAP |
| `OIDC_DEFAULT_SCOPE` | no | (vuoto) | Scope delle identità non mappate; vuoto (consigliato) = 401 |
| `ASSIST_LAN_EMAIL` | no | (vuoto) | E-mail registrata con cui chattano i visitatori della LAN (spento di default) |
| `ASSIST_LAN_IDENTITY` | no | `0` | Lato brain-assist dell'identità LAN; servono entrambe le impostazioni |
| `ASSIST_ALLOWED_ORIGINS` | no | (vuoto) | Origini extra ammesse a usare l'identità a cookie della chat |
| `TOOL_OUTPUT_MAX_CHARS` | no | `6000` | Caratteri massimi di un risultato di strumento rimandato al modello |
| `TOOL_OUTPUT_MAX_CHARS_OVERRIDES` | no | (vuoto) | Limiti per strumento, es. read_url=5000 |
| `SKILLS_MAX_CHARS` | no | `20000` | Dimensione massima di una skill salvata (caratteri) |
| `SKILLS_ALWAYS_MAX_CHARS` | no | `6000` | Dimensione massima di una skill sempre attiva (caratteri) |
| `SKILLS_ALWAYS_BUDGET` | no | `12000` | Budget totale delle skill sempre attive di una persona (caratteri) |
| `SKILLS_IMPORT_MAX_BYTES` | no | `131072` | SKILL.md più grande importabile da URL (byte) |
| `SKILLS_HUB_URL` | no | (vuoto) | Indice dell'hub di skill (repo GitHub o URL) per il catalogo; vuoto = solo le skill installate |
| `ASSIST_REASONING_MODEL` | no | (vuoto) | Modello dietro il pulsante Ragiona della chat; vuoto = pulsante nascosto |
| `ASSIST_REASONING_LEVELS` | no | (vuoto) | Livelli di ragionamento di «Automatico» come alias (`low=eri-low,medium=eri-medium,high=eri-high`); vuoto = solo il pulsante |
| `ASSIST_REASONING_DEFAULT_LEVEL` | no | (vuoto) | Livello predefinito; ignorato se non è un livello |
| `ASSIST_REASONING_PARAMS` | no | (vuoto) | Ragionamento di «Automatico» come parametri della richiesta su un solo modello (JSON, SPEC §37.3.2); vince su `ASSIST_REASONING_LEVELS` |
| `ASSISTANT_NAME` | no | (vuoto) | Nome dell'assistente nelle app di chat |

## Instance settings (dashboard: Sistema → Istanza)

| Variabile | Obbligatoria? | Predefinito / esempio | Cosa fa |
|---|---|---|---|
| `ASSIST_TZ` | no | (vuoto) | Fuso orario; vuoto = TZ, poi UTC |
| `ASSIST_MODEL` | no | `eri-tastiera` | Alias del modello di chat (LiteLLM) |
| `ASSIST_MODEL_DEEP` | no | `eri-high` | Alias del modello di ragionamento |
| `ASSIST_MODELS_ALLOWED` | no | (vuoto) | Modelli che un client può richiedere; vuoto = i due sopra più i predefiniti |
| `STT_MODEL` | no | `whisper-1` | Alias del modello di trascrizione vocale |
| `STT_VOCABULARY` | no | (vuoto) | Parole da privilegiare nel riconoscimento vocale |
| `STT_PROMPT` | no | (vuoto) | Prompt Whisper personalizzato; impostato ma vuoto = nessun prompt |
| `STT_HINTS` | no | `1` | 0 = non inviare mai una frase di contesto alla trascrizione |
| `TTS_MODEL` | no | `tts-1` | Modello di sintesi vocale |
| `TTS_VOICE` | no | `alloy` | Voce di sintesi vocale |

## brain-assist: cronologia delle conversazioni (SPEC §16)

| Variabile | Obbligatoria? | Predefinito / esempio | Cosa fa |
|---|---|---|---|
| `CHAT_HISTORY_STORE` | no | `/data/history.sqlite` | File SQLite della cronologia delle conversazioni |
| `CHAT_HISTORY_RETENTION_DAYS` | no | `0` | Giorni di conservazione delle chat; 0 = per sempre (ogni utente può cambiarlo) |
| `CHAT_HISTORY_AUTO_TITLE` | no | `on` | Titoli automatici delle chat (on o off) |
| `CHAT_HISTORY_TITLE_MODEL` | no | (vuoto) | Modello per i titoli; vuoto = ASSIST_MODEL |
| `CHAT_HISTORY_WA_SPLIT` | no | `daily` | Come dividere le conversazioni WhatsApp: daily, idle o none |
| `CHAT_HISTORY_WA_IDLE_S` | no | `21600` | Pausa (secondi) che apre una nuova conversazione WhatsApp |
| `CHAT_HISTORY_API_MODE` | no | `always` | Quando l'API salva la cronologia: always o header |
| `CHAT_HISTORY_SECRETARY_PROJECT` | no | `Secretary` | Nome del progetto usato per le chat della segretaria |

## brain-assist: budget del contesto e condensazione (SPEC §34)

| Variabile | Obbligatoria? | Predefinito / esempio | Cosa fa |
|---|---|---|---|
| `CONTEXT_CONDENSE_AT` | no | `0.80` | Quota della finestra che fa condensare la storia |
| `CONTEXT_KEEP_TURNS` | no | `4` | Turni tenuti alla lettera |
| `CONTEXT_MAX_TURNS` | no | `40` | Tetto dei turni alla lettera (0 = solo il budget) |
| `CONTEXT_MAX_TOKENS_CLOUD` | no | `262144` | Stesso tetto per i modelli a pagamento/cloud (configurabile, es. 1000000) |
| `CONTEXT_MARGIN_CLOUD` | no | `0` | Margine di sicurezza dei modelli cloud (locali: `CONTEXT_MARGIN`) |
| `CONTEXT_MAX_TOKENS` | no | `32768` | Tetto alla finestra effettivamente usata (0 = quella del modello) |
| `CONTEXT_WINDOW_DEFAULT` | no | `32768` | Dimensione della finestra di un modello senza dati |
| `CONTEXT_WINDOWS` | no | (vuoto) | Dimensione della finestra per modello, es. eri-tastiera=32768 |
| `CONTEXT_WINDOW_LOOKUP` | no | `on` | Legge max_input_tokens da LiteLLM /model/info |
| `CONDENSE_MODEL` | no | (vuoto) | Modello che condensa; vuoto = modello dei titoli, poi ASSIST_MODEL |
| `CONDENSE_TIMEOUT_S` | no | `120` | Timeout (secondi) di una chiamata di condensazione |
| `CONTEXT_SUMMARY_TOKENS` | no | `1200` | Dimensione del riassunto, in token |
| `CONTEXT_CONDENSE_INPUT_CHARS` | no | `24000` | Caratteri massimi in ingresso alla chiamata di condensazione |
| `CONTEXT_BG_CONDENSE` | no | `on` | Condensa in background dopo il turno (off = durante il turno) |
| `CONTEXT_PRECONDENSE_AT` | no | `0.70` | Quota della finestra che avvia la condensazione in background |
| `CONTEXT_BG_CONCURRENCY` | no | `2` | Condensazioni in background in parallelo |
| `CONTEXT_CONDENSE_BACKOFF_S` | no | `60` | Attesa dopo una condensazione fallita; raddoppia a ogni fallimento |
| `CONTEXT_CONDENSE_BACKOFF_MAX_S` | no | `3600` | Tetto di quell'attesa (secondi) |
| `CONTEXT_WINDOW_REFRESH_S` | no | `600` | Ogni quanti secondi le finestre vengono aggiornate da LiteLLM |

I cinque limiti del contesto (`CONTEXT_MAX_TOKENS`, `CONTEXT_MAX_TOKENS_CLOUD`, `CONTEXT_MARGIN`, `CONTEXT_MARGIN_CLOUD`, `CONTEXT_CONDENSE_AT`) si impostano anche nelle impostazioni web (Sistema > Modelli); il valore salvato lì prevale sull'ambiente.

Lo stesso `CONTEXT_CONDENSE_AT` (e i due margini) decide anche quando ERI Code compatta la sessione: brain-assist li passa al code-runner a ogni avvio di sessione, messaggio e cambio modello (SPEC §372). La finestra resta quella del provider; `CODE_CONTEXT_MARGIN` del runner vale solo se brain-assist non invia l'impostazione. Ridistribuisci brain-assist e code-runner insieme.


## brain-assist: artifacts (docs/brain-assist/SPEC.md §18)

| Variabile | Obbligatoria? | Predefinito / esempio | Cosa fa |
|---|---|---|---|
| `ARTIFACTS_STORE` | no | (vuoto) | Database degli artifact; vuoto = accanto a CHAT_HISTORY_STORE |
| `ARTIFACT_CLIENTS` | no | `chat,app` | Client che ricevono lo strumento artifact |
| `ARTIFACT_MAX_BYTES` | no | `300000` | Dimensione massima di una versione di artifact |
| `ARTIFACT_MAX_VERSIONS` | no | `30` | Versioni massime per artifact; oltre si eliminano le più vecchie tranne la v1 |
| `ARTIFACT_VERSION_PER_TURN` | no | `1` | Le modifiche di un turno finiscono in una sola versione (`0` = una versione per modifica) |
| `ARTIFACT_MAX_PER_CONVERSATION` | no | `50` | Artifact massimi per conversazione |
| `ARTIFACT_MAX_TOKENS` | no | `8000` | Token massimi che un passo può generare per un artifact |
| `ARTIFACT_MAX_FILE_BYTES` | no | `20971520` | Dimensione massima di un artifact binario, es. un PDF convertito |

## brain-assist: file allegati e conversione (SPEC §81)

| Variabile | Obbligatoria? | Predefinito / esempio | Cosa fa |
|---|---|---|---|
| `FILE_TEXT_CHARS` | no | `48000` | Testo degli allegati mostrato al modello in un turno |
| `FILE_TEXT_WINDOW_SHARE` | no | `0.35` | Mai oltre questa quota della finestra di contesto |
| `FILE_TEXT_KEEP_CHARS` | no | `200000` | Testo estratto tenuto in memoria per ogni file |
| `CONVERT_URL` | no | (vuoto) | URL del convertitore di documenti; vuoto = nessuno strumento convert_file |
| `CONVERT_MAX_BYTES` | no | `26214400` | Dimensione massima di un file da convertire |
| `CONVERT_TIMEOUT_S` | no | `90` | Timeout di conversione (secondi) |
| `CONVERT_CONCURRENCY` | no | `1` | Conversioni in parallelo |
| `OFFICE_MAX_CHARS` | no | `200000` | `create_office_file`: caratteri massimi del corpo di un documento Word (SPEC §435) |
| `OFFICE_MAX_SHEETS` | no | `20` | `create_office_file`: fogli massimi di una cartella Excel |
| `OFFICE_MAX_CELLS` | no | `100000` | `create_office_file`: celle massime di una cartella Excel |
| `OFFICE_MAX_SLIDES` | no | `60` | `create_office_file`: diapositive massime di una presentazione |
| `CONVERT_PAPER` | no | `a4` | Formato carta: a4 o letter |
| `SB_CONVERT_MEM_LIMIT` | no | `1g` | Limite di memoria del container gotenberg |

## mem0-api: connector secrets encrypted at rest

| Variabile | Obbligatoria? | Predefinito / esempio | Cosa fa |
|---|---|---|---|
| `CONNECTOR_KEY_FILE` | no | vuoto; `./install.sh` imposta `/run/secrets/connectors/connector.key` su un'installazione nuova | File della chiave che cifra a riposo i segreti dei connettori |
| `CONNECTOR_ENCRYPTION` | no | `warn`; `required` su un'installazione nuova | off, warn (avvisa all'avvio) o required (non parte senza chiave o con segreti in chiaro) |

## brain-assist: connectable MCP servers (SPEC §19)

| Variabile | Obbligatoria? | Predefinito / esempio | Cosa fa |
|---|---|---|---|
| `MCP_SECRET_KEY` | no | (vuoto) | Chiave che cifra i segreti di autenticazione MCP (chiave Fernet o frase di 32+ caratteri) |
| `MCP_SECRET_KEY_FILE` | no | (vuoto) | Stessa chiave letta da un file (preferito) |
| `MCP_ALLOWED_NETWORKS` | no | (vuoto) | Reti CIDR che il filtro SSRF lascia passare (LAN, rete Docker) |
| `MCP_ALLOWED_HOSTS` | no | (vuoto) | Nomi host che il filtro SSRF lascia passare |
| `MCP_OWNERS` | no | (vuoto) | Chi può aggiungere, modificare o cancellare server MCP; vuoto = MAIL_OWNERS |

## brain-assist: multi-user rules (audit 2026-10-11, SPEC §31)

| Variabile | Obbligatoria? | Predefinito / esempio | Cosa fa |
|---|---|---|---|
| `CODE_TOKEN_NAMES` | no | (vuoto) | Nomi di token che contano come client ERI Code del proprietario (vuoto = schemi di nome predefiniti) |
| `CODE_LOCAL_LLM` | no | `0` | 1 = le chiamate al modello della CLI eri passano da code-egress |
| `CODE_EGRESS_URL` | no | `http://code-egress:8080/v1` | Endpoint di code-egress per il relay del modello locale |
| `CODE_PERMISSION_BYPASS` | no | `0` | code-runner: bypass dei permessi per le sessioni solo nella sandbox |
| `CODE_FULL_ACCESS` | no | `0` | Accesso completo di ERI Code (rete, GitHub, MCP) con approvazione dal telefono per le azioni rischiose |
| `CODE_FULL_ACCESS_OWNER` | no | `<user-id>` | L'unico profilo che può aprire sessioni ad accesso completo |
| `CODE_GITHUB_TOKEN_FILE` | no | (vuoto) | File con il token GitHub a grana fine (letto solo da code-runner) |
| `CODE_MCP_TOKEN_FILE` | no | (vuoto) | File con il bearer MCP (letto solo da code-egress) |
| `CODE_GITHUB_USER_NAME` | no | (vuoto) | Nome dell'autore git dei commit fatti da ERI Code |
| `CODE_GITHUB_USER_EMAIL` | no | (vuoto) | E-mail dell'autore git di quei commit |
| `CODE_MCP_BRAIN_URL` | no | (vuoto) | Upstream MCP del Brain come lo vede code-egress |
| `CODE_MCP_CODING_URL` | no | (vuoto) | Upstream MCP di coding come lo vede code-egress |
| `CODE_MCP_AGENTMEMORY_URL` | no | (vuoto) | URL del gateway agentmemory raggiunto dalla sandbox |
| `CODE_PI_EXTRA_DIR` | no | (vuoto) | Cartella dell'host con file di contesto extra copiati nell'agente della sandbox |
| `CODE_FORKS_EXTRA_REPOS` | no | (vuoto) | Repo principali fuori dalla radice dei progetti i cui fork stanno dentro (percorsi assoluti) |
| `CODE_FORKS_STALE_DAYS` | no | `30` | Giorni senza attività prima che un fork sia segnato come abbandonato |
| `CODE_FORKS_GRACE_H` | no | `6` | Ore dopo l'ultima attività prima che un fork provato unito sia considerato tale |
| `CODE_FORKS_AUTOCLEAN` | no | `0` | Pulizia giornaliera dei fork uniti e puliti (spenta di default) |
| `CODE_FORKS_AUTOCLEAN_INTERVAL_S` | no | `86400` | Intervallo (secondi) di quella pulizia |
| `CODE_FORKS_TRASH_DAYS` | no | `30` | Giorni prima che i cloni dei fork nel cestino vengano cancellati |
| `CODE_TOOLCHAINS_DIR` | no | (vuoto) | Cartella dell'host con i toolchain condivisi in sola lettura (SPEC §135), montata in /opt/eri-toolchains in ogni sandbox; la riempie `code-runner/scripts/toolchains_fill.py`; vuota o assente = spento |
| `CODE_TOOLCHAINS_RUNNER_DIR` | no | (= `CODE_TOOLCHAINS_DIR`) | Dove code-runner vede quella cartella (montarla in sola lettura) |
| `CODE_TOOLCHAINS_NPM_SEED_MB` | no | `2048` | Cache npm calda più grande che si copia nella cache scrivibile di una sessione |
| `CODE_SANDBOX_PATH` | no | (default Debian) | Il PATH dell'immagine sandbox; i toolchain vengono aggiunti dopo |
| `CODE_PYTHON` | no | `1` | Lo strumento `python` di ERI Chat sul runner (SPEC §158); `0` = `/python/run` risponde 503 |
| `CODE_PYTHON_MEM` / `CODE_PYTHON_CPUS` / `CODE_PYTHON_PIDS` | no | `1536m` / `2` / `128` | Limiti di un'esecuzione `python` (memoria = swap, niente rete) |
| `CODE_PYTHON_TIMEOUT_S` / `CODE_PYTHON_MAX_TIMEOUT_S` | no | `30` / `120` | Tempo predefinito e massimo di un'esecuzione |
| `CODE_PYTHON_POOL` / `CODE_PYTHON_CONCURRENCY` | no | `1` / `2` | Worker caldi tenuti pronti (0–4); esecuzioni insieme |
| `CODE_PYTHON_PACKAGES` | no | numpy, pandas, python-dateutil, matplotlib, numpy-financial, openpyxl, tzdata, scipy, sympy, statsmodels, scikit-learn, networkx, seaborn, pint, tabulate, beautifulsoup4, lxml, pypdf, reportlab, python-docx, python-pptx, xlsxwriter | Installati offline dalle wheel dei toolchain (solo quelli presenti) |
| `CODE_PYTHON_SCRATCH_DAYS` | no | `7` | Per quanto si tengono i file `python` di una conversazione |
| `PYTHON_TOOL` | no | `1` | brain-assist: offre lo strumento `python` quando il runner è configurato; `0` = spento |
| `PYTHON_TOOL_TIMEOUT_S` | no | `30` | brain-assist: tempo predefinito di un'esecuzione `python` |
| `LOCATION_SHARE_DEFAULT_USERS` | no | (vuoto) | Utenti la cui posizione attuale è condivisa per default |
| `HA_ALLOWED_URLS` | no | (vuoto) | URL di Home Assistant ammessi per i connettori personali |
| `HOME_OWNERS` | no | (vuoto) | Utenti con pieno accesso a Home Assistant (vuoto = MAIL_OWNERS) |
| `HOME_PARTNER_DOMAINS` | no | `light,climate,media_player` | Domini di entità che il partner può controllare |
| `HOME_PARTNER_AREAS` | no | (vuoto) | Aree che il partner può controllare; vuoto = tutte tranne quelle private |
| `HOME_PRIVATE_AREAS` | no | `(example in file)` | Aree nascoste al partner |
| `HOME_PARTNER_ENTITIES` | no | (vuoto) | Id di entità extra che il partner può controllare |
| `HOME_PERSONAL_PATTERN` | no | (vuoto) | Regex extra delle entità personali (telefono) |
| `MCP_ENABLED` | no | `1` | Attiva i server MCP (1) |
| `MCP_STORE` | no | `/data/mcp.sqlite` | File SQLite del registro MCP |
| `MCP_TOOLS_TTL_S` | no | `3600` | Secondi prima che la lista degli strumenti venga aggiornata in background |
| `MCP_MAX_TOOLS` | no | `40` | Strumenti MCP offerti per turno |
| `MCP_MAX_SERVERS` | no | `20` | Server MCP per account |
| `MCP_RESULT_MAX_CHARS` | no | `4000` | Caratteri massimi di un risultato MCP |
| `MCP_USER_CONNECTORS` | no | `(example in file)` | Server di strumenti OpenAPI che agiscono come chi chiama (connettore=URL base, `;header=Nome` facoltativo per inviare il token nell'intestazione che il server legge, SPEC §640); solo operatore |

## brain-assist: connector credential broker (SPEC §32)

| Variabile | Obbligatoria? | Predefinito / esempio | Cosa fa |
|---|---|---|---|
| `MCP_BROKER_TRUSTED` | no | `(example in file)` | URL base dei server di strumenti fidati a ricevere le credenziali dei connettori di chi chiama |
| `MCP_BROKER_IDENTITY` | no | `all` | A chi va l'identità firmata di chi chiama: all, trusted o off |
| `MCP_BROKER_TTL_S` | no | `120` | Durata (secondi) dell'identità firmata |
| `MCP_BROKER_KEY_FILE` | no | `/data/broker_ed25519.pem` | Chiave di firma Ed25519 (PEM, creata 0600 al primo uso) |

## brain-assist: per-person mailboxes (SPEC §32.4)

| Variabile | Obbligatoria? | Predefinito / esempio | Cosa fa |
|---|---|---|---|
| `MAIL_LEGACY_OWNER` | no | (vuoto) | Proprietario della configurazione himalaya del deployment (altrimenti primo di MAIL_OWNERS, poi utente primario) |
| `MAIL_RUNTIME_DIR` | no | `/tmp/brain-assist-mail` | Dove vengono generate le configurazioni mail per persona (senza segreti, 0700) |
| `MAIL_EXTRA_IMAP_PORTS` | no | (vuoto) | Porte IMAP extra ammesse oltre a 993 e 143 |
| `MAIL_EXTRA_SMTP_PORTS` | no | (vuoto) | Porte SMTP extra ammesse oltre a 465 e 587 |

## brain-assist: ERI Code forge connections (SPEC §25.13)

| Variabile | Obbligatoria? | Predefinito / esempio | Cosa fa |
|---|---|---|---|
| `CODE_FORGE_HOSTS` | no | (vuoto) | Host ammessi come privati o in http semplice (es. forgejo) |
| `CODE_FORGE_DEFAULT_URL` | no | (vuoto) | Precompilazione della scheda Forgejo |
| `CODE_FORGE_DEFAULT_PUBLIC_URL` | no | (vuoto) | URL pubblico dell'istanza Forgejo |
| `CODE_GITHUB_API` | no | `https://api.github.com` | URL delle API GitHub (per GitHub Enterprise) |
| `CODE_GITHUB_WEB` | no | `https://github.com` | URL web di GitHub |

## brain-assist: «Connetti GitHub», one GitHub App for everyone (SPEC §89)

| Variabile | Obbligatoria? | Predefinito / esempio | Cosa fa |
|---|---|---|---|
| `GITHUB_APP_ID` | no | (vuoto) | Id dell'unica GitHub App usata da tutti |
| `GITHUB_APP_SLUG` | no | (vuoto) | Nome nell'URL dell'App (github.com/apps/slug) |
| `GITHUB_APP_CLIENT_ID` | no | (vuoto) | Client ID dell'App |
| `GITHUB_APP_PRIVATE_KEY_FILE` | no | (vuoto) | Chiave privata .pem montata (oppure GITHUB_APP_PRIVATE_KEY) |
| `GITHUB_APP_CLIENT_SECRET_FILE` | no | (vuoto) | Client secret da file (oppure GITHUB_APP_CLIENT_SECRET) |
| `GITHUB_APP_WEBHOOK_SECRET_FILE` | no | (vuoto) | Segreto del webhook da file (oppure GITHUB_APP_WEBHOOK_SECRET) |
| `GITHUB_APP_CALLBACK_URL` | no | (vuoto) | URL https pubblico della dashboard, usato come callback |
| `GITHUB_APP_OWNER` | no | (vuoto) | Account che possiede l'App (mostrato agli admin) |
| `MCP_SCHEMA_MAX_CHARS` | no | `4000` | Dimensione massima dello schema di uno strumento MCP (caratteri) |
| `MCP_DESCRIPTION_MAX_CHARS` | no | `500` | Lunghezza massima della descrizione di uno strumento MCP |
| `MCP_MAX_RESPONSE_BYTES` | no | `2000000` | Dimensione massima di una risposta MCP (byte) |
| `MCP_SESSION_TTL_S` | no | `600` | Durata (secondi) di una sessione MCP |

## brain-assist: scheduled tasks (SPEC §20)

| Variabile | Obbligatoria? | Predefinito / esempio | Cosa fa |
|---|---|---|---|
| `SCHEDULES_ENABLED` | no | `1` | Attiva le attività pianificate (1) |
| `SCHEDULES_STORE` | no | `/data/schedules.sqlite` | File SQLite delle attività pianificate |
| `SCHEDULES_TZ` | no | (vuoto) | Fuso orario delle pianificazioni; vuoto = ASSIST_TZ |
| `SCHEDULES_MODEL` | no | (vuoto) | Modello delle esecuzioni pianificate; vuoto = BG_MODEL, poi ASSIST_MODEL_DEEP |
| `SCHEDULES_MAX_STEPS` | no | `10` | Passi massimi per esecuzione |
| `SCHEDULES_DEFAULT_RUNTIME_S` | no | `300` | Limite di tempo predefinito di un'esecuzione (secondi) |
| `SCHEDULES_MAX_RUNTIME_S` | no | `1800` | Limite massimo di tempo di un'esecuzione (secondi) |
| `SCHEDULES_MISFIRE_GRACE_S` | no | `3600` | Uno slot trovato più tardi di così viene registrato come mancato |
| `SCHEDULES_MIN_INTERVAL_S` | no | `900` | Intervallo minimo tra due esecuzioni (secondi) |
| `SCHEDULES_MAX_PER_USER` | no | `20` | Attività pianificate massime per persona |
| `SCHEDULES_WORKER` | no | `1` | 0 = nessun ciclo di pianificazione (test) |
| `ASSIST_LANG` | no | `en` | Lingua predefinita del server: it, en o fr. Vale per notifiche, riepiloghi, suggerimento al riconoscimento vocale, titolo della chat giornaliera e default del prompt di sistema. Vuoto = `CHAT_HISTORY_LANG`, poi `en`. **Un'installazione che era italiana prima del cambio di default deve impostare `ASSIST_LANG=it` in `brain-assist.env` PRIMA di aggiornare.** |

## brain-assist: follow-ups, «ricontrolla tra 10 minuti» (SPEC §48)

| Variabile | Obbligatoria? | Predefinito / esempio | Cosa fa |
|---|---|---|---|
| `FOLLOWUPS_ENABLED` | no | `1` | Attiva i ricontrolli (1) |
| `FOLLOWUPS_CLIENTS` | no | `chat,app` | Client a cui è offerto lo strumento follow_up |
| `FOLLOWUPS_STORE` | no | (vuoto) | File SQLite; vuoto = accanto a CHAT_HISTORY_STORE |
| `FOLLOWUPS_MAX_ACTIVE` | no | `5` | Ricontrolli attivi massimi per persona |
| `FOLLOWUPS_MIN_DELAY_S` | no | `60` | Ritardo minimo di un ricontrollo (secondi) |
| `FOLLOWUPS_MAX_DELAY_S` | no | `604800` | Ritardo massimo di un ricontrollo (secondi) |
| `FOLLOWUPS_MIN_INTERVAL_S` | no | `300` | Distanza minima fra due controlli di una ripetizione (secondi) |
| `FOLLOWUPS_MAX_RUNS` | no | `24` | Controlli massimi di una ripetizione |
| `FOLLOWUPS_MAX_SPAN_S` | no | `86400` | Una ripetizione finisce questi secondi dopo il primo controllo |
| `FOLLOWUPS_USER_LIMITS` | no | (vuoto) | Eccezioni per persona in JSON, es. max_active |
| `FOLLOWUPS_RUN_TIMEOUT_S` | no | `300` | Timeout di una esecuzione di ricontrollo (secondi) |
| `FOLLOWUPS_TICK_S` | no | `5` | Intervallo del ciclo (secondi) |
| `FOLLOWUPS_WORKER` | no | `1` | 0 = nessun ciclo (test) |

## brain-assist: generazione di immagini (SPEC §711)

Spenta di default; vedi [image-generation.it.md](image-generation.it.md).

| Variabile | Richiesta | Default | Cosa fa |
|---|---|---|---|
| `IMAGE_GEN` | no | `off` | `on` offre lo strumento `generate_image` (serve anche `IMAGE_MODEL`) |
| `IMAGE_MODEL` | con `IMAGE_GEN` | (vuoto) | alias di modello LiteLLM dell'API Immagini (es. `local-image`) |
| `IMAGE_GEN_USERS` | no | (vuoto = proprietario) | CSV di user id che hanno lo strumento |
| `IMAGE_BASE_URL` / `IMAGE_API_KEY` | no | LiteLLM | altra base compatibile OpenAI; la chiave di LiteLLM non le viene mai inviata |
| `IMAGE_GEN_PAID` | no | `0` | tratta l'alias come a pagamento (conferma + budget) anche se non è nel registro |
| `IMAGE_GEN_TIMEOUT_S` | no | `300` | attesa del backend (10-900) |
| `IMAGE_GEN_MAX_PER_HOUR` | no | `0` | immagini per persona all'ora; 0 = nessun limite (modificabile anche in Sistema → Istanza) |
| `IMAGE_MODELS` / `IMAGE_MODELS_PAID` | no | vuoto | alias immagine aggiuntivi per la modalità immagine del compositore / quali sono a pagamento. `IMAGE_MODEL`, `IMAGE_MODELS` e `IMAGE_MODELS_PAID` si impostano anche da Sistema → Istanza (SPEC §717); l'ambiente vince |
| `IMAGE_GEN_MAX_BYTES` | no | `8388608` | immagine più grande accettata |
| `IMAGE_GEN_FORMATS` | no | `png,jpeg,webp` | formati ammessi, controllati sui byte |
| `IMAGE_GEN_URL_HOSTS` | no | (vuoto) | host in più da cui scaricare una risposta `url` (quello del backend è sempre ammesso) |
| `IMAGE_GEN_RESPONSE_FORMAT` | no | `b64_json` | `b64_json`, `url` o `none` (non invia `response_format`) |

## brain-assist: ERI Agenda, morning brief (SPEC §35)

| Variabile | Obbligatoria? | Predefinito / esempio | Cosa fa |
|---|---|---|---|
| `AGENDA_PHONE_TTL_S` | no | `43200` | Durata (secondi) del calendario di lavoro caricato dal telefono, tenuto in memoria |
| `AGENDA_CHEF_SLUG` | no | `chef` | Slug del server di strumenti ERI Chef (cena, lista della spesa) |

## brain-assist: earcons, voice cues of the assistant pill (SPEC §41)

| Variabile | Obbligatoria? | Predefinito / esempio | Cosa fa |
|---|---|---|---|
| `EARCONS_DIR` | no | `/earcons` | Cartella del pacchetto di segnali vocali; non impostata = funzione spenta |
| `EARCONS_USERS` | no | (vuoto) | Utenti ammessi al pacchetto; vuoto = il proprietario |
| `EARCONS_PREFS_STORE` | no | `/data/earcons_prefs.json` | Archivio on/off per persona (spento di default) |
| `SEARXNG_URL` | no | (vuoto) | Endpoint di ricerca per `web_search` e la ricerca approfondita. **Non impostato/vuoto = ricerca web spenta** e gli strumenti web non sono offerti. `http://searxng:8080` con il profilo `search` (`./install.sh --with-search`) |
| `FIRECRAWL_URL` | no | (vuoto) | Lettore web per la ricerca; vuoto = il lettore pubblico integrato |
| `SEARXNG_SECRET` | no | generato | Chiave dei cookie del container `searxng` (profilo `search`; solo rete interna) |
| `SB_SEARCH_MEM_LIMIT` | no | `512m` | Limite di memoria del container `searxng` |
| `SB_CALENDAR_PORT` | no | `127.0.0.1:5233` | Dove si pubblica il server CalDAV incluso (profilo `calendar`), per i telefoni: `5233` = tutte le interfacce. Leggi prima la guida al reverse proxy: sono i calendari delle persone |
| `SB_CALENDAR_MEM_LIMIT` | no | `256m` | Limite di memoria del container `radicale` |
| `KIWIX_URL` | no | (vuoto) | kiwix-serve locale opzionale (es. `http://kiwix:8080`) per gli strumenti di conoscenza offline `cerca_wiki`/`leggi_wiki`; vuoto = strumenti non registrati |
| `VALHALLA_URL` | no | (vuoto) | Server Valhalla locale opzionale (es. `http://valhalla:8002`) per gli strumenti di percorso offline `percorso`/`isocrona` (SPEC §102); vuoto = strumenti non registrati. I nomi dei luoghi si geocodificano con `NOMINATIM_URL`; le tappe `"lat,lon"` non ne hanno bisogno |
| `GITHUB_REPO_TOOL` | no | `1` | Strumento `github_repo` di ERI Chat (lettura di interi repository, SPEC §110). `0`/`false`/`off` = non registrato (es. installazione senza internet). Usa `CODE_GITHUB_API` / `CODE_GITHUB_WEB`, il «Connetti GitHub» della persona o le connessioni forge salvate; senza, l'API pubblica non autenticata |
| `MAP_TILES_URL` | no | (vuoto) | Modello opzionale delle tessere vettoriali a monte (basemap Protomaps, es. `http://pmtiles:8080/<tileset>/{z}/{x}/{y}.mvt` da `pmtiles serve`), servito senza autenticazione su `/v1/map/tiles/{z}/{x}/{y}.mvt` per le mappe dei percorsi; vuoto = mappe su sfondo semplice |
| `BG_MODEL` | no | `eri-high` | Modello dei lavori in background (ricerca) |
| `BG_BUDGET_S` | no | `600` | Budget di tempo di un lavoro in background (secondi) |
| `RESEARCH_LIVE` | no | `1` | 0 = solo il rapporto, nessun passo in diretta nella chat |
| `RESEARCH_PRESET` | no | `deep` | deep o standard; ogni limite sotto usa i valori del preset se non sovrascritto (SPEC §76.6) |
| `RESEARCH_ROUNDS` | no | `3` (deep) | Fino a N giri, con ri-pianificazione gap-driven tra loro |
| `RESEARCH_MAX_SOURCES` | no | `30` (deep) | Fonti conservate (lette o snippet-only) |
| `RESEARCH_READ_PER_QUERY` | no | `4` (deep) | Pagine effettivamente lette per query |
| `RESEARCH_PAGE_CHARS` | no | `12000` (deep) | Caratteri conservati per pagina (sezioni rilevanti, non troncatura) |
| `RESEARCH_SEARCH_RESULTS` | no | `20` (deep) | Risultati chiesti al motore di ricerca per query |
| `RESEARCH_PER_DOMAIN` | no | `2` (deep) | Fonti conservate dallo stesso dominio registrabile |
| `RESEARCH_EXTRACT` | no | `1` (deep) | 1 = note del modello economico su pagine ≥ extract_min_chars; 0 = spento |
| `RESEARCH_EXTRACT_MODEL` | no | (vuoto) | Modello per le note del modello economico; vuoto = il modello predefinito dell'istanza |
| `RESEARCH_BUDGET_S` | no | `1200` (deep) | Budget wall-clock di tutta la ricerca (secondi) |
| `RESEARCH_READER_URL` | no | (vuoto) | URL del lettore opzionale con template {url}; vuoto = solo fetch diretto + Firecrawl. Nota privacy: invia URL al lettore. |
| Altre env `RESEARCH_*` | no | — | Sovrascritte individuali: `RESEARCH_QUERIES_PER_ROUND`, `RESEARCH_MAX_QUERIES`, `RESEARCH_TRY_PER_QUERY`, ecc. (vedi SPEC §76.6) |

## Agent memory (agentmemory behind agentmemory-gateway, docs/identity/agent-memory.md)

| Variabile | Obbligatoria? | Predefinito / esempio | Cosa fa |
|---|---|---|---|
| `AGENTMEMORY_GATEWAY_SECRET` | no | (vuoto) | Condiviso fra dashboard e gateway; vuoto = la scheda AgentMem riceve 403 |
| `AGENTMEMORY_SECRET` | no | (vuoto) | Bearer di agentmemory, tenuto solo dal gateway |
| `SB_AGENTMEM_BIND` | no | `100.x.y.z` | Indirizzo su cui ascolta il gateway (predefinito loopback) |
| `SB_AGENTMEM_PORT` | no | `3110` | Porta del gateway |

## eri-coding-mcp: documentazione di programmazione offline (opzionale, SPEC §103)

| Variabile | Obbligatoria? | Predefinito / esempio | Cosa fa |
|---|---|---|---|
| `KIWIX_URL` | no | (vuoto) | kiwix-serve locale opzionale (es. `http://kiwix:8080`) per `search_offline_docs` / `read_offline_doc` (siti Stack Exchange di programmazione, Arch Wiki, DevDocs) e per `docs_search` / `docs_read` di ERI Code; vuoto = strumenti non registrati. Va messa nell'`environment` del servizio `eri-coding-mcp` (es. un overlay del compose): quel servizio non legge tutto il `.env` |

## Install-specific hosts, names and paths

| Variabile | Obbligatoria? | Predefinito / esempio | Cosa fa |
|---|---|---|---|
| `NTFY_PUBLIC_BASE` | no | `https://ntfy.example.com` | Server UnifiedPush/ntfy a cui si registrano le app; vuoto = push spente |
| `PUSH_ALLOWED_PREFIXES` | no | (vuoto) | Prefissi ammessi per gli endpoint push; vuoto = NTFY_PUBLIC_BASE |
| `NOTIFY_APPROVALS_APP` / `NOTIFY_OWNERSHIP` / `NOTIFY_LOCKSCREEN` | no | `chat` / `table` / `generic` | Quale app possiede le approvazioni (`chat` o `brain`); `legacy` ripristina l'instradamento precedente dal deep link; `full` mostra il testo intero sul blocco schermo Android (default: generico finché non sblocchi). SPEC §769, [notifications.it.md](notifications.it.md) |
| `NOTIFY_DIGEST` / `NOTIFY_TZ` / `NOTIFY_DEDUPE_S` / `NOTIFY_DEDUPE_KEY_S` | no | `1` / `Europe/Paris` / `120` / `21600` | Riepilogo delle note automatiche non urgenti (2 al giorno, silenzio 22:00–07:00), il suo fuso e le finestre di dedup. SPEC §775, [notifications.it.md](notifications.it.md) |
| `WEBPUSH_ENABLED` | no | `0` | Web Push per la chat web (browser, PWA su iPhone/iPad, Mac): spento salvo `1` (SPEC §434) |
| `WEBPUSH_VAPID_PRIVATE_KEY_FILE` / `WEBPUSH_VAPID_PRIVATE_KEY` | con Web Push | (vuoto) | VAPID private key (file preferred, mounted read-only into `brain-assist`); generate with `python3 brain-assist/scripts/webpush_vapid.py --out <dir>`. Never commit it |
| `WEBPUSH_VAPID_PUBLIC_KEY` | no | derivata | Public half; if set it must match the private key |
| `WEBPUSH_SUBJECT` | con Web Push | (vuoto) | `mailto:` or `https://` contact for the browser vendors' push services |
| `WEBPUSH_ALLOWED_HOSTS` | no | (vuoto) | Extra push-service hosts allowed besides FCM, Mozilla, Apple and Windows (comma-separated; `.suffix` allowed) |
| `WEBPUSH_STORE` / `WEBPUSH_TTL_S` / `WEBPUSH_MAX_PER_USER` / `WEBPUSH_MAX_AGE_DAYS` | no | `/data/webpush.json` / `86400` / `10` / `90` | Subscription file, delivery TTL, subscriptions per person, days without refresh before one is dropped |
| `APNS_KEY_FILE` / `APNS_KEY_ID` / `APNS_TEAM_ID` | con le push iOS | (vuoto) | Push di Apple (APNs) per le app iPhone, spente se non sono impostate tutte e tre (SPEC §460). La chiave `.p8` solo come file (modo 600, montato in sola lettura); mai nel repository. Vedi [apns-setup.it.md](apns-setup.it.md) |
| `APNS_TOPIC_PREFIX` | no | `io.github.enricof64.eri.` | Bundle id accettati in registrazione; cambialo solo se cambi i bundle id delle app |
| `APNS_STORE` / `APNS_TTL_S` / `APNS_MAX_PER_USER` / `APNS_MAX_AGE_DAYS` | no | `/data/apns.db` / `86400` / `10` / `180` | Database dei token, TTL di consegna, dispositivi per persona, giorni senza rinnovo prima di scartarne uno |
| `MAIL_AUTOREPLY_ACCOUNT` | no | `assistant` | Nome dell'account himalaya della casella dell'assistente; vuoto = nessuna |
| `BRAIN_DISPLAY_NAME` | no | `ERI Brain` | Nome con cui l'installazione si presenta (OpenAPI, /v1/about) |
| `MCP_SERVER_NAME` | no | `second-brain` | Nome del server MCP con cui i client prefissano i nomi degli strumenti (sul MCP del codice: default `eri-coding`) |
| `CODING_DISPLAY_NAME` | no | `ERI Coding` | Nome con cui si presenta il MCP del codice (metadati OAuth) |
| `RAG_API_URL` | no | `http://eri-rag-api:8771` | Dove mem0-api, mem0-mcp, mem0-ingest e brain-assist raggiungono il servizio RAG |
| `RAG_UPSTREAM` | no | `http://eri-rag-api:8771` | Lo stesso, per l'nginx della dashboard (`/rag/`) |
| `OPS_RAG_CONTAINER` | no | `eri-rag-api` | brain-assist: nome del container del RAG per gli strumenti ops (stato, log, riavvio) |
| `BRAIN_AGENT_USER` | no | `assistant` | mem0-api: id dello scope agente creato su un'installazione nuova; brain-assist: id degli agenti tolti dalle viste personali dell'app (separati da virgola) |
| `MAIL_AUTOREPLY_<X>` | no | vedi SPEC §9 | Job di risposta automatica (`mail-autoreply`); una variabile non impostata ripiega sul nome storico `MAIL_JARVIS_<X>` |
| `LLM_MODEL` (script dell'host) | sì, per loro | (nessuno) | Modello degli script del cron dell'host in `scripts/` (consolidamento, digest, igiene…); si imposta nell'ambiente o nel file dell'host, vedi [host-scripts.it.md](host-scripts.it.md) |
| `SB_HOST_ENV` | no | `/boot/config/second-brain-host.env` | File di configurazione dell'host letto dagli script del cron (percorsi, nomi di container e modelli, proprietario, prefisso delle mail, backup); modello `second-brain-host.env.example`, vedi [host-scripts.it.md](host-scripts.it.md) <!-- privacy-guard: allow -->
| `SB_MAIL_PREFIX` | no | `ERI` | Prefisso dell'oggetto delle notifiche degli script del cron dell'host |
| `CRON_METRICS_JOB` | no | `cron_eri` | Job del Pushgateway a cui gli script del cron dell'host mandano l'esito |
| `HYGIENE_ARCHIVE` | no | (empty) | Script host `memory-hygiene.py`: `1` fa archiviare davvero (soft) al passaggio mensile le memorie obsolete (tag `archived`, mai cancellate, annullamento con `POST /v1/memories/<id>/unarchive`); non impostata = solo rapporto. `MAX_ARCHIVE` (10) limita una esecuzione, `ARCHIVE_MONTHS` (6) l'età minima (SPEC §244) |
| `FULL_MAX_SUPERSEDED` | no | `200` | Script host `full-consolidation.py`: tetto di righe marcate superseded per esecuzione settimanale; raggiunto, si ferma pulito e segnala «cap reached, N pending» (SPEC §244) |
| `CONSOLIDATE_EMPTY_ALARM_DAYS` / `CONSOLIDATE_STATE_FILE` | no | `7` / `scripts/.consolidate-empty.json` | Script host `consolidate.py`: esce con 1 e notifica se l'input notturno è vuoto da più di tanti giorni consecutivi (SPEC §244) |
| `GRAPHIFY_IMAGE` / `GRAPHIFY_IMAGE_CONTAINERS` | no | (vuoto) / `eri-coding-mcp` | Immagine in cui `update-graphs.sh` fa girare graphify: quella esatta, oppure quella del primo container in esecuzione fra quelli elencati; nessuna immagine = il job fallisce |
| `SIYUAN_DEFAULT_NOTEBOOK` | no | (vuoto) | Taccuino SiYuan (per nome) per le note scritte senza taccuino; vuoto = HTTP 422 |
| `BRAIN_INSTALL_DIR` | no | `/srv/second-brain` | Cartella d'installazione mostrata in Sistema → Automazioni |
| `BRAIN_COMPOSE_DIR` | no | `/srv/second-brain` | Cartella compose mostrata in Sistema → Automazioni |
| `BRAIN_MARKDOWN_DIR` | no | (vuoto) | Cartella dello specchio Markdown; predefinita <BRAIN_INSTALL_DIR>/markdown/ |

## finance-agent: il tuo profilo fiscale

Il preset «ERI Finance» incluso (`finance-agent/agent/eri-finance.json`) è
generico: chiede, o cerca, il paese di residenza fiscale dell'utente e i
contenitori che usa, e non dà per scontate le regole di un paese. Per usare il
tuo profilo senza metterlo nel repository, tieni una copia locale del preset
fuori dal repository e indicala ai servizi:

| Dove | Variabile | Cosa fa |
|---|---|---|
| brain-assist | `AGENT_PRESETS_DIR` | Cartelle dei preset separate da `:`, vince la prima: es. `/app/presets-local:/app/presets`, con il tuo `eri-finance.json` montato in sola lettura in `/app/presets-local` |
| `finance-agent/scripts/register.py` | `FINANCE_AGENT_FILE` | Percorso del preset che lo script registra (default: quello generico) |
| finance-agent | `FINANCE_FIRE_NOTE` | Nota in coda a `simula_fire` (default: generica, su pensione pubblica e tassazione dove vivi) |
| finance-agent | `FINANCE_REBALANCE_NOTE` | Nota in coda a `simula_ribilanciamento` (default: generica, su tasse e contenitori) |

Un agente già installato dal preset tiene le istruzioni con cui è stato
installato: queste variabili cambiano solo ciò che si offre o si registra dopo.
Le categorie bancarie (`finance_agent/data/categorie.json`) sono generiche; le
regole personali vanno in `FINANCE_CATEGORIES_FILE`.
