## 2. App Android (KMP)

> **Historical document in Italian.** This section was written in Italian before the project went public and is kept as it was; it is not translated. Newer sections are in English. Do not edit its meaning without a new section that supersedes it.

Cartella `apps/brain-android/` nel repo `eri`: **più app su un core
comune** (dal 2026-10-07, ramo `feat/multi-app-core`; grafo dei moduli nel
README della cartella, sezione «Architettura»).
- Core KMP (solo target Android acceso: `androidTarget()`; iOS da aggiungere
  poi): `core:model` (modelli kotlinx.serialization, JSON tollerante, interfacce
  di archiviazione), `core:network` (client REST+WS Ktor, profili e token,
  link `brain://`, repository), `core:assist` (logica dell'Assist indipendente
  dalla piattaforma: voce, strumenti, routing locale, chiamate).
- Core Android: `core:designsystem` (tema, componenti, Markdown),
  `core:onboarding` (aggiunta profilo, QR, condivisione del profilo fra app).
- App: `androidApp` = **ERI Brain** (Compose UI, `VoiceInteractionService` +
  sessione overlay, AudioRecord/AudioTrack, VAD Silero, Device Agent, LiteRT-LM,
  Keystore per i token); `app-chat` = **ERI Chat** (chat per progetti; oggi un
  guscio sopra il WS dell'Assist); `app-notes` = **ERI Note** (note offline-first,
  §24); `app-tasks` = **ERI Task** (task su CalDAV, §36).
- `applicationId` `io.github.enricof64.eri` (ERI Brain, dal #384;
  **non cambiare più**: aggiornamenti dell'app installata), `io.github.enricof64.eri.chat` (configurabile,
  `-Pbrain.chat.applicationId`), `io.github.enricof64.eri.notes` (`-Pbrain.notes.applicationId`) e `io.github.enricof64.eri.tasks` (`-Pbrain.tasks.applicationId`); `.debug` per le build di debug. `minSdk 31`,
  `targetSdk 36` per tutte (build-logic). Niente Firebase/GMS.
- Stessa chiave di firma per tutte le app: aggiornamenti sul posto e
  **condivisione del profilo** (permesso `signature` + conferma dell'utente in
  ERI Brain; dettagli in `core/onboarding/…/profileshare/ProfileShare.kt`).
- Pillola dell'Assist, **modalità testo** (2026-10-11): toccare la tastiera
  (o il campo di testo) chiude subito il microfono (una frase in ascolto si
  annulla con `cancel`) e zittisce ERI; la risposta in corso continua come
  solo testo. Finché si resta in modalità testo l'audio del server si scarta,
  la voce locale tace e il microfono **non** si riapre dopo la risposta
  (`AssistVoiceSession.enterTextMode`/`exitTextMode`, `VoiceState.textMode`).
  La pillola diventa una piccola chat: gli scambi della sessione
  (`VoiceState.history`, max 50) più il turno in corso che cresce coi
  `text_delta`, scorrevole, il più recente in basso; altezza ≤ ~60% della
  finestra e mai sotto la tastiera. Il tasto del microfono riporta alla voce.
- Nome dell'assistente: lo decide il server (`/v1/me` → `assistant_name`,
  opzionale); l'app ha solo un ripiego configurabile.
- CI: `.github/workflows/_android-app.yml` (riutilizzabile) chiamato da
  `android-apk.yml` (ERI Brain), `android-chat-apk.yml` (ERI Chat),
  `android-notes-apk.yml` (ERI Note) e `android-tasks-apk.yml` (ERI Task): test,
  lint, APK debug come artifact per app; release firmata quando c'è un tag
  `app-v*`.

---

