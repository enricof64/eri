## 1. Server `brain-assist`

> **Historical document in Italian.** This section was written in Italian before the project went public and is kept as it was; it is not translated. Newer sections are in English. Do not edit its meaning without a new section that supersedes it.

Servizio FastAPI nuovo nello stack `second_brain`, cartella `brain-assist/`
alla radice del repo, immagine `ghcr.io/enricof64/eri/brain-assist` (nel matrix di
`.github/workflows/images.yml`; contesto di build alla radice come gli altri
servizi). Il nome del progetto compose (`second_brain`) è un identificatore
tecnico rimasto dal nome storico e non cambia.

È anche il **gateway dell'app**: l'app parla SOLO con `brain-assist`
(un host, un token). `brain-assist` inoltra a mem0-api le chiamate della
parte "Brain" dell'app, applicando lo scope del token.

### 1.1 Autenticazione
- Header `Authorization: Bearer sbmcp_…`.
- `brain-assist` verifica il token con `POST {MEM0_API}/v1/mcp-tokens/verify`
  (cache 60 s) e ricava `user_id` e `user_scope`.
- Il primo `user_id` dello scope è l'utente "principale" del profilo
  (es. `alice+family` → principale `alice`, condiviso `family`).
- Verso mem0-api `brain-assist` usa il proprio `BRAIN_REST_TOKEN` e passa
  esplicitamente `user_id` coerenti con lo scope: **mai** dati fuori scope.

### 1.2 REST
| Metodo e percorso | Uso |
|---|---|
| `GET /health` | senza auth |
| `GET /health/deep` | senza auth, senza dati personali: worker (heartbeat), database, /data, LiteLLM; 503 se una parte critica è giù (§38.3) |
| `GET /v1/me` | profilo: `user_id`, `scope`, `display_name`, persona breve; opzionale `assistant_name` (nome dell'assistente mostrato dalle app, es. ERI Chat — se assente l'app usa il suo ripiego configurato) |
| `POST /v1/assist` | turno testuale (anche `multipart` con `audio` e/o `image` — alias `screenshot` — più `source?`, `context?` JSON; vedi P3 sotto). Corpo JSON: `{session_id, text, context?, device_tools?, model?}` → `{session_id, text, device_actions[], timings, awaiting?, transcript?}` |
| `POST /v1/assist/action_result` | risultato di una `device_action` nel percorso REST: `{session_id, id, ok, result?, error?}` → continua il turno |
| `POST /v1/assist/end` | P9 «Nuova conversazione»: `{session_id}` → `{session_id, ended, memory_queued}`; la memoria di fine conversazione parte subito (§13) |

Aggiunte del 2026-10-06 (server P0), retro-compatibili:
- `awaiting` (lista di id) c'è solo quando il turno è **sospeso** su una o più
  `device_actions`: l'app le esegue e manda un `action_result` per ciascuna;
  l'ultimo restituisce il testo finale. Se ne mancano ancora, la risposta ha
  `text` vuoto e `awaiting` con gli id mancanti. Un nuovo `POST /v1/assist`
  nella stessa sessione abbandona le azioni non risolte.
- `transcript`: solo nel multipart con `audio`, il testo riconosciuto dallo STT.
- `device_tools` vale per la sessione: va mandato al primo turno (o quando
  cambia); se omesso resta quello precedente. Per tenere il prompt in cache
  conviene mandare **sempre lo stesso elenco, nello stesso ordine**.
- `model` accetta solo `eri-tastiera`, `eri-high`, `eri-gemma`; altro →
  default.
- Task: l'archivio dei task **di chi chiama** (§36: CalDAV o il suo Vikunja),
  come `/v1/tasks/*`; nessun archivio collegato → 503 `tasks.not_configured`.
  Fino al 2026-10-13 queste rotte leggevano l'unico account Vikunja
  dell'installazione (solo l'utente principale).
