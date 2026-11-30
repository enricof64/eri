## 4. Aggiunte v1.1 (2026-10-06)

> **Historical document in Italian.** This section was written in Italian before the project went public and is kept as it was; it is not translated. Newer sections are in English. Do not edit its meaning without a new section that supersedes it.

Decisioni di progetto della v1.1.

### 4.A Notifiche: UnifiedPush (niente Firebase/FCM)
- L'app è un client **UnifiedPush**; il distributore è l'app **ntfy** già sul telefono
  (server `https://ntfy.example.com`, auth deny-all → serve un utente/token dedicato).
- Alla registrazione l'app riceve un endpoint UnifiedPush e lo manda a `brain-assist`
  (`POST /v1/app/push/register {profile, endpoint, device_id}`); il server lo salva per profilo.
- Il server invia notifiche (risposte di deleghe in background, promemoria, conferme
  richieste, briefing) con payload JSON `{type, title, body, deep_link, turn_id?}`;
  l'app mostra la notifica e il tap apre la schermata giusta (deep link `brain://…`).
- Libreria Android: `org.unifiedpush.android:connector` (+ fallback "nessun distributore":
  avviso in app, nessun polling).
- Lato server: utente ntfy dedicato `brain-assist` con permessi di scrittura solo sui
  topic generati per gli endpoint UnifiedPush.

#### 4.A.1 API definitiva (implementata il 2026-10-06, ramo `feat/notifiche-accesso`)
Codice: `brain-assist/assist/push.py` (router incluso in `main.py`).

