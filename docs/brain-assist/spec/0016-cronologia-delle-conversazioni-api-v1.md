## 16. Cronologia delle conversazioni — API v1 (2026-10-07, ramo `feat/chat-history`)

> **Historical document in Italian.** This section was written in Italian before the project went public and is kept as it was; it is not translated. Newer sections are in English. Do not edit its meaning without a new section that supersedes it.

Un archivio unico, lato server, di **tutte** le conversazioni di tutti i canali (app, Assist,
voce, WhatsApp, API OpenAI): una conversazione iniziata ovunque si ritrova nell'app di chat.
Codice: `assist/history/` (`store.py` SQLite + FTS5, `migrations.py`, `service.py`,
`routes.py`). Contratto **versionato**: `api_version: "1"`; i campi nuovi si aggiungono
senza rompere, un cambiamento incompatibile diventa `/v2`.

### 16.1 Modello
| Tabella | Campi principali |
|---|---|
| `projects` | `id, owner, name, description, instructions, icon, color (#rrggbb), kind (user\|secretary), archived` |
| `conversations` | `id, owner, project_id?, title, title_source (none\|first_message\|auto\|user\|channel), channel, category (§16.5), channel_key?, read_only, pinned, archived, model, summary, current_leaf_id, message_count, preview` |
| `conversation_user_state` | `conversation_id, user_id, pinned, archived`: fissata/archiviata **per membro** di una conversazione di un account condiviso (§16.6) |
| `messages` | `id, conversation_id, seq, parent_id?, role (user\|assistant), content, channel, model, sender?, meta {tools[], timings, input, kind, remembered[]}` |
| `attachments` | solo metadati: `name, mime, size, kind` (i byte **non** si salvano) |
| `settings` | per utente: `retention_days` |
| `memory_episodes` | contabilità della memoria di fine conversazione (§14) |

- **Albero dei messaggi**: ogni messaggio ha `parent_id`; il **ramo attivo** va dalla radice a
  `current_leaf_id`. Rigenerare o modificare un messaggio crea un fratello; nessun messaggio
  si perde.
- **Proprietà**: `owner` = utente principale del token. La vede lui e, se `owner` è un
  **account condiviso** (es. `family`), ogni suo membro (§16.6); nessun parametro `user_id`,
  id non visibili → **404**. Ogni risposta porta `owner` e `shared` (true = di un account
  condiviso di cui il chiamante è membro).
- Migrazioni: tabella `schema_migrations`, runner idempotente; una migrazione rilasciata non
  si modifica mai. Postgres: stessa interfaccia (`HistoryStore`), stesse versioni (da fare).

### 16.2 Scrittura (ogni canale)
| Canale | Conversazione |
|---|---|
| App/REST, WS | quella della sessione; nuova sessione = nuova conversazione, salvo `conversation_id`. `channel` = `app` (REST) o il `client` dichiarato in `hello` (default `assist`) |
| WhatsApp | una per chat; nuova quando cambia il giorno (`CHAT_HISTORY_WA_SPLIT=daily`), dopo `CHAT_HISTORY_WA_IDLE_S` di silenzio (`idle`) o mai (`none`) |
| API OpenAI | una per sessione `oa-…`; `X-Conversation-Id` aggiunge a una conversazione esistente del chiamante (404/409 altrimenti). Con `CHAT_HISTORY_API_MODE=header` si registra solo con l'intestazione (e senza, niente memoria di fine conversazione) |
| Segretario | sotto l'account del **proprietario** (`owner_user_id` dei canali), progetto di sistema (`CHAT_HISTORY_SECRETARY_PROJECT`), `read_only`, mittente in `sender`/`contact`; **nessuna** memoria; mai visibile ai membri di un gruppo |
| Richieste rapide (`assistant`, e `api` se in `CHAT_HISTORY_DAILY`) | **una conversazione al giorno** per categoria («Assistente — 7 ottobre», `daily: true`), salvo `conversation_id` esplicito; una nuova invocazione non eredita le precedenti come contesto; si promuovono a chat con `…/promote` (§16.5) |

Il contesto del modello resta la sessione in memoria; dall'archivio si ricaricano (solo
testo) il riassunto condensato e i messaggi dopo di esso (§34) quando la sessione è nuova o
cambia conversazione. Le **istruzioni del progetto** vanno nel messaggio utente, mai nel
prompt di sistema (cache del prefisso).