| `GET /v1/assist/debug/{session_id}` | tempi per fase dell'ultimo turno |
| `GET /v1/app/today` | proxy di mem0-api `/v1/today` nello scope |
| `GET /v1/app/memories?q=&limit=` | ricerca/lista memorie |
| `POST /v1/app/memories` | aggiungi memoria |
| `GET /v1/app/journal?limit=` · `POST /v1/app/journal` | diario |
| `GET /v1/app/tasks` · `POST /v1/app/tasks` · `POST /v1/app/tasks/{id}` | task di chi chiama (§36) nella forma della vecchia app: `id` = `ref`, `due_date`, `description`, `project_id` = lista |
| `GET /v1/app/calendar?from=&to=` | eventi |
| `GET /v1/app/contacts?q=` · `GET /v1/app/contacts/{id}` | Monica |
| `POST /v1/app/ask` | `/v1/ask` del Brain (ricerca unificata) |
| `GET /v1/app/documents?q=` · `GET /v1/app/documents/{doc_id}` | documenti |
| `GET /v1/app/location/current` | posizione (Dawarich) |
| `GET /v1/app/offline-pack?since=` | **pacchetto per il "Brain in tasca"**: persona, contatti principali, memorie recenti e "fissate", task aperti, calendario 30 giorni, documenti marcati importanti. JSON versionato, con `generated_at` e `cursor` per gli incrementali. Dimensione obiettivo < 5 MB. Realizzato: §895. |
| `GET /v1/app/memory-list?q=&category=&tag=&type=&user_id=&limit=` | memorie con filtri (sezione Memorie). `type` default `memory` (filtrato in brain-assist: le memorie senza `type` contano come `memory`); `all` per tutto |
| `GET /v1/app/memory-facets` | categorie e tag in uso, con conteggi (ultime 1.000 memorie) |
| `GET /v1/app/memories/{id}` · `PATCH` `{text}` · `DELETE` | una memoria: il proprietario si controlla DOPO averla letta; fuori scope → **404** (non si conferma che esista) |
| `POST /v1/app/journal/audio` | multipart `audio` (+ `date?`, `user_id?`, `analyze?`): diario vocale → mem0-api `/v1/journal/audio` (STT, correzione, analisi). ≤ 25 MB, fino a ~1 min di attesa |
| `POST /v1/app/transcribe` | multipart `audio` (WAV/m4a, ≤ 10 MB, + `lang?`: default `it`, `auto` = rilevamento) → `{text}`: dettatura nei composer di ERI Chat/Code con lo STT del server (`STT_MODEL`, lo stesso dell'Assist a voce; con `lang=it` anche il contesto `STT_PROMPT`, lo STT diretto `STT_BASE` se impostato e il filtro delle frasi inventate sul rumore, `assist/stt_filter.py`). Niente salvato |
| `GET /v1/app/files/search?q=&source=&user_id=&limit=` | ricerca documenti su TUTTO lo scope personale (una chiamata con `user_ids`), un risultato per documento: `{doc_id, title, source, user_id, score, snippet, link}` |
| `GET /v1/app/files/doc?doc_id=&source=&user_id=` | testo del documento (chunk uniti, max 60.000 caratteri, `truncated`) + `link` alla fonte |
| `GET /v1/app/tasks/projects` | liste scrivibili dell'archivio dei task di chi chiama (`{id, title, hex_color}`) |
| `POST /v1/app/contacts/{id}/notes` | `{body, user_id?}` → nota Monica |
| `GET /v1/app/birthdays?days=` | `{today: [...], reminders: [...]}` compleanni di oggi (tutti i contatti) + promemoria Monica nei prossimi `days` giorni |
| `GET /v1/app/location/points?from=&to=&max_points=` | traccia GPS (Dawarich) `{points: [[lat, lon], …]}` |
| `GET /v1/app/photos/days` · `GET /v1/app/photos/day/{YYYY-MM-DD}` | giorni con foto; foto di un giorno (giorno LOCALE, `ASSIST_TZ`) `{id, type, taken_at, city, people, thumb}` |
| `GET /v1/app/photos/thumb/{asset_id}?size=thumbnail\|preview` | miniatura Immich **via proxy**: la chiave Immich resta sul server (registro connettori di mem0-api), `Cache-Control: private` |
| `GET /v1/app/graph/search?q=` · `GET /v1/app/graph/entity?name=` | esploratore del grafo dallo snapshot precalcolato (cache 10 min): entità → correlate (relazione, peso, verso), documenti, memorie. Nodi fuori scope esclusi |
| `GET /v1/app/system` | sola lettura: salute dei servizi + stato dell'ingest per sorgente, conteggi solo dello scope |

Link alle fonti (`link`): costruiti da `PUBLIC_PAPERLESS_URL`, `PUBLIC_NEXTCLOUD_URL`,
`PUBLIC_IMMICH_URL` (variabili d'ambiente di brain-assist; senza, `link` è `null`);
SiYuan usa `siyuan://blocks/<id>`.

Errori: JSON `{error: {code, message}}`, codici HTTP standard.

### 1.3 WebSocket `GET /v1/assist/ws` (percorso principale dell'Assist)
Autenticazione: header `Authorization` all'handshake **oppure** primo
messaggio `hello` con `token` (Android WebView/OkHttp supportano entrambi:
preferire l'header). Messaggi JSON di testo; audio come **frame binari**.

Client → server:
| `type` | campi |
|---|---|
| `hello` | `device_id`, `app_version`, `lang` (`it`), `mode` (`overlay`/`app`/`car`/`cover`), `device_tools` (lista `{name, description, parameters (JSON Schema), risk: low/medium/high}`), `tts` (bool), `audio_format` (`pcm16_16k`) |
| `context` | `foreground_app`, `screen_text` (già filtrato dall'app), `location` (opt-in), `battery`, `local_time`, `timezone` |
| `audio_start` | `{turn_id}` poi frame binari PCM16 16 kHz mono, poi `audio_end` `{turn_id, conversation_id?, model?}` (la VAD è sul telefono). `conversation_id`/`model` come in `text`: li manda la conversazione a voce dentro ERI Chat (stessa chat, stesso «Ragiona») |
| `text` | `{turn_id, text}` |
| `screenshot` | `{turn_id, mime: image/jpeg\|png\|webp, data_b64, source: screen\|camera\|gallery}` PRIMA di `text`/`audio_end` dello stesso turno (≤ 1024 px lato lungo consigliati, ≤ 3 MB; solo su richiesta dell'utente) |
| `action_result` | `{id, ok, result?, error?}` |
| `cancel` | `{turn_id}` barge-in: interrompe LLM e TTS del turno |
| `attach` | `{conversation_id}` (§16.8): riaggancia un turno di chat ancora in corso; risposta `turn_state` |
| `end_session` | P9: conversazione finita («Nuova conversazione») → risposta `session_ended {memory_queued}`; la cronologia della sessione riparte vuota (§13) |
| `ping` | keep-alive |

Server → client:
| `type` | campi |
|---|---|
| `ready` | `session_id`, `profile` (`user_id`, `display_name`), `server_version` |
| `transcript` | `{turn_id, text, final}` |
| `status` | `{turn_id, text}` es. "Cerco sul web…" (breve, mostrabile) |
| `text_delta` | `{turn_id, delta}` |
| `text_done` | `{turn_id, text}` |
| `audio` | frame **binari** (PCM16 24 kHz mono) preceduti da un messaggio `audio_start {turn_id, sample_rate}` e seguiti da `audio_end {turn_id}` |
| `device_action` | `{id, turn_id, name, args, risk, confirm_text}` → l'app esegue (chiedendo conferma se `risk` ≥ soglia scelta dall'utente) e risponde `action_result` |
| `done` | `{turn_id, expect_followup, timings}` |
| `error` | `{turn_id?, code, message}` |
| `turn_started` | `{turn_id, conversation_id}` (§16.8): la conversazione del turno è nota, ci si può riagganciare |
| `turn_state` | risposta ad `attach` (§16.8): `{conversation_id, status: streaming\|done\|error\|none, turn_id?, text?, status_text?, user_text?, error?}` |
| `pong` | |

`timings` (ms): `stt`, `llm_first_token`, `llm_total`, `tools` (lista
`{name, ms}`), `tts_first_audio`, `total`.

Precisazione del 2026-10-06 (log degli strumenti), retro-compatibile: ogni
voce di `timings.tools` ha anche `tool` (= `name`), `source` (fonte
interrogata davvero: `mem0+rag`, `mem0(rapida)`, `vikunja`, `caldav`,
`monica`, `searxng`, `open-meteo`, `home-assistant:<dominio>`, `web:<host>`,
`device:<strumento>`), `results` (numero di elementi restituiti, `null` se
non applicabile) e `ok`; in caso di errore `err` (codice breve). Le voci
degli strumenti del telefono compaiono nella risposta che chiude il turno
(dopo l'`action_result`) con `device: true` e `ms` = attesa del risultato;
quelle del prefetch hanno `prefetch: true`. Lato server la stessa
informazione è una riga di log INFO per chiamata (logger `brain_assist.tools`):
`TOOL turn=… user=… tool=… source=… args="…" results=… ms=… ok=…` — gli
`args` sono riassunti (≤ 120 caratteri, mai segreti, immagini o corpi di
messaggi: di un SMS solo destinatario e lunghezza).

Precisazioni del 2026-10-06 (server P1), retro-compatibili:
- `hello` può portare `session_id` per riprendere una sessione ancora viva
  (TTL 30 min) dello stesso token; altrimenti se ne apre una nuova.
- All'`hello` il server porta in cache il prefisso del prompt (*prewarm*, una
  chiamata LLM da 1 token): conviene aprire il WS appena l'overlay compare,
  prima che l'utente finisca di parlare.
- `audio_start`/`audio_end` in uscita sono **uno per turno** (non per frase);
  l'audio è PCM16 mono 24 kHz senza intestazione WAV.
- `audio_start` in entrata mentre ERI sta parlando vale come barge-in
  (interrompe il turno corrente, come `cancel`).
- `cancel` → il server ferma LLM e TTS, manda l'eventuale `audio_end` e poi
  `done {turn_id, cancelled: true}`; le `device_action` in sospeso vengono
  abbandonate.
- Trascrizione vuota → `done {empty: true}` senza chiamare il modello.
- `timings` può avere anche `to_device_action` (ms fino all'invio della
  `device_action`), `device_roundtrip` (attesa dell'`action_result`),
  `tts_sentences`, `steps`, `prefetch`, `llm` (dettaglio per passo con
  `cached_tokens`).

Precisazioni del 2026-10-06 (server P3 "Occhi"), retro-compatibili:
- `screenshot` viene validato all'arrivo: mime fuori da jpeg/png/webp →
  `error {turn_id, code: image.unsupported}`; più di 3 MB decodificati →
  `image.too_large`; byte che non sono un'immagine → `image.invalid`;
  `data_b64` vuoto → `image.empty`. Nessun messaggio in caso di successo.
  Vale per il primo `text`/`audio_end` successivo con lo **stesso** `turn_id`;
  un'immagine di un altro turno viene scartata. Il formato vero si legge dai
  byte (un PNG dichiarato JPEG va al modello come PNG).
- Lato lungo > 1024 px → il server riduce a 896 px JPEG q80 (con Pillow).
  Misurato: 1080×2400 PNG → 403×896 JPEG ~30 KB, 40-60 ms.
- `source` (default `screen`) diventa una riga nel messaggio utente:
  `screen` → «(Immagine: lo schermo del telefono adesso, app <foreground_app>)»,
  `camera` → «(Immagine: la fotocamera del telefono adesso)», `gallery` →
  «(Immagine allegata dall'utente)». Testo vuoto con immagine → domanda di
  default «Che cosa vedi qui? Rispondi in breve.» (anche voce con trascrizione vuota).
- `context.screen_text` (≤ 4.000 caratteri, oltre si tronca) va nel
  messaggio utente del turno, **mai** nel prompt di sistema; in cronologia
  non resta.
- Il messaggio utente del turno con immagine è contenuto multimodale OpenAI
  (`text` + `image_url` con data URL). In cronologia l'immagine resta per il
  turno successivo (domande di seguito), poi diventa «[immagine: <source>]».
- Le immagini stanno solo in memoria (sessione, TTL 30 min): mai su disco né
  nei log (solo byte/dimensioni/sorgente).
- REST multipart: campo `image` (alias `screenshot`), `source?`, `context?`
  (JSON); stessi errori in HTTP (413/415/422).
- `timings` ha `image_ms` (decodifica + riduzione) e `image`
  `{source, mime, bytes, w, h, resized}`.

### 1.4 Orchestratore
- Prompt di sistema **< 1.500 token, prefisso stabile** (niente ora/data in
  cima: vanno nel blocco `context` alla fine) → cache del prompt di llama.cpp.
  Contiene: identità di ERI (riassunto di `SOUL.md`), persona dell'utente
  (blocco persona di ERI Brain, tagliato), regole vocali (risposte brevi
  e parlate). Dal §114: testo in inglese, stile per client (voce o chat),
  capacità generate dagli strumenti offerti, persona in fondo.
- **Strumenti**: un router veloce (regole + parole chiave; in seguito
  classificazione) decide per ogni turno. Obiettivo prompt totale < 3k token.
  **Modifica 2026-10-06 (misurata):** la modalità di default
  è `ROUTER_MODE=full` — tutti i 12 strumenti server più tutti quelli
  annunciati dal telefono, sempre nello stesso ordine — e non più 5–12
  strumenti scelti per turno. Motivo: nel template di Qwen 3.8 il blocco
  `# Tools` viene renderizzato **prima** del prompt di sistema, quindi un
  insieme di strumenti che cambia a ogni turno invalida la cache del prefisso
  e costa ~1.200-1.600 token di prefill (~2 s) a ogni turno; con l'insieme
  fisso il prefisso (~2.080 token) resta in cache e il primo passo scende a
  ~0,9-1,6 s. La modalità per turno (`ROUTER_MODE=dynamic`) è stata rimossa il
  2026-10-13: non girava in produzione; la variabile è ignorata.
  Il router serve comunque a: (a) **prefetch** di strumenti di sola lettura
  prevedibili (task aperti, luci accese, agenda di oggi/domani, meteo con
  città) eseguiti prima del modello e iniettati nel turno, così la domanda si
  chiude con una sola chiamata LLM; (b) prefetch delle memorie per le domande
  personali (~50 ms) più `/v1/ask` completo lanciato in anticipo;
  (c) escalation a `eri-high`.
- Loop agentico max 5 passi, timeout per strumento (default 8 s), una sola
  chiamata LLM quando non servono strumenti.
- Escalation a `eri-high` se l'utente lo chiede ("pensaci bene", "ragiona")
  o se il router classifica la domanda come complessa.
- Sessioni in memoria del processo (in seguito Redis) con TTL 30 min; a fine
  sessione riassunto nel journal del Brain.
- Ogni `device_action` eseguita viene annotata (audit) nel journal.

### 1.5 Strumenti lato server (P0)
`ask_brain`, `remember`, `journal_note`, `web_search` (SearXNG `http://SearXNG:8080`),
`weather` (Open-Meteo, aggiunto il 2026-10-06: ~0,1-0,3 s contro 2-3 giri di
modello con web_search+read_url),
`read_url`, `home_state`/`home_control` (Home Assistant `/api/mcp` o REST,
token dedicato, **niente allarme/serrature senza conferma**), `task_add`,
`task_list`, `calendar_list`, `contact_info`, `delegate_background` (in seguito).

### 1.6 Strumenti telefono (annunciati dall'app in `hello`)
Nomi canonici (l'app ne annuncia solo quelli permessi):
`set_timer`, `set_alarm`, `open_app`, `navigate` (Waze/geo), `media_control`,
`set_volume`, `flashlight`, `dnd`, `call` (alto), `send_sms` (alto),
`reply_notification` (alto), `read_notifications` (medio),
`calendar_create` (medio), `contacts_search`, `take_photo` (medio),
`share_screen` (medio), `clipboard_read`, `tasker_run` (dipende).

#### 1.6.1 Strumenti implementati dall'app (P2 «Mani», 2026-10-06)
Ordine di annuncio nel `hello` **fisso** (cache del prompt): `set_timer`,
`set_alarm`, `open_app`, poi quelli sotto nell'ordine della tabella. Uno nuovo
si aggiunge in coda. Definizioni: `apps/brain-android/core/assist/…/device/PhoneTools.kt`.

| Nome | Argomenti | Rischio | Note |
|---|---|---|---|
| `contacts_search` | `query` | basso | solo rubrica locale: nome, numeri con etichetta, email, compleanno |
| `send_sms` | `to` (nome o numero), `text` | alto | conferma **sempre** (qualunque soglia); la scheda mostra nome + numero risolti e il testo modificabile; SIM SMS predefinita |
| `call` | `to` | alto | conferma sempre; `ACTION_CALL` |
| `calendar_events` | `from?`, `to?` (ISO-8601) | basso | **nuovo**, non nella lista sopra; calendario del telefono, default prossime 24 h |
| `calendar_create` | `title`, `start`, `end?`, `location?`, `notes?` | medio | ISO-8601; senza fuso = Europe/Paris; solo data = tutto il giorno |
| `navigate` | `destination`, `app?` (`waze`/`maps`) | basso | «casa»/«lavoro» dai luoghi dell'app; Waze se installato, altrimenti `geo:` |
| `media_control` | `action` (`play`/`pause`/`toggle`/`next`/`previous`) | basso | |
| `set_volume` | `stream?`, `level?` (0–100) o `delta?` | basso | |
| `dnd` | `on`, `until?` (ISO-8601) | basso | serve l'accesso a «Non disturbare» |
| `flashlight` | `on` | basso | |
| `read_notifications` | `app?`, `limit?` (≤ 30) | medio | nessuna app esclusa né codice mascherato (scelta del proprietario, 06/10); il filtro `SensitiveApps`/`Redaction` resta in shared |

Errori strutturati nell'`action_result` (il server passa al modello solo
`error`, quindi il testo è autosufficiente; `result` porta lo stesso in JSON
`{code, detail?, message, candidates?}`):
- `permission_required[<permesso>]: …` — `contacts`, `sms`, `phone`,
  `calendar`, `notification_listener`, `dnd_access`. L'app mostra il chip
  «Consenti …»; il modello deve dire all'utente di toccarlo e riprovare.
- `ambiguous: più contatti per «X»: A (+33…); B (…). Chiedi all'utente quale.`
- `not_found: …`, `invalid_args: …`, `unavailable: …`.

Lato app la conferma arriva **dopo** la preparazione (contatto risolto,
permessi controllati): se la preparazione fallisce, nessuna scheda.

---

