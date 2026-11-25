# apps/brain-android — app "ERI Brain" (formerly Second Brain) + Brain Assist, "ERI Chat", "ERI Note", "ERI Task"

Una build Gradle, **più app su un core comune** (vedi «Architettura» sotto):

- **ERI Brain** (`androidApp`): l'app completa (launcher) e l'**Assist**, il
  pannello che sale sopra l'app corrente col tasto laterale (SPEC §0);
- **ERI Chat** (`app-chat`): chat per progetti sulla cronologia del server
  (SPEC §16) — vedi «ERI Chat» sotto;
- **ERI Note** (`app-notes`): note offline-first sul Nextcloud Notes dell'utente
  (SPEC §24) — vedi «ERI Note» sotto;
- **ERI Task** (`app-tasks`): attività offline-first — vedi «ERI Task» sotto.
- **ERI Telefono** (`app-phone`, prototipo P1, non pubblicata): compositore secondario con T9, recenti, contatti, «Chiama con» WhatsApp per contatto, scheda del Brain, registrazione sperimentale via Shizuku — SPEC brain-assist §189.

Android Auto: solo **ERI Chat** (SPEC §179); ERI Brain non compare nell'auto.
Contratto con il server: [`docs/brain-assist/SPEC.md`](../../docs/brain-assist/SPEC.md).

## Stato reale — leggere prima del resto

Tre parole, tre cose diverse: **compila** (CI verde), **testato** (test
automatici verdi), **eseguito** (girato davvero, con prova).