Turni: `POST /v1/assist` accetta `conversation_id?` e `parent_id?` (`"root"` = nuova radice,
cioè modifica del primo messaggio) e risponde con `conversation_id` e `message_id`.
WebSocket: `hello {conversation_id?, client?}`, `text`/`audio_end {conversation_id?,
parent_id?, model?}` (`model` come in REST: valido solo se in `models_allowed`, altrimenti decide il router — è l'interruttore «Ragiona» dell'app di chat); `ready` porta `conversation_id`, `done` porta `conversation_id` e `message_id`;
`end_session` stacca la connessione dalla conversazione. `POST /v1/assist` accetta anche
`client?` (come `hello.client`): canale e quindi categoria della conversazione creata
(default `app` → `chat`; il WebSocket senza `client` vale `assist` → `assistant`). API OpenAI: `conversation_id` nel
corpo, nell'ultimo chunk dello stream e (se già noto) nell'intestazione `X-Conversation-Id`.
Lavori in background (`delegate_task`) partiti da una conversazione: notifica con deep link
`brain://chat/<id>?task_id=…` e resoconto aggiunto alla conversazione (`kind:
background_task`).

### 16.3 API (`/v1/history`, Bearer `sbmcp_*`, le conversazioni dell'utente del token e dei suoi account condivisi)
| Metodo e percorso | Uso |
|---|---|
| `GET /v1/history` | `{api_version, export_format, export_version, retention_days, auto_title, whatsapp_split}` |
| `GET` · `PUT /v1/history/settings` | `{retention_days}` (0 = per sempre, `null` = default del server) |
| `GET /v1/history/projects?archived=&scope=` · `POST` | progetti (`{name, description?, instructions?, icon?, color?, owner?}`; `owner` = sé stesso o un account condiviso di cui si è membri, altrimenti 403) |
| `GET` · `PATCH` · `DELETE /v1/history/projects/{id}?delete_conversations=` | i progetti di sistema non si cancellano e non hanno istruzioni (409 `history.system_project`); cancellare un progetto condiviso segue la regola di §16.6 |
| `GET /v1/history/conversations?project_id=&pinned=&archived=&channel=&category=&scope=&q=&before=&limit=` | elenco per `updated_at` decrescente; `project_id=none` = senza progetto; `archived` default `false`; `scope=mine\|shared\|all` (default `all`); `category` ripetibile o separata da virgole (default: tutte; **l'app di chat usa `category=chat`**); con `q` ricerca FTS su testo e titolo, ogni risultato ha `match {message_id, snippet, title}` (`snippet` = HTML escapato, corrispondenze in `<mark>`) |
| `GET /v1/history/categories?scope=&archived=` | `{counts: {chat, assistant, whatsapp, secretary, api}, last_updated_at: {…}}` per le schede della UI (niente «non letti» per ora) |
| `POST /v1/history/conversations` | conversazione vuota `{title?, project_id?, model?, owner?}` (il primo turno poi va a `/v1/assist`); in un progetto di un account condiviso appartiene a quell'account |
| `POST /v1/history/conversations/{id}/promote` | `{message_id?, through_message_id?}`: **sposta** (non copia) il turno indicato — o i turni consecutivi fino a `through_message_id`, default l'ultimo — da una conversazione `assistant`/`api` a una nuova conversazione `chat` dello stesso proprietario; risponde `{conversation, source, messages[]…}` (409 `history.cannot_promote` per le altre categorie) |
| `GET /v1/history/conversations/{id}?before_seq=&limit=` | `{conversation, messages[], has_more, next_before_seq}`: ramo attivo, ultimi `limit`; un messaggio con fratelli ha `siblings {ids, index}` |
| `GET /v1/history/conversations/{id}/messages` | solo la pagina di messaggi |
| `POST /v1/history/conversations/{id}/seen` | `{ts}` (epoch seconds): sposta in avanti il cursore «visto» della persona su quella conversazione (§16.10); idempotente, mai indietro; 404 se non la vede |
| `PATCH /v1/history/conversations/{id}` | `{title?, project_id?, pinned?, archived?, model?}`; un titolo manuale non viene più sovrascritto |
| `DELETE /v1/history/conversations/{id}` | cancella messaggi, allegati ed episodio di memoria in attesa |
| `POST /v1/history/conversations/{id}/regenerate` | nuova risposta all'ultimo messaggio utente del ramo attivo, come fratello |
| `POST /v1/history/conversations/{id}/branch` | `{message_id}` → ramo attivo = la foglia più recente sotto quel messaggio |
| `POST /v1/history/conversations/{id}/title` | rigenera il titolo col modello |
| `GET /v1/history/conversations/{id}/export?format=json\|markdown` | esportazione di una conversazione (JSON con tutti i rami, Markdown del ramo attivo) |
| `GET /v1/history/export` · `POST /v1/history/import` | tutto in JSON `{format: "brain-assist.history", version: 1, projects[], conversations[]}`; l'importazione crea id nuovi per chi importa |

Errori: `404 history.not_found` / `history.project_not_found` / `history.message_not_found`,
`403 history.forbidden` (cancellazione da parte di un membro, §16.6) / `scope.denied` (`owner`
non ammesso), `409 history.read_only` / `history.cannot_regenerate` / `history.system_project` /
`history.cannot_promote`, `422 history.import_invalid` / `history.category_invalid`. Deep link di una conversazione: `brain://chat/<id>`.

**Titoli**: subito la prima riga del primo messaggio (`first_message`), poi una chiamata
economica (`CHAT_HISTORY_TITLE_MODEL`, default `ASSIST_MODEL`, 40 token) dopo il primo
scambio (`auto`). Il vecchio **riassunto progressivo** ogni `CHAT_HISTORY_SUMMARY_EVERY`
messaggi è stato rimosso il 2026-10-13: lo sostituisce la condensazione del §34.
**Ritenzione**: per utente,
default `CHAT_HISTORY_RETENTION_DAYS` (0 = per sempre); le conversazioni fissate non scadono.

### 16.4 Configurazione
| Variabile | Default | |
|---|---|---|
| `CHAT_HISTORY_STORE` | `/data/history.sqlite` | percorso o `sqlite:///…` (Postgres: non ancora) |
| `CHAT_HISTORY_RETENTION_DAYS` | `0` | default per chi non ha un'impostazione propria |
| `CHAT_HISTORY_AUTO_TITLE` | `on` | |
| `CHAT_HISTORY_TITLE_MODEL` | `ASSIST_MODEL` | titoli (e modello di ripiego della condensazione, §34) |
| `CHAT_HISTORY_WA_SPLIT` / `CHAT_HISTORY_WA_IDLE_S` | `daily` / `21600` | `daily\|idle\|none` |
| `CHAT_HISTORY_API_MODE` | `always` | `always\|header` |
| `CHAT_HISTORY_SECRETARY_PROJECT` | `Secretary` | nome del progetto di sistema |
| `CHAT_HISTORY_SHARED_DELETE` | `admins` | chi, fra i membri, cancella conversazioni/progetti di un account condiviso: `admins` (`is_admin` del registro) \| `members` \| `none` (solo l'account stesso) |
| `CHAT_HISTORY_DAILY` | `assistant` | categorie raggruppate in una conversazione al giorno (`assistant`, `api`; vuoto = mai) |
| `CHAT_HISTORY_LANG` | `it` | lingua del titolo giornaliero (`it\|fr\|en`) |

### 16.5 Categorie (origine della conversazione)
`category` si deriva dal canale alla creazione (migrazione 3: le righe esistenti sono state
classificate allo stesso modo):

| Categoria | Canali |
|---|---|
| `chat` | `app` (REST), `chat`, `web`, `import`, conversazioni create con `POST …/conversations` o promosse — la vista predefinita dell'app di chat |
| `assistant` | ogni altro `client`: `assist` (tasto laterale, default del WebSocket), `voice`, `car`, `quick` (ERI rapido nell'app)… |
| `whatsapp` | chat WhatsApp (proprietario, partner, gruppo di coppia) |
| `secretary` | conversazioni del segretario (progetto di sistema) |
| `api` | client compatibili OpenAI |
| `code` | sessioni ERI Code (§25, canale `code`); nell'elenco `code {session_id, path, mode}` indica la sessione e il progetto |

Le richieste rapide non inquinano i thread veri: con `CHAT_HISTORY_DAILY` finiscono in **una**
conversazione al giorno (chiave `daily:<categoria>:<AAAA-MM-GG>`, titolo `channel`, mai
riscritto dal titolo automatico); aprire esplicitamente un thread (`conversation_id`) le
sottrae al raggruppamento; `promote` sposta i messaggi scelti in una vera `chat`. I client
dichiarano il proprio `client`; l'app di chat deve dichiarare `chat` sul WebSocket.

### 16.6 Account condivisi (gruppi)
Un account condiviso (`kind: shared` nel registro di mem0-api, es. `family` del gruppo
WhatsApp di coppia) ha le sue conversazioni **salvate una volta sola** e visibili a ogni
membro. Membri = `memberships` dell'utente nel registro (`GET /v1/users/`, in cache come il
resto del registro), **intersecate con lo scope del token**: un token ristretto al solo utente
non vede il gruppo.

| Operazione | Proprietario | Membro | Altri |
|---|---|---|---|
| elencare, leggere, cercare, esportare | sì | sì (`shared: true`) | 404 |
| continuare, rigenerare, cambiare ramo, rinominare, archiviare in un progetto del gruppo | sì | sì | 404 |
| fissare / archiviare | sulla conversazione | **per membro** (`conversation_user_state`): non cambia la vista degli altri | 404 |
| cancellare | sì | secondo `CHAT_HISTORY_SHARED_DELETE` (403 `history.forbidden`) | 404 |
| progetti del gruppo | sì | visibili e modificabili; nuove chat lì dentro sono del gruppo | 404 |
| progetto «Segretario» | solo il proprietario | mai | 404 |

**Memoria**: un turno che un membro aggiunge a una conversazione del gruppo è registrato
sotto il proprietario della conversazione, e la memoria di fine conversazione (§14) scrive
**sull'account condiviso**, mai nello spazio personale del membro. Una fissata da parte di un
membro protegge la conversazione anche dalla ritenzione. (Lo strumento `remember` usato
durante il turno segue ancora lo `user_id` scelto dal modello, come prima.)

### 16.7 Web chat in the dashboard (2026-10-07, branch `feat/eri-chat-web`)

The dashboard (`mem0-dashboard`) has a **Chat** tab: the web twin of the Android chat app,
on the same history API. Code: `js/tabs/chat.js` (UI), `js/chat/client.js` (REST + WebSocket),
`js/chat/stream.js` (turn state, files, grouping — pure), `js/chat/markdown.js` (renderer +
highlighter — pure, everything escaped, no raw HTML), `css/chat.css`; unit tests in
`mem0-dashboard/tests/` (`node --test mem0-dashboard/tests/*.test.mjs`, run by CI).

**Features**: categories (`chat` default; the others appear when they have conversations),
scope all/mine/shared, archived, full-text search with highlighted snippets, projects with
instructions (create/edit/delete, owner = self or a shared account), pinned/archived, rename,
move to project, export Markdown, delete; streamed answers (`text_delta`) rendered as markdown
(code blocks with language + copy, tables, lists), stop (`cancel`), regenerate
(`…/regenerate`, REST) with the branch switcher (`siblings`), edit of a question (WS `text`
with `parent_id` = its parent or `"root"`), promote a quick request to a chat, files by
picker/drag & drop/paste (WS `file` or `file_start…file_end`), `confirm` cards (§13.2), a
"Reason" toggle that sends `model` on the turn (shown only if the dashboard sets
`ASSIST_REASONING_MODEL`; the server honours it only if in `models_allowed`). Responsive:
below 1180 px the history becomes a drawer. A new chat is created with
`POST /v1/history/conversations` (in the selected project) and every turn names its
`conversation_id`, so one WebSocket serves every conversation; `hello` always declares
`client: "chat"`.

**Authentication — no token in the browser.** The dashboard's nginx proxies only
`/assist/v1/{me,history…,assist/ws}` to brain-assist (everything else under `/assist/` is
404) and injects:

| Header | Value |
|---|---|
| `X-Brain-Proxy-Secret` | `ASSIST_PROXY_SECRET` (≥ 32 chars, same value in both containers) |
| `X-Forwarded-Email` | on the authenticated port 8770 the e-mail oauth2-proxy verified; on the LAN port `ASSIST_LAN_EMAIL` (empty by default → "sign-in required") |

and drops the client's `Authorization`, `X-Admin-Token` and every other identity header.
brain-assist (`assist/auth.py`, `principal_from_headers`) believes the e-mail **only** with
the right secret (constant-time compare); a bearer token, when present, still wins. The
e-mail resolves via mem0-api `GET /v1/users/by-email/{email}` (service token) to the person
and the scope a QR token of theirs would carry (self + shared groups); where mem0-api refuses
that lookup (a `BRAIN_REST_TOKEN` that is an `sbmcp_` token), `ASSIST_PROXY_IDENTITIES`
(`mail=user+group, …`) maps it explicitly. Unknown e-mail → 401 `auth.identity_unknown`, no
e-mail → 401 `auth.identity_missing`. The principal's `token_name` is `web:<user>`.
Cross-site requests are refused by nginx (`Origin` ≠ `Host` → 403), because a cookie session —
unlike a bearer — also travels with requests forged by other sites (WebSockets have no CORS).
Per-user scoping is the history API's own (§16.6): each person sees theirs plus the shared
accounts they belong to.

`/v1/me` returns `assistant_name` when brain-assist has `ASSISTANT_NAME`; the web chat falls
back to a translated "Assistant". The service worker stays the kill-switch (no caching at all),
so the chat is always network-only.

Idee prese da Open WebUI (riscritte, nessun codice copiato): albero dei messaggi con
`parent_id` + foglia corrente, cartelle → progetti con istruzioni, fissate/archiviate, titolo
automatico con un modello economico, ricerca su titoli e testo, esportazione/importazione JSON.
Non prese (per ora): tag, link di condivisione, cartelle annidate, la chat salvata come un
unico JSON (qui righe normalizzate, necessarie per FTS e paginazione).


### 16.8 Turn lifecycle on disconnect (2026-10-07, branch `fix/chat-turni-in-background`)

A chat turn no longer dies with its WebSocket. Field report: closing ERI Chat mid-answer
stopped the agent (`ws.py` cancelled the turn on `WebSocketDisconnect`).

| `hello.client` | socket closes mid-turn | explicit `cancel` |
|---|---|---|
| `chat`, `api` (ERI Chat app, web chat) | the turn **keeps running** on the server; answer, tools and artifacts are recorded as usual | cancels |
| anything else (`assist`, voice, car…) | cancels (a disconnect is a barge-in, unchanged); the request is still recorded (§16.8.2) | cancels (same) |

Timeouts and limits are unchanged. Audio of a detached turn is dropped.

**Registry and status.** Running turns live in memory, keyed by `conversation_id`
(`assist/turns.py`); the status of each conversation's last turn is also stored
(`turn_runs`, migration 4): `streaming | done | error` (`error` carries `cancelled`,
an error code, or `interrupted` when the process restarted mid-turn).

**Protocol.**
1. After the conversation is decided the server sends `turn_started {turn_id, conversation_id}`.
2. A client that (re)connects sends `attach {conversation_id}` (any time after `ready`).
   - turn still running for the same user → `turn_state {status: "streaming", turn_id, text
     (written so far), status_text, user_text, started_at, awaiting_device}`, then any
     `artifact` / `device_action` already emitted, then the normal stream (`text_delta` …
     `done`) of that `turn_id`. The newest attached connection wins; `cancel` from it stops
     the turn.
   - otherwise → `turn_state {status: done|error|none, turn_id?, error?}`: the client
     reloads the conversation. Not visible → `error history.not_found`.
3. REST: `GET /v1/history/conversations/{id}/turn` → the same object without `type`
   (for a launch/deep link before opening a socket).

`hello.conversation_id` and `attach` also accept a conversation that is not stored yet
but has a running first turn of the same user.

**Notification.** A turn that ends with **no client attached** notifies its user,
category `message` (channel from the user's preferences, §4.4): title
`"<ASSISTANT_NAME|ERI> ha risposto: <conversation title>"` (or "… non è riuscito a
rispondere: …" on error), body = start of the answer, `deep_link: brain://chat/<id>`.
No notification when a client is attached or after a `cancel`.

**Clients.** ERI Chat (Android) and the web chat treat a socket that closes mid-turn as
"ERI is still answering…", reconnect and `attach`; on open/deep link they check
`GET …/turn` and re-attach when `streaming`.
ERI Chat (Android) does not reconnect while in the background or offline (the server's
notification is the signal there); back on screen or online it re-attaches, falling back
to `GET …/turn` (finished → reload the stored answer with its steps) when the socket cannot
open. Only after 3 failed tries on screen and online does the answer show an error, with
«Riprova» (reconnect/reload), never "send again".

#### 16.8.1 A sent message is never lost (2026-10-14, branch `fix/chat-lost-message`)

Field report: a message sent while brain-assist was being recreated by a
deploy (the socket opened on the old process, which got SIGTERM before the turn's
first model call) vanished: back in the app, `attach` answered `turn_state` not
streaming, the app reloaded the conversation, and the server had never stored the
question (it stores the user message together with its answer).

- **Phone outbox (ERI Chat).** Every sent message is kept on the device
  (SharedPreferences per profile: turn id, conversation, text, parent, model,
  `ask_answer`, mode, sent-at, attempts) until the conversation shows it. After any
  reload of that conversation (end of a turn, `attach`/`GET …/turn` not streaming, a
  chat opened after the process was killed) the app looks for it among the last user
  messages of the branch: found → forgotten; not found → sent again with the **same
  `turn_id`**, if it is less than 10 minutes old, without attachments, and sent fewer
  than 3 times; otherwise it goes back in the composer with a notice. An `error` for
  the turn or a socket that cannot open at send time also puts the text back in the
  composer; `cancel` forgets it.
- **Idempotent `text`.** A `text` whose `turn_id` is the running turn of that
  conversation (same user) attaches the sender to it (as `attach`: `turn_state`
  streaming, then the stream); one whose `turn_id` is the conversation's last turn
  with status `done` gets `turn_state {status: done}`. A turn id last seen as `error`
  (including `interrupted`) runs normally. Attachments sent with the duplicate are
  dropped.
- **Shutdown drain.** On SIGTERM, after uvicorn has closed the sockets (the chat
  turns go on detached), brain-assist waits up to `TURN_DRAIN_S` seconds (default 30,
  `0` = off) for the running turns to finish, so a deploy records (and notifies) the
  answers being written instead of interrupting them. The compose file sets
  `stop_grace_period: 45s` for brain-assist; keep it above `TURN_DRAIN_S`.

#### 16.8.2 An interrupted turn still records its request (2026-10-17, branch `fix/assist-pill-call-lost-turn`)

Scenario: the pill is asked to call someone. The request turn was
cut off (the pill closed while pending on the confirmation card) and nothing
was recorded: the next turn had no memory of the request, and ERI improvised
without it — in that incident it sent an SMS saying «chiamata in corso»
instead of dialing (the tool descriptions in `PhoneTools.kt` and the IDENTITY
rule in `prompt.py` now forbid the substitution).

A cancelled turn of a **non-background** client (barge-in, app closed,
explicit `cancel`) is now recorded **as an interrupted turn**. Background
clients (`chat`, `api`) keep the opposite rule (§16.8.1): their cancelled
turns are intentionally forgotten, with or without the note.

- the user message is stored with `meta.interrupted = true` (and the voice
  marker as usual), closed by a short assistant note (`meta.interrupted`,
  `meta.note`): «Turno interrotto: eseguite …; la risposta non è arrivata.»
  when phone actions had already been executed, otherwise «Turno interrotto
  prima di rispondere: la richiesta non è stata eseguita.» Actions that
  already ran are tracked on the turn state across the pause/resume of a
  device action, so a cancelled follow-up never reports them as unexecuted;
- the exchange up to the interruption (request, tools called with their
  results, note) is also appended to the **in-memory** history of the same
  session: a daily conversation inherits no earlier turn (§16), so without
  this a next turn of the same session (a barge-in repeat) would still not
  know the request was left undone. In that copy every tool call of the
  interrupted turn is closed with a result (a synthetic «Non eseguita: il
  turno è stato interrotto.» when it never arrived), so the next request to
  the model is provider-valid, and the appended messages carry the stored
  ids (`_mid`, §34) so a later condensation can end its summary exactly
  there;
- it happens once per turn, at ANY point of it: from the running path
  (`orchestrator._run_guarded`, on `CancelledError`), from the paused path
  (`ws.py`: a turn waiting on a device action whose connection is gone), and
  from the preparation window (a cancel before the turn state existed —
  prefetch, context window, condensation — is recorded from the raw request);
  status semantics are unchanged (`error` + `cancelled`) and a cancelled turn
  still sends no notification;
- when the first turn of a conversation is interrupted, the conversation is
  created with the binding's title policy (§16) — a daily conversation gets
  its day, not the raw request.

The transcript (ERI Chat) and the end-of-conversation memory (§14) now see
the unexecuted request instead of it vanishing.

#### 16.8.3 A failed turn keeps the message (2026-10-25)

A turn that fails with an error (`llm.timeout`, `llm.busy`, any exception) used
to lose the user's message: it was stored only with the answer. Now, for every
client including `chat` and `api`, the message and its attachments are stored
with `meta.turn_id`, closed by an assistant note («Il modello è occupato… Riprova
tra poco.», `meta.error`). A re-send with the same `turn_id` (the phone's outbox)
reuses that message instead of adding a second one. The stored turn status of a
conversation is not overwritten by a Deep Research run (`research-*`) while the
person's own turn is `streaming` or `error`.

A step cut by `max_tokens` with no text and no tool call, when the one extra
step of B1 is not available (last step, or already used), gets one step without
tools on the default model (`TRUNCATED_SUMMARY_TOKENS`, default 1500) that sums
up the tool results; if that fails too, the answer says why and lists the tools
that ran, instead of «Scusa, non sono riuscito a formulare una risposta».

### 16.9 Offline turns from the phone (2026-10-07, branch `feat/eri-chat-offline`)

When the server cannot be reached, ERI Chat answers on the phone with the local
model lent by ERI Brain (bound service `LocalBrainService`, guarded by a
`signature` permission) and a small retrieval over ERI Brain's on-device
brain cache. Those turns are queued on the phone and, back online, stored here
**as they are** — never re-run:

`POST /v1/history/conversations/{cid}/offline-turns`
`{"messages": [{"client_id", "role": "user"|"assistant", "content", "created_at"?, "model"?}, …]}`
(1-200 messages) → `{"conversation", "added", "skipped"}`.

- Appended after the active branch's leaf, chained in order; the last one becomes
  the leaf. Stored with `meta.offline = true`; `GET …/conversations/{cid}` shows
  `"offline": true` on those messages.
- Idempotent on `client_id` (a retried sync skips what is stored and chains after it).
- Chats only (`chat`, `imported`, not read-only) → otherwise 409 `history.read_only`;
  invisible conversation → 404. A chat started offline is created first with
  `POST /v1/history/conversations`, then filled with this call.

### 16.10 Seen cursor shared by all a person's devices (2026-12-15, branch `feat/chat-seen-sync`)

The «unread» dot used to be computed from a *seen* time kept on each device (web: localStorage; apps:
the device store), so a chat opened on the phone stayed unread on the web and the other way round.
The cursor now lives on the server, **per person and per conversation**, and every client merges it with
its local copy (kept as the offline cache).

- **Store**: table `conversation_seen (conversation_id, user_id, seen_at)` (migration 20, `ON DELETE CASCADE`).
  Monotonic: `seen_at` only moves forward. It is NOT a column of `conversation_user_state`, because that
  table also decides which chats the retention purge keeps (§16.4). Existing rows have no cursor (`null`):
  there is no backfill, clients fall back to their local rule.
- **Write**: `POST /v1/history/conversations/{id}/seen {ts}` → `{conversation_id, seen_at}` (the stored value).
  Idempotent; an older `ts` changes nothing; `ts` beyond now + 60 s is clamped (a skewed clock cannot park
  a chat as «seen» for ever). Same visibility rule as every conversation route (§16.6, spaces and projects
  included): a chat the person cannot see answers 404, and the cursor is always the caller's OWN
  (`acc.viewer`), also for a shared account's chats. It does not touch `updated_at`.
- **Read**: every conversation row (list, search, single get) carries `seen_at`, absent when the person has no
  cursor yet. Old clients ignore it and the route; new clients tolerate a server without either, so no flag.
- **Unread rule** (all clients): `updated_at > max(local_seen, server_seen) + 1 s`. The brand-new-device
  baseline («now» on the first run) applies **only** to a chat with no server cursor; where the server has
  one it wins. A client never posts a cursor it merely received in a list.
- **When a client marks**: opening a chat marks it locally at once and posts in the background (coalesced,
  kept and retried when offline; the apps also re-send, on the next list, a mark newer than the server's).
  A chat on screen that changes while open (the person's own message, its answer) is seen at that moment.
  Hence: the person's own message from device A moves the cursor to the update time, so device B shows the
  chat unread **only if something newer arrives afterwards**.
- **Live**: no new socket event. `conversation_updated` reloads the chat on screen in every client, so a
  `seen` reason would cost a reload per open; other devices pick the cursor up with their next list read
  (open, focus, pull to refresh).