| Metodo e percorso | Corpo → risposta |
|---|---|
| `POST /v1/app/push/register` | `{endpoint, device_id, profile_label?, instance?, p256dh?, auth?}` (accetta anche `profile` come sinonimo di `profile_label`) → `{ok, user_id, replaced, registration}`. Chiave: `(user_id del token, device_id, instance)`; ri-registrare aggiorna, e una nuova registrazione dello stesso `device_id` sostituisce le precedenti dello stesso utente (`replaced`). Si salvano nome e SHA-256 del token, mai il token. |
| `DELETE /v1/app/push/register` | `{device_id, instance?, endpoint?}` → `{ok, removed}` |
| `GET /v1/app/push/register` | → `{user_id, configured, registrations[]}` (endpoint troncato: è una capability); ogni voce ha `healthy`, `reason`, `stale`, `current_token` |
| `GET /v1/app/push/status?device_id=` | Salute della registrazione di questo telefono → `{registered, healthy, reason, …}`; `reason` ∈ `not_registered`, `token_revoked` (token revocato/scaduto: registrazione *stale*, non si invia e non conta come consegnata), `different_token` (registrata con un altro token: l'app deve ri-registrarsi), `delivery_failing` (≥3 invii falliti). |
| `POST /v1/app/push/test` | `{device_id?, title?, body?}` → `{sent, failed, results[]}`; 404 `push.no_devices` se l'utente non ha dispositivi |

- **`instance`** = id del profilo nell'app (istanza UnifiedPush): un telefono con
  più profili ha un endpoint per profilo. All'invio si manda **una** notifica per
  `device_id` (la registrazione più recente), così due profili dello stesso utente
  sullo stesso telefono non la duplicano.
- **Endpoint ammessi** (anti-SSRF): solo sotto `PUSH_ALLOWED_PREFIXES` (default
  `https://ntfy.example.com/`), un solo segmento di percorso, query vuota o `up=1`.
  Altrimenti 422 `push.endpoint_not_allowed`.
- **Cifratura**: se l'app manda `p256dh`/`auth` (connector UnifiedPush 3.x) il
  corpo è cifrato RFC 8291 `aes128gcm`; senza, JSON in chiaro (il connector lo
  consegna con `decrypted=false`). ntfy, con le chiavi, vede solo byte opachi.
- **Payload** (dopo la cifratura, lo stesso JSON): `{type, title, body, deep_link, turn_id?, priority_hint?}`;
  `type` ∈ `assist|reminder|system|briefing|confirm|test` (altro → `system`);
  `deep_link` solo `brain://…` (altro → `null`). `priority_hint` ∈ `info|warning|critical`
  (la categoria `alert` di `notify()` vale `warning` se non indicato; accetta anche
  `priority` in stile ntfy, 4→`warning`, 5→`critical`). Canali Android (id versionati
  `*_v2`, perché Android non lascia alzare l'importanza di un canale esistente; i vecchi
  si cancellano conservando importanza/suono se l'utente li aveva cambiati):
  `approval*` → «Approvazioni» (HIGH); `priority_hint` `warning`/`critical` o `type=alert`
  → «Allarmi» (HIGH); `assist`/`confirm` o deep link `brain://chat/…`/`brain://code/…`
  → «Assist» (HIGH, heads-up); `reminder`/`briefing` → «Promemoria» (DEFAULT); il resto
  → «Sistema» (DEFAULT).
- **Ri-registrazione** (app): l'app ripete `POST /register` quando cambia il token del
  profilo (onboarding, «Cambia token»), al cambio di profilo, all'avvio se l'ultima
  registrazione riuscita ha più di 7 giorni o è stata fatta con un altro token/endpoint
  o se `GET /status` dice `healthy:false`, e a ogni endpoint nuovo del distributore.
  Mai un declassamento in chiaro: l'app manda sempre le chiavi Web Push salvate; se non
  le ha, chiede al distributore una registrazione nuova (endpoint + chiavi). Il server, se
  una ri-registrazione arriva senza chiavi, tiene quelle precedenti del device solo se
  l'endpoint è lo stesso; endpoint nuovo senza chiavi su un device cifrato → 409
  `push.keys_required`.
- **Deep link** riconosciuti dall'app: `brain://today`, `brain://eri[?turn_id=…]`,
  `brain://memories`, `brain://journal`, `brain://tasks`, `brain://contacts`,
  `brain://profiles`, `brain://add-profile?server=…&token=…&name=…`. Le schermate
  che l'app non ha ancora aprono «Oggi».
- **Uso interno** dal server: `await push.send_push(user_id, payload, device_id=None)`.
  Endpoint 404/410 → registrazione rimossa; 401/403 da ntfy → errore nei log e
  nell'esito, registrazione tenuta.
- **ntfy**: un utente dedicato (es. `brain-push`), **write-only su `up*`**,
  token in `NTFY_PUSH_TOKEN` (nel `.env` di brain-assist), allegato
  solo alle richieste verso `NTFY_PUBLIC_BASE`. Il telefono si abbona ai suoi
  topic `up*` con l'utente configurato nell'app ntfy (per esempio `alice`, admin): un
  secondo utente (`bob`) avrà bisogno di un utente ntfy con lettura su `up*`.
- **Variabili**: `PUSH_STORE` (default `/data/push.json` → **montare un volume
  su `/data`**, altrimenti le registrazioni si perdono a ogni ricreazione del
  container), `NTFY_PUSH_TOKEN`, `NTFY_PUBLIC_BASE` (default
  `https://ntfy.example.com`), `NTFY_INTERNAL_BASE` (facoltativa, es.
  `http://192.0.2.10:2586`: stessa POST ma in LAN, senza DNS/Caddy),
  `PUSH_ALLOWED_PREFIXES`, `PUSH_TTL_S` (86400), `PUSH_ENCRYPT` (1).
  Dipendenza nuova: `cryptography` (in `requirements.txt`).

### 4.A-bis Accesso con QR (2026-10-06)
Contenuto del QR (generato dalla dashboard, Impostazioni → «Collega l'app»), dal
2026-10-11 (audit multi-utente, punto 21): **un codice monouso, non il token**:
`{"v":2,"server":"https://assist.example.com","pair":"sbpair_…","name":"…"}` (JSON, caratteri
non ASCII come `\uXXXX`), oppure l'URI `brain://add-profile?server=…&pair=…&name=…`.

- La dashboard chiama mem0-api `POST /v1/app-pairing/` `{name, expires_days, label}`
  (identità OIDC): il token si conia con le regole di `POST /v1/mcp-tokens/` (scope `@me`,
  ≤ 365 giorni) ma la risposta porta solo `{code, expires_in: 300, name, id, …}`.
- L'app manda il codice a brain-assist `POST /v1/app/pair` `{"code":"sbpair_…"}`, senza
  bearer: brain-assist lo gira a mem0-api `POST /v1/app-pairing/redeem` col token di
  servizio e risponde `{token, name, label}` (`Cache-Control: no-store`). Errori:
  404 `pairing.invalid` (sconosciuto, usato o scaduto), 429 `pairing.rate_limited`
  (10/min per IP, 60/min in tutto), 502 `pairing.unavailable`.
- Monouso: il primo scambio brucia il codice (un solo UPDATE con lock). Un codice mai
  usato scade in 5 minuti e il suo token viene **revocato**. Nel database il token
  aspetta cifrato con il codice, di cui si tiene solo l'hash.
- Formato vecchio `{"server":…,"token":"sbmcp_…","name":…}` / `brain://add-profile?token=…`:
  ancora accettato durante la transizione, segnalato come deprecato nell'app; la
  dashboard lo genera solo se mem0-api non conosce ancora `/v1/app-pairing/` (404).
- `http://` solo verso LAN/Tailscale (IPv4 privati, 100.64/10, loopback, IPv6 ULA,
  nomi senza punto, `.local`/`.lan`/`.home.arpa`/`.internal`): nell'app
  (`ServerUrlPolicy.kt`, anche per l'inserimento a mano) e nella dashboard.

L'app accetta anche un token nudo `sbmcp_…` (inserimento manuale). Parser comune e
testato: `core/network/…/profile/ProfileInvite.kt`.

### 4.B Coesistenza modello locale / cloud — routing a 4 livelli
| Livello | Motore | Quando | Obiettivo |
|---|---|---|---|
| 0 | **Regole sul telefono** (pattern/regex, italiano) | comandi chiusi: timer, sveglia, torcia, volume, play/pausa/avanti, apri app, naviga verso casa/lavoro, DND | < 100 ms, nessun modello |
| 1 | **Modello locale** (LiteRT-LM Gemma E2B/E4B QAT) | comandi telefono liberi, risposte brevi senza dati personali, **sempre se offline**, riassunto privato dello schermo per app sensibili | ~0,5–1 s |
| 2 | **Cloud senza ragionamento** `eri-tastiera` | tutto ciò che richiede ERI Brain, web, casa, persone, documenti: **default** | 1–3 s |
| 3 | **Cloud con ragionamento** `eri-high` | "pensaci bene/ragiona", domande complesse (classificate dal router), richieste esplicite | 5–30 s |

Regole di escalation:
- Si parte dal livello più basso che può bastare; si sale se: nessuna regola corrisponde (0→1),
  il modello locale ha bassa confidenza o serve un dato del server (1→2), il router server
  classifica la domanda come complessa o l'utente lo chiede (2→3).
- **Offline** → solo livelli 0–1, l'Assist lo dichiara ("sono offline, risposta locale");
  le richieste che servono il server vengono messe in coda e notificate (UnifiedPush) quando
  tornano online, se l'utente lo vuole.
- Il server può chiedere al telefono di eseguire il modello locale (`local_infer`) per
  piccole classificazioni/riassunti privati.
- L'app registra le richieste ripetute risolte ai livelli 1–2 e propone di promuoverle a
  regola di livello 0 (es. "Buonanotte" → DND + sveglia 7:00).
- Ogni turno riporta in `timings` il livello usato (`tier: 0|1|2|3`) per misurare il mix.
- Interfacce: `shared/commonMain` → `TierRouter`, `LocalRules`, `LocalModel` (expect/actual),
  `CloudAssist`; implementazioni Android in `androidApp`.

> **Aggiornamento 2026-10-07 (decisione del proprietario, sostituisce la riga «1» qui sopra):**
> **server raggiungibile → server**. Il livello 1 (modello sul telefono) si usa SOLO se
> il server non c'è (offline, o rete sì ma server che non risponde: connessione fallita,
> turno muto, WebSocket caduto a turno aperto) o in modalità privata. Online i comandi del
> telefono in forma libera e le domande brevi vanno al server (che ha gli strumenti del
> telefono); sul telefono restano solo le regole deterministiche del livello 0. Una
> connessione lenta ma riuscita NON manda più la voce sul telefono, e un WebSocket chiuso
> a riposo non segna più la rete come guasta. Ogni decisione è una riga di log
> `BrainRouter`: `livello=L2 (server) server_raggiungibile=sì motivo=default_server`.

#### 4.B.1 Implementazione app (P4a, 2026-10-06, ramo `feat/p4-modello-locale`)
Codice: `apps/brain-android/core/assist/…/assist/local/` e `…/assist/offline/ModelFiles.kt`.
- `timings.tier` (0-3) c'è in ogni turno: il telefono lo scrive per i turni
  locali; per quelli del server, se il server non lo manda, lo deduce dal
  modello (`eri-high` → 3, altrimenti 2). **Il server può aggiungerlo** (2/3)
  senza rompere nulla.
- Turni scritti: livelli 0-1 PRIMA di aprire il WebSocket (offline nessun
  errore di rete). Turni a voce con STT del server: dopo `transcript` final,
  **solo il livello 0**; se una regola li prende, l'app manda `cancel` per il
  turno del server ed esegue in locale (il server ha già fatto partire
  `eri-tastiera`: costa qualche centinaio di ms di GPU sprecati, nessun effetto).
  *Proposta lato server (non fatta):* `audio_end {turn_id, transcribe_only: true}`
  → solo `transcript`, poi l'app manda `text` o niente: niente modello avviato invano.
- `context`/`hello` invariati; nessun messaggio nuovo nel protocollo.
- Livello 1 (LiteRT-LM): uscita JSON vincolata `{kind: tool|answer|escalate,
  tool, args, say, confidence}`; online, confidenza < 0,6 o `escalate` → cloud.
  Le azioni del modello locale passano dal Device Agent con le stesse conferme
  (SMS/chiamate: sempre).
- Coda offline: sul telefono (max 20, per profilo), svuotata col REST
  `/v1/assist` quando la rete torna, risposta come notifica locale (non
  UnifiedPush: la notifica la fa l'app stessa).
- Non fatti: `local_infer` chiesto dal server, promozione automatica delle
  richieste ripetute a regole di livello 0, `/v1/app/offline-pack` («Brain in tasca»).

### 4.C Funzionamento offline completo (voce IT/FR/EN sul telefono)
Richiesta del proprietario (06/10): senza connessione l'Assist continua a funzionare col modello locale, con STT e TTS locali in italiano, francese e inglese.
- **Runtime unico: sherpa-onnx** (Apache-2.0, binding Android/Kotlin) per VAD (Silero), wake word (KWS "Jarvis"), STT e TTS.
- **STT locale**: Parakeet TDT 0.6B v3 int8 (multilingue, ~0,6 GB) — alternativa Whisper small/turbo. Lingue it/fr/en; lingua dal profilo o rilevata.
- **TTS locale**: Piper, una voce per lingua (~60 MB ciascuna); alternativa Kokoro. Ripiego finale: TTS di sistema Android.
- **Modalità**: online = STT/TTS sul server (Whisper GPU + voce ERI); offline o rete scarsa (timeout/RTT alto) = passaggio automatico a STT/TTS locali + livelli 0–1, dichiarato all'utente, richieste server in coda; modalità "privata" manuale = tutto sul telefono anche online.
- **Scaricamento a richiesta** dalle impostazioni (modello LLM locale, STT, voci per lingua; totale ~1–2 GB), con verifica SHA256 e spazio libero; l'APK resta leggero.
- Interfacce in `shared/commonMain`: `SpeechToText`, `TextToSpeech`, `Vad`, `WakeWord` con implementazioni `Server*` e `Local*` (Android: sherpa-onnx).
- **Implementato (P4b, 06/10, ramo `feat/p4-voce-offline`)**: `core/assist/…/assist/voice/offline/`. L'implementazione «Server*» è il WebSocket stesso (il server fa STT+modello+TTS nel turno); quella locale è `LocalAssistTransport`, che parla lo stesso protocollo §1.3 sul telefono, così `AssistVoiceSession` non cambia. Chi risponde offline è l'interfaccia `OfflineBrain` (aggancio per il router §4.B di P4a). Soglie della rete scarsa: connessione > 3 s o fallita, 2 connessioni > 1,5 s di fila, nessun messaggio del server 6 s dopo `audio_end`/`text`, WS caduto → telefono per 60 s; il turno in corso si rigioca sul telefono. Modelli: Parakeet TDT 0.6B v3 int8, Piper paola/siwis/cori, KWS gigaspeech 3.3M (vedi PROGRESS.md).


#### 4.C.1 Connection dropped with nothing in flight (2026-10-14, branch `fix/pill-feedback`)

Observed on a phone: brain-assist was restarted by a deploy while the pill was listening;
the WebSocket closed with no turn open, `FailoverTransport` (correctly) did not fail over,
and `AssistVoiceSession` went to `ERROR` («Connessione con ERI persa»), closed the
microphone and played the error cue. Now (Android only, no protocol change):

- a drop **with no turn open** is not an error: `VoiceState.reconnecting = true`, the
  microphone stays as it was, and the session retries the **server only**
  (`HybridAssistConnector.connectServer`: fails fast, is not remembered in
  `NetworkHealth`, so a restart does not keep the voice on the phone for the next minute)
  every 0.25-3 s for `VoiceConfig.reconnectWindowMs` (20 s);
- a request made meanwhile (voice or typed) waits in an outbox (one turn, audio capped at
  60 s; a `cancel` drops it) with the status «Mi ricollego a ERI…», and goes out whole on
  the new connection; after `reconnectTurnWaitMs` (4 s) it takes the normal `connect`
  instead, which falls back to the phone (§4.C, `LocalAssistTransport`: rules and the local
  model for what they can do, the queue for the rest);
- only when that last step fails too does the pill show an error, and only if a request
  was waiting; at rest it just stays disconnected and the next request starts over;
- a connection that drops again before any frame after the last step ends the attempts
  (no loop). A drop **mid-turn** is unchanged (the hybrid connector replays the turn on the
  phone; other transports report the error).

`VoiceState.onDevice` tells the UI that the answer comes from the phone (levels 0-1 of
§4.B, or the phone's transport): the pill's EriOrb shows a discreet cue for it
(`rememberVoiceVisuals(onDevice = …)`, core/designsystem: a thin shimmering inner contour,
plasma a little more aqua and a third slower; additive over every mode).

---