| Parte | Compila | Testato | Eseguito |
|---|---|---|---|
| `core:model`: modelli REST (§1.2) e WS (§1.3) | ✅ | ✅ 57 test unitari | — |
| `core:network`: `BrainApi` (Ktor/OkHttp) | ✅ | ✅ con `MockEngine` | ✅ emulatore → server finto |
| `core:network`: profili + token in `SecretStorage` | ✅ | ✅ | ✅ emulatore |
| `core:assist`: `AssistTextSession` (loop delle device_action) | ✅ | ✅ | ✅ emulatore: `set_timer` → `action_result` → risposta |
| `core:network`: `AssistSocket` (WebSocket, P1) | ✅ | ✅ codifica + `AssistVoiceSession` con trasporto finto | ✅ emulatore → `brain-assist` di sviluppo |
| Onboarding / login con token | ✅ | — | ✅ emulatore |
| Cambio profilo (sheet) | ✅ | — | ⚠️ non provato a mano |
| Schermata **Oggi** (`/v1/app/today`) | ✅ | parser ✅ | ✅ emulatore, telefono e 2448×1848 |
| Chat **ERI** (`/v1/assist`, con tempi) | ✅ | — | ✅ emulatore |
| Token cifrati (AES-GCM, Android Keystore) | ✅ | — | ✅ emulatore (salva e rilegge) |
| `set_timer` / `set_alarm` / `open_app` | ✅ | logica comune ✅ | `set_timer` ✅ (timer vero nell'Orologio); gli altri due no |
| Ruolo **assistente digitale** + pannello overlay | ✅ | — | ✅ emulatore: ruolo accettato, pannello aperto col tasto ASSIST, turno testuale riuscito |
| Scansione QR del token (ZXing) + deep link `brain://add-profile` | ✅ | parser ✅ (11 test) | ✅ emulatore: deep link → profilo verificato; scanner aperto col permesso CAMERA chiesto al tocco. Lettura di un QR vero: solo sul telefono |
| Notifiche UnifiedPush (distributore ntfy) | ✅ | payload/canali/API ✅ (4 test) | ✅ emulatore + ntfy 1.25.2: endpoint registrato, notifica cifrata ricevuta e decifrata, tap → ERI, rimozione profilo → DELETE sul server |
| Deep link `brain://` (Oggi, ERI, profili; il resto → Oggi) | ✅ | ✅ | ✅ emulatore |
| Profili: rinomina, rimozione che spegne le notifiche | ✅ | — | rimozione ✅ emulatore; rinomina non provata a mano |
| ERI Chat + ERI Note: «Account / Profilo» (nome, server, prefisso del token, stato), «Cambia token» (incolla/QR/ERI Brain, verificato con `/v1/me`, il vecchio resta se fallisce o è di un altro utente), «Esci» (token cancellato dal Keystore; Note: modifiche non sincronizzate → sincronizza prima / tienile sul telefono / eliminale esplicitamente; Chat: coda offline mostrata prima di cancellare la cache), banner «Token non valido o revocato» su qualunque 401 (`SessionWatch` nel client HTTP) | ✅ | ✅ `AccountTest` (20), `KeptNotesTest` | ✅ emulatore con server finto: revoca → banner → cambio token; logout Note con nota non sincronizzata tenuta e riadottata; logout Chat |
| Voce in tempo reale (WS, Silero VAD, AudioTrack, barge-in) | ✅ | ✅ 11 test | ✅ emulatore con WAV al posto del microfono |
| Assist a pillola, vetro, bagliore sui bordi | ✅ | — | ✅ emulatore; telefono di prova ❌ |
| P2 «Mani»: `contacts_search`, `send_sms`, `call`, `calendar_events`, `calendar_create`, `navigate`, `media_control`, `set_volume`, `dnd`, `flashlight`, `read_notifications` (SPEC §1.6.1) | ✅ | logica comune ✅ (`PhoneToolsTest` + 2 in `VoiceSessionTest`) | ❌ mai eseguiti |
| P2: permessi al primo uso (chip «Consenti» → `DevicePermissionActivity`), testo SMS modificabile, luoghi «casa»/«lavoro» | ✅ | — | ❌ |
| P3 «Occhi»: testo dello schermo nel `context`, screenshot solo con «Guarda» o frase («cosa vedi qui?», it/fr/en) | ✅ | ✅ `LookIntent`, `VisionPolicy`, sessione voce (turno rifatto) | ❌ |
| P3: app escluse (banche, password manager, FLAG_SECURE), Profili → Privacy dello schermo | ✅ | ✅ filtro e store | ❌ |
| P3: foto da galleria (Photo Picker) e scatto, nella pillola e nella chat, con miniature | ✅ | ✅ multipart REST, dimensioni JPEG | ❌ |
| P3: videochiamata a turni (CameraX, fotogramma a fine parlato) | ✅ | ✅ ordine `screenshot` → `audio_end` | ❌ |
| P4 «Locale»: regole di livello 0 (timer, sveglia, torcia, volume, musica, app, casa/lavoro, DND; it/fr/en) | ✅ | ✅ `LocalRulesTest` (100+ frasi, negative comprese) | emulatore via `LocalTestReceiver` |
| P4: `TierRouter` 0-3, coda offline, ganci in voce/chat, `timings.tier` + pillola L0-L3 | ✅ | ✅ `TierRouterTest`, `LocalVoiceSessionTest` | ❌ UI non provata a mano |
| P4: modello locale LiteRT-LM (Gemma 4 E2B/E4B), scheda «Modello sul telefono», download con ripresa + SHA-256 | ✅ | ✅ `ModelFilesTest` (finti) | parziale: LiteRT-LM su emulatore con un modello piccolo di prova; Gemma 4 mai eseguito |
| P4b voce offline: STT Parakeet, TTS Piper it/fr/en + sistema, modalità automatica/privata, ripiego del server a metà turno | ✅ | ✅ 3 file di test (frasi, lingua, regola, scaricamento, trasporto locale) | ✅ emulatore con WAV; telefono di prova ❌ |
| P4b parola di attivazione («Jarvis» o «Ehi ERI», KWS, servizio `microphone`, spento di default) | ✅ | — | ✅ emulatore con WAV; microfono vero e batteria ❌ |
| P4b scaricamento dei modelli (Profili → Voce offline) | ✅ | ✅ ripresa/SHA/spazio/Wi-Fi con finti | ✅ emulatore: 2 pacchetti da GitHub |
| ERI Chat: pannello (categorie, progetti, fissate, ricerca, archivio, mie/condivise), streaming WS con `client: "chat"`, Markdown (codice/tabelle/link), rami ‹ 2/3 ›, modifica, rigenera, «Ragiona», allegati, voce, offline in sola lettura, `brain://chat/<id>` | ✅ | ✅ 29 test (view model, reducer, paging) + `HistoryApiTest`, `HistoryModelsTest` | ✅ emulatore, telefono e 2176×1812, contro `brain-assist` di sviluppo (main + `model` sul WS) con dati finti |
| «Continua in ERI Chat» dalla pillola (e azione sulle notifiche di risposta): turni dell'Assist promossi in una chat vera, link `brain://chat/<id>` validato, sblocco se bloccato, pagina di download dal server se ERI Chat manca | ✅ | ✅ `ChatLinkTest`, `ChatContinuationTest`, `VoiceSessionTest`, `ConversationViewModelTest` | ✅ emulatore contro `brain-assist` di sviluppo: avvio a caldo e a freddo, telefono bloccato con PIN, app mancante; azione sulla notifica non provata |
| ERI Chat **Deep Search** (SPEC §29.1): chip on/off nel composer, vale per il prossimo messaggio (`mode: "deep_research"` sul WS), si spegne dopo l'invio; messaggio marcato «Deep Search» | ✅ | ✅ `ConversationViewModelTest`, `ConversationReducerTest`, server `test_deep_research.py` | ❌ non provato a mano |
| ERI Chat **live** (SPEC §153): risultati dei lavori in background e turno di continuazione mostrati nella chat aperta (`conversation_updated` + controllo di `…/turn` mentre `bg_pending > 0`), «Lavoro in background finito» come chip, riga «cosa sta facendo ERI» con tempo che scorre, passaggi ripiegati «N passaggi · 2m 10s», fonte del Brain aperta al passaggio/citazione | ✅ | ✅ `ChatLiveTest`, server `test_chat_live.py` | ❌ non provato a mano |
| ERI Chat «Code»: nuova sessione stile Claude Code (SPEC §28.5) — progetto dal catalogo (badge GitHub/Forgejo/grafo) → sorgente (locale, aggiornato dalla forge, clone, nuovo) → sessione vuota con «Ambiente pronto», primo messaggio scritto dentro; impostazioni ripiegate | ✅ | ✅ `CodeViewModelTest`, server `test_code.py`, runner `test_sessions.py` | ❌ non provato a mano |
| ERI Chat **offline** (SPEC §16.9): modello locale e cache del brain prestati da ERI Brain (`LocalBrainService`, permesso `signature`), coda dei turni offline sincronizzata al ritorno online (`POST …/offline-turns`) | ✅ | ✅ `OfflineChatTest`, `LocalBrainTest`, `ServerReachabilityTest`, `LocalBrainManifestTest`, server `test_history_offline.py` | ✅ emulatore con un modello di prova piccolo (Qwen3 0.6B `.litertlm`) e una cache finta; Gemma 4 E2B mai eseguito |
| P6 «ERI in auto» in ERI Brain: **tolto il 2026-11-08** (SPEC §179), Android Auto solo in ERI Chat; restano in `core:assist` i pezzi comuni (microfono dell'auto, conferma a voce, navigazione sull'auto) | — | ✅ parti pure (`CarModeTest`) | — |
| §170 ERI Chat in auto: chiamata a voce con l'orb v2 (PaneTemplate, microfono e casse dell'auto, a turni, «basta» chiude, approvazioni a voce) | ✅ | ✅ parti pure (`CarCallTest`: stati dell'orb, turni, saluto, microfono finto) | ❌ niente DHU qui; da provare in auto |
| §183 ERI Chat in auto: scorciatoie secondarie «Portami a casa»/«Musica»/«Leggi i messaggi», controllo dell'origine dell'installazione | ✅ | ✅ `CarExtrasTest` | ❌ da provare in auto |
| §172 ERI Chat in auto fa cose sul telefono: chiamate in vivavoce (ERI in pausa durante la telefonata), SMS, «leggimi i messaggi», navigazione sullo schermo dell'auto, musica, volume, timer, rubrica, calendario; conferma a voce; pagina «ERI in auto» per i permessi | ✅ | ✅ `CarPhoneToolsTest` (ordine, conferme, permessi, pausa in chiamata) + 3 in `VoiceSessionTest` | ❌ niente DHU qui; da provare in auto (passi sotto) |

**"Eseguito" vuol dire emulatore Android 35 + server finto** (risposte fisse,
stessa forma del server vero letta dal suo codice), il 2026-10-06. **Non** è
ancora stato eseguito sul telefono di prova né contro il `brain-assist` vero:
serve un token `sbmcp_*` di prova.

### Cosa ha trovato l'esecuzione, che la compilazione non vedeva

1. **Lint**: `queryIntentActivities(…, ResolveInfoFlags)` esiste solo da API 33,
   minSdk è 31 → crash su Android 12. Ora lint gira in CI e blocca.
2. **http in chiaro bloccato**: con targetSdk ≥ 28 Android rifiuta `http://`;
   il server di sviluppo in LAN (`http://192.0.2.10:8790`) non avrebbe mai
   risposto. Permesso **solo nella build di debug** (`src/debug/AndroidManifest.xml`).
3. **Firma di debug diversa a ogni build**: ogni container/runner generava la
   sua chiave → `INSTALL_FAILED_UPDATE_INCOMPATIBLE` all'aggiornamento (Obtainium
   non avrebbe potuto aggiornare). Ora la chiave è fissa: sta nel segreto della CI `BRAIN_DEBUG_KEYSTORE_B64` (vedi «Firma»), non più nel repo.
4. Invio da tastiera fisica che andava a capo invece di inviare; conteggio
   "eventi oggi" che includeva il giorno intero di domani; icone della barra di
   stato invisibili su telefono in tema chiaro; pannello Assist raddoppiato
   dalla tastiera (`imePadding` contato due volte).

## Architettura

Grafo delle dipendenze di build (una freccia = «usa»; nessun ciclo; le app
non dipendono l'una dall'altra, a runtime si parlano solo via intent):

```
androidApp (ERI Brain)    ──► core:assist, core:onboarding, core:designsystem, core:push
app-chat   (ERI Chat)     ──► core:assist, core:onboarding, core:designsystem, core:network, core:push
app-notes  (ERI Note)     ──► core:assist, core:onboarding, core:designsystem, core:network, core:push, core:sync
app-tasks  (ERI Task)     ──► core:onboarding, core:designsystem, core:network, core:push, core:sync
app-phone  (ERI Telefono) ──► core:onboarding, core:designsystem, core:network, core:phone
app-messaggi (ERI Messaggi) ──► core:messaggi, core:onboarding, core:designsystem, core:network, core:store, core:push

app-ios-brain  (iOS)     ──► core:brainshell (ERI Brain on iOS, SPEC §230; nothing of it is built on Linux)
core:brainshell   (KMP)     ──► core:today, core:onboarding, core:chatui, core:designsystem, core:network
core:today        (KMP)     ──► core:network, core:designsystem
core:phone        (KMP)     ──► core:model, core:designsystem   (+ kotlinx-datetime)
core:onboarding   (Android) ──► core:network, core:designsystem
core:push         (Android) ──► core:network          (+ connector UnifiedPush)
core:sync         (Android) ──► core:network          (+ WorkManager)
core:designsystem (Android) ──► core:model            (parser Markdown)
core:assist       (KMP)     ──► core:network, core:model
core:network      (KMP)     ──► core:model
core:model        (KMP)     ──► solo kotlinx.serialization
```

| Modulo | Tipo | Contenuto |
|---|---|---|
| `core:model` | KMP | modelli REST/WS (SPEC §1.2/§1.3), `BrainJson`, parser puri (Oggi, Markdown, condivisione), interfacce `KeyValueStorage`/`SecretStorage` |
| `core:network` | KMP | `BrainApi`, `SectionsApi`, `AssistSocket` (Ktor/OkHttp), `ProfileStore` + su Android `KeystoreSecretStorage`/`PrefsKeyValueStorage`, link `brain://`, `BrainRepository` |
| `core:assist` | KMP | logica dell'Assist: turno testuale + device_action, voce (P1, P4b), Occhi (P3), routing locale (P4), auto (ERI Chat, §170/§172), chiamate (P7), scaricamenti |
| `core:designsystem` | Android | `BrainTheme`, colori/spazi/forme, componenti (orb, card, grafici), `MarkdownText` |
| `core:onboarding` | Android | `OnboardingScreen` + `OnboardingViewModel`, scansione QR, `humanMessage()`, **condivisione del profilo** (`profileshare/`), «Chiedi a ERI» verso ERI Chat da Note e Task (`family/ChatHandoff`) |
| `core:today` | KMP + Compose | «Oggi» for ERI Brain on iOS (SPEC §230): the day from `GET /v1/agenda/widget`, `TodayController` (load, five-minute staleness, optimistic task tick), the screen, pure rules (`TodayRules`) tested on the JVM. Android's own Today does not use it |
| `core:phone` | KMP + Compose | the platform-free part of ERI Telefono (SPEC §540): the strings (Compose Resources, en + it) and the domain of the dialer (SPEC §541): call model and states, dial plan, T9 search, recents grouping, contact draft/view/diff, in-call motion rules, VoIP rules, brief texts; tested in `commonTest`. No iOS app uses it (iOS has no dialer role / InCallService / call log); the telephony stays in `:app-phone` |
| `core:brainshell` | KMP + Compose | the frame of ERI Brain on iOS: pairing gate (`core:onboarding`), tabs Oggi / ERI (`core:chatui`) / Impostazioni, `ShellRouter` for `brain://` links (pure, tested) |
| `core:messaggi` | KMP + Compose | what ERI Messaggi shares across platforms (SPEC 530+): the 318 strings of its screens in `composeResources` (en, it) (SPEC 530) and the pure part (SPEC 531): chat models, `RoomAccumulator`, the SMS rules, the Matrix DTOs and session; the Matrix client `MatrixApi` / `MatrixSyncEngine` and the cache store (SPEC 532), with a few `expect`s (lock, log, IO dispatcher, Unicode normalisation). All tested in `commonTest`. The view models and the screens move in step by step. No iOS app uses it, and none is planned |
| `core:push` | Android | notifiche di tutte le app: registrazione UnifiedPush per profilo (`PushRegistrar`, provata in JVM con finti store/distributore/server; `PushController` = `object …PushManager` di ogni app), base del servizio (`AppPushService`), canali/permesso/`post` (`AppNotifications`), base del «Nega» (`BaseApprovalDenyReceiver`). Le app tengono le loro sottoclassi (i manifest le nominano), i canali e il contenuto delle notifiche; file di preferenze e chiavi restano quelli di prima |
| `core:sync` | Android | il contorno comune dei motori di sync offline-first (ERI Note, ERI Task): `SyncLoop` (un sync alla volta, debounce che non interrompe un sync in corso, raggiungibilità condivisa, `SyncStatus`), base del worker WorkManager e i due job unici (`SyncSchedule`, nomi dei job invariati). I motori (cosa si spinge/tira, i merge) restano nelle app |
| `androidApp` | app | ERI Brain: UI, Assist (`VoiceInteractionService`), Device Agent, notifiche, chiamate |
| `app-chat` | app | ERI Chat: onboarding (anche «Usa il profilo di ERI Brain») + cronologia (`history/`), conversazione (`conversation/`), dati e cache offline (`data/`), UI (`ui/`) |
| `app-tasks` | app | ERI Task: SQLite locale (`data/`), sync + merge (`sync/`), parser e viste (`domain/`), promemoria (`reminders/`), widget Glance (`widget/`), UI (`ui/`) |
| `app-phone` | app | ERI Telefono: T9, piano di chiamata, onde, registrazione (`domain/`, puro e testato), rubrica/registro/Telecom (`data/`), registratore Shizuku (`recording/`, `src/main/aidl`), UI (`ui/`) |
| `app-notes` | app | ERI Note: SQLite locale + FTS (`data/`), motore di sync + WorkManager (`sync/`), lista/editor/impostazioni (`ui/`), «Chiedi a ERI» (`eri/`) |

Regole:

- **commonMain senza piattaforma**: niente `android.*`/`java.*` nei moduli KMP
  (`PureCommonMainTest` in ogni modulo). iOS: target in
  `build-logic/…/KmpLibraryConventionPlugin.kt`, poi le `actual` del motore
  HTTP e del Keychain.
- **I package sono `io.github.enricof64.eri.shared.*`** (nome nato prima della
  divisione in moduli): lo spostamento fra moduli non ha cambiato codice. Dal
  #384 applicationId e package sono `io.github.enricof64.eri[.chat|.notes|.tasks]`: da qui in poi non vanno più cambiati.
- **Nessun valore personale nel codice delle app nuove**: server predefinito,
  nome dell'app e dell'assistente arrivano da proprietà Gradle / variabili
  d'ambiente (`brain.defaultServerUrl`, `brain.chat.appName`,
  `brain.assistantName`, `brain.chat.applicationId`) e, per il nome
  dell'assistente, dal server (`/v1/me` → `assistant_name`).
- **build-logic/**: plugin di convenzione `brain.android.application`,
  `brain.android.library`, `brain.kmp.library` — compileSdk 36, minSdk 31,
  targetSdk 36, Java 17, versione dalla CI, firma comune, R8 per la release.
  Un modulo nuovo applica uno dei tre e dichiara solo namespace e dipendenze.

### Condivisione del profilo fra le app

ERI Chat, ERI Note ed ERI Task possono usare il profilo attivo di ERI Brain senza
reincollare il token: tocco su «Usa il profilo di ERI Brain» → intent
esplicito al pacchetto di ERI Brain → `ShareProfileActivity`, esportata
**solo** dietro un permesso `signature` (lo hanno solo le app firmate con la
nostra chiave) → ricontrolla la firma del chiamante → **chiede all'utente**
(il dialogo nomina l'app che chiede; tocchi filtrati se c'è una finestra
sopra) → restituisce server + token come *risultato dell'activity* (lo riceve
solo il chiamante). ERI Chat verifica il token con `/v1/me` e ne salva una
copia cifrata con la **sua** chiave del Keystore. Il consenso esplicito resta
necessario finché la chiave di firma è una chiave di debug il cui file è stato
pubblico: chiunque potrebbe firmarci un APK, nessuno può toccare «Consenti» al
posto dell'utente.

### Firma

Tutte le app sono firmate con **la stessa chiave** (aggiornamenti sul posto +
condivisione del profilo). Ordine di ricerca (build-logic):
`BRAIN_KEYSTORE_PATH` (+ `BRAIN_KEYSTORE_PASSWORD`, `BRAIN_KEY_ALIAS`,
`BRAIN_KEY_PASSWORD`; in CI dal segreto `BRAIN_DEBUG_KEYSTORE_B64`) →
`keystore/debug.keystore` locale, se presente (NON versionato: è stato tolto dal repo) →
chiave di debug locale di AGP (fork, contributori: quegli APK non aggiornano
quelli pubblicati). **Non ruotare mai la chiave**: Android rifiuterebbe gli
aggiornamenti delle app installate.

La **release** (R8, senza `.debug`) ha una chiave **sua**, separata da quella
di debug e mai nel repo: `BRAIN_RELEASE_KEYSTORE_PATH` +
`BRAIN_RELEASE_KEYSTORE_PASSWORD` + `BRAIN_RELEASE_KEY_ALIAS`
(+ `BRAIN_RELEASE_KEY_PASSWORD`). Senza, l'APK di release esce non firmato.
Con `-Pbrain.release.signWithDebugKey=true` esce firmato con la chiave di
debug: solo per provarlo su un telefono, mai da pubblicare. Comandi e verifica
della firma: `docs/dev/android.md`, «Release build (signed)».

## ERI Chat

Contratto: SPEC §16 (cronologia) + §13.1 (file nel turno). Logica pura e
provata senza Android: `ConversationReducer` / `ConversationViewModel`
(turni WS sempre con `hello.client = "chat"` e `conversation_id`; la chat
nuova si crea al primo messaggio, anche dentro un progetto; modifica =
`parent_id` del messaggio, `root` per il primo), `HistoryViewModel` /
`HistoryPaging` (paginazione `next_before`, filtro per categoria anche sui
server che ignorano `category=`). Modelli e API in `core:model/history` e
`core:network/HistoryApi`; Markdown della chat in `core:designsystem/ChatMarkdown`.
Nome dell'assistente da `/v1/me` (`assistant_name`) o `brain.assistantName`;
modello di «Ragiona» da `brain.chat.reasoningModel` (default `eri-high`,
deve stare in `models_allowed` del server). Sotto 600 dp il pannello è un
drawer, da 600 dp due riquadri affiancati. Senza rete: ultime liste e
conversazioni aperte da una copia locale, in sola lettura.

### Condividi con ERI e widget (ERI Chat)

- **Foglio di condivisione** (`share/ShareActivity`): bersaglio di
  `ACTION_SEND` / `SEND_MULTIPLE` (testo, link, immagini, PDF, audio, file).
  Lettura dell'Intent con `ShareParser` di `core:model` (lo stesso di Second
  Brain), scelte pure in `share/ShareRouting.kt` (provate in
  `ShareRoutingTest`): «Chiedi a ERI» o un agente (prima quelli che il
  contenuto suggerisce — ricetta/reel → chef, scontrino → finanza, referto →
  salute — poi i recenti) aprono una chat nuova con i file allegati (copiati in
  `cache/shared/`, il permesso dell'URI finisce col foglio) e la frase: con una
  frase parte subito, senza resta nel compositore. «Salva in ERI Brain» /
  «Aggiungi come attività»: testo e link vanno a `/v1/app/memories` e
  `/v1/app/tasks`; con file diventano un turno Assist multipart. Più profili:
  si sceglie nel foglio.
- **Direct Share e scorciatoie**: gli agenti recenti del profilo attivo
  (`share/AgentShortcuts`, al massimo 4) sono scorciatoie dinamiche
  (pressione lunga sull'icona) e bersagli nel foglio di sistema
  (`res/xml/shortcuts.xml`); l'id porta profilo e agente.
- **Widget** (Jetpack Glance, colori Material You, 2x1 → 4x2):
  «ERI rapido» — microfono (la pillola dell'Assist di ERI Brain via
  `assist.AssistLaunchActivity`, permesso di firma; senza ERI Brain la voce
  di ERI Chat), «Chiedi a ERI…» (chat nuova con la tastiera aperta: un widget
  non ospita campi di testo) e tre agenti recenti. «Oggi» — prossimi impegni,
  attività scadute o di oggi (`/v1/app/today`) e la cena di stasera
  (`/v1/agenda/tonight`), dalla cache subito e aggiornati ogni 30 minuti o col
  tasto; dati in `widget/WidgetData.kt` (provati in `WidgetDataTest`).

## ERI Note

Offline-first notes (SPEC §24). The notes live in the user's **Nextcloud Notes**
(the `Notes/` folder, already in the ERI RAG via mem0-ingest); the app
talks only to `brain-assist` (`/v1/notes`), never to Nextcloud.

- **Local database = source of truth for the UI**: framework SQLite + FTS4
  (`data/SqliteNoteStore.kt`). No Room/SQLDelight: the repo had no persistence
  library, this is one table + an FTS index, and the sync logic only sees the
  `NoteStore` interface (JVM-tested with `InMemoryNoteStore`).
- **Autosave**: every keystroke is on screen at once and on disk 600 ms later
  (`dirty`, `rev`+1). Indicator: «Salvataggio…» → «Salvata · in attesa di sync»
  → «Sincronizzata».
- **Sync** (`sync/SyncEngine.kt`): push dirty notes (`POST`; `PUT` with
  `If-Match`), then pull incrementally (`prune_before` + `If-None-Match`, 304 =
  nothing). Triggers: an edit (2 s debounce), app foreground, network back (the
  shared `ServerReachability` rule of `core:network`), WorkManager (one-shot
  with a network constraint after an edit, plus hourly).
- **Never lose text**: 412 → the server version wins in place, the phone's text
  becomes «<title> (conflitto <date>)» with a badge, pushed too. Deleted offline
  = tombstone sent later, unless the note changed elsewhere (then it comes back).
  Edited here but deleted there = created again.
- UI (redesign v1, `core/designsystem`): list grouped by period with local
  search, folders (categories, «Nuova cartella») and favorites in the drawer;
  editor with a title field and a block body (paragraphs with light Markdown
  styling, real checklist rows, inline images — `ui/NoteDoc.kt`, pure and
  JVM-tested), a format pill (bold, bullet list, checkbox, image, dictation with
  the server's STT, online only) and the 44 dp orb: «Chiedi a ERI» reads the
  note and offers Riassumi / Crea task / Salva in memoria (`eri/NoteEri.kt`,
  SPEC §24.5); images stored next to the note on Nextcloud (SPEC §24.6);
  Markdown preview in the menu; share and share-in (`text/plain` → new note);
  two panes from 600 dp (unfolded foldable); Settings: Sincronizzazione, Tema,
  Dimensione testo, ERI (may it read notes). «Chiedi in ERI Chat» (menu) →
  `brain://chat` + `EXTRA_TEXT`: a new chat with the note in the composer,
  nothing sent for the user; ERI Chat missing → `<server>/app/eri-chat/`.
- Debug build: `NotesGalleryActivity` draws every screen with mock data for
  emulator screenshots (`--es theme dark|light --es screen list|drawer|note|eri|eri-tasks|settings`).
- Settings via Gradle properties: `brain.notes.applicationId`
  (`io.github.enricof64.eri.notes`), `brain.notes.appName` (`ERI Note`),
  `brain.chat.applicationId` / `brain.chat.appName`, `brain.defaultServerUrl`,
  `brain.assistantName`.

## ERI Task

Offline-first tasks (SPEC §36, ADR `docs/adr/0001-eri-task-backbone.md`). The tasks live
in the person's own task store behind brain-assist's `TaskBackend` — **CalDAV VTODO on
their Nextcloud** (the same lists work in Tasks.org/DAVx5 and Apple Reminders) or, as an
optional integration, the person's own Vikunja; the app talks only to `/v1/tasks`.

- **Local database = source of truth for the UI** (`data/SqliteTaskStore.kt`, framework
  SQLite, one JSON row per task, in `no_backup/`); the logic sees `TaskStore`
  (JVM-tested with `InMemoryTaskStore`).
- **Sync** (`sync/SyncEngine.kt`): push (new → POST with the phone's UID, so a retried
  create is the same task and offline subtasks can point at it; moved → `move`; edited →
  PATCH of the changed fields with `If-Match`; deleted → DELETE with `If-Match`), then pull
  `/v1/tasks/sync?known=<list>:<ctag>` (only lists whose ctag moved come back). Triggers:
  an edit (1.5 s), app foreground and every 30 s while visible (tasks made by ERI's agents
  appear), network back, WorkManager (after an edit, and every 30 min).
- **Conflict rules** (`sync/TaskMerge.kt`): three-way merge per field against the last
  server version; completed wins; labels merge as sets; notes never lose text; otherwise
  the phone wins. A delete meeting a change elsewhere gives way; edited here but deleted
  there → created again.
- **Quick add in natural language** (`domain/QuickAddParser.kt`, Italian/English, offline):
  «pagare bolletta venerdì alle 18 #casa !alta ogni mese» → title, due, list, labels,
  priority, repeat, reminder; leftovers that look like a date go to `/v1/tasks/parse`
  (the server's model) when online.
- **Redesign v1** (handoff «ERI Task», `core/designsystem`: monochrome, Geist, EriOrb v2;
  `ui/TaskScreens.kt`, `TaskRows.kt`, `QuickAdd.kt`, `TaskSheet.kt`, `TaskKit.kt`): title +
  subtitle («Martedì 14 ottobre · 2 di 6 fatti» and the amber→lilac→aqua progress bar on
  Oggi), groups as cards with Mono overlines (IN RITARDO, OGGI, DOMANI…), rows with a round
  checkbox (rose border = high priority) and a Mono meta line (list dot, time, «ieri» / «N gg
  fa», sub-steps «1/3», «nuova»). List dots are data colours: a known name (Famiglia aqua,
  Lavoro/Task lilac, Personali amber, Promemoria neutral), else the list's own calendar
  colour folded onto the accents (`domain/ListAccent.kt`).
- Views: Inbox, Today (with overdue, and what was ticked off today struck through), Upcoming
  (by day + later), Overdue, Completed, each list (subtasks indented), labels, search. Swipe
  right = done, left = tomorrow; long-press a row and drag to reorder (X-APPLE-SORT-ORDER)
  or, in Upcoming, drop on another day (empty days appear while dragging). Recurring tasks
  move to their next date when completed (`domain/Recurrence.kt`, twin of the server's
  `recur.py`).
- **Detail sheet** (tap a task): checkbox + title, chips (date — rose when late —, time,
  list, priority, repeat, assignee), sub-steps (tick, add one), «Domani» (snooze, same
  time) and the full editor (pencil / «Modifica»: notes, reminders, labels, repeat, delete,
  «Chiedi a ERI»). On a wide screen the editor stays side by side.
- **Reminders** (`reminders/`): local alarms (exact when «Alarms & reminders» is allowed,
  else inexact), notification with «Fatto» / «Rimanda 1 h», rescheduled on boot and time
  changes; the notification permission is asked when the first reminder is set.
- Lists: show/hide (calendars that also hold events), new, rename, **share with another
  person of the install** (Nextcloud calendar sharing, read-only or editing).
- **«Chiedi a ERI»** on a task: plan it / break it into subtasks / schedule it → ERI Chat with
  a draft naming the task's ref («[a1b2c3]»), which ERI's `task_*` tools understand.
  **Voice**: the 44 dp orb of the quick-add bar is dictation — the phone's speech recogniser
  fills the line (the orb listens; the parse chips show what was understood); without a
  recogniser it opens ERI Brain's Assist pill (ERI's `task_add`), which a long press on
  the orb always does.
- **Quick-add bar** (sticky): live chips above the field (date, time, the target list with
  its dot, priority — `!` or «urgente» = high —, labels, repeat, reminder); the recognised
  words are already out of the title. In Spesa the same bar adds a product.
- **Spesa**: products by aisle (Mealie labels, list order; unlabelled under «Altro»),
  two-column tiles with a square checkbox — picked ones fade and are struck through in
  place —, «Svuota presi» (with confirmation), long press = delete / open the recipe.
- Screenshots: the debug build has `debug/TasksGalleryActivity` (fictional data, Italian,
  light/dark: `am start -n io.github.enricof64.eri.tasks.debug/io.github.enricof64.eri.tasks.debug.TasksGalleryActivity
  --es theme dark --es screen today|upcoming|inbox|list|spesa|sheet|drawer|quick|empty`).
- **Widget** «Oggi» (Glance): overdue + today, tick to complete, «+» for quick add.
- Icon: the family launcher icon (ERI orb + check), generated from `design/icons/`
- Settings via Gradle properties: `brain.tasks.applicationId` (`io.github.enricof64.eri.tasks`),
  `brain.tasks.appName` (`ERI Task`), `brain.chat.applicationId` / `brain.chat.appName`,
  `brain.defaultServerUrl`, `brain.assistantName`. CI: `android-apk.yml` (manuale: `android-tasks-apk.yml`), artifact
  `eri-task-debug`, file `eri-task-<ver>-debug.apk`, published under `<server>/app/eri-task/`
  (Obtainium regex `eri-task-([0-9.]+)`).
- **Run** (2026-10-13): emulator Android 35 against a fake `/v1/tasks`: onboarding, Today
  with overdue, quick add «chiamare Anna domani alle 18 #casa !alta» (chips, POST to the
  right list), editor, completing a monthly task moved its due date on the server. Not yet
  run on the test phone nor against the real brain-assist.

## Layout

Tre forme (vedi `ui/HomeScreen.kt`): **< 600 dp** (schermo esterno, telefono) barra
in basso; **600–900 dp** (interno in verticale) rail laterale; **≥ 900 dp** (interno
in orizzontale, 2448×1848) Oggi ed ERI **affiancati**. "Oggi" è una griglia a
colonne adattive (340 dp).

## Come si costruisce

Solo iOS, su Linux e opzionale: `.github/workflows/ios-compile-linux.yml` compila a klib tutti i moduli e le app-ios-* a ogni PR che li tocca (non verifica link né test iOS; vedi `docs/dev/ios-build-ci.md`).

In CI: `.github/workflows/_android-app.yml` (app e task in
`.github/android-apps.json`; sulle PR tutte le app toccate in un solo job, da
`pr.yml`), chiamato su main da `android-apk.yml` (tutte le app toccate dal merge in un
solo job; ERI Brain → artifact `brain-android-debug`, file
`second-brain-<ver>-debug.apk`; ERI Chat → `eri-chat-debug`, `eri-chat-<ver>-debug.apk`;
ERI Note → `eri-note-debug`, `eri-note-<ver>-debug.apk`). I workflow per-app
`android-{chat,notes,tasks,phone}-apk.yml` sono solo manuali. Test → lint → `assembleDebug`
(ERI Chat ed ERI Note anche la release R8). Un cambio in `core/`, `build-logic/` o
`gradle/` ricostruisce entrambe; un cambio in una app solo quella; i `.md`
nessuna. Sul server, senza toccare `docker.img` (serializzato col lock):

```bash
# SDK persistente (senza emulatore) in /srv/appdata/android-dev/sdk-brain
flock /srv/appdata/brain-assist/gradle.lock \
docker run --rm -e ANDROID_HOME=/sdk -e ANDROID_SDK_ROOT=/sdk -e LANG=C.UTF-8 \
  -v /srv/appdata/android-dev/sdk-brain:/sdk \
  -v /srv/projects/<worktree>/apps/brain-android:/src \
  -v /srv/appdata/android-dev/gradle-cache:/root/.gradle \
  -w /src android-dev:local ./gradlew --no-daemon \
  :core:model:testDebugUnitTest :core:network:testDebugUnitTest \
  :core:assist:testDebugUnitTest :core:onboarding:testDebugUnitTest \
  :core:push:testDebugUnitTest :core:sync:testDebugUnitTest :app-chat:testDebugUnitTest :app-notes:testDebugUnitTest :androidApp:lintDebug \
  :app-chat:lintDebug :app-notes:lintDebug \
  :androidApp:assembleDebug :app-chat:assembleDebug :app-notes:assembleDebug
```

Emulatore: vedi `apps/care-android/README.md` di acme-care (stessa immagine).
Per l'Assist sull'emulatore: `adb shell cmd role add-role-holder
android.app.role.ASSISTANT io.github.enricof64.eri.debug 0` e poi
`adb shell input keyevent KEYCODE_ASSIST`.

Sul telefono: Impostazioni → App → App predefinite → **Assistente digitale** →
ERI Brain; su One UI poi Funzioni avanzate → Tasto laterale → Tieni premuto →
Assistente digitale.

## Scelte

- **Niente EncryptedSharedPreferences**: deprecata; AES-GCM con chiave nel
  Keystore sono quaranta righe senza dipendenze. Backup disattivato (la chiave
  non migra).
- **Niente Firebase/GMS**, niente font scaricabili (richiedono GMS).
- Risposte del server lette in modo tollerante (`ignoreUnknownKeys`, id numero
  o stringa, liste nude o `{results: […]}`, sezioni di Oggi che falliscono da
  sole): l'app installata non deve rompersi se il server aggiunge un campo.
- Il rischio di uno strumento dichiarato dall'app **vince** se è più alto di
  quello che manda il server.

## Occhi (P3)

Logica in `core/assist/…/assist/vision/` (allegati in `core/model/…/assist/vision/Images.kt`) (frasi «guarda», app escluse, filtro del
testo, dimensioni, regola unica `VisionPolicy`); Android in
`androidApp/…/assist/vision/` (AssistStructure, JPEG, CameraX) e
`AssistMediaActivity` (galleria/scatto/permesso per conto della pillola).
Perché lo schermo arrivi, sul telefono: Impostazioni → App predefinite →
Assistente digitale → **Usa testo dello schermo** e **Usa screenshot**.
Contratto: SPEC §5.

## Voce (P1)

Logica in `core/assist/…/assist/voice/` (comune, provata con microfono e server
finti); Android in `androidApp/…/assist/voice/`. **Prova sull'emulatore senza
microfono** (solo build di debug): `adb push domanda.wav
/sdcard/Android/data/io.github.enricof64.eri.debug/files/voice-test.wav` → l'Assist usa
il WAV al posto del microfono, a velocità reale; `adb logcat -s BrainVoice`
mostra le righe `MISURA` con i tempi. Togliere il file per tornare al microfono.

## Locale (P4)

Routing a 4 livelli (SPEC §4.B): logica comune in `core/assist/…/assist/local/`
(`LocalRules`, `TierRouter`, `LocalAssistant`, `LocalFirst`, coda offline) e
`core/assist/…/assist/offline/ModelFiles.kt` (download generico con ripresa e
SHA-256); Android in `androidApp/…/assist/local/` (LiteRT-LM, file, rete, TTS
di sistema, coda) e la scheda **Profili → Modello sul telefono**.
**Prova da adb senza UI né server** (solo debug):
`adb shell am broadcast -n io.github.enricof64.eri.debug/io.github.enricof64.eri.debug.LocalTestReceiver --es text "'timer di 3 minuti'" [--ez offline true] [--ez raw true]`
e `adb logcat -s BrainLocalTest BrainLocal` (righe `MISURA_P4`). Un `.litertlm`
qualsiasi in `/sdcard/Android/data/io.github.enricof64.eri.debug/files/local-model-test.litertlm`
sostituisce il modello scaricato.

## ERI Chat offline (SPEC §16.9)

Senza server ERI Chat **prende in prestito** da ERI Brain il modello sul
telefono e la **cache del brain** — niente copia del modello nell'altra app:

- **ERI Brain** espone `localbrain/LocalBrainService` (Messenger, protocollo in
  `core:model/…/localbrain/LocalBrainProtocol.kt`): `status`, `search` sulla cache,
  `generate` in streaming e annullabile. Esportato solo dietro il permesso
  `signature` `…permission.LOCAL_BRAIN` (definito in `core:onboarding`, nome da
  `BrainBuild.localBrainPermission`), e ogni messaggio ricontrolla la firma del
  mittente. La generazione usa **lo stesso** `LiteRtLocalModel` dell'Assist: un
  solo motore in memoria, un turno alla volta (stesso mutex), stessa politica di
  scaricamento (inattività, `onTrimMemory`).
- **Cache del brain** (`localbrain/BrainCacheStore`): un JSON per profilo in
  `noBackupFilesDir/brain-cache/` con Oggi (eventi, attività in scadenza,
  compleanni, promemoria), 150 memorie recenti, attività aperte, 300 contatti,
  30 notifiche. Si aggiorna in sottofondo quando il server risponde e la copia
  ha più di 6 ore (al massimo ogni 10 minuti); ogni tipo fallisce da solo.
  Ricerca per parole (senza accenti, prefissi, spinta a «oggi/domani»).
- **ERI Chat**: «server raggiungibile?» è la regola comune
  `core:network/ServerReachability` (rete validata + server fallito da meno di
  60 s), la stessa del router dell'Assist. Offline il compositore dice
  «Offline · modello locale»; il turno prende fino a ~1.500 token di frammenti
  della cache, li mette nel prompt (corto, senza strumenti) e cita «Dalla cache
  del …». Se il server cade a metà invio, lo stesso turno passa al telefono (mai
  su entrambi). I turni offline vanno in una coda per profilo e, al ritorno
  online, sul server così come sono (`offline: true`), mai rieseguiti.
- **Prova sull'emulatore** (solo debug): un `.litertlm` in
  `/sdcard/Android/data/io.github.enricof64.eri.debug/files/local-model-test.litertlm` e
  una cache finta in `…/files/brain-cache-test.json` (stesso formato di
  `BrainCacheSnapshot`) sostituiscono quelli veri.

## ERI Agenda (SPEC brain-assist §35)

Profili → «ERI Agenda» (`agenda/AgendaSettingsCard.kt`): briefing del mattino
acceso/spento, ora (fascia 06:00–11:00 del job), giorni, sezioni, e il
**calendario di lavoro del telefono**. READ_CALENDAR si chiede solo quando lo si
accende, dopo una riga di spiegazione; si spuntano i calendari da leggere (es.
solo «Lavoro», Exchange/Outlook/Google di lavoro sincronizzati da Android) e la
scelta resta sul telefono (`AgendaSettings`). Quei calendari sono anche gli
unici che legge lo strumento `calendar_events`.

`AgendaWork` (WorkManager, giornaliero, 30 min prima del briefing nei giorni
scelti) legge oggi e domani dei calendari spuntati e manda a
`POST /v1/agenda/phone-events` solo titolo, inizio, fine, tutto-il-giorno,
luogo e nome del calendario, con un TTL che scade un'ora dopo il briefing. Il
server li tiene in memoria e li cancella appena il briefing è composto. Una
corsa in ritardo (Doze) oltre il briefing + 1 h non manda nulla. Logica pura
in `core:model` (`AgendaPlan`, test JVM), client in `core:network` (`AgendaApi`).

## Terze parti

- [`gkonovalov/android-vad`](https://github.com/gkonovalov/android-vad) (MIT),
  modulo `silero`: contiene il modello Silero VAD (MIT) e porta
  `onnxruntime-android` (MIT). Da JitPack, limitato al suo gruppo in
  `settings.gradle.kts`. APK debug: +~17 MB (librerie native compresse, solo
  arm64-v8a e x86_64).
- [LiteRT-LM](https://github.com/google-ai-edge/LiteRT-LM) 0.18.0
  (`com.google.ai.edge.litertlm:litertlm-android`, Apache-2.0, Google Maven):
  il modello sul telefono (P4). Porta `liblitertlm_jni.so` (+~22 MB compressi
  nell'APK per arm64-v8a + x86_64), Gson e kotlin-reflect. Il **modello non è
  nell'APK**: Gemma 4 E2B (2,59 GB) / E4B (3,66 GB) da
  `huggingface.co/litert-community`, licenza Apache-2.0, scaricati a richiesta.
- [CameraX](https://developer.android.com/jetpack/androidx/releases/camera)
  1.4.2 (`camera-camera2`, `camera-lifecycle`, `camera-view`, Apache-2.0):
  anteprima e ultimo fotogramma della videochiamata a turni (P3). Niente ML Kit.
- [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) 1.13.8 (Apache-2.0),
  AAR `static-link-onnxruntime` scaricato e verificato dalla build
  (`androidApp/build.gradle.kts`, cartella `third_party/` ignorata da git):
  STT/TTS/KWS della voce offline (P4b). APK: +~21 MB (due ABI).
- [Apache Commons Compress](https://commons.apache.org/proper/commons-compress/)
  1.28.0 (Apache-2.0): estrazione dei pacchetti `.tar.bz2` dei modelli.
- Modelli (scaricati dall'utente, mai nell'APK): Parakeet TDT 0.6B v3 (CC-BY-4.0),
  voci Piper paola (dati CC0), siwis (CC-BY-4.0), cori (pubblico dominio), KWS
  zipformer gigaspeech (Apache-2.0).
- L'app Android di Home Assistant (Apache-2.0) è stata solo **riferimento** per
  lo schema assistente/streaming audio: nessun codice copiato.

## Auto: solo ERI Chat (SPEC §170, §172, §179)

Dal 2026-11-08 (SPEC §179) in Android Auto c'è **una sola ERI: ERI Chat**.
ERI Brain non ha più la sua app per l'auto (`EriCarAppService`, P6) né la chat
nelle notifiche dell'auto (`CarChat`): due ERI nel launcher dell'auto
confondevano. Nel foglio Profili di ERI Brain resta una riga: «Android Auto:
usa ERI Chat». Scorciatoie e controllo dell'installazione sono stati portati
in ERI Chat (SPEC §183, sotto); la chat nelle notifiche dell'auto no (scelta:
in auto si tocca l'orb e si parla).

Logica comune in `core/assist/…/assist/car/` (sì/no a voce, intent di
navigazione, frame del microfono, chiamata di ERI Chat); Android comune in
`core/assist/src/androidMain/…/assist/car/` (`CarMicCapture`, focus audio,
conferma a voce), usato da ERI Chat (`app-chat/…/chat/car/`, `ChatCarAppService`).
Log: `adb logcat -s BrainCar`.

**Perché ERI Chat può non comparire in Android Auto.** Android Auto mostra le app
della Car App Library solo se installate da una fonte fidata (Google Play,
anche Internal App Sharing / Internal test track). L'opzione sviluppatore
**Origini sconosciute** di Android Auto vale solo per app media, notifiche di
messaggistica e app da fermo, **non** per le app a template come ERI Chat
([documentazione](https://developer.android.com/training/cars/testing#unknown-sources)).
Android Auto guarda chi ha *avviato* l'installazione: `pm install -i
com.android.vending` non basta. Funziona un'installazione via Shizuku che apre
la sessione a nome di Play:

1. Shizuku attivo; in Obtainium → Impostazioni attiva **«Utilizzare Shizuku o
   Sui per installare»** e, nelle opzioni dell'app ERI Chat, **«Impostare Google
   Play come fonte di installazione (se si usa Shizuku o Root)»**
   (`shizukuPretendToBeGooglePlay`). Va usato Shizuku, non Root: l'installer
   Root usa `pm install -i`, che non basta.
2. Reinstalla/aggiorna ERI Chat da Obtainium (stessa firma: niente disinstallazione).
3. In Android Auto: opzioni sviluppatore → *Origini sconosciute* attivo,
   poi scollega/ricollega l'auto (o arresta Android Auto) e controlla
   *Personalizza launcher*.

Ogni aggiornamento deve passare dallo stesso installer, altrimenti l'origine
torna «non Play».

**Tasto voce del volante / «Hey Google».** Restano a Gemini (ex Assistente
Google): Android Auto non permette di sostituirli con un VoiceInteractionService
di terze parti. ERI Chat si apre dal launcher dell'auto e si parla toccando
«Parla con ERI».

### ERI Chat in auto: la chiamata con l'orb (SPEC §170)

In Android Auto apri **ERI Chat** e tocca **«Parla con ERI»**: parte una
conversazione a voce continua, la stessa della modalità voce del telefono
(WebSocket dell'Assist, `client: chat`, `mode: car`), con il microfono
dell'auto (CarAudioRecord) e la voce di ERI dalle casse sul canale «guida
vocale» (la musica si ferma mentre ascolta, si abbassa mentre ERI parla). A
turni: ERI parla, poi riascolta da sola; niente barge-in (l'eco della voce di
ERI non è garantito che l'auto la tolga), si interrompe toccando di nuovo
«Parla con ERI». Si chiude con **«Fine»** o dicendo «basta» / «ciao ERI». La
conversazione resta nella cronologia di ERI Chat.

Schermata: un `PaneTemplate` con l'orb v2 grande (un'immagine per stato:
`res/drawable-nodpi/car_orb_*.png`, disegnate da `app-chat/tools/render_car_orbs.py`
con la stessa ricetta di `EriOrb`), due righe a titolo fisso («ERI» con lo stato,
«Ultimo scambio») e i pulsanti «Parla con ERI» / «Fine». Gli aggiornamenti non
consumano i cinque passi dell'host (stesso titolo, stesse righe). Le
approvazioni chieste da ERI si leggono ad alta voce e si risponde «sì»/«no»
(o «Approva»/«Nega» sullo schermo). Serve un host con API dell'auto ≥ 5
(qualsiasi Android Auto recente). Per vederla nel launcher dell'auto vale la
procedura di installazione «da Play» qui sopra.

### ERI Chat in auto fa cose sul telefono (SPEC §172)

Nella chiamata con l'orb ERI usa gli strumenti del telefono della pillola di
ERI Brain (stesso codice, in `core/assist` `assist.device`): telefonare
(sul vivavoce dell'auto, ERI resta in pausa finché telefoni e poi riascolta),
mandare SMS, leggere i messaggi (notifiche recenti: mittente e testo, solo a
voce), navigare (sullo schermo dell'auto, Waze se lo chiedi), musica
(play/pausa/avanti), volume, timer (detto in auto quando finisce), rubrica e
calendario del telefono. Chiamate, SMS ed eventi nuovi chiedono prima
«Confermi?» a voce (con «Conferma»/«Annulla» sullo schermo); il resto parte
subito. Una volta sola, sul telefono: **ERI Chat → Impostazioni → ERI in auto
→ «Abilita ERI in auto»** (microfono, telefono, SMS, contatti, calendario,
accesso alle notifiche; più gli indirizzi di casa e lavoro). Se manca qualcosa
ERI lo dice in auto e la chiamata continua.

Prova in auto (o sul Desktop Head Unit):

1. Sul telefono, Impostazioni → ERI in auto: tutto «Attivo», casa impostata.
2. In auto apri ERI Chat → «Parla con ERI».
3. «Che impegni ho oggi?» → risponde a voce, nessuna conferma.
4. «Leggimi i messaggi» → mittente e testo a voce, sullo schermo solo una riga corta.
5. «Scrivi a <contatto> che arrivo tra 10 minuti» → «Mando a …: arrivo tra 10 minuti. Confermi?» → «sì» → SMS inviato; ripeti con «no» → niente.
6. «Chiama <contatto>» → «Chiamo …. Confermi?» → «sì» → la chiamata parte sul vivavoce, lo schermo «ERI» dice «In chiamata · riprendo quando finisce»; riattacca → dopo ~2 s ERI ascolta di nuovo.
7. «Portami a casa» → si apre la navigazione sull'auto. Torna a ERI Chat dal launcher dell'auto: la chiamata con ERI deve essere ancora viva (orb, «Ultimo scambio»). Se non lo è, annotalo: è il limite da verificare (§172.5).
8. «Metti la musica» / «abbassa il volume» / «timer di 1 minuto» → parte subito; dopo un minuto ERI dice «Il timer è finito».
9. Togli un permesso (es. Contatti) e chiedi «chiama Anna» → ERI dice di abilitarlo in ERI in auto, senza chiedere conferma.

### ERI Chat in auto: scorciatoie e installazione (SPEC §183)

In auto l'azione principale resta una: **toccare l'orb / «Parla con ERI»** e
parlare (la chiamata qui sopra). La chat nelle notifiche di messaggistica di
ERI Brain **non** è stata riportata, per scelta.

**Scorciatoie, secondarie** (`app-chat/…/chat/car/CarQuickScreen.kt`). Il
`PaneTemplate` della chiamata resta identico (orb, righe, «Parla con ERI»
primario, «Fine»): le sue righe non sono toccabili e ha già i due pulsanti
ammessi. Nella barra in alto c'è solo **«Scorciatoie»**, che apre una
`ListTemplate` (API dell'auto 1) con «Portami a casa» (navigazione verso «casa»
sull'auto), «Musica» (play/pausa, eseguito sul telefono senza modello) e «Leggi
i messaggi» (chiesto a ERI nella chiamata, che si apre se serve). Un tocco esegue
e torna alla chiamata.

**Android Auto mostrerà l'app?** (`CarInstallSource.kt`). In Impostazioni → ERI in
auto la scheda «Android Auto» dice se l'installazione l'ha avviata Google Play
(allora ERI Chat è nel launcher dell'auto) o chi altro, e come rimediare:
Obtainium con Shizuku e «Imposta Google Play come fonte di installazione».

Prova in auto (o DHU): Scorciatoie → Musica → la musica va in pausa/riparte e si
torna all'orb; Scorciatoie → Leggi i messaggi → ERI li dice a voce.

## Parola di attivazione (offline)

La parola che si DICE è una di quelle che il modello keyword-spotting incluso
sa riconoscere (sherpa-onnx KWS, zipformer gigaspeech 3.3M, inglese,
vocabolario aperto). Si sceglie in **Profilo → Voce offline → Parola di
attivazione**: «Jarvis» (predefinita, consigliata) o «Ehi ERI» (in prova).
Cambiarla ricostruisce lo spotter al volo, senza riscaricare nulla. Chi aveva
già acceso la parola di attivazione prima della scelta tiene «Jarvis».
Catalogo e taratura in `VoicePacks.WAKE_WORDS` (`JARVIS`, `EHI_ERI`), scelta in
`WakeWordConfig`; misure in SPEC §178. Il pacchetto del modello tiene l'id
storico `kws-jarvis`: è la chiave del file già scaricato sui telefoni.

Misurato sul server (06/11/2026): con voci italiane sintetiche «Ehi ERI» si
riconosce molto meno spesso di «Jarvis» (un terzo contro più di nove su dieci
con la voce più naturale), a pari falsi allarmi. Per «Ehi ERI» come
predefinita servirebbe un modello addestrato apposta (o un KWS multilingue).

Una build può imporre una parola sua (e allora le impostazioni non offrono
scelta), senza riaddestrare:

1. Tokenizza la frase con il `bpe.model` del pacchetto (sentencepiece, o lo
   strumento `sherpa-onnx-cli text2token` di sherpa-onnx), es. «HEY ERI».
2. Imposta in fase di build (Gradle property o variabile d'ambiente):
   - `brain.wakeWord.keywords` / `BRAIN_WAKE_WORD_KEYWORDS`: una frase per riga,
     righe separate da `;`, nel formato di sherpa-onnx
     (`<token…> :<spinta> #<soglia> @<nome>`);
   - `brain.wakeWord.label` / `BRAIN_WAKE_WORD_LABEL`: cosa mostra la UI. Da
     solo (senza parole chiave) rinomina soltanto la parola scelta.
3. Provala e tarala: si alzano soglia (`#`) e si abbassa la spinta (`:`)
   finché i falsi allarmi spariscono senza perdere le chiamate vere.
